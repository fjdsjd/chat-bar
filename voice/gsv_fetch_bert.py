"""Download the BERT or the v2Pro-specific weights with official SHA checks."""
from pathlib import Path
import requests, json, hashlib, time, concurrent.futures as cf, sys
G=Path(__file__).resolve().parents[1]/'.runtime/voice/gsv'
base=G/'GPT-SoVITS/GPT_SoVITS/pretrained_models'
src=json.loads((G/'weights.json').read_text('utf8'))
assert src['sha']=='8f8857563c040d542de108a2c18b0425abd6c9c5'
pro='--pro' in sys.argv
cache=G/('pro-parts' if pro else 'bert-parts')
cache.mkdir(exist_ok=True)
urls=['https://huggingface.co/lj1995/GPT-SoVITS/resolve/'+src['sha']+'/',
      'https://huggingface.co/lj1995/GPT-SoVITS/resolve/main/',
      'https://hf-mirror.com/lj1995/GPT-SoVITS/resolve/main/']
def check(f):
    if not f.is_file() or f.stat().st_size!=size:return False
    if 'lfs' in row:
        with f.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()==row['lfs']['sha256']
    return hashlib.sha1(f'blob {size}\0'.encode()+f.read_bytes()).hexdigest()==row['blobId']
def part(start):
    end=min(size,start+block)
    f=cache/(dest.name+'.'+str(start))
    if f.is_file() and f.stat().st_size==end-start:return f
    for i in range(12):
        try:
            headers={'Range':f'bytes={start}-{end-1}'} if size>block else {}
            with requests.get(urls[i%3]+name,headers=headers,timeout=(12,45),stream=True) as r:
                r.raise_for_status()
                if headers and r.headers.get('Content-Range')!=f'bytes {start}-{end-1}/{size}':raise ValueError('Range mismatch')
                with f.open('wb') as h:
                    for buf in r.iter_content(2**18):h.write(buf)
            if f.stat().st_size!=end-start:raise ValueError('Size mismatch')
            print(start,'verified length',end-start,flush=True)
            return f
        except Exception as e:
            print(start,i,type(e).__name__,flush=True)
            time.sleep(.5+i)
    raise RuntimeError(start)
for row in sorted(src['siblings'],key=lambda r:r['size']):
    name=row['rfilename']
    if pro:
        if name not in {'sv/pretrained_eres2netv2w24s4ep4.ckpt','v2Pro/s2Gv2Pro.pth','v2Pro/s2Dv2Pro.pth'}:
            continue
    elif not name.startswith('chinese-roberta-wwm-ext-large/'):continue
    dest=base/name
    dest.parent.mkdir(exist_ok=True,parents=True)
    size=row['size']
    block=8*1024*1024
    if not check(dest):
        with cf.ThreadPoolExecutor(max_workers=5 if pro else 7) as pool:
            chunks=list(pool.map(part,range(0,size,block)))
        tmp=dest.with_name(dest.name+'.pending')
        with tmp.open('wb') as h:
            for chunk in chunks:h.write(chunk.read_bytes())
        if not check(tmp):raise RuntimeError('Checksum mismatch '+name)
        tmp.replace(dest)
        for chunk in chunks:chunk.unlink()
    print('VERIFIED',name,flush=True)
