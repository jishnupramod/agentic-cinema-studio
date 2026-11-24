"""What a `acs film sheets draw` run made: a contact sheet of every candidate (export/sheets.png) and a report of
the brain's recommendations with the commands to approve (export/sheets_report.md)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from ..project import Project, atomic_write_text
from ..sheets import SheetOutcome, cli_arg, list_records, sheets_dir

THUMB_W, LABEL_H, HEADER_H, PAD = 320, 24, 28, 12
PICK_COLOUR, FAIL_COLOUR = (255, 196, 0), (90, 90, 90)


def write_sheets_contact(project: Project, outcomes: list[SheetOutcome]) -> Path:
    fw, fh = project.film.keyframe_size()
    thumb_h = max(1, round(THUMB_W * fh / fw))
    cols = max((len(o.drawn) for o in outcomes), default=1) or 1
    row_h = HEADER_H + thumb_h + LABEL_H + PAD
    sheet = Image.new("RGB", (PAD + cols * (THUMB_W + PAD), PAD + len(outcomes) * row_h), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    for row, o in enumerate(outcomes):
        top = PAD + row * row_h
        draw.text((PAD, top + 6), f"{o.subject.label}  ({o.status})", fill="white")
        records = {r.take_id: r for r in list_records(project, o.subject)}
        for col, take_id in enumerate(o.drawn):
            x, y = PAD + col * (THUMB_W + PAD), top + HEADER_H
            rec = records.get(take_id)
            path = sheets_dir(project, o.subject) / rec.file if rec and rec.file else None
            if path is not None and path.is_file():
                with Image.open(path) as img:
                    tile = img.convert("RGB").resize((THUMB_W, thumb_h))
                sheet.paste(tile, (x, y))
                label = take_id
            else:
                draw.rectangle([x, y, x + THUMB_W - 1, y + thumb_h - 1], fill=FAIL_COLOUR)
                label = f"{take_id} FAILED"
            if take_id == o.take_id:
                draw.rectangle([x - 3, y - 3, x + THUMB_W + 2, y + thumb_h + 2], outline=PICK_COLOUR, width=4)
                label += "  PICK"
            draw.text((x, y + thumb_h + 4), label, fill=PICK_COLOUR if take_id == o.take_id else "white")
    out = project.root / "export/sheets.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out


def _bible_file(o: SheetOutcome) -> tuple[str, str]:
    if o.subject.kind == "character":
        return f"bible/characters/{o.subject.id}/character.yaml", "tokens"
    return f"bible/locations/{o.subject.id}/location.yaml", "tokens"


def _block(project: Project, o: SheetOutcome) -> list[str]:
    arg = cli_arg(project, o.subject)
    head = f"## {o.subject.label} — {o.status}" + (f" {o.take_id}" if o.take_id else "")
    lines = [head, ""]
    if o.reason:
        lines.append(f"Reason: {o.reason}")
    records = {r.take_id: r for r in list_records(project, o.subject)}
    lines.append("Candidates:")
    for take_id in o.drawn:
        rec = records.get(take_id)
        if rec and rec.outcome == "ok" and rec.file:
            rel = (sheets_dir(project, o.subject) / rec.file).relative_to(project.root)
            lines.append(f"- {take_id}: {rel}" + ("  ← recommended" if take_id == o.take_id else ""))
        else:
            lines.append(f"- {take_id}: failed — {rec.error if rec else 'no record'}")
    if o.rewrite:
        path, key = _bible_file(o)
        lines.append(f"Suggested literal description: \"{o.rewrite}\" — paste it into {path} (`{key}`) if you "
                     f"agree, so later redraws use it.")
    if o.status == "recommended":
        lines.append(f"Approve: `acs film sheets approve {arg} {o.take_id}`")
    elif o.status == "needs_you":
        lines.append(f"No candidate fits. Edit the bible and run `acs film sheets draw {arg}`, or approve one by "
                     f"hand: `acs film sheets approve {arg} <take>`.")
    elif o.status == "unreviewed":
        lines.append(f"The brain did not look at these. Compare them in export/sheets.png and approve one: "
                     f"`acs film sheets approve {arg} <take>`.")
    else:
        lines.append(f"Nothing drew. Check ComfyUI, then run `acs film sheets draw {arg}` again.")
    return lines + [""]


def write_sheets_report(project: Project, outcomes: list[SheetOutcome], usage_line: str) -> Path:
    lines = ["# Reference sheets", "", usage_line, "", "Contact sheet: export/sheets.png", ""]
    for o in outcomes:
        lines += _block(project, o)
    if any(o.status == "recommended" for o in outcomes):
        lines += ["## Next", "", "`acs film sheets approve --recommended` approves every recommended sheet.", ""]
    out = project.root / "export/sheets_report.md"
    atomic_write_text(out, "\n".join(lines))
    return out
