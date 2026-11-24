"""Terminal view of a sound run: the table, the candidates with their files, and the approve hints."""

from __future__ import annotations

from filmkit.hints import hint

from rich.markup import escape
from rich.table import Table

from ..project import StoryProject
from .plan import AmbienceCue, Cue, kind_of, load_picks
from .takes import SoundOutcome, candidates, cue_dir, rank


def _beats(cue: Cue) -> str:
    if isinstance(cue, AmbienceCue):
        return cue.first if cue.first == cue.last else f"{cue.first}–{cue.last}"
    return cue.beat


def sound_table(outcomes: list[SoundOutcome], cues: dict[str, Cue]) -> Table:
    table = Table("cue", "kind", "beats", "made", "candidates", "state", "note")
    for o in outcomes:
        cue = cues.get(o.cue)
        table.add_row(o.cue, kind_of(cue) if cue else "-", _beats(cue) if cue else "-", str(o.made),
                      ", ".join(o.candidates) or "-", o.state, escape(o.note))
    return table


def candidate_lines(project: StoryProject, outcomes: list[SoundOutcome], cues: dict[str, Cue]) -> list[str]:
    """One line per candidate: take, verdict, reasons and the prepared file to listen to."""
    out: list[str] = []
    for o in outcomes:
        cue = cues.get(o.cue)
        if cue is None:
            continue
        for t in candidates(project, cue):
            why = f" — {'; '.join(t.reasons)}" if t.reasons else ""
            out.append(f"{o.cue} {t.take_id} {t.verdict}{why}: {cue_dir(project, o.cue) / (t.ready or '')}")
    return out


def approve_hints(project: StoryProject, outcomes: list[SoundOutcome], cues: dict[str, Cue]) -> list[str]:
    picks = load_picks(project)
    out: list[str] = []
    for o in outcomes:
        cue = cues.get(o.cue)
        if cue is None or (o.state in ("fresh", "needs_you") and o.cue in picks):
            continue
        best = rank(candidates(project, cue))
        if best is not None:
            force = " --force" if best[0].verdict == "fail" else ""
            out.append(f"{hint(f'acs story approve sound {o.cue} {best[0].take_id}{force}', project.root)}   # {best[1]}")
    return out
