"""Execute from a fresh extracted ChatBar, under its bundled Python -I -B."""
import os
from pathlib import Path
import sys
import types

root=Path.cwd().resolve()
assert Path(sys.executable).resolve().is_relative_to(root)
assert root != Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
import launch
launch.configure()
from app import services, session
assert services.ROOT == root and launch.ROOT == root
assert not (root/'userdata/settings.json').exists()
assert not any(not Path(p).resolve().is_relative_to(root) for p in sys.path)
assert tuple(services.VOICE_MODELS)==('V2 Pro','V5 Turbo')
assert services.DEFAULT_VOICE == 'V2 Pro'
assert all(not services.new_profile(p)['api_key'] for p in services.PRESETS)
checks=root.parent/'checks'
checks.mkdir(exist_ok=True)
mode=sys.argv[1]
if mode=='voice':
    package=types.ModuleType('tools')
    package.__path__=[str(Path(__file__).resolve().parent)]
    sys.modules['tools']=package
    from tools.voice_stream_check import run
    run(checks,sys.argv[2:] or ['v2pro','v5turbo'])
elif mode=='chat':
    import httpx
    job=services.Children()
    chat=services.Local(job)
    try:
        cfg=chat.config({'vram_min':3500})
        assert chat.ready.wait(55),'Local service did not start'
        assert chat.accelerated, 'Unexpected fallback'
        with httpx.Client(trust_env=False,timeout=90) as client:
            response=client.post(cfg['base_url']+'/chat/completions',
                headers={'Authorization':'Bearer '+cfg['api_key']}, json={
                'model':cfg['model'], 'messages':[{'role':'user','content':'请用中文打个招呼。'}],
                'max_tokens':15,'temperature':0})
            response.raise_for_status()
            assert response.json()['choices'][0]['message']['content'].strip()
        print('chat OK Vulkan', flush=True)
    finally:
        chat.stop()
        job.close()
elif mode=='find':
    print(session.find_game(interactive=False))
    launch.check()
else:
    raise ValueError(mode)
