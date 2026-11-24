import yaml
from PIL import Image
from storykit.models import Beat, Card, ImageProblem, ImageTake, Line, LineTake, Storyboard
from storykit.project import StoryProject

from .helpers import snapshot


def image_take(p, beat, tid, **kw):
    folder = p.beat_images_dir(beat)
    folder.mkdir(parents=True, exist_ok=True)
    fields = dict(take_id=tid, beat=beat, file=f"{tid}.png", prompt="p", negative="n", seed=1, template="t",
                  width=8, height=8, inputs_hash="h", created="now")
    fields.update(kw)
    if fields["file"]:
        Image.new("RGB", (8, 8)).save(folder / fields["file"])
    p.write_record(folder, ImageTake(**fields), tid)


def line_take(p, beat, n, tid, **kw):
    folder = p.line_dir(beat, n)
    folder.mkdir(parents=True, exist_ok=True)
    fields = dict(take_id=tid, beat=beat, line=n, file=f"{tid}.wav", text_sent="Hi.", seed=1, engine="e",
                  inputs_hash="h", created="now", duration=1.5, verdict="pass", wer=0.0, transcript="hi")
    fields.update(kw)
    if fields["file"]:
        (folder / fields["file"]).write_bytes(b"RIFF")
    p.write_record(folder, LineTake(**fields), tid)


def make_story(root, title="Tale", board=True):
    root.mkdir(parents=True)
    (root / "story.yaml").write_text(yaml.safe_dump({"title": title}), encoding="utf-8")
    p = StoryProject.load(root)
    if not board:
        return p
    p.save_storyboard(Storyboard(script_hash="x", beats=[
        Beat(id="b001", kind="card", card=Card(type="title", title="The Tale", subtitle="Sub")),
        Beat(id="b002", kind="image", picture="a fort on a hill", cast=["narrator"], overlay="Fort, 1902",
             lines=[Line(speaker="narrator", text="One."), Line(speaker="narrator", text="Two.", take="t001")],
             image="i001"),
        Beat(id="b003", kind="image", picture="x" * 100, lines=[Line(speaker="narrator", text="Three.")]),
        Beat(id="b004", kind="card", card=Card(type="term", heading="Term", body="b")),
    ]))
    image_take(p, "b002", "i001")
    image_take(p, "b002", "i002", verdict="fail", problems=[ImageProblem(severity="minor", what="extra hand")])
    image_take(p, "b003", "i001")
    line_take(p, "b002", 2, "t001")
    line_take(p, "b002", 1, "t001")
    return p


def test_story_view_lists_beats_with_flags(studio_root, client):
    make_story(studio_root / "stories" / "fall", "The Fall")
    v = client.get("/api/stories/fall").json()
    assert (v["name"], v["title"], v["aspect"]) == ("fall", "The Fall", "16:9")
    assert v["status_line"] == "1/2 beats with a picture · 1/3 lines voiced"
    rows = {r["id"]: r for r in v["beats"]}
    assert [r["id"] for r in v["beats"]] == ["b001", "b002", "b003", "b004"]
    assert rows["b001"]["summary"] == "The Tale" and rows["b004"]["summary"] == "Term"
    assert rows["b002"]["summary"] == "a fort on a hill" and rows["b003"]["summary"] == "x" * 80
    assert rows["b002"]["image_picked"] and rows["b002"]["lines_voiced"] == 1 and rows["b002"]["lines_total"] == 2
    assert rows["b002"]["flags"] == ["needs_you", "stale"]  # line 1 has an ok take, no pick; the fixture's hashes are old
    assert rows["b003"]["flags"] == ["needs_you"]          # image takes but no pick
    assert rows["b001"]["flags"] == [] and rows["b001"]["thumb"] is None
    assert rows["b002"]["thumb"] == "/media/story/fall/beats/b002/images/i001.png"
    assert client.get(rows["b002"]["thumb"]).status_code == 200


def test_story_without_storyboard(studio_root, client):
    make_story(studio_root / "stories" / "fall", board=False)
    v = client.get("/api/stories/fall").json()
    assert v["beats"] == [] and v["status_line"] == "no storyboard yet"


