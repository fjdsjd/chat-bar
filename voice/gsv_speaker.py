"""Extract all 709 original V2 Pro speaker embeddings, using the official ERes2NetV2."""
from pathlib import Path
import os, json, sys, time
from gsv_common import GSV, WEIGHTS, REPO, DATA, SOURCES, check, setup, digest

def main():
    setup()
    import torch
    import soundfile as sf
    import torchaudio
    device='cuda' if '--cuda' in sys.argv else 'cpu'
    os.chdir(REPO)
    from sv import SV
    sv_path=WEIGHTS/'sv/pretrained_eres2netv2w24s4ep4.ckpt'
    print('Waiting for verified weights',device,flush=True)
    for i in range(600):
        if sv_path.is_file(): break
        time.sleep(2)
    check(sv_path)
    target=DATA/'7-sv_cn'
    target.mkdir(exist_ok=True)
    resample=torchaudio.transforms.Resample(32000,16000)
    model=SV(device,False)
    start=time.monotonic()
    summary={'model':digest(sv_path),'shape':[1,20480],'device':device,'files':{}}
    with torch.inference_mode():
        for i,k in enumerate(SOURCES,1):
            file=target/(k+'.wav.pt')
            if file.exists():
                vec=torch.load(file,map_location='cpu',weights_only=True)
            else:
                x,sr=sf.read(DATA/'5-wav32k'/(k+'.wav'),dtype='float32')
                assert sr==32000 and x.ndim==1
                x=resample(torch.from_numpy(x)[None]).to(device)
                vec=model.compute_embedding3(x).cpu().float().contiguous()
            assert vec.shape==(1,20480) and torch.isfinite(vec).all() and vec.norm()>0,k
            if not file.exists():
                tmp=file.with_suffix('.pending')
                torch.save(vec,tmp)
                tmp.replace(file)
            summary['files'][k]=digest(file)
            if i%25==0 or i==1: print('Speaker features',i,round(time.monotonic()-start,2),flush=True)
    assert i==709
    (DATA/'speakers.json').write_text(json.dumps(summary,indent=2),'utf8')
    print('Verified',i,'in',round(time.monotonic()-start,2),flush=True)

if __name__=='__main__':
    main()
