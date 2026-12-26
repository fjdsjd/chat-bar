"""Offline, single-model GPT-SoVITS worker for V2 Pro and V5 Turbo.

Uses the same JSON-lines / atomic PCM WAV contract as worker.py. Reference
phones, 25 Hz semantic tokens, 32 kHz audio and speaker vectors all come
from the matching Japanese training run. No WebUI or external ASR is needed.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import traceback

if __package__:
    from . import runtime_base as worker
else:
    import runtime_base as worker


GSV = worker.RUNTIME / "gsv"
SOURCE = GSV / "GPT-SoVITS"
PRETRAINED = SOURCE / "GPT_SoVITS/pretrained_models"
BERT = PRETRAINED / "chinese-roberta-wwm-ext-large"
VOCODER = PRETRAINED / "gsv-v5-pretrained/vocoder.pth"
DATA = GSV / "data"
VERSIONS = {"V2 Pro": "v2Pro", "V5 Turbo": "v5turbo"}
# All occurrences of these s1v3 codes in the 709 originals are below
# -45 dBFS. They can alternate during a runaway silent continuation.
QUIET = (486, 280, 105, 271, 536)


def configure():
    worker.configure()
    sys.path[:0] = list(map(str, (Path(__file__).parent, GSV / "ja", GSV / "zh",
                                 GSV / "site", SOURCE / "GPT_SoVITS", SOURCE)))
    os.environ.update(version="v2", TQDM_DISABLE="1")


def cuda_device():
    """Restrict this speech process before the first torch/CUDA import."""
    selected = os.environ.get("CHATBAR_GPU_UUID", "").strip()
    if selected:
        # nvidia-smi reports physical UUIDs. Never interpret an ordinal,
        # abbreviated prefix or comma-separated list as a selected card.
        if not re.fullmatch(r"GPU-[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}", selected, re.I | re.ASCII):
            raise ValueError("Invalid speech GPU UUID")
        selected = "GPU-" + selected[4:].lower()
        os.environ["CUDA_VISIBLE_DEVICES"] = selected

    import torch
    if not torch.version.cuda or not torch.cuda.is_available():
        raise RuntimeError("GPT-SoVITS requires an available NVIDIA CUDA GPU")
    if selected:
        # Guard against an already-initialized CUDA context ignoring the mask.
        if torch.cuda.device_count() != 1:
            raise RuntimeError("Speech GPU selection did not isolate one device")
        actual = str(torch.cuda.get_device_properties(0).uuid).lower().removeprefix("gpu-")
        if actual != selected[4:]:
            raise RuntimeError("CUDA device differs from the selected speech GPU")
    torch.cuda.set_device(0)
    return "cuda:0"


def checked_load(path, sha256):
    import torch
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != sha256:
            raise ValueError(f"Unexpected or damaged checkpoint {path.name}")
        f.seek(0)
        return torch.load(f, map_location="cpu", weights_only=True)


class Frontend:
    """Single-language input is explicit, independent of the subtitle language."""

    def __init__(self, device, dtype):
        import jieba
        import jieba.posseg
        from transformers import BertTokenizerFast

        # The upstream text.chinese G2P uses the jieba_fast module name.
        # Its pure-Python API is available on Windows with the same dictionary.
        sys.modules.setdefault("jieba_fast", jieba)
        sys.modules.setdefault("jieba_fast.posseg", jieba.posseg)
        from text import chinese
        from gsv_ja import clean_ja

        self.chinese, self.clean_ja = chinese, clean_ja
        self.device, self.dtype = device, dtype
        self.tokenizer = BertTokenizerFast(tokenizer_file=str(BERT / "tokenizer.json"),
                                           local_files_only=True)
        self.bert = None

    def encode(self, text, language):
        import torch
        from text import cleaned_text_to_sequence

        text = re.sub(r"([。！？?!…～~，、,])[\s。！？?!…～~，、,]+", r"\1", text.strip())
        if text[-1:] not in "。！？?!…～~.":
            text += "。"
        if language == "ja":
            phones, _, _ = self.clean_ja(text)
            bert = torch.zeros((1024, len(phones)), device=self.device, dtype=self.dtype)
        else:
            # Use upstream's local pypinyin + sandhi frontend. The optional
            # chinese2 frontend tries to download G2PW on its first import.
            norm = self.chinese.text_normalize(text)
            if not re.search(r"[\u4e00-\u9fff]", norm):
                raise ValueError("No Mandarin syllables in speech")
            phones, counts = self.chinese.g2p(norm)
            tokenized = self.tokenizer(norm, return_tensors="pt").to(self.device)
            if tokenized.input_ids.shape[1] != len(counts) + 2 or sum(counts) != len(phones):
                raise ValueError("Chinese phone alignment failed")
            if self.bert is None:
                from transformers import BertModel
                self.bert = BertModel.from_pretrained(
                    str(BERT), local_files_only=True, add_pooling_layer=False, dtype=self.dtype
                ).eval().to(self.device)
            hidden = self.bert(**tokenized, output_hidden_states=True).hidden_states[-3][0, 1:-1]
            repeats = torch.tensor(counts, device=self.device)
            bert = hidden.repeat_interleave(repeats, dim=0, output_size=len(phones)).T
        if not phones or not any(p.isalpha() and p != "UNK" for p in phones):
            raise ValueError("No pronounceable speech")
        return cleaned_text_to_sequence(phones, "v2"), bert


def reference_table(prosody):
    """Join original Japanese reference assets by stable key, never by order."""
    from text import cleaned_text_to_sequence
    phones = {}
    for line in (DATA / "2-name2text.txt").read_text("utf-8-sig").splitlines():
        if not line.strip():
            continue
        name, tokens, _, _ = line.split("\t", 3)
        key = Path(name).stem
        if key in phones or key not in prosody.keys:
            raise ValueError("Unexpected Japanese reference key")
        phones[key] = cleaned_text_to_sequence(tokens.split(), "v2")
    refs = {}
    for line in (DATA / "6-name2semantic.tsv").read_text("utf-8-sig").splitlines():
        if not line.strip() or line.startswith("item_name\t"):
            continue
        name, raw = line.split("\t")
        key = Path(name).stem
        codes = list(map(int, raw.split()))
        if key in refs or not 0 <= min(codes) <= max(codes) < 1024:
            raise ValueError("Invalid reference semantics")
        refs[key] = (phones[key], codes)
    if len(refs) != 709 or refs.keys() != prosody.keys.keys():
        raise ValueError("The trained references do not match the 709-line catalog")
    # Upstream requires 3–10 seconds for conditioning. Performance still uses
    # the entire catalog for regression and for the original scene's controls.
    ids = prosody.items
    prosody.items = ids[(prosody.lengths[ids] >= 3) & (prosody.lengths[ids] <= 10)]
    if not len(prosody.items):
        raise ValueError("No suitable Japanese conditioning reference")
    return refs


def load_vocoder():
    from module.models import Generator
    vocoder = Generator(
        initial_channel=100, resblock="1", resblock_kernel_sizes=[3, 7, 11],
        resblock_dilation_sizes=[[1, 3, 5]] * 3, upsample_rates=[10, 6, 2, 2, 2],
        upsample_initial_channel=512, upsample_kernel_sizes=[20, 12, 4, 4, 4],
        gin_channels=0, is_bias=True,
    )
    vocoder.remove_weight_norm()
    state = checked_load(VOCODER, "b7543c83222aa2105bb4efb56845086bc5f2eeba61243d723ffa062052b3221f")
    vocoder.load_state_dict(state)
    return vocoder


def load_acoustic(data, version):
    from module.models import SynthesizerTrn, SynthesizerTrnV3
    config = data["config"]
    audio = config["data"]
    options = dict(config["model"], semantic_frame_rate="25hz", version=version)
    cls = SynthesizerTrn if version == "v2Pro" else SynthesizerTrnV3
    model = cls(audio["filter_length"] // 2 + 1,
                config["train"]["segment_size"] // audio["hop_length"],
                n_speakers=audio["n_speakers"], **options)
    # The posterior encoder is intentionally absent from inference checkpoints.
    if hasattr(model, "enc_q"):
        del model.enc_q
    model.load_state_dict({k: v for k, v in data["weight"].items() if not k.startswith("enc_q.")})
    return model, audio


def prepare_graph(gpt, device, dtype):
    """Use upstream's one-lane PyTorch SDPA graph when available."""
    import torch
    from tools.acceleration import cuda_graph_available
    if not cuda_graph_available(device):
        return None
    try:
        from GPT_SoVITS.Accel.PyTorch.AR.backends.torch_static_cuda_graph import T2SDecoder
        from GPT_SoVITS.Accel.PyTorch.AR.t2s_engine import T2SEngine
        decoder = T2SDecoder(gpt["config"], max_batch_size=1, max_seq_length=2048)
        decoder.load_state_dict(gpt["weight"].copy())
        engine = T2SEngine(decoder.eval(), device=torch.device(device), dtype=dtype,
                           start_background=False, use_cuda_graph=True)
        if engine.model_runner.graph_applicable:
            print("GPT CUDA graph ready", file=sys.stderr, flush=True)
            return engine
        engine.shutdown()
    except (ImportError, OSError, RuntimeError, ValueError, KeyError) as exc:
        print("GPT CUDA graph unavailable:", type(exc).__name__, file=sys.stderr, flush=True)
    return None


