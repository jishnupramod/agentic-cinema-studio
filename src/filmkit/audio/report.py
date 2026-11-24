"""Human-readable Markdown dialogue report: what was spoken, which take is recommended
and why, and what approving it will do to the shot's length.

Everything except the (optional) run summary is derived from files on disk (`shots.yaml`,
voice specs, dialogue take sidecars) via `lines_by_speaker` / `attempts_for_line` /
`recommend_line`, so the report can be regenerated at any time and, without any change on
disk, comes out byte-identical. `result` only adds the run-summary block on top of that.
"""

from __future__ import annotations

from pathlib import Path

from ..models import Shot
from ..project import Project, ProjectError, atomic_write_text
from .approve import TAKE_LENGTH_UNKNOWN, approval_effect
from .direct import DialogueResult, attempts_for_line, line_status, recommend_line
from .lines import DialogueLine
from .takes import DialogueTake
from .voices import VoiceSpec, lines_by_speaker, load_voice, voice_ready


# --- write_dialogue_report -----------------------------------------------------------

def write_dialogue_report(project: Project, result: DialogueResult | None = None) -> Path:
    """Write `export/dialogue_report.md` atomically and return its path."""
    blocks = ["# Dialogue report"]

    summary = _run_summary_block(result)
    if summary:
        blocks.append(summary)

    voices = _voices_block(project)
    if voices:
        blocks.append(voices)

    for shot in project.shots:
        block = _shot_block(project, shot)
        if block:
            blocks.append(block)

    out = project.root / "export/dialogue_report.md"
    atomic_write_text(out, "\n\n".join(blocks) + "\n")
    return out


def _run_summary_block(result: DialogueResult | None) -> str | None:
    if result is None:
        return None
    lines = [
        "## Run summary",
        f"- Takes generated: {result.takes_generated}",
        f"- Takes failed: {result.takes_failed}",
    ]
    if result.stopped:
        lines.append(f"- Stopped: {_cell(result.stopped)}")
    return "\n".join(lines)


# --- voices section --------------------------------------------------------------------

def _voices_block(project: Project) -> str | None:
    speakers = lines_by_speaker(project)
    if not speakers:
        return None
    lines = ["## Voices"] + [_voice_line(project, cid) for cid in speakers]
    return "\n".join(lines)


def _voice_line(project: Project, cid: str) -> str:
    try:
        spec = load_voice(project.root, cid)
        problem = voice_ready(project.root, cid)
    except ProjectError as e:
        return f"- {cid} — {_cell(str(e))}"
    source = spec.source if spec else "-"
    instruct = spec.instruct if spec and spec.instruct else "(none)"
    approved = spec.approved if spec and spec.approved else "-"
    status = "ready" if problem is None else _cell(problem)
    return f"- {cid} — source: {source}, instruct: {_cell(instruct)}, approved: {approved}, {status}"


# --- one shot's section ------------------------------------------------------------------

def _shot_info(project: Project, shot: Shot) -> dict:
    """Everything needed to render one shot's section, derived from files only. Shares
    `line_status` with the dialogue loop's own `_plan`, so the report never disagrees with
    `acs film dialogue` about whether a shot is skipped and why (including a malformed
    `voice.yaml`, which `line_status` turns into a reason instead of raising)."""
    status = line_status(project, shot)
    if status.reason is not None:
        return {"line": status.line, "spec": status.spec, "flag": "skipped", "reason": status.reason,
                "recommended": None, "attempts": []}

    line = status.line
    attempts = attempts_for_line(project.root, shot.id, line, status.vhash,
                                 status.spec.engine or project.film.audio.engine)
    approved = shot.approved.dialogue
    if approved and any(a.take_id == approved and a.outcome == "ok" for a in attempts):
        return {"line": line, "spec": status.spec, "flag": "approved", "reason": "",
                "recommended": approved, "attempts": attempts}

    take_id, flag, reason = recommend_line(attempts)
    return {"line": line, "spec": status.spec, "flag": flag, "reason": reason,
            "recommended": take_id, "attempts": attempts}


