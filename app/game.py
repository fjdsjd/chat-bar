"""Headless model services. All game-facing controls and subtitles are Unreal widgets."""
import sys,traceback,time,threading,json,os
from pathlib import Path
import win32gui,win32api,win32process
from PyQt6.QtWidgets import QApplication,QMessageBox
from PyQt6.QtCore import QObject,pyqtSignal,QTimer
from .services import Children,Voice,Profiles,Ears,DATA,LOCAL,Local,PRESETS,VOICE_MODELS,voice_size,decode
from .services import machine,ModelBlocked,check_endpoint
from .session import Session,ROOT,R,atomic
from .ipc import Pipe
from brain import Brain
from brain.agent import Config

def thread(fn):
    threading.Thread(target=fn,daemon=True).start()

LANGUAGES=('zh','ja')
SPEECH=('same','zh','ja')
MIC_MODES=('hold','toggle')
VK_C,VK_V=0x43,0x56
MODIFIERS={0x10,0x11,0x12,0x5b,0x5c}
INPUT_KEYS={VK_C,VK_V,0x77,0x0d,0x1b}|MODIFIERS
SIZES=tuple(VOICE_MODELS)
VOICE_OFF=len(SIZES)+1
NAMES=tuple(PRESETS)

def sanitized(value):
    return ' '.join(str(value).replace('\x00','').splitlines())

def options_text(cfg,report=None,paused=''):
    # Never round-trip a saved credential through the game.
    values=dict(preset=NAMES.index(cfg['preset'])+1,language=LANGUAGES.index(cfg['language'])+1,
                mic_mode=MIC_MODES.index(cfg.get('mic_mode','hold'))+1,
                speech=SPEECH.index(cfg['speech'])+1,battle=1 if cfg['battle'] else 2,
                story=1 if cfg['story'] else 2,size=SIZES.index(voice_size(cfg.get('size')))+1 if cfg['voice'] else VOICE_OFF)
    if report:
        card=(report.gpu_name or next(iter(report.display_names),'')).replace('NVIDIA GeForce ','').replace(' Laptop GPU','')
        values.update(hardware=f"{card or '无可用独显'} · {round(report.ram_mib/1024)}GB内存",
                      local_block=report.local_reason,voice_block=report.voice_reason,
                      asr_block=report.asr_reason,disabled=int(bool(paused)),pause_reason=paused)
    for i,name in enumerate(NAMES,1):
        p=decode(name,cfg)
        values.update({f'url{i}':p['base_url'],f'model{i}':p['model'],f'key{i}':int(bool(p['api_key']))})
    return '\n'.join(f'{k}={sanitized(v)}' for k,v in values.items())

def parse_options(cfg,raw):
    lines=dict(x.split('=',1) for x in raw.splitlines() if '=' in x)
    def choice(key,seq):
        i=int(lines[key])
        if not 1<=i<=len(seq):raise ValueError(key)
        return seq[i-1]
    name=choice('preset',NAMES)
    p=decode(name,cfg)
    if name!=LOCAL:
        new=lines.get('key','').strip()
        url=lines['url'].strip()
        if new=='-' or lines.get('clear')=='1' or p['base_url']!=url:p['api_key']=''
        if new and new!='-':p['api_key']=new
        p.update(base_url=url,model=lines['model'].strip())
    options=dict(language=choice('language',LANGUAGES),speech=choice('speech',SPEECH),
                 mic_mode=choice('mic_mode',MIC_MODES) if 'mic_mode' in lines else cfg.get('mic_mode','hold'),
                 battle=choice('battle',(True,False)),story=choice('story',(True,False)),
                 voice=int(lines['size'])!=VOICE_OFF,
                 size=choice('size',(*SIZES,voice_size(cfg.get('size')))))
    # Older UI packets may still contain the obsolete slider. Preserve it
    # for compatibility only. Playback reads the game's own mix instead.
    if 'volume' in lines:options['volume']=choice('volume',range(100,-1,-10))
    if not Config.parse(p).endpoint():raise ValueError('endpoint')
    return name,p,options

