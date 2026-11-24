import pytest

from filmkit.audio.backend import FakeVoiceBackend, VoiceError
from filmkit.audio.voices import VoiceSpec, reference_path_at, save_voice_at
from storykit.models import Beat, CastEntry, Line, LineTake, Storyboard
from storykit.project import StoryError
from storykit.voice import (best_line_take, judge, line_hash, pick_line, run_voice, speak_line, spoken_form,
                            voice_problems)

TEN = "one two three four five six seven eight nine ten"


def test_spoken_form_whole_words_case_sensitive():
    p = {"SQL": "sequel"}
    assert spoken_form("SQL and SQLite and sql", p) == "sequel and SQLite and sql"


def test_spoken_form_longest_first_and_punctuation():
    p = {"New York": "Noo York", "New York City": "the big city", "C++": "see plus plus"}
    assert spoken_form("New York City, New York, C++ rocks", p) == "the big city, Noo York, see plus plus rocks"


def test_spoken_form_single_pass():
    assert spoken_form("New York City", {"New York City": "New York", "New York": "Noo York"}) == "New York"
    assert spoken_form("a b", {"a": "b", "b": "c"}) == "b c"


def test_line_hash_sensitivity():
    base = line_hash("a", "v", "e", "en", "raw")
    assert base == line_hash("a", "v", "e", "en", "raw")
    assert len({base, line_hash("b", "v", "e", "en", "raw"), line_hash("a", "w", "e", "en", "raw"),
                line_hash("a", "v", "f", "en", "raw"), line_hash("a", "v", "e", "fr", "raw"),
                line_hash("a", "v", "e", "en", "radio")}) == 6


def test_judge_rate_and_passthrough():
    assert judge("hello world", "hello world", 2.0, False, max_wer=0.15, language="en")[0] == "pass"
    v, reasons, wer, rate = judge(TEN, TEN, 10.0, False, max_wer=0.15, language="en")
    assert v == "fail" and rate == 1.0 and any("speaking rate 1.0 words/s is outside 1.5–4.5" in r for r in reasons)
    v, reasons, _, rate = judge(TEN, TEN, 1.0, False, max_wer=0.15, language="en")
    assert v == "fail" and rate == 10.0
    v, reasons, wer, _ = judge(TEN, "nothing like it", 3.0, False, max_wer=0.15, language="en")
    assert v == "fail" and reasons[0].startswith("wer ")
    v, reasons, _, rate = judge("hi there", "hi there", None, False, max_wer=0.15, language="en")
    assert v == "fail" and rate is None and reasons


def _t(tid, verdict, wer):
    return LineTake(take_id=tid, beat="b001", line=1, text_sent="x", seed=1, engine="e", inputs_hash="h",
                    verdict=verdict, wer=wer, created="x", file=f"{tid}.wav")


def test_best_line_take():
    assert best_line_take([]) is None
    assert best_line_take([_t("t001", "fail", 0.5), _t("t002", "pass", 0.1)]).take_id == "t002"
    assert best_line_take([_t("t001", "fail", 0.5), _t("t002", "fail", 0.3)]).take_id == "t002"
    assert best_line_take([_t("t001", "fail", None), _t("t002", "fail", 0.9)]).take_id == "t002"
    assert best_line_take([_t("t001", "fail", 0.1), _t("t002", "unchecked", None)]).take_id == "t002"
    assert best_line_take([_t("t002", "fail", 0.3), _t("t001", "fail", 0.3)]).take_id == "t001"


LINE = "The fortress rose above the strait."


@pytest.fixture
def proj(make_story):
    p = make_story(voice={"takes_per_line": 3}, pronounce={})
    p.write_cast_if_absent("narrator", CastEntry(kind="voice", name="Narrator"))
    p.write_cast_if_absent("tom", CastEntry(kind="character", name="Tom"))
    for cid in ("narrator", "tom"):
        vdir = p.voice_dir(cid)
        save_voice_at(vdir, VoiceSpec(description="calm", instruct="calm", approved="a001", ref_text="hi"))
        reference_path_at(vdir).write_bytes(b"ref-" + cid.encode())
    beats = [
        Beat(id="b001", kind="image", picture="A fort", cast=[],
             lines=[Line(speaker="narrator", text=LINE), Line(speaker="tom", text="We stay here now.")]),
        Beat(id="b002", kind="image", picture="A gate", cast=[], hold=2.0),
    ]
    p.save_storyboard(Storyboard(script_hash="h", beats=beats))
    return p


