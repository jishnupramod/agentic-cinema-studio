from __future__ import annotations

from filmkit.env import env_flag, env_value
from filmkit.hints import hint, print_hint

import re
from pathlib import Path
from typing import Annotated, Optional

import typer
from typer.core import TyperGroup
from rich.markup import escape
from rich.table import Table

from . import cli_audio, cli_setup, cli_sheets, cli_sound
from .audio.approve import approve_dialogue, recommended_dialogue
from .backends.comfy import ComfyBackend
from .backends.fake import FakeBackend
from .brain.breakdown import ClaudeDrafter
from .brain.claude import ClaudeBrain
from .brain.fake import FakeBrain
from .brain.runner import ClaudeRunner
from .breakdown import Drafter
from .breakdown.estimate import fmt_minutes
from .breakdown.fake import FakeDrafter
from .breakdown.report import scene_estimates, write_breakdown_report
from .breakdown.run import BreakdownResult, run_breakdown
from .cli_common import ProjectOpt, SeedOpt, _brain_usage_line, _fail, _load, console
from .comfy.client import ComfyClient
from .comfy.templates import BUILTIN_DIR
from .director import (
    DirectResult, ShotOutcome, direct_keyframes, direct_videos, recommended_approval, review_existing,
)
from .export.contact_sheet import write_contact_sheet
from .export.fcpxml import write_timeline_with_sound
from .freshness import stale_warnings
from .media import MediaError
from .models import Film
from .pipeline import PreflightError, ProjectInvalid, RunSummary, run_keyframes, run_videos
from .project import Project, ProjectError, load_film, split_export_problems
from .report import current_pick, keyframe_picks, write_review_report
from .scaffold import init_project
from . import state

_ORDER = ("new", "breakdown", "sheets", "voices", "dialogue", "keyframes", "videos", "review", "direct", "approve",
          "sound", "preview", "export", "status", "validate", "setup", "doctor", "bench")


class _PipelineOrder(TyperGroup):
    """Lists commands in the order a film is made, not the order they were registered in."""

    def list_commands(self, ctx):
        names = list(super().list_commands(ctx))
        return sorted(names, key=lambda n: _ORDER.index(n) if n in _ORDER else len(_ORDER))


app = typer.Typer(no_args_is_help=True, add_completion=False, help="Make films with AI video models.",
                  cls=_PipelineOrder)
direct_app = typer.Typer(no_args_is_help=True, add_completion=False,
                          help="Make and review keyframes or videos, retaking within budget; never approves.")
app.add_typer(direct_app, name="direct")
cli_audio.register(app)
cli_sheets.register(app)
cli_sound.register(app)
cli_setup.register(app)

ShotsArg = Annotated[Optional[list[str]], typer.Argument(help="Shot ids (default: all shots that are ready)")]
KindOpt = Annotated[Optional[str], typer.Option("--kind", help="Limit to one kind: keyframe or video")]
ApproveArg = Annotated[Optional[list[str]],
                       typer.Argument(help="SHOT TAKE, or with --recommended, shot ids (default: all)")]

# What a take id looks like (k001, v001, d001, k1234, ...): used to tell "approve SHOT TAKE
# --recommended" (a usage error) apart from "approve --recommended shotA shotB" (two shot ids).
_TAKE_ID_RE = re.compile(r"[kvd]\d{3,}")

# Validated by hand rather than left to typer's enum handling (see BreakdownConfig for
# where these same values are also enforced in film.yaml), so an unknown value always
# exits 2 with a plain message, regardless of how typer/click would report a bad choice.
_BREAKDOWN_MODES = ("auto", "scenes", "single", "agent")
_BREAKDOWN_PACES = ("sparse", "normal", "dense")

# One scripted blocker-fail review, used only by ACS_FAKE_BRAIN_FAIL to force a shot's
# first keyframe review to fail once (so tests can exercise revise/retake without a real brain).
_FAKE_BRAIN_BLOCKER_REVIEW = {
    "verdict": "fail",
    "checks": {},
    "problems": [{"severity": "blocker", "what": "forced failure (ACS_FAKE_BRAIN_FAIL)", "frames": []}],
    "summary": "",
}


def make_backend(project: Project):
    if env_flag("FAKE"):
        return FakeBackend()
    film = project.film
    return ComfyBackend(ComfyClient(film.comfy_url, timeout_s=film.job_timeout_s),
                        [project.root / "workflows", BUILTIN_DIR])


