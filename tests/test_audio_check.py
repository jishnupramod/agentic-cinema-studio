import pytest

from filmkit.audio.check import CheckResult, check_take, edge_extras, normalize_text, wer, word_changes


class TestNormalizeText:
    def test_basic_normalization(self):
        assert normalize_text("Go on, follow it to the bend.") == [
            "go", "on", "follow", "it", "to", "the", "bend"
        ]

    def test_casefold(self):
        assert normalize_text("HELLO World") == ["hello", "world"]

    def test_punctuation_removed(self):
        assert normalize_text("Hello, world!") == ["hello", "world"]

    def test_apostrophes_removed_between_letters(self):
        # Apostrophes between letters should be removed, not replaced with space
        assert normalize_text("don't") == ["dont"]
        assert normalize_text("it's") == ["its"]
        assert normalize_text("kanna's") == ["kannas"]

    def test_apostrophes_not_between_letters(self):
        # Apostrophes not between letters should be replaced with space
        assert normalize_text("'hello") == ["hello"]
        assert normalize_text("hello'") == ["hello"]
        assert normalize_text("'") == []

    def test_combining_marks_preserved(self):
        # Malayalam text contains combining marks that should be preserved
        # ക (U+0D15) + ് (U+0D41 SIGN U - combining mark)
        text = "കടൽ വളരെ ദൂരെയാണ്"
        normalized = normalize_text(text)
        # The combining marks should remain part of the words
        assert len(normalized) > 0
        # Check that the text was processed
        assert all(isinstance(w, str) for w in normalized)

    def test_malayalam_unchanged(self):
        text = "കടൽ വളരെ ദൂരെയാണ്"
        normalized = normalize_text(text)
        # Normalizing twice should give the same result
        assert normalize_text(" ".join(normalized)) == normalized

    def test_nfkc_normalization(self):
        # NFKC should normalize compatible characters
        # Using a full-width character that normalizes to ASCII
        text = "Ａ"  # Full-width A (U+FF21)
        normalized = normalize_text(text)
        assert normalized == ["a"]

    def test_symbols_removed(self):
        assert normalize_text("hello@world#test") == ["hello", "world", "test"]

    def test_whitespace_handling(self):
        assert normalize_text("  multiple   spaces  ") == ["multiple", "spaces"]

    def test_empty_string(self):
        assert normalize_text("") == []

    def test_only_punctuation(self):
        assert normalize_text(".,!?;:") == []

    def test_mixed_punctuation_and_symbols(self):
        # Use language="fr" to test old behavior of not spelling out numbers
        assert normalize_text("price: $5.99!", language="fr") == ["price", "5", "99"]


class TestWer:
    def test_identical_text_zero_wer(self):
        assert wer("Go on. Follow it to the bend.", "Go on, follow it to the bend.") == 0.0

    def test_single_substitution(self):
        # 1 substitution out of 7 words = 1/7
        ref = "Go on follow it to the bend"
        hyp = "Go on follow it to the east"  # bend -> east
        result = wer(ref, hyp)
        assert result == pytest.approx(1/7)

    def test_insertion(self):
        # Reference: "a b c" (3 words)
        # Hypothesis: "a x b c" (4 words)
        # 1 insertion, distance = 1
        # WER = 1 / max(1, 3) = 1/3
        ref = "a b c"
        hyp = "a x b c"
        result = wer(ref, hyp)
        assert result == pytest.approx(1/3)

    def test_deletion(self):
        # Reference: "a b c" (3 words)
        # Hypothesis: "a c" (2 words)
        # 1 deletion, distance = 1
        # WER = 1 / max(1, 3) = 1/3
        ref = "a b c"
        hyp = "a c"
        result = wer(ref, hyp)
        assert result == pytest.approx(1/3)

    def test_empty_reference_and_hypothesis(self):
        assert wer("", "") == 0.0

    def test_empty_reference_nonempty_hypothesis(self):
        # WER = 1 / max(1, 0) = 1/1 = 1.0
        result = wer("", "hello")
        assert result == pytest.approx(1.0)

    def test_nonempty_reference_empty_hypothesis(self):
        # Reference has 2 words
        # WER = 2 / max(1, 2) = 2/2 = 1.0
        result = wer("hello world", "")
        assert result == pytest.approx(1.0)

    def test_malayalam_text_identical(self):
        text = "കടൽ വളരെ ദൂരെയാണ്"
        assert wer(text, text) == 0.0

    def test_multiple_operations(self):
        # Reference: "the quick brown fox"
        # Hypothesis: "a quick brown dog"
        # 2 substitutions (the->a, fox->dog)
        # WER = 2/4
        ref = "the quick brown fox"
        hyp = "a quick brown dog"
        result = wer(ref, hyp)
        assert result == pytest.approx(2/4)


