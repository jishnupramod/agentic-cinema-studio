"""Music and sound plans carried onto a re-drafted storyboard. Sound cues follow their beats through the carry-over's
beat map; music cues follow their chapters through the chapter pairing. What can't follow is dropped; the caller
sets its take folders aside."""
from __future__ import annotations

from dataclasses import dataclass

from .chapters import Pairing
from .models import Storyboard
from .music.plan import MusicPlan
from .sound.plan import SoundPlan


@dataclass
class SoundRemap:
    plan: SoundPlan
    picks: dict[str, str]
    dropped: list[str]              # cue ids whose folders are set aside


@dataclass
class MusicRemap:
    plan: MusicPlan
    picks: dict[str, str]
    renames: list[tuple[str, str]]  # (old cue id, new cue id) for cues whose id changes
    removed: list[str]              # old cue ids whose chapter is gone
    removed_picks: dict[str, str]   # their picks, set aside with their folders


def remap_sound(plan: SoundPlan, picks: dict[str, str], old: Storyboard, new: Storyboard,
                beat_map: dict[str, str]) -> SoundRemap:
    old_ix = {b.id: i for i, b in enumerate(old.beats)}
    new_ix = {b.id: i for i, b in enumerate(new.beats)}
    kinds = {b.id: b.kind for b in new.beats}
    dropped: list[str] = []
    effects = []
    for e in plan.effects:
        nb = beat_map.get(e.beat)
        if nb is None or kinds.get(nb) != "image":
            dropped.append(e.id)
            continue
        effects.append(e.model_copy(update={"beat": nb}))
    moved = []
    for a in plan.ambience:
        if a.first not in old_ix or a.last not in old_ix:
            dropped.append(a.id)
            continue
        lo, hi = sorted((old_ix[a.first], old_ix[a.last]))
        mapped = sorted({beat_map[b.id] for b in old.beats[lo:hi + 1] if b.id in beat_map}, key=new_ix.__getitem__)
        if not mapped:
            dropped.append(a.id)
            continue
        moved.append(a.model_copy(update={"first": mapped[0], "last": mapped[-1]}))
    ambience = []
    for a in sorted(moved, key=lambda c: new_ix[c.first]):
        if any(new_ix[a.first] <= new_ix[k.last] and new_ix[k.first] <= new_ix[a.last] for k in ambience):
            dropped.append(a.id)
            continue
        ambience.append(a)
    before = plan.planned if plan.planned is not None else [b.id for b in old.beats]
    planned = sorted({beat_map[b] for b in before if b in beat_map}, key=new_ix.__getitem__)
    kept = {c.id for c in (*ambience, *effects)}
    return SoundRemap(SoundPlan(ambience=ambience, effects=effects, planned=planned),
                      {k: v for k, v in picks.items() if k in kept}, sorted(dropped))


def _cue_number(cue_id: str) -> int:
    return int(cue_id[1:])


def remap_music(plan: MusicPlan, picks: dict[str, str], pairing: Pairing, new_cues: list[str | None],
                old_cues: list[str | None], chapters: list[str]) -> MusicRemap:
    by_id = {c.id: c for c in plan.cues}
    cues, renames, new_picks, kept = [], [], {}, set()
    for pair in pairing.pairs:
        if pair.old is None:
            continue
        old_id, new_id = old_cues[pair.old], new_cues[pair.new]
        cue = by_id.get(old_id) if old_id is not None else None
        if cue is None or new_id is None:
            continue
        cues.append(cue.model_copy(update={"id": new_id, "chapter": chapters[pair.new]}))
        kept.add(old_id)
        if old_id != new_id:
            renames.append((old_id, new_id))
        if old_id in picks:
            new_picks[new_id] = picks[old_id]
    removed = [c.id for c in plan.cues if c.id not in kept]
    return MusicRemap(MusicPlan(cues=sorted(cues, key=lambda c: _cue_number(c.id))), new_picks, renames, removed,
                      {c: picks[c] for c in removed if c in picks})
