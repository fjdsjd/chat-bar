"""Incremental GPT-SoVITS synthesis for a single private, local voice worker.

The upstream CUDA Graph engine owns the semantic sampling thread. Its interim
messages are deltas, while EOS contains the complete sequence. Acoustic
decoding uses a separate random generator and can overlap further sampling.
"""
import base64
from contextlib import closing
import hashlib
from pathlib import Path
import re

import numpy as np
import torch
if __package__:
    from .gsv_guard import speech_floor
else:
    from gsv_guard import speech_floor

SR = 32000
HOP = SR // 25
LOOKAHEAD = 6          # keep 240 ms of uncommitted semantic context
LEFT = 6               # re-decode this much history to avoid edge artifacts
BLEND = 2              # 80 ms of audio for alignment and overlap-add


class Cancelled(Exception):
    pass


class Stream:
    def __init__(self, req, emit, checkpoint, rate=SR):
        self.emit, self.checkpoint = emit, checkpoint
        self.rate = rate
        self.sent = 0
        self.segments = []
        self.cancel = None
        if req.get("cancel_path"):
            f = Path(req["cancel_path"])
            if (not f.is_absolute() or f.drive.startswith("\\\\") or ".." in f.parts
                    or f.parent != Path(req["path"]).parent or not re.fullmatch(r"\.cancel-\d+", f.name)):
                raise ValueError("Expected a cancellation marker beside the output WAV")
            self.cancel = f

    def check(self):
        if self.cancel is not None and self.cancel.exists():
            raise Cancelled()

    def write(self, pcm, *, more=False):
        self.check()
        self.sent += 1
        self.emit(dict(ok=True, chunk=base64.b64encode(pcm.tobytes()).decode("ascii"),
                       sample_rate=self.rate, checkpoint=self.checkpoint, more=more))
        self.check()


class InvalidPrefix(Exception):
    """An empty or degenerate semantic prefix may be retried before playback."""


def natural_pauses(text):
    """Keep breathing points but avoid treating a string of short words as separate lines."""
    def compact(match):
        s = match[0].replace("，", "、")
        parts = s.split("、")
        if len(parts) <= 2:
            return s
        result = [parts[0]]
        for i,part in enumerate(parts[1:],1):
            if i == 1 or (len(result[-1]) >= 6 and len(part) >= 4):
                result.append(part)
            else:
                result[-1] += part
        return "、".join(result)
    return re.sub(r"[^。！？!?]+", compact, text)


def semantic_windows(voice, out, guard_cls, quiet, phones, prompt, bert, limit, retries, minimum,
                     interval=None):
    from GPT_SoVITS.Accel.PyTorch.AR.structs import T2SRequest
    request = T2SRequest(
        x=[phones[0]], x_lens=torch.tensor([phones.size(1)]), prompts=prompt,
        bert_feature=[bert[0]], valid_length=1, top_k=10, top_p=1., temperature=1.,
        repetition_penalty=1.35, early_stop_num=limit, max_decode_steps=limit + 1,
        return_partial=True, stream_interval=8, use_cuda_graph=True,
    )
    guard = guard_cls(voice.graph.decoder_model, voice.device, bool(retries))
    baseline = out.sent
    try:
        cumulative = prompt[0, :0]
        boundary = max(24, minimum)
        with closing(voice.graph.stream_generate(request)) as updates:
            for response in updates:
                out.check()
                if response.ready_event is not None:
                    response.ready_event.wait(torch.cuda.current_stream(voice.device))
                if response.exception is not None:
                    raise response.exception
                if response.finished:
                    result = response.result
                    if result.exception is not None:
                        raise result.exception
                    units = result.result[0].long()
                    if not torch.equal(units[:len(cumulative)], cumulative):
                        raise RuntimeError("GPT prefix changed at end of speech")
                    cumulative = units
                else:
                    if not response.tokens:
                        continue
                    cumulative = torch.cat((cumulative, response.tokens[0].long()))
                    if len(cumulative) < boundary:
                        continue
                    boundary += interval or (24 if boundary == 24 else 32)
                if out.sent == baseline:
                    units = cumulative.tolist()
                    if (len(units) < max(5, minimum) or len(set(units).difference(quiet)) < min(9, phones.size(1))
                            or sum(t in quiet for t in units) > .55 * len(units)):
                        raise InvalidPrefix()
                if len(cumulative) >= limit:
                    raise InvalidPrefix()
                yield cumulative.view(1, 1, -1), response.finished
                if response.finished:
                    return
    finally:
        guard.close()


def align(previous, current, offset):
    """Locate the closest matching voiced cycle in a ±6 ms search window."""
    n = len(previous)
    radius = min(int(.006 * SR), offset, len(current) - offset - n)
    if radius < 1 or np.max(np.abs(previous)) < .003:
        return offset
    window = current[offset-radius:offset+n+radius]
    sums = np.r_[0., np.cumsum(window.astype("float64")**2)]
    norm = np.sqrt((sums[n:] - sums[:-n]) * np.dot(previous, previous) + 1e-12)
    scores = np.correlate(window, previous, mode="valid") / norm
    scores -= .02 * np.abs(np.arange(-radius, radius+1) / radius)
    return offset - radius + int(np.argmax(scores)) if scores.max() > .15 else offset