def line(p, n=1, bid="b001"):
    return next(b for b in p.storyboard().beats if b.id == bid).lines[n - 1]


def takes(p, n=1):
    return p.records(p.line_dir("b001", n), LineTake)


def test_pass_first_time_and_skip(proj):
    vb = FakeVoiceBackend()
    o = speak_line(proj, vb, "b001", 1)
    assert (o.flag, o.picked, o.takes_made) == ("ok", "t001", 1)
    assert line(proj).take == "t001"
    t = takes(proj)[0]
    assert t.verdict == "pass" and t.duration and t.wer == 0 and (proj.line_dir("b001", 1) / "t001.wav").is_file()
    synth = [c for n, c in vb.calls if n == "synthesize"][0]
    assert synth["duration"] is None and synth["instruct"] is None and synth["ref_text"] == "hi"
    assert synth["ref_audio"] == reference_path_at(proj.voice_dir("narrator"))
    again = speak_line(proj, vb, "b001", 1)
    assert (again.flag, again.takes_made) == ("skipped", 0)


def test_retakes_until_pass(proj):
    vb = FakeVoiceBackend(transcripts={LINE: ["totally different words here", "still wrong words again", LINE]})
    o = speak_line(proj, vb, "b001", 1)
    assert o.flag == "ok" and o.takes_made == 3 and o.picked == "t003"
    assert [t.verdict for t in takes(proj)] == ["fail", "fail", "pass"]


def test_budget_out_lowest_wer_needs_you(proj):
    vb = FakeVoiceBackend(transcripts={LINE: ["zzz zzz zzz zzz zzz zzz", "The fortress rose above", "zzz yyy xxx www"]})
    o = speak_line(proj, vb, "b001", 1)
    assert o.flag == "needs_you" and o.takes_made == 3 and o.picked == "t002" and o.note
    assert line(proj).take == "t002"


def test_nonfatal_error_recorded_and_counts(proj):
    vb = FakeVoiceBackend(errors={LINE: VoiceError("boom")})
    o = speak_line(proj, vb, "b001", 1)
    assert o.flag == "failed" and o.takes_made == 3 and o.picked is None
    assert all(t.outcome == "failed" and t.error == "boom" for t in takes(proj))


def test_fatal_error_raises_and_keeps_earlier(proj):
    vb = FakeVoiceBackend(transcripts={LINE: ["wrong wrong wrong wrong"]})
    orig = vb.synthesize
    state = {"n": 0}

    def flaky(*a, **k):
        state["n"] += 1
        if state["n"] == 2:
            raise VoiceError("down", fatal=True)
        return orig(*a, **k)

    vb.synthesize = flaky
    with pytest.raises(VoiceError):
        speak_line(proj, vb, "b001", 1)
    assert [t.take_id for t in takes(proj)] == ["t001"]


def test_fatal_transcribe_writes_unchecked_first(proj):
    vb = FakeVoiceBackend()

    def bad(*a, **k):
        raise VoiceError("down", fatal=True)

    vb.transcribe = bad
    with pytest.raises(VoiceError):
        speak_line(proj, vb, "b001", 1)
    (t,) = takes(proj)
    assert t.outcome == "ok" and t.verdict == "unchecked"


def test_stale_when_text_pronunciation_or_voice_changes(proj):
    vb = FakeVoiceBackend()
    speak_line(proj, vb, "b001", 1)

    def edit(b):
        b.lines[0].text = "The fortress fell."
    proj.update_beat("b001", edit)
    assert speak_line(proj, vb, "b001", 1).flag == "ok"
    assert len(takes(proj)) == 2

    proj.story.pronounce["fell"] = "fill"
    o = speak_line(proj, vb, "b001", 1)
    assert o.takes_made == 1 and takes(proj)[-1].text_sent == "The fortress fill."

    reference_path_at(proj.voice_dir("narrator")).write_bytes(b"new reference")
    assert speak_line(proj, vb, "b001", 1).takes_made == 1


def test_manual_pick_survives(proj):
    vb = FakeVoiceBackend(transcripts={LINE: ["wrong words all over", LINE]})
    speak_line(proj, vb, "b001", 1)
    assert line(proj).take == "t002"
    pick_line(proj, "b001", 1, "t001")
    o = speak_line(proj, vb, "b001", 1)
    assert o.flag == "skipped" and line(proj).take == "t001"


