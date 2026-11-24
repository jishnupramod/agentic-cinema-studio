from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yaml

from .backends import Backend, BackendError, ImageJob, VideoJob, snap_frames


class BenchConfigError(Exception):
    pass


@dataclass
class BenchResult:
    name: str
    kind: str
    template: str
    width: int
    height: int
    frames: int | None
    ok: bool
    seconds: float
    peak_mem_gb: float | None
    output: str | None
    error: str | None


def validate_config(cfg) -> list[str]:
    """Validate benchmark config structure.

    Returns list of human-readable problems (empty list means valid).
    """
    if not isinstance(cfg, dict):
        kind = "an empty file" if cfg is None else f"a {type(cfg).__name__}"
        return [f"bench config must be a YAML mapping, got {kind}"]

    problems = []

    # Check top-level keys
    if "prompt" not in cfg or not isinstance(cfg.get("prompt"), str):
        problems.append("missing key 'prompt' (must be a string)")

    if "configs" not in cfg or not isinstance(cfg.get("configs"), list) or len(cfg.get("configs", [])) == 0:
        problems.append("missing key 'configs' (must be a non-empty list)")

    # Check if any video config exists
    has_video = any(c.get("kind") == "video" for c in cfg.get("configs", []) if isinstance(c, dict))
    if has_video and "motion" not in cfg:
        problems.append("missing key 'motion' (required because at least one config has kind 'video')")

    # Check individual configs
    seen_names = set()
    for i, c in enumerate(cfg.get("configs", [])):
        if not isinstance(c, dict):
            continue

        # Get config identifier for error messages
        config_id = c.get("name") if "name" in c else f"#{i + 1}"

        # Check required fields
        for key in ["name", "kind", "template", "width", "height"]:
            if key not in c:
                problems.append(f"config {config_id}: missing key '{key}'")

        # Check kind is valid
        if "kind" in c and c["kind"] not in ("image", "video"):
            problems.append(f"config {config_id}: kind must be 'image' or 'video', got '{c['kind']}'")

        # Check video-specific fields (must be present and not None)
        if c.get("kind") == "video":
            for key in ["seconds", "fps"]:
                if key not in c or c[key] is None:
                    problems.append(f"config {config_id}: missing key '{key}'")

        # Check for duplicate names
        if "name" in c:
            if c["name"] in seen_names:
                problems.append(f"duplicate config name '{c['name']}'")
            seen_names.add(c["name"])

    return problems


class _PeakSampler:
    def __init__(self, probe: Callable[[], float | None] | None, interval: float = 2.0):
        self.probe, self.interval, self.peak = probe, interval, None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _sample(self):
        try:
            v = self.probe()
        except Exception:
            return
        if v is not None and (self.peak is None or v > self.peak):
            self.peak = v

    def _loop(self):
        while not self._stop.wait(self.interval):
            self._sample()

    def __enter__(self):
        if self.probe:
            self._sample()
            self._thread.start()
        return self

    def __exit__(self, *exc):
        if self.probe:
            self._stop.set()
            self._thread.join()
            self._sample()


