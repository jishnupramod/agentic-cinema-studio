import shutil

import yaml
from PIL import Image

from filmkit import sheets as sh
from filmkit.audio.voices import AuditionRecord, VoiceSpec, save_voice, save_voice_at, voice_dir
from filmkit.models import SheetApproval, SheetPickRecord, SheetRecord
from filmkit.project import Project, atomic_write_text
from filmkit.sheets import Subject
from storykit.models import Beat, CastEntry, Line, SheetTake, Storyboard
from storykit.project import StoryProject

from ..conftest import build_project
from .helpers import snapshot

MIRA, TOM, LIGHTHOUSE = Subject("character", "mira"), Subject("character", "tom"), Subject("location", "lighthouse")


def make_film(root):
    build_project(root)
    p = Project.load(root)
    p.update_shot("s01_sh02", lambda s: setattr(s, "dialogue", "mira: Hello there."))
    return Project.load(root)


def sheet(p, subject, tid, *, outcome="ok", write_file=True):
    folder = sh.sheets_dir(p, subject)
    folder.mkdir(parents=True, exist_ok=True)
    file = f"{tid}.png" if outcome == "ok" else None
    if file and write_file:
        Image.new("RGB", (8, 8)).save(folder / file)
    sh.write_record(p, subject, SheetRecord(
        take_id=tid, subject=subject.kind, subject_id=subject.id, outcome=outcome, file=file, prompt="p", seed=1,
        template="t", width=8, height=8, created="now", error=None if outcome == "ok" else "boom"))


def audition(root, cid, aid, **kw):
    d = voice_dir(root, cid) / "auditions"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{aid}.wav").write_bytes(b"RIFF")
    rec = AuditionRecord(audition_id=aid, text="Hello there.", instruct="warm", seed=1, engine="e",
                         file=f"{aid}.wav", duration=1.2, created="now", verdict="pass", wer=0.0, **kw)
    atomic_write_text(d / f"{aid}.json", rec.model_dump_json(indent=2))


def test_film_cast_rows_and_states(studio_root, client):
    root = studio_root / "films" / "cottage"
    p = make_film(root)
    sheet(p, MIRA, "s001")
    sheet(p, MIRA, "s002")
    sheet(p, TOM, "s001")
    sh.write_pick(p, MIRA, SheetPickRecord(status="recommended", take_id="s002", reason="r", created="now"))
    sh.write_pick(p, TOM, SheetPickRecord(status="needs_you", reason="unsure", created="now"))
    atomic_write_text(sh.sheets_dir(p, MIRA) / "approved.json",
                      SheetApproval(take_id="s001", approved="now").model_dump_json())
    save_voice(root, "mira", VoiceSpec(description="soft", instruct="warm"))
    audition(root, "mira", "a001")
    rows = {r["id"]: r for r in client.get("/api/films/cottage/cast").json()}
    assert list(rows) == ["mira", "tom", "lighthouse"]
    m = rows["mira"]
    assert (m["token"], m["kind"], m["name"], m["needs_sheet"], m["needs_voice"]) == ("mira", "character", "Mira", True, True)
    assert (m["sheet_state"], m["voice_state"]) == ("approved", "auditioned")
    t = rows["tom"]
    assert (t["sheet_state"], t["voice_state"], t["needs_voice"]) == ("needs_you", "none", False)
    loc = rows["lighthouse"]
    assert (loc["kind"], loc["sheet_state"], loc["voice_state"], loc["needs_sheet"]) == ("location", "none", "n/a", True)
    sh.write_pick(p, LIGHTHOUSE, SheetPickRecord(status="recommended", take_id="s001", created="now"))
    rows = {r["id"]: r for r in client.get("/api/films/cottage/cast").json()}
    assert rows["lighthouse"]["sheet_state"] == "recommended"


