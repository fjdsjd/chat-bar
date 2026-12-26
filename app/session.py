"""Locate the Steam install, run a private copy and restore save snapshots."""
from pathlib import Path
import ctypes,json,os,re,sys,shutil,subprocess,time,hashlib,msvcrt,tempfile,uuid,psutil

ROOT=Path(__file__).resolve().parents[1]
NAME="PUKEY_GODDESS_SHOT_TRICK"
APP_ID="4150720"
R=ROOT/'.runtime'
LOADER=R/'loader'
LOADER_FILES=('dwmapi.dll','ue4ss/UE4SS.dll','ue4ss/UE4SS-settings.ini','ue4ss/LICENSE')
GAME=R/'game'
BIN=GAME/NAME/'Binaries/Win64'
EXE=BIN/(NAME+'-Win64-Shipping.exe')
SHA="9c657b7870bdf0cb08d55b69c1507cf6adcf12938b225bd1109d7616cc5aa082"
SAVES=[Path(os.environ['LOCALAPPDATA'])/NAME/'Saved',Path.home()/'AppData/LocalLow/AllianceArts'/NAME]
STATE=R/'pending.json'

def atomic(path,s):
    tmp=path.with_name(path.name+'.tmp')
    tmp.write_text(s,encoding='utf-8',newline='\n')
    os.replace(tmp,path)

def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def _registry_paths():
    import winreg
    steam=r'SOFTWARE\Valve\Steam'
    uninstall=rf'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Steam App {APP_ID}'
    for hive,key,name in ((winreg.HKEY_CURRENT_USER,steam,'SteamPath'),
                          (winreg.HKEY_LOCAL_MACHINE,steam,'InstallPath'),
                          (winreg.HKEY_LOCAL_MACHINE,uninstall,'InstallLocation')):
        for view in (winreg.KEY_WOW64_32KEY,winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive,key,0,winreg.KEY_READ | view) as k:
                    value=winreg.QueryValueEx(k,name)[0]
            except OSError:
                continue
            if isinstance(value,str) and value:
                yield Path(os.path.expandvars(value))

def _drives():
    kernel=ctypes.windll.kernel32
    mask=kernel.GetLogicalDrives()
    for n in range(26):
        drive=chr(65+n)+':\\'
        if mask & (1<<n) and kernel.GetDriveTypeW(drive) in (2,3):
            yield Path(drive)

def _steam_roots():
    yield from _registry_paths()
    for key in ('ProgramFiles(x86)','ProgramFiles','ProgramW6432'):
        if os.environ.get(key):
            yield Path(os.environ[key])/'Steam'
    for drive in _drives():
        for folder in ('SteamLibrary','Steam','Program Files (x86)/Steam','Program Files/Steam',
                       'Games/Steam','Games/SteamLibrary',''):
            yield drive/folder

def _vdf_pairs(path):
    # Steam's modern "path" entries and legacy numbered libraries are quoted.
    try:
        data=path.read_text(encoding='utf-8-sig')
    except (OSError,UnicodeError):
        return
    for key,value in re.findall(r'"([^"\r\n]+)"[ \t]+"([^"\r\n]+)"',data):
        yield key.lower(),value.replace('\\\\','\\')

def _libraries(root):
    yield root
    for folder in ('steamapps','config'):
        for key,value in _vdf_pairs(root/folder/'libraryfolders.vdf'):
            if key=='path' or key.isdigit() or key.startswith('baseinstallfolder_'):
                path=Path(value)
                if path.is_absolute() and not path.drive.startswith('\\\\'):
                    yield path

def _candidates(root):
    # Also accept a selected executable, Win64 directory or steamapps/common.
    if root.suffix.lower()=='.exe':
        root=root.parent
    if (root.name.lower()=='win64' and root.parent.name.lower()=='binaries'
            and root.parent.parent.name.lower()==NAME.lower()):
        root=root.parents[2]
    yield root
    if root.name.lower()==NAME.lower() and (root/'Binaries').is_dir():
        yield root.parent
    if root.name.lower()=='common':
        root=root.parent
    if root.name.lower()=='steamapps':
        root=root.parent
    for library in _libraries(root):
        apps=library/'steamapps'
        yield apps/'common'/NAME
        for key,value in _vdf_pairs(apps/f'appmanifest_{APP_ID}.acf'):
            if key=='installdir' and value not in ('.','..') and Path(value).name==value:
                yield apps/'common'/value

def _choose_game():
    from PyQt6.QtWidgets import QApplication,QFileDialog
    app=QApplication.instance() or QApplication(sys.argv)
    choice=QFileDialog.getExistingDirectory(app.activeWindow(),f'请选择 Steam 游戏目录 {NAME}')
    if not choice:
        raise RuntimeError("已取消选择游戏目录。")
    return Path(choice)