class TestCheckResult:
    def test_pass_verdict_no_reasons(self):
        result = CheckResult(verdict="pass", reasons=[], wer=0.05, length_only=False)
        assert result.verdict == "pass"
        assert result.reasons == []

    def test_fail_verdict_with_reasons(self):
        result = CheckResult(
            verdict="fail",
            reasons=["wer 0.50 > 0.20", "speech 5.0 s does not fit a 3.0 s slot"],
            wer=0.50,
            length_only=False
        )
        assert result.verdict == "fail"
        assert len(result.reasons) == 2


class TestCheckTake:
    def test_pass_within_limits(self):
        result = check_take(
            text="Go on follow it to the bend",
            transcript="Go on follow it to the bend",
            duration=2.0,
            dropped=False,
            max_wer=0.2,
            allowed_speech_s=5.0
        )
        assert result.verdict == "pass"
        assert result.reasons == []
        assert result.wer == pytest.approx(0.0)
        assert result.length_only is False

    def test_fail_wer_exceeds_max(self):
        result = check_take(
            text="Go on follow it to the bend",
            transcript="Go on follow it to the east",
            duration=2.0,
            dropped=False,
            max_wer=0.1,
            allowed_speech_s=5.0
        )
        assert result.verdict == "fail"
        assert len(result.reasons) == 1
        assert result.reasons[0] == pytest.approx("wer 0.14 > 0.10", abs=0.01)  # 1/7 ≈ 0.14
        assert result.length_only is False

    def test_fail_text_dropped(self):
        result = check_take(
            text="some text",
            transcript="",
            duration=2.0,
            dropped=True,
            max_wer=0.2,
            allowed_speech_s=5.0
        )
        assert result.verdict == "fail"
        assert "text dropped by the engine" in result.reasons
        assert result.length_only is False

    def test_fail_duration_too_long(self):
        result = check_take(
            text="Go on follow it to the bend",
            transcript="Go on follow it to the bend",
            duration=6.0,
            dropped=False,
            max_wer=0.2,
            allowed_speech_s=5.0
        )
        assert result.verdict == "fail"
        assert "speech 6.0 s does not fit a 5.0 s slot" in result.reasons
        assert result.length_only is True

    def test_fail_multiple_reasons(self):
        result = check_take(
            text="Go on follow it to the bend",
            transcript="Go on follow it to the east",
            duration=6.0,
            dropped=False,
            max_wer=0.1,
            allowed_speech_s=5.0
        )
        assert result.verdict == "fail"
        assert len(result.reasons) >= 2
        # Check for WER reason (comes first)
        wer_reason_found = any("wer" in r and ">" in r for r in result.reasons)
        assert wer_reason_found
        # Check for duration reason (comes last)
        duration_reason_found = any("speech" in r and "does not fit" in r for r in result.reasons)
        assert duration_reason_found
        assert result.length_only is False

    def test_fail_dropped_and_duration(self):
        result = check_take(
            text="some text",
            transcript="some text",  # Provide transcript that matches to avoid WER failure
            duration=6.0,
            dropped=True,
            max_wer=0.2,
            allowed_speech_s=5.0
        )
        assert result.verdict == "fail"
        # Should have both dropped and duration reasons
        assert len(result.reasons) == 2
        assert "text dropped by the engine" in result.reasons
        assert "speech 6.0 s does not fit a 5.0 s slot" in result.reasons
        assert result.length_only is False

    def test_wer_formatted_to_two_decimals(self):
        result = check_take(
            text="one two three four five six seven",
            transcript="one two three four five six eight",
            duration=2.0,
            dropped=False,
            max_wer=0.1,
            allowed_speech_s=5.0
        )
        assert result.verdict == "fail"
        # WER should be 1/7 ≈ 0.1429
        # Reason should format to "wer 0.14 > 0.10"
        reason = result.reasons[0]
        assert "wer 0.14 > 0.10" == reason

    def test_speech_duration_formatted_to_one_decimal(self):
        result = check_take(
            text="test",
            transcript="test",
            duration=5.55,
            dropped=False,
            max_wer=0.2,
            allowed_speech_s=5.0
        )
        assert result.verdict == "fail"
        reason = result.reasons[0]
        assert "speech 5.5 s does not fit a 5.0 s slot" == reason

    def test_reasons_in_order(self):
        # WER reason should come first, then dropped, then duration
        result = check_take(
            text="one two three four five six seven",
            transcript="one two three four five six eight",  # 1/7 WER
            duration=6.0,
            dropped=True,
            max_wer=0.1,
            allowed_speech_s=5.0
        )
        assert result.verdict == "fail"
        assert len(result.reasons) == 3
        # First reason should be WER
        assert "wer" in result.reasons[0]
        # Second reason should be dropped
        assert "dropped" in result.reasons[1]
        # Third reason should be duration
        assert "speech" in result.reasons[2]


