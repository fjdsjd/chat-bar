"""Exercise V2 Pro over the same JSONL pipe and PCM format as the app."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import wave

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".runtime/voice/gptsovits/infer/stream"


def check(proc, index, lang, text, delivery=None, cancel=None, stream=True):
    stem = f"{lang}-{index}"
    audio = OUT / (stem + ".wav")
    marker = OUT / f".cancel-{index}"
    marker.unlink(missing_ok=True)
    req = dict(language=lang, text=text, path=str(audio), delivery=delivery, stream=stream)
    if stream:
        req["cancel_path"] = str(marker)
    if cancel == "before":
        marker.touch()
    start = time.perf_counter()
    print(json.dumps(req, ensure_ascii=False), file=proc.stdin, flush=True)
    packets, times, seconds = [], [], []
    try:
        while True:
            line = proc.stdout.readline()
            elapsed = time.perf_counter() - start
            if not line:
                raise RuntimeError("Worker closed unexpectedly")
            result = json.loads(line)
            if "chunk" not in result:
                break
            assert result["sample_rate"] == 32000 and result["checkpoint"] == "gpt-sovits-v2pro-709"
            packet = base64.b64decode(result["chunk"], validate=True)
            assert len(packet) and not len(packet) % 2
            packets.append(packet)
            seconds.append(round(len(packet) / 64000, 4))
            times.append(round(elapsed, 4))
            if cancel == "after" and len(packets) == 1:
                marker.touch()
    finally:
        marker.unlink(missing_ok=True)
    print(stem, result, times, seconds, flush=True)
    if cancel:
        assert result == {"ok": False, "cancelled": True}
        assert bool(packets) == (cancel == "after")
        return
    assert result["ok"] and bool(packets) == stream
    with wave.open(str(audio)) as f:
        assert (f.getnchannels(), f.getsampwidth(), f.getframerate()) == (1, 2, 32000)
        pcm = f.readframes(f.getnframes())
    if stream:
        assert b"".join(packets) == pcm
    x = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
    assert np.abs(x).max() < .96 and np.sqrt(np.mean(x**2)) > .005
    gaps = [max(0, times[i]-times[0]-sum(seconds[:i])) for i in range(1, len(times))]
    edges = np.cumsum([len(p)//2 for p in packets])[:-1]
    jumps = [round(float(abs(x[i]-x[i-1])), 6) for i in edges]
    return dict(text=text, file=audio.name, result=result, packets=times, seconds=seconds, jumps=jumps,
                delays=gaps, dbfs=round(float(10*np.log10(np.mean(x*x))), 2))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, CHAT_BAR_TTS_SIZE="V2 Pro", CHAT_BAR_PREWARM="1", PYTHONUTF8="1")
    with (OUT/"process.log").open("w", encoding="utf8") as log:
        start = time.perf_counter()
        p = subprocess.Popen([str(ROOT/".runtime/voice/python/python.exe"), "-s", "-B", "-u",
                              str(ROOT/"voice/gptsovits_worker.py")], cwd=ROOT, env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, encoding="utf8")
        try:
            check(p, 100, "ja", "乾杯。", cancel="before")
            print("Startup", round(time.perf_counter()-start, 3), flush=True)
            tests = [
                ("ja", "ダーリン、本当にそのグラスでいいの？"),
                ("zh", "亲爱的，你真的要选这一杯吗？"),
                ("ja", "次はどれを選ぶの？"),
                ("zh", "别偷看，轮到你选啦！"),
                ("ja", "いいよ？"),
                ("zh", "好啊！"),
                ("ja", "ふふっ、私の番だね。もう一杯、一緒に飲まない？"),
                ("zh", "你猜，我刚刚看了哪一杯？先别急，让我想一想。"),
            ]
            results = []
            for i, task in enumerate(tests):
                style = None
                if i > 5:
                    style = dict(pitch=.35, rate=.55, energy=.5, variation=.6, ending=.5)
                results.append(check(p, i, *task, delivery=style))
                (OUT/"results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), "utf8")
            repeated=check(p, 8, "ja", "もちろん、じゃあ、一杯、どうだい？",
                           delivery=dict(pitch=.2, rate=-.2, energy=.5, variation=.0, ending=.8))
            assert repeated['result']['duration']>2
            results.append(repeated)
            (OUT/"results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), "utf8")
            check(p, 101, *tests[-1], cancel="after")
            check(p, 102, *tests[2])
            check(p, 103, *tests[3], stream=False)
            assert all(len(r["packets"]) > 1 for r in results[:4])
        finally:
            p.stdin.close()
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


if __name__ == "__main__":
    main()
