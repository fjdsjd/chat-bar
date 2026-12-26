"""Local inference, encrypted profiles and offline microphone transcription."""
from .session import ROOT,R,atomic
from .pcm import Playback,whisper_pcm,scale_pcm
from . import hardware
from functools import lru_cache
import ipaddress
from pathlib import Path
import os,sys,json,socket,subprocess,threading,base64,ctypes,time,re,queue,uuid,winsound
import win32crypt, win32job, win32api
from urllib.parse import urlsplit
import numpy as np

DATA=ROOT/'userdata'
LOCAL='本机 · Qwen3 4B'
DEFAULT_VOICE='V2 Pro'
# Median integrated loudness relative to the original mono voice lines.
# Apply the same trim to streaming playback and the WAV fallback.
VOICE_TRIM_DB={'V2 Pro':1.1,'V5 Turbo':2.3}
GSV_MODELS={'V2 Pro':'v2pro','V5 Turbo':'v5turbo'}
VOICE_MODELS=dict.fromkeys(GSV_MODELS,'gptsovits_worker.py')
VOICE_FORMATS={
    name:(f'gpt-sovits-{version}-709',32000 if name=='V2 Pro' else 48000)
    for name,version in GSV_MODELS.items()
}

def voice_size(value):
    """Upgrade saved model names without changing the separate voice switch."""
    if isinstance(value,str):
        key=value.strip().replace(' ','').casefold()
        for name,version in GSV_MODELS.items():
            if key==version:return name
    return DEFAULT_VOICE

def first_block_delay(checkpoint,rate,frames,more):
    # Only trimmed prefixes with another block pending need a head start.
    if more is not True:return 0.
    if checkpoint==VOICE_FORMATS['V2 Pro'][0]:
        # A normal 18-frame prefix lasts 720 ms. Bound the extra wait even
        # when a breath or long lead-in leaves just 260 ms to play.
        return min(.25,max(0.,.64-frames/rate))
    if checkpoint==VOICE_FORMATS['V5 Turbo'][0]:return max(0.,.68-frames/rate)
    return 0.

PRESETS={
    LOCAL:('http://127.0.0.1','Qwen3-4B-Instruct-2507'),
    'DeepSeek':('https://api.deepseek.com/v1','deepseek-flash'),
    '通义千问':('https://dashscope.aliyuncs.com/compatible-mode/v1','qwen-plus'),
    'Ollama':('http://127.0.0.1:11434/v1','qwen3:4b'),
    '自定义 · OpenAI 兼容':('',''),
}

class ModelBlocked(RuntimeError):
    """A short explanation fit for the native settings status line."""

@lru_cache(maxsize=1)
def machine():
    return hardware.detect()

def on_this_pc(url):
    # Do not let the Ollama or custom preset silently route back to this PC.
    host=(urlsplit(url).hostname or '').casefold().rstrip('.')
    if host in ('localhost',socket.gethostname().casefold()) or host.endswith('.localhost'):
        return True
    try:
        addr=ipaddress.ip_address(host)
    except ValueError:
        try:addr=ipaddress.ip_address(socket.inet_aton(host))
        except OSError:return False
    addr=getattr(addr,'ipv4_mapped',None) or addr
    if addr.is_loopback or addr.is_unspecified:return True
    # Windows accepts a bind to an address assigned to a local interface.
    try:
        with socket.socket(socket.AF_INET6 if addr.version==6 else socket.AF_INET) as s:
            s.bind((str(addr),0))
        return True
    except OSError:return False

def check_endpoint(report,name,profile):
    from brain.agent import Config
    if name==LOCAL:
        if not report.local_ok:raise ModelBlocked(report.local_reason)
        return
    if not Config.parse(profile).endpoint():
        raise ModelBlocked('请检查服务地址和模型名称。')
    if not report.local_ok and on_this_pc(profile['base_url']):
        raise ModelBlocked('本机推理已禁用，请改用其他电脑或云端地址。')
    if name in ('DeepSeek','通义千问') and not profile.get('api_key','').strip():
        raise ModelBlocked('请填写 API Key 后再启用该服务。')