class TestRobustnessFixes:
    """Tests for robustness fixes to prevent false failures."""

    def test_contractions_apostrophe_removed(self):
        """Apostrophes inside words should be removed, not split."""
        assert wer("I don't know", "I dont know") == 0.0
        assert wer("don't", "dont") == 0.0
        assert wer("kanna's home", "kannas home") == 0.0

    def test_spelled_out_numbers_english(self):
        """ASCII digits should be spelled out for English language."""
        # "4" becomes "four" after normalization
        assert wer("4", "four", language="en") == 0.0
        assert wer("I have 4 apples", "I have four apples", language="en") == 0.0
        assert wer("21", "twenty one", language="en") == 0.0
        assert wer("100", "one hundred", language="en") == 0.0
        assert wer("1999", "one thousand nine hundred ninety nine", language="en") == 0.0

    def test_spelled_out_numbers_auto_language(self):
        """Auto language should behave like English."""
        assert wer("4", "four", language="auto") == 0.0
        assert wer("42", "forty two", language="auto") == 0.0

    def test_spelled_out_numbers_none_language(self):
        """None language should behave like English (default)."""
        assert wer("4", "four", language=None) == 0.0
        assert wer("99", "ninety nine", language=None) == 0.0

    def test_spelled_out_numbers_non_english_language(self):
        """Non-English languages should NOT spell out numbers."""
        assert wer("4", "four", language="fr") == 1.0
        assert wer("4", "four", language="es") == 1.0
        assert wer("4", "four", language="de") == 1.0

    def test_cjk_character_error_rate(self):
        """CJK characters should be tokenized individually (character error rate)."""
        # Chinese: 你好世界 (Hello world) - 4 characters
        # One wrong character: 你好世妈 - 1 error in 4 = 0.25
        assert wer("你好世界", "你好世妈", language="en") == pytest.approx(0.25)
        # Two wrong characters: 你我世妈 - 2 errors in 4 = 0.5
        assert wer("你好世界", "你我世妈", language="en") == pytest.approx(0.5)
        # All characters correct
        assert wer("你好世界", "你好世界", language="en") == 0.0

    def test_cjk_hiragana_character_error_rate(self):
        """Hiragana characters should be tokenized individually."""
        # Japanese Hiragana: こんにちは (hello) - 5 characters
        # One wrong character should give error rate of 1/5 = 0.2
        assert wer("こんにちは", "こんにちん", language="en") == pytest.approx(0.2)

    def test_cjk_mixed_with_english(self):
        """CJK text mixed with English should tokenize CJK individually."""
        # "你好 world" - 你 好 (2 CJK chars) + world (1 word) = 3 tokens
        # vs "你好 word" - 你 好 (2 CJK chars) + word (1 word) = 3 tokens
        # "world" vs "word" is 1 substitution in 3 tokens = 1/3
        assert wer("你好 world", "你好 word", language="en") == pytest.approx(1/3)

    def test_contractions_in_check_take(self):
        """Check that contractions pass with language parameter."""
        result = check_take(
            text="I don't know",
            transcript="I dont know",
            duration=2.0,
            dropped=False,
            max_wer=0.1,
            allowed_speech_s=5.0,
            language="en"
        )
        assert result.verdict == "pass"
        assert result.reasons == []

    def test_numbers_in_check_take(self):
        """Check that spelled-out numbers pass with language parameter."""
        result = check_take(
            text="I have 4 apples",
            transcript="I have four apples",
            duration=2.0,
            dropped=False,
            max_wer=0.1,
            allowed_speech_s=5.0,
            language="en"
        )
        assert result.verdict == "pass"
        assert result.reasons == []

    def test_cjk_in_check_take(self):
        """Check that CJK text with small error passes."""
        result = check_take(
            text="你好世界",
            transcript="你好世妈",  # One character wrong
            duration=2.0,
            dropped=False,
            max_wer=0.3,  # Allow up to 30% error
            allowed_speech_s=5.0,
            language="en"
        )
        assert result.verdict == "pass"
        assert result.reasons == []


