"""Run the real voice service into clocked, in-memory PCM callbacks. No audio hardware."""
import argparse
import json
from pathlib import Path
import queue
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from app import pcm, services
from tools.voice_benchmark import CASES, save


class ClockedOutput:
    """Drive the same callback as PortAudio at 10 ms intervals."""
    class CallbackAbort(Exception):
        pass

    class CallbackStop(Exception):
        pass

    latency = 0.

    def RawOutputStream(self, samplerate, channels, callback, finished_callback, **kwargs):
        self.frames = samplerate//100
        self.channels = channels
        self.render = callback
        self.done = finished_callback
        self.blocks = []
        self.halt = threading.Event()
        self.thread = None
        return self

    def start(self):
        self.thread = threading.Thread(target=self.loop,daemon=True)
        self.thread.start()

    def loop(self):
        start = time.monotonic()
        status = SimpleNamespace(output_underflow=False)
        try:
            while not self.halt.is_set():
                buf = bytearray(2*self.channels*self.frames)
                try:
                    self.render(buf, self.frames, None, status)
                finally:
                    self.blocks.append(buf)
                self.halt.wait(max(0,start+.01*len(self.blocks)-time.monotonic()))
        except (self.CallbackAbort, self.CallbackStop):
            pass
        finally:
            self.done()

    def abort(self):
        self.halt.set()

    def close(self):
        self.abort()
        if self.thread:
            self.thread.join(2)


def run(folder, models):
    if (services.R/"pending.json").exists():
        raise RuntimeError("Game session in use")
    folder.mkdir(parents=True,exist_ok=True)
    outputs, rows = [], []
    events = queue.Queue()
    job = services.Children()
    def output(rate,stop,**kwargs):
        player = pcm.Playback(rate,stop,driver=ClockedOutput(),**kwargs)
        outputs.append(player)
        return player

    def wait_for(kind,order=None):
        while True:
            event, record = events.get(timeout=160)
            if (event=="stream_fallback" or (event=="synth" and record.startswith("语音不可用"))
                    or (event=="voice_load" and record["stage"]=="failed")):
                raise RuntimeError((event,record))
            if event==kind and (order is None or record["order"]==order):
                return record

    voice = services.Voice(job,folder,lambda kind,data:events.put((kind,data)))
    with patch.object(services,"Playback",side_effect=output),patch.object(services.winsound,"PlaySound"):
        try:
            voice.set_volume(.8)
            for key in models:
                name,checkpoint = CASES[key]
                voice.configure(dict(voice=True,size=name))
                stages = []
                while True:
                    r = wait_for("voice_load")
                    stages.append(r)
                    if r["stage"]=="ready":
                        break
                assert not outputs and r["size"]==name
                assert all(a["percent"]<b["percent"] for a,b in zip(stages,stages[1:]))
                assert {"languages","warmup","ready"}.issubset(x["stage"] for x in stages)
                pid = voice.proc.pid
                print(key,"ready",r["elapsed_s"],flush=True)
                # Abort an already-started utterance and immediately queue a new one.
                voice.say("ちょっと待って、まだまだ話したいことがいっぱいあるの。","ja",{})
                active = wait_for("playing",voice.counter)
                assert active["streaming"]
                voice.cancel("story_cancel")
                cancelled = wait_for("speech_cancelled",active["order"])
                assert cancelled["started"] and cancelled["reason"]=="story_cancel"
                for lang,ear,text in [
                    ("ja","left","ふふっ、私の番だね。もう一杯、一緒に飲まない？"),
                    ("zh","right","再靠近一点，我有个秘密要告诉你。"),
                ]:
                    delivery = dict(ear=ear,pitch=-.15,rate=-.22,variation=.13,energy=-.55,ending=.32)
                    voice.say(text,lang,delivery)
                    order = voice.counter
                    playing = wait_for("playing",order)
                    complete = wait_for("stream_complete",order)
                    end = wait_for("stream_end",order)
                    assert playing["checkpoint"]==checkpoint and playing["ear"]==ear and playing["streaming"]
                    assert voice.proc.pid==pid
                    player = outputs[-1]
                    samples = np.frombuffer(b"".join(player.driver.blocks),"<i2").reshape(-1,2)
                    peaks = np.abs(samples.astype("i4")).max(axis=0).tolist()
                    assert len(samples)>=player.frames and max(peaks)>500 and peaks[int(ear=="left")]==0
                    assert complete["chunks"]>1 and playing["first_s"]<complete["synthesis_s"]
                    row = dict(model=name,lang=lang,ear=ear,text=text,peaks=peaks,load_s=r["elapsed_s"],
                               first_s=playing["first_s"],prefill_s=playing.get("prefill_s",0.),
                               full_s=complete["synthesis_s"],
                               audio_s=complete["seconds"],chunks=complete["chunks"],
                               starvation_ms=end["starved_ms"],cancel=cancelled)
                    rows.append(row)
                    save(folder/"callback.json",rows)
                    print(key,lang,row["chunks"],row["starvation_ms"],peaks,flush=True)
                    (folder/(key+"-"+lang+".wav")).write_bytes((folder/"line.wav").read_bytes())
                outputs.clear()
        finally:
            voice.configure(dict(voice=False))
            job.close()


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--folder",type=Path,required=True)
    cli.add_argument("models",nargs="*")
    args=cli.parse_args()
    run(args.folder.resolve(),args.models or list(CASES))
