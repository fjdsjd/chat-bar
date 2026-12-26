"""Synthetic Windows and NVIDIA probes only. No hardware access in this suite."""
import ctypes
from dataclasses import FrozenInstanceError
import json
import struct
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import hardware as hw


def row(index=0, size=8192, driver="580.00", cap="7.5", uuid="GPU-fake0", name="GeForce Test"):
    return f"{index}, {name}, {uuid}, {size}, {driver}, {cap}"


class Requirements(unittest.TestCase):
    def probe(self, data=None, cores=4, ram=16384, arch="x64", system="Windows 10", cpu="CPU Test", displays=()):
        def read(value):
            if isinstance(value, Exception):
                raise value
            return value

        with patch.object(hw.sys, "platform", "win32"), patch.multiple(
                hw, _system=lambda:read(system), _processor=lambda:read(cpu),
                _cores=lambda:read(cores), _memory_mib=lambda:read(ram),
                _arch=lambda:read(arch), _display_names=lambda:read(displays)), patch.object(hw, "_smi") as smi:
            smi.side_effect = lambda fields: read(row() if data is None else data)
            result = hw.detect()
            smi.assert_called_once_with("index,name,uuid,memory.total,driver_version,compute_cap")
        for label in ("local", "voice", "asr"):
            self.assertEqual(getattr(result, label+"_ok"), not getattr(result, label+"_reason"))
        return result

    def test_display_devices_are_unique_and_do_not_grant_eligibility(self):
        adapters = [("AMD Radeon RX 7800 XT", 5), ("Mirror driver", 9), ("", 0),
                    ("  amd Radeon  RX 7800 XT ", 1), ("Intel(R) UHD Graphics", 0)]
        def query(parent, index, pointer, flags):
            self.assertIsNone(parent)
            device = pointer._obj
            self.assertEqual(device.cb, ctypes.sizeof(device))
            self.assertEqual(flags, 0)
            if index == len(adapters):
                return 0
            device.DeviceString, device.StateFlags = adapters[index]
            return 1
        api = SimpleNamespace(user32=SimpleNamespace(EnumDisplayDevicesW=query))
        with patch.object(hw.ctypes, "windll", api, create=True):
            names = hw._display_names()
        self.assertEqual(names, ("AMD Radeon RX 7800 XT", "Intel(R) UHD Graphics"))
        r = self.probe(FileNotFoundError(), displays=names)
        self.assertFalse(r.local_ok or r.voice_ok or r.gpu_name)
        self.assertTrue(r.asr_ok)
        self.assertEqual(r.details()["display_names"],list(names))
        for name in names:
            self.assertIn(name, r.summary)

    def test_display_probe_failure_and_hybrid_graphics(self):
        missing = self.probe("", displays=OSError())
        self.assertEqual(missing.display_names, ())
        self.assertIn("显卡未识别", missing.summary)
        self.assertTrue(self.probe(displays=OSError()).local_ok)
        nvidia = "NVIDIA GeForce RTX 4080"
        self.assertFalse(self.probe("",displays=(nvidia,)).voice_ok)
        r = self.probe(row(name=nvidia), displays=("Intel Arc",nvidia))
        self.assertEqual(r.gpu_name, nvidia)
        self.assertIn("Intel Arc", r.summary)
        self.assertEqual(r.summary.count("RTX 4080"), 1)
        self.assertTrue(r.local_ok)

    def test_supported_workstations_and_unsupported_platforms(self):
        for build, name in ((10240,"Windows 10"),(19045,"Windows 10"),(22000,"Windows 11"),(26100,"Windows 11")):
            v = SimpleNamespace(platform_version=(10,0,build), product_type=1)
            with patch.object(hw.sys,"platform","win32"), patch.object(hw.sys,"getwindowsversion",
                                                                       return_value=v,create=True):
                self.assertEqual(hw._system(), name)
                v.product_type = 3
                self.assertEqual(hw._system(), "Windows Server")
            self.assertTrue(self.probe(system=name).local_ok)
        for kwargs in (dict(arch="ARM64"), dict(arch="x86"), dict(system="Windows Server"),
                       dict(system="Windows 8.1"), dict(arch=OSError())):
            r = self.probe(**kwargs)
            self.assertFalse(r.asr_ok or r.local_ok or r.voice_ok)
            self.assertIn("x64",r.asr_reason)

    def test_cores_are_physical_and_unknown_does_not_use_thread_count(self):
        records = b"".join(struct.pack("<II",0,n)+b"\xff"*(n-8) for n in (48,64,48,48))
        self.assertEqual(hw._core_records(records),4)
        for invalid in (b"", records[:-1], records+b"x", struct.pack("<II",0,0),
                        struct.pack("<II",3,8), struct.pack("<II",0,99999999)):
            self.assertEqual(hw._core_records(invalid),0)
        for cores in (0,2,3,OSError()):
            r = self.probe(cores=cores)
            self.assertFalse(r.asr_ok or r.local_ok or r.voice_ok)
            self.assertIn("物理核", r.local_reason)
        self.assertTrue(self.probe(cpu=FileNotFoundError()).local_ok)

    def test_memory_reservation_is_bounded_per_feature(self):
        for ram, speech, recognize in ((0,False,False), (7782,False,False), (7783,False,True),
                                      (8192,False,True), (15564,False,True), (15565,True,True),
                                      (16384,True,True), (OSError(),False,False)):
            with self.subTest(ram=ram):
                r = self.probe(ram=ram)
                self.assertEqual((r.local_ok,r.voice_ok,r.asr_ok), (speech,speech,recognize))
                if not speech:
                    self.assertIn("内存",r.local_reason)

    def test_vram_driver_and_compute_capability_are_independent(self):
        for size, local, voice in ((5631,False,False),(5632,False,True),(6144,False,True),
                                   (7679,False,True),(7680,True,True),(24576,True,True)):
            with self.subTest(size=size):
                r = self.probe(row(size=size))
                self.assertEqual((r.local_ok,r.voice_ok,r.asr_ok),(local,voice,True))
                if not local:
                    self.assertIn("8 GB", r.local_reason)
                if not voice:
                    self.assertIn("6 GB", r.voice_reason)
        self.assertTrue(self.probe(row(driver="580",cap="10.0")).local_ok)
        self.assertTrue(self.probe(row(cap="7.10")).local_ok)
        for value, why in ((row(driver="579.99"),"580"),(row(cap="7.4"),"7.5"),
                           (row(cap="[N/A]"),"计算能力"), (row(size="[N/A]"),"显存"),
                           (row(driver="unknown"),"驱动"), (row(uuid="[N/A]"),"标识")):
            r = self.probe(value)
            self.assertTrue(r.asr_ok)
            self.assertFalse(r.local_ok or r.voice_ok)
            self.assertIn(why, r.voice_reason)

    def test_best_supported_adapter_not_first_or_largest(self):
        data = "\r\n".join((row(0,24576,cap="6.1"), "garbage",
                            row(1,6144,uuid="GPU-fake1"), row(4,8192,uuid="GPU-fake4"),
                            row(3,12288,uuid="GPU-fake3",name='"NVIDIA GeForce RTX, test"')))
        r = self.probe(data)
        self.assertEqual((r.gpu_index,r.gpu_name,r.gpu_uuid),(3,"NVIDIA GeForce RTX, test","GPU-fake3"))
        self.assertTrue(r.local_ok)
        self.assertEqual(len(r.details()["gpus"]),4)
        r = self.probe(row(0,24576,driver="570.00")+"\n"+row(5,6144,uuid="GPU-fake5"))
        self.assertTrue(r.voice_ok)
        self.assertFalse(r.local_ok)
        self.assertEqual(r.gpu_index,5)

    def test_driver_failures_preserve_recognition_and_explain_unavailability(self):
        for failure, why in (("","独立显卡"), ("No devices were found","独立显卡"),
                              ("broken","识别"), (subprocess.TimeoutExpired("smi",3),"超时"),
                              (FileNotFoundError(),"未找到"),(PermissionError(),"驱动"),
                              (subprocess.CalledProcessError(9,"smi"),"驱动")):
            r = self.probe(failure)
            self.assertTrue(r.asr_ok)
            self.assertFalse(r.local_ok or r.voice_ok or r.gpu_uuid or r.gpu_name)
            self.assertIsNone(r.gpu_index)
            self.assertIn(why,r.voice_reason)
            with patch.object(hw,"_smi") as query:
                self.assertIsNone(hw.selected_free_mib(r))
                query.assert_not_called()

    def test_diagnostics_do_not_leak_hardware_identifier_and_report_is_frozen(self):
        r = self.probe()
        info = r.details()
        self.assertIn("4 核",r.summary)
        self.assertIn("16 GB",r.summary)
        self.assertIn(r.gpu_name,r.summary)
        self.assertNotIn(r.gpu_uuid, repr(r)+r.summary+json.dumps(info))
        info["gpus"][0]["name"]="changed"
        self.assertEqual(r.gpu_name,"GeForce Test")
        with self.assertRaises(FrozenInstanceError):
            r.physical_cores=1
        with self.assertRaises(FrozenInstanceError):
            r.devices[0].index=5

    def test_free_memory_refresh_targets_only_selected_uuid_and_fails_closed(self):
        r = self.probe(row(0,4096)+"\n"+row(2,8192,uuid="GPU-fake2"))
        with patch.object(hw,"_smi_path",return_value="mock-nvidia-smi.exe"), \
                patch.object(subprocess,"check_output") as query:
            for answer, expected in ((b"0\n",0),(b"5100\r\n",5100),(b"10240",None),
                                     (b"N/A",None),(b"3140\n5200\n",None),(b"-1",None)):
                query.return_value=answer
                self.assertEqual(hw.selected_free_mib(r),expected)
                args=query.call_args.args[0]
                self.assertIn("--id=GPU-fake2",args)
                self.assertIn("--query-gpu=memory.free",args)
                self.assertLessEqual(query.call_args.kwargs["timeout"],3)
            for error in (FileNotFoundError(),subprocess.TimeoutExpired("smi",3),
                          subprocess.CalledProcessError(9,"smi")):
                query.side_effect=error
                self.assertIsNone(hw.selected_free_mib(r))
