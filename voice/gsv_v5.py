"""Character LoRA tuning for official GPT-SoVITS V5 Turbo and Dev."""
import argparse
import time
import math
import json
import random
from gsv_common import ROOT,DATA,GEN,SOURCES,setup,get_generator,semantics,phones,update,digest
from gsv_codes import check_codec

RANK=8
LR=1.e-4
SEED=19791


def fingerprint(net,phone_path):
    import hashlib
    h=hashlib.sha256()
    for k,v in net.state_dict().items():
        if not k.startswith("cfm."):
            h.update(k.encode())
            h.update(v.contiguous().cpu().numpy().tobytes())
    h.update(phone_path.read_bytes())
    h.update((DATA/"6-name2semantic.tsv").read_bytes())
    return h.hexdigest()


def prepare(net):
    import torch
    import soundfile as sf
    from module.mel_processing import spectrogram_torch, spec_to_mel_torch
    from safetensors.torch import save_file,load_file
    check_codec(net,net.version)
    key=fingerprint(net,DATA/"2-name2text.txt")
    cache=DATA/("v5-condition-"+key[:16]+".safetensors")
    text=phones()
    codes=semantics()
    if cache.exists():
        print("Frozen encoder cache",cache,flush=True)
        return load_file(cache)
    started=time.monotonic()
    condition={}
    # Reuse only bit-identical inputs from the archived pre-correction pass.
    # A different frozen encoder or code sequence changes the fingerprint.
    old_text=ROOT/"before-correction/2-name2text.txt"
    if old_text.exists():
        old_id=fingerprint(net,old_text)
        old_bank=DATA/("v5-condition-"+old_id[:16]+".safetensors")
        if old_bank.exists():
            old_lines=set(old_text.read_text("utf8").splitlines())
            same={line.split("\t")[0].removesuffix(".wav") for line in
                  (DATA/"2-name2text.txt").read_text("utf8").splitlines() if line in old_lines}
            condition={k:t for k,t in load_file(old_bank).items() if k in same}
            print("Reusing identical conditions",len(condition),flush=True)
    net.requires_grad_(False).eval()
    with torch.no_grad():
        for i,k in enumerate(text,1):
            if k in condition:
                continue
            samples,sr=sf.read(DATA/"5-wav32k"/(k+".wav"),dtype="float32")
            assert sr==32000
            y=torch.from_numpy(samples).cuda().unsqueeze(0)
            spec=spectrogram_torch(y,2048,32000,640,2048)
            linear=spectrogram_torch(y,1280,32000,320,1280)
            mel=(spec_to_mel_torch(linear,1280,100,32000,0,None)+12)/7-1
            token=torch.tensor(codes[k],device="cuda")[None,None,:]
            phon=torch.tensor(text[k],device="cuda")[None,:]
            fea,_=net.decode_encp(token,phon,spec)
            n=min(mel.size(2),fea.size(2))
            assert n==len(codes[k])*4
            array=torch.cat((mel[:,:,:n],fea[:,:,:n]),1).squeeze(0).half().cpu().contiguous()
            assert torch.isfinite(array).all()
            condition[k]=array
            if i%100==0 or i==1:
                print("Condition",i,round(time.monotonic()-started,2),flush=True)
    assert set(condition)==set(SOURCES)
    tmp=cache.with_suffix(".pending")
    save_file(condition,tmp,metadata={"fingerprint":key})
    tmp.replace(cache)
    return condition


