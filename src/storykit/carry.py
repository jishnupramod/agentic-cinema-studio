"""Carry pictures and voice lines from an old storyboard to a re-drafted one by content. A new image beat whose
narration exactly matches an old one gets the old picture back; then take folders move to whichever new beat or
line has the same fingerprint (`images.current_image_hash`, `voice.current_line_hash`). Only take records are read
here; `reboard` stages the folders this plan names."""
from __future__ import annotations

from dataclasses import dataclass, field

from .chapters import norm
from .images import current_image_hash
from .models import Beat, ImageTake, LineTake, Storyboard
from .project import StoryError, StoryProject
from .voice import current_line_hash


@dataclass
class Carry:
    board: Storyboard
    beat_map: dict[str, str] = field(default_factory=dict)                         # old beat -> new beat
    image_dirs: dict[str, str] = field(default_factory=dict)                       # new beat -> old beat
    line_dirs: dict[tuple[str, int], tuple[str, int]] = field(default_factory=dict)  # (new, n) -> (old, m)
    pictures_total: int = 0
    lines_total: int = 0

    @property
    def pictures_kept(self) -> int:
        return len(self.image_dirs)

    @property
    def lines_kept(self) -> int:
        return len(self.line_dirs)


def narration_key(beat: Beat) -> tuple | None:
    """What "the same narration" compares: the overlay and each line's speaker and text, whitespace collapsed."""
    if beat.kind != "image" or not beat.lines:
        return None
    return norm(beat.overlay or ""), tuple((ln.speaker, norm(ln.text)) for ln in beat.lines)


def _ok_hashes(records) -> dict[str, str]:
    """take id -> inputs hash for the takes that came out."""
    return {t.take_id: t.inputs_hash for t in records if t.outcome == "ok"}


def _line_hash(project: StoryProject, beat: Beat, n: int) -> str | None:
    try:
        return current_line_hash(project, beat, n)
    except StoryError:                       # the speaker has no voice yet: nothing can match
        return None


def plan_carry(project: StoryProject, old: Storyboard, new: Storyboard, reused: dict[str, str],
               paired_old: dict[str, list[str]]) -> Carry:
    """`reused`: new beat -> the old beat it was copied from (reused chapters). `paired_old`: new beat -> the old
    beats of its chapter's previous version, searched before the rest of the old storyboard."""
    olds = {b.id: b for b in old.beats}
    beats = [b.model_copy(deep=True) for b in new.beats]
    carry = Carry(board=new, beat_map={o: n for n, o in reused.items()})
    parent = dict(reused)                    # new beat -> the old beat it descends from
    claimed = set(reused.values())

    def link(o: str, n: str) -> None:
        if o not in carry.beat_map and n not in parent:
            carry.beat_map[o] = n
            parent[n] = o

    # 1. same narration, same picture
    for b in beats:
        key = narration_key(b)
        if key is None or b.id in reused:
            continue
        order = paired_old.get(b.id, []) + [o.id for o in old.beats]
        match = next((olds[o] for o in order if o in olds and o not in claimed and narration_key(olds[o]) == key),
                     None)
        if match is not None:
            b.picture, b.cast, b.move = match.picture, list(match.cast), match.move
            claimed.add(match.id)
            link(match.id, b.id)

    # 2. pictures: a whole images/ folder moves to the first new beat with a take of the same fingerprint
    image_takes = {o.id: _ok_hashes(project.records(project.beat_images_dir(o.id), ImageTake))
                   for o in old.beats if o.kind == "image"}
    taken: set[str] = set()
    for b in beats:
        if b.kind != "image":
            continue
        carry.pictures_total += 1
        h = current_image_hash(project, b)
        order = ([parent[b.id]] if b.id in parent else []) + [o.id for o in old.beats]
        src = next((o for o in order if o in image_takes and o not in taken and h in image_takes[o].values()), None)
        if src is None:
            b.image = None
            continue
        taken.add(src)
        carry.image_dirs[b.id] = src
        link(src, b.id)
        pick = olds[src].image
        b.image = pick if pick is not None and image_takes[src].get(pick) == h else None

    # 3. lines: a lines/<m>/ folder moves to the first new line with a take of the same fingerprint
    line_takes = {(o.id, m): _ok_hashes(project.records(project.line_dir(o.id, m), LineTake))
                  for o in old.beats for m in range(1, len(o.lines) + 1)}
    used: set[tuple[str, int]] = set()
    for b in beats:
        for n, line in enumerate(b.lines, 1):
            carry.lines_total += 1
            h = _line_hash(project, b, n)
            line.take = None
            if h is None:
                continue
            order = ([(parent[b.id], n)] if b.id in parent else []) + list(line_takes)
            src = next((k for k in order if k in line_takes and k not in used and h in line_takes[k].values()), None)
            if src is None:
                continue
            used.add(src)
            carry.line_dirs[(b.id, n)] = src
            link(src[0], b.id)
            pick = olds[src[0]].lines[src[1] - 1].take
            line.take = pick if pick is not None and line_takes[src].get(pick) == h else None

    carry.board = Storyboard(script_hash=new.script_hash, beats=beats)
    return carry