def make_brain(project: Project):
    if env_flag("FAKE_BRAIN"):
        fail_shot = env_value("FAKE_BRAIN_FAIL")
        reviews = {f"{fail_shot}/keyframe": [_FAKE_BRAIN_BLOCKER_REVIEW]} if fail_shot else None
        return FakeBrain(reviews=reviews)
    film = project.film
    root = project.root
    runner = ClaudeRunner(model=film.brain.model, timeout_s=film.brain.call_timeout_s,
                          log_dir=root / "brain/log", add_dirs=[root], effort=film.brain.effort)
    return ClaudeBrain(runner, film.brain)


def make_drafter(root: Path, film: Film) -> tuple[Drafter, ClaudeRunner | None]:
    """`ACS_FAKE_BRAIN=1` -> `(FakeDrafter(), None)`; else a real `ClaudeDrafter`
    over a fresh `ClaudeRunner`, confined to `<root>/brain/breakdown/staging` in agent
    mode. The runner is returned alongside the drafter (rather than only reachable
    through it) so the caller can print/report its usage even for a drafter type that
    doesn't expose one -- and print "brain: fake" when there isn't one at all."""
    if env_flag("FAKE_BRAIN"):
        return FakeDrafter(), None
    root = Path(root)
    runner = ClaudeRunner(model=film.brain.model, timeout_s=film.brain.call_timeout_s,
                          log_dir=root / "brain/breakdown/log", add_dirs=[root], effort=film.brain.effort)
    return ClaudeDrafter(runner, film.breakdown, root / "brain/breakdown/staging"), runner


def _dialogue_approved_line(shot_id: str, take_id: str, duration: float | None, warning: str | None) -> str:
    details = ([f"shot is now {duration:.2f} s"] if duration is not None else []) + ([warning] if warning else [])
    detail = "; ".join(details)
    base = f"[green]{shot_id}: approved dialogue {take_id}[/green]"
    return f"{base} ({detail})" if detail else base


def _outcomes_table(outcomes) -> Table:
    table = Table()
    for col in ("shot", "kind", "recommended", "flag", "reason"):
        table.add_column(col)
    for o in outcomes:
        table.add_row(o.shot_id, o.kind, o.recommended or "-", o.flag, o.reason)
    return table


def _write_and_report(project: Project, brain, result: DirectResult | None) -> None:
    stats = brain.runner.stats if isinstance(brain, ClaudeBrain) else None
    path = write_review_report(project, result=result, runner_stats=stats)
    console.print(f"report: {path}")
    console.print(_brain_usage_line(brain))


def _finish(project: Project, result: DirectResult, brain) -> None:
    console.print(_outcomes_table(result.outcomes))
    _write_and_report(project, brain, result)
    if result.stopped or result.takes_failed:
        raise typer.Exit(1)


def _warn_locations(project: Project) -> None:
    for w in project.location_warnings():
        console.print(f"[yellow]warning[/yellow] {w}")


def _direct(fn, path: Path, shots, seed, warn_locations: bool = False):
    project = _load(path)
    if warn_locations:
        _warn_locations(project)
    try:
        backend = make_backend(project)
        brain = make_brain(project)
        result = fn(project, backend, brain, shot_ids=shots or None, seed=seed, log=console.print)
    except (ProjectInvalid, PreflightError, ProjectError) as e:
        _fail(str(e))
    _finish(project, result, brain)


def _report(summary: RunSummary) -> None:
    for item in summary.done:
        console.print(f"[green]done[/green]    {item}")
    for shot, reason in summary.skipped:
        console.print(f"[yellow]skipped[/yellow] {shot}: {reason}")
    for shot, reason in summary.failed:
        console.print(f"[red]failed[/red]  {shot}: {reason}")
    if not summary.ok:
        raise typer.Exit(1)


def _generate(fn, path: Path, shots, takes: int, seed, warn_locations: bool = False):
    project = _load(path)
    if warn_locations:
        _warn_locations(project)
    try:
        summary = fn(project, make_backend(project), shot_ids=shots or None, takes=takes, seed=seed,
                     log=console.print)
    except (ProjectInvalid, PreflightError, ProjectError) as e:
        _fail(str(e))
    _report(summary)


