"""Read-only release manifest for the local V2 Pro and V5 Turbo runtime."""
from collections.abc import Iterable
import hashlib
import json
import os
from pathlib import Path
import re


# These are installed import roots, not arbitrary folders under site-packages.
# In particular, do not ship pip, launchers, direct_url.json, or training tools.
_PY = """
    annotated_types certifi cffi charset_normalizer cloudpickle colorama decorator
    einops filelock fsspec huggingface_hub idna jinja2 joblib lazy_loader librosa
    llvmlite llvmlite.libs markdown_it markupsafe mdurl mpmath msgpack networkx
    numba numpy numpy.libs onnxruntime orjson packaging pkg_resources platformdirs pooch psutil
    pycparser pydantic pydantic_core pygments regex requests rich safetensors
    scipy scipy.libs setuptools six.py soundfile.py soxr sympy threadpoolctl.py
    tokenizers torch torchgen tqdm transformers typing_extensions.py
    typing_inspection urllib3 yaml _cffi_backend.cp312-win_amd64.pyd
    _distutils_hack _soundfile.py _soundfile_data _yaml
"""
_GSV = """
    assoc_scan chardet colorama einx frozendict lightning_utilities loguru
    packaging psutil torch_einops_utils torchmetrics win32_setctime
    x_transformers yaml _yaml
"""
_JA = "pyopenjtalk pyopenjtalk_plus.libs sudachidict_core sudachipy"
_ZH = "cn2an jieba proces pypinyin"
_EXCLUDE = {
    "__pycache__", ".git", ".cache", ".pytest_cache", ".ipynb_checkpoints",
    "test", "tests", "benchmarks", "examples", "tutorials", "build", "lpips_models",
}
_SKIP = {".pyc", ".pyo", ".log", ".pdb", ".lib", ".exp", ".a", ".obj",
         ".whl", ".ipynb", ".tmp", ".bak", ".nbi", ".nbc", ".key", ".env",
         ".bat", ".cmd", ".sh", ".exe", ".pickle"}


def _required(*paths):
    for path in paths:
        if not path.is_file() or path.is_symlink():
            raise FileNotFoundError(f"Missing or linked speech asset: {path}")
        yield path


def _tree(folder, *, skip=(), suffix=None):
    if not folder.is_dir() or folder.is_symlink() or os.path.isjunction(folder):
        raise FileNotFoundError(f"Missing or linked speech directory: {folder}")

    def fail(error):
        raise error

    for base, folders, names in os.walk(folder, onerror=fail):
        path = Path(base)
        folders[:] = sorted(f for f in folders if f not in _EXCLUDE and
                            (path != folder or f not in skip))
        for sub in folders:
            if (path/sub).is_symlink() or os.path.isjunction(path/sub):
                raise ValueError(f"Linked directory under {folder.name}")
        if folder.name == "transformers" and path == folder/"models":
            # AutoTokenizer imports EncoderDecoderConfig even for a local BERT.
            folders[:] = [f for f in folders if f in ("auto", "bert", "encoder_decoder")]
        for name in sorted(names):
            f = path / name
            if name in ("RECORD", "INSTALLER", "REQUESTED", "direct_url.json") or name.startswith(".env"):
                continue
            if f.suffix.lower() in _SKIP or suffix and f.suffix.lower() not in suffix:
                continue
            if f.is_symlink():
                raise ValueError(f"Linked file under {folder.name}")
            yield f


def _packages(folder, roots, extra_metadata=()):
    roots = roots.split()
    metadata = {r.removesuffix(".py") for r in roots} | set(extra_metadata)
    if "yaml" in metadata:
        metadata.add("pyyaml")
    if "markdown_it" in metadata:
        metadata.add("markdown_it_py")
    for name in roots:
        item = folder / name
        if item.is_dir():
            skip = {"torch": {"include", "share", "bin"},
                    # Japanese 何 uses pyopenjtalk's CPU ONNX predictor.
                    "onnxruntime": {"backend", "datasets", "quantization", "tools", "transformers"}}
            yield from _tree(item, skip=skip.get(name, ()))
        else:
            yield from _required(item)
    for meta in sorted(folder.glob("*.dist-info")):
        if meta.name.partition("-")[0].lower() in metadata:
            # Keep package versions, entry points, notices and bundled licenses.
            yield from _tree(meta)


