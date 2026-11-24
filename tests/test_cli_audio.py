from __future__ import annotations

import subprocess
import sys

import yaml
from typer.testing import CliRunner

from filmkit import cli_audio
from filmkit.audio.backend import FakeVoiceBackend
from filmkit.audio.voices import VoiceSpec, load_voice, reference_path, save_voice
from filmkit.cli import app

runner = CliRunner()

LINE = "It will reach the sea."
FAKE_VOICE_AND_BRAIN = {"FILMKIT_FAKE_VOICE": "1", "FILMKIT_FAKE_BRAIN": "1"}
FAKE_VOICE = {"FILMKIT_FAKE_VOICE": "1"}


def run(*args, env=None, **kw):
    return runner.invoke(app, [str(a) for a in args], env=dict(env or {}), **kw)


def _add_dialogue(root, dialogue):
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] in dialogue:
            s["dialogue"] = dialogue[s["id"]]
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))


def _set_audio_url(root, url):
    film = yaml.safe_load((root / "film.yaml").read_text())
    film["audio"] = {"url": url, "engine": "omnivoice"}
    (root / "film.yaml").write_text(yaml.safe_dump(film))


def _write_broken_voice_yaml(root, cid):
    path = root / "bible/characters" / cid / "voice/voice.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("source: [not, a, valid, source\n")  # unterminated flow sequence


# --- filmkit --help -----------------------------------------------------------------

def test_help_lists_voices_and_dialogue():
    r = run("--help")
    assert r.exit_code == 0
    assert "voices" in r.output
    assert "dialogue" in r.output


def test_cli_audio_is_importable_standalone_and_still_registers_its_commands():
    """`cli_audio.py` must not depend on `filmkit.cli` having already loaded -- it's
    importable entirely on its own, in a fresh interpreter, before anything else touches
    `filmkit`. Registration happens through `cli.py` calling `cli_audio.register(app)`,
    not as a side effect of import order."""
    r = subprocess.run(
        [sys.executable, "-c", "import filmkit.cli_audio; print('ok')"],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "ok"

    r = run("--help")
    assert r.exit_code == 0
    assert "voices" in r.output
    assert "dialogue" in r.output


# --- voices draft ------------------------------------------------------------------

def test_voices_draft_writes_and_then_keeps_voice_yaml(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})

    r = run("voices", "draft", "-p", root, env=FAKE_VOICE_AND_BRAIN)
    assert r.exit_code == 0, r.output
    assert "wrote voice.yaml for mira" in r.output

    spec = load_voice(root, "mira")
    assert spec is not None and spec.source == "design" and spec.description

    r2 = run("voices", "draft", "-p", root, env=FAKE_VOICE_AND_BRAIN)
    assert r2.exit_code == 0, r2.output
    assert "kept your voice.yaml for mira" in r2.output
    # the filmmaker's draft is untouched by the second run
    assert load_voice(root, "mira").description == spec.description


def test_voices_draft_can_be_limited_to_named_characters(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}", "s01_sh02": "TOM: Hello there."})

    r = run("voices", "draft", "tom", "-p", root, env=FAKE_VOICE_AND_BRAIN)
    assert r.exit_code == 0, r.output
    assert "wrote voice.yaml for tom" in r.output
    assert "mira" not in r.output
    assert load_voice(root, "mira") is None
    assert load_voice(root, "tom") is not None


def test_voices_draft_with_no_dialogue_anywhere_exits_0(make_project):
    root = make_project()
    r = run("voices", "draft", "-p", root, env=FAKE_VOICE_AND_BRAIN)
    assert r.exit_code == 0, r.output
    assert "no characters with dialogue to draft a voice for" in r.output


def test_voices_draft_named_id_with_no_lines_exits_2(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})  # only mira has a line; tom has none

    r = run("voices", "draft", "tom", "-p", root, env=FAKE_VOICE_AND_BRAIN)
    assert r.exit_code == 2, r.output
    assert "tom" in r.output and "mira" in r.output
    assert load_voice(root, "tom") is None


def test_voices_draft_unknown_character_exits_2(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})

    r = run("voices", "draft", "herro", "-p", root, env=FAKE_VOICE_AND_BRAIN)
    assert r.exit_code == 2, r.output
    assert "unknown character 'herro'" in r.output and "mira" in r.output
    assert not (root / "bible/characters/herro").exists()