class RepetitionGuard:
    """Stop a stuck acoustic code without blocking separated pauses."""

    def __init__(self, decoder, device, guard_gaps):
        import torch
        self.guard_gaps = guard_gaps
        self.last = torch.zeros((1, 1), dtype=torch.long, device=device)
        self.count = torch.zeros_like(self.last)
        self.gap = torch.zeros_like(self.last)
        self.quiet = torch.tensor(QUIET, device=device).view(1, -1)
        self.handles = (decoder.ar_audio_embedding.register_forward_pre_hook(self.record),
                        decoder.ar_predict_layer.register_forward_hook(self.penalize))

    def record(self, module, args):
        import torch
        codes = args[0]
        if codes.numel() == 1:
            code = codes.reshape(1, 1)
            self.count = torch.where(code == self.last, self.count + 1, 1)
            self.last = code.long()
            if self.guard_gaps:
                silent = (self.quiet == code).any(dim=-1, keepdim=True)
                self.gap = torch.where(silent, self.gap + 1, 0)

    def penalize(self, module, args, logits):
        # 486 is the common s1v3 quiet unit (25 steps/s). Constrain only
        # uninterrupted runs. The next token can still be any pause or EOS.
        import torch
        block = (self.count >= 8) | ((self.last == 486) & (self.count >= 4))
        score = logits.gather(-1, self.last)
        logits.scatter_(-1, self.last, torch.where(block, -torch.inf, score))
        if self.guard_gaps:
            quiet_scores = logits.gather(-1, self.quiet)
            logits.scatter_(-1, self.quiet, torch.where(self.gap >= 10, -torch.inf, quiet_scores))

    def close(self):
        for handle in self.handles:
            handle.remove()


