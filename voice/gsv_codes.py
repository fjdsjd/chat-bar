"""Extract the frozen 25Hz RVQ codebook shared by the official s1v3 family."""
import json
import hashlib
from gsv_common import GEN,DATA,SOURCES,setup,official


def codec_digest(weights):
    h=hashlib.sha256()
    for k in sorted(weights):
        if k.startswith(("ssl_proj.","quantizer.")) and "cluster_size" not in k and "embed_avg" not in k:
            h.update(k.encode())
            h.update(weights[k].float().cpu().contiguous().numpy().tobytes())
    return h.hexdigest()


def check_codec(net,version):
    # Each variant has its own original projection. Validate it against that
    # variant, then require byte-identical sequences before sharing one GPT.
    info=json.loads((DATA/"codec-comparison.json").read_text("utf8"))[version]
    assert info["codec_sha256"]==codec_digest(net.state_dict())
    assert info["same_nearest_centroid"]==1024 and info["different_tokens"]==0
    assert (DATA/("6-name2semantic-"+version+".tsv")).read_bytes()==(DATA/"6-name2semantic.tsv").read_bytes()


def encode():
    setup()
    import torch
    from module.quantize import ResidualVectorQuantizer
    from safetensors import safe_open
    results={}
    reference=None
    for version,path in GEN.items():
        blob=official(path)
        info,indices,codec=encode_version(version,blob,torch,ResidualVectorQuantizer,safe_open)
        del blob
        if reference is None:
            reference=indices
            basis=codec
        info["different_tokens"]=sum(int((indices[k]!=reference[k]).sum()) for k in indices)
        info["different_clips"]=sum(int((indices[k]!=reference[k]).any()) for k in indices)
        info["component_max_diff"]={k:float((v.float()-basis[k].float()).abs().max()) for k,v in codec.items()}
        emb="quantizer.vq.layers.0._codebook.embed"
        nearest=torch.cdist(codec[emb].float(),basis[emb].float()).argmin(dim=1)
        info["same_nearest_centroid"]=int((nearest==torch.arange(1024)).sum())
        info["used_symbols"]=int(torch.cat(list(indices.values())).unique().numel())
        results[version]=info
        print(info,flush=True)
        (DATA/"codec-comparison.json").write_text(json.dumps(results,indent=2),"utf8")


def encode_version(version,blob,torch,ResidualVectorQuantizer,safe_open):
    weights=blob["weight"]
    print(version,blob.keys(),str(blob.get("config"))[:350],flush=True)
    projection=torch.nn.Conv1d(768,768,2,stride=2)
    quantizer=ResidualVectorQuantizer(dimension=768,n_q=1,bins=1024)
    for target,stem in [(projection,"ssl_proj."),(quantizer,"quantizer.")]:
        target.load_state_dict({k[len(stem):]:v for k,v in weights.items() if k.startswith(stem)})
        target.cuda().eval()
    sha=codec_digest(weights)
    codec={k:v.clone() for k,v in weights.items() if k.startswith(("ssl_proj.","quantizer."))}
    count=0
    out=["item_name\tsemantic_audio"]
    sequences={}
    with torch.no_grad():
        for key,row in SOURCES.items():
            with safe_open(DATA/"4-cnhubert"/(key+".safetensors"),framework="pt") as f:
                assert f.metadata()["sha256"]==row["sha256"]
                ssl=f.get_tensor("ssl").cuda().float()
            _,codes,*_=quantizer(projection(ssl))
            indices=codes[0,0].tolist()
            sequences[key]=codes[0,0].cpu()
            assert 0<=min(indices)<=max(indices)<1024
            out.append(key+".wav\t"+" ".join(map(str,indices)))
            count+=len(indices)
    assert len(out)==710
    info=dict(source=version,codec_sha256=sha,frames=count)
    if version=="v5turbo":
        (DATA/"codec.json").write_text(json.dumps(info,indent=2),"utf8")
        (DATA/"6-name2semantic.tsv").write_text("\n".join(out)+"\n","utf8")
    (DATA/("6-name2semantic-"+version+".tsv")).write_text("\n".join(out)+"\n","utf8")
    print("Semantic frames",count,sha,flush=True)
    return info,sequences,codec


if __name__=="__main__":
    encode()