def _find_game(roots):
    seen=set()
    problem=None
    for root in roots:
        if root in seen:continue
        for path in _candidates(root):
            if path in seen:continue
            seen.add(path)
            exe=path/EXE.relative_to(GAME)
            if not exe.is_file():continue
            if digest(exe)!=SHA:
                problem="游戏版本已变化，请重新核对模组适用版本。"
                continue
            if any((exe.parent/f).exists() for f in ('dwmapi.dll','ue4ss','steam_appid.txt')):
                problem="原版游戏目录中已有其它模组，请先恢复干净的 Steam 安装。"
                continue
            source=path.resolve()
            if R.resolve().is_relative_to(source) or source.is_relative_to(R.resolve()):
                raise RuntimeError("请将便携包和 Steam 游戏分别放在独立目录。")
            return source
    if problem:raise RuntimeError(problem)

def find_game(interactive=True):
    override=os.environ.get('CHAT_BAR_GAME','').strip().strip('"')
    roots=[Path(os.path.expandvars(override))] if override else _steam_roots()
    result=_find_game(roots)
    if result:return result
    if override:raise RuntimeError(f"CHAT_BAR_GAME 未指向已安装的游戏目录 {NAME}。")
    if interactive:
        result=_find_game([_choose_game()])
        if result:return result
    raise RuntimeError(f"找不到已安装的游戏目录 {NAME}。")

def __getattr__(name):
    # Keep the offline verification tool's STEAM import lazy during recovery.
    if name=='STEAM':return find_game(interactive=False)
    raise AttributeError(name)

def _session_path(run):
    # UE4SS io.open uses a narrow Windows path on some machines. Prefer an
    # absolute short name, then an ASCII path relative to the game's cwd.
    if run.as_posix().isascii():return run.as_posix()
    buf=ctypes.create_unicode_buffer(32768)
    n=ctypes.windll.kernel32.GetShortPathNameW(str(run),buf,len(buf))
    if 0<n<len(buf) and buf.value.isascii():
        return Path(buf.value).as_posix()
    return Path(os.path.relpath(run,BIN)).as_posix()

def relocate(path,target):
    # Windows may still have an indexer or a crash reporter closing handles.
    for n in range(22):
        try:
            path.rename(target)
            return
        except PermissionError:
            if n==21:raise
            time.sleep(.2)

def inventory(p):
    if not p.is_dir():return {}
    return {x.relative_to(p).as_posix():digest(x) for x in p.rglob('*') if x.is_file()}

def snapshot(target):
    return {'exists':target.is_dir(),'hashes':inventory(target)}

def verify_profile(base):
    expected=json.loads((base/'profile.json').read_text(encoding='utf8'))
    if [snapshot(base/f'after{i}') for i in range(len(SAVES))]!=expected:
        raise RuntimeError("AI 模组存档不完整，已保留原存档。")

def prepare(run,dev=False):
    for name in LOADER_FILES:
        if not (LOADER/name).is_file():
            raise RuntimeError(f"便携包缺少 .runtime/loader/{name}，请重新完整解压。")
    scripts=BIN/'ue4ss/Mods/ChatBar/Scripts'
    if scripts.resolve()!=R.resolve()/scripts.relative_to(R):
        raise RuntimeError("游戏副本路径包含目录链接，请解压到独立目录。")
    if not EXE.exists():
        if GAME.exists():raise RuntimeError("游戏副本不完整，请重新解压到新目录。")
        source=find_game()
        with tempfile.TemporaryDirectory(dir=R,prefix='copy-') as tmp:
            staged=Path(tmp)/'game'
            shutil.copytree(source,staged,ignore=shutil.ignore_patterns("Saved"))
            if digest(staged/EXE.relative_to(GAME))!=SHA:
                raise RuntimeError("游戏复制期间版本发生变化，请稍后重试。")
            staged.rename(GAME)
    if digest(EXE)!=SHA:raise RuntimeError("游戏副本版本校验失败。")
    u=BIN/'ue4ss'
    scripts.mkdir(parents=True,exist_ok=True)
    for name in LOADER_FILES:
        to=BIN/name
        if not to.exists():shutil.copy2(LOADER/name,to)
    (BIN/'steam_appid.txt').write_text(APP_ID+'\n',encoding='ascii')
    (u/'Mods/mods.txt').write_text('ChatBar : 1\n',encoding='ascii')
    for f in (ROOT/'story').glob('*.lua'):
        if f.name.startswith(('story','native')):shutil.copy2(f,scripts/f.name)
    shutil.copy2(ROOT/'app/interface.lua',scripts/'interface.lua')
    shutil.copy2(ROOT/'app/hud.lua',scripts/'hud.lua')
    shutil.copy2(ROOT/'app/table_hand.lua',scripts/'table_hand.lua')
    shutil.copy2(ROOT/'app/native_volume.lua',scripts/'native_volume.lua')
    native=(ROOT/'story/native.lua').is_file()
    story=(ROOT/'story/story.lua').is_file() and (ROOT/'story/story_index.lua').is_file()
    if dev:shutil.copy2(ROOT/'tools/probe.lua',scripts/'probe.lua')
    (scripts/'config.lua').write_text('return {dir='+json.dumps(_session_path(run))+',dev='+str(dev).lower()+',story='+str(story).lower()+',interface=true,native='+str(native).lower()+'}',encoding='utf8')
    shutil.copy2(ROOT/'app/main.lua',scripts/'main.lua')

