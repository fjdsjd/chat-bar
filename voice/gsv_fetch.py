"""Download and pin the official V5 weights used for both training stages."""
from concurrent.futures import ThreadPoolExecutor
import json
import time
from pathlib import Path

import requests

from fetch_model import valid

ROOT = Path(__file__).resolve().parents[1]/".runtime/voice/gsv"
TARGET = ROOT/"GPT-SoVITS/GPT_SoVITS/pretrained_models"
ID = "lj1995/GPT-SoVITS"
REV = "8f8857563c040d542de108a2c18b0425abd6c9c5"


def fetch_manifest():
    manifest = ROOT/"weights.json"
    if not manifest.exists():
        r = requests.get("https://huggingface.co/api/models/"+ID+"/revision/"+REV+"?blobs=true",timeout=20)
        r.raise_for_status()
        manifest.write_bytes(r.content)
    data=json.loads(manifest.read_text("utf8"))
    if data["sha"]!=REV:
        raise ValueError("Unexpected GPT-SoVITS model revision")
    return data


def download(job):
    url, path, first, last, length = job
    if path.exists() and path.stat().st_size==last-first:
        return
    headers = {"Range":f"bytes={first}-{last-1}"} if length>last-first else {}
    for i in range(6):
        try:
            r=requests.get(url,headers=headers,timeout=(10,35))
            r.raise_for_status()
            if len(r.content)!=last-first:
                raise ValueError("Unexpected range length")
            path.write_bytes(r.content)
            print(path.name,round(len(r.content)/1024**2,1),flush=True)
            return
        except Exception as error:
            print(type(error).__name__,path.name,str(error)[:70],flush=True)
            if i==5:
                raise
            time.sleep(1+i)


def main():
    manifest=fetch_manifest()
    base="https://huggingface.co/"+ID+"/resolve/"+manifest["sha"]+"/"
    chunk=8*1024**2
    with ThreadPoolExecutor(max_workers=8) as pool:
        for meta in sorted(manifest["siblings"],key=lambda m:("s1v3" not in m["rfilename"],"vocoder" not in m["rfilename"],"turbo" not in m["rfilename"])):
            name=meta["rfilename"]
            if not name.startswith(("gsv-v5-pretrained/","s1v3.ckpt","chinese-hubert-base/")):
                continue
            path=TARGET/name
            if valid(path,meta):
                continue
            path.parent.mkdir(parents=True,exist_ok=True)
            size=meta["size"]
            jobs=[(base+name,Path(str(path)+f".{i}.part"),i,min(i+chunk,size),size)
                  for i in range(0,size,chunk)]
            list(pool.map(download,jobs))
            pending=Path(str(path)+".pending")
            with pending.open("wb") as f:
                for job in jobs:
                    f.write(job[1].read_bytes())
            if not valid(pending,meta):
                raise ValueError(f"Digest mismatch {name}")
            pending.replace(path)
            for job in jobs:
                job[1].unlink()
            print("Verified",name,flush=True)


if __name__=="__main__":
    main()
