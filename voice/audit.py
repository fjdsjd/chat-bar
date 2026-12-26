"""Offline validation of source alignment, learned prompts and measured samples."""
import json
import re
import wave

from worker import ROOT, RUNTIME, configure
from prepare import digest


def audit_finetune(model, directory):
    """Check every supervised clip and compare saved weights to the base tensor by tensor."""
    import torch
    from safetensors import safe_open
    torch.set_num_threads(2)
    folder=RUNTIME/directory
    training=json.loads((folder/"report.json").read_text("utf8"))
    coverage=[json.loads(line) for line in (folder/"coverage.jsonl").read_text("utf8").splitlines()]
    original={r["key"]:r for r in model.rows}
    assert len(coverage)==len(original)==709 and {r["key"] for r in coverage}==set(original)
    epochs=training["selected_epochs"]
    with safe_open(folder/"codes.safetensors",framework="pt",device="cpu") as bank:
        assert set(bank.keys())==set(original)
        assert training["codes_sha256"]==digest(folder/"codes.safetensors")
        assert bank.metadata()["source_sha256"]==model.signature
        for row in coverage:
            source=original[row["key"]]
            assert row["wav_sha256"]==source["sha256"]
            assert bank.get_slice(row["key"]).get_shape()==[row["frames"],16]
            assert row["text_conditioned"]==bool(source["text"])
            assert row["loss_positions"]==row["frames"]+1-(0 if source["text"] else 3)>0
            assert len(row["updates"])==epochs and all(i>0 for i in row["updates"])
    assert sum(r["loss_positions"] for r in coverage)==training["supervised_positions"]
    base=RUNTIME/training["model"]/"model.safetensors"
    checkpoint=folder/"fanxuner-709.safetensors"
    assert digest(checkpoint)==training["checkpoint_sha256"]
    assert digest(base)==training["base_sha256"]
    changed=0
    total=0
    with safe_open(checkpoint,framework="pt",device="cpu") as tuned, \
         safe_open(base,framework="pt",device="cpu") as old, \
         safe_open(folder/"adapter.safetensors",framework="pt",device="cpu") as lora:
        assert tuned.metadata()["coverage_sha256"]==digest(folder/"coverage.jsonl")
        assert tuned.metadata()==lora.metadata() and len(tuned.keys())==9
        for key in tuned.keys():
            weight=tuned.get_tensor(key)
            ref=old.get_tensor("talker."+key)
            diff=int((weight!=ref).sum())
            assert diff==training["updates"][key]["changed"]>0
            a=lora.get_tensor(key+".A")
            b=lora.get_tensor(key+".B")
            expected=(ref.float()+float(lora.metadata()["lora_scale"])*(b@a)).bfloat16()
            # CPU vs GPU matrix multiplication may round differently at BF16 boundaries.
            assert (weight!=expected).sum()<weight.numel()*1e-4
            total+=weight.numel()
            changed+=diff
    return dict(epochs=epochs,clips=len(coverage),audio_only=training["audio_only"],
                supervised_positions=training["supervised_positions"],trainable=training["trainable_params"],
                merged_matrices=9,changed_values=changed,total_values=total,
                checkpoint_sha256=training["checkpoint_sha256"])


