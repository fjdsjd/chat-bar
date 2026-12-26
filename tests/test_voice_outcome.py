"""Cancellation accounting with fake workers and playback, without a live device."""
import base64
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import wave

if os.name == "nt":
    from app import services

FORMATS = {
    "V2 Pro": ("gpt-sovits-v2pro-709", 32000),
    "V5 Turbo": ("gpt-sovits-v5turbo-709", 48000),
}


@unittest.skipUnless(os.name == "nt", "app.services requires Windows")
class VoiceOutcomes(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.run_dir = Path(directory.name)
        self.events = []
        self.hook = None
        with patch.object(threading.Thread, "start"):
            self.voice = services.Voice(Mock(), self.run_dir, self.receive, Mock(voice_ok=True))
        self.voice.configure(dict(size="V2 Pro", voice=True))
        self.voice.tasks.get_nowait()  # prewarm only
        self.voice.set_volume(.5)
        self.proc = Mock(stdin=io.StringIO())
        self.proc.poll.return_value = None
        self.voice.start = Mock(return_value=self.proc)
        self.sound = self.replace(services.winsound, "PlaySound")
        self.replace(threading, "Timer")
        self.output = Mock(started=False, frames=0, chunks=0, gaps=0, underflows=0,
                           first_callback=time.monotonic(), signal_offset=None)
        self.output.output.latency = .01
        self.output.add.side_effect = self.write
        self.player = self.replace(services, "Playback", return_value=self.output)

    def replace(self, obj, name, **kw):
        p = patch.object(obj, name, **kw)
        self.addCleanup(p.stop)
        return p.start()

    def write(self, pcm, gain):
        self.output.started = True
        self.output.frames += len(pcm) // 2
        self.output.chunks += 1

    def receive(self, kind, data):
        self.events.append((kind, data))
        if self.hook:
            self.hook(kind, data)

    def records(self, kind):
        return [data for event, data in self.events if event == kind]

    def submit(self):
        self.voice.say("synthetic-test", "ja", {"ear": "right"}, "test-story-key")
        return self.voice.counter

    def run_one(self):
        item = self.voice.tasks.get_nowait()
        with patch.object(self.voice.tasks, "get", side_effect=[item, StopIteration()]):
            with self.assertRaises(StopIteration):
                self.voice.loop()
        self.assertIsNone(self.voice.active)

    def stream(self, size="V2 Pro"):
        checkpoint, rate = FORMATS[size]
        packet = dict(ok=True, checkpoint=checkpoint, sample_rate=rate)
        chunk = dict(packet, chunk=base64.b64encode(b"\x00\x01" * (rate // 1000)).decode())
        self.proc.stdout = io.StringIO("".join(json.dumps(p) + "\n" for p in
                                              (chunk, chunk, dict(packet, duration=.002), {"next": True})))
        self.run_one()
        self.assertEqual(json.loads(self.proc.stdout.readline()), {"next": True})

    def select(self, size):
        self.voice.configure(dict(size=size, voice=True))
        self.assertIsNone(self.voice.tasks.get_nowait())
        self.proc.stdin = io.StringIO()
        self.output.reset_mock()
        self.output.channels = 2
        self.output.started = False
        self.output.frames = self.output.chunks = self.output.gaps = 0
        self.events.clear()

    def test_all_models_stream_at_native_rate_with_live_gain_and_ear(self):
        self.assertEqual(set(services.VOICE_MODELS), set(FORMATS))
        for size, (checkpoint, rate) in FORMATS.items():
            with self.subTest(size=size):
                self.select(size)
                self.output.gaps = rate // 100
                order = self.submit()
                self.stream(size)
                req = json.loads(self.proc.stdin.getvalue())
                self.assertTrue(req["stream"])
                self.assertEqual(Path(req["cancel_path"]), self.run_dir / f".cancel-{order}")
                self.assertEqual(self.player.call_args.args[0], rate)
                self.assertEqual(self.player.call_args.kwargs["ear"], "right")
                self.assertEqual(self.output.frames, rate // 500)
                gain = self.output.live_gain()
                self.assertAlmostEqual(gain, .5 * 10 ** (services.VOICE_TRIM_DB[size] / 20))
                self.voice.set_volume(.25)
                self.assertAlmostEqual(self.output.live_gain(), gain / 2)
                self.voice.set_volume(.5)
                playing, = self.records("playing")
                self.assertEqual((playing["order"], playing["checkpoint"], playing["ear"]),
                                 (order, checkpoint, "right"))
                complete, = self.records("stream_complete")
                self.assertEqual((complete["seconds"], complete["chunks"]), (.002, 2))
                end, = self.records("stream_end")
                self.assertEqual(end["starved_ms"], 10)

    def test_only_short_nonfinal_prefixes_need_extra_buffer(self):
        for size, (checkpoint, rate) in FORMATS.items():
            for more in (False, None):
                self.assertEqual(services.first_block_delay(checkpoint,rate,960,more),0.)
            initial = .76
            self.assertEqual(services.first_block_delay(checkpoint,rate,int(rate*initial),True),0.)
            delay=services.first_block_delay(checkpoint,rate,rate//4,True)
            self.assertAlmostEqual(delay,.43 if size=="V5 Turbo" else .25)
        checkpoint, rate = FORMATS["V2 Pro"]
        for ms, delay in ((260, .25), (400, .24), (600, .04), (640, 0.), (720, 0.)):
            with self.subTest(ms=ms):
                self.assertAlmostEqual(services.first_block_delay(checkpoint,rate,ms*32,True),delay)

    def test_cancel_during_short_v5_prefix_does_not_play(self):
        self.check_prefix_cancel("V5 Turbo")

    def test_cancel_during_short_v2_prefix_does_not_play(self):
        self.check_prefix_cancel("V2 Pro")

    def check_prefix_cancel(self, size):
        self.select(size)
        checkpoint,rate=FORMATS[size]
        packet=dict(ok=True,checkpoint=checkpoint,sample_rate=rate)
        chunk=dict(packet,chunk="AAE=",more=True)
        self.proc.stdout=io.StringIO("".join(json.dumps(p)+"\n" for p in
            (chunk,chunk,dict(packet,duration=0.),{"next":True})))
        stop=threading.Event()
        def interrupt(delay):
            self.assertGreater(delay,0.)
            stop.set()
            return True
        with patch.object(stop,"wait",side_effect=interrupt):
            self.voice._stream(self.proc,{"language":"ja"},1,stop,time.monotonic())
        self.output.add.assert_not_called()
        self.assertFalse(self.records("playing"))
        self.assertEqual(json.loads(self.proc.stdout.readline()),{"next":True})

    def test_model_swap_during_first_chunk_cancels_and_drains_old_order(self):
        self.select("V2 Pro")
        first = self.submit()
        marker = self.run_dir / f".cancel-{first}"
        self.voice.proc = self.proc
        def swap(kind, data):
            if kind == "playing":
                self.voice.configure(dict(size="V5 Turbo", voice=True))
                self.assertTrue(marker.exists())
        self.hook = swap
        self.stream("V2 Pro")
        self.assertFalse(marker.exists())
        self.proc.terminate.assert_called_once()
        self.assertIsNone(self.voice.proc)
        self.assertEqual(self.output.chunks, 1)
        self.assert_cancelled(first, "playing", "model_change")
        self.assertIsNone(self.voice.tasks.get_nowait())
        self.hook = None
        self.proc = Mock(stdin=io.StringIO())
        self.proc.poll.return_value = None
        self.voice.start.return_value = self.proc
        self.select("V5 Turbo")
        second = self.submit()
        self.stream("V5 Turbo")
        self.assertEqual([p["order"] for p in self.records("stream_end")], [second])

    def test_stale_checkpoint_is_rejected_even_at_the_same_sample_rate(self):
        for current, previous in (("V2 Pro", "V5 Turbo"), ("V5 Turbo", "V2 Pro")):
            with self.subTest(current=current):
                self.select(current)
                self.voice.proc = self.proc
                self.submit()
                checkpoint, rate = FORMATS[previous][0], FORMATS[current][1]
                self.proc.stdout = io.StringIO(json.dumps(dict(
                    ok=True, checkpoint=checkpoint, sample_rate=rate, chunk="AAE=")) + "\n")
                self.run_one()
                self.assertIsNone(self.voice.proc)
                self.output.add.assert_not_called()
                self.assertFalse(self.records("playing"))
                self.assertIn("ValueError", self.records("synth")[-1])

    def assert_cancelled(self, order, phase, reason):
        self.voice.cancel()  # no duplicate when another stop arrives
        self.assertEqual(self.records("speech_cancelled"), [
            dict(order=order, phase=phase, reason=reason, started=phase in ("playing", "draining"))])
        self.assertFalse(self.records("stream_end"))

    def test_ignored_speech_and_prewarm_have_no_order(self):
        self.voice.cancel()
        self.voice.say("", "ja", {})
        self.voice.set_volume(0)
        self.submit()
        self.voice.configure(dict(voice=False))
        self.assertFalse(self.records("speech_cancelled"))

    def test_queued_supersession_then_untrusted_reason_is_redacted(self):
        first = self.submit()
        second = self.submit()
        self.run_one()  # stale first order must not close the second
        self.voice.start.assert_not_called()
        self.voice.cancel("untrusted private string")
        self.voice.cancel()
        self.assertEqual(self.records("speech_cancelled"), [
            dict(order=first, phase="queued", reason="replaced", started=False),
            dict(order=second, phase="queued", reason="cancel", started=False)])

    def test_cancel_during_model_start_does_not_submit_text(self):
        order = self.submit()
        self.voice.start.side_effect = lambda: self.voice.cancel("recording") or self.proc
        self.run_one()
        self.assertEqual(self.proc.stdin.getvalue(), "")
        self.assert_cancelled(order, "queued", "recording")

    def test_synthesis_cancel_before_first_chunk_still_drains_reply(self):
        order = self.submit()
        self.proc.stdin = Mock()
        self.proc.stdin.flush.side_effect = lambda: self.voice.cancel("context")
        self.stream()
        self.output.add.assert_not_called()
        self.assertFalse(self.records("playing"))
        self.assert_cancelled(order, "synthesizing", "context")

    def test_mute_while_playing_and_before_final_chunk(self):
        order = self.submit()
        self.hook = lambda kind, _: self.voice.set_volume(0) if kind == "playing" else None
        self.stream()
        self.assertEqual(self.output.chunks, 1)
        self.assertFalse(self.records("stream_complete"))
        self.assert_cancelled(order, "playing", "muted")

    def test_story_skip_after_final_pcm_before_drain_finishes(self):
        order = self.submit()
        self.output.drain.side_effect = lambda: self.voice.cancel("story_cancel")
        self.stream()
        self.assertEqual(self.records("stream_complete")[0]["order"], order)
        self.assert_cancelled(order, "draining", "story_cancel")

    def test_cancel_immediately_after_stream_end_not_logged(self):
        order = self.submit()
        self.hook = lambda kind, _: self.voice.cancel("story") if kind == "stream_end" else None
        self.stream()
        self.assertEqual(self.records("stream_end")[0]["order"], order)
        self.assertFalse(self.records("speech_cancelled"))

    def test_completed_and_failed_orders_are_not_later_marked_cancelled(self):
        self.submit()
        self.stream()
        self.submit()
        self.hook = lambda kind, data: self.voice.cancel() if kind == "synth" and data.startswith("语音不可用") else None
        self.proc.stdout = io.StringIO('{"ok": false}\n')
        self.run_one()
        self.voice.cancel("settings")
        self.assertFalse(self.records("speech_cancelled"))

    def test_model_change_and_disable_each_cancel_only_their_own_order(self):
        first = self.submit()
        self.voice.configure(dict(size="V5 Turbo", voice=True))
        second = self.submit()
        self.voice.configure(dict(size="V5 Turbo", voice=False))
        self.assertEqual(self.records("speech_cancelled"), [
            dict(order=first, phase="queued", reason="model_change", started=False),
            dict(order=second, phase="queued", reason="disabled", started=False)])

    def test_whole_wav_and_os_fallback_allow_the_same_order_to_be_traced(self):
        self.voice.configure(dict(size="V5 Turbo", voice=True))
        self.voice.tasks.get_nowait()
        def write_wav():
            wav = self.run_dir / "line.wav"
            temp = wav.with_suffix(".tmp")
            with wave.open(str(temp), "wb") as out:
                out.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                out.writeframes(b"\x00\x01" * 48)
            temp.replace(wav)
        self.proc.stdin.flush = write_wav
        response = '{"ok": true, "checkpoint": "gpt-sovits-v5turbo-709"}\n'
        self.proc.stdout = io.StringIO(response * 2)
        done = self.submit()
        self.run_one()
        self.player.side_effect = OSError()
        self.sound.side_effect = lambda audio, _: self.voice.cancel("story") if audio else None
        order = self.submit()
        self.run_one()
        self.assertEqual([p["order"] for p in self.records("playing")], [done, order])
        self.assert_cancelled(order, "playing", "story")


if __name__ == "__main__":
    unittest.main()
