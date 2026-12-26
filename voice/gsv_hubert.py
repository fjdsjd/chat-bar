"""Build GPT-SoVITS v2 targets from hash-checked, original Japanese recordings."""
import time
from concurrent.futures import ThreadPoolExecutor
from gsv_common import DATA, HUBERT, LAB, SOURCES, setup, check, digest


def audio(k):
    import numpy as np
    from scipy.signal import resample_poly
    import soundfile as sf
    row=SOURCES[k]
    path=LAB/row["source"]
    assert digest(path)==row["sha256"]
    y,sr=sf.read(path,dtype="float32")
    assert sr==48000
    if y.ndim>1:
        y=y.mean(axis=1)
    y=resample_poly(y,2,3)
    peak=float(np.max(np.abs(y)))
    assert 0<peak<2.2
    # Keep the same blend of original level and peak normalization as
    # prepare_datasets/2-get-hubert-wav32k.py, including HuBERT input gain.
    y=y*(0.475/peak+0.5)
    sf.write(DATA/"5-wav32k"/(k+".wav"),np.clip(y,-.99996,.99996),32000,subtype="PCM_16")
    return k,resample_poly(y*1145.14,1,2)


def prepare():
    setup()
    import torch
    from transformers import HubertModel
    from safetensors.torch import save_file
    for path in ("config.json","preprocessor_config.json","pytorch_model.bin"):
        check(HUBERT/path)
    target=DATA/"4-cnhubert"
    target.mkdir(exist_ok=True,parents=True)
    (DATA/"5-wav32k").mkdir(exist_ok=True)
    model=HubertModel.from_pretrained(str(HUBERT),local_files_only=True).cuda().eval()
    start=time.monotonic()
    frames=0
    with ThreadPoolExecutor(max_workers=3) as reader,torch.no_grad():
        for i,(k,signal) in enumerate(reader.map(audio,SOURCES),1):
            x=torch.from_numpy(signal).unsqueeze(0).cuda()
            with torch.autocast("cuda",dtype=torch.bfloat16):
                feat=model(x).last_hidden_state.transpose(1,2)
            feat=feat.half().cpu().contiguous()
            assert feat.size(1)==768 and torch.isfinite(feat).all()
            save_file({"ssl":feat},target/(k+".safetensors"),metadata={"sha256":SOURCES[k]["sha256"]})
            frames+=feat.size(-1)
            if i%50==0 or i==1:
                print(i,frames,round(time.monotonic()-start,1),flush=True)
    print("Complete",i,frames,round(time.monotonic()-start,1),flush=True)


if __name__=="__main__":
    prepare()
