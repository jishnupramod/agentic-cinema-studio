"""The director loop: generate a take, have the brain review it, on failure ask the
brain for a revision (clamped in code), retake — within file-based budgets, resumable
after interruption. The director never approves anything; it only proposes, via
`ShotOutcome.recommended`, what a human should look at.

Budgets and progress are read back from disk (take sidecars and review files) rather
than kept in memory, so a run interrupted mid-shot can be resumed by calling the same
function again: any take already on disk is not regenerated, and any ok take missing
its review file is reviewed before anything new is generated.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable, Literal

from .backends import Backend
from .brain import Attempt, Brain, BrainError, clamp_revision, read_review, write_review
from .freshness import shot_freshness, take_staleness
from .models import Shot, Status, TakeOverrides, TakeRecord
from .pipeline import (
    VideoTemplates,
    chain_keyframe_take,
    generate_keyframe_take,
    generate_video_take,
    prepare_keyframes,
)
from .project import Project

GenerateFn = Callable[[int, "TakeOverrides | None", "str | None", "str | None", int], TakeRecord]


@dataclass
class ShotOutcome:
    shot_id: str
    kind: str
    recommended: str | None            # take id
    flag: Literal["pass", "needs_you", "unreviewed", "skipped"]
    reason: str = ""
    attempts: list[Attempt] = field(default_factory=list)


@dataclass
class DirectResult:
    outcomes: list[ShotOutcome] = field(default_factory=list)
    stopped: str | None = None         # message when the brain became unavailable
    retry_seconds: float = 0.0
    takes_generated: int = 0
    reviews_made: int = 0
    takes_failed: int = 0              # takes generated this run whose outcome was "failed"


def _wording(shot: Shot, take: TakeRecord) -> str:
    if take.overrides and take.overrides.prompt:
        return take.overrides.prompt
    parts = [p.strip().rstrip(".") for p in (shot.action, shot.camera) if p and p.strip()]
    return ". ".join(parts)


def attempts_for(project: Project, shot_id: str, kind: str) -> list[Attempt]:
    """Ok takes of `kind` for this shot, oldest first, each paired with its review (if any).

    Video takes are additionally filtered to those made from the shot's currently
    approved keyframe: a clip animated from a keyframe the human has since replaced
    no longer shows the shot as it now is, so it must not be reviewed, recommended,
    counted or offered for approval (`state.approve` would refuse it anyway). With no
    approved keyframe there is nothing a video take can belong to, so there are none.

    Only fresh takes count (`freshness.take_staleness`): a take made before the shot was
    edited no longer shows the shot as it now is.
    """
    shot = project.shot(shot_id)
    takes = [t for t in project.list_takes(shot_id, kind) if t.outcome == "ok"]
    if kind == "video":
        takes = [t for t in takes
                 if shot.approved.keyframe and t.source_keyframe == shot.approved.keyframe]
    takes = [t for t in takes if take_staleness(project, shot, t) is None]
    return [
        Attempt(take_id=t.take_id, prompt=_wording(shot, t), overrides=t.overrides,
                review=read_review(project, shot_id, t.take_id))
        for t in takes
    ]


def recommend(attempts: list[Attempt]) -> tuple[str | None, str]:
    """Pick the take (if any) a human should look at, and a flag describing why.

    A passing take always wins (the latest one). Otherwise, if the newest take has no
    review, that take is what a human would look at and the flag says so — an older
    take's verdict must not be passed off as this run's answer. Only when every take
    has been judged and none passed does the fewest-problems take win (latest on a tie).
    """
    if not attempts:
        return None, "needs_you"
    passing = [a for a in attempts if a.review is not None and a.review.verdict == "pass"]
    if passing:
        return passing[-1].take_id, "pass"
    if attempts[-1].review is None:
        return attempts[-1].take_id, "unreviewed"
    best, best_key = None, None
    for a in attempts:
        if a.review is None:
            continue
        key = (a.review.blockers, a.review.minors)
        if best is None or key <= best_key:
            best, best_key = a, key
    return best.take_id, "needs_you"


def recommended_approval(project: Project, shot: Shot) -> tuple[str, str] | None:
    """The (kind, take_id) that `approve --recommended` should approve next for `shot`,
    or None when there is nothing new to approve.

    It only ever *advances* a shot, and never re-decides a choice a human already made
    while that choice still matches the shot: a video is considered only when the keyframe
    is approved and fresh and the video is unapproved or stale, and a keyframe only when
    none is approved or the approved one is stale. So a newer passing take never supersedes
    a fresh approval, and re-running `approve --recommended` on a finished shot is a no-op.
    """
    fresh = shot_freshness(project, shot)
    keyframe_stale = fresh.keyframe.state == "stale"
    if (shot.approved.keyframe and not keyframe_stale
            and (not shot.approved.video or fresh.video.state == "stale")):
        video_take, video_flag = recommend(attempts_for(project, shot.id, "video"))
        if video_flag == "pass":
            return "video", video_take
    if not shot.approved.keyframe or keyframe_stale:
        keyframe_take, keyframe_flag = recommend(attempts_for(project, shot.id, "keyframe"))
        if keyframe_flag == "pass":
            return "keyframe", keyframe_take
    return None


def _targets(project: Project, shot_ids: list[str] | None, statuses: tuple[Status, ...],
             redo: Callable[[Shot], bool] | None = None) -> list[Shot]:
    """Named shots, else the shots in `statuses` plus those `redo` picks, in shot order."""
    if shot_ids:
        return [project.shot(i) for i in shot_ids]
    return [s for s in project.shots if s.status in statuses or (redo is not None and redo(s))]


def _keyframe_stale(project: Project, shot: Shot) -> bool:
    return shot_freshness(project, shot).keyframe.state == "stale"


def _video_stale_under_fresh_keyframe(project: Project, shot: Shot) -> bool:
    """The same "fresh keyframe" rule as `recommended_approval`: approved and not stale."""
    fresh = shot_freshness(project, shot)
    return bool(shot.approved.keyframe) and fresh.keyframe.state != "stale" and fresh.video.state == "stale"


def _used_count(project: Project, shot: Shot, kind: str) -> int:
    """Takes (ok and failed) already spent on this shot/kind. Stale takes do not count, so an
    edited shot gets a fresh budget."""
    takes = project.list_takes(shot.id, kind)
    if kind == "video":
        takes = [t for t in takes if t.source_keyframe == shot.approved.keyframe]
    return sum(take_staleness(project, shot, t) is None for t in takes)


def _budget(project: Project, kind: str) -> int:
    brain_cfg = project.film.brain
    return brain_cfg.keyframe_takes if kind == "keyframe" else brain_cfg.video_takes


def takes_used(project: Project, shot: Shot, kind: str) -> int:
    """Public wrapper around the file-based count of takes already spent on this
    shot/kind, for callers (e.g. `report.shot_report`) that need to refine a
    `recommend` flag against the budget without duplicating the director's rules."""
    return _used_count(project, shot, kind)


