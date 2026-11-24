"""Where the story stands: status, contact sheet and report. Library only -- returns and raises."""

from __future__ import annotations

from filmkit.env import env_flag

import os
from dataclasses import dataclass, field
from typing import Callable
from pathlib import Path

from PIL import Image, ImageDraw

from filmkit.comfy.client import ComfyClient
from filmkit.project import atomic_write_text

from .cast import cast_problems
from . import journal
from .images import current_image_hash
from .licence import voice_licences
from .models import Beat, ImageTake, LineTake
from .project import StoryError, StoryProject
from .render.cards import CardInfo, card_info, draw_chapter, draw_term, draw_title
from .render.encode import RenderResult, render_story
from .render.text import load_font
from .script import script_hash
from .music.plan import CueSpan, MusicCue, load_picks, load_plan, voiced_spans
from .music.takes import MusicTake, cue_dir, cue_state, own_info
from .sound import plan as sound_plan
from .sound.takes import SoundTake
from .sound.takes import cue_dir as sound_cue_dir
from .sound.takes import cue_state as sound_cue_state
from .timeline import Timeline, build_timeline
from .voice import current_line_hash

# ComfyUI reports the whole Mac's unified memory. With 2511 loaded (and VoiceStudio open) that reads 23–28.5 GB
# (measured 2026-09-30); a filmkit video model left loaded pushes it past ~33.
MEMORY_WARN_GB = 30.0
THUMB_W = 360
RED = (220, 30, 30)


@dataclass
class Status:
    script_changed: bool
    cast_missing: list[str]
    lines_total: int
    lines_picked: int
    lines_needs_you: list[str]
    lines_stale: list[str]
    images_total: int
    images_picked: int
    images_needs_you: list[str]
    images_stale: list[str]
    warnings: list[str] = field(default_factory=list)
    music_enabled: bool = False
    music_total: int = 0
    music_picked: int = 0
    music_needs_you: list[str] = field(default_factory=list)
    music_stale: list[str] = field(default_factory=list)
    sound_enabled: bool = False
    sound_total: int = 0
    sound_no_plan: bool = False
    sound_unplanned: int = 0
    sound_picked: int = 0
    sound_needs_you: list[str] = field(default_factory=list)
    sound_stale: list[str] = field(default_factory=list)
    next_command: str = "acs story render"
    reboard_pending: bool = False


def _line_state(project: StoryProject, beat: Beat, n: int) -> str:
    """One of: none, stale, fresh, needs_you (picked, fresh, failed the check)."""
    take_id = beat.lines[n - 1].take
    if not take_id:
        return "none"
    take = next((t for t in project.records(project.line_dir(beat.id, n), LineTake) if t.take_id == take_id), None)
    if take is None or take.outcome != "ok":
        return "none"
    try:
        h = current_line_hash(project, beat, n)
    except Exception:
        return "none"
    if take.inputs_hash != h:
        return "stale"
    return "needs_you" if take.verdict == "fail" else "fresh"


def _image_take(project: StoryProject, beat: Beat) -> ImageTake | None:
    if not beat.image:
        return None
    take = next((t for t in project.records(project.beat_images_dir(beat.id), ImageTake)
                 if t.take_id == beat.image), None)
    return take if take is not None and take.outcome == "ok" else None


def _image_state(project: StoryProject, beat: Beat) -> str:
    take = _image_take(project, beat)
    if take is None:
        return "none"
    if take.inputs_hash != current_image_hash(project, beat):
        return "stale"
    if take.verdict == "fail" and not (take.move_fix and take.move_fix == beat.move):
        return "needs_you"  # a failure that only cropped the subject is resolved once the move was changed
    return "fresh"


def _memory_warning(project: StoryProject, client) -> list[str]:
    if env_flag("FAKE"):
        return []
    try:
        if client is None:
            client = ComfyClient(project.story.comfy_url, timeout_s=5, config_name="story.yaml")
        used = client.memory_used_gb()
    except Exception:
        return []
    if used is not None and used > MEMORY_WARN_GB:
        return [f"{used:.1f} GB of memory in use (as ComfyUI reports it) — if a film's video model is still "
                f"loaded, restart ComfyUI before acs story images"]
    return []


