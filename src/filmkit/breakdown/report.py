"""Human-readable Markdown breakdown report: what was drafted per scene, why each
shot exists, the dialogue notes, what rendering will cost, what a scene redo kept
or replaced, which new bible entries need attention, and what failed.

Everything here is derived from a single `BreakdownResult` (plus the `Film` config
for render-time estimation), so regenerating the report from the same inputs is
byte-identical -- no timestamps, no unstable ordering. Nothing here calls an LLM
or imports `filmkit.brain`.
"""

from __future__ import annotations

from pathlib import Path

from ..models import Film, RenderMinutes
from ..project import atomic_write_text
from .assemble import AssembleResult
from .draft import ShotDraft
from .estimate import Estimate, estimate, fmt_minutes
from .run import BreakdownResult, SceneResult

_BIBLE_REMINDER = (
    "Edit the tokens, then run `acs film sheets draw` to draw reference sheets (or add your own images under "
    "bible/…/refs/). Characters need one before keyframes."
)


def scene_estimates(result: BreakdownResult, minutes: RenderMinutes) -> list[tuple[str, Estimate]]:
    """`(scene id, Estimate)` for every drafted or reused scene, in `result.scenes`
    order. Failed scenes (no shots) are left out."""
    out: list[tuple[str, Estimate]] = []
    for sr in result.scenes:
        if sr.status not in ("drafted", "reused"):
            continue
        out.append((sr.scene.id, estimate([shot.duration for shot in sr.shots], minutes)))
    return out


def write_breakdown_report(
    root: Path, film: Film, result: BreakdownResult, usage_line: str | None = None
) -> Path:
    """Write `export/breakdown_report.md` atomically and return its path."""
    root = Path(root)
    estimates = scene_estimates(result, film.breakdown.render_minutes)
    estimates_by_scene = dict(estimates)
    shot_ids_by_scene = _final_shot_ids(result)

    blocks = [f"# Breakdown — {film.title}"]
    blocks.append("\n".join(_summary_lines(result, usage_line)))
    blocks.append(_totals_block(estimates))
    if result.warnings:
        blocks.append(_warnings_block(result.warnings))
    for sr in result.scenes:
        blocks.append(
            _scene_block(sr, estimates_by_scene.get(sr.scene.id), shot_ids_by_scene.get(sr.scene.id, []), result.assembled)
        )
    bible_block = _new_bible_block(result)
    if bible_block:
        blocks.append(bible_block)
    blocks.append(_next_steps_block(result))

    out = root / "export" / "breakdown_report.md"
    atomic_write_text(out, "\n\n".join(blocks) + "\n")
    return out


# --- summary / totals / warnings --------------------------------------------------


def _summary_lines(result: BreakdownResult, usage_line: str | None) -> list[str]:
    lines = [f"- Mode: {result.mode}", f"- Pace: {result.pace}"]
    if result.ok:
        lines.append("- Outcome: written")
    else:
        why = _not_written_reason(result)
        lines.append(f"- Outcome: not written — {why}" if why else "- Outcome: not written")
    if usage_line:
        lines.append(f"- Usage: {usage_line}")
    return lines


def _not_written_reason(result: BreakdownResult) -> str | None:
    failed = [sr.scene.id for sr in result.scenes if sr.status == "failed"]
    if failed:
        return f"scene(s) failed: {', '.join(failed)}"
    if result.stopped:
        return result.stopped
    if result.warnings:
        return result.warnings[0]
    return None


def _sum_estimates(estimates: list[tuple[str, Estimate]]) -> Estimate:
    return Estimate(
        shots=sum(e.shots for _, e in estimates),
        screen_s=sum(e.screen_s for _, e in estimates),
        render_min=sum(e.render_min for _, e in estimates),
    )


def _totals_block(estimates: list[tuple[str, Estimate]]) -> str:
    total = _sum_estimates(estimates)
    return "\n".join(
        [
            "## Totals",
            "",
            f"- Shots: {total.shots}",
            f"- Screen time: {_fmt_screen_time(total.screen_s)}",
            f"- Estimated render time: {fmt_minutes(total.render_min)}",
            "",
            "Estimate covers one keyframe and one video take per shot; retakes are extra.",
        ]
    )


def _warnings_block(warnings: list[str]) -> str:
    return "\n".join(["## Warnings", ""] + [f"- {_cell(w)}" for w in warnings])


# --- per-scene ----------------------------------------------------------------


