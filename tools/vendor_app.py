"""Collect just the host-side Windows dependencies into a clean appsite."""
import importlib.metadata as md
from pathlib import Path
from packaging.requirements import Requirement
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / '.runtime'
DEST = R / 'appsite'


def dependencies():
    pending = ['httpx', 'langgraph', 'langsmith', 'pywin32', 'PyQt6', 'psutil', 'sounddevice']
    seen = {'cffi', 'pycparser', 'certifi'}  # shared with the speech interpreter
    while pending:
        dist = md.distribution(pending.pop())
        name = dist.metadata['Name'].lower().replace('_', '-')
        if name in seen:
            continue
        seen.add(name)
        yield name, dist
        for raw in dist.requires or ():
            req = Requirement(raw)
            if not req.marker or req.marker.evaluate():
                pending.append(req.name)


def needed(name, rel):
    if (rel.is_absolute() or '..' in rel.parts or '__pycache__' in rel.parts or
            {'test', 'tests', 'examples', 'demos'} & set(rel.parts)):
        return False
    if rel.parts[0].endswith(('.dist-info','.egg-info')):
        return rel.name in ('METADATA', 'PKG-INFO', 'WHEEL', 'top_level.txt') or any(
            p.lower().startswith(('license','copying','notice')) for p in rel.parts)
    if name == 'pywin32':
        return rel.as_posix() in {'pywin32_system32/pywintypes312.dll', 'win32/lib/pywintypes.py',
            'win32/lib/winerror.py', 'win32/lib/win32con.py', 'win32/_win32sysloader.pyd'} or (
            rel.parent == Path('win32') and rel.stem in ('win32api', 'win32crypt', 'win32event',
            'win32file','win32gui','win32job','win32pipe','win32process','win32security'))
    if name.startswith('pyqt6'):
        return rel.as_posix() in {
            'PyQt6/__init__.py', 'PyQt6/QtCore.pyd', 'PyQt6/QtGui.pyd', 'PyQt6/QtWidgets.pyd',
            'PyQt6/Qt6/bin/Qt6Core.dll','PyQt6/Qt6/bin/Qt6Gui.dll','PyQt6/Qt6/bin/Qt6Widgets.dll',
            'PyQt6/Qt6/plugins/platforms/qwindows.dll', 'PyQt6/Qt6/plugins/styles/qmodernwindowsstyle.dll'
        } or (rel.parent == Path('PyQt6') and rel.name.startswith('sip.') and rel.suffix == '.pyd')
    return rel.suffix in ('.py', '.pyd', '.dll', '.json', '.pem', '.txt', '.yaml', '.toml', '.j2') or (
        rel.name.lower().startswith(('license', 'copying', 'notice')))


def sources():
    for name, dist in dependencies():
        print(name, dist.version)
        for part in dist.files or ():
            rel = Path(part)
            if needed(name, rel):
                src = Path(dist.locate_file(part))
                if src.is_file():
                    yield src, rel
    for dll in ('libzstd.dll', 'zstd.dll'):
        src = Path(sys.prefix)/'Library/bin'/dll
        if src.exists():
            yield src, Path('zstandard')/dll


if __name__ == '__main__':
    DEST.mkdir(exist_ok=False)
    for src, rel in sources():
        target = DEST / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
    loader = R/'loader'
    for rel in ('dwmapi.dll', 'ue4ss/UE4SS.dll', 'ue4ss/UE4SS-settings.ini', 'ue4ss/LICENSE'):
        target = loader/rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(R/'game/PUKEY_GODDESS_SHOT_TRICK/Binaries/Win64'/rel, target)
