"""Make a private, reusable Qwen prompt from the decoded Japanese voice files."""
import argparse
import hashlib
import json
from pathlib import Path

from worker import RUNTIME, MODEL, PROFILE, configure

if __package__:
    from .dev_paths import dev_path
else:
    from dev_paths import dev_path

LAB = dev_path("CHAT_BAR_VOICE_LAB", "sources/build-27229662")
KEYS = ("BAR_TALK_PHASE000_220_000", "BAR_TALK_PHASE010_080_000", "BATTLE_BOTTLE_PHASE000_110")


def digest(path):
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def collect(lab):
    import soundfile as sf
    import numpy as np
    from scipy.signal import resample_poly

    audio = lab / "audio-decoded/full-runtime-r2168"
    localized = (lab / "decoded-runtime/object-json/PUKEY_GODDESS_SHOT_TRICK-Windows.utoc/"
                 "PUKEY_GODDESS_SHOT_TRICK/Content/Bacchus/Text")
    with (audio / "results.jsonl").open(encoding="utf8") as fh:
        voices = {obj["name"]: obj for obj in map(json.loads, fh)
                  if obj["object_path"].startswith("/Game/Bacchus/Audio/Voice/")}
    refs = []
    for key in KEYS:
        table = "BarTalk" if key.startswith("BAR_TALK") else "Battle"
        data = localized / f"DA_LocalizeTextData_{table}.uasset/00000.json"
        props = json.loads(data.read_text("utf8"))["Properties"]
        ja_idx = props["Languages"].index("ja")
        [row] = [r for r in props["LocalizeTexts"] if r["Key"] == key]
        transcript = row["Texts"][ja_idx].replace("\n", "")
        obj = voices[key]
        [wav] = obj["outputs"]
        source = audio / wav["relative_path"]
        if (obj["source_format"] != "BINKA" or obj["status"] != "decoded_verified"
                or digest(source) != wav["sha256"] or obj["name"] != row["Key"]):
            raise ValueError(f"Source mismatch for {key}")
        y, rate = sf.read(source, dtype="float32")
        if rate != 48000 or y.ndim != 1 or not np.isfinite(y).all() or np.abs(y).max() >= 1:
            raise ValueError(f"Unexpected original audio format for {key}")
        wave = resample_poly(y, 1, 2)
        ref = RUNTIME / "references" / f"{key}.wav"
        ref.parent.mkdir(parents=True, exist_ok=True)
        sf.write(ref, wave, 24000, subtype="FLOAT")
        refs.append(dict(key=key, lang="ja", text=transcript, language_index=ja_idx,
                         object_path=obj["object_path"], source_build=lab.name,
                         table_path=data.relative_to(lab).as_posix(), table_sha256=digest(data),
                         binka_sha256=obj["source_sha256"], original_path=source.relative_to(lab).as_posix(),
                         original_wav_sha256=wav["sha256"], reference_sha256=digest(ref),
                         length=round(len(wave)/24000, 3)))
        print(key, transcript, flush=True)
    return refs


def encode(refs, model_path, profile):
    import torch
    from qwen_tts import Qwen3TTSModel
    from safetensors.torch import save_file
    import numpy as np
    import soundfile as sf
    torch.set_num_threads(4)
    model = Qwen3TTSModel.from_pretrained(str(model_path), device_map="cpu", dtype=torch.bfloat16,
                                         attn_implementation="sdpa", local_files_only=True)
    # The source is already at the encoder's native 24 kHz.
    model.model.speech_tokenizer.model.float()
    tensors = {}
    for i, ref in enumerate(refs):
        samples, rate = sf.read(RUNTIME / "references" / f"{ref['key']}.wav", dtype="float32")
        samples = np.pad(samples, (0, int(rate*0.2)))
        prompt, = model.create_voice_clone_prompt(ref_audio=(samples, rate), ref_text=ref["text"])
        tensors[f"speaker_{i}"] = prompt.ref_spk_embedding.detach().cpu().float().contiguous()
        tensors[f"codes_{i}"] = prompt.ref_code.detach().cpu().long().clone().contiguous()
        if not torch.isfinite(tensors[f"speaker_{i}"]).all():
            raise ValueError("Invalid embedding")
    vectors = torch.stack([tensors[f"speaker_{i}"] for i in range(len(refs))])
    unit = torch.nn.functional.normalize(vectors)
    centroid = torch.nn.functional.normalize(unit.mean(0), dim=0) * vectors.norm(dim=-1).mean()
    tensors["voice"] = centroid.contiguous()
    meta = dict(model=model_path.name, method="Qwen3-TTS prompt + normalized speaker centroid",
                reference_language="ja", size=centroid.numel(), refs=refs,
                speaker_cosine=(unit @ unit.T).tolist(), model_sha256=digest(model_path / "model.safetensors"))
    temp = profile.with_suffix(".tmp")
    save_file(tensors, temp, metadata={"model":model_path.name, "references":json.dumps(refs, ensure_ascii=False)})
    temp.replace(profile)
    meta["profile_sha256"] = digest(profile)
    profile.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf8")
    print(profile, meta["speaker_cosine"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", type=Path, default=LAB)
    parser.add_argument("--refs-only", action="store_true")
    args = parser.parse_args()
    configure()
    records = collect(args.lab)
    if not args.refs_only:
        encode(records, MODEL, PROFILE)
