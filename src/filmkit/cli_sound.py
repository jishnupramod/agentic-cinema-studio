"""`acs film sound plan | make | approve | reroll` and `acs film preview`: parsing and printing only — the behaviour
lives in `filmkit.sound.*`, `filmkit.preview` and `filmkit.brain.sound_plan`."""
from __future__ import annotations

from filmkit.env import env_flag
from filmkit.hints import hint, print_hint

from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.markup import escape
from rich.table import Table

from .audio.backend import VoiceError
from .audio.sfx import FakeSoundBackend, SoundBackend, SoundBackendDown, StableAudioBackend
from .audio.sound_takes import SoundOutcome, rank
from .brain import BrainError
from .brain.runner import ClaudeRunner
from .brain.sound_plan import ClaudeFilmSoundPlanner, FakeFilmSoundPlanner, FilmSoundPlanner
from .cli_audio import make_voice_backend
from .cli_common import ProjectOpt, _brain_usage_line, _fail, _load, console
from .media import MediaError
from .models import Film
from .project import Project, ProjectError
from .sound.drafting import plan_sound
from .sound.plan import (AmbienceCue, SoundPlan, kind_of, load_picks, load_plan, mistimed, mistimed_message, plan_path,
                         plan_problems, problems_message)
from .sound.takes import approve_sound, cue_candidates, cue_dir, run_sound, sound_problems

sound_app = typer.Typer(no_args_is_help=True, add_completion=False,
                        help="Plan, make and pick the film's ambience and effects (Stable Audio 3).")

CuesArg = Annotated[Optional[list[str]], typer.Argument(help="Cue ids (default: every cue without a usable take)")]


def register(app: typer.Typer) -> None:
    app.add_typer(sound_app, name="sound")
    app.command(name="preview")(preview)


def make_sound_backend(film: Film) -> SoundBackend:
    if env_flag("FAKE_SOUND"):
        return FakeSoundBackend()
    cfg = film.sound
    return StableAudioBackend(cfg.runtime, cfg.model, cfg.timeout_s, config_file="film.yaml")


def make_sound_planner(project: Project) -> tuple[FilmSoundPlanner, ClaudeRunner | None]:
    if env_flag("FAKE_BRAIN"):
        return FakeFilmSoundPlanner(), None
    film = project.film
    runner = ClaudeRunner(model=film.brain.model, timeout_s=film.brain.call_timeout_s,
                          log_dir=project.root / "brain/log", add_dirs=[project.root], effort=film.brain.effort)
    return ClaudeFilmSoundPlanner(runner), runner


def _sound_on(p: Project) -> bool:
    if not p.film.sound.enabled:
        console.print("sound is off in film.yaml")
        return False
    return True


def _where(cue) -> str:
    return f"{cue.first}–{cue.last}" if isinstance(cue, AmbienceCue) else cue.shot


def _table(outcomes: list[SoundOutcome], plan: SoundPlan, picks: dict[str, str]) -> Table:
    table = Table()
    for col in ("cue", "kind", "where", "made", "candidates", "picked", "state", "note"):
        table.add_column(col, no_wrap=col in ("cue", "kind"))
    for o in outcomes:
        cue = plan.cue(o.cue)
        table.add_row(o.cue, kind_of(cue) if cue else "-", _where(cue) if cue else "-", str(o.made),
                      ", ".join(o.candidates) or "-", picks.get(o.cue, "-"), o.state, escape(o.note))
    return table


def _ready_file(p: Project, cue_id: str, take) -> Path:
    return cue_dir(p, cue_id) / (take.ready or take.file or "")


def _listen(p: Project, plan: SoundPlan, outcomes: list[SoundOutcome], only_new: bool = False) -> None:
    root = escape(str(p.root))
    for o in outcomes:
        cue = plan.cue(o.cue)
        if cue is None:
            continue
        cands = cue_candidates(p, cue)
        if only_new:
            cands = cands[-1:]
        for t in cands:
            reasons = f" — {escape('; '.join(t.reasons))}" if t.reasons else ""
            console.print(f"{o.cue} {t.take_id} {t.verdict or 'unchecked'}{reasons}: "
                          f"{escape(str(_ready_file(p, o.cue, t)))}", soft_wrap=True)
        if o.state in ("none", "stale", "needs_you"):
            best = rank(cands)
            if best:
                print_hint(console, hint(f"acs film sound approve {o.cue} {best[0].take_id} [--force]", root)
                           + f"   # {best[1]}")
            print_hint(console, hint(f"acs film sound reroll {o.cue}", root))


def _checked(p: Project) -> tuple[SoundPlan, SoundBackend, object]:
    """The valid plan, the backend and the voice backend, or a failure. The plan is checked before the backend."""
    try:
        plan = load_plan(p)
        if plan is None:
            _fail("no sound.yaml — run acs film sound plan")
        problems = plan_problems(plan, p)
        if problems:
            _fail(problems_message(problems))
    except ProjectError as e:
        _fail(str(e))
    backend, voice = make_sound_backend(p.film), make_voice_backend(p.film)
    problems = sound_problems(p, backend, voice)
    if problems:
        _fail("\n".join(problems))
    return plan, backend, voice


