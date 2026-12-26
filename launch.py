"""Portable entry point. Run with the bundled interpreter in isolated mode."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
RT = ROOT / '.runtime'
HOST = RT / 'appsite'
PY = RT / 'voice/python'
_dlls = []


def configure():
    os.chdir(ROOT)
    for key in ('PYTHONPATH', 'PYTHONHOME', 'QT_PLUGIN_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH',
                'QT_QPA_PLATFORM', 'PYTHONSTARTUP'):
        os.environ.pop(key, None)
    paths = (PY, PY/'Library/bin', HOST/'pywin32_system32', HOST/'PyQt6/Qt6/bin')
    for path in paths:
        _dlls.append(os.add_dll_directory(str(path)))
    os.environ['PATH'] = os.pathsep.join([*map(str, paths), os.environ.get('PATH', '')])
    os.environ['QT_PLUGIN_PATH'] = str(HOST/'PyQt6/Qt6/plugins')
    os.environ['PYTHONNOUSERSITE'] = '1'
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    sys.path[:0] = list(map(str, (ROOT, HOST, HOST/'win32', HOST/'win32/lib')))


def show_hardware():
    from app import services,hardware
    m=services.machine()
    print('梵醺儿 AI 模组 · 本机硬件检测\n')
    print(m.summary)
    for gpu in m.devices:
        print(f'显卡 {gpu.index}  {gpu.name}  {gpu.vram_mib} MiB  驱动 {gpu.driver}  计算能力 {gpu.capability}')
    free=hardware.selected_free_mib(m)
    if free is not None:print(f'所选独显当前可用显存 {free} MiB')
    reason=m.local_reason
    if not reason:
        try:
            services.vulkan_device(m)
        except services.ModelBlocked as exc:reason=str(exc)
    print('\n硬件准入结果（不会加载模型）')
    for label,block,need in (
        ('本机对话 + V2 Pro',reason,5100), ('本机对话 + V5 Turbo',reason,5900),
        ('仅本机对话',reason,3500), ('远程 API + V2 Pro',m.voice_reason,2048),
        ('远程 API + V5 Turbo',m.voice_reason,2800), ('V 键语音识别',m.asr_reason,0)):
        if not block and need and (free is None or free<need):
            block=f'当前需至少 {need} MiB 空闲显存，请关闭占用显卡的程序后重试'
        print(f'  {label}    '+('不可用 · '+block if block else '通过'))
    print('\n本机模型不可用时，可在游戏「设置 → AI 配置」选择远程服务。')
    print('未配置服务时保持原版游戏。远程请求可能产生费用。')

def check():
    import sounddevice
    import ssl
    import certifi
    import numpy as np
    from app import game
    from app.ipc import Pipe
    from app.services import Ears, Children
    from brain.persona import _table
    qt = game.QApplication([])
    pipe = Pipe(lambda *args: None)
    pipe.close()
    Children().close()
    game.Brain()
    ssl.create_default_context(cafile=certifi.where())
    if not _table('ja.json') or not _table('policy.json'):
        raise RuntimeError('剧情索引不完整')
    ears = Ears()
    if ears.report.asr_ok:ears.transcribe(np.full(16000, .01, np.float32))
    print('OK', qt.platformName(), list(game.SIZES), 'ASR', sounddevice.get_portaudio_version()[0])


def main():
    configure()
    if '--hardware' in sys.argv:
        show_hardware()
    elif '--check' in sys.argv:
        check()
    elif '--recover' in sys.argv:
        from app.session import Session
        Session().finish()
    else:
        from app.game import run
        run()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        if sys.stderr is not None:
            raise
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, f'启动失败，请确认已完整解压。\n{exc}',
                                         'Chat Bar', 16)
        raise SystemExit(1)