def test_voices_draft_with_a_broken_voice_yaml_does_not_crash(make_project):
    # draft never parses an existing voice.yaml (it only checks the file exists), so a
    # broken one for the character being drafted is reported as already having a voice,
    # not a crash.
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    _write_broken_voice_yaml(root, "mira")

    r = run("voices", "draft", "-p", root, env=FAKE_VOICE_AND_BRAIN)
    assert r.exit_code == 0, r.output
    assert "kept your voice.yaml for mira" in r.output


def test_voices_draft_pending_drafts_only_speakers_without_a_voice(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}", "s01_sh02": "TOM: Hello there."})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))

    r = run("voices", "draft", "--pending", "-p", root, env=FAKE_VOICE_AND_BRAIN)
    assert r.exit_code == 0, r.output
    assert "wrote voice.yaml for tom" in r.output
    assert "mira" not in r.output                       # not even drafted and kept
    assert load_voice(root, "mira").description == "a warm, low voice"

    r = run("voices", "draft", "--pending", "-p", root, env=FAKE_VOICE_AND_BRAIN)
    assert r.exit_code == 0, r.output
    assert "every speaker already has a voice" in r.output


def test_voices_draft_pending_with_named_characters_exits_2(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    r = run("voices", "draft", "mira", "--pending", "-p", root, env=FAKE_VOICE_AND_BRAIN)
    assert r.exit_code == 2, r.output
    assert "not both" in r.output
    assert load_voice(root, "mira") is None


# --- voices audition ------------------------------------------------------------------

def test_voices_audition_writes_auditions(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))

    r = run("voices", "audition", "mira", "-p", root, "--candidates", "2", "--seed", "1",
            env=FAKE_VOICE)
    assert r.exit_code == 0, r.output
    wavs = sorted((root / "bible/characters/mira/voice/auditions").glob("*.wav"))
    assert [w.name for w in wavs] == ["a001.wav", "a002.wav"]
    # Rich wraps long paths across lines under the CliRunner's narrow default width, so
    # check the filenames rather than the exact (possibly line-broken) full path.
    assert "a001.wav" in r.output and "a002.wav" in r.output


def test_voices_audition_prints_the_resulting_voice_design(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))

    r = run("voices", "audition", "mira", "-p", root, "--candidates", "1", "--seed", "1",
            env=FAKE_VOICE)
    assert r.exit_code == 0, r.output
    assert "mira voice design: a warm, low voice" in r.output


def test_voices_audition_prints_none_for_an_empty_voice_design(make_project, monkeypatch):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))

    class _BlankInstructBackend(FakeVoiceBackend):
        def describe(self, description, engine=None):
            return "", []

    monkeypatch.setattr(cli_audio, "make_voice_backend", lambda film: _BlankInstructBackend())
    r = run("voices", "audition", "mira", "-p", root, "--candidates", "1", "--seed", "1")
    assert r.exit_code == 0, r.output
    assert "mira voice design: (none)" in r.output


def test_voices_audition_reports_unmatched_description_phrases(make_project, monkeypatch):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a warm voice, wearing a purple hat"))

    class _UnmatchedBackend(FakeVoiceBackend):
        def describe(self, description, engine=None):
            return description.lower(), ["purple hat"]

    monkeypatch.setattr(cli_audio, "make_voice_backend", lambda film: _UnmatchedBackend())
    r = run("voices", "audition", "mira", "-p", root, "--candidates", "1", "--seed", "1")
    assert r.exit_code == 0, r.output
    assert "not used from your description: purple hat" in r.output


def test_voices_audition_uses_default_line_when_character_has_no_lines(make_project):
    root = make_project()
    save_voice(root, "tom", VoiceSpec(description="a gruff voice"))

    r = run("voices", "audition", "tom", "-p", root, "--candidates", "1", "--seed", "1",
            env=FAKE_VOICE)
    assert r.exit_code == 0, r.output
    [sidecar] = sorted((root / "bible/characters/tom/voice/auditions").glob("*.json"))
    assert "This is how I sound when I speak." in sidecar.read_text()