class TestLengthRules:
    @staticmethod
    def _check(duration, **kw):
        return check_take(text="test", transcript="test", duration=duration, dropped=False,
                          max_wer=0.2, allowed_speech_s=5.0, **kw)

    def test_a_few_milliseconds_over_the_slot_still_fits(self):
        result = self._check(5.04)
        assert result.verdict == "pass" and result.reasons == []

    def test_beyond_the_tolerance_is_too_long(self):
        result = self._check(5.06)
        assert result.verdict == "fail" and result.length_only is True
        assert result.reasons == ["speech 5.1 s does not fit a 5.0 s slot"]

    def test_unknown_duration_fails_but_not_on_length(self):
        result = self._check(None)
        assert result.verdict == "fail"
        assert result.reasons == ["could not measure the take's length"]
        assert result.length_only is False

    def test_is_length_only(self):
        from filmkit.audio.check import is_length_only
        assert is_length_only(["speech 4.4 s does not fit a 3.7 s slot"]) is True
        assert is_length_only(["wer 0.40 > 0.15", "speech 4.4 s does not fit a 3.7 s slot"]) is False
        assert is_length_only(["could not measure the take's length"]) is False
        assert is_length_only([]) is False


class TestSameSoundingSpellings:
    """A transcription that spells a word differently but the same way it sounds is not a miss."""

    @pytest.mark.parametrize("heard", ["kanna", "Kana", "Cana"])
    def test_kanna_spellings_match(self, heard):
        assert wer("The sea is very far, kanna.", f"The sea is very far, {heard}.") == 0.0

    def test_kanna_passes_the_check(self):
        result = check_take("The sea is very far, kanna.", "The sea is very far, Cana.", 2.0, False,
                            max_wer=0.15, allowed_speech_s=4.0)
        assert result.verdict == "pass" and result.wer == 0.0

    def test_a_different_word_is_still_a_miss(self):
        assert wer("The sea is very far, kanna.", "The sea is very far, banana.") == pytest.approx(1 / 6)

    def test_far_and_fair_are_still_different(self):
        assert wer("The sea is very far.", "The sea is very fair.") == pytest.approx(1 / 5)

    @pytest.mark.parametrize("ref, hyp", [
        ("Iraq", "Irak"), ("phone", "fone"), ("box", "boks"), ("back", "bak"), ("café", "cafe"),
    ])
    def test_spelling_rules(self, ref, hyp):
        assert wer(ref, hyp) == 0.0

    def test_non_latin_words_compare_as_written(self):
        # Malayalam "kanna" vs a different Malayalam word: no phonetic key, still a miss.
        assert wer("കണ്ണാ", "കണാ") == 1.0
        assert wer("കണ്ണാ", "കണ്ണാ") == 0.0

    def test_non_latin_word_never_matches_its_latin_spelling(self):
        assert wer("കണ്ണാ", "kanna") == 1.0

    def test_cjk_still_character_error_rate(self):
        assert wer("海は遠い", "海は近い") == pytest.approx(1 / 4)

    def test_numbers_still_spelled_out(self):
        assert wer("I have 3 cats", "I have three cats") == 0.0