def take_budget(project: Project, kind: str) -> int:
    """Public wrapper around the per-kind take budget configured on the project."""
    return _budget(project, kind)


def _review(project: Project, brain: Brain, shot: Shot, take: TakeRecord, kind: str,
            result: DirectResult, log) -> tuple[Attempt, BrainError | None]:
    """Call the brain's review, write it on success, and account for it on `result`.
    Returns the (possibly unreviewed) Attempt, and the BrainError if the call failed."""
    review_call = brain.review_keyframe if kind == "keyframe" else brain.review_video
    log(f"{shot.id}: reviewing {kind} {take.take_id} …")
    try:
        review = review_call(project, shot, take)
    except BrainError as e:
        return Attempt(take_id=take.take_id, prompt=_wording(shot, take), overrides=take.overrides,
                        review=None), e
    write_review(project, review)
    result.reviews_made += 1
    return Attempt(take_id=take.take_id, prompt=_wording(shot, take), overrides=take.overrides,
                    review=review), None


def _direct_shot(project: Project, brain: Brain, shot_id: str, kind: str, seed: int | None,
                  generate: GenerateFn, result: DirectResult, log) -> ShotOutcome:
    """The per-shot review/revise/retake loop, shared by keyframe and video direction.

    `generate(seed, overrides, revision_of, rationale, used)` performs one generation call
    (already bound to the right project/backend/shot/templates by the caller); `used` is the
    number of take sidecars that already exist for this shot/kind before this call.
    """
    attempts = attempts_for(project, shot_id, kind)
    shot = project.shot(shot_id)

    if attempts and attempts[-1].review is None:
        take = project.read_take(shot_id, attempts[-1].take_id)
        attempt, err = _review(project, brain, shot, take, kind, result, log)
        attempts[-1] = attempt
        if err is not None:
            outcome = ShotOutcome(shot_id, kind, attempts[-1].take_id, "unreviewed", err.message, attempts)
            if err.unavailable:
                result.stopped = err.message
            return outcome

    take_id, flag = recommend(attempts)
    if flag == "pass":
        return ShotOutcome(shot_id, kind, take_id, "pass", "", attempts)

    budget = _budget(project, kind)
    while True:
        used = _used_count(project, shot, kind)
        if used >= budget:
            take_id, flag = recommend(attempts)
            return ShotOutcome(shot_id, kind, take_id, flag, "take budget used up", attempts)

        if kind == "video" and used > 0:
            if result.retry_seconds >= project.film.brain.max_retry_minutes * 60:
                take_id, flag = recommend(attempts)
                return ShotOutcome(shot_id, kind, take_id, "needs_you", "retry time cap reached", attempts)

        if attempts:
            log(f"{shot.id}: asking the brain to revise after {kind} {attempts[-1].take_id} …")
            try:
                revision = brain.revise(project, shot, kind, attempts)
            except BrainError as e:
                # Unlike a review error, a fatal revise error still reports `needs_you` (there is
                # no take to leave `unreviewed`) — but it stops the run the same way, since the
                # brain is unavailable for the rest of it too.
                if e.unavailable:
                    result.stopped = e.message
                return ShotOutcome(shot_id, kind, attempts[-1].take_id, "needs_you",
                                    f"could not get a revision: {e.message}", attempts)
            overrides = clamp_revision(revision, shot, kind, project.film.brain.min_duration_s, attempts)
            if overrides is None:
                return ShotOutcome(shot_id, kind, attempts[-1].take_id, "needs_you",
                                    "nothing new to try", attempts)
            revision_of, rationale = attempts[-1].take_id, revision.rationale
        else:
            overrides, revision_of, rationale = None, None, None

        seed_i = seed + used if seed is not None else random.randrange(2**32)
        rec = generate(seed_i, overrides, revision_of, rationale, used)
        result.takes_generated += 1
        shot = project.shot(shot_id)   # statuses/approvals change on disk during generation

        if kind == "video" and used > 0:
            result.retry_seconds += rec.elapsed_s or 0.0

        if rec.outcome != "ok":
            result.takes_failed += 1
            continue

        attempt, err = _review(project, brain, shot, rec, kind, result, log)
        attempts = attempts + [attempt]
        if err is not None:
            outcome = ShotOutcome(shot_id, kind, rec.take_id, "unreviewed", err.message, attempts)
            if err.unavailable:
                result.stopped = err.message
            return outcome
        if attempt.review.verdict == "pass":
            return ShotOutcome(shot_id, kind, rec.take_id, "pass", "", attempts)
        # else: keep looping while budget remains


