"""Low-memory v2Pro adversarial fine-tuning with official s2G and s2D models."""
import json
import time
import random
import math

from gsv_common import ROOT, DATA, GEN, S2D, SOURCES, setup, get_generator, official, phones, semantics, update, digest
from gsv_codes import check_codec

VERSION="v2Pro"
SEED=19791
LR=2.e-5
SEGMENT=24


def run():
    setup()
    import torch
    from torch import nn
    from torch.nn import functional as F
    from torch.nn.utils.rnn import pad_sequence
    from safetensors.torch import load_file
    from module import commons
    from module.models import MultiPeriodDiscriminator
    from module.losses import feature_loss,kl_loss
    from module.mel_processing import spectrogram_torch,spec_to_mel_torch
    import soundfile as sf
    torch.cuda.set_per_process_memory_fraction(.60)
    start=time.monotonic()
    net,cfg=get_generator(VERSION)
    net.segment_size=SEGMENT
    cfg["train"]["segment_size"]=SEGMENT*640
    check_codec(net,VERSION)
    disc=MultiPeriodDiscriminator(version=VERSION)
    disc.load_state_dict(official(S2D)["weight"],strict=True)
    net.requires_grad_(False).cuda()
    disc.requires_grad_(False).cuda()
    groups=["ref_enc","ge_to512","enc_p.encoder2","enc_p.proj","dec.cond","dec.conv_pre","dec.conv_post"]
    for name in groups:
        net.get_submodule(name).requires_grad_(True)
    for stage in disc.discriminators:
        stage.conv_post.requires_grad_(True)
    gp=[p for p in net.parameters() if p.requires_grad]
    dp=[p for p in disc.parameters() if p.requires_grad]
    og=torch.optim.AdamW(gp,lr=LR,betas=(.8,.99),eps=1e-8,fused=True)
    od=torch.optim.AdamW(dp,lr=LR,betas=(.8,.99),eps=1e-8,fused=True)
    print("Models",len(gp),len(dp),flush=True)
    text=phones()
    sem=semantics()
    frames={k:len(ids)*2 for k,ids in sem.items()}
    assert min(frames.values())>=SEGMENT
    sv_hash=json.loads((DATA/"speakers.json").read_text("utf8"))["files"]

    def get_batch(keys):
        inputs=[]
        speaker=[]
        wave=[]
        for key in keys:
            ssl=load_file(DATA/"4-cnhubert"/(key+".safetensors"))["ssl"][0].float().T
            audio,sr=sf.read(DATA/"5-wav32k"/(key+".wav"),dtype="float32")
            assert sr==32000 and len(audio)>=frames[key]*640
            sv=DATA/"7-sv_cn"/(key+".wav.pt")
            assert digest(sv)==sv_hash[key]
            speaker.append(torch.load(sv,map_location="cpu",weights_only=True).view(20480).float())
            inputs.append(ssl[:frames[key]])
            wave.append(torch.from_numpy(audio)[:frames[key]*640])
        audio=pad_sequence(wave,batch_first=True).cuda()
        ssl=pad_sequence(inputs,batch_first=True).transpose(1,2).cuda()
        spec=spectrogram_torch(audio,2048,32000,640,2048)
        lengths=torch.tensor([frames[k] for k in keys],device="cuda")
        x=pad_sequence([torch.tensor(text[k]) for k in keys],batch_first=True).cuda()
        lx=torch.tensor([len(text[k]) for k in keys],device="cuda")
        return ssl,spec,lengths,x,lx,torch.stack(speaker).cuda(),audio[:,None]

    def epoch(keys,fit=False):
        net.train(fit)
        disc.train(fit)
        torch.manual_seed(SEED+int(fit))
        batches=[]
        for k in sorted(keys,key=frames.get):
            if not batches or len(batches[-1])>=4 or (len(batches[-1])+1)*frames[k]>1350:
                batches.append([])
            batches[-1].append(k)
        random.Random(SEED).shuffle(batches)
        totals=torch.zeros(6,device="cuda")
        seen={}
        t=time.monotonic()
        with torch.set_grad_enabled(fit):
            for i,batch in enumerate(batches,1):
                ssl,spec,n,phon,lens,sv,real_full=get_batch(batch)
                if fit:
                    og.zero_grad(set_to_none=True)
                    od.zero_grad(set_to_none=True)
                with torch.autocast("cuda",dtype=torch.bfloat16):
                    audio,_,ids,_,mask,(_,z_p,m_p,logs_p,_,logs_q),_=net(ssl,spec,n,phon,lens,sv)
                real=commons.slice_segments(real_full,ids*640,SEGMENT*640)
                mel=spec_to_mel_torch(spec,2048,128,32000,0,None)
                mel_target=commons.slice_segments(mel,ids,SEGMENT)
                mel_fake=spec_to_mel_torch(spectrogram_torch(audio[:,0].float(),2048,32000,640,2048),
                                          2048,128,32000,0,None)
                mel_l1=F.l1_loss(mel_fake,mel_target)
                kl=kl_loss(z_p,logs_q,m_p,logs_p,mask)
                if fit:
                    with torch.autocast("cuda",dtype=torch.bfloat16):
                        true,false,_,_=disc(real,audio.detach())
                    dloss=sum((1-r.float()).square().mean()+f.float().square().mean() for r,f in zip(true,false))
                    dloss.backward()
                    dn=nn.utils.clip_grad_norm_(dp,1.,error_if_nonfinite=True)
                    od.step()
                    totals[4]+=dn.detach()
                with torch.autocast("cuda",dtype=torch.bfloat16):
                    _,fake,fr,ff=disc(real,audio)
                fm=feature_loss(fr,ff)
                adv=sum((1-f.float()).square().mean() for f in fake)
                loss=adv+fm+45*mel_l1+kl
                if fit:
                    loss.backward()
                    gn=nn.utils.clip_grad_norm_(gp,1.,error_if_nonfinite=True)
                    og.step()
                    totals[5]+=gn.detach()
                totals[:4]+=torch.stack((loss.detach(),mel_l1.detach(),kl.detach(),adv.detach()))*len(batch)
                for k,idx in zip(batch,ids.tolist()):
                    seen[k]=dict(step=i,offset=idx,length=SEGMENT,full_frames=frames[k])
                if i==1 or i%20==0:
                    print(VERSION,fit,i,len(batches),round(time.monotonic()-t,2),round(float(totals[0])/len(seen),4),
                          int(torch.cuda.max_memory_allocated()/2**20),flush=True)
        assert set(seen)==set(keys)
        loss,mel,kl,adv,dg,gg=totals.tolist()
        assert math.isfinite(loss) and (not fit or min(dg,gg)>0)
        return dict(clips=len(seen),steps=len(batches),loss=loss/len(seen),mel_l1=mel/len(seen),
                    kl=kl/len(seen),adversarial=adv/len(seen),discriminator_gradient=dg,
                    generator_gradient=gg,seconds=round(time.monotonic()-t,2)),seen

    report=dict(pretrained=digest(GEN[VERSION]),discriminator=digest(S2D),mode="Adversarial v2Pro partial fine-tune",
                loss="Least-squares GAN + discriminator feature matching + 45 x log-mel L1 + KL",
                trainable=groups,discriminator_layers="conv_post for all eight scales/periods",
                g_parameters=sum(p.numel() for p in gp),d_parameters=sum(p.numel() for p in dp),
                lr=LR,seed=SEED,segment_samples=SEGMENT*640,evaluation="Fixed-window sample of fitting data")
    keys=sorted(text)
    report["before"]=epoch(keys[::36])[0]
    report["training"],seen=epoch(keys,True)
    report["after"]=epoch(keys[::36])[0]
    report["gpu_peak_mib"]=int(torch.cuda.max_memory_allocated()/2**20)
    report["elapsed_s"]=round(time.monotonic()-start,2)
    (ROOT/"coverage-v2pro.jsonl").write_text("".join(json.dumps(dict(key=k,wav_sha256=SOURCES[k]["sha256"],
        speaker_sha256=sv_hash[k],**seen[k]))+"\n" for k in keys),"utf8")
    original=official(GEN[VERSION])["weight"]
    saved={k:v.detach().half().cpu() for k,v in net.state_dict().items()}
    report["changed"]=sum(int((v!=original[k].half()).sum()) for k,v in saved.items())
    assert report["changed"]>0
    name="fanxuner-v2pro.pth"
    pending=ROOT/(name+".pending")
    torch.save(dict(config=cfg,weight=saved,info="v2Pro / fanxuner / 709 clips"),pending)
    pending.replace(ROOT/name)
    update(VERSION,report,name)
    print("Saved",report,flush=True)


if __name__=="__main__":
    run()
