"""Beat images: prompt, draw with the cast sheets as references, check, retake within a budget, pick.
Library only -- raises and returns; the CLI prints."""

from __future__ import annotations

import hashlib
import json
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from filmkit.backends import Backend, BackendError, ImageJob
from filmkit.backends.comfy import ComfyBackend
from filmkit.comfy.client import ComfyError

from .brain.image_check import ImageChecker
from .cast import cast_problems, sheet_ready
from .models import Beat, CastEntry, ImageTake, Story
from .project import StoryError, StoryProject, now, sha256_file

UNREACHABLE = "ComfyUI is not reachable"
MIN_COMFYUI = (0, 6, 0)


def cast_refs(project: StoryProject, beat: Beat) -> list[tuple[CastEntry, Path]]:
    cast = project.cast()
    out: list[tuple[CastEntry, Path]] = []
    for cid in beat.cast:
        entry = cast.get(cid)
        if entry is None or entry.kind == "voice" or sheet_ready(project, cid) is not None:
            continue
        out.append((entry, project.sheet_path(cid)))
    return out


def _sentence(text: str) -> str:
    """`text` stripped and ending in sentence punctuation, so the next sentence doesn't run into it."""
    text = text.strip()
    return text if not text or text[-1] in ".!?…" else text + "."


def base_prompt(story: Story, beat: Beat, cast: dict[str, CastEntry]) -> str:
    style = story.style.strip().rstrip(".").strip()
    text = f"{style}. {_sentence(beat.picture)}" if style else _sentence(beat.picture)
    i = 0
    for cid in beat.cast:
        entry = cast.get(cid)
        if entry is None or entry.kind not in ("character", "place"):
            continue
        i += 1
        if entry.kind == "character":
            text += f" {entry.name} appears as in reference image {i}."
        else:
            text += f" The setting is {entry.name}, as in reference image {i}."
    return text


def inputs_hash(story: Story, beat: Beat, prompt: str, refs: list[Path]) -> str:
    payload = {"prompt": prompt, "negative": story.negative, "template": story.images.template,
               "size": list(story.draw_size()), "refs": [sha256_file(p) for p in refs]}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def image_inputs(project: StoryProject, beat: Beat) -> tuple[list[tuple[CastEntry, Path]], str, str]:
    """(cast sheet refs, base prompt, current inputs hash) for a beat."""
    sheets = cast_refs(project, beat)
    base = base_prompt(project.story, beat, project.cast())
    return sheets, base, inputs_hash(project.story, beat, base, [p for _, p in sheets])


def current_image_hash(project: StoryProject, beat: Beat) -> str:
    return image_inputs(project, beat)[2]


def fresh_takes(project: StoryProject, beat: Beat, h: str) -> list[ImageTake]:
    return [t for t in project.records(project.beat_images_dir(beat.id), ImageTake)
            if t.inputs_hash == h and t.outcome == "ok"]


def best_take(takes: list[ImageTake]) -> ImageTake | None:
    for verdict in ("pass", "unchecked"):
        for t in takes:
            if t.verdict == verdict:
                return t
    if not takes:
        return None
    return min(takes, key=lambda t: (t.blockers, t.minors, t.take_id))


def _version(text: str) -> tuple[int, ...] | None:
    try:
        return tuple(int(x) for x in text.strip().split("."))
    except ValueError:
        return None


def backend_problems(backend: Backend, story: Story) -> list[str]:
    """Problems with the image backend itself (template, reachability, ComfyUI version); no cast checks."""
    out = [p.message for p in backend.check([story.images.template])]
    if isinstance(backend, ComfyBackend):
        try:
            stats = backend.client.system_stats()
        except ComfyError as e:
            if str(e) not in out:   # the backend's own check already said ComfyUI is down
                out.append(str(e))
        else:
            v = _version(str((stats.get("system") or {}).get("comfyui_version") or ""))
            if v is not None and v < MIN_COMFYUI:
                out.append(f"ComfyUI {'.'.join(map(str, v))} is too old — stories need ComfyUI 0.6.0 or newer")
    return out


def image_problems(project: StoryProject, backend: Backend, story: Story) -> list[str]:
    out = backend_problems(backend, story)
    board = project.storyboard()
    if board is None:
        raise StoryError("no storyboard — run acs story board")
    out += cast_problems(project, board, sheets=True, voices=False)
    return out


@dataclass
class BeatOutcome:
    beat_id: str
    picked: str | None
    flag: Literal["ok", "needs_you", "failed", "skipped"]
    takes_made: int
    note: str = ""


def _beat(project: StoryProject, beat_id: str) -> Beat:
    board = project.storyboard()
    beat = next((b for b in board.beats if b.id == beat_id), None) if board else None
    if beat is None:
        raise StoryError(f"no beat '{beat_id}'")
    if beat.kind != "image":
        raise StoryError(f"beat '{beat_id}' is a card; it has no image")
    return beat


def _set_pick(project: StoryProject, beat_id: str, take_id: str) -> None:
    def fn(b: Beat) -> None:
        b.image = take_id
    project.update_beat(beat_id, fn)


def _problem_note(take: ImageTake) -> str:
    return "; ".join(p.what for p in take.problems if p.severity == "blocker") or take.rationale