def _direct_chain(project: Project, brain: Brain, shot_id: str, result: DirectResult, log) -> ShotOutcome:
    """Chain the previous shot's approved video's last frame in as this shot's keyframe.
    A chained shot is reviewed once and never retried (there is nothing to revise), so a
    resumed run must not chain again once an ok take exists — it only needs to pick up a
    dangling (unreviewed) review, or simply report the flag its existing review already has."""
    attempts = attempts_for(project, shot_id, "keyframe")
    if not attempts:
        rec = chain_keyframe_take(project, shot_id, log=log)
        if rec is None:
            prev = project.previous_shot(shot_id)
            name = prev.id if prev else "(none)"
            return ShotOutcome(shot_id, "keyframe", None, "skipped",
                                f"previous shot {name} has no approved video")
        result.takes_generated += 1
        if rec.outcome != "ok":
            result.takes_failed += 1
            return ShotOutcome(shot_id, "keyframe", None, "needs_you", rec.error or "chained keyframe failed")
        attempts = attempts_for(project, shot_id, "keyframe")   # picks up the take just written

    shot = project.shot(shot_id)
    if attempts[-1].review is None:
        take = project.read_take(shot_id, attempts[-1].take_id)
        attempt, err = _review(project, brain, shot, take, "keyframe", result, log)
        attempts[-1] = attempt
        if err is not None:
            outcome = ShotOutcome(shot_id, "keyframe", attempts[-1].take_id, "unreviewed", err.message, attempts)
            if err.unavailable:
                result.stopped = err.message
            return outcome
    flag = "pass" if attempts[-1].review.verdict == "pass" else "needs_you"
    return ShotOutcome(shot_id, "keyframe", attempts[-1].take_id, flag, "", attempts)


