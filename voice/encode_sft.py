"""Encode all original, unpadded soundwaves into 12 Hz autoregressive targets."""
import argparse
from pathlib import Path
import json
import time
from worker import configure, RUNTIME, MODEL, FINETUNE
from prepare import LAB, digest

DEST = FINETUNE
BASE = MODEL


def encode(lab):
    configure()
    import torch
    import soundfile as sf
    import numpy as np
    from scipy.signal import resample_poly
    from safetensors.torch import save_file
    from qwen_tts import Qwen3TTSTokenizer
    torch.set_num_threads(3)
    torch.cuda.set_per_process_memory_fraction(.42)
    DEST.mkdir(exist_ok=True)
    catalog = RUNTIME/"prosody.json"
    rows = sorted(json.loads(catalog.read_text("utf8"))["rows"], key=lambda r:r["duration"])
    assert len(rows)==709
    targets={}
    model=Qwen3TTSTokenizer.from_pretrained(str(BASE/"speech_tokenizer"),device_map="cuda:0",
                                             dtype=torch.float32,local_files_only=True)
    model.model.decoder=None
    torch.cuda.empty_cache()
    before=time.monotonic()
    i=0
    while i<len(rows):
        # Keep the encoded frames at the original duration. Right padding is
        # masked out, unlike the silence tail intentionally used by ICL prompts.
        batch=rows[i:i+(3 if rows[i]["duration"]<8 else 1)]
        wavs=[]
        for r in batch:
            path=lab/r["source"]
            assert digest(path)==r["sha256"]
            y,sr=sf.read(path,dtype="float32")
            assert sr==48000
            if y.ndim>1:
                y=y.mean(axis=1)
            y=resample_poly(y,1,2)
            wavs.append(y/max(1.,float(np.abs(y).max())))
        code=model.encode(wavs,sr=24000).audio_codes
        for row,c in zip(batch,code,strict=True):
            assert c.shape[1]==16 and abs(len(c)*.08-row["duration"])<.09
            targets[row["key"]]=c.short().cpu().contiguous()
        if i//60!=(i+len(batch))//60 or not i:
            print(len(targets),round(time.monotonic()-before,2),int(torch.cuda.max_memory_allocated()/2**20),flush=True)
            torch.cuda.empty_cache()
        i+=len(batch)
    assert len(targets)==709
    temp=DEST/"codes.pending"
    save_file(targets,temp,metadata={"source_sha256":digest(catalog),"codec_sha256":digest(BASE/"speech_tokenizer/model.safetensors")})
    temp.replace(DEST/"codes.safetensors")
    print("done",len(targets),sum(len(code) for code in targets.values()),flush=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--lab",type=Path,default=LAB)
    encode(cli.parse_args().lab)