def test_film_cast_detail_sheets_pick_refs_and_voice(studio_root, client):
    root = studio_root / "films" / "cottage"
    p = make_film(root)
    sheet(p, MIRA, "s001")
    sheet(p, MIRA, "s002", outcome="failed")
    sheet(p, MIRA, "s003", write_file=False)
    sh.write_pick(p, MIRA, SheetPickRecord(status="recommended", take_id="s001", reason="best",
                                           description_rewrite="rw", created="now"))
    atomic_write_text(sh.sheets_dir(p, MIRA) / "approved.json",
                      SheetApproval(take_id="s001", approved="now").model_dump_json())
    save_voice(root, "mira", VoiceSpec(description="soft", instruct="warm", approved="a002"))
    audition(root, "mira", "a001")
    audition(root, "mira", "a002")
    (voice_dir(root, "mira") / "auditions" / "a001.wav").unlink()
    d = client.get("/api/films/cottage/cast/mira").json()
    assert (d["id"], d["token"], d["kind"], d["name"]) == ("mira", "mira", "character", "Mira")
    assert d["description"] == "Mira, girl with red scarf"
    s = {x["id"]: x for x in d["sheets"]}
    assert s["s001"]["approved"] and s["s001"]["file"].startswith("/media/film/cottage/") and not s["s001"]["missing"]
    assert client.get(s["s001"]["file"]).status_code == 200
    assert s["s002"]["file"] is None and not s["s002"]["missing"] and s["s002"]["error"] == "boom"
    assert s["s003"]["file"] is None and s["s003"]["missing"] and not s["s003"]["approved"]
    assert d["pick"] == {"status": "recommended", "take_id": "s001", "reason": "best", "description_rewrite": "rw"}
    assert len(d["refs"]) == 2 and all(r.startswith("/media/film/cottage/bible/") for r in d["refs"])
    v = d["voice"]
    assert (v["description"], v["instruct"], v["source"], v["approved"]) == ("soft", "warm", "design", "a002")
    a = {x["id"]: x for x in v["auditions"]}
    assert a["a002"]["approved"] and a["a002"]["file"].endswith("a002.wav") and not a["a002"]["missing"]
    assert a["a001"]["file"] is None and a["a001"]["missing"] and not a["a001"]["approved"]
    assert (a["a002"]["text"], a["a002"]["verdict"], a["a002"]["duration"]) == ("Hello there.", "pass", 1.2)
    rows = {r["id"]: r for r in client.get("/api/films/cottage/cast").json()}
    assert rows["mira"]["voice_state"] == "approved"


def test_film_cast_detail_without_sheets_or_voice(studio_root, client):
    make_film(studio_root / "films" / "cottage")
    d = client.get("/api/films/cottage/cast/tom").json()
    assert d["sheets"] == [] and d["pick"] is None and d["voice"] is None and len(d["refs"]) == 2
    loc = client.get("/api/films/cottage/cast/lighthouse").json()
    assert loc["kind"] == "location" and loc["voice"] is None and loc["description"] == "inside a stone lighthouse"


def test_film_token_for_clashing_character_and_location(studio_root, client):
    root = studio_root / "films" / "cottage"
    make_film(root)
    loc = root / "bible/locations/mira"
    loc.mkdir(parents=True)
    (loc / "location.yaml").write_text(yaml.safe_dump({"name": "Mira Hall", "tokens": "a hall"}))
    rows = client.get("/api/films/cottage/cast").json()
    tokens = {(r["kind"], r["id"]): r["token"] for r in rows}
    assert tokens[("character", "mira")] == "character:mira" and tokens[("location", "mira")] == "location:mira"
    assert tokens[("character", "tom")] == "tom"
    d = client.get("/api/films/cottage/cast/location:mira").json()
    assert d["kind"] == "location" and d["name"] == "Mira Hall"
    assert client.get("/api/films/cottage/cast/mira").status_code == 404      # ambiguous bare id


def test_unknown_cast_token_is_404(studio_root, client):
    make_film(studio_root / "films" / "cottage")
    assert client.get("/api/films/cottage/cast/nobody").status_code == 404
    assert client.get("/api/films/cottage/cast/prop:x").status_code == 404
    make_story(studio_root / "stories" / "tale")
    assert client.get("/api/stories/tale/cast/nobody").status_code == 404


