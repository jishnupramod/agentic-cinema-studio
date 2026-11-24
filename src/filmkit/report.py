"""Human-readable Markdown review report: what to approve, what failed and why.

Everything here is derived from files on disk (take sidecars, review sidecars) via
`director.attempts_for` / `director.recommend`, so the report can be regenerated at
any time — not only right after a run — and regenerating it without any change on
disk produces byte-identical output. `result` / `runner_stats` only add an optional
run-summary block on top of that; `shot_report` itself needs neither.

`keyframe_picks` is the one function the export layer is allowed to consume (via the
CLI, which wires it into `export.contact_sheet.write_contact_sheet`): the engine
(`contact_sheet.py`) must never import this module or `director`/`brain` directly.
"""

from __future__ import annotations

from pathlib import Path

from .brain import Attempt, Problem
from .director import DirectResult, attempts_for, recommend, take_budget, takes_used
from .models import Shot
from .project import Project, atomic_write_text

KINDS = ("keyframe", "video")


# --- shot_report -----------------------------------------------------------------

def shot_report(project: Project, shot_id: str) -> dict:
    """Everything needed to render one shot's section of the review report,
    derived from files only (no `DirectResult` needed).

    Returns `{"shot_id", "shot", "flag", "kinds": {"keyframe": {...}, "video": {...}}}`
    where each kind's dict is `{"kind", "recommended", "flag", "attempts"}` from
    `recommend(attempts_for(...))`, with a `needs_you` flag refined against the
    take budget: no passing take and the budget is used up -> stays `needs_you`;
    no passing take but budget remains -> `in_progress` (the director loop would
    still make progress on its own; no human is needed yet).

    The shot's own `flag` is that of its furthest-along kind with any attempts
    (video, then keyframe — video only exists once a human has approved a
    keyframe, so it is the more relevant one to surface), or the literal string
    `"no takes yet"` when neither kind has been attempted at all.
    """
    shot = project.shot(shot_id)
    kinds = {kind: _kind_report(project, shot, kind) for kind in KINDS}
    return {"shot_id": shot_id, "shot": shot, "flag": _overall_flag(kinds), "kinds": kinds}


def _kind_report(project: Project, shot: Shot, kind: str) -> dict:
    attempts = attempts_for(project, shot.id, kind)
    take_id, flag = recommend(attempts)
    if attempts and flag == "needs_you" and _more_takes_are_coming(project, shot, kind):
        flag = "in_progress"
    return {"kind": kind, "recommended": take_id, "flag": flag, "attempts": attempts}


def _more_takes_are_coming(project: Project, shot: Shot, kind: str) -> bool:
    """Whether the director loop would still make progress on this shot/kind by itself.

    A chained keyframe (`start_from: previous_shot`) is generated once and never
    revised or retaken — there is no wording to change — so however much budget is
    left, no retake is coming and a failed one needs a human now.
    """
    if kind == "keyframe" and shot.start_from == "previous_shot":
        return False
    return takes_used(project, shot, kind) < take_budget(project, kind)


def _overall_flag(kinds: dict) -> str:
    for kind in reversed(KINDS):   # video before keyframe
        if kinds[kind]["attempts"]:
            return kinds[kind]["flag"]
    return "no takes yet"


def current_pick(project: Project, shot_id: str) -> tuple[str, str | None, str]:
    """`(kind, recommended take, flag)` for the furthest-along kind with any attempts
    (video, then keyframe), or `("-", None, "no takes yet")` when the shot has none.

    This is what a caller shows for a shot it did not act on (`approve --recommended`
    lists every skipped shot this way), so the kind/flag ordering lives here with the
    rest of the report's rules rather than in the CLI.
    """
    kinds = shot_report(project, shot_id)["kinds"]
    for kind in reversed(KINDS):   # video before keyframe
        if kinds[kind]["attempts"]:
            return kind, kinds[kind]["recommended"], kinds[kind]["flag"]
    return "-", None, "no takes yet"


# --- keyframe_picks (for export.contact_sheet) ------------------------------------

def keyframe_picks(project: Project) -> dict[str, tuple[str | None, str]]:
    """Recommended keyframe take (and flag) for every shot that has keyframe takes,
    for `export.contact_sheet.write_contact_sheet`'s verdict marks. A shot with no
    keyframe takes at all is left out of the result."""
    picks: dict[str, tuple[str | None, str]] = {}
    for shot in project.shots:
        attempts = attempts_for(project, shot.id, "keyframe")
        if attempts:
            picks[shot.id] = recommend(attempts)
    return picks


# --- write_review_report -----------------------------------------------------------

def write_review_report(project: Project, result: DirectResult | None = None, runner_stats=None) -> Path:
    """Write `export/review_report.md` atomically and return its path."""
    blocks = ["# Review report"]
    summary = _run_summary_block(result, runner_stats)
    if summary:
        blocks.append(summary)
    this_run = _this_run_block(result)
    if this_run:
        blocks.append(this_run)
    for shot in project.shots:
        blocks.append(_shot_block(project, shot.id))

    out = project.root / "export/review_report.md"
    atomic_write_text(out, "\n\n".join(blocks) + "\n")
    return out