def test_force_new(proj):
    vb = FakeVoiceBackend()
    speak_line(proj, vb, "b001", 1)
    o = speak_line(proj, vb, "b001", 1, force_new=True)
    assert o.takes_made == 1 and o.picked == "t002" and o.flag == "ok"
    vb2 = FakeVoiceBackend(transcripts={LINE: "nope nope nope nope"})
    o = speak_line(proj, vb2, "b001", 1, force_new=True)
    assert o.flag == "needs_you" and o.picked == "t002" and line(proj).take == "t002"
    assert len(takes(proj)) == 3


def test_pick_line_errors(proj):
    with pytest.raises(StoryError, match="no take"):
        pick_line(proj, "b001", 1, "t009")
    with pytest.raises(StoryError, match="no line"):
        pick_line(proj, "b001", 5, "t001")
    vb = FakeVoiceBackend(errors={LINE: VoiceError("boom")})
    speak_line(proj, vb, "b001", 1)
    with pytest.raises(StoryError, match="cannot be picked"):
        pick_line(proj, "b001", 1, "t001")


def test_run_voice_and_problems(proj):
    outs = run_voice(proj, FakeVoiceBackend())
    assert [(o.beat_id, o.line) for o in outs] == [("b001", 1), ("b001", 2)]
    assert len(run_voice(proj, FakeVoiceBackend(), ["b002"])) == 0
    with pytest.raises(StoryError, match="no beat"):
        run_voice(proj, FakeVoiceBackend(), ["b009"])
    assert voice_problems(proj, FakeVoiceBackend()) == []
    assert "VoiceStudio" in voice_problems(proj, FakeVoiceBackend(unavailable=True))[0]
    save_voice_at(proj.voice_dir("tom"), VoiceSpec(description="x"))
    assert any("tom" in m for m in voice_problems(proj, FakeVoiceBackend()))


def test_problems_flag_a_language_qwen3_does_not_speak_up_front(proj):
    proj.story.voice.engine, proj.story.language = "qwen3", "hi"
    vb = FakeVoiceBackend()
    problems = voice_problems(proj, vb)
    assert any("doesn't speak 'hi'" in m for m in problems)
    assert [n for n, _ in vb.calls if n == "synthesize"] == []


def test_problems_language_follows_each_voices_engine(proj):
    proj.story.language = "hi"                     # the story's engine is legacy omnivoice: Hindi is fine
    assert voice_problems(proj, FakeVoiceBackend()) == []
    spec = VoiceSpec(description="calm", instruct="calm", approved="a001", ref_text="hi", engine="qwen3")
    save_voice_at(proj.voice_dir("tom"), spec)   # one voice moved to qwen3
    assert any("doesn't speak 'hi'" in m for m in voice_problems(proj, FakeVoiceBackend()))
    proj.story.language = "pt-BR"
    assert voice_problems(proj, FakeVoiceBackend()) == []


# --- pronunciation, budget across runs, effect preset, timing ----------------------------

NAME_LINE = "Constantine Palaiologos rode out to the walls."


def _name_proj(proj):
    proj.story.pronounce["Palaiologos"] = "Pa-lay-OL-o-gos"

    def edit(b):
        b.lines[0].text = NAME_LINE
    proj.update_beat("b001", edit)
    return spoken_form(NAME_LINE, proj.story.pronounce)


def test_judge_accepts_the_original_wording():
    spoken = "Constantine Pa-lay-OL-o-gos rode out to the walls."
    v, reasons, wer, rate = judge(spoken, NAME_LINE, 2.5, False, max_wer=0.15, language="en", original=NAME_LINE)
    assert v == "pass" and wer == 0 and reasons == []
    assert rate == pytest.approx(7 / 2.5)  # the original's word count, not the respelled one's
    v, _, wer, _ = judge(spoken, spoken, 2.5, False, max_wer=0.15, language="en", original=NAME_LINE)
    assert v == "pass" and wer == 0
    v, reasons, _, _ = judge(spoken, NAME_LINE, 2.5, False, max_wer=0.15, language="en")
    assert v == "fail" and reasons[0].startswith("wer ")


