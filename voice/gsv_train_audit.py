"""Independent CPU checks for the finalized GPT-SoVITS training coverage."""
from collections import Counter
import json
from pathlib import Path
from zipfile import ZipFile

from gsv_common import SOURCES, ROOT, DATA, T2S, S2D, GEN, WEIGHTS, HUBERT, V5, digest, check, semantics


def rows(path):
    with path.open(encoding="utf8") as stream:
        data=[json.loads(line) for line in stream]
    assert len(data)==709
    result={r["key"]:r for r in data}
    assert set(result)==set(SOURCES)
    return result


def audit():
    report=json.loads((ROOT/"report.json").read_text("utf8"))
    meta=json.loads((DATA/"alignment.json").read_text("utf8"))
    codecs=json.loads((DATA/"codec-comparison.json").read_text("utf8"))
    ids=semantics()
    phones=rows(DATA/"train.jsonl")
    assert report["phones_sha256"]==meta["hashes"]["2-name2text.txt"]==digest(DATA/"2-name2text.txt")
    assert meta["hashes"]["train.jsonl"]==digest(DATA/"train.jsonl")
    assert report["semantic_sha256"]==digest(DATA/"6-name2semantic.tsv")
    assert meta["phone_count"]==sum(p["nphones"] for p in phones.values())==29996 and not meta["unknown"]
    assert all(phones[k]["sha256"]==r["sha256"] for k,r in SOURCES.items())
    for p in (T2S,S2D,*GEN.values(),HUBERT/"pytorch_model.bin",V5/"vocoder.pth",
              WEIGHTS/"sv/pretrained_eres2netv2w24s4ep4.ckpt"):
        check(p)
    targets={"s1v3":"fanxuner.ckpt",**{v:f"fanxuner-{v.lower()}.pth" for v in GEN}}
    counts=Counter(t for seq in ids.values() for t in seq)
    output=dict(clips=len(phones),waveforms=len(set(x["sha256"] for x in phones.values())),
                phones=meta["phone_count"],unknown=0,semantic_frames=sum(counts.values()),
                active_symbols=len(counts),code_frequency=dict(sorted(counts.items())),
                source_list_sha256=meta["hashes"]["train.jsonl"],networks={})
    for v,name in targets.items():
        stage=report[v]
        file=ROOT/name
        assert digest(file)==report["checkpoints"][name]
        with ZipFile(file) as z:
            assert z.testzip() is None
        key="s1" if v=="s1v3" else v.lower()
        used=rows(ROOT/f"coverage-{key}.jsonl")
        assert all(used[k]["wav_sha256"]==SOURCES[k]["sha256"] for k in used)
        assert stage["changed"]>0
        if v=="s1v3":
            for k,item in used.items():
                assert item["codes"]==len(ids[k]) and item["phones"]==phones[k]["nphones"]
                assert len(item["updates"])==stage["epochs"] and all(i>0 for i in item["updates"])
            assert all(m["clips"]==709 and m["grad_norm_sum"]>0 for m in stage["training"])
        else:
            assert stage["training"]["clips"]==709 and stage["pretrained"]==digest(GEN[v])
            assert codecs[v]["same_nearest_centroid"]==1024 and codecs[v]["different_tokens"]==0
            assert digest(DATA/f"6-name2semantic-{v}.tsv")==report["semantic_sha256"]
            if v=="v2Pro":
                for k,row in used.items():
                    assert 0<=row["offset"]<=row["full_frames"]-row["length"]
                    assert row["speaker_sha256"]==digest(DATA/"7-sv_cn"/(k+".wav.pt"))
                assert stage["training"]["generator_gradient"]>0 and stage["training"]["discriminator_gradient"]>0
            else:
                for k,row in used.items():
                    assert sum(p["frames"] for p in row["updates"])==len(ids[k])*4
                    assert all(p["step"]>0 for p in row["updates"])
                assert stage["training"]["grad_norm_sum"]>0 and stage["projections"]==88
        output["networks"][v]=dict(file=name,clips=len(used),changed=stage["changed"],
            sha256=report["checkpoints"][name],coverage_sha256=digest(ROOT/f"coverage-{key}.jsonl"))
    (ROOT/"training-audit.json").write_text(json.dumps(output,indent=2),"utf8")
    print("All source keys, gradient records, semantic sequences, and checkpoint hashes verified.",
          output["networks"],flush=True)


if __name__=="__main__":
    audit()
