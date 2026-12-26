"""Paired offline evaluation of all three trained GPT-SoVITS voices."""
from pathlib import Path
import os,sys,time,subprocess,json,hashlib,statistics
from benchmark import RUNTIME,run
from validate_sft import TASKS,summarize
from worker import configure
GSV=RUNTIME/'gsv'
MODELS={'v2pro':'V2 Pro','v5turbo':'V5 Turbo','v5dev':'V5 Dev'}
def sample(key):return RUNTIME/'samples'/('fanxuner-'+key)
def jwrite(path, data):path.write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf8')
def synth(key):
    os.environ['CHAT_BAR_TTS_SIZE']=MODELS[key]
    os.environ.pop('CHAT_BAR_TTS_BASELINE',None)
    print('Starting',key,flush=True)
    output=run(sample(key).name,TASKS,worker='gptsovits_worker.py',
               model='GPT-SoVITS '+MODELS[key],rate=32000 if key=='v2pro' else 48000)
    assert all(row['checkpoint']=='gpt-sovits-'+key+'-709' for row in output['results'])
def speakers(results):
    # Use an unrelated speaker encoder, never the V2 Pro speaker-embedding model.
    import torch,numpy as np,soundfile as sf
    from scipy.signal import resample_poly
    from qwen_tts.core.models.configuration_qwen3_tts import Qwen3TTSSpeakerEncoderConfig
    from qwen_tts.core.models.modeling_qwen3_tts import Qwen3TTSSpeakerEncoder,mel_spectrogram
    from safetensors import safe_open
    torch.set_num_threads(4)
    model=RUNTIME/'Qwen3-TTS-12Hz-0.6B-Base'
    cfg=json.loads((model/'config.json').read_text('utf8'))
    enc=Qwen3TTSSpeakerEncoder(Qwen3TTSSpeakerEncoderConfig(**cfg['speaker_encoder_config']))
    with safe_open(model/'model.safetensors',framework='pt',device='cpu') as f:
        enc.load_state_dict({k.removeprefix('speaker_encoder.'):f.get_tensor(k) for k in f.keys() if k.startswith('speaker_encoder.')})
    enc.eval()
    with safe_open(RUNTIME/(model.name+'-speakers.safetensors'),framework='pt',device='cpu') as f:
        ref=f.get_tensor('centroid').reshape(1,-1)
    with torch.inference_mode():
        for key,data in results.items():
            for row in data['results']:
                x,sr=sf.read(sample(key)/row['file'],dtype='float32')
                row['clipped_fraction']=round(float(np.mean(np.abs(x)>=.9999)),6)
                x=resample_poly(x,24000,sr)
                mels=mel_spectrogram(torch.from_numpy(x)[None,:],1024,128,24000,256,1024,0,12000).transpose(1,2)
                vec=enc(mels).cpu().float()
                row['speaker_cosine']=round(float(torch.cosine_similarity(vec,ref,dim=1)),5)
            for lang in ['zh','ja','both']:
                subset=[r for r in data['results'] if r['language']==lang or lang=='both']
                data[lang]['speaker_median']=round(statistics.median(r['speaker_cosine'] for r in subset),4)
                data[lang]['duration_median']=round(statistics.median(r['duration'] for r in subset),3)
            print(key,data['both'],flush=True)
def paired():
    for key in MODELS:
        b=sample(key)/'benchmark.json'
        if not b.exists() or len(json.loads(b.read_text('utf8'))['results'])!=len(TASKS):
            raise SystemExit('Incomplete sample set for '+key)
    subprocess.run([sys.executable,'-s','-u',str(Path(__file__).with_name('screen.py'))]+[sample(k).name for k in MODELS],check=True)
    configure()
    results={key:summarize(sample(key).name,'gpt-sovits-'+key+'-709') for key in MODELS}
    for i in range(len(TASKS)):
        rows=[data['results'][i] for data in results.values()]
        assert len(set(r['reference'] for r in rows))==1,'Unmatched conditioning reference'
        assert all(r['delivery']==rows[0]['delivery'] for r in rows)
    speakers(results)
    report={'source':json.loads((GSV/'report.json').read_text('utf8'))['checkpoints'],
        'method':'Same 12 prompts, direction, selected reference key, and GPT weights. Offline SenseVoice, edit distance without punctuation. Qwen3-TTS 0.6B speaker cosine to the original character centroid is a proxy, not a listening score or percentage. No playback or dialogue generation in timings. Warm medians omit the first synthesis.',
        'results':results}
    jwrite(GSV/'comparison.json',report)
if __name__=='__main__':
    keys=[k for k in MODELS if k in sys.argv] or list(MODELS)
    if '--score' not in sys.argv:
        for k in keys:synth(k)
    if '--generate' not in sys.argv:paired()
