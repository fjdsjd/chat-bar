"""First launch of the real portable package, with a clean test profile."""
from pathlib import Path
import json
import os
import subprocess
import sys
import time
import psutil
import win32gui
import win32process
from app import session


def records(file):
    if not file.is_file():
        return []
    return [json.loads(row) for row in file.read_text('utf8').splitlines() if row.endswith('}')]


def wait_for(get,limit):
    deadline=time.monotonic()+limit
    while time.monotonic()<deadline:
        result=get()
        if result:return result
        time.sleep(.3)
    raise TimeoutError(get.__name__)


def windows(pid):
    found=[]
    def visit(h, _):
        if win32process.GetWindowThreadProcessId(h)[1] == pid and win32gui.GetClassName(h)=='UnrealWindow' and win32gui.IsWindowVisible(h):
            found.append(h)
    win32gui.EnumWindows(visit,None)
    return found


def check(root):
    rt=root/'.runtime'
    assert root.is_relative_to((session.R/'pack-check').resolve())
    assert root.name=='ChatBar' and (root/'开始游戏.cmd').exists()
    assert not any(p.exists() for p in (root/'userdata',rt/'game',rt/'pending.json',rt/'sessions',session.STATE))
    session.check_idle()
    before=[session.snapshot(s) for s in session.SAVES]
    steam=session.find_game(interactive=False)
    original=session.inventory(steam)
    state=rt/'pending.json'
    subprocess.run([os.environ['COMSPEC'],'/D','/C','开始游戏.cmd'],cwd=root,
                   creationflags=subprocess.CREATE_NO_WINDOW,check=True)
    def started():
        if state.is_file():
            current=json.loads(state.read_bytes())
            if current['phase']=='playing':
                return current
    info=wait_for(started,120)
    folder=rt/'sessions'/info['id']
    pid=info['pid']
    exe=rt/'game'/session.EXE.relative_to(session.GAME)
    assert Path(psutil.Process(pid).exe()).samefile(exe)
    print('Launched a fresh private game',info['id'],flush=True)
    try:
        def ready():
            ev=records(folder/'events.jsonl')
            logs=records(folder/'controller.jsonl')
            assert not [e for e in ev if e['kind'].endswith('error')]
            assert not [e for e in logs if e['kind'] in ('exception','lua_failure','speech_error') or e.get('stage')=='failed']
            if (windows(pid) and any(e['kind']=='ready' and e['data']['story'] for e in ev)
                    and any(e['kind']=='voice_load' and e['stage']=='ready' for e in logs)):
                return next(e for e in logs if e['kind']=='controller_ready')
        ctrl=wait_for(ready,160)
        assert ctrl['language']=='zh' and ctrl['speech']=='ja' and ctrl['voice']=='V2 Pro'
        assert ctrl['preset'].startswith('本机')
        print('UE + TTS ready',ctrl,flush=True)
        assert not (root/'userdata/settings.json').exists()
        time.sleep(4)
    finally:
        if psutil.pid_exists(pid) and Path(psutil.Process(pid).exe()).samefile(exe):
            for h in windows(pid):
                win32gui.PostMessage(h,0x0010,0,0)
        wait_for(lambda: not state.exists() and (folder/'restored.json').is_file(),60)
        assert [session.snapshot(s) for s in session.SAVES]==before
        assert session.inventory(steam)==original
        assert not session.STATE.exists()
        print('Closed. Original saves and Steam files verified.',flush=True)


if __name__=='__main__':
    check(Path(sys.argv[1]).resolve())
