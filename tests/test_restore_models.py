import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import restore_models as models


class RestoreTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.data = b"verified"
        self.item = {
            "path": "voice/model.pth",
            "url": "https://example.invalid/model.pth",
            "sha256": hashlib.sha256(self.data).hexdigest(),
            "size": len(self.data),
        }
        self.path = self.root / ".runtime" / self.item["path"]
        network = patch.object(models, "urlopen")
        self.network = network.start()
        self.addCleanup(network.stop)

    def reply(self, data, status=200, **headers):
        response = io.BytesIO(data)
        response.status = status
        response.headers = headers
        self.network.return_value = response

    def test_offline_check_does_not_create_files(self):
        with self.assertRaisesRegex(ValueError, "missing"):
            models.restore(self.root, self.item, True)
        self.assertEqual(list(self.root.iterdir()), [])
        self.network.assert_not_called()

    def test_interrupted_download_resumes(self):
        self.reply(self.data[:3])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            models.restore(self.root, self.item, False)
        self.assertFalse(self.path.exists())
        self.reply(self.data[3:], 206, **{"Content-Range": "bytes 3-7/8"})
        models.restore(self.root, self.item, False)
        self.assertEqual(self.network.call_args.args[0].get_header("Range"), "bytes=3-")
        self.assertEqual(self.path.read_bytes(), self.data)
        self.assertEqual(models.restore(self.root, self.item, True), "OK")

    def test_wrong_digest_never_installed(self):
        self.reply(b"XXXXXXXX")
        with self.assertRaisesRegex(ValueError, "bad download"):
            models.restore(self.root, self.item, False)
        self.assertFalse(self.path.exists())

    def test_development_report_preserved(self):
        self.path.parent.mkdir(parents=True)
        self.item["required_fields"] = {"checkpoints": {"new": "expected"}}
        data = json.dumps({"checkpoints": {"new": "expected", "old": "other"}}).encode()
        self.path.write_bytes(data)
        self.assertEqual(models.restore(self.root, self.item, False), "OK")
        self.item["required_fields"]["checkpoints"]["new"] = "different"
        with self.assertRaisesRegex(ValueError, "left untouched"):
            models.restore(self.root, self.item, False)
        self.assertEqual(self.path.read_bytes(), data)
        self.network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