@app.command(name="new")
@app.command(hidden=True)
def init(directory: str, title: str = "Untitled Film", blank: bool = False):
    """Start a new film project folder.

    It comes with an example bible and shot list.
    --blank skips the sample characters, location and shots, for a project meant to be
    filled in by a script breakdown instead."""
    from .settings import load_settings, place_new
    directory = place_new(directory, "film", Path.cwd(), load_settings()[0])
    try:
        init_project(directory, title, blank=blank)
    except ProjectError as e:
        _fail(str(e))
    if blank:
        # Nothing to add reference images to yet: the breakdown writes the bible stubs.
        console.print(f"Created {directory}. Write your screenplay in script.md, then run:")
        print_hint(console, hint("acs film breakdown", directory))
    else:
        console.print(f"Created {directory}. Draw reference sheets (or add your own images under bible/*/refs), "
                      "then validate:")
        print_hint(console, hint("acs film sheets draw", directory))
        print_hint(console, hint("acs film validate", directory))


@app.command()
def validate(project: ProjectOpt = Path(".")):
    """Check the project for mistakes."""
    p = _load(project)
    problems = p.validate()
    _warn_locations(p)
    if problems:
        _fail("\n".join(f"- {p}" for p in problems))
    console.print("[green]Project is valid.[/green]")


def _fmt_screen_s(seconds: float) -> str:
    return f"{seconds:.1f}"


def _breakdown_table(result: BreakdownResult, estimates_by_scene: dict) -> Table:
    table = Table()
    for col in ("scene", "heading", "status", "shots", "screen s", "est. render"):
        table.add_column(col)
    for sr in result.scenes:
        est = estimates_by_scene.get(sr.scene.id)
        table.add_row(
            sr.scene.id,
            sr.scene.heading,
            sr.status,
            str(est.shots) if est else "-",
            _fmt_screen_s(est.screen_s) if est else "-",
            fmt_minutes(est.render_min) if est else "-",
        )
    return table


def _breakdown_totals_line(estimates_by_scene: dict) -> str:
    shots = sum(e.shots for e in estimates_by_scene.values())
    screen_s = sum(e.screen_s for e in estimates_by_scene.values())
    render_min = sum(e.render_min for e in estimates_by_scene.values())
    return f"Total: {shots} shot(s), {_fmt_screen_s(screen_s)}s screen time, {fmt_minutes(render_min)} render"


@app.command()
def breakdown(
    project: ProjectOpt = Path("."),
    mode: Annotated[Optional[str], typer.Option(
        "--mode", help="auto (default), scenes, single, or agent")] = None,
    pace: Annotated[Optional[str], typer.Option(
        "--pace", help="sparse, normal (default), or dense")] = None,
    scene: Annotated[Optional[str], typer.Option(
        "--scene", help="Redo one scene only, e.g. s01, instead of the whole script")] = None,
    force: Annotated[bool, typer.Option(
        "--force", help="Re-ask scenes whose saved draft is already current")] = False,
    accept_outline: Annotated[bool, typer.Option(
        "--accept-outline",
        help="With --scene: draft against the changed scene outline instead of refusing")] = False,
):
    """Turn your script into scenes and shots.

    Writes new bible stubs and shots.yaml."""
    if mode is not None and mode not in _BREAKDOWN_MODES:
        _fail(f"--mode must be one of: {', '.join(_BREAKDOWN_MODES)}")
    if pace is not None and pace not in _BREAKDOWN_PACES:
        _fail(f"--pace must be one of: {', '.join(_BREAKDOWN_PACES)}")

    root = Path(project).resolve()
    try:
        film = load_film(root)
        drafter, brain_runner = make_drafter(root, film)
        result = run_breakdown(root, film, drafter, mode=mode, pace=pace, only_scene=scene,
                               force=force, accept_outline=accept_outline, log=console.print)
    except ProjectError as e:
        _fail(str(e))

    estimates_by_scene = dict(scene_estimates(result, film.breakdown.render_minutes))
    console.print(_breakdown_table(result, estimates_by_scene))
    console.print(_breakdown_totals_line(estimates_by_scene))
    for w in result.warnings:
        console.print(f"[yellow]warning[/yellow] {w}")

    usage_line = _brain_usage_line(brain_runner)
    report_path = write_breakdown_report(root, film, result, usage_line=usage_line)
    console.print(f"report: {report_path}")
    console.print(usage_line)

    if not result.ok:
        raise typer.Exit(1)


@app.command()
def keyframes(shots: ShotsArg = None, project: ProjectOpt = Path("."), takes: int = 1, seed: Optional[int] = None):
    """Generate keyframe stills for planned shots (or the named shots)."""
    _generate(run_keyframes, project, shots, takes, seed, warn_locations=True)