def test_beat_detail_has_takes_and_lines(studio_root, client):
    make_story(studio_root / "stories" / "fall")
    d = client.get("/api/stories/fall/beats/b002").json()
    assert (d["id"], d["kind"], d["picture"], d["cast"], d["overlay"], d["card"]) == (
        "b002", "image", "a fort on a hill", ["narrator"], "Fort, 1902", None)
    t1, t2 = d["image_takes"]
    assert t1["id"] == "i001" and t1["picked"] and not t1["missing"] and t1["verdict"] == "unchecked"
    assert t2["id"] == "i002" and not t2["picked"] and t2["verdict"] == "fail" and t2["problems"] == ["extra hand"]
    assert client.get(t1["file"]).status_code == 200
    l1, l2 = d["lines"]
    assert (l1["n"], l1["picked"], l2["n"], l2["picked"]) == (1, None, 2, "t001")
    lt = l2["takes"][0]
    assert lt["picked"] and lt["verdict"] == "pass" and lt["duration"] == 1.5 and lt["transcript"] == "hi"
    assert not l1["takes"][0]["picked"]
    assert client.get(lt["file"]).status_code == 200


def test_card_beat_has_card_fields(studio_root, client):
    make_story(studio_root / "stories" / "fall")
    d = client.get("/api/stories/fall/beats/b001").json()
    assert d["kind"] == "card" and d["card"]["type"] == "title" and d["card"]["title"] == "The Tale"
    assert d["image_takes"] == [] and d["lines"] == []


def test_line_take_with_missing_file_is_missing(studio_root, client):
    p = make_story(studio_root / "stories" / "fall")
    (p.line_dir("b002", 2) / "t001.wav").unlink()
    (p.beat_images_dir("b002") / "i002.png").unlink()
    d = client.get("/api/stories/fall/beats/b002").json()
    lt = d["lines"][1]["takes"][0]
    assert lt["file"] is None and lt["missing"] is True and lt["id"] == "t001"
    assert d["image_takes"][1]["file"] is None and d["image_takes"][1]["missing"] is True


def test_failed_take_is_not_missing(studio_root, client):
    p = make_story(studio_root / "stories" / "fall")
    image_take(p, "b003", "i002", outcome="failed", error="boom", file=None)
    t = client.get("/api/stories/fall/beats/b003").json()["image_takes"][1]
    assert t["outcome"] == "failed" and t["error"] == "boom" and t["file"] is None and not t["missing"]


def test_unknown_beat_is_404(studio_root, client):
    make_story(studio_root / "stories" / "fall")
    assert client.get("/api/stories/fall/beats/b999").status_code == 404
    assert client.get("/api/stories/nope").status_code == 404
    assert client.get("/api/stories/nope/render").status_code == 404
    make_story(studio_root / "stories" / "empty", board=False)
    assert client.get("/api/stories/empty/beats/b001").status_code == 404


def test_running_flag_from_runner(studio_root, make_client):
    make_story(studio_root / "stories" / "fall")

    class Runner:
        def running_targets(self, kind, name):
            return {"b004"} if (kind, name) == ("story", "fall") else set()

    rows = {r["id"]: r for r in make_client(runner=Runner()).get("/api/stories/fall").json()["beats"]}
    assert rows["b004"]["flags"] == ["running"] and rows["b001"]["flags"] == []


def test_render_view(studio_root, client):
    p = make_story(studio_root / "stories" / "fall")
    assert client.get("/api/stories/fall/render").json() == {"preview": None, "final": None}
    p.export_dir.mkdir()
    (p.export_dir / "preview.mp4").write_bytes(b"x")
    r = client.get("/api/stories/fall/render").json()
    assert r["final"] is None and r["preview"]["file"] == "/media/story/fall/export/preview.mp4"
    assert r["preview"]["path"] == "export/preview.mp4"
    assert r["preview"]["rendered"] > 0 and client.get(r["preview"]["file"]).status_code == 200


def test_story_views_never_write(studio_root, client):
    p = make_story(studio_root / "stories" / "fall")
    make_story(studio_root / "stories" / "bare", board=False)
    before = snapshot(studio_root)
    for url in ("/api/stories/fall", "/api/stories/fall/beats/b002", "/api/stories/fall/beats/b004",
                "/api/stories/fall/beats/b003", "/api/stories/fall/render", "/api/stories/bare",
                "/api/stories/bare/render"):
        client.get(url)
    assert snapshot(studio_root) == before
    assert not p.logs_dir.exists()


