"""`FakeDrafter`: a scripted, LLM-free stand-in for `Drafter`, used by tests to
drive `run_breakdown` deterministically. It never calls an LLM.

Matching shot queues to scenes
-------------------------------
`check_outline` re-numbers every scene to `s01`, `s02`, ... in script order
before `run.py` ever sees it, so the scene id `run.py` hands back to
`scene_shots` is not necessarily the id this drafter's own outline gave that
scene. The `scenes` queues passed to the constructor are keyed by *this
drafter's own* scene id -- the one its `outline()` / `whole()` emitted -- so
`scene_shots` finds the right queue by matching the incoming
`scene.script_span` against the spans of its own outline, falling back to the
incoming `scene.id` when no span matches (e.g. there is only one scene, or a
span was clamped by `check_outline`).
"""

from __future__ import annotations

from .draft import BreakdownDraft, DraftContext, DrafterError, Outline, SceneDraft, ShotDraft


def _default_shot() -> dict:
    return {"duration": 3.0, "action": "Something happens"}


class FakeDrafter:
    """A `Drafter` that returns scripted outlines/shots instead of calling an LLM.

    `scenes` maps the model's own scene id to a queue of shot-dict lists,
    consumed one per call to `scene_shots` for that scene (the last one
    repeats once the queue is exhausted). With no `outline` given, the
    default outline is one scene spanning the whole script with no
    characters; with no matching queue (or no `whole` draft), the default
    shot list is one 3-second shot "Something happens".
    """

    name = "fake"

    def __init__(
        self,
        outline: dict | None = None,
        scenes: dict[str, list[list[dict]]] | None = None,
        whole: dict | None = None,
        error: DrafterError | None = None,
        error_after: int | None = None,
    ) -> None:
        self._outline_data = outline
        self._scenes_data = scenes or {}
        self._whole_data = whole
        self._error = error
        self._error_after = error_after

        self.calls: list[tuple[str, str, str]] = []
        self.repairs: list[list[str]] = []
        self.warnings: list[str] = []

        self._call_count = 0
        self._queue_index: dict[str, int] = {}

    # --- Drafter protocol -------------------------------------------------

    def outline(self, ctx: DraftContext) -> Outline:
        self._tick("outline", "-", "-")
        self._maybe_raise()
        return self._own_outline(ctx)

    def whole(self, ctx: DraftContext, how: str = "call") -> BreakdownDraft:
        self._tick("whole", "-", how)
        self._maybe_raise()
        if self._whole_data is not None:
            return BreakdownDraft.model_validate(self._whole_data)
        outline = self._own_outline(ctx)
        shots = [ShotDraft(scene=s.id, **_default_shot()) for s in outline.scenes]
        return BreakdownDraft(
            scenes=outline.scenes,
            characters=outline.characters,
            locations=outline.locations,
            style=outline.style,
            shots=shots,
        )

    def scene_shots(
        self,
        ctx: DraftContext,
        outline: Outline,
        scene: SceneDraft,
        previous: ShotDraft | None,
        how: str = "call",
        undefined: list[str] | None = None,
    ) -> list[ShotDraft]:
        self._tick("scene_shots", scene.id, how)
        self.repairs.append(list(undefined) if undefined else [])
        self._maybe_raise()
        raw_id = self._match_raw_scene_id(ctx, scene)
        dicts = self._next_shot_dicts(raw_id)
        return [ShotDraft(**{**d, "scene": scene.id}) for d in dicts]

    # --- internals ----------------------------------------------------------

    def _tick(self, method: str, scene_id: str, how: str) -> None:
        self._call_count += 1
        self.calls.append((method, scene_id, how))

    def _maybe_raise(self) -> None:
        if (
            self._error is not None
            and self._error_after is not None
            and self._call_count >= self._error_after
        ):
            raise self._error

    def _own_outline(self, ctx: DraftContext) -> Outline:
        if self._outline_data is not None:
            return Outline.model_validate(self._outline_data)
        lines = ctx.script.splitlines()
        return Outline(scenes=[SceneDraft(id="s01", script_span=(1, max(len(lines), 1)))])

    def _match_raw_scene_id(self, ctx: DraftContext, scene: SceneDraft) -> str:
        for raw_scene in self._own_outline(ctx).scenes:
            if raw_scene.script_span == scene.script_span:
                return raw_scene.id
        return scene.id

    def _next_shot_dicts(self, raw_id: str) -> list[dict]:
        queue = self._scenes_data.get(raw_id)
        if not queue:
            return [_default_shot()]
        index = min(self._queue_index.get(raw_id, 0), len(queue) - 1)
        self._queue_index[raw_id] = index + 1
        return queue[index]