@sound_app.command("plan")
def plan(project: ProjectOpt = Path(".")):
    """Draft sound.yaml (ambience, then effects timed from the approved clips), or add effects for shots whose video is new. Rewrites sound.yaml from its parsed form: YAML comments are not kept."""
    p = _load(project)
    if not _sound_on(p):
        return
    planner, runner = make_sound_planner(p)
    try:
        r = plan_sound(p, planner)
        loaded = load_plan(p)
    except (ProjectError, BrainError, MediaError) as e:
        _fail(str(e))
    console.print(f"{'drafted' if r.created else 'updated'} {plan_path(p)}", soft_wrap=True)
    if loaded is not None:
        if r.ambience:
            console.print("ambience: " + ", ".join(r.ambience))
            for cid in r.ambience:
                c = loaded.cue(cid)
                if c:
                    console.print(f"  {cid} ({_where(c)}): {escape(c.prompt)}")
        if r.effects:
            console.print("effects: " + ", ".join(f"{i} ({loaded.cue(i).shot})" for i in r.effects if loaded.cue(i)))
            for cid in r.effects:
                c = loaded.cue(cid)
                if c:
                    console.print(f"  {cid} (at {c.at:g}s, {c.seconds:g}s): {escape(c.prompt)}")
    for note in r.notes:
        console.print(f"[yellow]{escape(note)}[/yellow]")
    for scene, err in r.failed:
        console.print(f"[yellow]scene {escape(scene)} not watched: {escape(err)}[/yellow]")
    if r.failed:
        console.print("rerun acs film sound plan to try it again")
    if r.ambience or r.effects:
        console.print("review it, then run acs film sound make")
    else:
        console.print("nothing new to watch")
    usage = _brain_usage_line(runner)
    if usage:
        console.print(usage)


@sound_app.command("make")
def make(cues: CuesArg = None, project: ProjectOpt = Path(".")):
    """Make sound takes for cues without a usable one and pick the best passing take."""
    p = _load(project)
    if not _sound_on(p):
        return
    _run(p, cues or None, force_new=False, attempts_max=None, only_new=False)


@sound_app.command("reroll")
def reroll(cue: str, project: ProjectOpt = Path(".")):
    """Make one more take for a cue."""
    p = _load(project)
    if not _sound_on(p):
        return
    _run(p, [cue], force_new=True, attempts_max=1, only_new=True)


def _run(p: Project, cue_ids, *, force_new: bool, attempts_max, only_new: bool) -> None:
    plan, backend, voice = _checked(p)
    try:
        outcomes = run_sound(p, backend, voice, cue_ids=cue_ids, force_new=force_new, attempts_max=attempts_max)
    except (ProjectError, SoundBackendDown, MediaError) as e:
        _fail(str(e))
    except VoiceError as e:
        _fail(e.message)
    plan = load_plan(p) or plan
    console.print(_table(outcomes, plan, load_picks(p)))
    _listen(p, plan, outcomes, only_new=only_new)
    if not only_new:
        for cid, (old, new) in sorted(mistimed(plan, p).items()):
            cue = plan.cue(cid)
            console.print(f"[yellow]{escape(mistimed_message(cid, cue.shot, old, new))}[/yellow]")
        from .sound.status import sound_summary

        console.print(f"next: {sound_summary(p).next}")


@sound_app.command("approve")
def approve(cue: str, take: str,
            force: Annotated[bool, typer.Option("--force", help="Pick a take even if it failed its checks")] = False,
            project: ProjectOpt = Path(".")):
    """Pick a take for a cue."""
    p = _load(project)
    if not _sound_on(p):
        return
    try:
        approve_sound(p, cue, take, force=force)
    except ValueError as e:
        _fail(f"{e} — use --force to pick it anyway")
    except ProjectError as e:
        _fail(str(e))
    console.print(f"[green]{cue}: approved {take}[/green]")


def preview(project: ProjectOpt = Path(".")):
    """Make a preview video with dialogue, ambience and effects.

    Writes export/preview.mp4."""
    from .freshness import stale_warnings
    from .preview import render_preview

    p = _load(project)
    for line in stale_warnings(p):
        console.print(f"[yellow]warning:[/yellow] {escape(line)}", soft_wrap=True)
    try:
        r = render_preview(p)
    except (ProjectError, MediaError) as e:
        _fail(str(e))
    console.print(f"preview: {r.video} ({r.duration:.1f}s, {r.lines} dialogue line(s), made in {r.seconds:.1f}s)",
                  soft_wrap=True)
    for n in r.sound_notes:
        console.print(f"[yellow]{escape(n)}[/yellow]")
    if r.sound_left_out:
        console.print(f"sound left out: {', '.join(r.sound_left_out)}")
