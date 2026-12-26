"""Local, persistent speech service. Input and output are one UTF-8 JSON object per line."""
import hashlib
import json
import os
import sys
import time
import traceback

if __package__:
    from .runtime_base import ROOT, RUNTIME, LANGUAGES, configure, loading, Voice as BaseVoice
else:
    from runtime_base import ROOT, RUNTIME, LANGUAGES, configure, loading, Voice as BaseVoice

LARGE = os.environ.get("CHAT_BAR_TTS_SIZE") == "1.7B"
MODEL = RUNTIME / ("Qwen3-TTS-12Hz-1.7B-Base" if LARGE else "Qwen3-TTS-12Hz-0.6B-Base")
PROFILE = RUNTIME / ("fanxuner17.safetensors" if LARGE else "fanxuner06.safetensors")
FINETUNE = RUNTIME / ("finetune17" if LARGE else "finetune")
CHECKPOINT = "fanxuner17-709" if LARGE else "fanxuner-709"


def load_finetune(talker):
    """Install the learned BF16 matrices before warmup captures the CUDA graphs."""
    if os.environ.get("CHAT_BAR_TTS_BASELINE") == "1":
        return "base"
    import torch
    from safetensors import safe_open
    folder = FINETUNE
    base_digest = ("38fc7fc51c5e776e840414b6fd443962e9411b9654888fd7913e4da643cb857c" if LARGE else
                   "180b3b10eb1c9f1b4db7806d5475bae3071c0243c299d49926bab1da3b6946f6")
    report = json.loads((folder / "report.json").read_text("utf8"))
    ckpt = folder / "fanxuner-709.safetensors"
    with ckpt.open("rb") as fh:
        signature = hashlib.file_digest(fh, "sha256").hexdigest()
    if report["model"] != MODEL.name or signature != report["checkpoint_sha256"]:
        raise ValueError("Wrong or damaged Fanxuner model checkpoint")
    keys = {f"model.layers.{i}.{layer}.weight" for i in range(24, 28)
            for layer in ("self_attn.o_proj", "mlp.down_proj")}
    keys.add("codec_head.weight")
    params = dict(talker.named_parameters())
    with torch.no_grad(), safe_open(ckpt, framework="pt", device="cpu") as f:
        if (f.metadata().get("clips") != "709" or set(f.keys()) != keys or
            f.metadata().get("base_sha256") != base_digest):
            raise ValueError("Unexpected Fanxuner model version")
        for name in keys:
            weight = f.get_tensor(name)
            if weight.shape != params[name].shape or weight.dtype != params[name].dtype:
                raise ValueError(f"Incompatible weight {name}")
            params[name].copy_(weight)
    print("Loaded fine-tuned Fanxuner weights:", signature, file=sys.stderr, flush=True)
    return CHECKPOINT