def _python(home):
    yield from _required(home/"python.exe", home/"pythonw.exe", home/"LICENSE_PYTHON.txt")
    yield from _required(*sorted(home.glob("*.dll")))
    yield from _tree(home/"DLLs", suffix={".pyd", ".dll", ".txt"})
    yield from _tree(home/"Library/bin", suffix={".dll"})
    yield from _required(home/"Library/ssl/cert.pem", home/"Library/ssl/cacert.pem")
    yield from _tree(home/"Lib", skip={"site-packages", "idlelib", "ensurepip", "turtledemo", "venv"})
    yield from _packages(home/"Lib/site-packages", _PY)


def _upstream(repo):
    yield from _required(repo/"LICENSE", repo/"tools/__init__.py", repo/"tools/acceleration.py")
    src = repo/"GPT_SoVITS"
    for rel in ("Accel", "f5_tts/model", "text/zh_normalization"):
        yield from _tree(src/rel, suffix={".py"})
    for rel, names in {
        "AR": "__init__",
        "AR/models": "__init__ t2s_model utils",
        "AR/modules": "__init__ activation embedding patched_mha_with_cache scaling transformer",
        "module": ("__init__ attentions cache_dit commons core_vq ddp_utils distrib mel_processing "
                   "models models_v5 modules mrte_model quantize transforms"),
        "text": "__init__ chinese japanese symbols symbols2 tone_sandhi",
    }.items():
        for name in names.split():
            yield from _required(src/rel/(name + ".py"))
    yield from _required(src/"text/opencpop-strict.txt", src/"text/ja_userdic/user.dict",
                         src/"text/ja_userdic/userdict.csv", src/"text/ja_userdic/userdict.md5")
    models = src/"pretrained_models"
    bert = models/"chinese-roberta-wwm-ext-large"
    yield from _required(models/"gsv-v5-pretrained/vocoder.pth", bert/"config.json",
                         bert/"tokenizer.json", bert/"pytorch_model.bin")


def _assets(runtime):
    gsv = runtime/"gsv"
    data = gsv/"data"
    report = json.loads((gsv/"report.json").read_bytes())
    catalog = runtime/"prosody.json"
    phones = data/"2-name2text.txt"
    semantics = data/"6-name2semantic.tsv"
    for path, field in ((catalog, "sources_sha256"), (phones, "phones_sha256"),
                        (semantics, "semantic_sha256")):
        if hashlib.sha256(path.read_bytes()).hexdigest() != report[field]:
            raise ValueError(f"Reference manifest mismatch: {path.name}")
    yield from _required(catalog, runtime/"contour.npz", phones, semantics,
                         data/"speakers.json", gsv/"report.json", gsv/"fanxuner.ckpt",
                         gsv/"fanxuner-v2pro.pth", gsv/"fanxuner-v5turbo.pth")

    # Keep all 709 semantic/phoneme rows. Only the eligible 3–10 second
    # references can be opened by gptsovits_worker's conditioning() method.
    rows = json.loads(catalog.read_bytes())["rows"]
    keys = {r["key"] for r in rows}
    if len(keys) != 709 or len(rows) != 709 or keys != json.loads((data/"speakers.json").read_bytes())["files"].keys():
        raise ValueError("Incomplete speech corpus")
    for row in rows:
        key = row["key"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            raise ValueError("Invalid reference ID")
        if not row["excluded"] and 3 <= row["duration"] <= 10:
            yield from _required(data/"5-wav32k"/(key+".wav"), data/"7-sv_cn"/(key+".wav.pt"))


def voice_files(root: Path) -> Iterable[Path]:
    """Yield absolute paths under the project root. No copying or cache writes."""
    root = Path(root).resolve(strict=True)
    runtime = root/".runtime/voice"
    for module in ("runtime_base", "performance", "gsv_guard", "gsv_ja", "gsv_stream",
                   "v5_stream", "gptsovits_worker"):
        yield from _required(root/"voice"/(module+".py"))
    yield from _assets(runtime)
    yield from _upstream(runtime/"gsv/GPT-SoVITS")
    yield from _packages(runtime/"gsv/site", _GSV)
    yield from _packages(runtime/"gsv/ja", _JA, ("pyopenjtalk_plus",))
    yield from _packages(runtime/"gsv/zh", _ZH)
    yield from _packages(runtime/"metrics", "parselmouth.cp312-win_amd64.pyd", ("praat_parselmouth",))
    yield from _python(runtime/"python")