def _shot_block(project: Project, shot: Shot) -> str | None:
    if not shot.dialogue:
        return None
    info = _shot_info(project, shot)
    line: DialogueLine | None = info["line"]

    parts = [f"## {shot.id} — {info['flag']}"]
    if line is not None:
        text = f'Line: "{line.text}"' + (f" ({line.delivery})" if line.delivery else "")
        parts.append(f"Speaker: {line.speaker_id}\n\n{text}")
    else:
        parts.append(f"Line: {shot.dialogue}")

    recommended = info["recommended"]
    attempts: list[DialogueTake] = info["attempts"]
    delivery = _delivery_block(line, info["spec"], attempts, recommended)
    if delivery:
        parts.append(delivery)

    if info["reason"]:
        parts.append(_cell(info["reason"]))

    if recommended:
        rec_block = f"Recommended: {recommended}"
        if info["flag"] == "pass":
            rec_block += f"\n\n```\nacs film approve -p {project.root} {shot.id} {recommended}\n```"
        parts.append(rec_block)

    if attempts:
        parts.append(_tried_table(attempts))

    duration_line = _duration_line(project, shot, info["flag"], attempts, recommended)
    if duration_line:
        parts.append(duration_line)

    return "\n\n".join(parts)


# --- what became of the delivery hint --------------------------------------------------

def _delivery_block(line: DialogueLine | None, spec: VoiceSpec | None, attempts: list[DialogueTake],
                    recommended: str | None) -> str | None:
    """How the recommended take (else the latest one) used the line's delivery hint: the
    engine words sent, and the phrases the engine had no word for. Takes recorded before
    this was kept say nothing. A cloned voice never sends a hint, and says so."""
    if line is None or not line.delivery:
        return None
    if spec is not None and spec.source == "clone":
        return "delivery hint ignored for cloned voices"
    if not attempts:
        return None
    take = next((a for a in attempts if a.take_id == recommended), attempts[-1])
    lines = []
    if take.delivery_applied:
        lines.append(f"delivery: {_cell(take.delivery_applied)} applied")
    if take.delivery_ignored:
        phrases = ", ".join(f"'{_cell(p)}'" for p in take.delivery_ignored)
        lines.append(f"delivery {phrases} not supported by this voice engine — recorded only")
    return "\n\n".join(lines) or None


# --- the "Tried" table -------------------------------------------------------------------

def _tried_table(attempts: list[DialogueTake]) -> str:
    rows = [
        "Tried:",
        "| take | seed | duration | wer | verdict | reasons | transcript |",
        "|---|---|---|---|---|---|---|",
    ]
    rows.extend(_tried_row(a) for a in attempts)
    return "\n".join(rows)


def _tried_row(take: DialogueTake) -> str:
    seed = take.seed if take.seed is not None else "-"
    duration = f"{take.duration:.2f}" if take.duration is not None else "-"
    wer = f"{take.wer:.2f}" if take.wer is not None else "-"
    verdict = "failed" if take.outcome == "failed" else (take.verdict or "unchecked")
    reasons = list(take.reasons)
    if take.outcome == "failed" and take.error:
        reasons = [take.error] + reasons
    reasons_cell = "; ".join(reasons) if reasons else "-"
    transcript = take.transcript or "-"
    return (f"| {take.take_id} | {seed} | {duration} | {wer} | {verdict} | "
            f"{_cell(reasons_cell)} | {_cell(transcript)} |")


# --- what approving the recommended take would do -----------------------------------------

def _duration_line(project: Project, shot: Shot, flag: str, attempts: list[DialogueTake],
                    recommended: str | None) -> str | None:
    """What approving the recommended take will do to the shot's length (the same
    `approval_effect` `approve` applies), or, once approved, the shot's length."""
    if flag == "approved":
        return f"approved: shot is {_fmt_seconds(shot.duration)}"
    if not recommended:
        return None
    take = next((a for a in attempts if a.take_id == recommended), None)
    if take is None:
        return None

    effect = approval_effect(project, shot, take.duration)
    if not effect.length_known:
        return TAKE_LENGTH_UNKNOWN
    overrun = (f"line runs past the shot by {_fmt_seconds(effect.overrun)}"
               if effect.overrun is not None else None)
    if effect.duration is not None:
        sets = f"approving sets the shot to {_fmt_seconds(effect.duration)} (now {_fmt_seconds(shot.duration)})"
        return f"{sets} — {overrun}" if overrun else sets
    return overrun


def _fmt_seconds(value: float) -> str:
    return f"{value:g} s"


def _cell(text: str) -> str:
    """Make `text` safe to put in a Markdown table cell or a one-line paragraph. A reason or
    transcript may run to several lines or contain a `|`, either of which would break a
    table (or read oddly as a paragraph) in every viewer."""
    return " ".join(text.split()).replace("|", "\\|")
