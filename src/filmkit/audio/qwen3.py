"""The local Qwen3-TTS voice backend: drives `voice_worker.py` in the runtime's own venv over its JSON-lines protocol.

The worker starts lazily on the first request and stops on `close()` or at interpreter exit. Requests go one at a
time, each with a deadline of `timeout_s`; a worker that dies or hangs is killed and restarted once for that request,
and a second failure is fatal (with the tail of the worker's stderr). Lines on stdout that are not the reply being
waited for are skipped. A designed voice needs `instruct`; with a reference the clone model is used and `instruct` is
ignored (the Base model has no delivery control), and `effect_preset` is always ignored (raw audio; the render
normalises loudness)."""
from __future__ import annotations

import atexit
import itertools
import json
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from ..media import MediaError, probe_audio
from .backend import Synthesis, VoiceError
from .engines import QWEN3

_MAX_ATEMPO = 2.0  # atempo's per-filter limit
_FIT_SLACK_S = 0.02
_STDERR_TAIL_BYTES = 4096


def worker_path() -> Path:
    return Path(__file__).with_name("voice_worker.py")


def runtime_python(runtime: str | Path) -> Path:
    return Path(runtime).expanduser() / ".venv" / "bin" / "python"


def _ffmpeg_fit(src: Path, dst: Path, factor: float) -> None:
    """Speed `src` up by `factor` (pitch kept) into `dst`."""
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-filter:a", f"atempo={factor:.6f}", str(dst)]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except FileNotFoundError:
        raise VoiceError("ffmpeg not found on PATH — needed to fit a take to its length", fatal=True) from None
    except subprocess.CalledProcessError as e:
        raise VoiceError(f"couldn't fit the take to its length: ffmpeg failed: {e.stderr.strip()[-300:]}") from None


