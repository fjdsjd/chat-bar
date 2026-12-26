"""Startup, saved preferences, model switches and worker admission, without CUDA."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import tempfile
import threading
import unittest

from app import game, hardware, services
from app.services import ModelBlocked, LOCAL


def spec(vram=8192, cores=4):
    gpu = hardware._GPU(2, "NVIDIA GeForce Example", "GPU-test", vram, "600.00", "8.6")
    return hardware.Report("Windows 11", "x64", "Test CPU", cores, 16384, (gpu,) if vram else ())


class Gate(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.jobs = Mock()
        self.jobs.spawn.return_value.poll.return_value = None
        self.enterContext(patch.object(threading.Thread, "start"))

    def boot(self, report):
        self.enterContext(patch.multiple(game, DATA=self.root/"userdata", machine=lambda:report,
                                         Pipe=lambda callback:SimpleNamespace(name="test-pipe"),
                                         Children=lambda:self.jobs, QTimer=Mock()))
        return game.Controller(SimpleNamespace(run=self.root))

    def test_old_local_preset_and_secret_never_autoswitch_to_cloud(self):
        profiles = services.Profiles(self.root/"userdata")
        profiles.save("DeepSeek", dict(services.new_profile("DeepSeek"), api_key="test-placeholder"))
        profiles.save(LOCAL, services.new_profile(LOCAL))
        before = profiles.file.read_bytes()
        c = self.boot(spec(4096))
        self.assertTrue(c.paused)
        self.assertFalse(c.voice.enabled)
        self.assertEqual(before, profiles.file.read_bytes())
        self.assertEqual(c.profiles.cfg["preset"], LOCAL)
        options = (self.root/"options.txt").read_text("utf8")
        for item in ("disabled=1","preset=2","size=3","local_block=","voice_block="):
            self.assertIn(item, options)
        self.assertNotIn("test-placeholder", options)
        self.assertFalse((self.root/"battle.enabled").exists())
        self.assertFalse((self.root/"story.enabled").exists())
        c.ask = Mock()
        self.assertFalse(c.talk("hi"))
        c.record()
        c.bridge("story", {"id":1})
        c.offer({"id":2})
        for name in ("story-1.txt","decision-2.txt"):
            self.assertEqual((self.root/name).read_bytes(), b"")
        c.ask.assert_not_called()
        self.jobs.spawn.assert_not_called()

    def test_blocked_save_test_and_approved_remote(self):
        c = self.boot(spec(4096))
        opts = dict(language="zh", speech="ja", mic_mode="hold", voice=False, size="V2 Pro",
                    story=True, battle=True)
        for n in (LOCAL,"Ollama","DeepSeek"):
            p = services.new_profile(n)
            c.save(n,p,opts)
            self.assertTrue(c.paused)
            with patch.object(game,"thread",lambda f:f()),patch.object(game.Brain,"check") as ping:
                c.test(n,p,opts)
                ping.assert_not_called()
        p = dict(services.new_profile("DeepSeek"), api_key="local-placeholder")
        c.save("DeepSeek",p,dict(opts,voice=True))
        self.assertTrue(c.paused)
        self.assertFalse(c.profiles.file.exists())
        c.save("DeepSeek",p,opts)
        self.assertFalse(c.paused)
        self.assertTrue((self.root/"battle.enabled").exists())
        self.assertTrue((self.root/"story.enabled").exists())
        self.assertIn("disabled=0",(self.root/"options.txt").read_text("utf8"))
        self.jobs.spawn.assert_not_called()

    def test_existing_remote_keeps_api_and_disables_only_unsupported_features(self):
        profiles = services.Profiles(self.root/"userdata")
        profiles.save("DeepSeek",dict(services.new_profile("DeepSeek"),api_key="dummy"))
        before = profiles.file.read_bytes()
        c = self.boot(spec(0))
        self.assertFalse(c.paused)
        self.assertFalse(c.voice.enabled)
        self.assertTrue(c.hardware.asr_ok)
        self.assertTrue(c.settings["battle"])
        self.assertEqual(before,profiles.file.read_bytes())
        self.jobs.spawn.assert_not_called()

    def test_remote_and_six_gb_allow_speech_without_local_llm(self):
        profiles = services.Profiles(self.root/"userdata")
        profiles.save("DeepSeek",dict(services.new_profile("DeepSeek"),api_key="dummy"))
        c = self.boot(spec(6144))
        self.assertFalse(c.paused)
        self.assertTrue(c.voice.enabled)
        self.assertFalse(c.local.accelerated)
        self.assertIsNone(c.local.process)

    def test_other_local_addresses_are_blocked(self):
        for url in ("http://localhost:11434","http://127.0.0.2:8080","http://[::1]:9999",
                    "https://[::ffff:127.0.0.1]/v1","https://localhost./v1"):
            with self.subTest(url=url), self.assertRaises(ModelBlocked):
                services.check_endpoint(spec(0),"Ollama",dict(model="test",base_url=url))
        services.check_endpoint(spec(0),"Ollama",dict(model="test",base_url="https://other.example/v1"))

    def test_low_hardware_never_creates_workers_or_recognizer(self):
        report = spec(0,2)
        with self.assertRaises(ModelBlocked):services.Local(self.jobs,report).config({})
        v = services.Voice(self.jobs,self.root,Mock(),report)
        v.configure(dict(voice=True,size="V5 Turbo"))
        self.assertFalse(v.enabled)
        v.enabled=True
        with self.assertRaises(ModelBlocked):v.start()
        mic = services.Ears(report)
        with self.assertRaises(ModelBlocked):mic.begin()
        with self.assertRaises(ModelBlocked):mic.transcribe(None)
        self.assertIsNone(mic.model)
        self.jobs.spawn.assert_not_called()

    def test_vram_exhaustion_does_not_start_cpu_or_voice(self):
        with patch.object(hardware,"selected_free_mib",return_value=1000):
            c = self.boot(spec())
            self.assertTrue(c.paused)
            self.assertIn("显存",c.paused)
            for size in ("V2 Pro","V5 Turbo"):
                c.voice.configure(dict(voice=True,size=size))
                with self.assertRaises(ModelBlocked):c.voice.start()
        self.jobs.spawn.assert_not_called()

    def test_vulkan_select_by_name_never_falls_back_to_cpu(self):
        output = SimpleNamespace(stdout="Vulkan0: Intel (200 MiB, 200 MiB free)\n"
                                 "  Vulkan1: NVIDIA GeForce Example (8160 MiB, 6096 MiB free)",stderr="")
        with patch.object(hardware,"selected_free_mib",return_value=6144), \
                patch.object(services.subprocess,"run",return_value=output), \
                patch.object(Path,"is_file",return_value=True):
            local = services.Local(self.jobs,spec())
            local.config({})
            args = self.jobs.spawn.call_args.args[0]
            self.assertEqual(args[0].parent.name,"llama-vk")
            self.assertEqual(args[args.index("--device")+1],"Vulkan1")
            self.assertTrue(local.accelerated)
            local.process.poll.return_value=1
            self.assertTrue(local.failure())
            local._watch(local.process,local.port)
            self.jobs.spawn.assert_called_once()
            output.stdout = "Vulkan0: Intel (200 MiB, 200 MiB free)"
            with self.assertRaises(ModelBlocked):local.config({})
            self.jobs.spawn.assert_called_once()

    def test_exit_disables_game_hooks_and_keeps_previous_profile(self):
        with patch.object(hardware,"selected_free_mib",return_value=6500), \
                patch.object(services,"vulkan_device",return_value="Vulkan0"), \
                patch.object(Path,"is_file",return_value=True):
            c=self.boot(spec())
        self.assertFalse(c.paused)
        c.local.process.poll.return_value=1
        c.session.game=Mock()
        c.session.game.poll.return_value=None
        c.keys=Mock()
        c.tick()
        self.assertTrue(c.paused)
        self.assertFalse((self.root/"battle.enabled").exists())
        self.assertFalse((self.root/"story.enabled").exists())
        self.assertFalse(c.voice.enabled)
        self.assertEqual(c.profiles.cfg["preset"],LOCAL)
        self.jobs.spawn.assert_called_once()