def test_voices_audition_prints_pass_and_fail_per_candidate(make_project, monkeypatch):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    backend = FakeVoiceBackend(transcripts={LINE: [LINE, ""]})
    monkeypatch.setattr(cli_audio, "make_voice_backend", lambda film: backend)

    r = run("voices", "audition", "mira", "-p", root, "--candidates", "2", "--seed", "1")
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    a001_line = next(line for line in lines if "a001.wav" in line)
    a002_line = next(line for line in lines if "a002.wav" in line)
    assert a001_line.rstrip().endswith("pass")
    assert "FAIL:" in a002_line


def test_voices_audition_hints_when_most_new_candidates_fail(make_project, monkeypatch):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="female, child, high pitch, indian accent"))
    backend = FakeVoiceBackend(transcripts={LINE: ["", "", "", LINE]})
    monkeypatch.setattr(cli_audio, "make_voice_backend", lambda film: backend)

    r = run("voices", "audition", "mira", "-p", root, "--candidates", "4", "--seed", "1")
    assert r.exit_code == 0, r.output
    unwrapped = r.output.replace("\n", "")   # rich hard-wraps long lines at the terminal width
    assert ("most candidates failed — try removing the pitch or the accent from instruct "
            "in voice.yaml") in unwrapped


def test_voices_audition_no_buzz_hint_when_candidates_only_drop_words(make_project, monkeypatch):
    # a candidate that drops a word fails (its line would be a wrong ref_text), but it is speech, not buzz
    root = make_project()
    long_line = "It will reach the sea by the morning tide."
    _add_dialogue(root, {"s01_sh01": f"MIRA: {long_line}"})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    backend = FakeVoiceBackend(transcripts={long_line: ["It will reach the sea by the morning."]})
    monkeypatch.setattr(cli_audio, "make_voice_backend", lambda film: backend)

    r = run("voices", "audition", "mira", "-p", root, "--candidates", "3", "--seed", "1")
    assert r.exit_code == 0, r.output
    unwrapped = r.output.replace("\n", "")
    assert 'FAIL: words differ from the text: dropped "tide"' in unwrapped
    assert "most candidates failed" not in unwrapped


def test_voices_audition_no_hint_when_most_new_candidates_pass(make_project, monkeypatch):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    backend = FakeVoiceBackend(transcripts={LINE: ["", LINE, LINE, LINE]})
    monkeypatch.setattr(cli_audio, "make_voice_backend", lambda film: backend)

    r = run("voices", "audition", "mira", "-p", root, "--candidates", "4", "--seed", "1")
    assert r.exit_code == 0, r.output
    assert "most candidates failed" not in r.output


def test_voices_audition_unknown_character_exits_2_and_creates_nothing(make_project):
    root = make_project()
    r = run("voices", "audition", "herro", "-p", root, env=FAKE_VOICE)
    assert r.exit_code == 2, r.output
    assert "unknown character 'herro'" in r.output and "mira" in r.output
    assert not (root / "bible/characters/herro").exists()


def test_voices_audition_with_a_broken_voice_yaml_exits_2(make_project):
    root = make_project()
    _write_broken_voice_yaml(root, "mira")
    r = run("voices", "audition", "mira", "-p", root, env=FAKE_VOICE)
    assert r.exit_code == 2, r.output


def _ready_voice(root, cid):
    save_voice(root, cid, VoiceSpec(instruct="female", seed=7, ref_text="Hello.", approved="a001"))
    reference_path(root, cid).write_bytes(b"reference-audio")


def _auditions(root, cid):
    d = root / "bible/characters" / cid / "voice/auditions"
    return sorted(w.name for w in d.glob("*.wav")) if d.is_dir() else []


def test_voices_audition_pending_skips_ready_voices(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}", "s01_sh02": "TOM: Hello there."})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    _ready_voice(root, "tom")

    r = run("voices", "audition", "--pending", "-p", root, "--candidates", "1", "--seed", "1", env=FAKE_VOICE)
    assert r.exit_code == 0, r.output
    assert _auditions(root, "mira") == ["a001.wav"]
    assert _auditions(root, "tom") == []                # an approved voice gets no fresh candidates