def music_cue_states(project: StoryProject) -> list[tuple[CueSpan, MusicCue | None, str]]:
    """(span, plan cue, state) per chapter. Empty while the timeline cannot be built (lines not all voiced)."""
    try:
        spans = voiced_spans(project)
        plan = load_plan(project)
    except StoryError:
        return []
    cues = {c.id: c for c in plan.cues} if plan else {}
    template = project.story.music.template
    return [(s, cues.get(s.id), cue_state(project, cues[s.id], s, template) if s.id in cues else "none")
            for s in spans]


def sound_cue_states(project: StoryProject) -> list[tuple[sound_plan.Cue, str]]:
    """(cue, state) per cue of sound.yaml. Raises StoryError when sound.yaml is broken."""
    plan = sound_plan.load_plan(project)
    return [(c, sound_cue_state(project, c)) for c in plan.cues()] if plan else []


def story_status(project: StoryProject, client=None) -> Status:
    board = project.storyboard()
    script_exists = project.script_path.is_file()
    changed = False
    if board is not None and script_exists:
        changed = script_hash(project.script_path.read_text(encoding="utf-8")) != board.script_hash
    st = Status(script_changed=changed, cast_missing=[], lines_total=0, lines_picked=0, lines_needs_you=[],
                lines_stale=[], images_total=0, images_picked=0, images_needs_you=[], images_stale=[])
    st.reboard_pending = journal.pending(project.root) is not None
    st.warnings = _memory_warning(project, client)
    if board is None:
        st.next_command = ("acs story write" if not script_exists and project.brief_path.is_file()
                           else "acs story board")
        return st
    try:
        st.cast_missing = cast_problems(project, board, sheets=True, voices=True)
    except StoryError as e:
        st.cast_missing = [str(e)]
    for beat in board.beats:
        for n in range(1, len(beat.lines) + 1):
            st.lines_total += 1
            state = _line_state(project, beat, n)
            if state in ("fresh", "needs_you"):
                st.lines_picked += 1
            if state == "needs_you":
                st.lines_needs_you.append(f"{beat.id} line {n}")
            elif state == "stale":
                st.lines_stale.append(f"{beat.id} line {n}")
        if beat.kind == "image":
            st.images_total += 1
            state = _image_state(project, beat)
            if state in ("fresh", "needs_you"):
                st.images_picked += 1
            if state == "needs_you":
                st.images_needs_you.append(beat.id)
            elif state == "stale":
                st.images_stale.append(beat.id)
    st.music_enabled = project.story.music.enabled
    plan_broken = False
    if st.music_enabled:
        try:
            load_plan(project)
        except StoryError as e:  # music_cue_states would show it as "0/0 picked"; say why instead
            plan_broken = True
            st.warnings.append(f"music is not counted until music.yaml is fixed: {e}")
        for span, _cue, state in music_cue_states(project):
            st.music_total += 1
            if state in ("fresh", "needs_you", "own"):
                st.music_picked += 1
            if state == "needs_you":
                st.music_needs_you.append(span.id)
            elif state == "stale":
                st.music_stale.append(span.id)
    st.sound_enabled = project.story.sound.enabled
    sound_broken = False
    if st.sound_enabled:
        try:
            sound_rows = sound_cue_states(project)
        except StoryError as e:
            sound_broken = True
            sound_rows = []
            st.warnings.append(f"sound is not counted until sound.yaml is fixed: {e}")
        if not sound_broken and sound_plan.load_plan(project) is None:
            st.sound_no_plan = True
        if not sound_broken:
            plan, board = sound_plan.load_plan(project), project.storyboard()
            if plan is not None and board is not None:
                st.sound_unplanned = len(sound_plan.unplanned(plan, board))
        for cue, state in sound_rows:
            st.sound_total += 1
            if state in ("fresh", "needs_you"):
                st.sound_picked += 1
            if state == "needs_you":
                st.sound_needs_you.append(cue.id)
            elif state == "stale":
                st.sound_stale.append(cue.id)
    sound_todo = sound_broken or st.sound_no_plan or st.sound_unplanned > 0 or st.sound_picked < st.sound_total
    music_todo = plan_broken or st.music_picked < st.music_total
    if changed or st.reboard_pending:
        st.next_command = "acs story board"
    elif st.cast_missing:
        st.next_command = "acs story cast"
    elif st.lines_picked < st.lines_total:
        st.next_command = "acs story voice"
    elif music_todo:
        st.next_command = "acs story music"
    elif sound_todo:
        st.next_command = "acs story sound"
    elif st.images_picked < st.images_total:
        st.next_command = "acs story images"
    else:
        st.next_command = "acs story render"
    return st


