"""Measure the original Japanese performance and encode a local prompt bank."""
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import argparse
import json
import re
import sys

from worker import configure, RUNTIME, MODEL
from prepare import LAB, digest

CATALOG = RUNTIME / "prosody.json"
BANK = RUNTIME / "performances.safetensors"


def setup():
    configure()
    sys.path.insert(0, str(RUNTIME / "metrics"))


def original_files(lab):
    data = lab / ("decoded-runtime/object-json/PUKEY_GODDESS_SHOT_TRICK-Windows.utoc/"
                  "PUKEY_GODDESS_SHOT_TRICK/Content/Bacchus/Text")
    text = {}
    for path in data.glob("*/00000.json"):
        props = json.loads(path.read_text("utf8"))["Properties"]
        ja = props["Languages"].index("ja")
        for row in props["LocalizeTexts"]:
            if row.get("Key") and row.get("Texts"):
                text[row["Key"]] = (row["Texts"][ja].replace("\n", ""), path.parent.stem, ja)
    decoded = lab / "audio-decoded/full-runtime-r2168"
    with (decoded / "results.jsonl").open(encoding="utf8") as fh:
        for obj in map(json.loads, fh):
            if not obj["object_path"].startswith("/Game/Bacchus/Audio/Voice/"):
                continue
            key = obj["name"]
            utterance, table, lang_idx = text.get(key, ("", None, None))
            [wave] = obj["outputs"]
            assert obj["status"] == "decoded_verified" and obj["source_format"] == "BINKA"
            yield (lab, dict(key=key, text=utterance, table=table, ja_index=lang_idx,
                             source=(decoded/wave["relative_path"]).relative_to(lab).as_posix(),
                             sha256=wave["sha256"], binka_sha256=obj["source_sha256"]))