def test_judge_regnal_numerals_match_spoken_ordinals():
    # VoiceStudio's transcriber writes "the Eleventh" as "XI" (seen live, 2026-09-30).
    written = "Constantine the Eleventh was the last emperor of Byzantium."
    heard = "Constantine XI was the last emperor of Byzantium."
    v, reasons, wer, _ = judge(written, heard, 3.5, False, max_wer=0.15, language="en")
    assert v == "pass" and wer == 0, reasons
    v, _, wer, _ = judge(heard, written, 3.5, False, max_wer=0.15, language="en")
    assert v == "pass" and wer == 0
    v, _, wer, _ = judge("Louis XIV built Versailles.", "Louis the fourteenth built Versailles.", 2.0, False,
                         max_wer=0.15, language="en")
    assert v == "pass" and wer == 0


def test_judge_roman_numeral_rule_leaves_ordinary_words_alone():
    # "I" as a pronoun and a numeral that doesn't match stay real errors.
    v, _, wer, _ = judge("Then I went home.", "Then I went home.", 1.5, False, max_wer=0.15, language="en")
    assert v == "pass" and wer == 0
    v, _, wer, _ = judge("Henry the Fifth sailed.", "Henry VIII sailed.", 1.5, False, max_wer=0.15, language="en")
    assert v == "fail" and wer > 0


def test_pronounced_take_heard_as_original_passes(proj):
    spoken = _name_proj(proj)
    vb = FakeVoiceBackend(transcripts={spoken: NAME_LINE}, length_per_char=0.05)
    o = speak_line(proj, vb, "b001", 1)
    assert o.flag == "ok" and o.takes_made == 1
    t = takes(proj)[0]
    assert t.verdict == "pass" and t.text_sent == spoken and t.wer == 0


def test_pronounced_take_heard_as_spoken_form_passes(proj):
    spoken = _name_proj(proj)
    vb = FakeVoiceBackend(length_per_char=0.05)  # transcript equals the text sent
    o = speak_line(proj, vb, "b001", 1)
    assert o.flag == "ok" and takes(proj)[0].verdict == "pass"


def test_failed_takes_do_not_exhaust_the_budget(proj):
    o = speak_line(proj, FakeVoiceBackend(errors={LINE: VoiceError("boom")}), "b001", 1)
    assert o.flag == "failed" and o.takes_made == 3
    again = speak_line(proj, FakeVoiceBackend(), "b001", 1)
    assert (again.flag, again.takes_made, again.picked) == ("ok", 1, "t004")
    assert line(proj).take == "t004"


def test_failed_attempts_bounded_per_run(proj):
    vb = FakeVoiceBackend(errors={LINE: VoiceError("boom")})
    assert speak_line(proj, vb, "b001", 1).takes_made == 3
    assert speak_line(proj, vb, "b001", 1).takes_made == 3
    assert len(takes(proj)) == 6 and sum(1 for n, _ in vb.calls if n == "synthesize") == 6


def test_ok_takes_across_runs_fill_the_budget(proj):
    vb = FakeVoiceBackend(transcripts={LINE: ["zzz zzz zzz zzz zzz zzz"]})
    speak_line(proj, vb, "b001", 1)
    assert len(takes(proj)) == 3
    o = speak_line(proj, vb, "b001", 1)
    assert o.takes_made == 0 and o.flag == "skipped" and len(takes(proj)) == 3


def test_mixed_failed_and_ok_takes(proj):
    vb = FakeVoiceBackend(transcripts={LINE: ["zzz zzz zzz zzz zzz zzz"]})
    orig = vb.synthesize
    state = {"n": 0}

    def flaky(*a, **k):
        state["n"] += 1
        if state["n"] == 1:
            raise VoiceError("hiccup")
        return orig(*a, **k)

    vb.synthesize = flaky
    o = speak_line(proj, vb, "b001", 1)
    assert o.takes_made == 3 and [t.outcome for t in takes(proj)] == ["failed", "ok", "ok"]
    assert speak_line(proj, vb, "b001", 1).flag == "skipped"  # the flagged pick stands

    def unpick(b):
        b.lines[0].take = None
    proj.update_beat("b001", unpick)
    o = speak_line(proj, vb, "b001", 1)  # 2 fresh ok takes of 3: one more attempt
    assert o.takes_made == 1 and len(takes(proj)) == 4


def test_effect_preset_makes_takes_stale(proj):
    vb = FakeVoiceBackend()
    speak_line(proj, vb, "b001", 1)
    proj.story.voice.effect_preset = "radio"
    o = speak_line(proj, vb, "b001", 1)
    assert o.takes_made == 1 and o.picked == "t002"
    assert [c["effect_preset"] for n, c in vb.calls if n == "synthesize"][-1] == "radio"


