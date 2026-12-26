"""Cache the frozen first 24 talker layers for exact next-code supervision."""
import json
import time
from worker import configure,RUNTIME,PROFILE,LARGE
from encode_sft import DEST, BASE, digest


def build():
    configure()
    import torch
    from torch import nn
    from qwen_tts import Qwen3TTSModel
    from safetensors import safe_open
    from safetensors.torch import load_file,save_file
    torch.set_num_threads(3)
    torch.cuda.set_per_process_memory_fraction(.72 if LARGE else .48)
    source=RUNTIME/"prosody.json"
    records=json.loads(source.read_text("utf8"))["rows"]
    assert len(records)==709 and len({r["key"] for r in records})==709
    with safe_open(DEST/"codes.safetensors",framework="pt") as bank:
        assert bank.metadata()["source_sha256"]==digest(source)
        assert bank.metadata()["codec_sha256"]==digest(BASE/"speech_tokenizer/model.safetensors")
        codes={k:bank.get_tensor(k).long() for k in bank.keys()}
    ref=load_file(PROFILE)["voice"].to("cuda",torch.bfloat16)
    started=time.perf_counter()
    wrapper=Qwen3TTSModel.from_pretrained(str(BASE),device_map="cpu",dtype=torch.bfloat16,
                                        attn_implementation="sdpa",local_files_only=True)
    cfg=wrapper.model.config
    talker=wrapper.model.talker
    talker.requires_grad_(False).eval()
    talker.model.layers=nn.ModuleList(talker.model.layers[:24])
    talker.model.norm=nn.Identity()
    talker.to("cuda")
    tc=cfg.talker_config
    # Build the same sequence layout used by the streaming X-vector pathway:
    # [assistant 3][language 4][speaker][text BOS + codec PAD][codec BOS]
    # then one sum of 16 ground-truth code embeddings per original frame.
    records.sort(key=lambda r:len(codes[r["key"]]))
    matrices={}
    with torch.no_grad():
        for pos in range(0,len(records),8):
            group=records[pos:pos+8]
            lengths=[len(codes[r["key"]]) for r in group]
            width=max(lengths)+10
            tokens=torch.full((len(group),width),cfg.tts_pad_token_id,dtype=torch.long)
            code=torch.zeros((len(group),width-10,16),dtype=torch.long)
            for j,row in enumerate(group):
                ids=wrapper._tokenize_texts([wrapper._build_assistant_text(row["text"])])[0][0]
                tokens[j,:3]=ids[:3]
                if row["text"]:
                    content=torch.cat([ids[3:-5],torch.tensor([cfg.tts_eos_token_id])])
                    assert len(content)<=lengths[j]+1,(row["key"],len(content),lengths[j])
                    tokens[j,9:9+len(content)]=content
                tokens[j,8]=cfg.tts_bos_token_id
                code[j,:lengths[j]]=codes[row["key"]]
            code=code.cuda()
            text=talker.text_projection(talker.get_text_embeddings()(tokens.cuda()))
            parts=[tc.codec_think_id,tc.codec_think_bos_id,tc.codec_language_id["japanese"],
                   tc.codec_think_eos_id,tc.codec_pad_id,tc.codec_bos_id]
            prefix=talker.get_input_embeddings()(torch.tensor(parts,device="cuda"))
            text[:,3:7]+=prefix[:4]
            text[:,7]+=ref
            text[:,8:10]+=prefix[4:]
            audio=[talker.get_input_embeddings()(code[:,:,0])]
            audio.extend(emb(code[:,:,i+1]) for i,emb in enumerate(talker.code_predictor.get_input_embeddings()))
            text[:,10:]+=torch.stack(audio,dim=2).sum(dim=2)
            # Causal attention cannot see the padding to the right.
            result=talker.model(inputs_embeds=text,use_cache=False,return_dict=True).last_hidden_state
            assert torch.isfinite(result).all()
            for j,row in enumerate(group):
                matrices[row["key"]]=result[j,:10+lengths[j]].cpu().contiguous()
            if pos%80==0:
                print(len(matrices),round(time.perf_counter()-started,2),int(torch.cuda.max_memory_allocated()/2**20),flush=True)
    temp=DEST/"features.pending"
    save_file(matrices,temp,metadata=dict(codes_sha256=digest(DEST/"codes.safetensors"),
                  base_sha256=digest(BASE/"model.safetensors"),frozen_layers="24",
                  prompt_sha256=digest(PROFILE)))
    temp.replace(DEST/"features.safetensors")
    print("Features",len(matrices),flush=True)


if __name__=="__main__":
    build()
