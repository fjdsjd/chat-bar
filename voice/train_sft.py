"""Fit the actual Qwen3-TTS generation network on the character's original audio.

Training is confined to low-rank updates of the final four talker blocks
and the first codec-codebook classifier. The other 15 codebooks are used as
teacher-forced acoustic context. The sub-code predictor stays frozen.
"""
import hashlib
import json
import random
import time
import re
import math

from worker import configure, RUNTIME, PROFILE
from encode_sft import BASE, DEST, digest

SEED=29091
RANK=8
LR=.00024
LAYERS=(24,25,26,27)


def run():
    configure()
    import torch
    from torch import nn
    from torch.nn import functional as F
    from safetensors import safe_open
    from safetensors.torch import save_file,load_file
    from qwen_tts import Qwen3TTSModel
    torch.cuda.set_per_process_memory_fraction(.48)
    torch.set_num_threads(3)
    torch.manual_seed(SEED)
    begun=time.monotonic()
    log=lambda *args:print(*args,flush=True)
    report=dict(seed=SEED,model=BASE.name,rank=RANK,lr=LR,adapted_blocks=LAYERS,
                loss="First codebook next-token cross entropy including EOS, full 16-codebook acoustic context",
                frozen_prefix_layers=24,eval_scope="Same character, grouped Japanese transcript holdout before all-clip refit.")
    with safe_open(DEST/"features.safetensors",framework="pt",device="cpu") as bank:
        meta=bank.metadata()
        assert meta["codes_sha256"]==digest(DEST/"codes.safetensors")
        assert meta["base_sha256"]==digest(BASE/"model.safetensors")
        assert meta["prompt_sha256"]==digest(PROFILE)
        features={k:bank.get_tensor(k) for k in bank.keys()}
    report.update(meta)
    codes=load_file(DEST/"codes.safetensors")
    rows=json.loads((RUNTIME/"prosody.json").read_text("utf8"))["rows"]
    records={r["key"]:r for r in rows}
    assert set(records)==set(codes)==set(features) and len(records)==709
    report.update(total_frames=sum(len(v) for v in codes.values()),clips=len(rows),
                  with_original_text=sum(bool(r["text"]) for r in rows),
                  audio_only=sum(not r["text"] for r in rows))
    wrapper=Qwen3TTSModel.from_pretrained(str(BASE),device_map="cpu",dtype=torch.bfloat16,
                                         attn_implementation="sdpa",local_files_only=True)
    talker=wrapper.model.talker
    eos=talker.config.codec_eos_token_id
    model=talker.model
    model.layers=nn.ModuleList(model.layers[24:])
    model.text_embedding=None
    model.requires_grad_(False).eval().to("cuda")
    head=talker.codec_head.requires_grad_(False).eval().to("cuda")
    log("Cached frozen input",len(features),"layers",len(model.layers))
    labels={}
    for k,x in features.items():
        n=len(codes[k])
        assert x.shape==(10+n,talker.config.hidden_size)
        y=torch.full((10+n,),-100,dtype=torch.long)
        y[9:-1]=codes[k][:,0].long()
        y[-1]=eos
        if not records[k]["text"]:
            # No lexical target. Condition solely on the first three original
            # audio frames and predict subsequent frames autoregressively.
            y[:12]=-100
        assert (y!=-100).any()
        labels[k]=y
    report["supervised_positions"]=sum(int((y!=-100).sum()) for y in labels.values())

    class LowRank(nn.Module):
        def __init__(self,linear):
            super().__init__()
            self.base=linear
            self.a=nn.Parameter(torch.empty(RANK,linear.in_features,device="cuda"))
            self.b=nn.Parameter(torch.zeros(linear.out_features,RANK,device="cuda"))
            nn.init.kaiming_uniform_(self.a,a=math.sqrt(5))

        def forward(self,x):
            h=F.linear(x,self.a.to(x.dtype))
            return self.base(x)+F.linear(h,self.b.to(x.dtype))*2

        @torch.no_grad()
        def merged(self):
            return (self.base.weight.float()+2*(self.b@self.a)).to(self.base.weight.dtype)

    adapters={}
    for index,layer in zip(LAYERS,model.layers,strict=True):
        for suffix in ["self_attn.o_proj","mlp.down_proj"]:
            owner,field=suffix.split(".")
            parent=getattr(layer,owner)
            adapter=LowRank(getattr(parent,field))
            setattr(parent,field,adapter)
            adapters[f"model.layers.{index}.{suffix}.weight"]=adapter
    head=LowRank(head)
    adapters["codec_head.weight"]=head
    params=[x for a in adapters.values() for x in (a.a,a.b)]
    report["trainable_params"]=sum(p.numel() for p in params)
    init=[p.detach().clone() for p in params]
    anchor_keys={r["key"] for r in json.loads(PROFILE.with_suffix(".json").read_text("utf8"))["refs"]}
    norm=lambda k:re.sub(r"\W","",records[k]["text"])
    anchors={norm(k) for k in anchor_keys}
    def holdout(k):
        text=norm(k)
        return text and text not in anchors and int(hashlib.sha256(text.encode()).hexdigest()[:8],16)%9==1
    valid=[k for k in features if holdout(k)]
    train=[k for k in features if k not in valid]
    assert not set(map(norm,train)).intersection(map(norm,valid))
    report["validation_clips"]=len(valid)
    report["pilot_fit_clips"]=len(train)
    report["validation_keys"]=valid
    def batches(keys,epoch):
        # Minimize padding while varying minibatch membership and order.
        rng=random.Random(SEED+epoch)
        order=sorted(keys,key=lambda k:len(labels[k])+rng.random()*12)
        groups=[order[i:i+10] for i in range(0,len(order),10)]
        rng.shuffle(groups)
        for group in groups:
            x=nn.utils.rnn.pad_sequence([features[k] for k in group],batch_first=True)
            y=nn.utils.rnn.pad_sequence([labels[k] for k in group],batch_first=True,padding_value=-100)
            yield group,x.cuda(),y.cuda()

    def epoch(keys,num,opt=None,merged=False):
        seen={}
        stats=torch.zeros(4,device="cuda")
        start=time.perf_counter()
        with torch.set_grad_enabled(opt is not None):
            for step,(group,x,y) in enumerate(batches(keys,num),1):
                if opt:
                    opt.zero_grad(set_to_none=True)
                h=model(inputs_embeds=x,use_cache=False,return_dict=True).last_hidden_state
                logits=(head.base if merged else head)(h).float()
                loss=F.cross_entropy(logits.flatten(0,1),y.flatten(),ignore_index=-100)
                if opt:
                    loss.backward()
                    size=nn.utils.clip_grad_norm_(params,.8,error_if_nonfinite=True)
                    opt.step()
                    stats[3]+=size.detach()
                with torch.no_grad():
                    active=(y!=-100).sum()
                    stats[0]+=loss*active
                    stats[1]+=active
                    stats[2]+=(logits.argmax(-1)==y).sum()
                seen.update(dict.fromkeys(group,step))
        nll,n,correct,grad=stats.tolist()
        assert sorted(seen)==sorted(keys) and n>0 and math.isfinite(nll)
        if opt:
            assert grad>0
        return dict(clips=len(seen),positions=int(n),nll=round(nll/n,6),top1=round(correct/n,6),
                    gradient_norm_sum=round(grad,4),seconds=round(time.perf_counter()-start,3)),seen

    def optimizer():
        with torch.no_grad():
            for p,initial in zip(params,init):
                p.copy_(initial)
        return torch.optim.AdamW(params,lr=LR,weight_decay=.01,fused=True)

    opt=optimizer()
    before,_=epoch(valid,0)
    report["pilot_before"]=before
    log("Held out, baseline",before)
    curve=[]
    for i in range(1,4):
        learning,_=epoch(train,i,opt)
        metric,_=epoch(valid,0)
        curve.append(dict(epoch=i,training=learning,validation=metric))
        log("Pilot",i,learning,metric)
    report["pilot"]=curve
    best=min(curve,key=lambda row:row["validation"]["nll"])
    report["selected_epochs"]=best["epoch"]
    opt=optimizer()
    report["refit_before"]=epoch(list(features),0)[0]
    history=[]
    full=[]
    for i in range(1,best["epoch"]+1):
        result,used=epoch(list(features),i,opt)
        history.append(result)
        full.append(used)
        assert result["positions"]==report["supervised_positions"]
        log("Refit",i,result)
    report["refit"]=history
    coverage=[dict(key=k,wav_sha256=records[k]["sha256"],frames=len(codes[k]),
                   text_conditioned=bool(records[k]["text"]),loss_positions=int((labels[k]!=-100).sum()),
                   updates=[ids[k] for ids in full]) for k in sorted(records)]
    (DEST/"coverage.jsonl").write_text("".join(json.dumps(r)+"\n" for r in coverage),"utf8")
    saved={}
    detached={}
    updates={}
    with torch.no_grad():
        for name,a in adapters.items():
            final=a.merged()
            delta=final.float()-a.base.weight.float()
            updates[name]=dict(changed=int((delta!=0).sum()),
                               relative_l2=round(float(delta.norm()/a.base.weight.float().norm()),8))
            assert updates[name]["changed"]>0 and torch.isfinite(delta).all()
            saved[name]=final.cpu().contiguous()
            detached[name+".A"]=a.a.cpu().contiguous()
            detached[name+".B"]=a.b.cpu().contiguous()
            a.base.weight.copy_(final)
            a.b.zero_()
    report["updates"]=updates
    report["refit_merged"]=epoch(list(features),0,merged=True)[0]
    report["gpu_peak_MiB"]=int(torch.cuda.max_memory_allocated()/2**20)
    report["elapsed_s"]=round(time.monotonic()-begun,2)
    meta={"base_sha256":report["base_sha256"],"clips":str(len(coverage)),"rank":str(RANK),
          "coverage_sha256":digest(DEST/"coverage.jsonl"),"lora_scale":"2"}
    save_file(detached,DEST/"adapter.safetensors",metadata=meta)
    save_file(saved,DEST/"fanxuner-709.safetensors",metadata=meta)
    report["checkpoint_sha256"]=digest(DEST/"fanxuner-709.safetensors")
    (DEST/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),"utf8")
    log("Merged",report["refit_before"],report["refit_merged"],report["gpu_peak_MiB"])


if __name__=="__main__":
    run()
