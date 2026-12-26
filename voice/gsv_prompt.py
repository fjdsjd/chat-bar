"""Precompute the upstream, silence-padded inference prompts independently of training."""
from concurrent.futures import ThreadPoolExecutor
import time
import json
from gsv_common import DATA, SOURCES, GEN, HUBERT, official, setup, check, digest


def sample(k):
    import soundfile as sf
    import numpy as np
    from scipy.signal import resample_poly
    path=DATA/"wavs"/(k+".wav")
    assert digest(path)==SOURCES[k]["sha256"]
    y,sr=sf.read(path,dtype="float32")
    assert sr==48000
    if y.ndim>1:
        y=y.mean(axis=1)
    # Upstream TTS._set_prompt_semantic appends 0.3 * output sample rate
    # samples to 16 kHz input. For the 32 kHz config that is 9600 zeros.
    return k,np.pad(resample_poly(y,1,3),(0,int(32000*.3)))


def prepare():
    setup()
    import torch
    from transformers import HubertModel
    from module.quantize import ResidualVectorQuantizer
    check(HUBERT/"pytorch_model.bin")
    encoder=HubertModel.from_pretrained(str(HUBERT),local_files_only=True).eval().half().cuda()
    weights=official(GEN["v2Pro"])["weight"]
    projection=torch.nn.Conv1d(768,768,2,stride=2)
    quantizer=ResidualVectorQuantizer(dimension=768,n_q=1,bins=1024)
    for net,prefix in [(projection,"ssl_proj."),(quantizer,"quantizer.")]:
        net.load_state_dict({k[len(prefix):]:v for k,v in weights.items() if k.startswith(prefix)})
        net.eval().cuda()
    del weights
    start=time.monotonic()
    out=["item_name\tsemantic_audio"]
    with torch.no_grad(),ThreadPoolExecutor(max_workers=3) as reader:
        for i,(key,y) in enumerate(reader.map(sample,SOURCES),1):
            x=torch.from_numpy(y).unsqueeze(0).cuda()
            features=encoder(x.half()).last_hidden_state.transpose(1,2).float()
            assert torch.isfinite(features).all(),key
            _,codes,*_=quantizer(projection(features))
            indices=codes[0,0].tolist()
            out.append(key+".wav\t"+" ".join(map(str,indices)))
            if i%100==0 or i==1:
                print(i,round(time.monotonic()-start,2),flush=True)
    assert len(out)==710
    dest=DATA/"prompt-padded.tsv"
    dest.write_text("\n".join(out)+"\n","utf8")
    print("Verified prompts",len(out)-1,digest(dest),flush=True)


if __name__=="__main__":
    prepare()