def needs_you_picks(project: StoryProject) -> tuple[list[str], list[str]]:
    """(lines, image beats) whose picked take is fresh but failed its check: ('b004 line 2', ...), ('b003', ...)."""
    st = story_status(project, client=_NoClient())
    return st.lines_needs_you, st.images_needs_you


def stale_picks(project: StoryProject) -> list[str]:
    """Picked images and lines whose inputs changed since they were made ('b003', 'b004 line 2')."""
    st = story_status(project, client=_NoClient())
    return st.images_stale + st.lines_stale + [f"{c} music" for c in st.music_stale] + [f"{c} sound" for c in st.sound_stale]


def _timeline(project: StoryProject, timeline: Timeline | None) -> Timeline | None:
    if timeline is not None:
        return timeline
    try:
        return build_timeline(project, allow_missing=True)
    except StoryError:
        return None


def _needs_you_beats(project: StoryProject) -> set[str]:
    st = story_status(project, client=_NoClient())
    return set(st.images_needs_you) | {s.split()[0] for s in st.lines_needs_you}


class _NoClient:
    def memory_used_gb(self):
        return None


def _thumb(project: StoryProject, beat: Beat, image: Path | None, size: tuple[int, int],
           card: CardInfo | None = None) -> Image.Image:
    story = project.story
    if beat.kind == "image":
        if image is not None and image.is_file():
            try:
                src = Image.open(image).convert("RGB")
                s = max(size[0] / src.width, size[1] / src.height)
                src = src.resize((max(size[0], round(src.width * s)), max(size[1], round(src.height * s))),
                                 Image.Resampling.LANCZOS)
                l, t = (src.width - size[0]) // 2, (src.height - size[1]) // 2
                return src.crop((l, t, l + size[0], t + size[1]))
            except OSError:
                pass
        return Image.new("RGB", size, (128, 128, 128))
    c = beat.card
    bg = None
    if card is not None and card.picture is not None and c.type != "term":
        try:
            bg = Image.open(card.picture).convert("RGB")
        except OSError:
            bg = None
    if c.type == "title":
        return draw_title(size, story.cards, c.title, c.subtitle, bg)
    if c.type == "chapter":
        return draw_chapter(size, story.cards, c.title, card.number if card else None, bg)
    return draw_term(size, story.cards, c.heading, c.body)


