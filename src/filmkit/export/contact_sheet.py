from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from ..project import Project

THUMB_W, LABEL_H = 320, 24

# Verdict mark shown next to a shot's label, keyed by the flag half of a
# `report.keyframe_picks()` entry. Any other flag (e.g. "skipped") gets no mark.
_FLAG_MARKS = {"pass": "PASS", "needs_you": "FAIL", "unreviewed": "?"}


def _keyframe_path(project: Project, shot, recommended: str | None = None) -> Path | None:
    """The keyframe image to show for `shot`: an approved keyframe always wins;
    otherwise the `recommended` take's file if one is given and actually exists
    on disk; otherwise the latest ok keyframe take (today's behaviour)."""
    if shot.approved.keyframe:
        return project.take_file(shot.id, shot.approved.keyframe)
    ok = [t for t in project.list_takes(shot.id, "keyframe") if t.outcome == "ok" and t.file]
    if recommended:
        match = next((t for t in ok if t.take_id == recommended), None)
        if match:
            path = project.take_dir(shot.id, "keyframe") / match.file
            if path.exists():
                return path
    return project.take_dir(shot.id, "keyframe") / ok[-1].file if ok else None


def _label(shot, pick: tuple[str | None, str] | None) -> str:
    """The caption under a shot's thumbnail: id, status, `✓` when a keyframe is
    approved, and — from `pick` — the recommended take's verdict mark.

    The verdict mark is dropped when the thumbnail is showing an approved keyframe
    that isn't the recommended take: the mark describes the recommendation, and putting
    it under a different image would label the wrong picture. The `✓` is never dropped:
    "a human approved this" is the most important thing a sheet can say about a shot.
    """
    base = f"{shot.id} [{shot.status.value}] {'✓' if shot.approved.keyframe else ' '}"
    if pick is None or not pick[0]:
        return base
    recommended, flag = pick
    if shot.approved.keyframe and shot.approved.keyframe != recommended:
        return base
    mark = _FLAG_MARKS.get(flag, "")
    return f"{base} {mark}" if mark else base


def write_contact_sheet(
    project: Project, columns: int = 4, picks: dict[str, tuple[str | None, str]] | None = None
) -> Path:
    """Write the contact sheet. `picks`, when given, maps shot id -> (recommended
    keyframe take id or None, flag) as produced by `report.keyframe_picks`; it adds a
    verdict mark to each shot's label and lets the recommended (not yet approved)
    keyframe stand in for the thumbnail. `picks=None` behaves exactly as before this
    parameter existed."""
    film = project.film
    thumb_h = round(THUMB_W * film.height / film.width)
    cell_h = thumb_h + LABEL_H
    rows = max(1, -(-len(project.shots) // columns))
    sheet = Image.new("RGB", (columns * THUMB_W, rows * cell_h), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    for i, shot in enumerate(project.shots):
        x, y = (i % columns) * THUMB_W, (i // columns) * cell_h
        pick = picks.get(shot.id) if picks else None
        recommended = pick[0] if pick else None
        label = _label(shot, pick)
        src = _keyframe_path(project, shot, recommended)
        if src and src.exists():
            sheet.paste(Image.open(src).convert("RGB").resize((THUMB_W, thumb_h)), (x, y))
        else:
            draw.rectangle([x + 2, y + 2, x + THUMB_W - 3, y + thumb_h - 3], outline=(90, 90, 90))
            draw.text((x + 12, y + thumb_h // 2), "no keyframe", fill=(140, 140, 140))
        draw.text((x + 6, y + thumb_h + 5), label, fill=(230, 230, 230))
    out = project.root / "export/contact_sheet.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out