def _run_summary_block(result: DirectResult | None, runner_stats) -> str | None:
    if result is None:
        return None
    lines = [
        "## Run summary",
        f"- Takes generated: {result.takes_generated}",
        f"- Reviews made: {result.reviews_made}",
        f"- Retake minutes: {result.retry_seconds / 60:.1f}",
    ]
    if result.stopped:
        lines.append(f"- Stopped: {result.stopped}")
    stats_line = _runner_stats_line(runner_stats)
    if stats_line:
        lines.append(stats_line)
    return "\n".join(lines)


def _this_run_block(result: DirectResult | None) -> str | None:
    """One row per outcome of the run just finished, carrying each outcome's `reason`.

    The reason is the only place the loop says why it stopped short of a pass — "retry
    time cap reached", "nothing new to try", a brain error — and a shot section derived
    from files alone cannot know it. Omitted (like the run summary) when the report is
    regenerated without a run, so a file-derived report stays byte-identical.
    """
    if result is None or not result.outcomes:
        return None
    rows = [
        "## This run",
        "| shot | kind | recommended | flag | reason |",
        "|---|---|---|---|---|",
    ]
    for o in result.outcomes:
        rows.append(f"| {o.shot_id} | {o.kind} | {o.recommended or '-'} | {o.flag} | {_cell(o.reason)} |")
    return "\n".join(rows)


def _cell(text: str) -> str:
    """Make `text` safe to put in a Markdown table cell. A reason can be a brain error
    message, which may run to several lines or contain a `|` — either would break the
    table apart in every viewer."""
    return " ".join(text.split()).replace("|", "\\|")


def _runner_stats_line(runner_stats) -> str | None:
    """`runner_stats` is duck-typed (`calls`, `turns`, `seconds`, `input_tokens`,
    `output_tokens`, `cost_usd`); both the object itself and any of its fields may
    be `None` or missing, so every value falls back to 0/0.0 rather than crashing."""
    if runner_stats is None:
        return None
    calls = getattr(runner_stats, "calls", None) or 0
    turns = getattr(runner_stats, "turns", None) or 0
    seconds = getattr(runner_stats, "seconds", None) or 0.0
    input_tokens = getattr(runner_stats, "input_tokens", None) or 0
    output_tokens = getattr(runner_stats, "output_tokens", None) or 0
    cost_usd = getattr(runner_stats, "cost_usd", None) or 0.0
    return (f"- Brain: {calls} call(s), {turns} turn(s), {seconds:.1f}s, "
            f"{input_tokens} in / {output_tokens} out tokens, ${cost_usd:.2f}")


def _shot_block(project: Project, shot_id: str) -> str:
    report = shot_report(project, shot_id)
    flag = report["flag"]
    header = f"## {shot_id} — {flag}"
    if flag == "no takes yet":
        return header

    shot = report["shot"]
    blocks = [header, shot.action]
    for kind in KINDS:
        kind_block = _kind_block(project, shot_id, report["kinds"][kind])
        if kind_block:
            blocks.append(kind_block)
    return "\n\n".join(blocks)


def _kind_block(project: Project, shot_id: str, kind_report: dict) -> str | None:
    attempts: list[Attempt] = kind_report["attempts"]
    if not attempts:
        return None
    kind, take_id, flag = kind_report["kind"], kind_report["recommended"], kind_report["flag"]

    parts = [f"**{kind.capitalize()}**", f"Recommended: {take_id}"]
    if flag == "pass":
        parts.append(f"```\nacs film approve -p {project.root} {shot_id} {take_id}\n```")

    recommended_attempt = next((a for a in attempts if a.take_id == take_id), None)
    if recommended_attempt and recommended_attempt.review and recommended_attempt.review.problems:
        parts.append("\n".join(_problem_line(p) for p in recommended_attempt.review.problems))

    if kind == "video":
        note = _restructuring_note(project, shot_id, take_id)
        if note:
            parts.append(note)

    parts.append("\n".join(["Tried:"] + [_tried_line(project, shot_id, a) for a in attempts]))
    return "\n\n".join(parts)


def _problem_line(problem: Problem) -> str:
    frames = f" ({', '.join(problem.frames)})" if problem.frames else ""
    return f"- [{problem.severity}] {problem.what}{frames}"


def _tried_line(project: Project, shot_id: str, attempt: Attempt) -> str:
    take = project.read_take(shot_id, attempt.take_id)
    verdict = attempt.review.verdict if attempt.review else "unreviewed"
    return f"- {attempt.take_id} → {attempt.prompt} → {verdict} → {take.rationale or ''}"


def _restructuring_note(project: Project, shot_id: str, take_id: str) -> str | None:
    """Warn that approving this take would rewrite the shot in shots.yaml.

    Only about changes that are still pending: once the take is approved the shot
    already carries them, and repeating the warning would suggest a second change
    that is never going to happen.
    """
    take = project.read_take(shot_id, take_id)
    overrides = take.overrides
    if overrides is None:
        return None

    shot = project.shot(shot_id)
    parts = []
    if overrides.duration is not None and overrides.duration != shot.duration:
        parts.append(f"shortens the shot from {_fmt_seconds(shot.duration)} to {_fmt_seconds(overrides.duration)}")
    if overrides.end_frame == "hold" and shot.end_frame != "hold":
        parts.append("holds the end frame")
    if not parts:
        return None
    return f"{take_id} " + " and ".join(parts) + "; approving it updates shots.yaml"


def _fmt_seconds(value: float) -> str:
    return f"{value:g} s"
