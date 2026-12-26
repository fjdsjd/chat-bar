"""Learn conditional contours and retrieve an original Japanese acoustic prompt."""
from pathlib import Path
import hashlib
import json
import math

import numpy as np

AXES = ("pitch", "rate", "energy", "variation", "ending")
FIELDS = ("f0", "chars_per_s", "dbfs", "span_st", "ending_st")
RUNTIME = Path(__file__).resolve().parents[1] / ".runtime/voice"
CATALOG = RUNTIME / "prosody.json"
BANK = RUNTIME / "performances.safetensors"
WEIGHTS = RUNTIME / "contour.npz"


def radial(x, y):
    delta = x[:, None, :] - y[None, :, :]
    return np.exp(-.5*np.sum(delta**2, axis=2)/(1.25**2))


def train(x, y):
    # Kernel ridge regression conditions 30 contour samples on five continuous
    # controls. Ridge keeps unusually high or low readings from dominating.
    k = radial(x, x)
    return np.linalg.solve(k + np.eye(len(x))*.55, y)


def _whisper_cost(rows, ids):
    """Prefer softly voiced speech rather than quiet files padded with pauses."""
    active, level, voiced = np.asarray([
        (1 - rows[i]["pause_ratio"], rows[i]["dbfs"], rows[i]["voiced"])
        for i in ids
    ]).T
    active = active.clip(.1, 1.)
    level -= 10 * np.log10(active)
    # Low periodicity is only a proxy for breathiness. Stay inside the
    # distribution of intelligible references, away from gasps and silence.
    voiced /= active
    return (.085 * (level - np.percentile(level, 8))**2
            + 6 * (voiced - np.percentile(voiced, 10))**2)


