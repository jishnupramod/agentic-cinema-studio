"""Unattended mode: carry a story from wherever it is to a finished video, make the human decisions
(which sheet, which voice) with the brain and simple rules, and record every decision in
export/decisions.md. Library only -- raises and returns; the CLI prints and builds the brains."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from filmkit import hf
from filmkit.audio.backend import VoiceBackend, VoiceError
from filmkit.audio.sfx import SoundBackendDown
from filmkit.audio.voices import (AuditionRecord, approve_audition_at, list_auditions_at, load_voice_at,
                                  transcribe_reference_at)
from filmkit.backends import BackendError
from filmkit.brain import BrainError
from filmkit.project import ProjectError, atomic_write_text

from .brain.sound_plan import draft_plan, plan_new_beats
from .brain.music_plan import chapter_texts, plan_missing
from .brain.publish import draft_publish
from .brain.writer import run_write
from .cast import (STORY_HINTS, approve_sheet, audition_voice, draft_voice_specs, make_sheets, needed_cast,
                   sheet_prompt, sheet_ready, user_refs, voice_ready)
from .images import backend_problems, image_problems, run_images
from .music.plan import load_picks, load_plan, plan_problems, voiced_spans, write_plan_if_absent
from .music.takes import (approve_music, candidates, cue_state, music_problems, own_file, own_info, rank,
                          run_music)
from .sound.plan import load_picks as load_sound_picks
from .sound.plan import load_plan as load_sound_plan
from .sound.plan import plan_problems as sound_plan_problems
from .sound.plan import problems_message as sound_problems_message
from .sound.plan import write_plan_if_absent as write_sound_plan_if_absent
from .sound.takes import approve_sound, run_sound, sound_problems
from .sound.takes import takes_of as sound_takes
from .sound.takes import candidates as sound_candidates
from .sound.takes import cue_state as sound_cue_state
from .sound.takes import rank as sound_rank
from .models import ImageTake, LineTake, SheetTake
from .project import StoryError, StoryProject
from .publish.build import build_kit
from .publish.model import load_publish, save_publish
from .reboard import board_story
from .report import _NoClient, needs_you_picks, render_all, story_status
from .voice import run_voice, voice_problems

TARGET_RATE = 2.6  # words per second the narration aims for


@dataclass
class Decision:
    stage: str
    item: str
    what: str
    why: str
    flag: bool = False


@dataclass
class DecisionLog:
    decisions: list[Decision] = field(default_factory=list)

    def add(self, stage: str, item: str, what: str, why: str, *, flag: bool = False) -> None:
        self.decisions.append(Decision(stage, item, what, why, flag))

    def write(self, project: StoryProject, *, started: str, seconds: float, usage: dict) -> Path:
        def cell(text: str) -> str:
            return text.replace("|", "\\|").replace("\n", " ")

        out = [f"## Run {started}", ""]
        if self.decisions:
            out += ["| stage | item | decision | why |", "| --- | --- | --- | --- |"]
            for d in self.decisions:
                what = f"**needs you:** {d.what}" if d.flag else d.what
                out.append(f"| {cell(d.stage)} | {cell(d.item)} | {cell(what)} | {cell(d.why)} |")
        else:
            out.append("no decisions needed")
        out += ["", f"Time (before render): {seconds:.0f}s"]
        if usage:
            out.append(f"Brain: {usage.get('calls', 0)} calls, ${usage.get('cost_usd', 0.0):.2f}")
        path = project.export_dir / "decisions.md"
        old = path.read_text(encoding="utf-8").rstrip("\n") + "\n\n" if path.is_file() else "# Decisions\n\n"
        atomic_write_text(path, old + "\n".join(out) + "\n")
        return path


def _rate(r: AuditionRecord) -> float | None:
    words = len(r.text.split())
    return words / r.duration if r.duration and words else None


def rank_auditions(records: list[AuditionRecord]) -> tuple[AuditionRecord, str] | None:
    """Best audition: passing first, then unchecked (approve takes it without force), then failed; then lowest
    WER (unknown last), then speaking rate closest to TARGET_RATE (unknown last), then lowest id."""
    if not records:
        return None

    def key(r: AuditionRecord):
        rate = _rate(r)
        return ({"pass": 0, None: 1}.get(r.verdict, 2), r.wer is None, r.wer if r.wer is not None else 0.0,
                rate is None, abs(rate - TARGET_RATE) if rate is not None else 0.0, r.audition_id)

    best = min(records, key=key)
    parts = ["passed" if best.verdict == "pass" else ("did not pass" if best.verdict == "fail" else "unchecked")]
    if best.wer is not None:
        parts.append(f"WER {best.wer:.2f}")
    rate = _rate(best)
    if rate is not None:
        parts.append(f"{rate:.1f} words/s")
    return best, ", ".join(parts)


@dataclass
class Brains:
    writer: Any
    boarder: Any
    picker: Any
    drafter: Any
    checker: Any | None = None
    music_planner: Any | None = None
    sound_planner: Any | None = None
    publisher: Any | None = None      # no publisher: no publish kit
    thumb_checker: Any | None = None
    runner: Any | None = None  # the shared ClaudeRunner, only to read its usage stats


@dataclass
class AutoResult:
    video: Path
    decisions: Path
    needs_you: list[str]


def _candidates(project: StoryProject, cid: str) -> list[tuple[str, Path]]:
    d = project.cast_dir(cid) / "sheets"
    takes = project.records(d, SheetTake)
    prompt = sheet_prompt(project.story, project.cast()[cid], bool(user_refs(project, cid)))
    current = [t for t in takes if t.prompt == prompt] or takes
    return [(t.take_id, d / t.file) for t in current]


def _do_sheet(project: StoryProject, backend, picker, cid: str, log: DecisionLog, needs: list[str]) -> None:
    story = project.story
    count = story.images.sheet_candidates
    if not project.records(project.cast_dir(cid) / "sheets", SheetTake):
        make_sheets(project, backend, cid, count=count)
    pick = picker.pick(story, cid, project.cast()[cid], _candidates(project, cid))
    if pick.take_id is None and pick.description_rewrite.strip():
        old = project.set_cast_description(cid, pick.description_rewrite.strip())
        log.add("sheet", cid, "rewrote the description", f"{pick.reason}. Was: {old!r}. Now: "
                f"{pick.description_rewrite.strip()!r}")
        make_sheets(project, backend, cid, count=count)
        pick = picker.pick(story, cid, project.cast()[cid], _candidates(project, cid))
        if pick.take_id is None:
            first = _candidates(project, cid)[0][0]
            approve_sheet(project, cid, first)
            log.add("sheet", cid, f"approved {first} as a fallback", f"still no acceptable candidate: {pick.reason}",
                    flag=True)
            needs.append(f"{cid} sheet")
            return
    elif pick.take_id is None:
        first = _candidates(project, cid)[0][0]
        approve_sheet(project, cid, first)
        log.add("sheet", cid, f"approved {first} as a fallback", f"no acceptable candidate: {pick.reason}", flag=True)
        needs.append(f"{cid} sheet")
        return
    approve_sheet(project, cid, pick.take_id)
    log.add("sheet", cid, f"picked {pick.take_id}", pick.reason)


def _do_voices(project: StoryProject, vbackend: VoiceBackend, drafter, ids: list[str], log: DecisionLog,
               needs: list[str]) -> dict[str, str]:
    """Approve a voice for each id that needs one; returns {id: why} for the voices left unapproved."""
    unapproved: dict[str, str] = {}
    story = project.story
    vbackend.check(story.voice.engine)
    missing = [c for c in ids if load_voice_at(project.voice_dir(c)) is None]
    if missing:
        for cid in draft_voice_specs(project, drafter, missing):
            log.add("voice", cid, "drafted a voice description", "from the character and their lines")
    audio = story.voice.model_copy(update={"language": story.voice_language()})
    for cid in ids:
        vdir = project.voice_dir(cid)
        spec = load_voice_at(vdir)
        if spec is None:
            raise StoryError(f"{cid}: the brain drafted no voice description")
        if spec.source == "clone":
            if not spec.ref_text:
                spec = transcribe_reference_at(vdir, cid, vbackend, audio)
                log.add("voice", cid, "transcribed your recording", f'ref_text = "{spec.ref_text}"')
            continue
        records = list_auditions_at(vdir)
        if not records:
            audition_voice(project, vbackend, cid, count=story.voice.candidates)
            records = list_auditions_at(vdir)
        ranked = rank_auditions(records)
        if ranked is not None and ranked[0].verdict == "fail":
            # none passed (buzz, or a recording that drops or adds words): one more round before giving up
            more = audition_voice(project, vbackend, cid, count=story.voice.candidates)
            ranked = rank_auditions(list_auditions_at(vdir))
            log.add("voice", cid, f"made {len(more)} more auditions", "no audition passed its check")
        if ranked is None:
            log.add("voice", cid, "no audition could be made", "the voice backend returned nothing", flag=True)
            needs.append(f"{cid} voice")
            unapproved[cid] = "no audition could be made"
            continue
        best, why = ranked
        if best.verdict == "fail":
            # never approved for you: its text would become the clone's ref_text for audio that says something else
            reason = f"no audition passed its check (best {best.audition_id}: {_first('; '.join(best.reasons))})"
            log.add("voice", cid, f"approved none (best {best.audition_id})", f"{why}: {reason} — listen and approve one",
                    flag=True)
            needs.append(f"{cid} voice")
            unapproved[cid] = reason
            continue
        passed = best.verdict == "pass"
        approve_audition_at(vdir, cid, best.audition_id, hints=STORY_HINTS)   # passed, or could not be checked
        log.add("voice", cid, f"picked {best.audition_id}" + ("" if passed else f" ({best.verdict or 'unchecked'})"), why,
                flag=not passed)
        if not passed:
            needs.append(f"{cid} voice")
    return unapproved


def _first(text: str) -> str:
    return text.split("; ")[0] if text else "no reason recorded"


def _do_music(project: StoryProject, brains: Brains, music_backend, voice_backend: VoiceBackend,
              log: DecisionLog, needs: list[str]) -> None:
    cfg = project.story.music
    try:
        spans = voiced_spans(project)
    except StoryError as e:
        raise StoryError(f"cannot plan the music: {e}") from e
    if load_plan(project) is None:
        if brains.music_planner is None:
            raise StoryError("music is on but no music planner was given")
        write_plan_if_absent(project, brains.music_planner.plan(project.story, chapter_texts(project, spans)))
        log.add("music", "music.yaml", "drafted the music plan", "one cue per chapter, from the script")
    added = plan_missing(project, brains.music_planner, spans) if brains.music_planner else []
    if added:
        log.add("music", "music.yaml", f"planned music for {', '.join(added)}", "new chapters after a re-storyboard")
    plan = load_plan(project)
    problems = plan_problems(plan, spans)
    if problems:
        raise StoryError("\n".join(problems))
    problems = music_problems(project, music_backend, voice_backend, cfg)
    if problems:
        raise StoryError("\n".join(problems))
    run_music(project, music_backend, voice_backend)
    by_span = {s.id: s for s in spans}
    for cue in plan.cues:
        span = by_span.get(cue.id)
        if span is None:
            continue
        own = own_file(project, cue.id)
        if own is not None:
            info = own_info(project, cue.id) or {}
            verb = "looped your file" if info.get("looped") and info.get("source") == own.name else "using your file"
            log.add("music", cue.id, f"{verb} {own.name}", "you supplied it")
            continue
        state = cue_state(project, cue, span, cfg.template)
        if state == "fresh":
            continue
        if state == "needs_you":  # picked on an earlier run but failed its check: list it again
            pick = load_picks(project).get(cue.id)
            take = next((t for t in candidates(project, cue, cfg.template) if t.take_id == pick), None)
            log.add("music", cue.id, f"kept {pick}", _first("; ".join(take.reasons) if take else ""), flag=True)
            needs.append(f"{cue.id} music")
            continue
        ranked = rank(candidates(project, cue, cfg.template, span))
        if ranked is None or ranked[0].verdict != "pass":
            # ACE-Step sometimes stops early or leaves long rests; one more round before giving up on the cue
            more = run_music(project, music_backend, voice_backend, cue_ids=[cue.id], force_new=True,
                             attempts_max=cfg.candidates)
            ranked = rank(candidates(project, cue, cfg.template, span))
            log.add("music", cue.id, f"made {more[0].made} more" if more else "made no more",
                    "no candidate passed its check")
        if ranked is None:
            log.add("music", cue.id, "no music could be made", "every attempt failed or came out too short", flag=True)
            needs.append(f"{cue.id} music")
            continue
        best, why = ranked
        passed = best.verdict == "pass"
        approve_music(project, cue.id, best.take_id, force=not passed)
        log.add("music", cue.id, f"picked {best.take_id}" + ("" if passed else f" ({best.verdict})"), why,
                flag=not passed)
        if not passed:
            needs.append(f"{cue.id} music")


def _last_sound_error(project: StoryProject, cue) -> str:
    takes = sound_takes(project, cue.id)
    errors = [t.error for t in takes if t.outcome == "failed" and t.error]
    return f"every attempt failed — last: {errors[-1]}" if errors else "every attempt failed"


def _sound_all_picked(project: StoryProject) -> bool:
    """True when every planned sound cue already has a current pick (nothing for Stable Audio to make)."""
    try:
        plan = load_sound_plan(project)
    except StoryError:
        return False
    return plan is not None and all(sound_cue_state(project, cue) == "fresh" for cue in plan.cues())


def _do_sound(project: StoryProject, brains: Brains, sound_backend, voice_backend: VoiceBackend,
              log: DecisionLog, needs: list[str]) -> None:
    if load_sound_plan(project) is None:
        if brains.sound_planner is None:
            raise StoryError("sound is on but no sound planner was given")
        plan, notes = draft_plan(project, brains.sound_planner)
        write_sound_plan_if_absent(project, plan)
        log.add("sound", "sound.yaml", f"drafted the sound plan ({len(plan.ambience)} ambience, "
                f"{len(plan.effects)} effects)", "; ".join(notes) or "from the storyboard")
    new = plan_new_beats(project, brains.sound_planner) if brains.sound_planner else None
    if new is not None:
        _, notes = new
        log.add("sound", "sound.yaml", "planned sound for the new beats",
                "; ".join(notes) or "new beats after a re-storyboard")
    plan = load_sound_plan(project)
    plan_issues = sound_plan_problems(plan, project.storyboard())
    if plan_issues:
        raise StoryError(sound_problems_message(plan_issues))
    problems = sound_problems(project, sound_backend, voice_backend)
    if problems:
        raise StoryError("\n".join(problems))
    try:
        run_sound(project, sound_backend, voice_backend)
    except SoundBackendDown as e:
        raise StoryError(str(e)) from e
    for cue in plan.cues():
        state = sound_cue_state(project, cue)
        if state == "fresh":
            continue
        if state == "needs_you":  # picked on an earlier run but failed its check: list it again
            log.add("sound", cue.id, f"kept {load_sound_picks(project).get(cue.id)}", "failed its check", flag=True)
            needs.append(f"{cue.id} sound")
            continue
        ranked = sound_rank(sound_candidates(project, cue))
        if ranked is None or ranked[0].verdict != "pass":
            try:
                more = run_sound(project, sound_backend, voice_backend, cue_ids=[cue.id], force_new=True,
                                 attempts_max=project.story.sound.candidates)
            except SoundBackendDown as e:
                raise StoryError(str(e)) from e
            ranked = sound_rank(sound_candidates(project, cue))
            log.add("sound", cue.id, f"made {more[0].made} more" if more else "made no more",
                    "no candidate passed its check")
        if ranked is None:
            log.add("sound", cue.id, "no sound could be made", _last_sound_error(project, cue), flag=True)
            needs.append(f"{cue.id} sound")
            continue
        best, why = ranked
        approve_sound(project, cue.id, best.take_id, force=best.verdict == "fail")
        log.add("sound", cue.id, f"picked {best.take_id}" + ("" if best.verdict == "pass" else f" ({best.verdict})"),
                why, flag=best.verdict != "pass")
        if best.verdict != "pass":
            needs.append(f"{cue.id} sound")


def _do_publish(project: StoryProject, brains: Brains, image_backend, log: DecisionLog, needs: list[str]) -> None:
    """Draft publish.yaml if there is none and build the kit. A failure is logged for you and the run goes on to
    render: the kit is an extra (build_kit already turns an unreachable ComfyUI into flagged images)."""
    try:
        if load_publish(project) is None:
            save_publish(project, draft_publish(project, brains.publisher))
        kit = build_kit(project, backend=image_backend, checker=brains.thumb_checker)
    except (StoryError, BrainError, BackendError) as e:
        log.add("publish", "export/publish", "no kit made", e.message if isinstance(e, BrainError) else str(e),
                flag=True)
        needs.append("publish kit")
        return
    log.add("publish", "export/publish", f"made the kit ({len(kit.plan.thumbnails)} thumbnails, "
            f"{kit.reframed} re-framed)", "; ".join(kit.notes) or "from the storyboard and the script")
    for item in kit.flagged:
        label, _, why = item.partition(" — ")
        log.add("publish", label, "kept for you to check", why, flag=True)
        needs.append(label)


def _release(voice_backend: VoiceBackend) -> None:
    """Let the voice runtime go (its models hold several GB) before the ComfyUI steps; a later call restarts it."""
    close = getattr(voice_backend, "close", None)
    if close is not None:
        close()


def run_auto(project: StoryProject, *, brains: Brains, image_backend, voice_backend: VoiceBackend,
             music_backend=None, sound_backend=None, preview: bool = False, progress: Callable[[str], None] | None = None,
             log: DecisionLog | None = None) -> AutoResult:
    log = log or DecisionLog()
    say = progress or (lambda _msg: None)
    began = time.monotonic()
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    needs: list[str] = []
    written: Path | None = None

    def usage() -> dict:
        s = getattr(brains.runner, "stats", None)
        return {"calls": s.calls, "seconds": s.seconds, "cost_usd": s.cost_usd} if s is not None else {}

    try:
        # 0. both servers must be up before anything is generated
        problems = backend_problems(image_backend, project.story)
        try:
            voice_backend.check(project.story.voice.engine)
        except VoiceError as e:
            problems.append(e.message)
        if project.story.music.enabled:
            if music_backend is None:
                raise StoryError("music is on but no music backend was given")
            problems += music_backend.check(project.story.music.template)
        # sound waits for Stable Audio to be ready on this Mac; until then it is skipped, never failed
        skip_sound = hf.sound_ready(project.story.sound.runtime) if project.story.sound.enabled else None
        if project.story.sound.enabled and not skip_sound:
            if sound_backend is None:
                raise StoryError("sound is on but no sound backend was given")
            problems += sound_backend.check()
        if problems:
            raise StoryError("\n".join(dict.fromkeys(problems)))
        # 1. write
        if project.brief_path.is_file() and not project.script_path.is_file():
            say("writing the script")
            result = run_write(project, brains.writer)
            log.add("write", "script.md", f"wrote the script ({result.parsed.speech_words()} words, "
                    f"{len(result.sources)} sources)", "from brief.md")
        # 2. board (a changed script is re-storyboarded, keeping what the edit didn't touch)
        old_board = project.storyboard()
        st = story_status(project, client=_NoClient()) if old_board is not None else None
        reason = ("no storyboard yet" if old_board is None
                  else "an interrupted re-storyboard" if st.reboard_pending
                  else "the script changed" if st.script_changed else None)
        if reason is not None:
            say("drawing up the storyboard" if old_board is None else "re-storyboarding the changed script")
            before = set(project.cast())
            result = board_story(project, brains.boarder)
            new = sorted(set(project.cast()) - before)
            log.add("board", "storyboard.yaml", result.summary(),
                    reason + ("; new cast: " + ", ".join(new) if new else ""))
        board = project.storyboard()
        if board is None:
            raise StoryError("no script.md and no brief.md — nothing to make a story from")

        # 3. cast
        need_sheets, need_voices = needed_cast(board, project.cast())
        sheet_ids = [c for c in need_sheets if sheet_ready(project, c) is not None]
        voice_ids = [c for c in need_voices if voice_ready(project, c) is not None]
        if sheet_ids:
            say("choosing reference sheets")
            for cid in sheet_ids:
                _do_sheet(project, image_backend, brains.picker, cid, log, needs)
        if voice_ids:
            say("choosing voices")
            try:
                unapproved = _do_voices(project, voice_backend, brains.drafter, voice_ids, log, needs)
            except (ValueError, ProjectError) as e:
                raise StoryError(str(e)) from e
            if unapproved:
                raise StoryError("\n".join(
                    [f"{cid}: {why}" for cid, why in unapproved.items()]
                    + ["listen to the auditions (see export/decisions.md) and approve one: \"Approve anyway\" in "
                       "the studio's Cast tab, or acs story approve voice <id> <audition> --force"]))

        # 4. voice
        say("speaking the lines")
        problems = voice_problems(project, voice_backend)
        if problems:
            raise StoryError("\n".join(problems))
        run_voice(project, voice_backend)
        line_flags, _ = needs_you_picks(project)
        for label in line_flags:
            beat_id, _word, n = label.split()
            take_id = next(b for b in project.storyboard().beats if b.id == beat_id).lines[int(n) - 1].take
            take = next((t for t in project.records(project.line_dir(beat_id, int(n)), LineTake)
                         if t.take_id == take_id), None)
            log.add("voice line", label, "kept best take", _first("; ".join(take.reasons) if take else ""),
                    flag=True)
            needs.append(label)

        _release(voice_backend)

        # 4b. music
        if project.story.music.enabled:
            say("choosing music")
            _do_music(project, brains, music_backend, voice_backend, log, needs)

        # 4c. sound
        if project.story.sound.enabled and skip_sound:
            if not _sound_all_picked(project):
                say(f"skipping sound: {hf.skipped_why(skip_sound)}")
                log.add("sound", "sound", "skipped sound", hf.skipped_line(skip_sound))
        elif project.story.sound.enabled:
            say("choosing sound")
            _do_sound(project, brains, sound_backend, voice_backend, log, needs)

        # 5. images
        _release(voice_backend)   # the music check may have woken it
        say("drawing the pictures")
        problems = image_problems(project, image_backend, project.story)
        if problems:
            raise StoryError("\n".join(problems))
        run_images(project, image_backend, brains.checker)
        _, image_flags = needs_you_picks(project)
        for beat_id in image_flags:
            beat = next(b for b in project.storyboard().beats if b.id == beat_id)
            take = next((t for t in project.records(project.beat_images_dir(beat_id), ImageTake)
                         if t.take_id == beat.image), None)
            if take is None:
                continue
            if take.move_fix:
                if take.move_fix != beat.move:
                    project.update_beat(beat_id, lambda b, m=take.move_fix: setattr(b, "move", m))
                    log.add("image", beat_id, f"move {beat.move} → {take.move_fix}",
                            "the subject was cropped by the camera move")
                continue
            blockers = [p.what for p in take.problems if p.severity == "blocker"]
            log.add("image", beat_id, f"kept best take ({len(blockers)} blockers)", _first("; ".join(blockers)),
                    flag=True)
            needs.append(f"{beat_id} image")

        # 5b. the YouTube kit (before rendering, inside the logged run)
        if brains.publisher is not None:
            say("making the publish kit")
            _do_publish(project, brains, image_backend, log, needs)
    finally:
        if brains.runner is not None:
            project.log_usage("auto", getattr(brains.runner, "stats", None))
        written = log.write(project, started=started, seconds=time.monotonic() - began, usage=usage())

    # 6. render
    say("rendering")
    result, _sheet, _report = render_all(project, preview=preview)
    return AutoResult(video=result.video, decisions=written, needs_you=needs)