def test_voices_audition_pending_skips_voices_waiting_for_you(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}", "s01_sh02": "TOM: Hello there."})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    save_voice(root, "tom", VoiceSpec(description="a tall boy"))
    run("voices", "audition", "tom", "-p", root, "--candidates", "1", "--seed", "1", env=FAKE_VOICE)
    assert _auditions(root, "tom") == ["a001.wav"]

    r = run("voices", "audition", "--pending", "-p", root, "--candidates", "1", "--seed", "1", env=FAKE_VOICE)
    assert r.exit_code == 0, r.output
    assert _auditions(root, "mira") == ["a001.wav"]
    assert _auditions(root, "tom") == ["a001.wav"]      # its auditions still wait for you

    r = run("voices", "audition", "--pending", "-p", root, env=FAKE_VOICE)
    assert r.exit_code == 0, r.output
    assert "no voice is waiting for auditions" in r.output
    assert _auditions(root, "mira") == ["a001.wav"] and _auditions(root, "tom") == ["a001.wav"]


def test_voices_audition_without_ids_still_auditions_every_speaker(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}", "s01_sh02": "TOM: Hello there."})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    save_voice(root, "tom", VoiceSpec(description="a tall boy"))
    run("voices", "audition", "tom", "-p", root, "--candidates", "1", "--seed", "1", env=FAKE_VOICE)

    r = run("voices", "audition", "-p", root, "--candidates", "1", "--seed", "1", env=FAKE_VOICE)
    assert r.exit_code == 0, r.output
    assert _auditions(root, "mira") == ["a001.wav"]
    assert _auditions(root, "tom") == ["a001.wav", "a002.wav"]


