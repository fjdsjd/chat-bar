"""Private local speech IPC, runtime setup, and atomic mono WAV publication."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime/voice"
LANGUAGES = {"zh": "Chinese", "ja": "Japanese"}
_DLLS = []


def loading(replies):
    """Opt-in startup packets. Standalone synthesis clients still see one reply per request."""
    if os.getenv("CHAT_BAR_PROGRESS") != "1":
        return lambda *args: None

    def report(percent, stage):
        print(json.dumps({"progress": percent, "stage": stage}), file=replies, flush=True)
    return report


def configure():
    sys.dont_write_bytecode = sys.dont_write_bytecode or not Path(sys.executable).is_relative_to(RUNTIME)
    # Never let the user's Python installation override the TTS runtime.
    if Path(sys.executable).is_relative_to(RUNTIME):
        sys.path[:] = [p for p in sys.path if p and
                       (Path(p).is_relative_to(RUNTIME) or Path(p).resolve() == Path(__file__).parent)]
    sys.path.insert(0, str(RUNTIME / "metrics"))
    if (RUNTIME / "site").is_dir():
        sys.path.insert(0, str(RUNTIME / "site"))
    os.environ.update(HF_HOME=str(RUNTIME / "hf"), HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false", NUMBA_DISABLE_JIT="1",
                      HF_HUB_DISABLE_PROGRESS_BARS="1", NUMBA_CACHE_DIR=str(RUNTIME / "numba"))
    if sys.platform == "win32":
        lib = Path(sys.executable).parent / "Library/bin"
        if lib.exists():
            os.environ["PATH"] = str(lib) + os.pathsep + os.environ["PATH"]
            _DLLS.append(os.add_dll_directory(str(lib)))


class Voice:
    def request(self, req):
        return self._request(req)

    def _request(self, req, out=None):
        import soundfile as sf
        start = time.perf_counter()
        text, lang = req.get("text"), req.get("language")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 96 or not re.search(r"\w", text):
            raise ValueError("Expected 1-96 characters of speech")
        if lang not in LANGUAGES:
            raise ValueError("Expected language zh or ja")
        output = Path(req["path"])
        if not output.is_absolute() or output.suffix.lower() != ".wav" or output.drive.startswith("\\\\"):
            raise ValueError("Expected absolute local WAV destination")
        text = " ".join(text.split())
        options = {"out": out} if out is not None else {}
        samples, rate, key = self.synthesize(text, lang, req.get("delivery"), req.get("story_key"), **options)
        if out is not None:
            out.check()
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".wav", delete=False) as tmp:
            pending = Path(tmp.name)
        try:
            sf.write(pending, samples, rate, subtype="PCM_16")
            if out is not None:
                out.check()
            pending.replace(output)
        finally:
            pending.unlink(missing_ok=True)
        return dict(ok=True, seconds=round(time.perf_counter()-start, 3),
                    duration=round(len(samples)/rate, 3), sample_rate=rate, reference=key,
                    checkpoint=self.checkpoint)
