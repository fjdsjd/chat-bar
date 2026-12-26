"""Streaming V5 acoustic inference, at 100 mel frames/second and 48 kHz PCM."""
from contextlib import closing
import sys
import numpy as np
import torch
import torch.nn.functional as F

if __package__:
    from .gsv_stream import Contour, InvalidPrefix, semantic_windows
    from .gsv_guard import speech_floor
else:
    from gsv_stream import Contour, InvalidPrefix, semantic_windows
    from gsv_guard import speech_floor


RATE = 48000
HOP = 480
FADE = 4
HISTORY = 32
FUTURE = 12
SAFETY = 20


class FlowStep:
    """Replay one Euler step. Only the static shape is cached across utterances.

    The variable-length conditioner runs before padding, outside the graph.
    """
    def __init__(self, voice, capacity):
        self.cfm = voice.acoustic.cfm
        self.net = self.cfm.estimator
        self.steps = 4
        self.capacity = capacity
        self.graph = None
        if not voice.device.startswith("cuda"):
            return
        device, dtype = voice.device, voice.dtype
        batch = 1
        self.x = torch.zeros((1, 100, capacity), device=device, dtype=dtype)
        self.keep = torch.ones((1, 1, capacity), device=device, dtype=torch.bool)
        self.t = torch.zeros(batch, device=device, dtype=dtype)
        self.lengths = torch.full((batch,), capacity, device=device, dtype=torch.long)
        self.cache = dict(condition=torch.zeros(batch, capacity, 1024, device=device, dtype=dtype),
                          mask=torch.ones(batch, capacity, device=device, dtype=torch.bool),
                          rope=self.net.rotary_embed.forward_from_seq_len(capacity))
        stream = torch.cuda.Stream(device=device)
        stream.wait_stream(torch.cuda.current_stream(device))
        with torch.cuda.stream(stream):
            for _ in range(3):
                self.step()
        stream.synchronize()
        graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(graph, stream=stream, capture_error_mode="thread_local"):
            self.step()
        self.graph = graph

    def step(self):
        state = self.x.expand(self.t.numel(), -1, -1)
        # The static cache contains the real projections of the prompt and
        # text. The model does not use the raw text or prompt on this path.
        prediction = self.net(state, state, self.lengths, self.t, text0=state,
                              infer=True, static_cache=self.cache)[0].transpose(1, 2)
        self.x.add_(prediction, alpha=1/self.steps)
        self.x.masked_fill_(~self.keep, 0)
        self.t.add_(1/self.steps)

    def run(self, mu, prompt, rng, out):
        size, offset = mu.shape[1], prompt.shape[-1]
        if size > self.capacity:
            raise ValueError("V5 window larger than the reserved context")
        lengths = torch.full((1,), size, device=mu.device, dtype=torch.long)
        noise = torch.randn((1, 100, size), device=mu.device, dtype=mu.dtype, generator=rng)
        condition = torch.zeros_like(noise)
        condition[..., :offset] = prompt
        features = self.net.prepare_static_cache(condition, lengths, mu.transpose(1, 2))
        self.cache["condition"].zero_()
        self.cache["condition"][:1, :size].copy_(features["condition"])
        self.cache["mask"].zero_()
        self.cache["mask"][:, :size] = True
        self.keep.zero_()
        self.keep[:, :, offset:size] = True
        self.lengths.fill_(size)
        self.t.zero_()
        self.x.zero_()
        self.x[..., offset:size] = noise[..., offset:] * self.cfm.noise_temperature
        for i in range(self.steps):
            if i % 8 == 0:
                out.check()
            self.graph.replay()
        return self.x[..., offset:size].clone()


def setup(voice):
    voice.flow_step = None
    if voice.graph is None:
        return
    try:
        with torch.inference_mode():
            voice.flow_step = FlowStep(voice, 640)
        print("V5 flow graph ready", file=sys.stderr, flush=True)
    except (RuntimeError, AttributeError, TypeError, ValueError) as exc:
        print("Using eager V5 flow:", str(exc)[:240], file=sys.stderr, flush=True)


def prepare(voice, key, prompt, ref):
    from module.mel_processing import mel_spectrogram_torch
    spec, wav, sr = voice.conditioning(key)
    mel = mel_spectrogram_torch(wav, n_fft=1280, win_size=1280, hop_size=320, num_mels=100,
                                sampling_rate=sr, fmin=0, fmax=None, center=False)
    features, style = voice.acoustic.decode_encp(prompt.unsqueeze(0), ref, spec)
    n = min(mel.size(-1), features.size(-1))
    return spec, style, features[..., :n], ((mel[..., :n]+12)/7-1).to(voice.dtype)


def mel_window(voice, mu, prompt, rng, out):
    step = getattr(voice, "flow_step", None)
    if step is not None and step.graph is not None:
        return step.run(mu, prompt, rng, out)
    lengths = torch.full((1,), mu.size(1), device=mu.device, dtype=torch.long)
    return voice.acoustic.cfm.inference(
        mu, lengths, prompt, 4, inference_cfg_rate=0.,
        generator=rng)[..., prompt.shape[-1]:]