@app.command()
def videos(shots: ShotsArg = None, project: ProjectOpt = Path("."), takes: int = 1, seed: Optional[int] = None):
    """Animate approved keyframes into video clips."""
    _generate(run_videos, project, shots, takes, seed)


@app.command()
def review(
    shots: ShotsArg = None,
    project: ProjectOpt = Path("."),
    kind: KindOpt = None,
    all_takes: Annotated[bool, typer.Option(
        "--all-takes", help="Review every ok take, not just the latest")] = False,
    force: Annotated[bool, typer.Option(
        "--force", help="Re-review takes that already have a review")] = False,
):
    """Have the brain review existing takes."""
    if kind is not None and kind not in ("keyframe", "video"):
        _fail("--kind must be 'keyframe' or 'video'")
    p = _load(project)
    try:
        brain = make_brain(p)
        result = review_existing(p, brain, shot_ids=shots or None, kind=kind, all_takes=all_takes,
                                 force=force, log=console.print)
    except (ProjectInvalid, PreflightError, ProjectError) as e:
        _fail(str(e))
    _finish(p, result, brain)


@direct_app.command("keyframes")
def direct_keyframes_cmd(shots: ShotsArg = None, project: ProjectOpt = Path("."), seed: SeedOpt = None):
    """Generate keyframes, review them with the brain, and revise/retake within budget."""
    _direct(direct_keyframes, project, shots, seed, warn_locations=True)


@direct_app.command("videos")
def direct_videos_cmd(shots: ShotsArg = None, project: ProjectOpt = Path("."), seed: SeedOpt = None):
    """Animate approved keyframes, review them with the brain, and revise/retake within budget."""
    _direct(direct_videos, project, shots, seed)


@app.command()
def approve(
    shots: ApproveArg = None,
    project: ProjectOpt = Path("."),
    recommended: Annotated[bool, typer.Option(
        "--recommended",
        help="Approve each shot's recommended passing take; positionals are then shot ids, not SHOT TAKE"
    )] = False,
):
    """Approve a take for a shot.

    Use `approve SHOT TAKE` for a keyframe (k001), video (v001) or dialogue (d001) take. With --recommended, the
    positionals are shot ids (default: all shots)."""
    if recommended:
        if shots is not None and len(shots) == 2 and _TAKE_ID_RE.fullmatch(shots[1]):
            _fail("--recommended takes shot ids, not a take id; drop --recommended to approve one take")
        p = _load(project)
        shot_ids = shots or [s.id for s in p.shots]
        try:
            for shot_id in shot_ids:       # every id first: an unknown one approves nothing
                p.shot(shot_id)
        except ProjectError as e:
            _fail(str(e))
        outcomes = []
        for shot_id in shot_ids:
            dialogue_take = recommended_dialogue(p, p.shot(shot_id))
            if dialogue_take is not None:
                try:
                    duration, warning = approve_dialogue(p, shot_id, dialogue_take)
                except ProjectError as e:
                    console.print(f"[yellow]skipped[/yellow] {shot_id}: {e}")
                else:
                    console.print(_dialogue_approved_line(shot_id, dialogue_take, duration, warning))

            # Reload the shot: a dialogue approval just above may have changed its duration.
            pick = recommended_approval(p, p.shot(shot_id))
            if pick is None:
                kind, take_id, flag = current_pick(p, shot_id)
                console.print(f"[yellow]skipped[/yellow] {shot_id} keyframe/video: {flag}")
                outcomes.append(ShotOutcome(shot_id, kind, take_id, flag, ""))
                continue
            kind, take_id = pick
            try:
                state.approve(p, shot_id, take_id)
            except ProjectError as e:
                # One unapprovable shot (missing media, a take that no longer fits the
                # shot) must not abandon the shots after it.
                console.print(f"[yellow]skipped[/yellow] {shot_id}: {e}")
                outcomes.append(ShotOutcome(shot_id, kind, take_id, "skipped", str(e)))
                continue
            console.print(f"[green]{shot_id}: approved {kind} {take_id}[/green]")
            outcomes.append(ShotOutcome(shot_id, kind, take_id, "pass", "approved"))
        console.print(_outcomes_table(outcomes))
        console.print(f"report: {write_review_report(p)}")
        return

    if not shots or len(shots) != 2:
        _fail("usage: approve SHOT TAKE  (or: approve --recommended [SHOTS...])")
    shot, take = shots
    p = _load(project)
    if take.startswith("d"):
        try:
            duration, warning = approve_dialogue(p, shot, take)
        except ProjectError as e:
            _fail(str(e))
        console.print(_dialogue_approved_line(shot, take, duration, warning))
        return
    try:
        state.approve(p, shot, take)
    except ProjectError as e:
        _fail(str(e))
    console.print(f"[green]{shot}: approved {take}[/green] (status: {p.shot(shot).status.value})")