class TestMalayalamChillu:
    # The old chillu spelling (consonant + virama + ZWJ) and the atomic chillu letter are the
    # same written word; a transcript in either form must match a script in the other.
    OLD = "കടല്‍ വളരെ ദൂരെയാണ്"      # ല + ് + ZWJ
    NEW = "കടൽ വളരെ ദൂരെയാണ്"             # ൽ

    def test_old_and_atomic_chillu_spellings_match(self):
        assert wer(self.OLD, self.NEW) == 0.0
        assert wer(self.NEW, self.OLD) == 0.0

    @pytest.mark.parametrize("consonant, chillu", [
        ("ണ", "ൺ"), ("ന", "ൻ"), ("ര", "ർ"),
        ("ല", "ൽ"), ("ള", "ൾ"),
    ])
    def test_each_chillu_sequence_maps_to_its_atomic_letter(self, consonant, chillu):
        assert normalize_text(f"ക{consonant}്‍") == [f"ക{chillu}"]

    def test_remaining_format_characters_are_dropped(self):
        # A stray ZWNJ / ZWJ inside a word is invisible and must not make it a different word.
        assert normalize_text("ദൂരെ‌യാണ്") == normalize_text("ദൂരെയാണ്")
        assert normalize_text("wor‍d") == ["word"]