def check_idle():
    if any(p.info['name'] and p.info['name'].lower() in (EXE.name.lower(),NAME.lower()+'.exe') for p in psutil.process_iter(['name'])):
        raise RuntimeError("请先退出已运行的游戏。")

def restore():
    if not STATE.exists():return
    check_idle()
    state=json.loads(STATE.read_text(encoding='utf8'))
    run=(R/'sessions'/state['id']).resolve()
    if run.parent!=(R/'sessions').resolve() or not run.is_dir():raise RuntimeError('找不到存档备份。')
    for i,target in enumerate(SAVES):
        backup=run/f'before{i}'
        if inventory(backup)!=state['hashes'][i]:raise RuntimeError("备份校验失败，保留现场。")
        if state['phase']=='playing' and target.is_dir():
            dest=run/f'after{i}'
            if not dest.exists():
                tmp=run/(uuid.uuid4().hex)
                shutil.copytree(target,tmp)
                relocate(tmp,dest)
    lost=False
    if state['phase']=='playing' and not state['test']:
        manifest=[snapshot(s) for s in SAVES]
        if any(snapshot(run/f'after{i}')!=entry or
               (not entry['exists'] and (run/f'before{i}').is_dir())
               for i,entry in enumerate(manifest)):
            lost=True
        else:
            atomic(run/'profile.json',json.dumps(manifest))
            verify_profile(run)
            atomic(R/'profile.txt',run.name)
    state['phase']='restore'
    atomic(STATE,json.dumps(state))
    for i,target in enumerate(SAVES):
        before=run/f'before{i}'
        if inventory(target)!=state['hashes'][i] or target.exists()!=before.exists():
            # Keep every displaced file even if Windows interrupts recovery.
            if target.exists():
                if target.is_symlink() or target.is_junction():raise RuntimeError('拒绝替换目录链接。')
                shutil.move(str(target),str(run/('retained-'+str(i)+'-'+uuid.uuid4().hex)))
            if before.exists():shutil.copytree(before,target)
        if inventory(target)!=state['hashes'][i]: raise RuntimeError("存档恢复不完整。")
    atomic(run/'restored.json',json.dumps({'restored':True,'hashes':state['hashes']}))
    STATE.unlink()
    if lost:raise RuntimeError('模组存档校验失败，已保留之前的进度并恢复原版。')

class Session:
    def __init__(self):
        R.mkdir(exist_ok=True)
        self.lock=(R/'running.lock').open('a+b')
        msvcrt.locking(self.lock.fileno(),msvcrt.LK_NBLCK,1)
        check_idle()
        restore()
        self.run=R/'sessions'/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
        self.run.mkdir(parents=True)
        self.game=None
    def launch(self,test=False,dev=False):
        run=self.run
        prepare(run,dev)
        check_idle()
        hashes=[]
        for i,s in enumerate(SAVES):
            if s.exists():
                if s.is_symlink() or s.is_junction():raise RuntimeError('非标准目录')
                shutil.copytree(s,run/f'before{i}')
            hashes.append(inventory(s))
            if hashes[-1]!=inventory(run/f'before{i}'):raise RuntimeError('存档备份校验失败。')
        state={'hashes':hashes,'id':run.name,'phase':'preparing','test':test}
        atomic(STATE,json.dumps(state))
        try:
            if not test and (R/'profile.txt').is_file():
                base=(run.parent/(R/'profile.txt').read_text()).resolve()
                if base.parent!=run.parent or not base.exists():raise RuntimeError('模组进度路径异常。')
                verify_profile(base)
                for i,s in enumerate(SAVES):
                    profile=base/f'after{i}'
                    if s.exists():shutil.move(str(s),str(run/f'original{i}'))
                    if profile.exists():shutil.copytree(profile,s)
            self.game=subprocess.Popen([str(EXE),'-windowed','-ResX=1280','-ResY=720','-NoSplash'],cwd=BIN)
            state.update(phase='playing',pid=self.game.pid)
            atomic(STATE,json.dumps(state))
        except Exception:
            if not self.game:restore()
            raise
        return self.game
    def finish(self):
        try:
            if self.game:
                self.game.wait()
                restore()
        finally:self.lock.close()

if __name__=='__main__':
    s=Session()
    print(s.run,flush=True)
    if '--recover' not in sys.argv:
        print(s.launch(True,True).pid,flush=True)
        s.finish()