def features(job):
    import parselmouth
    import numpy as np
    import soundfile as sf
    lab, item = job
    path = lab / item["source"]
    if digest(path) != item["sha256"]:
        raise RuntimeError(item["key"])
    y, sr = sf.read(path, dtype="float64")
    if y.ndim > 1:
        y = y.mean(axis=1)
    speech = parselmouth.Sound(y, sampling_frequency=sr)
    pitch = speech.to_pitch_ac(time_step=.01, pitch_floor=100, pitch_ceiling=680)
    hz = pitch.selected_array["frequency"]
    f0 = hz[hz > 0]
    # Median pitch, central 80% range, ending vs preceding 200 ms and phrase contour.
    if len(f0) >= 10:
        lo, middle, hi = np.percentile(f0, (10,50,90))
        span = 12*np.log2(hi/lo)
        end = 12*np.log2(np.median(f0[-10:]) / np.median(f0[-30:-10] if len(f0)>10 else f0))
        curve = [int(np.median(part)) for part in np.array_split(f0, 10)]
    else:
        middle, span, end, curve = 0., 0., 0., []
    block = sr//100
    rms = np.sqrt((y[:len(y)//block*block].reshape(-1,block)**2).mean(1))
    active = rms > max(.006, np.percentile(rms, 95) * .045)
    duration = len(y)/sr
    body = re.sub(r"[^ぁ-んァ-ヿ一-鿿A-Za-z0-9]", "", item["text"])
    rate = len(body)/duration
    flags = []
    if not item["text"]:
        flags.append("unmapped")
    if len(body) < 6 or rate<1.35 or rate>8 or re.search(r"[<>{}]", item["text"]):
        flags.append("low_text_alignment")
    if not 1.6 <= duration <= 9.0:
        flags.append("duration")
    if len(f0) < 55 or len(f0)/max(1,len(hz)) < .26 or not 150 <= middle <= 510:
        flags.append("sparse_voicing")
    if np.mean(np.abs(y)>=1) > .002:
        flags.append("peak_overload")
    item.update(duration=round(duration,3), f0=round(float(middle),1), span_st=round(float(span),2),
                ending_st=round(float(end),2), f0_curve=curve, voiced=round(len(f0)/max(1,len(hz)),3),
                peak=round(float(np.max(np.abs(y))),4),
                dbfs=round(float(10*np.log10(np.mean(y**2)+1e-10)),2),
                pause_ratio=round(float(1-active.mean()),3), chars_per_s=round(rate,2),
                excluded=flags)
    return item


def measure(lab):
    inputs = list(original_files(lab))
    with ProcessPoolExecutor(max_workers=4, initializer=setup) as ex:
        rows = list(ex.map(features, inputs, chunksize=8))
    valid = [r for r in rows if not r["excluded"]]
    print(f"{len(rows)} originals measured, {len(valid)} usable spoken prompts")
    print(Counter(flag for row in rows for flag in row["excluded"]))
    output = dict(source_build=lab.name, language="ja", voice_directory="/Game/Bacchus/Audio/Voice",
                  count=len(rows), eligible=len(valid), rows=rows)
    CATALOG.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf8")


def encode(lab):
    import torch
    import numpy as np
    import soundfile as sf
    from qwen_tts import Qwen3TTSTokenizer
    from scipy.signal import resample_poly
    from safetensors.torch import save_file
    torch.set_num_threads(3)
    rows = json.loads(CATALOG.read_text(encoding="utf8"))["rows"]
    keep = sorted([r for r in rows if not r["excluded"]], key=lambda row: row["duration"])
    model_dir = MODEL / "speech_tokenizer"
    model = Qwen3TTSTokenizer.from_pretrained(str(model_dir), device_map="cuda:0",
                                              dtype=torch.float32, local_files_only=True)
    bank = {}
    for begin in range(0, len(keep), 4):
        batch = keep[begin:begin+4]
        waves = []
        for row in batch:
            path = lab / row["source"]
            if digest(path) != row["sha256"]:
                raise RuntimeError("Source changed: " + row["key"])
            y,sr = sf.read(path, dtype="float32")
            if y.ndim > 1:
                y = y.mean(axis=1)
            assert sr==48000
            y = resample_poly(y,1,2)
            waves.append(np.pad(y/max(1.,abs(y).max()), (0,4800)))
        codes = model.encode(waves,sr=24000).audio_codes
        for row, code in zip(batch,codes,strict=True):
            assert code.shape[1] == 16 and abs(len(code)*.08-row["duration"]-.2)<.1
            bank[row["key"]] = code.cpu().short().contiguous()
        if begin%64==0:
            print("Encoded",len(bank),"/",len(keep),flush=True)
            torch.cuda.empty_cache()
    temp = BANK.with_suffix(".tmp")
    save_file(bank, temp, metadata=dict(catalog_sha256=digest(CATALOG),
                                      codec_sha256=digest(model_dir/"model.safetensors")))
    temp.replace(BANK)
    print("Verified", len(bank), digest(BANK))


def speakers(lab):
    """Extract both models' speaker features for each original in one pass."""
    import torch
    import numpy as np
    import soundfile as sf
    from safetensors import safe_open
    from safetensors.torch import save_file
    from scipy.signal import resample_poly
    from qwen_tts.core.models.configuration_qwen3_tts import Qwen3TTSSpeakerEncoderConfig
    from qwen_tts.core.models.modeling_qwen3_tts import Qwen3TTSSpeakerEncoder,mel_spectrogram
    torch.set_num_threads(3)
    configs = {}
    for model in RUNTIME.glob("Qwen3-TTS-12Hz-*-Base"):
        config = json.loads((model/"config.json").read_text("utf8"))
        encoder = Qwen3TTSSpeakerEncoder(Qwen3TTSSpeakerEncoderConfig(**config["speaker_encoder_config"]))
        with safe_open(model/"model.safetensors",framework="pt",device="cpu") as file:
            state = {k.removeprefix("speaker_encoder."):file.get_tensor(k)
                     for k in file.keys() if k.startswith("speaker_encoder.")}
            encoder.load_state_dict(state)
        configs[model.name]=(encoder.to("cuda:0").eval(),{})
    records = json.loads(CATALOG.read_text("utf8"))["rows"]
    rows = sorted(records,key=lambda r:r["duration"])
    with torch.inference_mode():
        for begin in range(0,len(rows),6):
            batch = rows[begin:begin+6]
            arrays = []
            for row in batch:
                path=lab/row["source"]
                if digest(path)!=row["sha256"]:
                    raise RuntimeError(row["key"])
                y,sr=sf.read(path,dtype="float32")
                assert sr==48000
                if y.ndim>1:
                    y=y.mean(axis=1)
                y=resample_poly(y,1,2)
                arrays.append(y/max(1.,abs(y).max()))
            length=max(map(len,arrays))
            audio=np.stack([np.pad(y,(0,length-len(y))) for y in arrays])
            mels=mel_spectrogram(torch.from_numpy(audio),1024,128,24000,256,1024,0,12000).transpose(1,2)
            mels=mels.to("cuda:0")
            for name,(encoder,bank) in configs.items():
                matrix=encoder(mels).cpu()
                if not torch.isfinite(matrix).all():
                    raise RuntimeError("Invalid speaker vector")
                for row,vec in zip(batch,matrix,strict=True):
                    bank[row["key"]]=vec.clone()
            if begin%120==0:
                print("Speaker features",begin,"/",len(rows),flush=True)
                torch.cuda.empty_cache()
    for name,(encoder,bank) in configs.items():
        valid=torch.stack([bank[r["key"]] for r in records if not r["excluded"]])
        unit=torch.nn.functional.normalize(valid)
        mean=torch.nn.functional.normalize(unit.mean(0),dim=0)
        bank["centroid"]=mean*valid.norm(dim=1).median()
        target=RUNTIME/(name+"-speakers.safetensors")
        temp=target.with_suffix(".pending")
        save_file(bank,temp,metadata={"catalog_sha256":digest(CATALOG),"model":name})
        temp.replace(target)
        print(name,len(rows),digest(target),flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", type=Path, default=LAB)
    parser.add_argument("--stage", choices=["measure","encode","speakers","all"], default="all")
    opts = parser.parse_args()
    setup()
    if opts.stage in ("all","measure"):
        measure(opts.lab)
    if opts.stage in ("all","encode"):
        encode(opts.lab)
    if opts.stage in ("all","speakers"):
        speakers(opts.lab)