class Controller(QObject):
    notice=pyqtSignal(str,object)
    def __init__(self,session,dev=False):
        super().__init__()
        self.dev=dev
        self.done=False
        self.session=session
        self.run=session.run
        self.children=Children()
        self.profiles=Profiles(R/'testing' if dev else DATA)
        self.hardware=machine()
        self.log('hardware',**self.hardware.details())
        self.local=Local(self.children,self.hardware)
        self.voice=Voice(self.children,self.run,self.notice.emit,self.hardware)
        self.ears=Ears(self.hardware)
        self.inflight=0
        self.epoch=0
        self.voice_story=None
        self.lines={}
        self.waiting={}
        self.history=[]
        self.active_id=None
        self.scene=0
        self.held=set()
        self.text_open=False
        self.settings_open=False
        self.input=None
        self.recording=False
        self.settings=dict(self.profiles.cfg)
        self.paused=''
        if not self.hardware.voice_ok:self.settings['voice']=False
        self.notice.connect(self.receive)
        self.pipe=Pipe(lambda raw:self.notice.emit('pipe',raw))
        atomic(self.run/'incoming.pipe',self.pipe.name)
        self.status=''
        self.audio_status=''
        self.speaking=False
        self.serial=self.output=self.captured=self.utterance=0
        self.last_decision=0
        self.record_until=0.
        self.brain=Brain()
        try:
            self.brain.configure(self.resolved(self.settings['preset'],self.profiles.current()))
        except ModelBlocked as exc:
            self.pause_model(str(exc))
        self.configure()
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(23)
        self.log('controller_ready',battle=self.settings['battle'],language=self.lang,speech=self.spoken,
                 preset=self.settings['preset'] if not self.paused else '未启用',
                 voice=self.voice.size if self.voice.enabled else '关闭',accelerated_local=self.local.accelerated)

    def log(self,kind,**values):
        with (self.run/'controller.jsonl').open('a',encoding='utf8') as out:
            out.write(json.dumps({'t':round(time.time(),3),'kind':kind,**values},ensure_ascii=False)+'\n')

    def cmd(self,code,s=''):
        atomic(self.run/f'cmd-{self.output}.txt',code+'\n'+str(s))
        self.output+=1

    def note(self,s):
        self.status=s
        self.cmd('status',s)

    def pause_model(self,reason):
        # Keep the last saved preset intact. Selecting an editable remote draft
        # never authorizes a request, even when an old encrypted key exists.
        self.paused=reason
        self.log('model_blocked',reason=reason)
        if self.settings['preset']==LOCAL:
            self.settings['preset']='DeepSeek'

    def resolved(self,name,profile,options=None):
        check_endpoint(self.hardware,name,profile)
        cfg={**profile,'timeout':10.5}
        if name!=LOCAL:return cfg
        options=options or self.settings
        reserve=5100 if options['size']=='V2 Pro' else 5900
        return self.local.config({**cfg,
            'vram_min':3500 if self.voice.proc or not options['voice'] else reserve})

    def configure(self):
        self.voice.configure({**self.settings,'voice':self.settings['voice'] and not self.paused})
        for name in ['battle','story']:
            flag=self.run/(name+'.enabled')
            if self.settings[name] and not self.paused:atomic(flag,'1')
            else:flag.unlink(missing_ok=True)
        self.lang=self.settings['language']
        self.spoken=self.settings['speech']
        if self.spoken=='same':self.spoken=self.lang
        self.brain.voice_language=self.spoken if self.voice.enabled and self.voice.volume>0 else None
        atomic(self.run/'options.txt',options_text(self.settings,self.hardware,self.paused))

    def save(self,name,p,opts):
        try:
            if opts['voice'] and not self.hardware.voice_ok:raise ModelBlocked(self.hardware.voice_reason)
            resolved=self.resolved(name,{**p,'language':opts['language']},opts)
        except ModelBlocked as exc:
            self.note(str(exc))
            return
        if self.recording:self.discard()
        self.profiles.save(name,p,**opts)
        self.settings=dict(self.profiles.cfg)
        self.paused=''
        self.epoch+=1
        self.utterance+=1
        self.inflight=0
        self.waiting.clear()
        self.cmd('clear')
        self.voice.cancel('settings')
        if name!=LOCAL:self.local.stop()
        self.brain.configure(resolved)
        if not self.settings['battle']:self.last_decision=0
        self.configure()
        self.cmd('saved','AI 配置已保存。')
        self.log('settings_applied',preset=name,battle=self.settings['battle'],language=self.lang,speech=self.spoken)

    def test(self,n,p,o):
        def worker():
            try:
                b=Brain(self.resolved(n,{**p,'language':o['language']},o))
                if n==LOCAL and not self.local.ready.wait(18):
                    raise ModelBlocked(self.local.failure() or '本机模型尚未就绪，请稍后再试。')
                s='已连接，工具调用正常' if b.check() else b.last_error
            except ModelBlocked as exc:s=str(exc)
            except Exception:s='测试失败，请检查模型和地址。'
            self.notice.emit('tested',s)
        thread(worker)

    def incoming(self,raw):
        kind,_,body=raw.partition('\n')
        if kind=='chat':
            self.talk(' '.join(body.split())[:300])
        elif kind=='ai_hand' and not self.paused and self.settings['battle']:
            try:
                self.brain.native_hand(json.loads(body))
            except (ValueError,TypeError):
                return
        elif kind=='decision':
            self.bridge(kind,json.loads(body))
        elif kind in ('check','save'):
            try:
                n,p,o=parse_options(self.settings,body)
            except (ValueError,KeyError,IndexError):
                self.note('请检查服务地址、模型名和选项。远程地址使用 HTTPS。')
                return
            if kind=='check':self.test(n,p,o)
            else:self.save(n,p,o)

    def record(self):
        if getattr(self,'paused',''):
            self.cmd('mic','AI 未启用，请先在设置中配置模型服务。')
            return
        report=getattr(self,'hardware',None)
        if report and not report.asr_ok:
            self.cmd('mic',report.asr_reason)
            return
        if self.ears.stream:return
        try:
            self.utterance+=1
            self.cmd('clear_taunt')
            self.voice.cancel('recording')
            self.ears.begin()
            self.recording=True
            self.cmd('mic_live','正在听…　'+('再按 V 发送' if self.settings.get('mic_mode')=='toggle' else '松开 V 发送'))
            self.captured+=1
            n=self.captured
            QTimer.singleShot(18000,lambda:self.release() if self.captured==n else None)
        except ModelBlocked as exc:self.cmd('mic',str(exc))
        except Exception:self.cmd('mic','请检查默认输入设备与麦克风权限。')

    def release(self):
        if not self.ears.stream:return
        self.recording=False
        try:audio=self.ears.stop()
        except Exception:
            self.captured+=1
            self.record_until=0
            self.cmd('mic','录音中断，请检查默认输入设备。')
            return
        self.record_until=time.monotonic()+1.4
        self.cmd('mic','正在识别…')
        epoch,capture=self.epoch,self.captured
        def worker():
            try:s=self.ears.transcribe(audio)
            except Exception:s=None
            self.notice.emit('heard',(epoch,capture,s))
        thread(worker)

    def discard(self):
        self.captured+=1
        self.record_until=0
        if self.recording:
            self.recording=False
            try:self.ears.stop()
            except Exception:pass
        self.cmd('mic','')

    def preview(self,lang):
        if self.paused or not self.hardware.voice_ok:
            self.note(self.hardware.voice_reason or '请先配置并保存模型服务。')
            return
        if not self.voice.enabled or self.voice.volume==0:
            self.note('请开启语音合成后保存。' if not self.voice.enabled else '请在声音设置中调高语音音量。')
            return
        self.voice_story=None
        self.voice.say('ダーリン、もう一杯どう？' if lang=='ja' else '亲爱的，这一杯，陪我慢慢喝吧。',lang,{})

    def talk(self,s):
        if not s:return False
        if getattr(self,'paused',''):
            self.cmd('mic','AI 未启用，请先在设置中配置模型服务。')
            return False
        if self.inflight>=2:
            self.cmd('mic','等一下嘛…')
            return False
        self.cmd('clear_taunt')
        self.inflight+=1
        if self.inflight==1:self.cmd('thinking','1')
        self.history.append(('你',s))
        self.ask('chat',s,self.scene)
        return True

    def ask(self,kind,arg='',token=None):
        epoch=self.epoch
        def worker():
            start=time.monotonic()
            try:
                if kind=='story':value=self.brain.story(arg)
                elif kind=='decision':value=self.brain.native_decide(arg)
                elif kind=='discard':value=self.brain.native_discard(arg)
                elif kind=='taunt':value=self.brain.taunt()
                else:value=self.brain.chat(arg)
                error=self.brain.last_error
                delivery=self.brain.last_delivery if kind not in ('decision','discard') else {}
                stats=self.brain.last_stats
            except Exception as ex:
                error=type(ex).__name__
                value=None
                delivery={}
                stats=dict(source='exception')
            self.notice.emit('answer',(epoch,kind,token,arg,value,error,delivery,round(time.monotonic()-start,2),stats))
        thread(worker)

    def speak(self,line,delivery,key=''):
        self.utterance+=1
        ticket=self.utterance
        if not line or not self.voice.enabled or self.voice.volume==0 or self.recording:return
        lang,target=self.lang,self.spoken
        spoken=getattr(line,'spoken',None) if getattr(line,'voice_language',None)==target else None
        if target==lang or spoken:
            if self.dev:
                self.log('lab_dub',text=str(line),spoken=str(line if target==lang else spoken),language=target)
            self.voice.say(line if target==lang else spoken,target,delivery,key)
            return
        self.log('translation_fallback',ticket=ticket,target=target,subtitle_chars=sum(c.isalnum() for c in line))
        def worker():
            try:
                s=self.brain.translate(line,lang,target)
                stats=dict(self.brain.last_stats,error=self.brain.last_error)
            except Exception as ex:
                s=''
                stats=dict(source='exception',error=type(ex).__name__)
            self.notice.emit('translated',(ticket,s,target,delivery,key,stats))
        thread(worker)

    def receive(self,kind,data):
        if self.done:return
        if kind=='pipe':self.incoming(data)
        elif kind=='translated':
            ticket,line,lang,delivery,key,stats=data
            current=ticket==self.utterance
            self.log('translation_ready' if line else 'translation_failed',ticket=ticket,current=current,**stats)
            if current and line:self.voice.say(line,lang,delivery,key)
        elif kind=='answer':
            epoch,task,token,arg,value,err,delivery,elapsed,stats=data
            paired=bool(getattr(value,'spoken',None) and getattr(value,'voice_language',None)==self.spoken)
            lengths={}
            if task not in ('decision','discard') and value:
                lengths['subtitle_chars']=sum(c.isalnum() for c in value)
                if paired:lengths['dub_chars']=sum(c.isalnum() for c in value.spoken)
            self.log('inference',task=task,ok=bool(value) and not err,error=err,elapsed=elapsed,
                     delivery=delivery,paired=paired,story_id=token if task=='story' else None,
                     **lengths,**stats)
            if task in ('decision','discard'):
                move=str(value or '') if epoch==self.epoch and self.settings['battle'] else ''
                if move not in [a['id'] for a in arg.get('actions',[])]:move=''
                atomic(self.run/f'decision-{token}.txt',move)
                return
            if epoch!=self.epoch:return
            if task=='story':
                if self.active_id!=token:return
                line=' '.join((value or '').split())
                self.lines[token]=(value if line else '',delivery,arg)
                seconds=(2.5 if self.voice.enabled else 0)+.2*len(line)+(2.8 if self.spoken!=self.lang else 0)
                atomic(self.run/f'story-{token}.txt',f'{line}\n{seconds:.2f}' if line else '')
                return
            if task=='chat':
                self.inflight=max(0,self.inflight-1)
                if not self.inflight:self.cmd('thinking','0')
            if value and not (task=='taunt' and (self.inflight or self.recording)):
                self.history.append(('梵醺儿',value))
                del self.history[:-40]
                self.serial+=1
                self.waiting[self.serial]=(value,delivery)
                self.waiting.pop(self.serial-6,None)
                self.cmd('taunt' if task=='taunt' else 'line',str(self.serial)+'\n'+sanitized(value))
                if not hasattr(self.session,'game'):self.bridge('chat_play',dict(id=self.serial))
        elif kind=='tested':
            self.note(data)
            self.log('connection_test',result=data)
        elif kind=='heard':
            epoch,capture,s=data
            if epoch!=self.epoch or capture!=self.captured:return
            self.record_until=0
            if s:
                self.cmd('mic','')
                self.talk(s)
            else:self.cmd('mic','没有听清，请重试。' if s=='' else '本机识别不可用。')
        elif kind=='voice_load':
            if data['generation']!=self.voice.generation:return
            index=SIZES.index(data['size'])+1 if data['size'] else 0
            self.cmd('voice_load',f"{index} {data['percent']} {data['stage']}")
            self.log('voice_load',**data)
        elif kind=='synth':
            self.audio_status=data
            if data.startswith('语音不可用'):
                self.speaking=False
                self.log('speech_error',description=data)
            if data:self.note(data)
            else:
                self.speaking=False
                # A finished or cancelled preview must not replace a newer
                # save/connection message or leave a busy label on the page.
                if self.settings_open and self.status in ('正在合成语音…','正在播放…'):
                    self.note('点击「试听语音」可再次播放。')
        elif kind in ('stream_complete','stream_end','stream_fallback','speech_cancelled'):
            self.log(kind,**data)
        elif kind=='playing':
            self.log('playing',**data,story_id=self.voice_story)
            self.audio_status='梵醺儿正在说话…'
            self.speaking=True
            self.note('正在播放…')

    def offer(self,d):
        token=d.get('id')
        if type(token) is not int or token<=0:return
        if self.paused:
            atomic(self.run/f'decision-{token}.txt','')
            return
        if d.get('task')=='discard':
            if self.settings['battle'] and d.get('enabled'):
                self.ask('discard',d,token)
            else:
                atomic(self.run/f'decision-{token}.txt','')
            return
        self.last_decision=token
        view=self.brain.native_public(d)
        if not view or not self.settings['battle'] or not view.get('enabled',True):
            atomic(self.run/f'decision-{token}.txt','')
            return
        started=time.monotonic()
        self.log('decision_requested',n=token,round=view['round'],phase=view['phase'])
        def dispatch():
            if self.done:return
            if self.paused or self.last_decision!=token or not self.settings['battle']:
                atomic(self.run/f'decision-{token}.txt','')
                return
            now=time.monotonic()
            if (self.recording or self.record_until>now) and now-started<5:
                QTimer.singleShot(100,dispatch)
                return
            self.ask('decision',d,token)
        QTimer.singleShot(1300,dispatch)

    def bridge(self,k,d):
        if k=='ready' and self.paused:
            self.cmd('mic',self.paused+' 请在 AI 配置中选择服务。')
        elif k=='typing':
            self.text_open=bool(d.get('active'))
            if self.text_open and (self.recording or self.record_until):self.discard()
        elif k=='settings_state':
            self.settings_open=bool(d.get('active'))
            if self.settings_open and (self.recording or self.record_until):self.discard()
        elif k=='voice_volume':
            if self.voice.set_volume(d.get('gain')):
                self.brain.voice_language=self.spoken if self.voice.enabled and self.voice.volume else None
                if self.dev:self.log('voice_volume',gain=self.voice.volume)
        elif k=='decision':self.offer(d)
        elif k=='public':
            view=self.brain.native_public(d)
            if not view:return
            self.log('public',turn=view['turn'],phase=view['phase'],round=view['round'],first=view['first'],
                     revision=view.get('revision'),strengths=view.get('strengths'),
                     player_hand=view.get('player',{}).get('hand_count'),ai_hand=view.get('ai',{}).get('hand_count'))
            if self.paused or not self.settings['battle'] or not view.get('enabled',True) or view['turn']!='player' or view['phase'] in ('bottle','over'):
                self.cmd('clear_taunt')
            elif not d.get('refresh') and not self.inflight and not self.recording:
                self.ask('taunt')
        elif k=='native_end':
            self.brain.native_end()
            self.last_decision=0
            self.cmd('clear')
        elif k=='chat_play':
            args=self.waiting.pop(d['id'],None)
            if args:
                self.log('speech_display',n=d['id'])
                self.voice_story=None
                self.speak(*args)
        elif k=='preview':self.preview(self.spoken)
        elif k=='story' and self.paused:
            if type(d.get('id')) is int:atomic(self.run/f"story-{d['id']}.txt",'')
        elif k in ('context','story'):
            self.scene+=1
            self.utterance+=1
            self.voice.cancel(k)
            if k=='context':self.brain.context_key(d['key'])
            else:
                self.active_id=d['id']
                self.ask('story',d['key'],d['id'])
        elif k=='story_play':
            n=d['id']
            if n in self.lines and self.active_id==n:
                line,delivery,key=self.lines.pop(n)
                self.brain.commit_story(line,key)
                self.voice_story=n
                self.speak(line,delivery,key)
        elif k=='story_cancel':
            n=d['id']
            self.lines.pop(n,None)
            if self.active_id==n:self.active_id=None
            if self.voice_story==n:
                self.utterance+=1
                self.voice.cancel('story_cancel')
                self.voice_story=None
        elif k in ('error','story_error','interface_error','native_error'):
            self.log('lua_failure',where=d.get('where',k))

    def keys(self):
        active=win32gui.GetForegroundWindow()
        focus=active and win32process.GetWindowThreadProcessId(active)[1]==self.session.game.pid
        down={k for k in INPUT_KEYS if focus and win32api.GetAsyncKeyState(k)&0x8000}
        self.handle_keys(down,bool(focus))

    def handle_keys(self,down,focus):
        previous,self.held=self.held,set(down)
        if not focus:
            # Sample new edges only after returning to the game. A held V
            # must not start another recording when the window regains focus.
            self.held=None
            if self.recording or self.record_until:self.discard()
            if previous is not None and (self.text_open or self.settings_open):self.cmd('blur')
            return
        if previous is None:
            if self.settings_open:self.cmd('resume')
            return
        pressed=down-previous
        if self.recording and (self.settings_open or self.text_open):
            self.discard()
        if 0x1b in pressed:
            if self.recording or self.record_until:self.discard()
            self.cmd('cancel')
            return
        if not self.settings_open and not self.text_open and VK_C in pressed and not down & MODIFIERS:
            if self.recording or self.record_until:self.discard()
            self.cmd('text')
            self.text_open=True
            return
        toggle=self.settings.get('mic_mode')=='toggle'
        if self.recording and not toggle and VK_V in previous and VK_V not in down:
            self.release()
        if down & MODIFIERS:return
        if 0x0d in pressed:
            if self.text_open or self.settings_open:self.cmd('enter')
            return
        if self.settings_open:return
        if self.text_open:return
        if 0x77 in pressed:
            if self.recording or self.record_until:self.discard()
            self.cmd('settings')
        elif VK_V in pressed:
            if not self.recording:self.record()
            elif toggle:self.release()

    def tick(self):
        g=self.session.game
        if g is None:return
        if g.poll() is not None:
            self.timer.stop()
            self.done=True
            QApplication.instance().quit()
            return
        if not self.paused and self.settings['preset']==LOCAL and (reason:=self.local.failure()):
            self.local.stop()
            self.epoch+=1
            self.utterance+=1
            self.last_decision=self.inflight=0
            self.waiting.clear()
            self.lines.clear()
            self.cmd('clear')
            self.pause_model(reason)
            self.brain.configure({})
            self.configure()
            self.cmd('saved',reason)
            self.cmd('mic',reason)
        self.keys()
        if not self.input:
            path=self.run/'events.jsonl'
            if not path.exists():return
            self.input=path.open('rb')
        for _ in range(75):
            pos=self.input.tell()
            line=self.input.readline()
            if not line:break
            if not line.endswith(b'\n'):
                self.input.seek(pos)
                break
            try:ev=json.loads(line)
            except ValueError:continue
            self.bridge(ev['kind'],ev['data'])

def run():
    dev='--lab' in sys.argv
    app=QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    session=None
    ctrl=None
    try:
        session=Session()
        ctrl=Controller(session,dev)
        session.launch(test=dev,dev=dev)
        def failure(exc_type,exc,tb):
            ctrl.log('exception',error=exc_type.__name__,location=traceback.extract_tb(tb)[-1].name)
            if dev:traceback.print_exception(exc_type,exc,tb)
        sys.excepthook=failure
        app.exec()
    except Exception as e:
        if dev:raise
        QMessageBox.critical(None,'Chat Bar 启动失败',str(e))
    finally:
        try:
            if ctrl:
                ctrl.done=True
                for fn in (ctrl.pipe.close,ctrl.ears.stop,ctrl.voice.cancel,ctrl.children.close):
                    try:fn()
                    except Exception:pass
        finally:
            if session:
                try:session.finish()
                except Exception as exc:
                    if dev:raise
                    QMessageBox.critical(None,'存档恢复遇到问题',str(exc)+'\n请退出游戏后运行「恢复原版.cmd」。')

if __name__=='__main__':run()
