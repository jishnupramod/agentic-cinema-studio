"""The voice runtime's worker: Qwen3-TTS (voice design and cloning) and Whisper (the take check) on Apple Silicon.

Runs inside the runtime's own venv (`<runtime>/.venv/bin/python voice_worker.py`), never in the project venv, so it
imports nothing from filmkit; mlx, numpy and soundfile are imported only where used. Protocol: one JSON request per
line on stdin, one JSON reply per line on the original stdout. Everything the libraries print is sent to stderr so
the reply channel stays clean. `--download` fetches the three models into the Hugging Face cache and exits."""
from __future__ import annotations

import json
import os
import random
import sys

DESIGN_REPO = "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-bf16"
BASE_REPO = "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16"
WHISPER_REPO = "mlx-community/whisper-large-v3-mlx"
LANGS = {"en": "english", "zh": "chinese", "ja": "japanese", "ko": "korean", "de": "german", "fr": "french",
         "ru": "russian", "pt": "portuguese", "es": "spanish", "it": "italian"}


class Fatal(Exception):
    """Retrying cannot help (a model failed to load, a language Qwen3 does not speak)."""


class BadRequest(Exception):
    pass


def qwen_language(code: str | None) -> str:
    if code is None or code.strip().lower() in ("", "auto"):
        return "auto"
    base = code.strip().lower().replace("_", "-").split("-")[0]
    if base in LANGS:
        return LANGS[base]
    raise Fatal(f"Qwen3-TTS doesn't speak '{code}' — it speaks {', '.join(LANGS)}; for other languages use a "
                "VoiceStudio engine, e.g. voicestudio:omnivoice (non-commercial)")


def whisper_language(code: str | None) -> str | None:
    """The bare code Whisper wants ("en-US" -> "en"), or None to let it detect the language."""
    if code is None or code.strip().lower() in ("", "auto"):
        return None
    return code.strip().lower().replace("_", "-").split("-")[0]


def _str(req: dict, key: str) -> str:
    v = req.get(key)
    if not isinstance(v, str) or not v:
        raise BadRequest(f"'{key}' must be a non-empty string")
    return v


def handle(req: dict, models) -> dict:
    rid = req.get("id")
    part = None
    try:
        op = req.get("op")
        if op == "ping":
            return {"id": rid, "ok": True, "versions": models.versions()}
        if op in ("design", "clone"):
            text, out = _str(req, "text"), _str(req, "out")
            language = qwen_language(req.get("language"))
            seed = req.get("seed")
            seed = random.getrandbits(32) if seed is None else int(seed)
            part = out + ".part"
            if op == "design":
                seconds = models.design(text, _str(req, "instruct"), language, seed, part)
            else:
                seconds = models.clone(text, _str(req, "ref_audio"), req.get("ref_text") or None, language, seed,
                                       part)
            os.replace(part, out)
            return {"id": rid, "ok": True, "out": out, "seconds": round(float(seconds), 3), "seed": seed}
        if op == "transcribe":
            return {"id": rid, "ok": True, "text": models.transcribe(_str(req, "wav"), req.get("language"))}
        raise BadRequest(f"unknown op {op!r}")
    except Fatal as e:
        return {"id": rid, "ok": False, "error": str(e), "fatal": True}
    except BadRequest as e:
        return {"id": rid, "ok": False, "error": str(e), "fatal": False}
    except Exception as e:  # a failed take is a reply, never a dead worker
        return {"id": rid, "ok": False, "error": f"{type(e).__name__}: {e}", "fatal": False}
    finally:
        if part and os.path.exists(part):
            os.remove(part)


def serve(stdin, reply, models) -> None:
    for line in stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            if not isinstance(req, dict):
                raise ValueError
        except ValueError:
            out = {"id": None, "ok": False, "error": "request is not a JSON object", "fatal": False}
        else:
            out = handle(req, models)
        reply.write(json.dumps(out) + "\n")
        reply.flush()


class Models:
    """The real models, loaded on first use. The two TTS models (≈ 3.4 GB each) are never held at once."""

    def __init__(self) -> None:
        self._repo: str | None = None
        self._tts = None
        self._whisper_ready = False

    def versions(self) -> dict:
        from importlib.metadata import version
        return {p: version(p) for p in ("mlx-audio", "mlx-whisper", "mlx", "soundfile")}

    def _model(self, repo: str):
        if self._repo != repo:
            self._tts, self._repo = None, None
            import gc
            gc.collect()
            try:
                import mlx.core as mx
                mx.clear_cache()
                from mlx_audio.tts.utils import load_model
                self._tts = load_model(repo)
            except Exception as e:
                raise Fatal(f"couldn't load {repo}: {type(e).__name__}: {e}") from e
            self._repo = repo
        return self._tts

    @staticmethod
    def _save(model, results, out: str) -> float:
        import numpy as np
        import soundfile as sf
        audio = np.concatenate([np.array(r.audio) for r in results])
        rate = int(getattr(model, "sample_rate", 24000))
        sf.write(out, audio, rate, subtype="PCM_16", format="WAV")
        return len(audio) / rate

    def design(self, text, instruct, language, seed, out) -> float:
        import mlx.core as mx
        model = self._model(DESIGN_REPO)
        mx.random.seed(seed)
        return self._save(model, list(model.generate_voice_design(text=text, language=language, instruct=instruct)),
                          out)

    def clone(self, text, ref_audio, ref_text, language, seed, out) -> float:
        import mlx.core as mx
        model = self._model(BASE_REPO)
        mx.random.seed(seed)
        return self._save(model, list(model.generate(text=text, ref_audio=ref_audio, ref_text=ref_text,
                                                     lang_code=language)), out)

    def transcribe(self, wav, language) -> str:
        import mlx_whisper
        lang = whisper_language(language)
        kw = {} if lang is None else {"language": lang}
        return mlx_whisper.transcribe(wav, path_or_hf_repo=WHISPER_REPO, **kw)["text"].strip()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--download" in argv:
        from huggingface_hub import snapshot_download
        for repo in (DESIGN_REPO, BASE_REPO, WHISPER_REPO):
            print(f"downloading {repo}", file=sys.stderr, flush=True)
            snapshot_download(repo)
        return 0
    reply = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)                       # libraries that print now print to stderr
    sys.stdout = sys.stderr
    serve(sys.stdin, reply, Models())
    return 0


if __name__ == "__main__":
    sys.exit(main())