class TestWordsBeyondTheText:
    """Acceptance finding: an audition that dropped "Really." passed (WER 0.1) and was approved with the full text
    as its ref_text; the clone then said "Really" before every line, and those lines passed too."""
    TEXT = "IBM started out selling cheese slicers and time clocks. Really."
    LINE = "Next, the IBM Personal Computer. Its team in Boca Raton, Florida, brought it out in August."

    def check(self, text, transcript, **kw):
        return check_take(text, transcript, 2.0, False, max_wer=0.15, allowed_speech_s=10.0, **kw)

    def test_word_changes(self):
        assert word_changes(self.TEXT, "IBM started out selling cheese slicers and time clocks.") == [
            'dropped "really"']
        assert word_changes("Hi there.", "Oh, hi there, friend.") == ['added "oh"', 'added "friend"']
        # a one-for-one substitution is mostly the transcriber misspelling a name: not a difference
        assert word_changes(self.TEXT, "IBSM started out selling cheese slicers and time clocks, really.") == []
        assert word_changes("Mira met Kaelith.", "Meera met Kalith.") == []
        # a word split or joined is not a difference when it sounds the same
        assert word_changes("We walk there every day.", "We walk there everyday.") == []
        assert word_changes("Come home today.", "come home to day") == []
        # a substitution and a drop: only the drop counts
        assert word_changes("Thank you all so much.", "Thank ewe all much.") == ['dropped "so"']
        assert word_changes("Thank you very much.", "Thank you.") == ['dropped "very much"']
        assert word_changes(self.TEXT, self.TEXT.upper().replace(".", "!")) == []

    def test_exact_audition_dropping_a_word_fails_with_the_word(self):
        result = self.check(self.TEXT, "IBM started out selling cheese slicers and time clocks.", exact=True)
        assert result.verdict == "fail" and result.wer == pytest.approx(0.1)
        assert result.reasons == ['words differ from the text: dropped "really"']
        assert result.length_only is False

    def test_exact_audition_with_an_added_word_fails(self):
        result = self.check(self.TEXT, "So IBM started out selling cheese slicers and time clocks. Really.", exact=True)
        assert result.verdict == "fail" and result.reasons == ['words differ from the text: added "so"']

    def test_exact_audition_with_a_misheard_word_passes(self):
        # the acceptance run's a001: "IBM" heard as "IBSM" (WER 0.1) is a transcriber misspelling
        result = self.check(self.TEXT, "IBSM started out selling cheese slicers and time clocks, really.", exact=True)
        assert result.verdict == "pass" and result.reasons == []

    def test_exact_audition_with_a_split_word_passes(self):
        text = "We walk along the river every day, past the mill and the old stone bridge to the market square."
        result = self.check(text, text.replace("every day", "everyday"), exact=True)
        assert result.wer == pytest.approx(2 / 19)
        assert result.verdict == "pass" and result.reasons == []

    def test_exact_audition_word_for_word_passes(self):
        result = self.check(self.TEXT, "ibm started out selling cheese slicers and time clocks, really!", exact=True)
        assert result.verdict == "pass" and result.reasons == []

    def test_exact_buzz_keeps_only_the_wer_reason(self):
        result = self.check(self.TEXT, "", exact=True)
        assert result.verdict == "fail" and result.reasons == ["wer 1.00 > 0.15"]

    def test_line_with_an_extra_word_at_the_start_fails(self):
        heard = "Really, next, the IBM Personals computer. Its team in Boca Raton, Florida, brought it out in August."
        result = self.check(self.LINE, heard)
        assert result.wer == pytest.approx(0.125)        # inside the threshold: it used to pass
        assert result.verdict == "fail" and result.reasons == ['extra words at the start: "really"']
        assert result.length_only is False

    def test_line_with_extra_words_at_the_end_fails(self):
        result = check_take(self.LINE, self.LINE + " Thank you.", 2.0, False, max_wer=0.2, allowed_speech_s=10.0)
        assert result.verdict == "fail" and result.reasons == ['extra words at the end: "thank you"']

    def test_line_with_a_misheard_word_only_is_unchanged(self):
        heard = "Next, the IBSM Personal Computer. Its team in Boca Raton, Florida, brought it out in August."
        result = self.check(self.LINE, heard)
        assert result.verdict == "pass" and result.reasons == [] and result.wer == pytest.approx(1 / 16)

    def test_line_with_a_word_heard_as_two_at_an_edge_is_unchanged(self):
        result = self.check("Come home today", "come home to day")
        assert result.wer == pytest.approx(2 / 3) and result.reasons == ["wer 0.67 > 0.15"]
        result = check_take("We will all come home today", "we will all come home to day", 2.0, False,
                            max_wer=0.4, allowed_speech_s=10.0)
        assert result.verdict == "pass" and result.reasons == []

    def test_line_with_an_extra_word_before_a_misheard_first_word_fails(self):
        assert edge_extras("IBM started out.", "Really IBSM started out.") == ['extra words at the start: "really"']
        assert edge_extras("It ended in IBM.", "It ended in IBSM really.") == ['extra words at the end: "really"']
        # a first or last word heard as two is still not an extra
        assert edge_extras("Today is fine.", "to day is fine") == []
        assert edge_extras("Come home today.", "come home to day") == []

    def test_line_extra_word_in_the_middle_is_left_to_the_wer(self):
        heard = "Next, the IBM Personal Computer. Its team in Boca Raton, Florida, really brought it out in August."
        result = self.check(self.LINE, heard)
        assert result.verdict == "pass" and result.reasons == []

    def test_line_over_the_wer_keeps_only_the_wer_reason(self):
        result = self.check("Go on follow it", "Really go on swallow it")
        assert result.verdict == "fail" and result.reasons == ["wer 0.50 > 0.15"]