def run_bench(config_path: Path, backend: Backend, mem_probe=None, log=print, cfg: dict | None = None,
              report_path: Path | None = None, ceiling_minutes: float = 30) -> list[BenchResult]:
    """Run every config in the bench config, in order.

    `cfg`: pass the already-parsed config to avoid re-reading/re-parsing the file (the CLI does
    this, since it must validate before building a backend). Defaults to parsing config_path
    itself, for callers (tests) that only have a path.

    `report_path`: when given, (re)writes the report after EACH config finishes, not only once
    at the end, so a report interrupted partway through (Ctrl-C, a crash) still keeps the
    timings of every config that completed.
    """
    config_path = Path(config_path)
    base = config_path.parent
    if cfg is None:
        cfg = yaml.safe_load(config_path.read_text())
    problems = validate_config(cfg)
    if problems:
        raise BenchConfigError("\n".join(problems))
    refs = [base / r for r in cfg.get("refs", [])]
    outputs: dict[str, Path | None] = {}
    results: list[BenchResult] = []
    for c in cfg["configs"]:
        name, kind, template = c["name"], c["kind"], c["template"]
        out_dir = base / "out" / name
        frames, error, files = None, None, []
        log(f"[bench] {name} …")
        t0 = time.monotonic()
        with _PeakSampler(mem_probe) as sampler:
            try:
                info = backend.template_info(template)
                if kind == "image":
                    files = backend.generate_image(ImageJob(
                        cfg["prompt"], cfg.get("negative", ""), 42, c["width"], c["height"],
                        refs[:info.max_refs], template, out_dir, name))
                else:
                    start = c.get("start_image")
                    if start in outputs:
                        if outputs[start] is None:
                            raise BackendError(f"start image config '{start}' failed")
                        start_path = outputs[start]
                    else:
                        start_path = base / start if start else None
                    frames = snap_frames(round(c["seconds"] * c["fps"]), info)
                    files = backend.generate_video(VideoJob(
                        cfg["motion"], cfg.get("negative", ""), 42, c["width"], c["height"], frames,
                        c["fps"], start_path, template, out_dir, name))
            except Exception as e:   # a benchmark must survive any single config blowing up
                error = f"{e.__class__.__name__}: {e}"
        seconds = round(time.monotonic() - t0, 1)
        outputs[name] = files[0] if files and not error else None
        results.append(BenchResult(name, kind, template, c["width"], c["height"], frames, error is None,
                                   seconds, sampler.peak,
                                   str(files[0].relative_to(base)) if files and not error else None, error))
        log(f"[bench] {name}: {'ok' if error is None else 'FAILED'} in {seconds}s")
        if report_path is not None:
            write_report(results, report_path, ceiling_minutes)
    return results


def _fmt_time(seconds: float) -> str:
    return f"{seconds:.0f} s" if seconds < 120 else f"{seconds / 60:.1f} min"


def write_report(results: list[BenchResult], path: Path, ceiling_minutes: float) -> None:
    lines = ["# Film benchmark", "",
             "| config | kind | template | size | frames | result | time | peak memory | output |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        mem = f"{r.peak_mem_gb:.1f} GB" if r.peak_mem_gb is not None else "n/a"
        lines.append(f"| {r.name} | {r.kind} | {r.template} | {r.width}x{r.height} | {r.frames or '-'} | "
                     f"{'ok' if r.ok else 'FAILED: ' + (r.error or '')} | {_fmt_time(r.seconds)} | {mem} | "
                     f"{r.output or '-'} |")
    lines += ["", "## Verdict", ""]
    video_configs = [r for r in results if r.kind == "video"]
    videos = sorted((r for r in video_configs if r.ok), key=lambda r: r.seconds)
    if video_configs and not videos:
        lines.append("No local video configuration succeeded. Pull the rented-GPU backend forward.")
    elif videos:
        best = videos[0]
        lines.append(f"Fastest usable video config: **{best.name}** at {_fmt_time(best.seconds)} per clip "
                     "(judge the output quality by eye before adopting it).")
        for r in videos:
            if r.seconds > ceiling_minutes * 60:
                lines.append(f"- {r.name} exceeds the {ceiling_minutes:g}-minute ceiling ({_fmt_time(r.seconds)}).")
        if best.seconds > ceiling_minutes * 60:
            lines.append("Every local video config is over the ceiling. Pull the rented-GPU backend forward; "
                         "keep local generation for keyframes and drafts.")
    images = sorted((r for r in results if r.kind == "image" and r.ok), key=lambda r: r.seconds)
    if images:
        lines.append(f"Fastest keyframe config: **{images[0].name}** at {_fmt_time(images[0].seconds)}.")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(lines) + "\n")