def check_free(report,minimum):
    free=hardware.selected_free_mib(report)
    if free is None:raise ModelBlocked('无法核实可用显存，请检查显卡驱动。')
    if free<minimum:
        raise ModelBlocked(f'空闲显存 {free} MiB，需要 {minimum} MiB。')

def vulkan_device(report):
    if not report.local_ok:raise ModelBlocked(report.local_reason)
    binary=R/'llama-vk/llama-server.exe'
    try:
        result=subprocess.run([str(binary),'--list-devices'],capture_output=True,encoding='utf8',
                              errors='replace',timeout=10,creationflags=subprocess.CREATE_NO_WINDOW,check=True)
    except (OSError,subprocess.SubprocessError) as exc:
        raise ModelBlocked('Vulkan 不可用，请检查驱动和安装文件。') from exc
    def norm(name):return ' '.join(name.casefold().split())
    matches=[]
    for line in (result.stdout+'\n'+result.stderr).splitlines():
        match=re.fullmatch(r'\s*(Vulkan\d+):\s*(.+?)\s+\(\d+ MiB,.*\)\s*',line)
        if match and norm(match[2])==norm(report.gpu_name):
            matches.append(match[1])
    if not matches:raise ModelBlocked('Vulkan 找不到合格独显，请检查显卡驱动。')
    if len(set(matches))!=1:raise ModelBlocked('检测到多张同名显卡，无法确认 Vulkan 设备。')
    return matches[0]

def load_file(path):
    try:
        d=json.loads(path.read_text(encoding='utf8'))
        if isinstance(d,dict):return d
    except (ValueError,OSError):pass
    return {}

def new_profile(name):
    url,model=PRESETS[name]
    return dict(base_url=url,model=model,api_key='')

def decode(name,cfg):
    p=cfg.get('profiles',{}).get(name,{})
    v=new_profile(name)
    if name!=LOCAL:
        for k in ('model','base_url'):
            v[k]=p.get(k,v[k])
        if p.get('protected'):
            try:
                data=base64.b64decode(p['protected'])
                v['api_key']=win32crypt.CryptUnprotectData(data,None,None,None,1)[1].decode()
            except Exception: pass
    return v

class Profiles:
    def __init__(self,folder=DATA):
        folder.mkdir(exist_ok=True,parents=True)
        self.file=folder/'settings.json'
        self.cfg=dict(preset=LOCAL,language='zh',speech='ja',voice=True,story=True,battle=True,
                      volume=80,size=DEFAULT_VOICE,mic_mode='hold',profiles={})
        saved=load_file(self.file)
        self.cfg.update(saved)
        if 'speech' not in saved:
            # Pre-split profiles used one setting for both audio and text.
            self.cfg.update(language='zh',speech='ja')
        if self.cfg['preset'] not in PRESETS:self.cfg['preset']=LOCAL
        self.cfg['size']=voice_size(self.cfg['size'])
        if self.cfg['mic_mode'] not in ('hold','toggle'):self.cfg['mic_mode']='hold'

    def save(self,name,profile,**options):
        p={k:profile[k].strip() for k in ('base_url','model')}
        secret=profile.get('api_key','').strip()
        if secret and name!=LOCAL:
            encrypted=win32crypt.CryptProtectData(secret.encode(),'Chat Bar',None,None,None,1)
            p['protected']=base64.b64encode(encrypted).decode()
        self.cfg.update(preset=name,**options)
        self.cfg['size']=voice_size(self.cfg['size'])
        self.cfg['profiles'][name]=p
        atomic(self.file,json.dumps(self.cfg,ensure_ascii=False,indent=2))

    def current(self):
        return {**decode(self.cfg['preset'],self.cfg),'language':self.cfg['language'],'timeout':18}

