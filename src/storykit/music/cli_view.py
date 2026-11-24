"""Terminal view of a music run: the table, the candidates with their bed files, and the approve hints."""

from __future__ import annotations

from filmkit.hints import hint

from rich.markup import escape
from rich.table import Table

from ..project import StoryProject
from .plan import CueSpan, load_picks
from .takes import MusicOutcome, candidates, cue_dir, rank


def music_table(outcomes: list[MusicOutcome], spans: dict[str, CueSpan], chapters: dict[str, str]) -> Table:
    table = Table("cue", "chapter", "length", "made", "candidates", "state", "note")
    for o in outcomes:
        span = spans.get(o.cue)
        table.add_row(o.cue, escape(chapters.get(o.cue) or (span.chapter if span else "") or "-"),
                      f"{span.length:.0f}s" if span else "-", str(o.made), ", ".join(o.candidates) or "-",
                      o.state, escape(o.note))
    return table


def candidate_lines(project: StoryProject, outcomes: list[MusicOutcome], spans: dict[str, CueSpan],
                    cues: dict) -> list[str]:
    """One line per candidate: take, verdict, LRA, reasons and the bed file to listen to."""
    template = project.story.music.template
    out: list[str] = []
    for o in outcomes:
        cue = cues.get(o.cue)
        if cue is None or o.state == "own":
            continue
        for t in candidates(project, cue, template, spans.get(o.cue)):
            lra = f" LRA {t.lra:.1f} LU" if t.lra is not None else ""
            why = f" — {'; '.join(t.reasons)}" if t.reasons else ""
            out.append(f"{o.cue} {t.take_id} {t.verdict}{lra}{why}: {cue_dir(project, o.cue) / (t.bed or '')}")
    return out


def approve_hints(project: StoryProject, outcomes: list[MusicOutcome], spans: dict[str, CueSpan],
                  cues: dict) -> list[str]:
    template = project.story.music.template
    picks = load_picks(project)
    out: list[str] = []
    for o in outcomes:
        cue = cues.get(o.cue)
        if cue is None or o.state == "own" or (o.state in ("fresh", "needs_you") and o.cue in picks):
            continue
        # with a span, only candidates that fit are shown, so a failed check is the one reason to need --force
        best = rank(candidates(project, cue, template, spans.get(o.cue)))
        if best is not None:
            force = " --force" if best[0].verdict == "fail" else ""
            out.append(f"{hint(f'acs story approve music {o.cue} {best[0].take_id}{force}', project.root)}   # {best[1]}")
    return out