def make_story(root):
    root.mkdir(parents=True)
    (root / "story.yaml").write_text(yaml.safe_dump({"title": "Tale"}), encoding="utf-8")
    p = StoryProject.load(root)
    p.write_cast_if_absent("narrator", CastEntry(kind="voice", name="Narrator"))
    p.write_cast_if_absent("tom", CastEntry(kind="character", name="Old Tom", description="a grey sailor"))
    p.write_cast_if_absent("fort", CastEntry(kind="place", name="The Fort", description="stone walls"))
    p.write_cast_if_absent("ann", CastEntry(kind="character", name="Ann"))
    p.save_storyboard(Storyboard(script_hash="x", beats=[
        Beat(id="b001", kind="image", picture="a fort", cast=["fort", "tom"],
             lines=[Line(speaker="narrator", text="One."), Line(speaker="tom", text="We stay.")])]))
    return p


def story_sheet(p, cid, tid, write_file=True):
    folder = p.cast_dir(cid) / "sheets"
    folder.mkdir(parents=True, exist_ok=True)
    if write_file:
        Image.new("RGB", (8, 8)).save(folder / f"{tid}.png")
    p.write_record(folder, SheetTake(take_id=tid, cast_id=cid, file=f"{tid}.png", prompt="p", seed=1,
                                     template="t", width=8, height=8, created="now"), tid)


def story_audition(p, cid, aid):
    d = p.voice_dir(cid) / "auditions"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{aid}.wav").write_bytes(b"RIFF")
    rec = AuditionRecord(audition_id=aid, text="One.", instruct="calm", seed=2, engine="e", file=f"{aid}.wav",
                         duration=0.8, created="now", verdict="fail", reasons=["buzz"], wer=0.5)
    atomic_write_text(d / f"{aid}.json", rec.model_dump_json(indent=2))


def test_story_cast_rows(studio_root, client):
    p = make_story(studio_root / "stories" / "tale")
    story_sheet(p, "tom", "s001")
    story_sheet(p, "tom", "s002")
    story_sheet(p, "fort", "s001")
    p.set_cast_sheet("fort", "s001")
    story_audition(p, "narrator", "a001")
    save_voice_at(p.voice_dir("tom"), VoiceSpec(description="gruff", approved="a001"))
    rows = {r["id"]: r for r in client.get("/api/stories/tale/cast").json()}
    assert list(rows) == ["ann", "fort", "narrator", "tom"]
    assert (rows["narrator"]["kind"], rows["narrator"]["needs_sheet"], rows["narrator"]["needs_voice"]) == ("voice", False, True)
    assert (rows["narrator"]["sheet_state"], rows["narrator"]["voice_state"]) == ("none", "auditioned")
    assert (rows["tom"]["sheet_state"], rows["tom"]["voice_state"], rows["tom"]["token"]) == ("needs_you", "approved", "tom")
    assert (rows["tom"]["needs_sheet"], rows["tom"]["needs_voice"]) == (True, True)
    f = rows["fort"]
    assert (f["kind"], f["sheet_state"], f["voice_state"], f["needs_sheet"], f["needs_voice"]) == ("place", "approved", "n/a", True, False)
    assert (rows["ann"]["sheet_state"], rows["ann"]["voice_state"], rows["ann"]["needs_sheet"]) == ("none", "none", False)


def test_story_cast_detail(studio_root, client):
    p = make_story(studio_root / "stories" / "tale")
    story_sheet(p, "tom", "s001")
    story_sheet(p, "tom", "s002", write_file=False)
    p.set_cast_sheet("tom", "s001")
    story_audition(p, "tom", "a001")
    d = client.get("/api/stories/tale/cast/tom").json()
    assert (d["id"], d["token"], d["kind"], d["name"], d["description"]) == ("tom", "tom", "character", "Old Tom", "a grey sailor")
    s = {x["id"]: x for x in d["sheets"]}
    assert s["s001"]["approved"] and s["s001"]["file"].startswith("/media/story/tale/")
    assert client.get(s["s001"]["file"]).status_code == 200
    assert s["s002"]["file"] is None and s["s002"]["missing"] and not s["s002"]["approved"]
    assert d["pick"] is None and d["refs"] == []
    a = d["voice"]["auditions"][0]
    assert (a["id"], a["verdict"], a["reasons"], a["wer"], a["missing"]) == ("a001", "fail", ["buzz"], 0.5, False)
    assert client.get("/api/stories/tale/cast/fort").json()["voice"] is None
    assert client.get("/api/stories/tale/cast/ann").json()["sheets"] == []