class Qwen3Backend:
    name = QWEN3

    def __init__(self, runtime: str | Path, timeout_s: float, *, argv: list[str] | None = None,
                 start_timeout_s: float = 60) -> None:
        self.runtime = runtime
        self.timeout_s = timeout_s
        # Caps the `ping` in check(): a worker that can't answer a ping in this long isn't usable.
        self.start_timeout_s = start_timeout_s
        self._argv_override = argv is not None
        self.argv = list(argv) if argv is not None else [str(runtime_python(runtime)), str(worker_path())]
        self._proc: subprocess.Popen | None = None
        self._lines: queue.Queue | None = None
        self._reader: threading.Thread | None = None
        self._stderr = None
        self._ids = itertools.count(1)
        self._takes = itertools.count(1)
        self._dir: Path | None = None
        self._at_exit = False

    # -- the protocol --------------------------------------------------------------------------------------------

    def check(self, engine: str) -> None:
        if not self._argv_override and not runtime_python(self.runtime).is_file():
            raise VoiceError(f"no voice runtime at {self.runtime} — run `acs setup voice`", fatal=True)
        try:
            self._request("ping", timeout_s=min(self.timeout_s, self.start_timeout_s))
        except VoiceError as e:
            raise VoiceError(e.message, fatal=True) from None

    def describe(self, description: str, engine: str | None = None) -> tuple[str, list[str]]:
        # Qwen3 reads plain language, so the whole description is the instruct.
        return description.strip(), []

    def synthesize(self, text: str, *, engine: str, seed: int | None, language: str | None,
                   effect_preset: str, instruct: str | None = None, ref_audio: Path | None = None,
                   ref_text: str | None = None, duration: float | None = None) -> Synthesis:
        if ref_audio is None and not (instruct and instruct.strip()):
            raise VoiceError("a designed voice needs a description", fatal=True)
        out = self._workdir() / f"take-{next(self._takes)}.wav"
        fields = {"text": text, "out": str(out), "language": language, "seed": seed}
        if ref_audio is None:
            reply = self._request("design", **fields, instruct=instruct)
        else:
            reply = self._request("clone", **fields, ref_audio=str(ref_audio), ref_text=ref_text)
        fitted = out.with_name(out.stem + "-fit.wav")
        try:
            seconds = float(reply["seconds"])
            if duration is not None and duration > 0 and seconds > duration + _FIT_SLACK_S:
                _ffmpeg_fit(out, fitted, min(seconds / duration, _MAX_ATEMPO))
                try:
                    seconds = probe_audio(fitted)
                except MediaError as e:
                    raise VoiceError(f"couldn't measure the fitted take: {e}") from None
                wav = fitted.read_bytes()
            else:
                wav = out.read_bytes()
        except (KeyError, TypeError, ValueError, OSError) as e:
            raise VoiceError(f"the voice runtime returned an unusable take: {type(e).__name__}: {e}") from None
        finally:
            out.unlink(missing_ok=True)
            fitted.unlink(missing_ok=True)
        return Synthesis(wav=wav, seed=reply.get("seed"), duration=seconds, dropped=False, dropped_text="")

    def transcribe(self, wav: Path, language: str | None = None) -> str:
        reply = self._request("transcribe", wav=str(wav), language=language)
        text = reply.get("text")
        if not isinstance(text, str):
            raise VoiceError("the voice runtime returned a transcript that isn't text")
        return text

    def close(self) -> None:
        self._stop(kill=False)
        if self._dir is not None:
            shutil.rmtree(self._dir, ignore_errors=True)
            self._dir = None
        if self._at_exit:
            atexit.unregister(self.close)
            self._at_exit = False

    # -- the worker ----------------------------------------------------------------------------------------------

    def _request(self, op: str, *, timeout_s: float | None = None, **fields) -> dict:
        req = {"id": next(self._ids), "op": op, **fields}
        line = json.dumps(req) + "\n"
        for _ in range(2):  # the first try, then one restart
            if self._proc is None:
                self._start()
            reply = self._exchange(line, req["id"], self.timeout_s if timeout_s is None else timeout_s)
            if reply is not None:
                break
            tail = self._stop(kill=True)
        else:
            raise VoiceError("the voice runtime stopped responding" + (f" ({tail})" if tail else ""), fatal=True)
        if not reply.get("ok"):
            raise VoiceError(str(reply.get("error") or f"the voice runtime's {op} failed"),
                             fatal=bool(reply.get("fatal")))
        return reply

    def _exchange(self, line: str, rid: int, timeout_s: float) -> dict | None:
        """The reply to request `rid`, or None when the worker died or missed the deadline."""
        assert self._proc is not None and self._lines is not None
        try:
            self._proc.stdin.write(line)
            self._proc.stdin.flush()
        except OSError:  # BrokenPipeError: the worker is gone
            return None
        deadline = time.monotonic() + timeout_s
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                got = self._lines.get(timeout=remaining)
            except queue.Empty:
                return None
            if got is None:  # EOF
                return None
            try:
                reply = json.loads(got)
            except ValueError:
                continue
            if isinstance(reply, dict) and reply.get("id") == rid:
                return reply

    def _start(self) -> None:
        self._stderr = tempfile.TemporaryFile()
        try:
            self._proc = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=self._stderr, text=True, encoding="utf-8", errors="replace",
                                          bufsize=1)
        except OSError as e:
            self._stderr.close()
            self._stderr = None
            raise VoiceError(f"couldn't start the voice runtime ({self.argv[0]}): {e}", fatal=True) from None
        self._lines = queue.Queue()
        self._reader = threading.Thread(target=self._read, args=(self._proc.stdout, self._lines),
                                        name="qwen3-voice-reader", daemon=True)
        self._reader.start()
        if not self._at_exit:
            atexit.register(self.close)
            self._at_exit = True

    @staticmethod
    def _read(stdout, lines: queue.Queue) -> None:
        try:
            for line in stdout:
                lines.put(line)
        except (OSError, ValueError):
            pass
        finally:
            lines.put(None)

    def _stop(self, *, kill: bool) -> str:
        """Stop the worker (politely by closing stdin unless `kill`) and return the tail of its stderr."""
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
            if kill:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            if self._reader is not None:
                self._reader.join(timeout=5)
            proc.stdout.close()
        self._reader, self._lines = None, None
        tail = ""
        if self._stderr is not None:
            tail = self._stderr_tail()
            self._stderr.close()
            self._stderr = None
        return tail

    def _stderr_tail(self) -> str:
        f = self._stderr
        f.seek(0, 2)
        f.seek(max(0, f.tell() - _STDERR_TAIL_BYTES))
        lines = [ln.strip() for ln in f.read().decode("utf-8", "replace").splitlines() if ln.strip()]
        return " | ".join(lines[-3:])

    def _workdir(self) -> Path:
        if self._dir is None:
            self._dir = Path(tempfile.mkdtemp(prefix="qwen3-voice-"))
        return self._dir
