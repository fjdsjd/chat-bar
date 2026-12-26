"""Build a clean, relocatable ZIP64 from an allowlist. Never traverse user data."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import re
import time
import zipfile
import zlib

from tools.portable_voice import voice_files

ROOT = Path(__file__).resolve().parents[1]
RT = ROOT / '.runtime'
VOICE = RT / 'voice'
WEIGHTS = ('fanxuner.ckpt', 'fanxuner-v2pro.pth', 'fanxuner-v5turbo.pth')
EXCLUDE = {'userdata', '.git', '__pycache__', 'sessions', 'backups',
           'profile.txt', 'pending.json', 'settings.json', 'direct_url.json',
           'steam_appid.txt', '.env', 'api_key', 'api-key'}
SECRET = re.compile(rb'(?:\bsk-[a-zA-Z0-9_-]{24,}|AQAAANCMnd8BFdERjHoAwE|'
                    rb'"protected"\s*:\s*"[a-zA-Z0-9+/]{16,}|'
                    rb'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----)')


def sources():
    # Large assets first, so replacement of scripts can never leave stale state.
    yield RT/'models/local.gguf'
    for name in ('model.int8.onnx', 'tokens.txt'):
        yield RT/'models/asr'/name
    # The Vulkan distribution includes its own supporting CPU kernels.
    # Do not ship a second, CPU-only model server.
    for f in sorted((RT/'llama-vk').iterdir()):
        if f.name in ('llama-server.exe', 'LICENSE-LLVM-OpenMP') or (
                f.suffix == '.dll' and (not f.name.endswith('-impl.dll') or
                f.name == 'llama-server-impl.dll')):
            yield f
    for package in ('loader', 'appsite', 'deps/sherpa_onnx'):
        for f in sorted((RT/package).rglob('*')):
            if f.is_file() and '__pycache__' not in f.parts:
                yield f
    yield from sorted((RT/'deps/Scripts').glob('*.dll'))
    for folder in (RT/'deps').glob('*.dist-info'):
        for f in sorted(folder.rglob('*')):
            if f.is_file() and (f.name == 'METADATA' or 'license' in f.name.lower()):
                yield f
    yield from voice_files(ROOT)
    for folder in ('app', 'brain'):
        yield from sorted((ROOT/folder).glob('*.py'))
    yield from sorted((ROOT/'app').glob('*.lua'))
    for name in ('native.lua', 'native_limit.lua','story.lua','story_index.lua',
                 'story_text.lua','ja.json','policy.json'):
        yield ROOT/'story'/name
    for name in ('开始游戏.cmd', '恢复原版.cmd', '硬件检测.cmd', 'launch.py', '安装说明.txt'):
        yield ROOT/name


def manifest():
    paths = {}
    files = {}
    for src in sources():
        rel = src.relative_to(ROOT)
        key = rel.as_posix()
        low = key.lower()
        if not src.is_file() or src.is_symlink() or low in paths:
            raise ValueError(key)
        if (EXCLUDE.intersection(low.split('/')) or src.suffix.lower() in (
                '.log', '.pyc', '.sav', '.key', '.db', '.sqlite', '.bak', '.jsonl') or
                low.startswith(('.runtime/game/', '.runtime/qa-', 'proof/', 'tools/')) or
                any(x in low for x in ('v5dev', 'qwen3-tts', 'fanxuner06', 'fanxuner17'))):
            raise ValueError('Forbidden file: '+key)
        paths[low] = src
        files[key] = src
    report = '.runtime/voice/gsv/report.json'
    meta = json.loads(files[report].read_bytes())
    data = {k:meta[k] for k in ['clips','source_commit','phones_sha256',
                                'sources_sha256','semantic_sha256']}
    data['checkpoints'] = {k:meta['checkpoints'][k] for k in WEIGHTS}
    files[report] = json.dumps(data, indent=2).encode()
    files['.runtime/models/asr/LICENSE'] = (RT/'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/LICENSE').read_bytes()
    if not (len([k for k in files if k.endswith('.wav') and '/5-wav32k/' in k]) > 300):
        raise ValueError('Incomplete voice references')
    return files


def block(data):
    compressor = zlib.compressobj(3, zlib.DEFLATED, -15)
    return compressor.compress(data) + compressor.flush(zlib.Z_SYNC_FLUSH)


class ParallelDeflate:
    """Byte-aligned independent DEFLATE blocks, bounded to 12 x 2 MiB in flight."""
    def __init__(self, pool):
        self.pool = pool
        self.work = deque()

    def compress(self, data):
        self.work.append(self.pool.submit(block, data))
        return self.work.popleft().result() if len(self.work) >= 12 else b''

    def flush(self):
        return b''.join(f.result() for f in self.work) + zlib.compressobj(wbits=-15).flush()


def size(file):
    return len(file) if isinstance(file, bytes) else file.stat().st_size


def write(files, archive):
    archive.parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=8) as pool, zipfile.ZipFile(
            archive, 'x', zipfile.ZIP_DEFLATED, compresslevel=4, allowZip64=True) as z:
        total = 0
        started = time.monotonic()
        for key, src in files.items():
            dest = 'ChatBar/'+key
            n = size(src)
            if n < 4*1024**2 or isinstance(src,bytes):
                content = src if isinstance(src,bytes) else src.read_bytes()
                if SECRET.search(content):
                    raise ValueError('Potential credential in '+key)
                z.writestr(dest, content)
            else:
                with z.open(dest, 'w', force_zip64=n >= zipfile.ZIP64_LIMIT) as dst, src.open('rb') as f:
                    if hasattr(dst, '_compressor'):
                        dst._compressor = ParallelDeflate(pool)
                    while data := f.read(2*1024**2):
                        dst.write(data)
            total += n
            if n >= 100_000_000:
                print(round(time.monotonic()-started,1), total//1024**2, 'MiB', key, flush=True)
    print('ZIP',archive.stat().st_size,'bytes',flush=True)


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('--out', type=Path)
    args=cli.parse_args()
    files=manifest()
    print(len(files),sum(map(size,files.values())),max(map(len,files)),flush=True)
    if args.out:
        write(files,args.out)
