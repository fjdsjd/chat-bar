"""Local paths and guarded model loading for GPT-SoVITS V5 and v2Pro."""
from pathlib import Path
import os
import json
import sys

from worker import RUNTIME, configure
from prepare import LAB, digest
from fetch_model import valid

ROOT=RUNTIME/"gsv"
REPO=ROOT/"GPT-SoVITS"
GSV=REPO/"GPT_SoVITS"
WEIGHTS=GSV/"pretrained_models"
DATA=ROOT/"data"
HUBERT=WEIGHTS/"chinese-hubert-base"
T2S=WEIGHTS/"s1v3.ckpt"
V5=WEIGHTS/"gsv-v5-pretrained"
GEN={"v5turbo":V5/"s2Gv5turbo.pth","v5dev":V5/"s2Gv5dev.pth",
     "v2Pro":WEIGHTS/"v2Pro/s2Gv2Pro.pth"}
S2D=WEIGHTS/"v2Pro/s2Dv2Pro.pth"
CATALOG=RUNTIME/"prosody.json"
SOURCES={r["key"]:r for r in json.loads(CATALOG.read_text("utf8"))["rows"]}
assert len(SOURCES)==709


def setup():
    configure()
    sys.path[:0]=list(map(str,[ROOT/"site",GSV,REPO]))
    os.environ.update(version="v2",TORCH_HOME=str(ROOT/"cache"),HF_HOME=str(ROOT/"hf"))
    import torch
    torch.set_num_threads(3)
    torch.manual_seed(19791)
    torch.set_float32_matmul_precision("high")


def check(path):
    meta=json.loads((ROOT/"weights.json").read_text("utf8"))
    entry,=[x for x in meta["siblings"] if WEIGHTS/x["rfilename"]==path]
    if not valid(path,entry):
        raise ValueError(f"Failed official digest validation: {path.name}")


def official(path):
    import torch
    check(path)
    return torch.load(path,map_location="cpu",weights_only=True)


def get_generator(version):
    from module.models import SynthesizerTrn,SynthesizerTrnV3
    cls=SynthesizerTrn if version=="v2Pro" else SynthesizerTrnV3
    ck=official(GEN[version])
    cfg=json.loads((GSV/"configs/s2.json").read_text("utf8"))
    if version=="v2Pro":
        # The v2Pro speaker embedding uses the official 1024-channel projection.
        cfg["model"].update(ck["config"]["model"])
    cfg["model"]["version"]=version
    cfg["version"]=version
    cfg["name"]="fanxuner"
    net=cls(1025,32,n_speakers=300,**cfg["model"])
    mismatch=net.load_state_dict(ck["weight"],strict=False)
    print("S2G pretrained",str(mismatch)[:180],flush=True)
    assert not mismatch.unexpected_keys and not any(not name.startswith("enc_q.") for name in mismatch.missing_keys)
    return net,cfg


def phones():
    from text import cleaned_text_to_sequence
    lines=(DATA/"2-name2text.txt").read_text("utf8").splitlines()
    result={}
    for row in lines:
        filename,syms,*_=row.split("\t")
        result[filename.removesuffix(".wav")]=cleaned_text_to_sequence(syms.split(),"v2")
    assert set(result)==set(SOURCES) and all(result.values()),len(result)
    return result


def semantics():
    lines=(DATA/"6-name2semantic.tsv").read_text("utf8").splitlines()[1:]
    out={name.removesuffix(".wav"):list(map(int,tokens.split())) for name,tokens in
         (line.split("\t") for line in lines)}
    assert set(out)==set(SOURCES) and all(out.values())
    return out


def update(stage,metrics,filename):
    report_path=ROOT/"report.json"
    report=json.loads(report_path.read_text("utf8")) if report_path.exists() and stage!="s1v3" else {
        "clips":709,"sources_sha256":digest(CATALOG),"checkpoints":{},
        "phones_sha256":digest(DATA/"2-name2text.txt"),
        "semantic_sha256":digest(DATA/"6-name2semantic.tsv"),
        "source_commit":"6d51ffceafbf240145619af4c92408a6e54b7924"}
    assert report["phones_sha256"]==digest(DATA/"2-name2text.txt")
    assert report["semantic_sha256"]==digest(DATA/"6-name2semantic.tsv")
    report[stage]=metrics
    report["checkpoints"][filename]=digest(ROOT/filename)
    tmp=ROOT/"report.pending"
    tmp.write_text(json.dumps(report,indent=2,ensure_ascii=False),"utf8")
    tmp.replace(report_path)
