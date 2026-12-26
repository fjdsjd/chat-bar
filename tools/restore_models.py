"""Restore pinned Chat Bar model files with Python 3.12 and no extra packages."""

import argparse
import hashlib
import json
import os
import sys
from http.client import HTTPException
from pathlib import Path
from urllib.request import Request, urlopen


MANIFEST = Path(__file__).with_name("models.json")


def contains(actual, expected):
    """Development reports may retain extra training metadata and checkpoints."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and contains(actual[key], value)
            for key, value in expected.items()
        )
    return actual == expected


def matches(path, item, *, allow_extended=False):
    size = path.stat().st_size
    if size == item["size"]:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() == item["sha256"]:
                return True
    if allow_extended and "required_fields" in item and size < 1024 * 1024:
        return contains(json.loads(path.read_bytes()), item["required_fields"])
    return False


def download(item, part):
    """Keep interrupted downloads for a later run, and validate range replies."""
    if part.is_symlink() or part.is_junction():
        raise ValueError("refusing a linked partial file")
    offset = 0
    if part.exists():
        if not part.is_file() or part.stat().st_nlink != 1:
            raise ValueError("unsafe partial file")
        offset = part.stat().st_size
    total = item["size"]
    if offset < total:
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        with urlopen(Request(item["url"], headers=headers), timeout=90) as response:
            if response.status == 206:
                if response.headers.get("Content-Range") != f"bytes {offset}-{total - 1}/{total}":
                    raise ValueError("unexpected Content-Range")
            elif response.status == 200:
                offset = 0  # The server ignored Range. Restart the partial file only.
            else:
                raise ValueError(f"unexpected HTTP status {response.status}")
            length = response.headers.get("Content-Length")
            if length and int(length) != total - offset:
                raise ValueError("unexpected Content-Length")
            with part.open("ab" if offset else "wb") as stream:
                last = offset
                while data := response.read(1024 * 1024):
                    offset += len(data)
                    if offset > total:
                        raise ValueError("download exceeds expected size")
                    stream.write(data)
                    if offset - last >= 64 * 1024 * 1024:
                        print(f"  {offset / total:.0%}", flush=True)
                        last = offset
    if not matches(part, item):
        if part.stat().st_size < total:
            raise ValueError("incomplete download, rerun to resume")
        raise ValueError(f"bad download, move {part.name} aside before retrying")


def restore(root, item, check):
    path = root / ".runtime" / item["path"]
    if not path.resolve().is_relative_to(root / ".runtime") or path.is_symlink():
        raise ValueError("unsafe destination")
    if path.exists():
        if not path.is_file() or not matches(path, item, allow_extended=True):
            raise ValueError("existing file differs, left untouched")
        return "OK"
    if check:
        raise ValueError("missing")

    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f"{path.name}.{item['sha256'][:12]}.part")
    print(f"GET {item['path']} ({item['size']:,} bytes)", flush=True)
    download(item, part)
    # Neither operation replaces a destination created during the download.
    if os.name == "nt":
        part.rename(path)
    else:
        os.link(part, path)
        part.unlink()
    return "RESTORED"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1],
                        help="project directory containing .runtime (default: this checkout)")
    parser.add_argument("--lora", action="store_true", help="also fetch V5 Turbo LoRA")
    parser.add_argument("--include-upstream", action="store_true",
                        help="also fetch Qwen, SenseVoice, RoBERTa and vocoder files")
    parser.add_argument("--check", action="store_true",
                        help="verify selected files offline without writing anything")
    args = parser.parse_args(argv)
    groups = {"voice"}
    if args.lora:
        groups.add("lora")
    if args.include_upstream:
        groups.add("upstream")
    root = args.root.resolve()
    files = [item for item in json.loads(MANIFEST.read_bytes()) if item["group"] in groups]
    failed = 0
    for item in files:
        try:
            print(restore(root, item, args.check), item["path"], flush=True)
        except (OSError, HTTPException, ValueError) as error:
            failed += 1
            print(f"ERROR {item['path']} - {error}", file=sys.stderr)
    print(f"Verified {len(files) - failed}/{len(files)} model files")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