class Voice(BaseVoice):
    def __init__(self, progress=lambda *args: None):
        progress(6, "runtime")
        from safetensors import safe_open
        import torch
        progress(18, "engine")
        from faster_qwen3_tts import FasterQwen3TTS
        from performance import Performance
        progress(32, "assets")
        torch.set_num_threads(4)
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA unavailable")
        if not PROFILE.is_file():
            raise FileNotFoundError("Missing local voice profile, run voice/prepare.py")
        if not (MODEL / "model.safetensors").is_file():
            raise FileNotFoundError("Missing local model, run voice/fetch_model.py")
        with safe_open(PROFILE, framework="pt", device="cpu") as f:
            if f.metadata()["model"] != MODEL.name:
                raise ValueError("Voice profile and model differ")
            self.speaker = f.get_tensor("voice").to("cuda:0")
        self.prosody = Performance()
        with safe_open(RUNTIME / (MODEL.name+"-speakers.safetensors"),framework="pt",device="cpu") as f:
            if f.metadata()["catalog_sha256"] != self.prosody.signature:
                raise ValueError("Speaker features and reference catalog differ")
            self.embeddings = {k:f.get_tensor(k) for k in f.keys()}
        self.anchor = .6*self.speaker + .4*self.embeddings["centroid"].to("cuda:0")
        progress(42, "model")
        self.model = FasterQwen3TTS.from_pretrained(
            str(MODEL), device="cuda:0", dtype=torch.bfloat16, attn_implementation="sdpa",
            local_files_only=True, max_seq_len=640)
        progress(68, "tuned")
        self.checkpoint = load_finetune(self.model.model.model.talker)
        # All voices have already been encoded. The encoder isn't used again.
        self.model.model.model.speaker_encoder = None
        self.model.speech_tokenizer.model.encoder = None
        progress(78, "warmup")
        self.model.warmup()
        if os.getenv("CHAT_BAR_PREWARM") == "1":
            self.warmup(progress)
        torch.cuda.empty_cache()
        print("Model and CUDA graphs in use (MiB):", int(torch.cuda.memory_allocated()/2**20), flush=True)

    def warmup(self, progress):
        from gsv_stream import Stream
        # Exercise both Mandarin x-vector and Japanese ICL, including the codec
        # and contour path. Never write the warm-up audio to IPC or disk.
        for percent, language, text in ((82, "zh", "好呀，干杯。"), (92, "ja", "乾杯しよっか？")):
            progress(percent, "languages" if language == "zh" else "warmup")
            out = Stream({}, lambda _: None, self.checkpoint, rate=24000)
            self.synthesize(text, language, out=out)
            if not out.sent:
                raise RuntimeError("No audio from streaming warmup")

    def synthesize(self, text, language, delivery=None, story_key=None, use_codes=None, out=None):
        import numpy as np
        import torch
        from performance import apply_contour
        from qwen_tts.inference.qwen3_tts_model import VoiceClonePromptItem
        row,codes,goal,curve = self.prosody.choose(text,language,delivery,story_key)
        # Japanese phonetic tokens can leak into Mandarin. Both languages use
        # the original performance embedding, Mandarin omits the Japanese words.
        if use_codes is None:
            use_codes = language == "ja"
        reference = self.embeddings[row["key"]].to("cuda:0")
        spk = .55*reference + .45*self.anchor
        prompt = VoiceClonePromptItem(
            ref_code=codes.to(device="cuda:0",dtype=torch.long) if use_codes else None,
            ref_spk_embedding=spk, x_vector_only_mode=not use_codes,
            icl_mode=use_codes, ref_text=row["text"] if use_codes else "")
        seed = int(hashlib.sha256((language+text).encode()).hexdigest()[:8], 16)
        torch.manual_seed(seed)
        max_tokens = min(400, max(64, 7*len(text)+32))
        args = dict(
            text=text, language=LANGUAGES[language], voice_clone_prompt=[prompt],
            non_streaming_mode=not LARGE, temperature=.8 if LARGE else .72, top_k=40,
            repetition_penalty=1.05, max_new_tokens=max_tokens)
        if out is not None:
            from gsv_stream import Cancelled
            from qwen_stream import synthesize_stream
            try:
                samples = synthesize_stream(self.model, out, args, goal, curve, language)
                return samples, 24000, row["key"]
            except Cancelled:
                raise
            except Exception as exc:
                # A started prefix must never be replayed as a complete WAV.
                if out.sent:
                    raise
                out.check()
                print("Qwen streaming fallback:", type(exc).__name__, file=sys.stderr, flush=True)
                torch.manual_seed(seed)
        data, rate = self.model.generate_voice_clone(**args)
        samples = np.asarray(data[0], dtype=np.float32).reshape(-1)
        if len(samples) < rate*.15 or not np.isfinite(samples).all():
            raise ValueError("Invalid speech waveform")
        if len(samples) >= (max_tokens-1)*1920:
            raise ValueError("Speech hit its length limit")
        samples = apply_contour(samples,rate,goal,curve,language)
        peak = np.abs(samples).max()
        if peak < .005 or not np.isfinite(peak):
            raise ValueError("Silent speech waveform")
        gain = .105 * 10**(.14*float(goal[2]))
        samples *= min(.92 / peak, gain / max(np.sqrt(np.mean(samples**2)), .001))
        edges = np.flatnonzero(np.abs(samples) > .008)
        if edges.size:
            samples = samples[max(0, edges[0]-int(.055*rate)):edges[-1]+int(.15*rate)]
        fade = min(int(rate * .006), len(samples)//2)
        samples[:fade] *= np.linspace(0, 1, fade)
        samples[-fade:] *= np.linspace(1, 0, fade)
        return samples, int(rate), row["key"]

    def request(self, req, emit=None):
        if req.get("stream") is not True or emit is None:
            return self._request(req)
        from gsv_stream import Stream, Cancelled
        out = Stream(req, emit, self.checkpoint, rate=24000)
        try:
            out.check()
            result = self._request(req, out)
            out.check()
            if out.segments:
                result["segments"] = out.segments
            return result
        except Cancelled:
            return dict(ok=False, cancelled=True)


def main():
    # A separate descriptor keeps third-party print statements off the IPC channel.
    replies = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf8", newline="\n")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    sys.stderr.reconfigure(encoding="utf8", errors="replace")
    started = time.perf_counter()
    progress = loading(replies)
    try:
        configure()
        voice = Voice(progress)
        print(f"Voice ready ({MODEL.name}, {time.perf_counter()-started:.2f}s)", flush=True)
        progress(100, "ready")
    except Exception as exc:
        progress(0, "failed")
        traceback.print_exc()
        error = type(exc).__name__ + ": " + str(exc)[:160]
        for _ in sys.stdin.buffer:
            print(json.dumps({"ok":False, "error":error}), file=replies, flush=True)
        return
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line.decode("utf-8-sig"))
            if not isinstance(request, dict):
                raise ValueError("Expected a JSON object")
            response = voice.request(request, lambda part: print(json.dumps(part), file=replies, flush=True))
        except Exception as exc:
            response = dict(ok=False, error=f"{type(exc).__name__}: {str(exc)[:160]}")
        print(json.dumps(response, ensure_ascii=False), file=replies, flush=True)


if __name__ == "__main__":
    main()
