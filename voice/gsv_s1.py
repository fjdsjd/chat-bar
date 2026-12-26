"""Fine-tune the shared s1v3 GPT on Japanese phones and 25 Hz semantic codes."""
import json
import time
import random
from gsv_common import ROOT,SOURCES,T2S,setup,official,phones,semantics,update,digest

LR=1.5e-5
EPOCHS=3
SEED=19791


def train():
    setup()
    import torch
    import torch.nn.functional as F
    from torch.nn.utils.rnn import pad_sequence
    from AR.models.t2s_model import Text2SemanticDecoder
    start=time.monotonic()
    weights=official(T2S)
    cfg=weights["config"]
    print("GPT",cfg["model"],flush=True)
    net=Text2SemanticDecoder(cfg)
    state={k.removeprefix("model."):v for k,v in weights["weight"].items()}
    net.load_state_dict(state,strict=True)
    net.requires_grad_(False)
    net.h.layers[-8:].requires_grad_(True)
    net.ar_predict_layer.requires_grad_(True)
    net.cuda()
    params=[p for p in net.parameters() if p.requires_grad]
    opt=torch.optim.AdamW(params,lr=LR,betas=(.9,.95),weight_decay=.01,fused=True)
    txt={k:torch.tensor(v) for k,v in phones().items()}
    codes={k:torch.tensor(v) for k,v in semantics().items()}
    report={"pretrained":digest(T2S),"lr":LR,"epochs":EPOCHS,"seed":SEED,
            "trainable":"Last eight GPT transformer blocks and semantic classifier",
            "parameters":sum(p.numel() for p in params),"loss":"25 Hz next-code CE, including EOS. Padded targets masked.",
            "training":[]}

    def epoch(num,training):
        net.train(training)
        if training:
            # Keep the frozen stem deterministic and retain dropout in the tuned stack.
            net.ar_text_position.eval()
            net.ar_audio_position.eval()
            net.h.layers[:-8].eval()
        order=sorted(txt,key=lambda k:len(txt[k])+len(codes[k]))
        groups=[order[i:i+8] for i in range(0,len(order),8)]
        random.Random(SEED+num).shuffle(groups)
        stats=torch.zeros(4,device="cuda")
        seen={}
        t=time.monotonic()
        with torch.set_grad_enabled(training):
            for step,keys in enumerate(groups,1):
                x=pad_sequence([txt[k] for k in keys],batch_first=True,padding_side="left").cuda()
                y=pad_sequence([codes[k] for k in keys],batch_first=True).cuda()
                lx=torch.tensor([len(txt[k]) for k in keys],device="cuda")
                ly=torch.tensor([len(codes[k]) for k in keys],device="cuda")
                bert=torch.zeros((len(keys),1024,x.size(1)),device="cuda")
                if training:
                    opt.zero_grad(set_to_none=True)
                with torch.autocast("cuda",dtype=torch.bfloat16):
                    xy,mask,target=net.make_input_data(x,lx,y,ly,bert)
                    h,_=net.h((xy,None),mask=mask)
                    logits=net.ar_predict_layer(h[:,x.size(1)-1:])
                valid=torch.arange(target.size(1),device="cuda")[None,:]<=ly[:,None]
                target=target.masked_fill(~valid,-100)
                loss=F.cross_entropy(logits.float().flatten(0,1),target.flatten())
                if training:
                    loss.backward()
                    norm=torch.nn.utils.clip_grad_norm_(params,1.,error_if_nonfinite=True)
                    opt.step()
                    stats[3]+=norm.detach()
                with torch.no_grad():
                    n=valid.sum()
                    stats[0]+=n*loss
                    stats[1]+=n
                    stats[2]+=(logits.argmax(-1)==target).sum()
                seen.update(dict.fromkeys(keys,step))
                if step%30==0:
                    print("GPT",num,step,round(time.monotonic()-t,2),int(torch.cuda.max_memory_allocated()/2**20),flush=True)
        nll,n,correct,grad=stats.tolist()
        assert set(seen)==set(SOURCES) and n==sum(len(v)+1 for v in codes.values())
        assert not training or grad>0
        info=dict(epoch=num,loss=round(nll/n,6),top1=round(correct/n,6),positions=int(n),clips=len(seen),
                  grad_norm_sum=round(grad,5),seconds=round(time.monotonic()-t,2))
        print(info,flush=True)
        return info,seen

    report["before"]=epoch(0,False)[0]
    updates=[]
    for i in range(1,EPOCHS+1):
        result,seen=epoch(i,True)
        report["training"].append(result)
        updates.append(seen)
    final={"model."+k:v.detach().half().cpu().contiguous() for k,v in net.state_dict().items()}
    net.load_state_dict({k.removeprefix("model."):v for k,v in final.items()})
    report["after"]=epoch(EPOCHS+1,False)[0]
    report["changed"]=sum(int((v!=weights["weight"][k]).sum()) for k,v in final.items())
    assert report["after"]["loss"]<report["before"]["loss"] and report["changed"]>0
    report["gpu_peak_mib"]=int(torch.cuda.max_memory_allocated()/2**20)
    report["elapsed_s"]=round(time.monotonic()-start,2)
    coverage=[dict(key=k,wav_sha256=SOURCES[k]["sha256"],phones=len(txt[k]),codes=len(codes[k]),
                   updates=[row[k] for row in updates]) for k in sorted(txt)]
    (ROOT/"coverage-s1.jsonl").write_text("".join(json.dumps(row)+"\n" for row in coverage),"utf8")
    name="fanxuner.ckpt"
    cfg["train"].update(epochs=EPOCHS,batch_size=8)
    pending=ROOT/(name+".pending")
    torch.save(dict(config=cfg,weight=final,info="s1v3 / fanxuner / 709 original clips"),pending)
    pending.replace(ROOT/name)
    update("s1v3",report,name)
    print("Saved",report,flush=True)


if __name__=="__main__":
    train()
