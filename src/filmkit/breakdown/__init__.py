"""filmkit.breakdown: turns a project's `script.md` into a shot-list draft.

This package never imports `filmkit.brain` and never calls an LLM — see
`draft.py` for the draft types, the `Drafter` protocol, and the pure,
code-enforced checks that police a draft before anything is written.
"""

from __future__ import annotations

from .draft import (
    BreakdownDraft,
    CharacterDraft,
    Drafter,
    DraftContext,
    DrafterError,
    DraftProblem,
    LocationDraft,
    Outline,
    SceneDraft,
    ShotDraft,
    StyleDraft,
    check_outline,
    check_shots,
    normalize_id,
    split_whole,
)

__all__ = [
    "BreakdownDraft",
    "CharacterDraft",
    "Drafter",
    "DraftContext",
    "DrafterError",
    "DraftProblem",
    "LocationDraft",
    "Outline",
    "SceneDraft",
    "ShotDraft",
    "StyleDraft",
    "check_outline",
    "check_shots",
    "normalize_id",
    "split_whole",
]
