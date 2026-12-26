"""Startup packets must not mix with PCM or outlive a model selection."""
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import app.services as services
from app.game import Controller
from app.services import Voice
from voice.runtime_base import loading


class VoiceLoading(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(services.hardware, "selected_free_mib", return_value=8192))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.children = Mock()
        self.proc = self.children.spawn.return_value
        self.proc.poll.return_value = None
        self.events = []
        self.ctrl = SimpleNamespace(done=False, cmd=Mock(), log=Mock())
        with patch.object(threading.Thread, "start"):
            self.voice = self.ctrl.voice = Voice(self.children, Path(folder.name), self.receive,
                                                 Mock(voice_ok=True, gpu_uuid="GPU-test"))
        self.voice.configure(dict(size="V2 Pro", voice=True))

    def receive(self, kind, data):
        if kind == "voice_load":
            self.events.append(data)
            Controller.receive(self.ctrl, kind, data)

    def packets(self, *states):
        buf = io.StringIO()
        with patch.dict(os.environ, CHAT_BAR_PROGRESS="1"):
            report = loading(buf)
            for percent, stage in states:
                report(percent, stage)
        buf.seek(0)
        self.proc.stdout = buf
        return buf

    def test_compatibility_without_launcher(self):
        with patch.dict(os.environ, CHAT_BAR_PROGRESS=""):
            out = io.StringIO()
            loading(out)(100, "ready")
            self.assertEqual(out.getvalue(), "")

    def test_tick_ignores_timer_during_game_folder_selection(self):
        Controller.tick(SimpleNamespace(session=SimpleNamespace(game=None)))

    def test_ready_is_last_startup_packet_and_saving_again_does_not_restart(self):
        buf = self.packets((6, "runtime"), (92, "warmup"), (100, "ready"))
        self.proc.stdout = io.StringIO(buf.getvalue() + '{"chunk":"PCM"}\n')
        self.assertIs(self.voice.start(), self.proc)
        self.voice.configure(dict(voice=True, size="V2 Pro"))
        self.assertIs(self.voice.start(), self.proc)
        self.assertEqual([e["percent"] for e in self.events], [1, 6, 92, 100])
        self.assertEqual(json.loads(self.proc.stdout.readline()), {"chunk": "PCM"})
        self.assertEqual(self.children.spawn.call_count, 1)
        self.assertEqual(self.children.spawn.call_args.kwargs["env"]["CHAT_BAR_PROGRESS"], "1")
        self.ctrl.cmd.assert_called_with("voice_load", "1 100 ready")

    def test_worker_uses_only_portable_interpreter_and_entry_point(self):
        base = self.voice.run / "便携版 with spaces"
        self.packets((100, "ready"))
        with patch.object(services, "ROOT", base), patch.object(services, "R", base / ".runtime"), \
                patch.dict(os.environ, PYTHONHOME="host", PYTHONPATH="host"):
            self.voice.configure(dict(voice=True, size="V5 Dev"))
            self.voice.start()
        call = self.children.spawn.call_args
        self.assertEqual(call.args[0], [base / ".runtime/voice/python/python.exe", "-s", "-u",
                                        base / "voice/gptsovits_worker.py"])
        self.assertEqual(call.kwargs["cwd"], base)
        env = call.kwargs["env"]
        self.assertNotIn("PYTHONHOME", env)
        self.assertNotIn("PYTHONPATH", env)
        self.assertEqual(env["CHAT_BAR_TTS_SIZE"], "V2 Pro")

    @patch("app.services.winsound.PlaySound")
    def test_each_worker_prewarms_and_emits_ready_before_pcm(self, _):
        for size in ("V2 Pro", "V5 Turbo", "V2 Pro"):
            with self.subTest(size=size):
                self.voice.configure(dict(voice=True, size=size))
                self.packets((6, "runtime"), (90, "warmup"), (100, "ready"))
                self.assertIs(self.voice.start(), self.proc)
                env = self.children.spawn.call_args.kwargs["env"]
                self.assertEqual(env["CHAT_BAR_TTS_SIZE"], size)
                self.assertEqual(env["CHAT_BAR_PREWARM"], "1")
                self.assertEqual(self.events[-1]["stage"], "ready")
                self.assertEqual(self.events[-1]["size"], size)
        self.assertEqual(self.children.spawn.call_count, 3)

    @patch("app.services.winsound.PlaySound")
    def test_disabled_or_replaced_worker_cannot_mark_another_model_ready(self, _):
        def change():
            self.voice.configure(dict(size="V5 Turbo", voice=True))
            return '{"progress":100,"stage":"ready"}\n'
        self.proc.stdout.readline.side_effect = change
        self.assertIsNone(self.voice.start())
        old = self.events[0]
        self.assertEqual(len(self.events), 1)
        self.proc.terminate.assert_called_once()
        self.packets((18, "engine"), (100, "ready"))
        self.voice.start()
        self.ctrl.cmd.assert_called_with("voice_load", "2 100 ready")
        self.voice.configure(dict(size="V5 Turbo", voice=False))
        Controller.receive(self.ctrl, "voice_load", old)
        self.ctrl.cmd.assert_called_with("voice_load", "0 0 off")
        self.assertIsNone(self.voice.start())

    def test_failure_eof_or_invalid_progress_never_shows_ready(self):
        for states in ([(0, "failed")], [], [(100, "warmup")], [(6, "ready")],
                       [(18, "engine"), (6, "runtime")]):
            with self.subTest(states=states):
                self.packets(*states)
                with self.assertRaises(ValueError):
                    self.voice.start()
                self.assertIsNone(self.voice.proc)
                self.ctrl.cmd.assert_called_with("voice_load", "1 0 failed")
                self.assertNotIn("ready", [e["stage"] for e in self.events])

    def test_missing_executable_clears_loading(self):
        self.children.spawn.side_effect = FileNotFoundError()
        with self.assertRaises(FileNotFoundError):
            self.voice.start()
        self.ctrl.cmd.assert_called_with("voice_load", "1 0 failed")