def fit(lab):
    import soundfile as sf
    from threadpoolctl import threadpool_limits
    records = json.loads(CATALOG.read_text("utf8"))["rows"]
    raw = np.array([[r[k] for k in FIELDS] for r in records])
    raw[raw[:,0]==0, :] = np.nan
    raw[raw[:,1]==0, 1] = np.nan
    contours = []
    for row in records:
        signal,sr = sf.read(lab/row["source"],dtype="float32")
        if signal.ndim > 1:
            signal = signal.mean(axis=1)
        step = sr//100
        levels = np.sqrt(np.mean(signal[:len(signal)//step*step].reshape(-1,step)**2,axis=1))
        active = levels > max(.006, np.percentile(levels,95)*.045)
        # Use the active extent to avoid fitting file padding and long tails.
        if active.any() and np.count_nonzero(active)>=10:
            extent = np.flatnonzero(active)
            levels = levels[extent[0]:extent[-1]+1]
            active = active[extent[0]:extent[-1]+1]
        loud = [10*np.log10(np.mean(b**2)+1e-6) for b in np.array_split(levels,10)]
        occupancy = [b.mean() for b in np.array_split(active,10)]
        pitch = row["f0_curve"] or [np.nan]*10
        contours.append(np.r_[12*np.log2(np.array(pitch)/370.),loud,occupancy])
    curves = np.array(contours)
    # Standardization statistics use only the fit subset during evaluation.
    rng = np.random.default_rng(4321)
    shuffled = rng.permutation(len(records))
    holdout, indices = np.split(shuffled, [len(records)//5])

    def prepare(ids):
        lo, mid, hi = np.nanpercentile(raw[ids], [10,50,90],axis=0)
        x = np.clip(np.nan_to_num((raw-mid)/((hi-lo)*.5)), -2.,2.)
        center = np.nanmean(curves[ids],axis=0)
        scale = np.nanstd(curves[ids],axis=0).clip(.01)
        y = np.clip(np.nan_to_num((curves-center)/scale),-3.,3.)
        return x,y,center,scale,mid,(hi-lo)*.5

    with threadpool_limits(limits=2):
        x,y,center,scale,_,_ = prepare(indices)
        predicted = radial(x[holdout],x[indices]) @ train(x[indices],y[indices])
        metrics = {}
        for i, name in enumerate(("pitch_semitones","level_db","voicing_fraction")):
            s = slice(10*i,10*(i+1))
            error = (predicted-y[holdout])*scale
            baseline = y[holdout]*scale
            metrics[name] = dict(rmse=round(float(np.mean(error[:,s]**2)**.5),4),
                                 mean_baseline=round(float(np.mean(baseline[:,s]**2)**.5),4))
        x,y,center,scale,mid,spread = prepare(np.arange(len(records)))
        coef = train(x,y)
    signature = hashlib.sha256(CATALOG.read_bytes()).hexdigest()
    pending = WEIGHTS.with_suffix(".pending.npz")
    np.savez_compressed(pending, x=x, y=y, coef=coef, center=center, scale=scale, median=mid,
                        axis_scale=spread, signature=signature)
    pending.replace(WEIGHTS)
    report = dict(originals=len(records),missing_f0=sum(not r["f0"] for r in records),
                  missing_rate=sum(not r["chars_per_s"] for r in records),
                  input_names=AXES, units=("Hz","Japanese characters/s","dBFS","semitones","semitones"),
                  medians=mid.tolist(), scale=spread.tolist(), test_seed=4321,
                  fit_size=len(indices), heldout_size=len(holdout), conditional_reconstruction=metrics,
                  test_scope="First 141 randomly permuted original lines. Same character. Conditions measured from target audio. This does not evaluate synthesized speech or new characters.",
                  final_training_size=len(records), catalog_sha256=signature,
                  weights_sha256=hashlib.sha256(WEIGHTS.read_bytes()).hexdigest())
    WEIGHTS.with_suffix(".json").write_text(json.dumps(report, indent=2), "utf8")
    print(json.dumps(report))


class Performance:
    def __init__(self, load_codes=True):
        payload = CATALOG.read_bytes()
        signature = hashlib.sha256(payload).hexdigest()
        self.signature = signature
        self.rows = json.loads(payload)["rows"]
        self.keys = {row["key"]:i for i,row in enumerate(self.rows)}
        self.items = np.asarray([i for i,r in enumerate(self.rows) if not r["excluded"]])
        self.lengths = np.array([r["duration"] for r in self.rows])
        with np.load(WEIGHTS, allow_pickle=False) as model:
            if signature != str(model["signature"]):
                raise ValueError("Voice contour/catalog mismatch")
            self.x,self.y,self.coef,self.center,self.scale = [
                model[k].astype("float32") for k in ("x","y","coef","center","scale")]
        # GPT-SoVITS uses its own semantic tokens. Only the Qwen worker
        # consumes this separate codec bank.
        self.codes = None
        if not load_codes:
            return
        from safetensors import safe_open
        with safe_open(BANK,framework="pt",device="cpu") as bank:
            if signature != bank.metadata()["catalog_sha256"]:
                raise ValueError("Performance bank/catalog mismatch")
            self.codes = {k:bank.get_tensor(k) for k in bank.keys()}

    def choose(self, text, language, delivery, story_key):
        # Missing individual controls inherit the original scene where possible.
        pos = self.keys.get(story_key) if isinstance(story_key,str) else None
        goal = self.x[pos].clip(-1.,1.).copy() if pos is not None else np.zeros(5,dtype="float32")
        if isinstance(delivery, dict):
            for i,k in enumerate(AXES):
                value = delivery.get(k)
                if isinstance(value,(int,float)) and math.isfinite(value):
                    goal[i] = max(-1.,min(1.,value))
        whisper = isinstance(delivery, dict) and delivery.get("ear") in ("left", "right")
        if whisper:
            # Condition the trained contour and reference search on a softer,
            # narrower performance. Preserve some of the model's inflection
            # and limit global duration change to about five percent.
            energy = goal[2]
            goal *= (.32, .34, .20, .40, .46)
            goal += (-.16, -.13, -.90, -.34, -.20)
            goal[2] = max(-1., goal[2])
        fit = (radial(goal[None,:],self.x) @ self.coef)[0]
        # Soft retrieval in continuous control + predicted curve space. No labels.
        direct = np.mean((self.x-goal)**2,axis=1)
        shape = np.mean(((self.y-fit)**2)[:,:20],axis=1)
        match_sec = np.clip(len(text)/(4.1 if language=="zh" else 4.6),2.7,6.4)
        loss = direct + .16*shape + .045*((self.lengths-match_sec)/2.)**2
        if pos is not None:
            loss[pos] -= .12
        if whisper:
            loss[self.items] += _whisper_cost(self.rows, self.items)
        best = self.items[np.argmin(loss[self.items])]
        row = self.rows[best]
        if whisper:
            # Blend in the original performer’s local pacing and intonation.
            # Leave output gain and stereo placement to the playback layer.
            fit = .8 * fit + .2 * self.y[best]
            goal[2] = energy
        return row, None if self.codes is None else self.codes[row["key"]], goal, fit*self.scale+self.center


def apply_contour(samples, sr, goal, curve, language):
    """Subtle PSOLA correction. Keep the synthesized syllables and lexical tones."""
    import parselmouth as pm
    from parselmouth.praat import call
    pitch,rate,_,variation,ending = map(float,goal)
    sound = pm.Sound(samples,sampling_frequency=sr)
    seconds = sound.duration
    if seconds < .25:
        return samples
    manipulation = call(sound, "To Manipulation", .01, 100, 680)
    tier = call(manipulation, "Extract pitch tier")
    n = call(tier, "Get number of points")
    if n < 8:
        return samples
    # A smooth, formant-preserving pitch bend. The global shift is limited,
    # and the phrase contour is less pronounced on tonal Mandarin syllables.
    hertz = call(tier, "Get mean (curve)", 0., 0.)
    if not np.isfinite(hertz) or hertz <= 0:
        return samples
    scale = .6 if language=="zh" else 1.
    baseline = 12*np.log2(hertz/370.)
    desired = float(np.median(curve[:10]))
    shift = np.clip(.58*(desired-baseline),-1.65,1.65)+.65*pitch
    end_time = call(tier,"Get time from index",n)
    bend = float(np.clip(curve[9]-np.mean(curve[6:9]),-4,4))*.18 + ending*2.7
    width = .10*variation*scale
    mid = float(np.mean(curve[3:7])-np.mean(curve[:10]))
    target = (f"self * (self / {hertz:.8f}) ^ ({width:.7f}) * "
              f"2 ^ (({shift:.7f} + ({bend*scale:.7f})*max(0,1+(x-{end_time:.8f})/0.24) + "
              f"({mid*.18*scale:.7f})*sin(pi*x/{seconds:.8f}))/12)")
    call(tier,"Formula",target)
    call([tier,manipulation],"Replace pitch tier")
    duration = call(manipulation, "Extract duration tier")
    # Preserve the overall rate while allowing the learned local rhythm to vary.
    rhythm = np.clip((curve[20:]-np.mean(curve[20:]))*.12,-.045,.045)
    for j, v in enumerate(rhythm):
        call(duration,"Add point",seconds*(j+.5)/10,float(1.-.105*rate+v))
    call([duration,manipulation],"Replace duration tier")
    result = call(manipulation,"Get resynthesis (overlap-add)").values[0].astype("float32")
    envelope = np.clip((curve[10:20]-np.mean(curve[10:20]))*.13,-1.5,1.5)
    gain = np.interp(np.arange(len(result)), (np.arange(10)+.5)*len(result)/10, 10**(envelope/20))
    return result * gain.astype("float32")


if __name__ == "__main__":
    from prepare import LAB
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", type=Path, default=LAB)
    fit(parser.parse_args().lab)