def render(voice, out, updates, reference, phones, seed, contour):
    # Follow the upstream V5 rolling context scheme. Keep the last 320 ms of
    # accepted mel and the matching features. Re-vocode that history for a
    # 40 ms overlap, never resample or resend already played semantic units.
    spec, style, reference_features, reference_mel = reference
    # Deliver a shorter first block and grow once the playback queue is fed.
    core = 80
    count = min(500, reference_mel.shape[-1])
    ref = reference_mel[..., -count:]
    features = reference_features[..., -count:]
    rng = torch.Generator(device=voice.device).manual_seed(seed)
    history, prev_features = ref[..., :0], features[..., :0]
    pending = None
    cursor = 0
    blocks = []
    for tokens, finished in updates:
        out.check()
        total = round(tokens.numel() * 4 * contour.stretch)
        if not finished and total < cursor + core + FUTURE + SAFETY:
            continue
        target, _ = voice.acoustic.decode_encp(tokens, phones, spec, style)
        if contour.stretch != 1.:
            # Keep one fractional time origin for all prefixes. Padding makes
            # room for rounding the last frame without stretching earlier ones.
            target = F.interpolate(F.pad(target, (0, 2), mode="replicate"),
                                   scale_factor=contour.stretch, recompute_scale_factor=False,
                                   mode="linear", align_corners=False)[..., :total]
        if target.size(-1) != total:
            raise ValueError("Unexpected V5 time base")
        safe = total if finished else total-FUTURE-SAFETY
        while cursor < total and (finished or cursor+core <= safe):
            out.check()
            end = min(cursor+core, total)
            last = finished and end == total
            tail = history.size(-1)
            cond = torch.cat((ref[..., :count-tail], history), -1)
            context = torch.cat((features[..., :count-tail], prev_features,
                                 target[..., cursor:end+FUTURE]), -1)
            generated = mel_window(voice, context.transpose(1, 2), cond, rng, out)
            accepted = generated[..., :end-cursor]
            y = voice.vocoder(((torch.cat((history, generated), -1)+1)*7-12).to(voice.dtype))
            audio = y[0, 0].float().cpu().numpy()
            out.check()
            if len(audio) != (tail+generated.size(-1))*HOP:
                raise RuntimeError("Incomplete V5 acoustic window")
            audio = contour.apply(audio, (cursor-tail)*HOP, last)
            start = tail*HOP
            limit = start + (end-cursor)*HOP
            if pending is not None:
                start -= len(pending)
                ramp = .5-.5*np.cos(np.linspace(0., np.pi, len(pending), dtype="float32"))
                audio[start:start+len(pending)] = pending*(1-ramp) + audio[start:start+len(pending)]*ramp
            if not last:
                limit -= FADE*HOP
                pending = audio[limit:limit+FADE*HOP].copy()
            block = audio[start:limit]
            if not cursor:
                edges = np.flatnonzero(np.abs(block) > .008)
                if not edges.size:
                    raise InvalidPrefix()
                block = block[max(0, edges[0]-int(.055*RATE)):]
                fade = min(int(.006*RATE),len(block)//2)
                block[:fade] *= np.linspace(0,1,fade)
            if last:
                edges = np.flatnonzero(np.abs(block) > .008)
                if edges.size:
                    block = block[:edges[-1]+int(.15*RATE)]
                fade = min(int(.006*RATE),len(block)//2)
                if fade:
                    block[-fade:] *= np.linspace(1,0,fade)
            if not len(block):
                raise RuntimeError("Empty V5 window")
            pcm = np.rint(block*32767).astype("<i2")
            blocks.append(pcm)
            out.write(pcm, more=not last)
            history = torch.cat((history, accepted), -1)[..., -HISTORY:]
            prev_features = torch.cat((prev_features, target[..., cursor:end]), -1)[..., -HISTORY:]
            cursor = end
            core = 120
            if last:
                return np.concatenate(blocks), tokens.numel()
    raise RuntimeError("Incomplete V5 semantic stream")


def sentence(voice, out, guard, quiet, ids, prompt, bert, target, limit, seed, reference,
             goal, curve, language, text, finish, dense):
    minimum = speech_floor(language, target.size(1), text, streaming=True, dense=dense)
    baseline = out.sent
    for attempt in range(3):
        out.check()
        torch.manual_seed(seed+attempt)
        n = ids.size(1)-target.size(1) if language=="zh" or attempt==2 else 0
        try:
            with closing(semantic_windows(voice, out, guard, quiet, ids[:,n:], prompt[:,:0] if n else prompt,
                                          bert[:,:,n:], limit, attempt, minimum, interval=8)) as updates:
                pcm, frames = render(voice, out, updates, reference, target, seed+attempt,
                                     Contour(goal, curve, language, len(text), RATE))
            out.segments.append(dict(phones=target.size(1), minimum=minimum, retries=attempt,
                                     frames=frames, samples=len(pcm)))
            return pcm
        except InvalidPrefix:
            if out.sent > baseline:
                raise ValueError("Invalid V5 continuation")
    raise ValueError("No valid V5 semantic prefix")
