from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib,requests,time
root=Path(__file__).resolve().parents[1]/'.runtime/models'
def get(repo,name,path,size,digest=''):
 out=root/path
 out.parent.mkdir(exist_ok=True,parents=True)
 def chunk(b):
  e=min(size,b+(8<<20))-1
  f=out.with_name(out.name+f'.part{b}')
  if f.is_file() and f.stat().st_size==e-b+1:return f
  for i in range(15):
   try:
    with requests.get('https://'+['huggingface.co','hf-mirror.com'][i%2]+'/'+repo+'/resolve/main/'+name,headers={'Range':f'bytes={b}-{e}'},timeout=(12,45)) as r:
     r.raise_for_status()
     assert len(r.content)==e-b+1 and (size==len(r.content) or r.headers.get('Content-Range','').startswith(f'bytes {b}-{e}/'))
     f.write_bytes(r.content)
     print(path,b,flush=True)
     return f
   except Exception as x: print(b,type(x).__name__,flush=True); time.sleep(1+i)
  raise RuntimeError(b)
 with ThreadPoolExecutor(8) as pool:
  parts=list(pool.map(chunk,range(0,size,8<<20)))
 tmp=out.with_suffix('.download')
 with tmp.open('wb') as f:
  for a in parts:f.write(a.read_bytes())
 with tmp.open('rb') as f: h=hashlib.file_digest(f,'sha256').hexdigest()
 print(path,h,flush=True)
 if digest and h!=digest:raise RuntimeError('sha')
 tmp.replace(out)
 for a in parts:a.unlink()
def asr():
 repo='csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17'
 for n in requests.get('https://huggingface.co/api/models/'+repo+'?blobs=true',timeout=30).json()['siblings']:
  if n['rfilename'] in ('tokens.txt','model.int8.onnx'):get(repo,n['rfilename'],'asr/'+n['rfilename'],n['size'],n.get('lfs',{}).get('sha256'))
if __name__=='__main__':
 with ThreadPoolExecutor(2) as ex:
  a=ex.submit(asr)
  get('unsloth/Qwen3-4B-Instruct-2507-GGUF','Qwen3-4B-Instruct-2507-Q4_K_M.gguf','local.gguf',2497281120,'3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597')
  a.result()