def test_line_take_elapsed(proj):
    speak_line(proj, FakeVoiceBackend(), "b001", 1)
    speak_line(proj, FakeVoiceBackend(errors={"We stay here now.": VoiceError("boom")}), "b001", 2)
    t = takes(proj)[0]
    assert t.elapsed_s is not None and t.elapsed_s >= 0
    assert all(t.elapsed_s is not None for t in takes(proj, 2))
    assert LineTake(take_id="t001", beat="b", line=1, text_sent="x", seed=1, engine="e",
                    inputs_hash="h", created="x").elapsed_s is None


def test_judge_years_and_codes_match_how_they_are_said():
    # VoiceStudio's transcriber writes spoken years and codes as digits (seen in acceptance, 2026-09-30).
    cases = [
        ("It began as a race. In nineteen fifty-seven, the Soviet Union launched Sputnik.",
         "It began as a race. In 1957, the Soviet Union launched Sputnik."),
        ("Then an alarm flashed. Program twelve oh two. The computer was overloaded.",
         "Then an alarm flashed. Program 1202. The computer was overloaded."),
        ("By two thousand and five the archive was full.", "By 2005 the archive was full."),
        ("The year nineteen hundred began quietly enough.", "The year 1900 began quietly enough."),
    ]
    for written, heard in cases:
        v, reasons, wer, _ = judge(written, heard, len(written.split()) / 2.8, False, max_wer=0.15, language="en")
        assert v == "pass" and wer == 0, (written, reasons)


def test_judge_year_rule_keeps_plain_counts_working():
    # Digits read as a count still match (filmkit's own normalisation), and a wrong year still fails.
    v, _, wer, _ = judge("About one thousand two hundred people came.", "About 1200 people came.", 2.0, False,
                         max_wer=0.15, language="en")
    assert v == "pass" and wer == 0
    v, _, wer, _ = judge("In nineteen fifty-seven it launched.", "In 1958 it launched.", 2.0, False,
                         max_wer=0.15, language="en")
    assert v == "fail" and wer > 0


# --- a take that adds words before or after the line needs you ---------------------------------------------
# Acceptance finding: a clone whose ref_text did not match its audio said "Really," before every line, and those
# takes passed inside the WER threshold.
IBM_LINE = "Next, the IBM Personal Computer. Its team in Boca Raton, Florida, brought it out in August."


def test_judge_flags_extra_words_at_the_start_or_end():
    heard = "Really, next, the IBM Personals computer. Its team in Boca Raton, Florida, brought it out in August."
    v, reasons, wer, _ = judge(IBM_LINE, heard, 4.9, False, max_wer=0.15, language="en")
    assert wer == pytest.approx(0.125) and v == "fail" and reasons == ['extra words at the start: "really"']
    v, reasons, _, _ = judge(IBM_LINE, IBM_LINE + " Really.", 4.9, False, max_wer=0.15, language="en")
    assert v == "fail" and reasons == ['extra words at the end: "really"']


def test_judge_misheard_word_inside_the_threshold_is_unchanged():
    heard = "Next, the IBSM Personal Computer. Its team in Boca Raton, Florida, brought it out in August."
    v, reasons, wer, _ = judge(IBM_LINE, heard, 4.9, False, max_wer=0.15, language="en")
    assert v == "pass" and reasons == [] and wer == pytest.approx(1 / 16)


def test_take_with_an_extra_leading_word_is_retaken_and_the_clean_one_picked(proj):
    proj.update_beat("b001", lambda b: setattr(b.lines[0], "text", IBM_LINE))
    vb = FakeVoiceBackend(transcripts={IBM_LINE: ["Really, " + IBM_LINE, IBM_LINE]})
    o = speak_line(proj, vb, "b001", 1)
    assert o.flag == "ok" and o.takes_made == 2 and o.picked == "t002"
    first, second = takes(proj)
    assert first.verdict == "fail" and first.reasons == ['extra words at the start: "really"']
    assert second.verdict == "pass"


def test_take_with_an_extra_leading_word_every_time_needs_you(proj):
    proj.update_beat("b001", lambda b: setattr(b.lines[0], "text", IBM_LINE))
    vb = FakeVoiceBackend(transcripts={IBM_LINE: ["Really, " + IBM_LINE]})
    o = speak_line(proj, vb, "b001", 1)
    assert o.flag == "needs_you" and o.takes_made == 3
    assert all(t.verdict == "fail" for t in takes(proj))