def direct_keyframes(project: Project, backend: Backend, brain: Brain, shot_ids: list[str] | None = None,
                      seed: int | None = None, log=print) -> DirectResult:
    info = prepare_keyframes(project, backend)
    result = DirectResult()
    # Default targets: any shot with no approved keyframe yet — planned (untouched) or
    # keyframe_ready (some ok take exists but nothing has been approved) — so a resumed run
    # picks a shot back up without needing its id named explicitly; plus any shot whose
    # approved keyframe is stale (the shot was edited since).
    for shot in _targets(project, shot_ids, (Status.planned, Status.keyframe_ready),
                         lambda s: _keyframe_stale(project, s)):
        if shot.backend != "local":
            result.outcomes.append(ShotOutcome(shot.id, "keyframe", None, "skipped",
                                                f"backend '{shot.backend}' is not available"))
            continue
        if shot.start_from == "previous_shot":
            outcome = _direct_chain(project, brain, shot.id, result, log)
        else:
            def generate(seed_i, overrides, revision_of, rationale, used, _shot_id=shot.id):
                return generate_keyframe_take(project, backend, _shot_id, info=info, seed=seed_i,
                                               overrides=overrides, revision_of=revision_of,
                                               rationale=rationale, log=log)
            outcome = _direct_shot(project, brain, shot.id, "keyframe", seed, generate, result, log)
        result.outcomes.append(outcome)
        if result.stopped:
            break
    return result


def direct_videos(project: Project, backend: Backend, brain: Brain, shot_ids: list[str] | None = None,
                   seed: int | None = None, log=print) -> DirectResult:
    # need_end_frame=True unconditionally: a revision may switch a shot onto the end-frame
    # template (end_frame="hold") even if no target currently has one.
    templates = VideoTemplates.prepare(project, backend, need_plain=True, need_end_frame=True)
    result = DirectResult()
    # Default targets: any shot with an approved keyframe but no approved video yet —
    # keyframe_approved (untouched) or video_ready (some ok take exists but nothing approved);
    # plus any shot whose approved keyframe is fresh and whose approved video is stale.
    targets = _targets(project, shot_ids, (Status.keyframe_approved, Status.video_ready),
                       lambda s: _video_stale_under_fresh_keyframe(project, s))
    if not shot_ids:
        # A stale approved keyframe is redone first (a chained shot's waits for its previous shot's video).
        targets = [s for s in targets if not _keyframe_stale(project, s)]
    for shot in targets:
        if shot.backend != "local":
            result.outcomes.append(ShotOutcome(shot.id, "video", None, "skipped",
                                                f"backend '{shot.backend}' is not available"))
            continue
        if not shot.approved.keyframe:
            result.outcomes.append(ShotOutcome(shot.id, "video", None, "skipped", "no approved keyframe"))
            continue

        def generate(seed_i, overrides, revision_of, rationale, used, _shot_id=shot.id):
            return generate_video_take(project, backend, _shot_id, templates=templates, seed=seed_i,
                                        overrides=overrides, revision_of=revision_of, rationale=rationale,
                                        log_frames=(used == 0), log=log)
        outcome = _direct_shot(project, brain, shot.id, "video", seed, generate, result, log)
        result.outcomes.append(outcome)
        if result.stopped:
            break
    return result


def review_existing(project: Project, brain: Brain, shot_ids: list[str] | None = None, kind: str | None = None,
                     all_takes: bool = False, force: bool = False, log=print) -> DirectResult:
    result = DirectResult()
    kinds = [kind] if kind else ["keyframe", "video"]
    shots = [project.shot(i) for i in shot_ids] if shot_ids else list(project.shots)
    for shot in shots:
        for k in kinds:
            attempts = attempts_for(project, shot.id, k)
            if not attempts:
                continue
            candidates = attempts if all_takes else [attempts[-1]]
            if not force:
                candidates = [a for a in candidates if a.review is None]
            if not candidates:
                continue

            failed = False
            for candidate in candidates:
                take = project.read_take(shot.id, candidate.take_id)
                attempt, err = _review(project, brain, shot, take, k, result, log)
                if err is not None:
                    result.outcomes.append(ShotOutcome(shot.id, k, candidate.take_id, "unreviewed",
                                                        err.message, attempts_for(project, shot.id, k)))
                    if err.unavailable:
                        result.stopped = err.message
                        return result   # brain is gone for good: nothing further is reviewed
                    failed = True
                    break
            if failed:
                continue   # this kind failed non-fatally; still try the shot's other kind

            fresh = attempts_for(project, shot.id, k)
            take_id, flag = recommend(fresh)
            result.outcomes.append(ShotOutcome(shot.id, k, take_id, flag, "", fresh))
    return result
