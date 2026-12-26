"""Download only missing model files. Verify every file before use."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha1, sha256, file_digest
from pathlib import Path
from shutil import copyfile
import json
import os
import time

import requests

ROOT = Path(__file__).resolve().parents[1] / ".runtime/voice"
BASE = Path(__file__).parent
if __package__:
    from .dev_paths import dev_path
else:
    from dev_paths import dev_path

OLD = dev_path("CHAT_BAR_MODEL_SEED", "seeds/Qwen3-TTS-12Hz-1.7B-Base")
VARIANT = "qwen17.json" if os.environ.get("CHAT_BAR_TTS_SIZE")=="1.7B" else "qwen06.json"
MANIFEST = json.loads((BASE / VARIANT).read_text(encoding="utf8"))
TARGET = ROOT / MANIFEST["id"].split("/")[-1]
URLS = [f"https://modelscope.cn/models/{MANIFEST['id']}/resolve/master/",
        f"https://huggingface.co/{MANIFEST['id']}/resolve/{MANIFEST['sha']}/"]


def valid(path, meta):
    if not path.is_file() or path.stat().st_size != meta["size"]:
        return False
    with path.open("rb") as fh:
        if "lfs" in meta:
            return file_digest(fh, "sha256").hexdigest() == meta["lfs"]["sha256"]
        return sha1(f"blob {meta['size']}\0".encode() + fh.read()).hexdigest() == meta["blobId"]


def part(job):
    name, begin, end = job
    path = TARGET / f"{name}.{begin}.part"
    if path.is_file() and path.stat().st_size == end - begin:
        return path
    for attempt in range(8):
        try:
            headers = {"Range": f"bytes={begin}-{end-1}"} if name.endswith(".safetensors") else {}
            with requests.get(URLS[attempt % len(URLS)] + name, headers=headers, stream=True,
                              timeout=(10, 35)) as res:
                res.raise_for_status()
                if headers and not res.headers.get("Content-Range", "").startswith(f"bytes {begin}-{end-1}/"):
                    raise ValueError("unmatched response range")
                with path.open("wb") as f:
                    for chunk in res.iter_content(chunk_size=1024*1024):
                        f.write(chunk)
                if path.stat().st_size != end - begin:
                    raise ValueError("unexpected size")
                print(name, begin, end, flush=True)
                return path
        except Exception as exc:
            if attempt == 7:
                raise
            print(name, begin, attempt, type(exc).__name__, flush=True)
            time.sleep(1 + attempt)


def main():
    with ThreadPoolExecutor(max_workers=6) as pool:
        for meta in sorted(MANIFEST["siblings"], key=lambda row: row['size'], reverse=True):
            name = meta["rfilename"]
            if name.startswith("."):
                continue
            output = TARGET / name
            if valid(output, meta):
                continue
            output.parent.mkdir(parents=True, exist_ok=True)
            pending = output.with_name(output.name + ".pending")
            chunks = []
            if valid(OLD / name, meta):
                copyfile(OLD / name, pending)
                print("Reused", name, flush=True)
            else:
                size = meta["size"]
                block = 16 * 1024 * 1024
                chunks = list(pool.map(part, [(name, b, min(b+block, size)) for b in range(0, size, block)]))
                with pending.open("wb") as f:
                    for path in chunks:
                        f.write(path.read_bytes())
            if not valid(pending, meta):
                raise RuntimeError("Digest mismatch: " + name)
            pending.replace(output)
            for path in chunks:
                path.unlink()
            print("Verified", name, flush=True)


if __name__ == "__main__":
    main()