class Contour:
    """Apply one continuous direction across the utterance, with one ending."""

    def __init__(self, goal, curve, language, chars, sample_rate=SR):
        self.sample_rate = sample_rate
        self.pitch, rate, self.energy, self.variation, self.ending = map(float, goal)
        self.scale = .6 if language == "zh" else 1.
        self.stretch = 1 - .105 * rate
        self.curve = curve
        self.estimate = max(.8, chars / (4.1 if language == "zh" else 4.6))
        self.gain = self.shift = None

    def apply(self, y, start, final):
        import parselmouth as pm
        from parselmouth.praat import call
        if not np.isfinite(y).all() or not len(y):
            raise ValueError("Invalid streaming audio")
        # The model's native speed control handles the duration. Pitch
        # correction uses the same pitch baseline and limits as performance.py.
        if len(y) >= .25 * self.sample_rate:
            sound = pm.Sound(y, sampling_frequency=self.sample_rate)
            manipulation = call(sound, "To Manipulation", .01, 100, 680)
            tier = call(manipulation, "Extract pitch tier")
            n = call(tier, "Get number of points")
            if n >= 8:
                hertz = call(tier, "Get mean (curve)", 0., 0.)
                if np.isfinite(hertz) and hertz > 0:
                    baseline = 12 * np.log2(hertz / 370.)
                    if self.shift is None:
                        self.shift = float(np.clip(.58 * (np.median(self.curve[:10]) - baseline),
                                                   -1.65, 1.65)) + .65 * self.pitch
                    bend = (np.clip(self.curve[9] - np.mean(self.curve[6:9]), -4, 4) * .18
                            + self.ending * 2.7) * self.scale if final else 0.
                    end = call(tier, "Get time from index", n)
                    call(tier, "Formula",
                         f"self * (self / 370) ^ ({.10*self.variation*self.scale:.7f}) * "
                         f"2 ^ (({self.shift:.7f} + ({bend:.7f})*max(0,1+(x-{end:.8f})/0.24))/12)")
                    call([tier, manipulation], "Replace pitch tier")
                    y = call(manipulation, "Get resynthesis (overlap-add)").values[0].astype("float32")
        if not np.isfinite(y).all():
            raise ValueError("Invalid prosody output")
        rms = float(np.sqrt(np.mean(y**2)))
        if self.gain is None:
            if rms < .001:
                raise InvalidPrefix()
            self.gain = min(3., .105 * 10**(.14*self.energy) / rms, .94 / np.abs(y).max())
        # Do not normalize or fade each packet independently. Absolute time
        # means overlapping samples in two adjacent windows get the same gain.
        p = (start + np.arange(len(y))) / (self.sample_rate * self.stretch * self.estimate)
        levels = np.clip((self.curve[10:20] - np.mean(self.curve[10:20])) * .13, -1.5, 1.5)
        envelope = np.interp(p, (np.arange(10)+.5)/10, 10**(levels/20))
        y = y * (self.gain * envelope).astype("float32")
        # Soft knee for louder syllables after the first window.
        loud = np.abs(y) > .79
        y[loud] = np.sign(y[loud]) * (.79 + .16 * np.tanh((np.abs(y[loud]) - .79) / .16))
        return y