def test_voices_audition_pending_with_named_characters_exits_2(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    r = run("voices", "audition", "mira", "--pending", "-p", root, env=FAKE_VOICE)
    assert r.exit_code == 2, r.output
    assert "not both" in r.output
    assert _auditions(root, "mira") == []


# --- voices approve ------------------------------------------------------------------

def test_voices_approve_sets_the_reference(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    run("voices", "audition", "mira", "-p", root, "--candidates", "1", "--seed", "1", env=FAKE_VOICE)

    r = run("voices", "approve", "mira", "a001", "-p", root)
    assert r.exit_code == 0, r.output

    spec = load_voice(root, "mira")
    assert spec.approved == "a001" and spec.ref_text == LINE
    assert reference_path(root, "mira").exists()


def test_voices_approve_unknown_audition_exits_2(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    r = run("voices", "approve", "mira", "a999", "-p", root)
    assert r.exit_code == 2
    assert "a999" in r.output


def test_voices_approve_unknown_character_exits_2_and_creates_nothing(make_project):
    root = make_project()
    r = run("voices", "approve", "herro", "a001", "-p", root)
    assert r.exit_code == 2, r.output
    assert "unknown character 'herro'" in r.output and "mira" in r.output
    assert not (root / "bible/characters/herro").exists()


def test_voices_approve_with_a_broken_voice_yaml_exits_2(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    run("voices", "audition", "mira", "-p", root, "--candidates", "1", "--seed", "1", env=FAKE_VOICE)
    _write_broken_voice_yaml(root, "mira")

    r = run("voices", "approve", "mira", "a001", "-p", root)
    assert r.exit_code == 2, r.output


def test_voices_approve_refuses_a_failed_audition_without_force(make_project, monkeypatch):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    backend = FakeVoiceBackend(transcripts={LINE: ""})
    monkeypatch.setattr(cli_audio, "make_voice_backend", lambda film: backend)
    run("voices", "audition", "mira", "-p", root, "--candidates", "1", "--seed", "1")

    r = run("voices", "approve", "mira", "a001", "-p", root)
    assert r.exit_code == 2, r.output
    assert "did not pass its check" in r.output and "--force" in r.output
    assert not reference_path(root, "mira").exists()


def test_voices_approve_force_approves_a_failed_audition(make_project, monkeypatch):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    backend = FakeVoiceBackend(transcripts={LINE: ""})
    monkeypatch.setattr(cli_audio, "make_voice_backend", lambda film: backend)
    run("voices", "audition", "mira", "-p", root, "--candidates", "1", "--seed", "1")

    r = run("voices", "approve", "mira", "a001", "--force", "-p", root)
    assert r.exit_code == 0, r.output
    assert reference_path(root, "mira").exists()


# --- voices transcribe ------------------------------------------------------------------

def test_voices_transcribe_unknown_character_exits_2_and_creates_nothing(make_project):
    root = make_project()
    r = run("voices", "transcribe", "herro", "-p", root, env=FAKE_VOICE)
    assert r.exit_code == 2, r.output
    assert "unknown character 'herro'" in r.output and "mira" in r.output
    assert not (root / "bible/characters/herro").exists()


def test_voices_transcribe_with_a_broken_voice_yaml_exits_2(make_project):
    root = make_project()
    path = reference_path(root, "mira")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"some audio bytes")
    _write_broken_voice_yaml(root, "mira")

    r = run("voices", "transcribe", "mira", "-p", root, env=FAKE_VOICE)
    assert r.exit_code == 2, r.output


# --- voices list ------------------------------------------------------------------

def test_voices_list_with_a_broken_voice_yaml_exits_2(make_project):
    root = make_project()
    _write_broken_voice_yaml(root, "mira")
    r = run("voices", "list", "-p", root)
    assert r.exit_code == 2, r.output


# --- dialogue ------------------------------------------------------------------

def _ready_project(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(instruct="female, young", seed=7,
                                       ref_text="Hello there.", approved="a001"))
    path = reference_path(root, "mira")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"reference-audio")
    return root


def test_dialogue_generates_a_take_and_writes_the_report(make_project):
    root = _ready_project(make_project)

    r = run("dialogue", "-p", root, "--seed", "1", env=FAKE_VOICE)
    assert r.exit_code == 0, r.output
    assert "d001" in r.output and "pass" in r.output

    report = root / "export/dialogue_report.md"
    assert report.exists()
    assert "report:" in r.output and "dialogue_report.md" in r.output
    assert (root / "takes/s01_sh01/dialogue/d001.wav").exists()


def test_dialogue_then_approve_sets_the_shot_length(make_project):
    from filmkit.project import Project

    root = _ready_project(make_project)
    before = Project.load(root).shot("s01_sh01").duration
    run("dialogue", "-p", root, "--seed", "1", env=FAKE_VOICE)

    r = run("approve", "s01_sh01", "d001", "-p", root)
    assert r.exit_code == 0, r.output
    assert "approved dialogue d001" in r.output

    reloaded = Project.load(root).shot("s01_sh01")
    assert reloaded.duration != before
    assert reloaded.approved.dialogue == "d001"


def test_dialogue_exits_1_when_a_take_fails(make_project, monkeypatch):
    from filmkit.audio.backend import VoiceError

    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(instruct="female, young", seed=7,
                                       ref_text="Hello there.", approved="a001"))
    path = reference_path(root, "mira")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"reference-audio")
    film = yaml.safe_load((root / "film.yaml").read_text())
    film["audio"] = {"takes_per_line": 1}
    (root / "film.yaml").write_text(yaml.safe_dump(film))

    backend = FakeVoiceBackend(errors={LINE: VoiceError("timed out")})
    monkeypatch.setattr(cli_audio, "make_voice_backend", lambda film: backend)
    r = run("dialogue", "-p", root, "--seed", "1")
    assert r.exit_code == 1, r.output
    assert "needs_you" in r.output


def test_dialogue_exits_2_when_voicestudio_is_not_running(make_project):
    root = _ready_project(make_project)
    _set_audio_url(root, "http://127.0.0.1:9")

    r = run("dialogue", "-p", root)
    assert r.exit_code == 2, r.output
    assert "open the VoiceStudio app" in r.output


# --- voices approve / transcribe never lose your own recording --------------------------