@app.command()
def status(project: ProjectOpt = Path(".")):
    """Show every shot and what to do next."""
    p = _load(project)
    table = Table()
    table.add_column("shot", no_wrap=True)
    table.add_column("scene")
    table.add_column("status", no_wrap=True)
    table.add_column("kf")
    table.add_column("kf ok")
    table.add_column("vid")
    table.add_column("vid ok")
    for s in p.shots:
        table.add_row(s.id, s.scene, s.status.value, str(len(p.list_takes(s.id, "keyframe"))),
                      s.approved.keyframe or "-", str(len(p.list_takes(s.id, "video"))), s.approved.video or "-")
    console.print(table)
    if p.film.sound.enabled:
        from .sound.status import sound_summary, summary_line

        s = sound_summary(p)
        console.print(summary_line(s))
        console.print(f"sound next: {s.next}")
    from .stages import next_step

    ns = next_step(p)
    console.print(f"next: {ns.command}" if ns.command else f"needs you: {ns.why}" if ns.needs_you else
                  f"blocked: {ns.why}" if ns.stage else "all done", soft_wrap=True)


@app.command()
def export(project: ProjectOpt = Path(".")):
    """Export the film for DaVinci Resolve.

    Writes export/timeline.fcpxml and export/contact_sheet.png."""
    p = _load(project)
    blocking, warnings = split_export_problems(p.validate())
    if blocking:
        _fail("\n".join(f"- {prob}" for prob in blocking))
    for w in warnings:
        console.print(f"[yellow]warning[/yellow] {w}")
    for line in stale_warnings(p):
        console.print(f"[yellow]warning:[/yellow] {escape(line)}", soft_wrap=True)
    try:
        r = write_timeline_with_sound(p)
        console.print(f"timeline:      {r.path}")
        console.print(f"contact sheet: {write_contact_sheet(p, picks=keyframe_picks(p))}")
    except (ProjectError, MediaError) as e:
        _fail(str(e))
    if r.sound is not None:
        from .sound.mix import SOUND_BROKEN

        for note in r.sound.notes:
            if note.startswith(SOUND_BROKEN):
                rest = escape(note[len(SOUND_BROKEN):])
                console.print(f"[yellow]sound.yaml has problems — sound left off the export{rest}[/yellow]")
            else:
                console.print(f"[yellow]{escape(note)}[/yellow]")
        if r.sound.clips:
            n_a = sum(c.kind == "ambience" for c in r.sound.clips)
            console.print(f"sound: {n_a} ambience, {len(r.sound.clips) - n_a} effects in export/sound")
        if r.sound.left_out:
            console.print(f"sound left out: {', '.join(r.sound.left_out)}")


@app.command()
def bench(config: Annotated[Path, typer.Argument(help="Benchmark config file")] = Path("bench/bench.yaml")):
    """Time candidate model configs on this machine.

    Writes bench/report.md."""
    import yaml
    from .bench import run_bench, validate_config, BenchConfigError

    if not config.exists():
        _fail(f"bench config not found: {config}")
    try:
        cfg = yaml.safe_load(config.read_text())
    except yaml.YAMLError as e:
        _fail(f"invalid YAML in {config}: {e}")
    problems = validate_config(cfg)
    if problems:
        _fail("\n".join(f"- {prob}" for prob in problems))

    if env_flag("FAKE"):
        backend, probe = FakeBackend(), None
    else:
        client = ComfyClient(cfg.get("comfy_url", "http://127.0.0.1:8188"), timeout_s=3 * 3600)
        backend, probe = ComfyBackend(client, [config.parent / "workflows", BUILTIN_DIR]), client.memory_used_gb
        template_problems = backend.check(sorted({c["template"] for c in cfg["configs"]}))
        if template_problems:
            _fail("\n".join(f"- {p.message}" for p in template_problems))
    report = config.parent / "report.md"
    try:
        run_bench(config, backend, mem_probe=probe, log=console.print, cfg=cfg,
                 report_path=report, ceiling_minutes=cfg.get("ceiling_minutes", 30))
    except BenchConfigError as e:
        _fail(str(e))
    console.print(f"report: {report}")
