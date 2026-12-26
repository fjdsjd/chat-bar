"""GPU admission for the GPT-SoVITS worker, with no CUDA or torch import."""
import builtins
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from voice import gptsovits_worker as worker


GPU = "GPU-01234567-89ab-cdef-0123-456789abcdef"


class SpeechCudaTests(unittest.TestCase):
    def setUp(self):
        self.cuda = Mock()
        self.cuda.is_available.return_value = True
        self.cuda.device_count.return_value = 1
        self.cuda.get_device_properties.return_value = SimpleNamespace(uuid=GPU[4:])
        self.torch = SimpleNamespace(cuda=self.cuda, version=SimpleNamespace(cuda="13.0"))
        self.enterContext(patch.dict(sys.modules, torch=self.torch))
        self.enterContext(patch.dict(os.environ, CHATBAR_GPU_UUID=GPU, CUDA_VISIBLE_DEVICES="3,1"))

    def test_masks_before_import_and_uses_remapped_ordinal(self):
        original = builtins.__import__
        observed = []

        def observe(name, *args, **kwargs):
            if name == "torch":
                observed.append(os.environ.get("CUDA_VISIBLE_DEVICES"))
            return original(name, *args, **kwargs)

        with patch.object(builtins, "__import__", observe):
            self.assertEqual(worker.cuda_device(), "cuda:0")
        self.assertEqual(observed, [GPU])
        self.cuda.get_device_properties.assert_called_once_with(0)
        self.cuda.set_device.assert_called_once_with(0)

    def test_accepts_prefixed_uuid_and_uppercase_hex(self):
        self.cuda.get_device_properties.return_value.uuid = GPU.upper()
        os.environ["CHATBAR_GPU_UUID"] = GPU.upper()
        self.assertEqual(worker.cuda_device(), "cuda:0")
        self.assertEqual(os.environ["CUDA_VISIBLE_DEVICES"], GPU)

    def test_no_uuid_keeps_existing_visibility_and_picks_first_cuda_card(self):
        del os.environ["CHATBAR_GPU_UUID"]
        self.assertEqual(worker.cuda_device(), "cuda:0")
        self.assertEqual(os.environ["CUDA_VISIBLE_DEVICES"], "3,1")
        self.cuda.get_device_properties.assert_not_called()
        self.cuda.set_device.assert_called_once_with(0)

    def test_cannot_select_a_list_ordinal_or_partial_uuid(self):
        for value in ("0", "GPU-0123", GPU + ",1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                os.environ["CHATBAR_GPU_UUID"] = value
                worker.cuda_device()
        self.assertEqual(os.environ["CUDA_VISIBLE_DEVICES"], "3,1")
        self.cuda.is_available.assert_not_called()

    def test_ignored_mask_or_mismatched_device_is_rejected(self):
        self.cuda.device_count.return_value = 2
        with self.assertRaisesRegex(RuntimeError, "isolate"):
            worker.cuda_device()
        self.cuda.device_count.return_value = 1
        self.cuda.get_device_properties.return_value.uuid = GPU[:-1] + "0"
        with self.assertRaisesRegex(RuntimeError, "differs"):
            worker.cuda_device()
        self.cuda.set_device.assert_not_called()

    def test_both_models_reject_unavailable_cuda_before_loading_weights(self):
        checkpoints = {"fanxuner.ckpt": "", "fanxuner-v2pro.pth": "", "fanxuner-v5turbo.pth": ""}
        with patch.object(Path, "read_text", return_value=json.dumps({"checkpoints": checkpoints})), \
                patch.object(worker, "checked_load") as load:
            for size in ("V2 Pro", "V5 Turbo"):
                for selected, compiled, available in ((GPU, "13.0", False), ("", "13.0", False), ("", None, True)):
                    os.environ.update(CHAT_BAR_TTS_SIZE=size, CHATBAR_GPU_UUID=selected)
                    self.torch.version.cuda = compiled
                    self.cuda.is_available.return_value = available
                    progress = Mock()
                    with self.subTest(size=size, selected=selected, compiled=compiled), \
                            self.assertRaisesRegex(RuntimeError, "NVIDIA CUDA"):
                        worker.Voice(progress)
                    progress.assert_called_once_with(6, "runtime")
            load.assert_not_called()
            self.cuda.set_device.assert_not_called()


if __name__ == "__main__":
    unittest.main()
