"""Verify combined results and present the three voices with identical speaking cues."""
import hashlib,json
from pathlib import Path
from worker import configure
configure()
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
import math

ROOT=Path(__file__).resolve().parents[1]
VOICES=ROOT/'.runtime/voice'
GSV=VOICES/'gsv'
OUT=ROOT/'proof/GPT-SoVITS'
ORDER={'v2pro':'V2 Pro','v5turbo':'V5 Turbo','v5dev':'V5 Dev'}
def read(f):return json.loads(f.read_text('utf8'))
def sha(f):
    with f.open('rb') as fp:return hashlib.file_digest(fp,'sha256').hexdigest()
def build():
    OUT.mkdir(parents=True,exist_ok=True)
    comp=read(GSV/'comparison.json')
    models=comp['results']
    training=read(GSV/'report.json')
    assert comp['source']==training['checkpoints'] and training['clips']==709
    for name,h in comp['source'].items():assert sha(GSV/name)==h
    assert training['phones_sha256']==sha(GSV/'data/2-name2text.txt')
    assert training['semantic_sha256']==sha(GSV/'data/6-name2semantic.tsv')
    tables={}
    for key in ORDER:
        data=models[key]
        assert len(data['results'])==12
        for r in data['results']:
            assert sha(VOICES/'samples'/('fanxuner-'+key)/r['file'])==r['sha256']
        tables[key]={'label':ORDER[key],**{k:data[k] for k in ['startup','wall_s','zh','ja','both']}}
    cues=[]
    for name,indices in [('日语同句',[4]),('中文同句',[1]),('日语语气变化',[3,4,5]),('中文语气变化',[0,1,2])]:
        track=[]
        sr=48000
        pos=0
        marks=[]
        for i in indices:
            row=models['v2pro']['results'][i]
            for k in ORDER:
                r=models[k]['results'][i]
                assert (row['text'],row['delivery'],row['reference'])==(r['text'],r['delivery'],r['reference'])
                clip=VOICES/'samples'/('fanxuner-'+k)/r['file']
                y,rate=sf.read(clip,dtype='float32')
                if rate!=sr:
                    g=math.gcd(sr,rate)
                    y=resample_poly(y,sr//g,rate//g)
                assert np.isfinite(y).all() and np.max(np.abs(y))>.005
                marks.append(dict(model=ORDER[k],begin_s=round(pos/sr,3),duration_s=round(len(y)/sr,3),sample=r['file'],text=r['text']))
                track.append(y)
                gap=int((1.0 if k=='v5dev' else .55)*sr)
                track.append(np.zeros(gap,np.float32))
                pos+=len(y)+gap
        mix=np.concatenate(track[:-1])
        mix/=max(1.0,float(np.max(np.abs(mix)))/.995)
        path=OUT/(name+'.wav')
        sf.write(path,mix,sr,subtype='PCM_16')
        cues.append(dict(filename=path.name,sha256=sha(path),marks=marks))
    for key in ORDER:
        print(key,tables[key])
    (OUT/'对照记录.json').write_text(json.dumps(dict(models=tables,tracks=cues),ensure_ascii=False,indent=2),'utf8')
if __name__=='__main__':build()
