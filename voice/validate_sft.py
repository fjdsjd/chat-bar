"""Paired, fixed-seed comparison via the mod's real worker and offline ASR."""
import argparse
import hashlib
import os
import json
import re
import statistics
import subprocess
from pathlib import Path
import sys

from benchmark import run, RUNTIME
from worker import configure, FINETUNE, PROFILE, CHECKPOINT

SFT = PROFILE.stem+"-sft"
CONTROL = PROFILE.stem+"-pretrained"
AXES = ("pitch","rate","energy","variation","ending")
TASKS = [
    (lang,text,dict(zip(AXES,values)))
    for lang,text in [("zh","亲爱的，你真的要选这一杯吗？"),("ja","ダーリン、本当にそのグラスでいいの？")]
    for values in [(-.65,-.5,-.65,-.7,-.65),(0,0,0,0,0),(.65,.6,.7,.6,.6)]
]
TASKS += [
    ("zh","你猜，我刚刚看了哪一杯？"),
    ("ja","ふふっ、私の番だね。"),
    ("zh","先别急，让我想一想。"),
    ("ja","次はどれを選ぶの？"),
    ("zh","小心点，这次我可不会输给你。"),
    ("ja","もう一杯、一緒に飲まない？"),
]


def distance(a,b):
    d=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        prev,d=d,[i]
        for j,y in enumerate(b,1):
            d.append(min(prev[j]+1,d[-1]+1,prev[j-1]+(x!=y)))
    return d[-1]


def summarize(folder, checkpoint=None):
    import numpy as np
    import soundfile as sf
    import parselmouth as pm
    samples=RUNTIME/"samples"/folder
    result=json.loads((samples/"benchmark.json").read_text("utf8"))
    output=json.loads((samples/"sensevoice.json").read_text("utf8"))
    records=result["results"]
    assert len(records)==len(TASKS)
    norm=lambda s:re.sub(r"\W","",s)
    for row,task in zip(records,TASKS):
        assert (row["language"],row["text"])==task[:2]
        assert row["checkpoint"]==(checkpoint or ("base" if folder==CONTROL else CHECKPOINT))
        row["heard"]=output[row["file"]]
        row["sha256"]=hashlib.sha256((samples/row["file"]).read_bytes()).hexdigest()
        row["errors"]=distance(norm(row["text"]),norm(row["heard"]))
        signal,sr=sf.read(samples/row["file"],dtype="float32")
        pitch=pm.Sound(signal,sampling_frequency=sr).to_pitch_ac(
            time_step=.01,pitch_floor=100,pitch_ceiling=680)
        freq=pitch.selected_array["frequency"]
        freq=freq[freq>0]
        row["median_f0_hz"]=round(float(np.median(freq)),1)
        row["dbfs"]=round(float(10*np.log10(np.mean(signal**2))),1)
    for lang in ("zh","ja","both"):
        subset=[r for r in records if lang=="both" or r["language"]==lang]
        count=sum(len(norm(r["text"])) for r in subset)
        errors=sum(r["errors"] for r in subset)
        result[lang]=dict(samples=len(subset),exact=sum(not r["errors"] for r in subset),
                          chars=count,edits=errors,cer=round(errors/count,4))
    times=[r["elapsed"] for r in records[1:]]
    result["wall_s"]=dict(first=records[0]["elapsed"],hot_median=statistics.median(times),
                          hot_min=min(times),hot_max=max(times),
                          warm_rtf=round(sum(times)/sum(r["duration"] for r in records[1:]),3))
    print(folder,result["both"],result["wall_s"],flush=True)
    return result


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--rescore",action="store_true")
    args=cli.parse_args()
    if not args.rescore:
        os.environ.pop("CHAT_BAR_TTS_BASELINE",None)
        run(SFT,TASKS)
        os.environ["CHAT_BAR_TTS_BASELINE"]="1"
        run(CONTROL,TASKS)
    subprocess.run([sys.executable,"-s","-u",str(Path(__file__).with_name("screen.py")),
                   SFT,CONTROL],check=True)
    configure()
    result={folder:summarize(folder) for folder in (SFT,CONTROL)}
    report=json.loads((FINETUNE/"report.json").read_text("utf8"))
    signature=report["checkpoint_sha256"]
    assert signature in (RUNTIME/"samples"/SFT/"process.log").read_text("utf8")
    assert hashlib.sha256((FINETUNE/"fanxuner-709.safetensors").read_bytes()).hexdigest()==signature
    result["checkpoint_sha256"]=signature
    for a,b in zip(result[SFT]["results"],result[CONTROL]["results"]):
        assert a["reference"]==b["reference"] and a["delivery"]==b["delivery"]
    result["different_wavs"]=sum(a["sha256"]!=b["sha256"] for a,b in
                zip(result[SFT]["results"],result[CONTROL]["results"]))
    (FINETUNE/"validation.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),"utf8")


if __name__=="__main__":
    main()