class Children:
    """Never attach the game to this job. Closing the launcher releases model processes."""
    def __init__(self):
        self.job=win32job.CreateJobObject(None,'ChatBar-'+uuid.uuid4().hex)
        info=win32job.QueryInformationJobObject(self.job,win32job.JobObjectExtendedLimitInformation)
        info['BasicLimitInformation']['LimitFlags']|=win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(self.job,win32job.JobObjectExtendedLimitInformation,info)
        self.processes=[]
        self.closed=False
        self.lock=threading.Lock()

    def spawn(self,args,**kw):
        with self.lock:
            if self.closed:raise RuntimeError('服务已关闭')
            p=subprocess.Popen([str(a) for a in args],creationflags=subprocess.CREATE_NO_WINDOW,**kw)
            self.processes.append(p)
            win32job.AssignProcessToJobObject(self.job,int(p._handle))
            return p

    def close(self):
        with self.lock:
            self.closed=True
            self.job.Close()
            for p in self.processes:
                if p.poll() is None:p.terminate()

class Local:
    def __init__(self,children,report=None):
        self.children=children
        self.report=report or machine()
        self.process=None
        self.secret=uuid.uuid4().hex
        self.lock=threading.Lock()
        self.accelerated=False
        self.problem=''
        self.ready=threading.Event()

    def _spawn(self,device):
        self.ready.clear()
        self.problem=''
        binary=R/'llama-vk/llama-server.exe'
        args=[binary,'-m',R/'models/local.gguf','-a',PRESETS[LOCAL][1],'--host','127.0.0.1',
              '--port',self.port,'--jinja','--reasoning','off','-c',8192,'-np',2,'-t',6,'-tb',8,
              '-ngl',32,'--fit','off','--no-ui','--device',device,'-fa','on','-b',256,
              '-ub',128,'-ctk','q8_0','-ctv','q8_0']
        self.process=self.children.spawn(args,env={**os.environ,'LLAMA_API_KEY':self.secret},
                  stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        self.accelerated=True

    def _watch(self,server,port):
        import httpx
        with httpx.Client(timeout=1,trust_env=False) as client:
            for _ in range(120):
                if server.poll() is not None or self.process is not server:return
                try:
                    if client.get(f'http://127.0.0.1:{port}/health').status_code==200:
                        if self.process is server:self.ready.set()
                        # Warm the decode kernels with no game or conversation data.
                        client.post(f'http://127.0.0.1:{port}/v1/chat/completions',
                            headers={'Authorization':'Bearer '+self.secret},
                            json={'model':PRESETS[LOCAL][1],'messages':[{'role':'user','content':'你好'}],
                                  'max_tokens':2},timeout=20)
                        return
                except httpx.HTTPError:pass
                time.sleep(.25)
        with self.lock:
            if self.process is server and not self.ready.is_set():
                self.problem='本机模型加载超时，请检查显存和驱动。'
                if server.poll() is None:server.terminate()

    def failure(self):
        if self.process is None:return ''
        return self.problem or ('本机模型已退出，请检查显存和驱动。' if self.process.poll() is not None else '')

    def stop(self):
        with self.lock:
            p,self.process=self.process,None
            self.ready.clear()
            self.accelerated=False
            if p and p.poll() is None:p.terminate()

    def config(self,cfg):
        with self.lock:
            if not self.report.local_ok:raise ModelBlocked(self.report.local_reason)
            if not self.process or self.process.poll() is not None:
                check_free(self.report,max(3500,cfg.get('vram_min',5600)))
                device=vulkan_device(self.report)
                with socket.socket() as sock:
                    sock.bind(('127.0.0.1',0))
                    self.port=sock.getsockname()[1]
                model=R/'models/local.gguf'
                if not model.is_file():raise ModelBlocked('缺少本机语言模型，请完整解压。')
                try:self._spawn(device)
                except OSError as exc:raise ModelBlocked('本机推理服务无法启动。') from exc
                threading.Thread(target=self._watch,args=(self.process,self.port),daemon=True).start()
            return {**cfg,'builtin':True,'model':PRESETS[LOCAL][1],'base_url':f'http://127.0.0.1:{self.port}/v1','api_key':self.secret}

class Ears:
    def __init__(self,report=None):
        self.report=report or machine()
        self.model=None
        self.stream=None
        self.audio=[]
        self.lock=threading.Lock()

    def begin(self):
        if not self.report.asr_ok:raise ModelBlocked(self.report.asr_reason)
        if self.stream:return
        import sounddevice as sd
        self.audio=[]
        def callback(data,frames,timing,status):
            if len(self.audio)<300:self.audio.append(data[:,0].copy())
        self.stream=sd.InputStream(samplerate=16000,channels=1,dtype='float32',blocksize=1024,callback=callback)
        try:self.stream.start()
        except Exception:
            stream,self.stream=self.stream,None
            stream.close()
            raise
    def stop(self):
        stream,self.stream=self.stream,None
        if stream:stream.close()
        return np.concatenate(self.audio) if self.audio else np.array([],dtype=np.float32)
    def transcribe(self,audio,sample_rate=16000):
        if not self.report.asr_ok:raise ModelBlocked(self.report.asr_reason)
        if len(audio)<sample_rate*.2 or np.max(np.abs(audio))<.003:return ''
        with self.lock:
            if self.model is None:
                dll=R/'deps/Scripts'
                sys.path.insert(0,str(R/'deps'))
                self.libdir=os.add_dll_directory(str(dll))
                self.lib=ctypes.WinDLL(str(dll/'onnxruntime.dll'))
                import sherpa_onnx
                d=R/'models/asr'
                self.model=sherpa_onnx.OfflineRecognizer.from_sense_voice(model=str(d/'model.int8.onnx'),
                    tokens=str(d/'tokens.txt'),num_threads=3,use_itn=True)
            s=self.model.create_stream()
            s.accept_waveform(sample_rate,audio)
            self.model.decode_stream(s)
            return re.sub(r'<\|.*?\|>','',s.result.text).strip()

class Voice:
    def __init__(self,children,run,notify,report=None):
        self.report=report or machine()
        self.run=run
        self.children=children
        self.notify=notify
        self.tasks=queue.Queue()
        self.proc=None
        self.generation=0
        self.counter=0
        self.enabled=False
        self.size=DEFAULT_VOICE
        self.active=None
        # say() supersedes all earlier orders. A cancelled worker may still
        # be draining its pipe while the newest order waits in the queue.
        self._phase=None
        # Remain silent until the first confirmed game setting. Never multiply
        # by the old, independent AI volume saved in an earlier profile.
        self.volume=0.
        self.lock=threading.RLock()
        threading.Thread(target=self.loop,daemon=True).start()
    def start(self):
        # The synthesis queue owns stdout. Finish the startup handshake before
        # reading PCM packets, without holding the settings lock while loading.
        with self.lock:
            if not self.enabled:return None
            if not self.report.voice_ok:raise ModelBlocked(self.report.voice_reason)
            if self.proc is not None and self.proc.poll() is None:return self.proc
            self.generation+=1
            generation,size=self.generation,self.size
            started=time.monotonic()
            def progress(percent,stage):
                self.notify('voice_load',dict(generation=generation,size=size,percent=percent,
                    stage=stage,elapsed_s=round(time.monotonic()-started,3)))
            progress(1,'start')
            py=R/'voice/python/python.exe'
            worker=ROOT/'voice'/VOICE_MODELS[size]
            # The speech worker has its own interpreter and packages. Preserve
            # PATH and driver variables, never inherit a host Python home or site.
            env={k:v for k,v in os.environ.items() if not k.upper().startswith('PYTHON')}
            env.update(PYTHONUTF8='1',PYTHONNOUSERSITE='1',CHAT_BAR_TTS_SIZE=size,
                       CHATBAR_GPU_UUID=self.report.gpu_uuid,
                       CHAT_BAR_PROGRESS='1',CHAT_BAR_PREWARM='1')
            try:
                check_free(self.report,2048 if size=='V2 Pro' else 2800)
                with (self.run/'synthesis.log').open('ab') as err:
                    p=self.proc=self.children.spawn([py,'-s','-u',worker],cwd=ROOT,
                         env=env,stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE,stderr=err,encoding='utf8',errors='replace',bufsize=1)
            except Exception:
                progress(0,'failed')
                raise
        # On a new install the first load may spend over two minutes on
        # disk and module imports. Limit stalls, not the sum of healthy stages.
        def guard():
            timer=threading.Timer(150,lambda:p.terminate() if p.poll() is None else None)
            timer.daemon=True
            timer.start()
            return timer
        watchdog=guard()
        try:
            last=1
            while True:
                packet=json.loads(p.stdout.readline())
                percent,stage=packet['progress'],packet['stage']
                if (type(percent) is not int or not last<percent<=100 or not isinstance(stage,str)
                        or not stage.isalpha() or (stage=='ready')!=(percent==100)):
                    raise ValueError('Voice startup failed')
                with self.lock:
                    if self.proc is not p or self.generation!=generation:return None
                    progress(percent,stage)
                    if stage=='ready':return p
                    watchdog.cancel()
                    watchdog=guard()
                    last=percent
        except Exception:
            with self.lock:
                if self.proc is not p or self.generation!=generation:return None
                self.proc=None
                if p.poll() is None:p.terminate()
                progress(0,'failed')
            raise
        finally:watchdog.cancel()
    def configure(self,cfg):
        with self.lock:
            new_size=voice_size(cfg.get('size'))
            self.enabled=cfg['voice'] and self.report.voice_ok
            if new_size!=self.size or not self.enabled:
                self.cancel('model_change' if self.enabled else 'disabled')
                self.size=new_size
                self.generation+=1
                if self.proc and self.proc.poll() is None:self.proc.terminate()
                self.proc=None
                if not self.enabled:
                    self.notify('voice_load',dict(generation=self.generation,size=None,percent=0,stage='off',elapsed_s=0))
            if self.enabled:self.tasks.put(None)
    def set_volume(self,gain):
        if type(gain) not in (int,float) or not 0<=gain<=1:return False
        with self.lock:
            if self.volume==gain:return True
            self.volume=float(gain)
            if not gain:self.cancel('muted')
        return True
    @staticmethod
    def _ear(req):
        delivery=req.get('delivery')
        ear=delivery.get('ear') if isinstance(delivery,dict) else None
        return ear if ear in ('left','right') else None
    def _playback(self,rate,stop,ear):
        trim=self._balance()
        output=Playback(rate,stop,ear=ear) if ear else Playback(rate,stop)
        output.live_gain=lambda:self.volume*trim
        return output
    def _balance(self):
        return 10**(VOICE_TRIM_DB[self.size]/20)
    def cancel(self,reason='cancel'):
        with self.lock:
            order,phase=self.counter,self._phase
            self._phase=None
            self.counter+=1
            if self.active:
                stop,marker=self.active
                stop.set()
                if marker:
                    try:marker.touch()
                    except OSError:pass
            winsound.PlaySound(None,0)
            self.notify('synth','')
            if phase:
                if reason not in ('replaced','muted','disabled','model_change','settings',
                                  'recording','context','story','story_cancel','shutdown'):
                    reason='cancel'
                self.notify('speech_cancelled',dict(order=order,phase=phase,reason=reason,
                            started=phase in ('playing','draining')))
    def say(self,text,lang,delivery,key=''):
        with self.lock:
            if not text or not self.enabled or self.volume<=0:return
            self.cancel('replaced')
            self._phase='queued'
            self.tasks.put((self.counter,dict(text=text,language=lang,delivery=delivery,story_key=key),time.monotonic()))

    def _play_event(self,order,stop,event=None,**data):
        # A simultaneous cancel must see the same phase as the event log.
        with self.lock:
            if stop.is_set():return False
            if self.counter==order and self._phase:
                # stream_end and a completed whole WAV close the order.
                self._phase={'playing':'playing','stream_complete':'draining'}.get(event)
            if event:self.notify(event,dict(order=order,**data))
            return not stop.is_set()

    def _stream(self,p,req,order,stop,started,voice_format=None):
        """Drain the response even on cancellation. Do not consume the next line's audio."""
        output=None
        fallback=False
        final=False
        expected,rate=voice_format or VOICE_FORMATS[self.size]
        def elapsed():return round(time.monotonic()-started,3)
        try:
            try:
                if not stop.is_set():output=self._playback(rate,stop,self._ear(req))
            except Exception as exc:
                fallback=True
                self.notify('stream_fallback',dict(reason=type(exc).__name__,order=order))
            while True:
                packet=json.loads(p.stdout.readline())
                if not isinstance(packet,dict) or type(packet.get('ok')) is not bool:
                    raise ValueError('Unexpected worker response')
                if 'chunk' not in packet:
                    final=True
                    break
                if stop.is_set():continue
                if packet.get('ok') is not True or packet.get('checkpoint')!=expected or packet.get('sample_rate')!=rate:
                    raise ValueError('Unexpected PCM source')
                if fallback:continue
                samples=base64.b64decode(packet['chunk'],validate=True)
                if not samples or len(samples)%2 or output.frames+len(samples)//2>rate*60:
                    raise ValueError('Invalid PCM chunk')
                first=not output.started
                if first:
                    delay=first_block_delay(expected,rate,len(samples)//2,packet.get('more'))
                    if delay and stop.wait(delay):continue
                try:output.add(samples,1)
                except Exception as exc:
                    if output.started:raise
                    fallback=True
                    self.notify('stream_fallback',dict(reason=type(exc).__name__,order=order))
                    continue
                if first and not stop.is_set():
                    self._play_event(order,stop,'playing',speech=req['language'],checkpoint=expected,
                        seconds=None,streaming=True,first_s=elapsed(),prefill_s=round(delay,3),
                        first_audio_s=round(len(samples)/(2*rate),3),device_s=round(output.output.latency,3),
                        ear=self._ear(req) if getattr(output,'channels',1)==2 else None)
            if stop.is_set():return None
            if (packet.get('ok') is not True or packet.get('checkpoint')!=expected
                    or packet.get('sample_rate',rate)!=rate):
                raise RuntimeError('流式语音未生成')
            if fallback or not output.started:return packet
            if 'duration' in packet and packet['duration']!=round(output.frames/rate,3):
                raise ValueError('Incomplete audio stream')
            self._play_event(order,stop,'stream_complete',seconds=round(output.frames/rate,3),
                chunks=output.chunks,synthesis_s=elapsed(),signal_offset_s=output.signal_offset,
                voice_chars=sum(c.isalnum() for c in req['text']),segments=packet.get('segments',[]))
            output.drain()
            if not stop.is_set():
                self._play_event(order,stop,'stream_end',starved_ms=round(output.gaps*1000/rate,2),
                     underflows=output.underflows,callback_s=round(output.first_callback-started,3))
            return None
        finally:
            if not final:
                # An unread response may still contain PCM. Do not hand this
                # process to the next order while terminate() is pending.
                with self.lock:
                    if self.proc is p:self.proc=None
                    if p.poll() is None:p.terminate()
            if output:output.close()

    @staticmethod
    def _wav_stamp(wav):
        try:stat=wav.stat()
        except FileNotFoundError:return None
        return stat.st_ino,stat.st_mtime_ns,stat.st_size

    def _whole(self,wav,order,stop,req,result):
        import wave,io
        expected,rate=VOICE_FORMATS[self.size]
        if (result.get('ok') is not True or result.get('checkpoint')!=expected
                or result.get('sample_rate',rate)!=rate):
            raise RuntimeError('语音模型不匹配')
        with wave.open(str(wav),'rb') as f:
            params=f.getparams()
            if (params.sampwidth!=2 or params.nchannels!=1 or params.framerate!=rate
                    or not 0<params.nframes<=rate*60):
                raise ValueError('Unexpected WAV format')
            frames=f.readframes(f.getnframes())
            if (len(frames)!=2*params.nframes
                    or ('duration' in result and result['duration']!=round(params.nframes/rate,3))):
                raise ValueError('Incomplete WAV')
        if order!=self.counter or stop.is_set() or not self.volume:return
        info=dict(seconds=round(params.nframes/params.framerate,2),speech=req['language'],checkpoint=result.get('checkpoint'))
        output=None
        try:
            output=self._playback(params.framerate,stop,self._ear(req))
            if getattr(output,'channels',1)==2:info['ear']=self._ear(req)
            output.add(frames,1)
            if stop.is_set():return
            self._play_event(order,stop,'playing',**info)
            output.drain()
            self._play_event(order,stop)
            return
        except Exception:
            if output and output.started:raise
        finally:
            if output:output.close()
        # Only if PortAudio cannot start. Mute also cancels this OS fallback.
        buf=io.BytesIO()
        with wave.open(buf,'wb') as f:
            f.setparams(params)
            signal=np.frombuffer(frames,'<i2')
            ear=self._ear(req)
            if ear:
                f.setnchannels(2)
                signal=whisper_pcm(signal,ear)
                info['ear']=ear
            f.writeframes(scale_pcm(signal,self._balance()*self.volume).tobytes())
        if order==self.counter and not stop.is_set() and self.volume:
            if self._play_event(order,stop,'playing',**info):
                winsound.PlaySound(buf.getvalue(),winsound.SND_MEMORY|winsound.SND_NODEFAULT)
                self._play_event(order,stop)
    def loop(self):
        while True:
            item=self.tasks.get()
            order=self.counter
            marker=None
            stop=threading.Event()
            try:
                if not self.enabled:continue
                if not item:
                    self.start()
                    continue
                order,req,started=item
                if order!=self.counter:continue
                p=self.start()
                with self.lock:
                    if p is None or order!=self.counter:continue
                    voice_format=VOICE_FORMATS[self.size]
                    marker=self.run/f'.cancel-{order}'
                    req.update(stream=True,cancel_path=str(marker))
                    self.active=(stop,marker)
                    self._phase='synthesizing'
                wav=self.run/'line.wav'
                previous=self._wav_stamp(wav)
                self.notify('synth','正在合成语音…')
                p.stdin.write(json.dumps({**req,'path':str(wav)},ensure_ascii=False)+'\n')
                p.stdin.flush()
                def abort(process=p):
                    if process.poll() is None:process.terminate()
                watchdog=threading.Timer(70,abort)
                watchdog.daemon=True
                watchdog.start()
                try:
                    result=self._stream(p,req,order,stop,started,voice_format)
                finally:watchdog.cancel()
                if order!=self.counter:continue
                if result is None:
                    self.notify('synth','')
                    continue
                if self._wav_stamp(wav)==previous:raise ValueError('No fresh WAV from worker')
                self._whole(wav,order,stop,req,result)
                self.notify('synth','')
            except Exception as e:
                with self.lock:
                    if order==self.counter:
                        if item:self._phase=None
                        self.notify('synth','语音不可用 · '+(str(e) if isinstance(e,ModelBlocked) else type(e).__name__))
            finally:
                with self.lock:
                    if item and order==self.counter:self._phase=None
                    if self.active and self.active[0] is stop:self.active=None
                    if marker:
                        try:marker.unlink(missing_ok=True)
                        except OSError:pass