def write_contact_sheet(project: StoryProject, timeline: Timeline | None) -> Path:
    board = project.storyboard()
    if board is None:
        raise StoryError("no storyboard — run acs story board")
    story = project.story
    tl = _timeline(project, timeline)
    placed = {pb.beat.id: pb for pb in tl.beats} if tl else {}
    flagged = _needs_you_beats(project)
    cols = 3 if story.aspect == "9:16" else 4
    w = THUMB_W
    h = round(w * 9 / 16) if story.aspect == "16:9" else round(w * 16 / 9)
    pad, label_h = 8, 26
    rows = max(1, -(-len(board.beats) // cols))
    sheet = Image.new("RGB", (cols * (w + pad) + pad, rows * (h + label_h + pad) + pad), (24, 22, 20))
    draw = ImageDraw.Draw(sheet)
    font = load_font("sans", 16, 500, story.cards)
    info = card_info([(b, placed[b.id].image if b.id in placed else None) for b in board.beats])
    for i, beat in enumerate(board.beats):
        x = pad + (i % cols) * (w + pad)
        y = pad + (i // cols) * (h + label_h + pad)
        pb = placed.get(beat.id)
        sheet.paste(_thumb(project, beat, pb.image if pb else None, (w, h), info.get(i)), (x, y))
        if beat.id in flagged:
            draw.rectangle((x, y, x + w - 1, y + h - 1), outline=RED, width=4)
        what = beat.move if beat.kind == "image" else beat.card.type
        label = f"{beat.id} {what}" + (f" {pb.duration:.1f}s" if pb else "")
        draw.text((x, y + h + 4), label, font=font, fill=(235, 230, 220))
    out = project.export_dir / "contact_sheet.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    sheet.save(tmp, format="PNG")
    os.replace(tmp, out)
    return out


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _music_section(project: StoryProject) -> list[str]:
    cfg = project.story.music
    out = ["", "## Music", "", f"Settings: bed {cfg.bed_lufs:g} LUFS, duck {cfg.duck_db:g} dB", "",
           "| cue | chapter | source | take | verdict | LRA | reasons |", "| --- | --- | --- | --- | --- | --- | --- |"]
    rows = music_cue_states(project)
    for span, cue, state in rows:
        source, take_id, verdict, lra, reasons = "-", "-", "-", "-", ""
        if state == "own":
            info = own_info(project, span.id) or {}
            source = "own file (looped)" if info.get("looped") else "own file"
        elif state != "none" and cue is not None:
            pick = load_picks(project).get(span.id)
            take = next((t for t in project.records(cue_dir(project, span.id), MusicTake) if t.take_id == pick), None)
            source = "generated"
            if take is not None:
                take_id, verdict = take.take_id, take.verdict
                lra = f"{take.lra:.1f} LU" if take.lra is not None else "-"
                reasons = "; ".join(take.reasons)
            if state == "stale":
                verdict = "stale"
        elif cue is None:
            source = "no cue in music.yaml"
        else:
            source = "not picked"
        out.append(f"| {span.id} | {_cell(span.chapter or '-')} | {source} | {take_id} | {verdict} | {lra} | "
                   f"{_cell(reasons or '-')} |")
    if not rows:
        out.append("| - | - | no music yet | - | - | - | - |")
    return out


def _sound_section(project: StoryProject) -> list[str]:
    cfg = project.story.sound
    out = ["", "## Sound", "",
           f"Settings: ambience {cfg.ambience_lufs:g} LUFS, effects {cfg.effect_lufs:g} LUFS, duck {cfg.duck_db:g} dB",
           "", "| cue | kind | beats | take | verdict | prompt | reasons |", "| --- | --- | --- | --- | --- | --- | --- |"]
    try:
        rows = sound_cue_states(project)
    except StoryError as e:
        return out[:3] + [f"sound.yaml needs fixing: {_cell(str(e))}"]
    picks = sound_plan.load_picks(project)
    for cue, state in rows:
        kind = sound_plan.kind_of(cue)
        beats = (cue.first if cue.first == cue.last else f"{cue.first}–{cue.last}") \
            if isinstance(cue, sound_plan.AmbienceCue) else cue.beat
        take_id, verdict, reasons = "-", "not picked", ""
        if state != "none":
            take = next((t for t in project.records(sound_cue_dir(project, cue.id), SoundTake)
                         if t.take_id == picks.get(cue.id)), None)
            if take is not None:
                take_id, verdict, reasons = take.take_id, take.verdict or "-", "; ".join(take.reasons)
            if state == "stale":
                verdict = "stale"
        out.append(f"| {cue.id} | {kind} | {beats} | {take_id} | {verdict} | {_cell(cue.prompt)} | "
                   f"{_cell(reasons or '-')} |")
    if not rows:
        out.append("| - | - | - | - | no sound yet | - | - |")
    return out


def write_report(project: StoryProject, result: RenderResult | None) -> Path:
    board = project.storyboard()
    if board is None:
        raise StoryError("no storyboard — run acs story board")
    story = project.story
    tl = _timeline(project, None)
    placed = {pb.beat.id: pb for pb in tl.beats} if tl else {}
    st = story_status(project, client=_NoClient())
    runtime = result.duration if result else (tl.total if tl else 0.0)
    image_takes = {b.id: project.records(project.beat_images_dir(b.id), ImageTake) if b.kind == "image" else []
                   for b in board.beats}
    line_takes = {b.id: [t for n in range(1, len(b.lines) + 1)
                         for t in project.records(project.line_dir(b.id, n), LineTake)] for b in board.beats}
    image_s = sum(t.elapsed_s or 0.0 for ts in image_takes.values() for t in ts)
    voice_s = sum(t.elapsed_s or 0.0 for ts in line_takes.values() for t in ts)
    out = [f"# {story.title}", "",
           f"- Runtime: {runtime / 60:.1f} minutes ({runtime:.1f}s)",
           f"- Image time: {image_s:.1f}s over {sum(map(len, image_takes.values()))} image takes",
           f"- Voice time: {voice_s:.1f}s over {sum(map(len, line_takes.values()))} voice takes",
           f"- Voice engine: {story.voice.engine}"]
    out += [f"- Voice licence: {lic.text}" for lic in voice_licences(project)]
    if result is not None:
        out.append(f"- Video: {result.video.name}")
    out += ["", "## Beats", "", "| beat | kind | duration | takes | image | lines |",
            "| --- | --- | --- | --- | --- | --- |"]
    for beat in board.beats:
        pb = placed.get(beat.id)
        dur = f"{pb.duration:.1f}s" if pb else "-"
        kind = beat.kind if beat.kind == "image" else f"card ({beat.card.type})"
        made = f"{len(line_takes[beat.id])} voice"
        if beat.kind == "image":
            made = f"{len(image_takes[beat.id])} image, {made}"
        image = "-"
        if beat.kind == "image":
            take = _image_take(project, beat)
            if take is None:
                image = "no pick"
            else:
                blockers = "; ".join(p.what for p in take.problems if p.severity == "blocker")
                image = f"{take.take_id} {take.verdict}" + (f" — {blockers}" if blockers else "")
        lines = []
        for n in range(1, len(beat.lines) + 1):
            tid = beat.lines[n - 1].take
            take = next((t for t in project.records(project.line_dir(beat.id, n), LineTake)
                         if t.take_id == tid), None) if tid else None
            if take is None:
                lines.append(f"{n}: no pick")
            else:
                wer = f" WER {take.wer:.2f}" if take.wer is not None else ""
                lines.append(f"{n}: {take.take_id} {take.verdict}{wer}")
        out.append(f"| {beat.id} | {kind} | {dur} | {made} | {_cell(image)} | {_cell('; '.join(lines) or '-')} |")
    out += ["", "## Needs you", ""]
    needs = ([f"{b}: image" for b in st.images_needs_you] + [f"{s}" for s in st.lines_needs_you]
             + [f"{b}: image is stale" for b in st.images_stale] + [f"{s}: stale" for s in st.lines_stale]
             + [f"{c}: music" for c in st.music_needs_you] + [f"{c}: music is stale" for c in st.music_stale]
             + [f"{c}: sound" for c in st.sound_needs_you] + [f"{c}: sound is stale" for c in st.sound_stale])
    out += [f"- {n}" for n in needs] or ["- nothing"]
    if st.music_enabled:
        out += _music_section(project)
    if st.sound_enabled:
        out += _sound_section(project)
    u = project.usage_totals()
    out += ["", "## Brain usage", "",
            f"{u['calls']} calls, {u['seconds']:.0f}s, ${u['cost_usd']:.2f}"]
    if project.sources_path.is_file():
        out += ["", "## Sources", "", "See sources.md."]
    if (project.export_dir / "decisions.md").is_file():
        out += ["", "## Decisions", "", "See decisions.md for what the unattended run decided."]
    path = project.export_dir / "report.md"
    atomic_write_text(path, "\n".join(out) + "\n")
    return path


def render_all(project: StoryProject, *, preview: bool = False,
               progress: Callable[[int, int], None] | None = None) -> tuple[RenderResult, Path, Path]:
    """Render the video, then write the contact sheet and the report. Returns (result, sheet, report)."""
    result = render_story(project, preview=preview, progress=progress)
    sheet = write_contact_sheet(project, None)
    report = write_report(project, result)
    return result, sheet, report