def test_voices_approve_refuses_to_overwrite_your_recording_then_replace_reference_forces_it(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    run("voices", "audition", "mira", "-p", root, "--candidates", "1", "--seed", "1", env=FAKE_VOICE)
    path = reference_path(root, "mira")
    path.write_bytes(b"my own recording")

    r = run("voices", "approve", "mira", "a001", "-p", root)
    assert r.exit_code == 2, r.output
    assert "--replace-reference" in r.output
    assert path.read_bytes() == b"my own recording"

    r = run("voices", "approve", "mira", "a001", "--replace-reference", "-p", root)
    assert r.exit_code == 0, r.output
    assert load_voice(root, "mira").approved == "a001"
    assert path.read_bytes() != b"my own recording"


def test_voices_transcribe_switches_a_drafted_voice_to_your_recording(make_project):
    root = make_project()
    _add_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a warm, low voice"))
    wav = FakeVoiceBackend().synthesize("Hello there.", engine="omnivoice", seed=1, language=None,
                                        effect_preset="raw").wav
    path = reference_path(root, "mira")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(wav)

    r = run("voices", "transcribe", "mira", "-p", root, env=FAKE_VOICE)
    assert r.exit_code == 0, r.output
    assert "now uses your recording" in r.output
    spec = load_voice(root, "mira")
    assert spec.source == "clone" and spec.ref_text == "Hello there."


# --- approve: what the dialogue approval line says -------------------------------------------

def _take_on_disk(root, take_id="d001", **kw):
    from filmkit.audio.takes import DialogueTake, write_dialogue_take
    from filmkit.audio.voices import voice_hash

    fields = dict(take_id=take_id, shot_id="s01_sh01", outcome="ok", speaker="mira", text=LINE,
                  engine="omnivoice", voice_hash=voice_hash(root, "mira"), file=f"{take_id}.wav",
                  duration=1.2, verdict="pass")
    fields.update(kw)
    write_dialogue_take(root, DialogueTake(**fields))


def _ok_video_take(root):
    from filmkit.models import TakeRecord
    from filmkit.project import Project

    d = Project.load(root).take_dir("s01_sh01", "video")
    rec = TakeRecord(take_id="v001", shot_id="s01_sh01", outcome="ok", file="v001.mp4")
    (d / "v001.json").write_text(rec.model_dump_json())
    (d / "v001.mp4").write_bytes(b"video")


def test_approve_dialogue_after_a_video_that_it_fits_says_only_approved(make_project):
    from filmkit.project import Project

    root = _ready_project(make_project)
    _take_on_disk(root, duration=1.2)                          # + tail 0.3 = 1.5 fits the 2 s shot
    _ok_video_take(root)
    Project.load(root).update_shot("s01_sh01", lambda s: setattr(s, "duration", 2.0))

    r = run("approve", "s01_sh01", "d001", "-p", root)

    assert r.exit_code == 0, r.output
    assert "s01_sh01: approved dialogue d001" in r.output
    assert "shot is now" not in r.output and "runs past" not in r.output
    assert Project.load(root).shot("s01_sh01").duration == 2.0


def test_approve_dialogue_with_an_unknown_length_says_the_shot_is_unchanged(make_project):
    root = _ready_project(make_project)
    _take_on_disk(root, duration=None, verdict="fail")

    r = run("approve", "s01_sh01", "d001", "-p", root)

    assert r.exit_code == 0, r.output
    assert "take length unknown — shot length unchanged" in r.output


def test_approve_dialogue_longer_than_a_clip_sets_the_length_and_warns(make_project):
    root = _ready_project(make_project)
    _take_on_disk(root, duration=5.0, verdict="fail")

    r = run("approve", "s01_sh01", "d001", "-p", root)

    assert r.exit_code == 0, r.output
    output = " ".join(r.output.split())          # Rich wraps long lines
    assert "shot is now 4.00 s; line runs past the shot by 1.30 s" in output


def test_approve_recommended_skips_dialogue_for_a_malformed_voice_yaml(make_project):
    from filmkit.audio.report import write_dialogue_report
    from filmkit.project import Project

    root = _ready_project(make_project)
    _take_on_disk(root)
    (root / "bible/characters/mira/voice/voice.yaml").write_text("source: not-a-real-source\n")

    r = run("approve", "--recommended", "s01_sh01", "-p", root)

    assert r.exit_code == 0, r.output
    assert "approved dialogue" not in r.output
    project = Project.load(root)
    assert project.shot("s01_sh01").approved.dialogue is None
    assert "## s01_sh01 — skipped" in write_dialogue_report(project, None).read_text()


def test_approve_recommended_skips_dialogue_without_a_reference(make_project):
    from filmkit.project import Project

    root = _ready_project(make_project)
    _take_on_disk(root)
    reference_path(root, "mira").unlink()

    r = run("approve", "--recommended", "s01_sh01", "-p", root)

    assert r.exit_code == 0, r.output
    assert "approved dialogue" not in r.output
    assert Project.load(root).shot("s01_sh01").approved.dialogue is None


# --- voices list: ready column ----------------------------------------------------------------

def test_voices_list_shows_whether_each_voice_is_ready(make_project):
    root = _ready_project(make_project)          # mira: approved design voice with a reference

    r = run("voices", "list", "-p", root)

    assert r.exit_code == 0, r.output
    assert "ready" in r.output
    assert "yes" in r.output
    assert "no voice" in r.output                 # tom has no voice at all


# --- dialogue: unknown shots and project errors -------------------------------------------------

def test_dialogue_unknown_shot_exits_2_with_the_known_ids(make_project):
    root = _ready_project(make_project)

    r = run("dialogue", "s01_sh01", "nope", "-p", root, env=FAKE_VOICE)

    assert r.exit_code == 2, r.output
    assert isinstance(r.exception, SystemExit)
    output = " ".join(r.output.split())
    assert "unknown shot 'nope'" in output
    assert "s01_sh01, s01_sh02, s02_sh01" in output
    assert not (root / "takes/s01_sh01/dialogue").exists()   # nothing generated


def test_dialogue_project_error_during_the_run_exits_2_cleanly(make_project, monkeypatch):
    from filmkit.project import ProjectError

    root = _ready_project(make_project)

    def boom(*args, **kwargs):
        raise ProjectError("shots.yaml changed under us")

    monkeypatch.setattr(cli_audio, "direct_dialogue", boom)
    r = run("dialogue", "-p", root, env=FAKE_VOICE)

    assert r.exit_code == 2, r.output
    assert isinstance(r.exception, SystemExit)
    assert "shots.yaml changed under us" in r.output


def test_voices_revoice_switches_the_engine_and_sets_designed_voices_aside(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(instruct="female, young", seed=7, ref_text="Hello.", approved="a001"))
    reference_path(root, "mira").write_bytes(b"ref")
    before = yaml.safe_load((root / "film.yaml").read_text())
    r = runner.invoke(app, ["voices", "revoice", "-p", str(root)])
    assert r.exit_code == 0, r.output
    assert "set aside mira" in r.output and "acs film voices audition --pending" in r.output
    film = yaml.safe_load((root / "film.yaml").read_text())
    assert film["audio"]["engine"] == "qwen3" and film["title"] == before["title"] and film["fps"] == before["fps"]
    assert not reference_path(root, "mira").exists()
    assert len(list((root / "bible/characters/mira").glob("voice.prev-*"))) == 1
    bad = runner.invoke(app, ["voices", "revoice", "--engine", " ", "-p", str(root)])
    assert bad.exit_code == 1


def test_voices_revoice_leaves_a_recorded_voice_alone(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(source="clone", engine="omnivoice", ref_text="Hello."))
    reference_path(root, "mira").write_bytes(b"my recording")
    r = runner.invoke(app, ["voices", "revoice", "-p", str(root)])
    assert r.exit_code == 0, r.output
    assert reference_path(root, "mira").read_bytes() == b"my recording"
    assert load_voice(root, "mira").engine is None
    assert not list((root / "bible/characters/mira").glob("voice.prev-*"))


def test_voices_revoice_with_a_malformed_voice_yaml_changes_nothing(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(instruct="female, young", seed=7, ref_text="Hello.", approved="a001"))
    reference_path(root, "mira").write_bytes(b"ref")
    bad = root / "bible/characters/tom/voice"
    bad.mkdir(parents=True)
    (bad / "voice.yaml").write_text("description: [unclosed\n")
    film_before = (root / "film.yaml").read_text()
    r = runner.invoke(app, ["voices", "revoice", "-p", str(root)])
    assert r.exit_code == 1 and "Traceback" not in r.output
    assert (root / "film.yaml").read_text() == film_before
    assert reference_path(root, "mira").read_bytes() == b"ref"
    assert not list((root / "bible/characters").glob("*/voice.prev-*"))
