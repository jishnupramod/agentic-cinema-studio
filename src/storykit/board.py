"""Storyboard drafting: the brain proposes a grouping of script units into image and card beats as
JSON; this module validates every rule and assembles storyboard.yaml. The brain's output has no
authority beyond what `validate_draft` accepts."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Literal, get_args

from .models import Beat, Card, CastEntry, Line, Move, Storyboard
from .project import StoryError, StoryProject
from .script import NARRATOR, ParsedScript, ScriptProblem, Unit, parse_script, script_hash

if TYPE_CHECKING:
    from .brain.boarder import Boarder

PACE_WORDS = {"sparse": 45, "normal": 30, "dense": 18}
MOVES: tuple[str, ...] = get_args(Move)

_CARD_KINDS = ("title", "chapter", "term")
_STUB_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass
class DraftBeat:
    units: list[str]
    kind: Literal["image", "card"]
    picture: str = ""
    cast: list[str] = field(default_factory=list)
    move: str = "push_in"


@dataclass
class CastStub:
    id: str
    kind: Literal["character", "place"]
    name: str
    description: str = ""


@dataclass
class BoardDraft:
    beats: list[DraftBeat]
    cast: list[CastStub]


class BoardProblem(Exception):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


# --- script-side helpers -----------------------------------------------------------------

def chunk_units(parsed: ParsedScript) -> list[list[Unit]]:
    """One chunk per chapter. The title and anything before the first chapter join the first chunk."""
    chunks: list[list[Unit]] = []
    current: list[Unit] = []
    seen_chapter = False
    for u in parsed.units:
        if u.kind == "chapter":
            if seen_chapter:
                chunks.append(current)
                current = []
            seen_chapter = True
        current.append(u)
    if current:
        chunks.append(current)
    return chunks


def overlay_problems(parsed: ParsedScript) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    units = parsed.units
    for i, u in enumerate(units):
        if u.kind != "overlay":
            continue
        nxt = units[i + 1] if i + 1 < len(units) else None
        if nxt is None or nxt.kind != "speech":
            out.append((u.line_no, f"the date/place overlay [{u.text}] must be followed by narration"))
    return out


def speaker_stubs(parsed: ParsedScript, cast: dict[str, CastEntry]) -> list[CastStub]:
    return [CastStub(cid, "character", label.title())
            for cid, label in parsed.speakers().items() if cid not in cast]


# --- brain reply -> draft ----------------------------------------------------------------

def _str_list(value, what: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise BoardProblem([f"{what} must be a list of strings"])
    return value


def draft_from_json(raw: dict) -> BoardDraft:
    if not isinstance(raw, dict) or not isinstance(raw.get("beats"), list):
        raise BoardProblem(["the reply must be an object with a 'beats' list"])
    beats: list[DraftBeat] = []
    for i, item in enumerate(raw["beats"]):
        if not isinstance(item, dict):
            raise BoardProblem([f"beat {i}: must be an object"])
        kind = item.get("kind")
        if kind not in ("image", "card"):
            raise BoardProblem([f"beat {i}: kind must be 'image' or 'card'"])
        picture, move = item.get("picture", ""), item.get("move", "push_in")
        if not isinstance(picture, str) or not isinstance(move, str):
            raise BoardProblem([f"beat {i}: picture and move must be strings"])
        beats.append(DraftBeat(
            units=_str_list(item.get("units"), f"beat {i}: units"), kind=kind, picture=picture,
            cast=_str_list(item.get("cast", []), f"beat {i}: cast"), move=move))
    stubs: list[CastStub] = []
    raw_cast = raw.get("cast", [])
    if not isinstance(raw_cast, list):
        raise BoardProblem(["'cast' must be a list"])
    for j, item in enumerate(raw_cast):
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("id", "kind")):
            raise BoardProblem([f"cast stub {j}: needs string 'id' and 'kind'"])
        name, desc = item.get("name") or item["id"], item.get("description", "")
        if not isinstance(name, str) or not isinstance(desc, str):
            raise BoardProblem([f"cast stub {j}: name and description must be strings"])
        stubs.append(CastStub(item["id"], item["kind"], name, desc))
    return BoardDraft(beats=beats, cast=stubs)


# --- validation --------------------------------------------------------------------------

def _ids(ids: list[str]) -> str:
    return ", ".join(ids)


def validate_draft(chunk: list[Unit], draft: BoardDraft, cast: dict[str, CastEntry], pace: str) -> list[str]:
    out: list[str] = []
    by_id = {u.id: u for u in chunk}
    order = {u.id: i for i, u in enumerate(chunk) if u.kind != "overlay"}
    overlay_before = {chunk[i + 1].id for i, u in enumerate(chunk) if u.kind == "overlay" and i + 1 < len(chunk)}
    limit = PACE_WORDS[pace]

    # stubs
    stub_kinds: dict[str, str] = {}
    for s in draft.cast:
        if not _STUB_ID_RE.match(s.id):
            out.append(f"cast stub '{s.id}': the id must match [a-z][a-z0-9_]*")
        elif s.id == "narrator":
            out.append("cast stub 'narrator': narrator is the voice, not a character or place; do not add it to the cast")
        elif s.kind not in ("character", "place"):
            out.append(f"cast stub '{s.id}': kind must be character or place, not '{s.kind}'")
        elif s.id in cast and cast[s.id].kind != s.kind:
            out.append(f"cast stub '{s.id}': already in the cast as a {cast[s.id].kind}, not a {s.kind}")
        else:
            stub_kinds.setdefault(s.id, s.kind)

    # unit coverage
    first_seen: dict[str, int] = {}
    last_idx = -1
    last_id = ""
    for bi, b in enumerate(draft.beats):
        if not b.units:
            out.append(f"beat {bi}: has no units")
        for uid in b.units:
            if uid not in by_id:
                out.append(f"beat {bi}: unknown unit {uid}")
            elif by_id[uid].kind == "overlay":
                out.append(f"beat {bi}: unit {uid} is an overlay; overlays attach to their beat "
                           "automatically, do not list them")
            elif uid in first_seen:
                out.append(f"beat {bi}: unit {uid} was already used in beat {first_seen[uid]}")
            else:
                first_seen[uid] = bi
                if order[uid] < last_idx:
                    out.append(f"beat {bi}: unit {uid} is out of order (it comes before {last_id} in the script)")
                else:
                    last_idx, last_id = order[uid], uid
    missing = [uid for uid in order if uid not in first_seen]
    if missing:
        out.append(f"units not placed in any beat: {_ids(missing)}")

    # per-beat rules
    for bi, b in enumerate(draft.beats):
        units = [by_id[u] for u in b.units if u in by_id and by_id[u].kind != "overlay"]
        cards = [u for u in units if u.kind in _CARD_KINDS]
        speech = [u for u in units if u.kind == "speech"]
        if len(cards) > 1:
            out.append(f"beat {bi}: holds more than one card unit ({_ids([u.id for u in cards])})")
        for u in cards:
            if b.units[0] != u.id:
                out.append(f"beat {bi}: card unit {u.id} must be the first unit of its beat")
        if b.kind == "card":
            if not cards:
                out.append(f"beat {bi}: a card beat must start with a card unit")
            else:
                card = cards[0]
                if card.kind == "title" and speech:
                    out.append(f"beat {bi}: a title beat has no speech units ({_ids([u.id for u in speech])})")
                elif card.kind in ("chapter", "term") and len(speech) > 2:
                    out.append(f"beat {bi}: a {card.kind} beat has at most 2 speech units, not {len(speech)}")
            if any(u.id in overlay_before for u in units):
                out.append(f"beat {bi}: an overlay before {_ids([u.id for u in units if u.id in overlay_before])} "
                           "cannot attach to a card beat; put that narration in an image beat")
        else:
            for u in cards:
                out.append(f"beat {bi}: contains card unit {u.id} so its kind must be card")
            words = sum(u.words for u in speech)
            if len(b.units) > 1 and words > limit:
                out.append(f"beat {bi}: {words} spoken words exceed the {pace} pace limit of {limit}; "
                           "split it into smaller beats")
            if not b.picture.strip():
                out.append(f"beat {bi}: picture is blank")
            if b.move not in MOVES:
                out.append(f"beat {bi}: move '{b.move}' is not one of {', '.join(MOVES)}")
            if len(b.cast) > 3:
                out.append(f"beat {bi}: cast has {len(b.cast)} ids, at most 3 allowed")
            for cid in b.cast:
                kind = cast[cid].kind if cid in cast else stub_kinds.get(cid)
                if kind is None:
                    out.append(f"beat {bi}: cast id '{cid}' is not in the cast or in this draft's cast stubs")
                elif kind == "voice" or cid == "narrator":
                    out.append(f"beat {bi}: cast id '{cid}' is a voice; only characters and places go in a picture")
        n_overlays = sum(1 for u in units if u.id in overlay_before)
        if n_overlays > 1:
            out.append(f"beat {bi}: more than one overlay attaches to this beat "
                       f"(before {_ids([u.id for u in units if u.id in overlay_before])}); split it")
    return out


# --- assembly ----------------------------------------------------------------------------

def assemble(parsed: ParsedScript, drafts: list[BoardDraft], script_hash: str) -> Storyboard:
    by_id = {u.id: u for u in parsed.units}
    attached: dict[str, list[Unit]] = {}
    for i, u in enumerate(parsed.units):
        if u.kind == "overlay" and i + 1 < len(parsed.units):
            attached.setdefault(parsed.units[i + 1].id, []).append(u)

    beats: list[Beat] = []
    for draft in drafts:
        for db in draft.beats:
            bid = f"b{len(beats) + 1:03d}"
            ids: list[str] = []
            overlay: str | None = None
            lines: list[Line] = []
            card_unit: Unit | None = None
            for uid in db.units:
                for ov in attached.get(uid, []):
                    ids.append(ov.id)
                    if overlay is None:
                        overlay = ov.text
                ids.append(uid)
                u = by_id[uid]
                if u.kind == "speech":
                    if lines and lines[-1].speaker == u.speaker:
                        lines[-1].text += " " + u.text
                    else:
                        lines.append(Line(speaker=u.speaker, text=u.text))
                elif card_unit is None:
                    card_unit = u
            if db.kind == "card":
                assert card_unit is not None
                if card_unit.kind == "title":
                    card = Card(type="title", title=card_unit.text, subtitle=card_unit.subtitle)
                elif card_unit.kind == "chapter":
                    card = Card(type="chapter", title=card_unit.text)
                else:
                    card = Card(type="term", heading=card_unit.heading, body=card_unit.text)
                beats.append(Beat(id=bid, kind="card", units=ids, card=card, lines=lines))
            else:
                beats.append(Beat(id=bid, kind="image", units=ids, picture=db.picture, cast=list(db.cast),
                                  move=db.move, overlay=overlay, lines=lines))
    return Storyboard(script_hash=script_hash, beats=beats)


# --- orchestration -----------------------------------------------------------------------

def _takes_exist(project: StoryProject) -> bool:
    root = project.root
    return any(p.is_file() for pat in ("beats/*/images/**/*", "beats/*/lines/*/**/*") for p in root.glob(pat))


def _draft_chunk(boarder: "Boarder", chunk: list[Unit], cast: dict[str, CastEntry], story, pace: str,
                 previous: list[Beat] | None = None) -> BoardDraft:
    problems: list[str] | None = None
    for attempt in range(2):
        raw = (boarder.draft(chunk, cast, story, problems) if previous is None
               else boarder.draft(chunk, cast, story, problems, previous=previous))
        try:
            draft = draft_from_json(raw)
            problems = validate_draft(chunk, draft, cast, pace)
        except BoardProblem as e:
            problems = e.problems
            draft = None
        if not problems:
            return draft
    raise BoardProblem(problems)


def _collect_stubs(draft: BoardDraft, cast: dict[str, CastEntry], pending: dict[str, CastEntry],
                   filled: dict[str, str]) -> None:
    """Fold a draft's cast stubs in: new ids go to `pending`; a stub may fill an existing entry's blank description
    (recorded in `filled` for entries already on disk), never overwrite one."""
    known = {**pending, **cast}
    for s in draft.cast:
        if s.id not in known:
            pending[s.id] = CastEntry(kind=s.kind, name=s.name, description=s.description)
            continue
        entry = known[s.id]
        if entry.kind != s.kind or entry.description.strip() or not s.description.strip():
            continue  # only ever fill a blank description, never overwrite one
        entry = entry.model_copy(update={"description": s.description})
        if s.id in cast:
            cast[s.id] = entry
            filled[s.id] = s.description
        else:
            pending[s.id] = entry


def run_board(project: StoryProject, boarder: "Boarder", *, pace: str | None = None,
              force: bool = False) -> Storyboard:
    text = project.script_path.read_text(encoding="utf-8") if project.script_path.is_file() else None
    if text is None:
        raise StoryError(f"missing file: {project.script_path}")
    cast = project.cast()
    parsed = parse_script(text, {cid: e.name for cid, e in cast.items()})
    problems = overlay_problems(parsed)
    if problems:
        raise ScriptProblem(problems)
    if _takes_exist(project) and not force:
        raise StoryError("the storyboard already has takes — board --force keeps them in beats.prev-<time>/")

    for stub in speaker_stubs(parsed, cast):
        project.write_cast_if_absent(stub.id, CastEntry(kind="character", name=stub.name))
    if any(u.kind == "speech" and u.speaker == NARRATOR for u in parsed.units):
        project.write_cast_if_absent("narrator", CastEntry(kind="voice", name="Narrator"))
    cast = project.cast()

    pace = pace or project.story.pace
    story = project.story.model_copy(update={"pace": pace})
    pending: dict[str, CastEntry] = {}
    filled: dict[str, str] = {}  # existing cast ids whose blank description a stub filled in
    drafts: list[BoardDraft] = []
    for chunk in chunk_units(parsed):
        draft = _draft_chunk(boarder, chunk, {**pending, **cast}, story, pace)
        _collect_stubs(draft, cast, pending, filled)
        drafts.append(draft)
    board = assemble(parsed, drafts, script_hash(text))

    for cid, entry in pending.items():
        project.write_cast_if_absent(cid, entry)
    for cid, description in filled.items():
        project.fill_cast_description(cid, description)
    beats_dir = project.root / "beats"
    if force and beats_dir.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        dest, n = project.root / f"beats.prev-{stamp}", 1
        while dest.exists():
            n += 1
            dest = project.root / f"beats.prev-{stamp}-{n}"
        shutil.move(str(beats_dir), str(dest))
        beats_dir.mkdir()
    project.save_storyboard(board, keep_prev=True)
    return board
