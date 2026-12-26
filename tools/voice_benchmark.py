"""Benchmark this installation's actual local workers, one at a time. No game, API or sound device."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import statistics
import subprocess
import threading
import time
import wave

import numpy as np
import psutil

from app.services import Children, VOICE_MODELS, first_block_delay
from app.session import ROOT, R


CASES = {
    "v2pro": ("V2 Pro", "gpt-sovits-v2pro-709"),
    "v5turbo": ("V5 Turbo", "gpt-sovits-v5turbo-709"),
}
TEXTS = {"ja": "ダーリン、本当にそのグラスでいいの？", "zh": "亲爱的，你真的要选这一杯吗？"}
DELIVERY = dict(pitch=0., rate=0., energy=0., variation=0., ending=0.)
clock = time.perf_counter


def save(path, obj):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", "utf8")
    temp.replace(path)


class Monitor(threading.Thread):
    """Observe the speech worker PID only. WDDM shared memory is not additional VRAM."""

    def __init__(self, pid):
        super().__init__(daemon=True)
        self.proc = psutil.Process(pid)
        self.prefix = f"pid_{pid}_"
        self.stop = threading.Event()
        self.rows = []
        self.failure = None

    def run(self):
        import win32pdh as pdh
        q = pdh.OpenQuery()
        try:
            counters = [pdh.AddCounter(q, rf"\GPU Process Memory(*)\{kind} Usage")
                        for kind in ("Dedicated", "Shared")]
            while not self.stop.is_set():
                pdh.CollectQueryData(q)
                usage = [sum(v for k, v in pdh.GetFormattedCounterArray(c, pdh.PDH_FMT_LARGE).items()
                             if k.startswith(self.prefix)) for c in counters]
                info = self.proc.memory_info()
                self.rows.append((clock(), *usage, info.rss, info.private, info.peak_wset))
                self.stop.wait(.05)
        except Exception as exc:
            self.failure = str(exc)
        finally:
            pdh.CloseQuery(q)

    def report(self, start, end):
        rows = [r for r in self.rows if start <= r[0] <= end]
        if self.failure or not rows:
            raise RuntimeError(self.failure or "No worker samples")
        names = ("vram", "gpu_shared", "rss", "private", "lifetime_peak_rss")
        result = {"samples": len(rows)}
        for i, name in enumerate(names, 1):
            result[name+"_peak_MiB"] = round(max(r[i] for r in rows)/2**20, 1)
            result[name+"_last_MiB"] = round(rows[-1][i]/2**20, 1)
        return result


def query(p, path, lang, checkpoint):
    req = dict(text=TEXTS[lang], language=lang, delivery=DELIVERY, story_key="", path=str(path))
    req.update(stream=True, cancel_path=str(path.parent/".cancel-1"))
    pcm = bytearray()
    first = None
    chunks = 0
    packets = []
    buffered = worst_gap = 0.
    start = clock()
    p.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
    p.stdin.flush()
    while True:
        result = json.loads(p.stdout.readline())
        if not result.get("ok") or result.get("checkpoint") != checkpoint:
            raise RuntimeError(result)
        if "chunk" not in result:
            break
        raw = base64.b64decode(result["chunk"], validate=True)
        pcm.extend(raw)
        if first is None:
            delay = first_block_delay(checkpoint, result["sample_rate"], len(raw)//2, result.get("more"))
            if delay:
                time.sleep(delay)
        when = clock()-start
        if not first:
            first = when
        worst_gap = max(worst_gap, when-first-buffered)
        seconds = len(raw)/(2*result["sample_rate"])
        packets.append([round(when,4), round(seconds,4)])
        buffered += seconds
        chunks += 1
    elapsed = clock()-start
    if not chunks:
        raise RuntimeError("No streaming PCM")
    with wave.open(str(path), "rb") as f:
        rate = f.getframerate()
        audio = f.readframes(f.getnframes())
        assert f.getsampwidth()==2 and f.getnchannels()==1 and rate == result["sample_rate"]
    assert audio == pcm
    samples = np.frombuffer(pcm or audio, "<i2").astype("i4")
    active = np.flatnonzero(np.abs(samples) >= 164)
    assert active.size and abs(len(samples)/rate-result["duration"]) < .001
    return dict(first_s=round(first, 4), full_s=round(elapsed, 4),
                packets=packets, gap_s=round(worst_gap, 4), prefill_s=round(delay, 4),
                duration_s=round(len(samples)/rate, 4), onset_s=round(float(active[0])/rate, 4),
                rtf=round(elapsed*rate/len(samples), 4), sample_rate=rate, chunks=chunks,
                reference=result["reference"], sha256=hashlib.sha256(audio).hexdigest())


def bench(key, folder, repeats):
    if (R/"pending.json").exists():
        raise RuntimeError("Game session active")
    name, expected = CASES[key]
    detail = dict(model=name, checkpoint=expected, texts=TEXTS, delivery=DELIVERY,
                  stages=[], languages={})
    print(time.strftime("%H:%M:%S"), "Loading", name, flush=True)
    job = Children()
    monitor = timer = p = None
    try:
        env = dict(os.environ, PYTHONUTF8="1", PYTHONNOUSERSITE="1", CHAT_BAR_TTS_SIZE=name,
                   CHAT_BAR_PROGRESS="1", CHAT_BAR_TTS_BASELINE="0",
                   CHAT_BAR_PREWARM="1")
        with (folder/(key+".log")).open("wb") as log:
            started = clock()
            p = job.spawn([R/"voice/python/python.exe", "-s", "-u", ROOT/"voice"/VOICE_MODELS[name]],
                          cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=log, encoding="utf8", errors="replace", bufsize=1)
        timer = threading.Timer(390, lambda: p.terminate() if p.poll() is None else None)
        timer.daemon = True
        timer.start()
        monitor = Monitor(p.pid)
        monitor.start()
        while True:
            row = json.loads(p.stdout.readline())
            row["time_s"] = round(clock()-started, 3)
            detail["stages"].append(row)
            if row["stage"] == "failed":
                raise RuntimeError("Loading failed, see " + key + ".log")
            if row["stage"] == "ready":
                break
        detail["load_s"] = row["time_s"]
        time.sleep(.3)
        detail["startup_resources"] = monitor.report(started, clock())
        print(key, "ready", row["time_s"], "s", detail["startup_resources"]["vram_last_MiB"], "MiB", flush=True)
        for lang in TEXTS:
            path = folder/(key+"-"+lang+".wav")
            begin = clock()
            results = []
            for _ in range(repeats+1):
                before = monitor.proc.cpu_times()
                result = query(p, path, lang, expected)
                after = monitor.proc.cpu_times()
                result["cpu_s"] = round((after.user-before.user)+(after.system-before.system),4)
                results.append(result)
            end = clock()
            time.sleep(.25)
            summary = {}
            for field in ("first_s","full_s","duration_s","onset_s","rtf"):
                values = [x[field] for x in results[1:]]
                summary[field] = dict(median=round(statistics.median(values),4), min=min(values), max=max(values))
            detail["languages"][lang] = dict(runs=results, warm=summary,
                resources=monitor.report(begin,clock()), batch_s=round(end-begin,3))
            save(folder/(key+".json"),detail)
            print(key,lang,"first",results[0]["first_s"],"warm",summary["first_s"],
                  "full",summary["full_s"],"VRAM",detail["languages"][lang]["resources"]["vram_peak_MiB"],flush=True)
    finally:
        if monitor:
            monitor.stop.set()
            monitor.join(timeout=3)
        if timer:
            timer.cancel()
        if p:
            try:
                p.stdin.close()
                p.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                pass
        job.close()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--runs", type=int, default=7, help="measured repetitions after the first synthesis")
    cli.add_argument("--folder", type=Path, required=True)
    cli.add_argument("models", nargs="*")
    opts = cli.parse_args()
    if opts.runs < 1 or not set(opts.models).issubset(CASES):
        cli.error("Use at least one warm repetition and model names from " + ", ".join(CASES))
    folder = opts.folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    for key in opts.models or CASES:
        bench(key, folder, opts.runs)
        time.sleep(2)


if __name__ == "__main__":
    main()