def test_stale_flags_on_beats_and_lines(studio_root, client):
    make_story(studio_root / "stories" / "fall")
    rows = {r["id"]: r for r in client.get("/api/stories/fall").json()["beats"]}
    assert "stale" in rows["b002"]["flags"]                 # the picked image carries an old hash
    assert "stale" not in rows["b001"]["flags"] and "stale" not in rows["b003"]["flags"]   # nothing picked
    d = client.get("/api/stories/fall/beats/b002").json()
    assert d["image_stale"] is True
    assert [ln["stale"] for ln in d["lines"]] == [False, False]   # no voice here, so no line hash to differ (see test_edits_story)
    d = client.get("/api/stories/fall/beats/b001").json()
    assert d["image_stale"] is False and [f["path"] for f in d["edit"]][0] == "card.title"


def make_panels(root):
    """b002 picked and clean; b003 flagged (takes, no pick); b004 picked, fresh, failed its check; b005 picked with
    a minor note; b006 a card; b007 a clean picture with a line waiting for a pick."""
    from storykit.images import current_image_hash
    p = make_story(root, board=False)
    beats = [
        Beat(id="b002", kind="image", picture="a fort", lines=[Line(speaker="narrator", text="The fort stood.")],
             image="i001"),
        Beat(id="b003", kind="image", picture="a hill", lines=[Line(speaker="narrator", text="A hill rose.")]),
        Beat(id="b004", kind="image", picture="a ship", lines=[Line(speaker="narrator", text="Ships sailed.")],
             image="i001"),
        Beat(id="b005", kind="image", picture="a road", hold=2.0, image="i001"),
        Beat(id="b006", kind="card", card=Card(type="title", title="The End")),
        Beat(id="b007", kind="image", picture="a gate", lines=[Line(speaker="narrator", text="The gate opened.")],
             image="i001"),
    ]
    p.save_storyboard(Storyboard(script_hash="x", beats=beats))
    image_take(p, "b002", "i001", verdict="pass")
    image_take(p, "b003", "i001", verdict="fail", problems=[
        ImageProblem(severity="blocker", what="The hand has six fingers. It should have five."),
        ImageProblem(severity="minor", what="Too dark.")])
    image_take(p, "b003", "i002", verdict="fail", problems=[
        ImageProblem(severity="blocker", what="The hill is missing! Draw it again.")])
    b004 = next(b for b in p.storyboard().beats if b.id == "b004")
    image_take(p, "b004", "i001", verdict="fail", inputs_hash=current_image_hash(p, b004),
               problems=[ImageProblem(severity="blocker", what="The ship is upside down? Turn it over.")])
    image_take(p, "b005", "i001", verdict="pass",
               problems=[ImageProblem(severity="minor", what="The road bends left. That is fine.")])
    image_take(p, "b007", "i001", verdict="pass")
    line_take(p, "b007", 1, "t001", verdict="fail", reasons=["Says fort, e.g. as fart. Try again."])
    return p


def test_beat_rows_carry_line_note_and_needs_you(studio_root, client):
    make_panels(studio_root / "stories" / "fall")
    rows = {r["id"]: r for r in client.get("/api/stories/fall").json()["beats"]}
    pick = lambda r: (r["line"], r["note"], r["needs_you"], r["waiting"])   # noqa: E731
    assert pick(rows["b002"]) == ("The fort stood.", "approved ✓", False, None)
    # takes but no pick: waits on you, with the newest take's first problem, first sentence only
    assert pick(rows["b003"]) == ("A hill rose.", "The hill is missing!", True, "image")
    assert rows["b003"]["flags"][0] == "needs_you"
    assert rows["b003"]["thumb"].endswith("/b003/images/i002.png")   # the take waiting for you is the picture
    # a fresh pick that failed its check is done for the Images stage ("flagged by the check"), so it does not
    # wait on you; its first problem is the (pencil) note
    assert pick(rows["b004"])[1:] == ("The ship is upside down?", False, None)
    assert "needs_you" not in rows["b004"]["flags"]
    # a pick with only a minor problem reads approved
    assert pick(rows["b005"]) == (None, "approved ✓", False, None)
    assert pick(rows["b006"]) == (None, None, False, None)
    # only a line waits: the note is that take's first reason, and the abbreviation does not end the sentence
    assert pick(rows["b007"]) == ("The gate opened.", "Says fort, e.g. as fart.", True, "line")


def test_first_sentence_keeps_abbreviations():
    from studio.views.story import first_sentence
    assert first_sentence("Too dark, i.e. muddy. Brighten it.") == "Too dark, i.e. muddy."
    assert first_sentence("Dr. Moon is missing. Add him.") == "Dr. Moon is missing."
    assert first_sentence("Props, etc. clutter the frame! Remove them.") == "Props, etc. clutter the frame!"
    assert first_sentence("No full stop") == "No full stop"