def train(net,cfg,features,version):
    import torch
    from torch import nn
    from torch.nn import functional as F
    from safetensors.torch import save_file
    start=time.monotonic()
    # Same projections and alpha/r multiplier as s2_train_v3_lora.py.
    class Adapt(nn.Module):
        def __init__(self,base):
            super().__init__()
            self.base=base
            self.a=nn.Parameter(torch.empty(RANK,base.in_features,device="cuda"))
            self.b=nn.Parameter(torch.zeros(base.out_features,RANK,device="cuda"))
            nn.init.kaiming_uniform_(self.a,a=math.sqrt(5))
        def forward(self,x):
            return self.base(x)+F.linear(F.linear(x,self.a),self.b)

    layers={}
    for name,module in list(net.named_modules()):
        if name.startswith("cfm.estimator.") and name.endswith(("to_q","to_k","to_v","to_out.0")):
            assert isinstance(module,nn.Linear)
            parent,k=name.rsplit(".",1)
            adapt=Adapt(module)
            setattr(net.get_submodule(parent),k,adapt)
            layers[name]=adapt
    assert len(layers)==88,len(layers)
    params=[p for p in net.parameters() if p.requires_grad]
    opt=torch.optim.AdamW(params,lr=LR,betas=(.8,.99),weight_decay=.01,fused=True)
    print("LoRA",len(layers),sum(p.numel() for p in params),flush=True)
    stats=dict(rank=RANK,alpha=RANK,lr=LR,seed=SEED,parameters=sum(p.numel() for p in params),
               projections=len(layers),pretrained=digest(GEN[version]),loss="CFMV5 flow matching MSE",
               evaluation="Fixed-noise subset of training clips. Not held out.")
    # Keep every frame, including long clips. Split overlength utterances into
    # equal windows instead of dropping their tails or filtering short speech.
    windows=[]
    for k,array in features.items():
        for part,chunk in enumerate(array.chunk(math.ceil(array.size(1)/900),dim=1)):
            windows.append((k,part,chunk))
    windows.sort(key=lambda r:r[2].size(1))
    control=windows[::24]

    def run(items,fit=False):
        t=time.monotonic()
        net.cfm.train(fit)
        torch.manual_seed(SEED+int(fit))
        batches=[]
        for item in items:
            if not batches or len(batches[-1])>=8 or (len(batches[-1])+1)*item[2].size(1)>1750:
                batches.append([])
            batches[-1].append(item)
        random.Random(SEED).shuffle(batches)
        summary=torch.zeros(3,device="cuda")
        coverage={}
        with torch.set_grad_enabled(fit):
            for j,group in enumerate(batches,1):
                lengths=torch.tensor([r[2].size(1) for r in group],device="cuda")
                x=nn.utils.rnn.pad_sequence([r[2].T for r in group],batch_first=True).transpose(1,2).cuda().float()
                prompt=(torch.rand(len(group),device="cuda")*lengths*2/3).long()
                if fit:
                    opt.zero_grad(set_to_none=True)
                with torch.autocast("cuda",dtype=torch.bfloat16):
                    loss=net.cfm(x[:,:100],lengths,prompt,x[:,100:],use_grad_ckpt=fit)
                if fit:
                    loss.backward()
                    grad=nn.utils.clip_grad_norm_(params,1.,error_if_nonfinite=True)
                    opt.step()
                    summary[2]+=grad.detach()
                summary[0]+=loss.detach()*len(group)
                summary[1]+=len(group)
                for k,part,array in group:
                    coverage.setdefault(k,[]).append(dict(step=j,part=part,frames=array.size(1)))
                if j%25==0 or j==1:
                    print(version,fit,j,len(batches),round(time.monotonic()-t,2),
                          int(torch.cuda.max_memory_allocated()/2**20),flush=True)
        total,n,g=summary.tolist()
        assert n==len(items) and math.isfinite(total) and (not fit or g>0)
        metrics=dict(mse=round(total/n,8),steps=len(batches),clips=len(coverage),windows=int(n),
                     grad_norm_sum=round(g,6),seconds=round(time.monotonic()-t,2))
        print(version,metrics,flush=True)
        return metrics,coverage

    stats["before"]=run(control)[0]
    stats["training"],cover=run(windows,True)
    assert set(cover)==set(SOURCES)
    assert all(sum(v["frames"] for v in cover[k])==features[k].size(1) for k in cover)
    stats["frames"]=sum(t.size(1) for t in features.values())
    (ROOT/("coverage-"+version+".jsonl")).write_text("".join(json.dumps(dict(
        key=k,wav_sha256=SOURCES[k]["sha256"],updates=cover[k]))+"\n" for k in sorted(cover)),"utf8")
    changed=0
    adapter={}
    with torch.no_grad():
        for name,layer in layers.items():
            delta=layer.b@layer.a
            merged=(layer.base.weight+delta).half()
            count=int((merged!=layer.base.weight.half()).sum())
            assert torch.isfinite(merged).all() and count>0
            changed+=count
            adapter[name+".A"]=layer.a.cpu().contiguous()
            adapter[name+".B"]=layer.b.cpu().contiguous()
            layer.base.weight.copy_(merged)
            parent,k=name.rsplit(".",1)
            setattr(net.get_submodule(parent),k,layer.base)
    stats["after"]=run(control)[0]
    stats["changed"]=changed
    stats["gpu_peak_mib"]=int(torch.cuda.max_memory_allocated()/2**20)
    stats["elapsed_s"]=round(time.monotonic()-start,2)
    save_file(adapter,ROOT/(version+"-lora.safetensors"),metadata={"alpha":str(RANK),"rank":str(RANK)})
    final={k:v.detach().half().cpu() for k,v in net.state_dict().items()}
    name="fanxuner-"+version+".pth"
    pending=ROOT/(name+".pending")
    torch.save(dict(config=cfg,weight=final,info=version+" / fanxuner / 709 clips / merged LoRA"),pending)
    pending.replace(ROOT/name)
    update(version,stats,name)
    print("Saved",stats,flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant",choices=["v5turbo","v5dev"])
    parser.add_argument("--prepare",action="store_true")
    args=parser.parse_args()
    setup()
    import torch
    torch.cuda.set_per_process_memory_fraction(.61)
    net,cfg=get_generator(args.variant)
    net.requires_grad_(False).eval()
    net.cuda()
    features=prepare(net)
    if not args.prepare:
        train(net,cfg,features,args.variant)


if __name__=="__main__":
    main()