def audit():
    configure()
    from performance import AXES, Performance
    import numpy as np
    from safetensors import safe_open
    table = {}
    source = ROOT / "story/.extract/story.jsonl"
    with source.open(encoding="utf8") as fh:
        for obj in map(json.loads,fh):
            if obj["type"]!="LocalizeTextData":
                continue
            props=obj["properties"]
            ja=props["Languages"].index("ja")
            for entry in props["LocalizeTexts"]:
                if entry.get("Key") and entry.get("Texts"):
                    table[(obj["path"].split(".")[-1],entry["Key"])]=entry["Texts"][ja].replace("\n","")
    model=Performance()
    mapped=[row for row in model.rows if row["table"]]
    assert all(table[(row["table"],row["key"])]==row["text"] for row in mapped)
    assert all(row["text"] and row["table"] for row in model.rows if not row["excluded"])
    assert set(model.codes)=={row["key"] for row in model.rows if not row["excluded"]}
    report=dict(clip_count=len(model.rows),seconds=round(sum(r["duration"] for r in model.rows),2),
                catalog_sha256=model.signature,source_build="27229662",
                alignment=dict(current_index_sha256=digest(source),matched_ja=len(mapped),
                               unmapped=len(model.rows)-len(mapped),usable_prompts=len(model.codes)),
                models=[],human_listening=False)
    for size,name in [("0.6B","fanxuner06"),("1.7B","fanxuner17")]:
        base = "Qwen3-TTS-12Hz-"+size+"-Base"
        profile=json.loads((RUNTIME/(name+".json")).read_text("utf8"))
        assert profile["model_sha256"]==digest(RUNTIME/base/"model.safetensors")
        assert profile["profile_sha256"]==digest(RUNTIME/(name+".safetensors"))
        assert digest(RUNTIME/base/"speech_tokenizer/model.safetensors")=="836b7b357f5ea43e889936a3709af68dfe3751881acefe4ecf0dbd30ba571258"
        speakers=RUNTIME/(base+"-speakers.safetensors")
        with safe_open(speakers,framework="pt",device="cpu") as bank:
            assert set(bank.keys())==set(model.keys)|{"centroid"}
            assert bank.metadata()["catalog_sha256"]==model.signature
            assert bank.metadata()["model"]==base
        folder=RUNTIME/"samples"/(name+"-continuous")
        measured=json.loads((folder/"comparison.json").read_text("utf8"))
        asr=json.loads((folder/"sensevoice.json").read_text("utf8"))
        samples=measured["results"]
        assert len(samples)==6
        warm=[s["generated_s"] for s in samples[1:]]
        mismatches=[]
        for item in samples:
            file=item["file"]
            language=file[:2]
            row,codes,goal,curve=model.choose(item["text"],language,item["delivery"],None)
            assert item["reference"]==row["key"] and np.isfinite(curve).all()
            assert item["codes"]==(language=="ja")
            if re.sub(r"\W","",asr[file])!=re.sub(r"\W","",item["text"]):
                mismatches.append(dict(file=file,expected=item["text"],asr=asr[file]))
            with wave.open(str(folder/file),"rb") as wav:
                assert wav.getframerate()==24000 and wav.getnchannels()==1 and wav.getsampwidth()==2
                signal=np.frombuffer(wav.readframes(wav.getnframes()),"<i2")
                assert 2000<max(np.abs(signal))<32767 and len(signal)>12000
        report["models"].append(dict(model=base,model_sha256=profile["model_sha256"],
                    profile_sha256=profile["profile_sha256"],speaker_bank_sha256=digest(speakers),
                    model_startup_s=measured["startup"],first_s=samples[0]["generated_s"],
                    warm_min_s=min(warm),warm_max_s=max(warm),gpu_tensor_peak_MiB=max(s["gpu_peak_MiB"] for s in samples),
                    samples=len(samples),asr_mismatches=mismatches))
    # Check missing/invalid values, continuous interpolation and story priors.
    for i in range(129):
        command={k:np.sin(.1*i+j) for j,k in enumerate(AXES)}
        row,codes,goal,curve=model.choose("テスト","ja",command,model.rows[i]["key"])
        assert np.isfinite(curve).all() and row["key"] in model.codes
        assert codes.shape[1]==16 and (np.abs(goal)<=1).all()
    _,_,goal,_=model.choose("テスト","ja",{"rate":float("nan"),"pitch":10},None)
    assert goal[0]==1 and goal[1]==0
    for folder in ("finetune","finetune17"):
        report[folder]=audit_finetune(model,folder)
    (RUNTIME/"audit.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),"utf8")
    print(json.dumps(report,ensure_ascii=False))


if __name__=="__main__":
    audit()