def render_windows(voice, out, updates, reference, target, seed, contour, finish, goal, language):
    spec, speaker, sr = reference
    rng = torch.Generator(device=voice.device).manual_seed(seed)
    at = lambda frame: round(frame * HOP * contour.stretch)
    cursor = total = 0
    latent = pending = None
    packets = []
    for tokens, final in updates:
        out.check()
        start = max(0, cursor - LEFT)
        n = tokens.size(-1)
        if final and not cursor:
            # A short interjection can finish before a single partial window.
            # Preserve the full-context noise, prosody and endpoint treatment.
            from performance import apply_contour
            audio = voice.acoustic.decode(tokens, target, spec, sv_emb=speaker)
            y = audio[0, 0].float().cpu().numpy()
            if not np.isfinite(y).all() or len(y) < .15 * SR:
                raise InvalidPrefix()
            y = finish(apply_contour(y, sr, goal, contour.curve, language), sr, goal)
            pcm = np.floor(y * 32768).astype("<i2")
            out.write(pcm)
            return pcm, n
        # Retain left context and re-estimate the uncommitted right edge.
        prev = None if latent is None else latent[..., -2*(total-start):-2*(total-cursor)]
        audio, latent, _ = voice.acoustic.decode_streaming(
            tokens, target, spec, sv_emb=speaker, result_length=n-start,
            overlap_frames=prev, speed=1/contour.stretch, generator=rng,
        )
        y = audio[0, 0].float().cpu().numpy()
        out.check()
        y = contour.apply(y, at(start), final)
        end = n if final else n - LOOKAHEAD
        left = at(cursor) - at(start)
        right = len(y) if final else at(end) - at(start)
        if pending is not None:
            left = align(pending, y, left)
            ramp = .5 - .5 * np.cos(np.linspace(0., np.pi, len(pending), dtype="float32"))
            y[left:left+len(pending)] = pending * (1-ramp) + y[left:left+len(pending)] * ramp
        pending = None if final else y[right:right+at(BLEND)].copy()
        block = y[left:right]
        if not cursor:
            edges = np.flatnonzero(np.abs(block) > .008)
            if not edges.size:
                raise InvalidPrefix()
            block = block[max(0, edges[0]-int(.055*sr)):]
            if len(block) < .26 * sr:
                # A long lead-in must not leave a tiny packet followed by
                # a playback gap. Keep this prefix until the next update.
                pending = latent = None
                contour.shift = contour.gain = None
                continue
            fade = min(int(.006*sr), len(block)//2)
            block[:fade] *= np.linspace(0, 1, fade)
        if final:
            edges = np.flatnonzero(np.abs(block) > .008)
            if edges.size:
                block = block[:edges[-1]+int(.15*sr)]
            fade = min(int(.006*sr), len(block)//2)
            if fade:
                block[-fade:] *= np.linspace(1, 0, fade)
        if not len(block):
            raise ValueError("Empty V2 Pro packet")
        pcm = np.rint(block * 32767).astype("<i2")
        packets.append(pcm)
        out.write(pcm, more=not final)
        cursor, total = end, n
        if final:
            return np.concatenate(packets), n
    raise RuntimeError("Unexpected end of semantic stream")


def _sentence(voice, out, guard_cls, quiet, ids, prompt, bert, target,
              limit, seed, reference, goal, curve, language, text, finish, dense=False):
    baseline = out.sent
    minimum = speech_floor(language, target.size(1), text, streaming=True, dense=dense)
    for attempt in range(3):
        out.check()
        torch.manual_seed(seed + attempt)
        n = ids.size(1) - target.size(1) if language == "zh" or attempt == 2 else 0
        speech = prompt[:, :0] if n else prompt
        try:
            with closing(semantic_windows(voice, out, guard_cls, quiet, ids[:, n:], speech,
                                          bert[:, :, n:], limit, attempt, minimum)) as updates:
                pcm, frames = render_windows(voice, out, updates, reference, target, seed + attempt,
                                             Contour(goal, curve, language, len(text)), finish, goal, language)
                out.segments.append(dict(phones=target.size(1), minimum=minimum, retries=attempt,
                                         frames=frames, samples=len(pcm)))
                return pcm
        except InvalidPrefix:
            if out.sent > baseline:
                raise ValueError("Speech exceeded its token limit")
    raise ValueError("No valid semantic prefix")


def synthesize_stream(voice, out, guard_cls, quiet, ids, prompt, bert, target,
                      limit, seed, key, goal, curve, language, text, finish, dense_pauses=False):
    out.check()
    # Upstream's acceleration package forces an exhaustive cuDNN search on
    # every unseen convolution shape. Window lengths vary on nearly every line.
    benchmark = torch.backends.cudnn.benchmark
    try:
        torch.backends.cudnn.benchmark = False
        if voice.version == "v2Pro":
            reference = voice.conditioning(key)
            synth = _sentence
        else:
            from v5_stream import prepare, sentence as synth
            reference = prepare(voice, key, prompt, ids[:, :-target.size(1)])
        # The Japanese S1 model sometimes emits EOS at an internal full
        # stop. Keep complete sentences intact and reuse the same speaker.
        parts = re.split(r"(?<=[。！？!?])\s*(?=\w)", text) if language == "ja" else [text]
        if len(parts) == 1:
            return synth(voice, out, guard_cls, quiet, ids, prompt, bert, target, limit, seed,
                             reference, goal, curve, language, text, finish, dense_pauses)
        audio = []
        prefix = ids[:, :-target.size(1)]
        for sentence in parts:
            out.check()
            syllables, features = voice.frontend.encode(sentence, language)
            current = torch.tensor([syllables], device=voice.device, dtype=torch.long)
            features = torch.nn.functional.pad(features, (prefix.size(1), 0)).unsqueeze(0)
            seed = int.from_bytes(hashlib.sha256((language + sentence).encode()).digest()[:4], "big")
            if audio:
                pause = np.zeros(round(.09 * out.rate), dtype="<i2")
                out.write(pause)
                audio.append(pause)
            audio.append(synth(voice, out, guard_cls, quiet, torch.cat((prefix, current), dim=1),
                                   prompt, features, current, min(limit, max(100, len(sentence)*12+60)),
                                   seed, reference, goal, curve, language, sentence, finish, dense_pauses))
        return np.concatenate(audio)
    finally:
        torch.backends.cudnn.benchmark = benchmark