def _scene_block(
    sr: SceneResult,
    est: Estimate | None,
    shot_ids: list[str],
    assembled: AssembleResult | None,
) -> str:
    header = f"## {sr.scene.id}" + (f" — {sr.scene.heading}" if sr.scene.heading else "")
    parts = [header]
    if sr.scene.summary:
        parts.append(sr.scene.summary)

    if sr.status == "failed":
        parts.append(f"Status: failed: {sr.reason}")
        return "\n\n".join(parts)

    parts.append(f"Status: {sr.status}")

    if est is not None:
        parts.append(
            f"Estimate: {est.shots} shot(s), {_fmt_screen_time(est.screen_s)} screen time, "
            f"{fmt_minutes(est.render_min)} render time"
        )

    parts.append(_shot_table(sr.shots, shot_ids))

    if assembled is not None and (assembled.kept or assembled.removed):
        kept = ", ".join(assembled.kept) if assembled.kept else "none"
        removed = ", ".join(assembled.removed) if assembled.removed else "none"
        parts.append(f"Kept: {kept}\nReplaced: {removed}")

    return "\n\n".join(parts)


def _shot_table(shots: list[ShotDraft], shot_ids: list[str]) -> str:
    rows = [
        "| # | s | characters | camera | action | dialogue | why |",
        "|---|---|---|---|---|---|---|",
    ]
    for shot_id, shot in zip(shot_ids, shots):
        characters = _cell(", ".join(shot.characters))
        camera = _cell(shot.camera)
        action = _cell(shot.action)
        dialogue = _cell(shot.dialogue) if shot.dialogue else ""
        why = _cell(shot.why)
        rows.append(
            f"| {shot_id} | {_fmt_num(shot.duration)} | {characters} | {camera} | {action} | {dialogue} | {why} |"
        )
    return "\n".join(rows)


def _final_shot_ids(result: BreakdownResult) -> dict[str, list[str]]:
    """Final shot id per scene's shots, in order: `assembled.written` mapped onto
    each scene's shots in `result.scenes` order when assembled, else the 1-based
    position within the scene."""
    ids_by_scene: dict[str, list[str]] = {}
    if result.assembled is None:
        for sr in result.scenes:
            ids_by_scene[sr.scene.id] = [str(i) for i in range(1, len(sr.shots) + 1)]
        return ids_by_scene

    cursor = iter(result.assembled.written)
    for sr in result.scenes:
        ids_by_scene[sr.scene.id] = [next(cursor) for _ in sr.shots]
    return ids_by_scene


# --- new bible entries / next steps --------------------------------------------


def _new_bible_block(result: BreakdownResult) -> str | None:
    assembled, outline = result.assembled, result.outline
    if assembled is None or outline is None:
        return None
    if not assembled.new_characters and not assembled.new_locations:
        return None

    chars_by_id = {c.id: c for c in outline.characters}
    locs_by_id = {loc.id: loc for loc in outline.locations}

    lines = ["## New bible entries", ""]
    for cid in assembled.new_characters:
        tokens = chars_by_id[cid].tokens if cid in chars_by_id else ""
        lines.append(f"- character `{cid}`: {tokens}")
    for lid in assembled.new_locations:
        tokens = locs_by_id[lid].tokens if lid in locs_by_id else ""
        lines.append(f"- location `{lid}`: {tokens}")
    lines.append("")
    lines.append(_BIBLE_REMINDER)
    return "\n".join(lines)


def _next_steps_block(result: BreakdownResult) -> str:
    """What to do next. Once a shot list exists a whole-film re-run is refused, so a
    written run only ever offers a one-scene redraft (a new pace included); a run that
    wrote nothing says what to fix instead of sending the reader to a shot list that
    was never assembled."""
    if not result.ok:
        steps = [
            "- Nothing was written: `shots.yaml` and `bible/` are unchanged.",
            "- Fix what Outcome and Warnings above name — the script, a bible entry, or "
            "`film.yaml`'s `breakdown:` limits — then run `acs film breakdown` again.",
        ]
    else:
        steps = [
            "- Run `acs film sheets draw` for reference sheets of the new characters and locations, "
            "then `acs film sheets approve --recommended`.",
            "- Run `acs film validate` to check the assembled shot list.",
            "- Redraft one scene with `--scene sNN`, at another pace if you want: "
            "`--scene sNN --pace sparse|normal|dense`.",
            "- A redraft replaces that scene's untouched `planned` shots, so hand edits to "
            "those are lost; a shot with a take, or past `planned`, is kept.",
        ]
    return "\n".join(["## Next steps", ""] + steps)


# --- formatting helpers ---------------------------------------------------------


def _fmt_screen_time(seconds: float) -> str:
    total = max(0, round(seconds))
    minutes, secs = divmod(total, 60)
    return f"{minutes}:{secs:02d}"


def _fmt_num(value: float) -> str:
    return f"{value:g}"


def _cell(text: str) -> str:
    """Make `text` safe to put in a Markdown table cell: collapse whitespace
    (including newlines) and escape `|`, which would otherwise break the row."""
    return " ".join(text.split()).replace("|", "\\|")