class Voice(worker.Voice):
    def __init__(self, progress=lambda *args: None):
        self.progress = progress
        self.version = VERSIONS[os.environ.get("CHAT_BAR_TTS_SIZE", "V2 Pro")]
        self.checkpoint = f"gpt-sovits-{self.version.lower()}-709"
        report = json.loads((GSV / "report.json").read_text("utf8"))
        hashes = report["checkpoints"]
        s1 = "fanxuner.ckpt"
        s2 = f"fanxuner-{self.version.lower()}.pth"
        if s1 not in hashes or s2 not in hashes:
            raise FileNotFoundError("Selected Fanxuner fine-tune is not installed")
        progress(6, "runtime")
        self.device = cuda_device()
        import torch
        self.dtype = torch.float16
        progress(18, "engine")
        from AR.models.t2s_model import Text2SemanticDecoder
        from performance import Performance

        progress(32, "assets")
        torch.set_num_threads(4)
        self.prosody = Performance(load_codes=False)
        self.stream = None
        if report["clips"] != 709 or report["sources_sha256"] != self.prosody.signature:
            raise ValueError("Fine-tune and source catalog differ")
        for name, field in (("2-name2text.txt", "phones_sha256"), ("6-name2semantic.tsv", "semantic_sha256")):
            if hashlib.sha256((DATA / name).read_bytes()).hexdigest() != report[field]:
                raise ValueError("Reference table changed after training")
        self.refs = reference_table(self.prosody)
        progress(38, "frontend")
        self.frontend = Frontend(self.device, self.dtype)
        progress(48, "semantic")
        gpt = checked_load(GSV / s1, hashes[s1])
        progress(53, "graph")
        with torch.inference_mode():
            self.graph = prepare_graph(gpt, self.device, self.dtype)
        progress(66, "decoder")
        self.gpt = Text2SemanticDecoder(gpt["config"])
        self.gpt.load_state_dict({k.removeprefix("model."): v for k, v in gpt["weight"].items()})
        del gpt
        self.gpt.eval().to(self.dtype)
        if self.graph is None:
            self.gpt.to(self.device)
        progress(72, "acoustic")
        self.acoustic, self.audio = load_acoustic(checked_load(GSV / s2, hashes[s2]), self.version)
        self.acoustic.eval().to(self.device, self.dtype)
        if self.version == "v2Pro":
            progress(79, "speaker")
            self.speakers = json.loads((DATA / "speakers.json").read_text("utf8"))["files"]
            if self.speakers.keys() != self.refs.keys():
                raise ValueError("Speaker bank and reference catalog differ")
        else:
            progress(79, "vocoder")
            self.vocoder = load_vocoder().eval().to(self.device, self.dtype)
        self.rate = 32000 if self.version == "v2Pro" else 48000
        print(f"GPT-SoVITS {self.version} {self.device}, {len(self.refs)} training clips, "
              f"{len(self.prosody.items)} eligible references", file=sys.stderr, flush=True)

    def request(self, req, emit=None):
        if req.get("stream") is not True:
            return super().request(req)
        from gsv_stream import Stream, Cancelled
        out = Stream(req, emit, self.checkpoint, rate=self.rate)
        try:
            out.check()
            if self.graph is not None and emit:
                self.stream = out
            result = super().request(req)
            out.check()
            if out.segments:
                result["segments"] = out.segments
            return result
        except Cancelled:
            return dict(ok=False, cancelled=True)
        finally:
            self.stream = None

    def warmup(self):
        import torch
        from gsv_stream import Stream
        started = time.perf_counter()
        try:
            if self.version != "v2Pro":
                from v5_stream import setup
                torch.backends.cudnn.benchmark = False
                setup(self)
            with torch.inference_mode():
                for percent, stage, lang, text in ((83, "languages", "zh", "我们一起干杯吧。"),
                                                   (92, "warmup", "ja", "もう一度、乾杯しよっか？")):
                    if self.graph is not None:
                        self.stream = Stream({}, lambda _: None, self.checkpoint, rate=self.rate)
                    self.progress(percent, stage)
                    self.synthesize(text, lang)
                    if self.graph is not None and not self.stream.sent:
                        raise RuntimeError("No audio from streaming warmup")
                torch.cuda.synchronize(self.device)
            print(f"Silent {self.version} warmup {time.perf_counter()-started:.2f}s", file=sys.stderr, flush=True)
        finally:
            self.stream = None

    def generate(self, all_ids, lengths, prompt, bert, limit, guard_gaps=False):
        params = dict(top_k=10, top_p=1., temperature=1., repetition_penalty=1.35, early_stop_num=limit)
        if self.graph is not None:
            from GPT_SoVITS.Accel.PyTorch.AR.structs import T2SRequest
            guard = RepetitionGuard(self.graph.decoder_model, self.device, guard_gaps)
            try:
                request = T2SRequest(x=[all_ids[0]], x_lens=lengths, prompts=prompt, bert_feature=[bert[0]],
                                     valid_length=1, max_decode_steps=limit + 1, return_partial=False,
                                     use_cuda_graph=True, **params)
                result = self.graph.generate(request)
                if result.exception is not None:
                    raise result.exception
                # The accelerated engine already removes the prompt and EOS.
                return result.result[0].long().reshape(1, 1, -1)
            except Exception as exc:
                print("Using standard GPT decoding:", type(exc).__name__, file=sys.stderr, flush=True)
                self.graph.shutdown()
                self.graph = None
                self.gpt.to(self.device)
            finally:
                guard.close()
        guard = RepetitionGuard(self.gpt, self.device, guard_gaps)
        try:
            prefix = prompt if prompt.size(1) else None
            sequence, _ = self.gpt.infer_panel(all_ids, lengths, prefix, bert, **params)
        finally:
            guard.close()
        return sequence[:, prompt.size(1):].unsqueeze(0)

    def conditioning(self, key):
        import soundfile as sf
        import torch
        from module.mel_processing import spectrogram_torch

        audio, sr = sf.read(DATA / "5-wav32k" / f"{key}.wav", dtype="float32")
        duration = self.prosody.lengths[self.prosody.keys[key]]
        if (sr != 32000 or sr != self.audio["sampling_rate"] or audio.ndim != 1
                or abs(len(audio) / sr - duration) > .01):
            raise ValueError("Unexpected reference waveform format")
        waveform = torch.from_numpy(audio).unsqueeze(0).to(self.device)
        spec = spectrogram_torch(waveform, self.audio["filter_length"], sr,
                                 self.audio["hop_length"], self.audio["win_length"],
                                 center=False).to(self.dtype)
        if self.version == "v2Pro":
            # Match the ERes2NetV2 speaker vector to this exact WAV.
            path = DATA / "7-sv_cn" / f"{key}.wav.pt"
            speaker = checked_load(path, self.speakers[key]).reshape(1, 20480)
            speaker = speaker.to(self.device, self.dtype)
            return spec, speaker, sr
        return spec, waveform, sr

    def render(self, key, prompt, ref_phones, tokens, phones):
        spec, waveform, sr = self.conditioning(key)
        if self.version == "v2Pro":
            return self.acoustic.decode(tokens, phones, spec, sv_emb=waveform)[0, 0], sr

        from module.mel_processing import mel_spectrogram_torch
        from module.models_v5 import synthesize_v5_mel
        mel = mel_spectrogram_torch(waveform, n_fft=1280, win_size=1280, hop_size=320,
                                    num_mels=100, sampling_rate=sr, fmin=0, fmax=None, center=False)
        features, style = self.acoustic.decode_encp(prompt.unsqueeze(0), ref_phones, spec)
        target, _ = self.acoustic.decode_encp(tokens, phones, spec, style)
        # Upstream uses [-12, 2] log mel normalization and chooses four DMD
        # steps for Turbo.
        predicted = synthesize_v5_mel(self.acoustic, features, target, ((mel + 12) / 7 - 1).to(self.dtype))
        return self.vocoder(((predicted + 1) * 7 - 12).to(self.dtype))[0, 0], 48000

    def synthesize(self, text, language, delivery=None, story_key=None):
        import numpy as np
        import torch
        from performance import apply_contour
        from gsv_guard import speech_floor
        dense_pauses = self.stream is not None and language == "ja" and text.replace("，","、").count("、") > 1
        if dense_pauses:
            from gsv_stream import natural_pauses
            text = natural_pauses(text)
        row, _, goal, curve = self.prosody.choose(text, language, delivery, story_key)
        key = row["key"]
        ref_ids, codes = self.refs[key]
        with torch.inference_mode():
            ids, bert = self.frontend.encode(text, language)
            all_ids = torch.tensor([ref_ids + ids], dtype=torch.long, device=self.device)
            prompt = torch.tensor([codes], dtype=torch.long, device=self.device)
            bert = torch.nn.functional.pad(bert, (len(ref_ids), 0)).unsqueeze(0)
            lengths = torch.tensor([all_ids.size(1)], device=self.device)
            limit = min(1200, max(100, 12 * len(text) + 60))
            seed = hashlib.sha256((language + text).encode()).digest()[:4]
            ref, target = all_ids.split([len(ref_ids), len(ids)], dim=1)
            if self.stream is not None:
                from gsv_stream import Cancelled, synthesize_stream
                try:
                    samples = synthesize_stream(
                        self, self.stream, RepetitionGuard, QUIET, all_ids, prompt, bert, target,
                        limit, int.from_bytes(seed, "big"), key, goal, curve, language, text, finish, dense_pauses)
                    return samples, self.rate, key
                except Cancelled:
                    raise
                except Exception as exc:
                    if self.stream.sent:
                        raise
                    self.stream.check()
                    print("Streaming fallback:", type(exc).__name__, file=sys.stderr, flush=True)
            minimum = speech_floor(language, len(ids), text) if self.version == "v2Pro" else 5
            for attempt in range(3):
                if self.stream is not None:
                    self.stream.check()
                torch.manual_seed(int.from_bytes(seed, "big") + attempt)
                if language == "zh" or attempt == 2:
                    # Mandarin S1 uses target phones alone to avoid carrying
                    # the Japanese accent into Chinese. S2 always keeps the
                    # full tuned decoder, reference and learned contour.
                    n = len(ref_ids)
                    tokens = self.generate(all_ids[:, n:], lengths - n, prompt[:, :0],
                                           bert[:, :, n:], limit, bool(attempt))
                else:
                    tokens = self.generate(all_ids, lengths, prompt, bert, limit, bool(attempt))
                units = tokens.flatten().tolist()
                if (minimum <= len(units) < limit and len(set(units).difference(QUIET)) >= min(9, len(ids))
                        and sum(x in QUIET for x in units) <= .55 * len(units)):
                    break
                print(f"Retrying GPT speech ({len(units)} frames)", file=sys.stderr, flush=True)
            else:
                raise ValueError("No valid speech within the duration limit")
            audio, sr = self.render(key, prompt, ref, tokens, target)
            y = audio.float().cpu().numpy()
        if not np.isfinite(y).all() or len(y) < .15 * sr:
            raise ValueError("Invalid decoder output")
        return finish(apply_contour(y, sr, goal, curve, language), sr, goal), sr, key