def test_cast_gets_write_nothing(studio_root, client):
    root = studio_root / "films" / "cottage"
    p = make_film(root)
    shutil.rmtree(root / "bible/characters/tom/refs")
    sheet(p, MIRA, "s001")
    save_voice(root, "mira", VoiceSpec(description="soft"))
    sp = make_story(studio_root / "stories" / "tale")
    story_sheet(sp, "tom", "s001")
    before = snapshot(studio_root)
    for url in ("/api/films/cottage/cast", "/api/films/cottage/cast/mira", "/api/films/cottage/cast/tom",
                "/api/films/cottage/cast/lighthouse", "/api/stories/tale/cast", "/api/stories/tale/cast/tom",
                "/api/stories/tale/cast/ann", "/api/stories/tale/cast/fort"):
        assert client.get(url).status_code == 200, url
    assert snapshot(studio_root) == before


def test_film_cast_detail_has_edit_specs(studio_root, client):
    make_film(studio_root / "films" / "cottage")
    d = client.get("/api/films/cottage/cast/mira").json()
    assert [(f["path"], f["kind"]) for f in d["edit"]] == [("description", "textarea"), ("tokens", "textarea")]
    loc = client.get("/api/films/cottage/cast/lighthouse").json()
    assert [(f["path"], f["kind"]) for f in loc["edit"]] == [("tokens", "textarea")]


def test_story_cast_detail_has_edit_specs(studio_root, client):
    make_story(studio_root / "stories" / "tale")
    d = client.get("/api/stories/tale/cast/tom").json()
    assert [(f["path"], f["label"], f["kind"], f["value"]) for f in d["edit"]] == [
        ("name", "Name", "text", "Old Tom"), ("description", "Description", "textarea", "a grey sailor")]


def test_story_voice_licence_follows_the_approved_audition_engine(studio_root, client):
    p = make_story(studio_root / "stories" / "tale")
    story_audition(p, "tom", "a001")
    d = p.voice_dir("tom")
    rec = AuditionRecord.model_validate_json((d / "auditions" / "a001.json").read_text())
    atomic_write_text(d / "auditions" / "a001.json", rec.model_copy(update={"engine": "omnivoice"}).model_dump_json())
    save_voice_at(d, VoiceSpec(description="x", approved="a001"))
    lic = client.get("/api/stories/tale/cast/tom").json()["voice"]["licence"]
    assert lic["kind"] == "noncommercial" and "CC-BY-NC" in lic["text"]
    atomic_write_text(d / "auditions" / "a001.json", rec.model_copy(update={"engine": "qwen3"}).model_dump_json())
    assert client.get("/api/stories/tale/cast/tom").json()["voice"]["licence"] is None


def test_story_cast_rows_carry_the_voice_licence(studio_root, client):
    p = make_story(studio_root / "stories" / "tale")
    story_audition(p, "tom", "a001")
    d = p.voice_dir("tom")
    rec = AuditionRecord.model_validate_json((d / "auditions" / "a001.json").read_text())
    atomic_write_text(d / "auditions" / "a001.json", rec.model_copy(update={"engine": "omnivoice"}).model_dump_json())
    save_voice_at(d, VoiceSpec(description="x", approved="a001"))
    row = next(r for r in client.get("/api/stories/tale/cast").json() if r["id"] == "tom")
    assert row["voice_licence"] == "noncommercial"
    atomic_write_text(d / "auditions" / "a001.json", rec.model_copy(update={"engine": "qwen3"}).model_dump_json())
    row = next(r for r in client.get("/api/stories/tale/cast").json() if r["id"] == "tom")
    assert row["voice_licence"] is None


def test_story_cast_lists_with_one_malformed_voice_yaml(studio_root, client):
    p = make_story(studio_root / "stories" / "tale")
    d = p.voice_dir("tom")
    d.mkdir(parents=True, exist_ok=True)
    (d / "voice.yaml").write_text("description: [unclosed\n")
    r = client.get("/api/stories/tale/cast")
    assert r.status_code == 200
    rows = {x["id"]: x for x in r.json()}
    # the bad row falls back to the project's engine (legacy omnivoice here), like a voice with no spec
    assert rows["tom"]["voice_state"] == "none"
    assert rows["tom"]["voice_licence"] == rows["ann"]["voice_licence"] == "noncommercial"
