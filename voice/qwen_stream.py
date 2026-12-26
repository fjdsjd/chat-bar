"""Incremental Qwen3-TTS codec audio with a single utterance-wide contour."""
from contextlib import closing

import numpy as np

SR = 24000
CHUNK = 12                      # 80 ms per codec frame
TAIL = round(.18 * SR)          # keep the ending editable until EOS
HISTORY = round(.22 * SR)
BLEND = round(.036 * SR)
FADE = round(.006 * SR)


class Contour:
    """PSOLA over rolling windows. Pitch, gain and tempo share one timeline."""

    def __init__(self, goal, curve, language, chars):
        self.pitch, self.rate, self.energy, self.variation, self.ending = map(float, goal)
        self.scale = .6 if language == "zh" else 1.
        self.curve = curve
        self.seconds = max(.8, chars / (4.1 if language == "zh" else 4.6))
        self.knots = (np.arange(10) + .5) * self.seconds / 10
        rhythm = np.clip((curve[20:] - np.mean(curve[20:])) * .12, -.045, .045)
        self.speed = 1 - .105 * self.rate + rhythm
        levels = np.clip((curve[10:20] - np.mean(curve[10:20])) * .13, -1.5, 1.5)
        self.envelope = 10 ** (levels / 20)
        self.shift = self.gain = None

    def apply(self, raw, start, final):
        import parselmouth as pm
        from parselmouth.praat import call

        # Match performance.apply_contour, but do not pitch-bend every packet's
        # last syllable. Only the final window has a known utterance ending.
        t = start / SR
        y = raw
        clock = np.arange(len(raw) + 1) / SR + t
        if len(raw) >= .25 * SR:
            sound = pm.Sound(raw, sampling_frequency=SR)
            manipulation = call(sound, "To Manipulation", .01, 100, 680)
            tier = call(manipulation, "Extract pitch tier")
            n = call(tier, "Get number of points")
            hertz = call(tier, "Get mean (curve)", 0., 0.) if n >= 8 else 0.
            if np.isfinite(hertz) and hertz > 0:
                curve = self.curve
                if self.shift is None:
                    baseline = 12 * np.log2(hertz / 370.)
                    self.shift = np.clip(.58 * (np.median(curve[:10]) - baseline),
                                         -1.65, 1.65) + .65 * self.pitch
                bend = (np.clip(curve[9] - np.mean(curve[6:9]), -4, 4) * .18
                        + self.ending * 2.7) * self.scale if final else 0.
                mid = (np.mean(curve[3:7]) - np.mean(curve[:10])) * .18 * self.scale
                end = call(tier, "Get time from index", n)
                call(tier, "Formula",
                     f"self * (self / 370) ^ ({.10*self.variation*self.scale:.7f}) * "
                     f"2 ^ (({self.shift:.7f} + ({bend:.7f})*max(0,1+(x-{end:.8f})/0.24) + "
                     f"({mid:.7f})*sin(pi*min(1,(x+{t:.8f})/{self.seconds:.8f})))/12)")
                call([tier, manipulation], "Replace pitch tier")
                duration = call(manipulation, "Extract duration tier")
                inside = self.knots[(self.knots > t) & (self.knots < clock[-1])]
                for point in np.r_[t, inside, clock[-1]]:
                    call(duration, "Add point", point - t, np.interp(point, self.knots, self.speed))
                call([duration, manipulation], "Replace duration tier")
                y = call(manipulation, "Get resynthesis (overlap-add)").values[0].astype("float32")
                # Map raw sample offsets to the modified duration before overlap-add.
                stretch = np.interp(clock, self.knots, self.speed)
                offsets = np.r_[0, np.cumsum((stretch[1:] + stretch[:-1]) * .5)]
                offsets *= len(y) / offsets[-1]
                clock = np.interp(np.arange(len(y)), offsets, clock)
            else:
                offsets = np.arange(len(y) + 1)
        else:
            offsets = np.arange(len(y) + 1)
        if not len(y) or not np.isfinite(y).all():
            raise ValueError("Invalid Qwen prosody output")
        if self.gain is None:
            peak = float(np.max(np.abs(y)))
            if peak < .005:
                raise ValueError("Silent Qwen output")
            rms = float(np.sqrt(np.mean(y ** 2)))
            self.gain = min(.92 / peak, .105 * 10 ** (.14 * self.energy) / max(.001, rms))
        y = y * (self.gain * np.interp(clock[:len(y)], self.knots, self.envelope)).astype("float32")
        loud = np.abs(y) > .79
        y[loud] = np.sign(y[loud]) * (.79 + .16 * np.tanh((np.abs(y[loud]) - .79) / .16))
        return y, np.rint(offsets).astype(int)


