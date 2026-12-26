"""Exercise the actual UTF-8 pipe, including one rejected input, without a game or API."""
import json
from pathlib import Path
import subprocess
import sys
import time
import wave

from worker import MODEL, RUNTIME, PROFILE


def run(folder=None, tasks=None, *, worker="worker.py", model=None, rate=24000):
    samples = RUNTIME / "samples" / (folder or PROFILE.stem)
    samples.mkdir(parents=True, exist_ok=True)
    tasks = tasks or [
        ("zh", "亲爱的，你真的要选这一杯吗？"),
        ("ja", "ダーリン、本当にそのグラスでいいの？"),
        ("zh", "你猜，我刚刚看了哪一杯？"),
        ("ja", "ふふっ、私の番だね。"),
        ("zh", "先别急，让我想一想。"),
    ]
    result = dict(model=model or MODEL.name, clock="wall", results=[])
    with (samples / "process.log").open("wb") as log:
        start = time.perf_counter()
        proc = subprocess.Popen([sys.executable, "-s", "-u", Path(__file__).with_name(worker)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                                text=True, encoding="utf8")
        def query(payload):
            print(json.dumps(payload, ensure_ascii=False), file=proc.stdin, flush=True)
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("Worker exited, see process.log")
            return json.loads(line)
        try:
            first = query({})
            result["startup"] = round(time.perf_counter() - start, 3)
            print(result["startup"], first, flush=True)
            if first["ok"] or not first["error"].startswith("ValueError"):
                raise RuntimeError(first)
            for i, (lang, text, *delivery) in enumerate(tasks):
                path = samples / f"{lang}-{i}.wav"
                before = time.perf_counter()
                params = delivery[0] if delivery else None
                response = query(dict(text=text, language=lang, path=str(path), delivery=params))
                if not response["ok"]:
                    raise RuntimeError(response)
                response.update(language=lang, text=text, file=path.name, delivery=params,
                                elapsed=round(time.perf_counter()-before, 3))
                with wave.open(str(path), "rb") as wav:
                    assert wav.getsampwidth() == 2 and wav.getnchannels() == 1
                    assert wav.getframerate() == rate and wav.getnframes() > .15*rate
                print(response, flush=True)
                result["results"].append(response)
                (samples / "benchmark.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf8")
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    return result


if __name__ == "__main__":
    run()