def finish(audio, sr, goal):
    """Keep leading consonants and match the gain convention of worker.py."""
    import numpy as np
    if len(audio) < sr * .15 or not np.isfinite(audio).all():
        raise ValueError("Invalid speech output")
    peak = np.max(np.abs(audio))
    if peak < .005:
        raise ValueError("Silent speech output")
    gain = .105 * 10 ** (.14 * float(goal[2]))
    audio *= min(.92 / peak, gain / max(np.sqrt(np.mean(audio**2)), .001))
    edges = np.flatnonzero(np.abs(audio) > .008)
    if edges.size:
        audio = audio[max(0, edges[0] - int(.055 * sr)):edges[-1] + int(.15 * sr)]
    fade = min(int(sr * .006), len(audio) // 2)
    audio[:fade] *= np.linspace(0, 1, fade)
    audio[-fade:] *= np.linspace(1, 0, fade)
    return audio


def main():
    # Native extensions and upstream progress bars also write to fd 1.
    replies = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf8", newline="\n")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    sys.stderr.reconfigure(encoding="utf8", errors="replace")
    started = time.perf_counter()
    progress = worker.loading(replies)
    try:
        configure()
        voice = Voice(progress)
        if os.getenv("CHAT_BAR_PREWARM") == "1":
            voice.warmup()
        print(f"Voice ready ({voice.checkpoint}, {time.perf_counter()-started:.2f}s)", flush=True)
        progress(100, "ready")
    except Exception as exc:
        # The controller may stop the worker as soon as 'failed' is read.
        traceback.print_exc()
        sys.stderr.flush()
        progress(0, "failed")
        error = f"{type(exc).__name__}: {str(exc)[:160]}"
        for _ in sys.stdin.buffer:
            print(json.dumps(dict(ok=False, error=error)), file=replies, flush=True)
        return
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line.decode("utf-8-sig"))
            if not isinstance(request, dict):
                raise ValueError("Expected a JSON object")
            result = voice.request(request, lambda part: print(json.dumps(part), file=replies, flush=True))
        except Exception as exc:
            result = dict(ok=False, error=f"{type(exc).__name__}: {str(exc)[:160]}")
        print(json.dumps(result, ensure_ascii=False), file=replies, flush=True)
    if voice.graph is not None:
        voice.graph.shutdown()


if __name__ == "__main__":
    main()