def blend(previous, y, left):
    # PSOLA can choose slightly different pitch periods in overlapping windows.
    # Align a local cycle before applying a raised-cosine crossfade.
    n = len(previous)
    radius = min(round(.006 * SR), left, len(y) - left - n)
    if radius > 0:
        window = y[left-radius:left+n+radius]
        power = np.r_[0., np.cumsum(window.astype("float64") ** 2)]
        norm = np.sqrt((power[n:] - power[:-n]) * np.dot(previous, previous) + 1e-12)
        score = np.correlate(window, previous, mode="valid") / norm
        score -= .02 * np.abs(np.arange(-radius, radius+1) / radius)
        if score.max() > .15:
            left += int(np.argmax(score)) - radius
    ramp = .5 - .5 * np.cos(np.linspace(0., np.pi, n, dtype="float32"))
    y[left:left+n] = previous * (1-ramp) + y[left:left+n] * ramp
    return left


def synthesize_stream(model, out, args, goal, curve, language):
    """Consume actual codec deltas, returning precisely the PCM sent to IPC."""
    out.check()
    contour = Contour(goal, curve, language, len(args["text"]))
    packets = []
    raw = np.empty(0, dtype="float32")
    start = cursor = total = frames = 0
    pending = None
    # The Japanese ICL reference and 1.7B talker often start with a longer
    # breath. Size the first decode so it can play over the next decode.
    large = not args["non_streaming_mode"]
    chunk_size = 14 if large else (CHUNK if language == "ja" else 8)
    reserve = .57 if large else (.46 if language == "ja" else .32)
    with closing(model.generate_voice_clone_streaming(**args, chunk_size=chunk_size)) as chunks:
        while True:
            out.check()
            chunk = next(chunks, None)
            out.check()
            # The backend yields is_final=True only for a short last block.
            # Exhaustion after an exact multiple must still flush the tail.
            final = chunk is None
            if chunk is not None:
                audio, rate, timing = chunk
                audio = np.asarray(audio, dtype="float32").reshape(-1)
                if rate != SR or not len(audio) or not np.isfinite(audio).all():
                    raise ValueError("Invalid Qwen stream packet")
                frames = timing["total_steps_so_far"]
                if frames >= args["max_new_tokens"] - 1:
                    raise ValueError("Speech hit its length limit")
                total += len(audio)
                raw = np.concatenate((raw, audio))
                final = timing.get("is_final", False)
            if final and total < .15 * SR:
                raise ValueError("Invalid Qwen speech length")
            end = total if final else total - TAIL
            if not final and (end - cursor < .30 * SR or
                              (not cursor and np.max(np.abs(raw[:end])) < .005)):
                continue
            y, offsets = contour.apply(raw, start, final)
            left, right = offsets[cursor-start], offsets[end-start]
            if pending is not None:
                left = blend(pending, y, left)
            pending = None if final else y[right:right+BLEND].copy()
            block = y[left:right]
            if not cursor:
                edges = np.flatnonzero(np.abs(block) > .008)
                if not edges.size:
                    raise ValueError("Silent Qwen prefix")
                block = block[max(0, edges[0]-round(.055*SR)):]
                if not final and len(block) < reserve * SR:
                    contour.gain = contour.shift = pending = None
                    continue
                block[:FADE] *= np.linspace(0., 1., min(FADE, len(block)))
            if final:
                edges = np.flatnonzero(np.abs(block) > .008)
                if edges.size:
                    block = block[:edges[-1]+round(.15*SR)]
                block[-FADE:] *= np.linspace(1., 0., min(FADE, len(block)))
            if not len(block):
                raise ValueError("Empty Qwen packet")
            pcm = np.rint(block * 32767).astype("<i2")
            out.write(pcm)
            packets.append(pcm)
            if final:
                result = np.concatenate(packets)
                out.segments.append(dict(frames=frames, samples=len(result)))
                return result
            cursor = end
            raw = raw[max(0, cursor-HISTORY-start):]
            start = max(0, cursor-HISTORY)