def draw_beat(project: StoryProject, backend: Backend, checker: ImageChecker | None, beat_id: str, *,
              budget: int | None = None, force_new: bool = False) -> BeatOutcome:
    story = project.story
    beat = _beat(project, beat_id)
    budget = budget if budget is not None else story.images.takes_per_beat
    sheets, base, h = image_inputs(project, beat)
    ref_paths = [p for _, p in sheets]
    out_dir = project.beat_images_dir(beat.id)
    size = story.draw_size()

    good = ("pass",) if checker is not None else ("pass", "unchecked")
    fresh_ok = fresh_takes(project, beat, h)
    if not force_new:
        picked = next((t for t in fresh_ok if t.take_id == beat.image), None)
        if picked is not None:
            return BeatOutcome(beat.id, picked.take_id, "skipped", 0)
        passing = next((t for t in fresh_ok if t.verdict in good), None)
        if passing is not None:
            if beat.image != passing.take_id:
                _set_pick(project, beat.id, passing.take_id)
            return BeatOutcome(beat.id, passing.take_id, "ok", 0)

    made = 0
    prompt = base
    revision_of: str | None = None
    rationale = ""
    last_new: ImageTake | None = None
    # Budget: a run makes at most `budget` attempts (ok or failed); across runs only fresh ok takes
    # count, so generations that failed never use the budget up for good.
    while True:
        if made >= (1 if force_new else budget):
            break
        if not force_new and len(fresh_takes(project, beat, h)) >= budget:
            break
        take_id = project.next_id(out_dir, "i")
        seed = random.getrandbits(32)
        job = ImageJob(prompt=prompt, negative=story.negative, seed=seed, width=size[0], height=size[1],
                       refs=list(ref_paths), template=story.images.template, out_dir=out_dir, stem=take_id)
        fields = dict(take_id=take_id, beat=beat.id, prompt=prompt, negative=story.negative, seed=seed,
                      template=story.images.template, width=size[0], height=size[1],
                      refs=[str(p.relative_to(project.root)) for p in ref_paths], inputs_hash=h,
                      revision_of=revision_of, rationale=rationale)
        t0 = time.monotonic()
        try:
            paths = backend.generate_image(job)
            if not paths:
                raise BackendError("the image backend returned no file")
        except BackendError as e:
            if str(e).startswith(UNREACHABLE):
                raise
            take = ImageTake(outcome="failed", error=str(e), file=None, verdict="unchecked",
                             elapsed_s=round(time.monotonic() - t0, 2), created=now(), **fields)
            project.write_record(out_dir, take, take_id)
            made += 1
            continue
        elapsed = round(time.monotonic() - t0, 2)
        image = Path(paths[0])
        if checker is None:
            take = ImageTake(outcome="ok", file=image.name, verdict="unchecked", elapsed_s=elapsed,
                             created=now(), **fields)
        else:
            try:
                v = checker.check(story, beat, image, sheets, prompt)
            except Exception:
                project.write_record(out_dir, ImageTake(outcome="ok", file=image.name, verdict="unchecked",
                                                        elapsed_s=elapsed, created=now(), **fields), take_id)
                raise
            fields["rationale"] = v.rationale
            take = ImageTake(outcome="ok", file=image.name, verdict=v.verdict, problems=list(v.problems),
                             move_fix=v.move_fix, elapsed_s=elapsed, created=now(), **fields)
        project.write_record(out_dir, take, take_id)
        made += 1
        last_new = take
        if take.verdict != "fail":
            break
        if checker is not None and v.prompt_rewrite.strip():
            prompt, revision_of, rationale = v.prompt_rewrite, take_id, v.rationale
        else:
            prompt, revision_of, rationale = base, None, ""

    if force_new:
        current = beat.image
        if last_new is None:
            return BeatOutcome(beat.id, current, "failed", made, "the image backend failed")
        if last_new.verdict != "fail":
            _set_pick(project, beat.id, last_new.take_id)
            return BeatOutcome(beat.id, last_new.take_id, "ok", made)
        return BeatOutcome(beat.id, current, "needs_you", made, _problem_note(last_new))

    best = best_take(fresh_takes(project, beat, h))
    if best is None:
        return BeatOutcome(beat.id, beat.image, "failed", made, "every generation failed")
    if beat.image != best.take_id:
        _set_pick(project, beat.id, best.take_id)
    if best.verdict in ("pass", "unchecked"):
        return BeatOutcome(beat.id, best.take_id, "ok", made)
    return BeatOutcome(beat.id, best.take_id, "needs_you", made, _problem_note(best))


def run_images(project: StoryProject, backend: Backend, checker: ImageChecker | None,
               beat_ids: list[str] | None = None) -> list[BeatOutcome]:
    board = project.storyboard()
    if board is None:
        raise StoryError("no storyboard — run acs story board")
    known = {b.id: b for b in board.beats}
    if beat_ids:
        for bid in beat_ids:
            if bid not in known:
                raise StoryError(f"no beat '{bid}'")
            if known[bid].kind != "image":
                raise StoryError(f"beat '{bid}' is a card; it has no image")
        ids = list(beat_ids)
    else:
        ids = [b.id for b in board.beats if b.kind == "image"]
    return [draw_beat(project, backend, checker, bid) for bid in ids]


def pick_image(project: StoryProject, beat_id: str, take_id: str) -> None:
    _beat(project, beat_id)
    take = next((t for t in project.records(project.beat_images_dir(beat_id), ImageTake)
                 if t.take_id == take_id), None)
    if take is None:
        raise StoryError(f"beat '{beat_id}' has no image take '{take_id}'")
    if take.outcome != "ok" or not take.file:
        raise StoryError(f"take '{take_id}' failed to draw; it cannot be picked")
    _set_pick(project, beat_id, take_id)
