"""
Dialogue take check module.

Words in Latin letters are compared by how they sound, roughly: a transcription that spells a
name the way it sounds ("kanna" heard as "Kana" or "Cana") is not a miss.

Known limits: non-English numerals written as digits; spelled-out ordinals like "4th";
homophones the key does not catch ("their" / "there"); a mispronunciation that shares a
word's key passes the check (the filmmaker still listens).
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Literal


def _is_cjk_character(char: str) -> bool:
    """Check if a character is CJK (Chinese, Japanese, Korean)."""
    code = ord(char)
    return (
        0x4E00 <= code <= 0x9FFF or      # CJK Unified Ideographs
        0x3400 <= code <= 0x4DBF or      # CJK Unified Ideographs Extension A
        0x20000 <= code <= 0x2A6DF or    # CJK Unified Ideographs Extension B
        0x2A700 <= code <= 0x2B73F or    # CJK Unified Ideographs Extension C
        0x2B740 <= code <= 0x2B81F or    # CJK Unified Ideographs Extension D
        0x2B820 <= code <= 0x2CEAF or    # CJK Unified Ideographs Extension E
        0x2CEB0 <= code <= 0x2EBEF or    # CJK Unified Ideographs Extension F
        0x3040 <= code <= 0x309F or      # Hiragana
        0x30A0 <= code <= 0x30FF or      # Katakana
        0xAC00 <= code <= 0xD7AF         # Hangul Syllables
    )


def _number_to_words(num: int) -> str:
    """Convert an integer (0-999999) to English words."""
    if num == 0:
        return "zero"

    ones = ["", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
    teens = ["ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
             "sixteen", "seventeen", "eighteen", "nineteen"]
    tens = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]

    def convert_below_thousand(n: int) -> str:
        if n == 0:
            return ""
        elif n < 10:
            return ones[n]
        elif n < 20:
            return teens[n - 10]
        elif n < 100:
            result = tens[n // 10]
            if n % 10 != 0:
                result += " " + ones[n % 10]
            return result
        else:
            result = ones[n // 100] + " hundred"
            if n % 100 != 0:
                result += " " + convert_below_thousand(n % 100)
            return result

    if num < 1000:
        return convert_below_thousand(num)
    else:
        thousands = num // 1000
        remainder = num % 1000
        result = convert_below_thousand(thousands) + " thousand"
        if remainder != 0:
            result += " " + convert_below_thousand(remainder)
        return result


# Malayalam's old chillu spelling (consonant + virama + ZWJ) -> the atomic chillu letter. NFKC
# leaves the two apart, and a script and a transcript may use either.
_CHILLU = {
    "\u0d23\u0d4d\u200d": "\u0d7a",   # ണ്‍ -> ൺ
    "\u0d28\u0d4d\u200d": "\u0d7b",   # ന്‍ -> ൻ
    "\u0d30\u0d4d\u200d": "\u0d7c",   # ര്‍ -> ർ
    "\u0d32\u0d4d\u200d": "\u0d7d",   # ല്‍ -> ൽ
    "\u0d33\u0d4d\u200d": "\u0d7e",   # ള്‍ -> ൾ
}


def normalize_text(text: str, language: str | None = None) -> list[str]:
    """Normalize text for word-level or character-level comparison.

    Process:
    1. Apply NFKC normalization
    2. Apply casefold, map Malayalam chillu sequences to their atomic letters, then drop the
       remaining invisible format characters (category Cf, e.g. ZWJ/ZWNJ)
    3. Remove apostrophes between letters (ASCII and curly quotes)
    4. Replace other punctuation and symbol characters with space
    5. Split into tokens, with CJK characters as individual tokens
    6. Spell out ASCII digit-only tokens as English words if language is None, "auto", or starts with "en"

    Combining marks (category M) are preserved as they are part of words.
    """
    # Apply NFKC normalization
    normalized = unicodedata.normalize("NFKC", text)

    # Apply casefold
    normalized = normalized.casefold()

    for sequence, chillu in _CHILLU.items():
        normalized = normalized.replace(sequence, chillu)
    normalized = "".join(c for c in normalized if unicodedata.category(c) != "Cf")

    # Process punctuation: remove apostrophes between letters, replace others with space
    # Handle both ASCII apostrophe (U+0027) and right single quotation mark (U+2019)
    result = []
    for i, char in enumerate(normalized):
        # Check if this is an apostrophe character
        is_apostrophe = ord(char) == 0x0027 or ord(char) == 0x2019

        if is_apostrophe:
            # Check if between two letters
            prev_is_letter = i > 0 and unicodedata.category(normalized[i - 1])[0] == 'L'
            next_is_letter = i < len(normalized) - 1 and unicodedata.category(normalized[i + 1])[0] == 'L'
            if prev_is_letter and next_is_letter:
                # Remove apostrophe
                continue
            else:
                # Replace with space
                result.append(" ")
        else:
            category = unicodedata.category(char)
            if category.startswith("P") or category.startswith("S"):
                # Replace punctuation/symbol with space
                result.append(" ")
            else:
                result.append(char)

    normalized = "".join(result)

    # Tokenize: split on whitespace and handle CJK characters individually
    tokens = []
    current_word = []
    for char in normalized:
        if _is_cjk_character(char):
            # CJK character becomes its own token
            if current_word:
                tokens.append("".join(current_word))
                current_word = []
            tokens.append(char)
        elif char.isspace():
            if current_word:
                tokens.append("".join(current_word))
                current_word = []
        else:
            current_word.append(char)

    if current_word:
        tokens.append("".join(current_word))

    # Convert digit-only tokens to words for English language
    if language is None or language == "auto" or (language and language.startswith("en")):
        processed_tokens = []
        for token in tokens:
            if token and all(c.isdigit() for c in token):
                num_val = int(token)
                if 0 <= num_val <= 999999:
                    # Convert to words and split on spaces
                    words = _number_to_words(num_val).split()
                    processed_tokens.extend(words)
                else:
                    processed_tokens.append(token)
            else:
                processed_tokens.append(token)
        tokens = processed_tokens

    return tokens


# Applied in order, then runs of the same letter collapse.
_SPELLING_RULES = (("ck", "k"), ("ph", "f"), ("q", "k"), ("c", "k"), ("x", "ks"))


def _is_latin_letter(char: str) -> bool:
    return char.isalpha() and "LATIN" in unicodedata.name(char, "")


def phonetic_key(word: str) -> str:
    """A rough spelling-independent key for a word made of Latin letters, so the same-sounding
    spellings of a word ("kanna", "Kana", "Cana") share one. Any other word is its own key."""
    stripped = "".join(c for c in unicodedata.normalize("NFKD", word)
                       if not unicodedata.combining(c))
    if not stripped or not all(_is_latin_letter(c) for c in stripped):
        return word
    key = stripped.casefold()
    for old, new in _SPELLING_RULES:
        key = key.replace(old, new)
    return "".join(c for i, c in enumerate(key) if i == 0 or c != key[i - 1])


def wer(reference: str, hypothesis: str, language: str | None = None) -> float:
    """Calculate word/character error rate using Levenshtein distance.

    WER = edit_distance / max(1, len(reference_tokens))

    For CJK text, this becomes character error rate since each CJK character is a token.

    A substituted word costs nothing when both words share a `phonetic_key`.

    Special case: if both reference and hypothesis are empty, return 0.0
    """
    # Normalize both inputs first
    ref_tokens = normalize_text(reference, language=language)
    hyp_tokens = normalize_text(hypothesis, language=language)

    # Special case: both empty
    if not ref_tokens and not hyp_tokens:
        return 0.0

    # Calculate Levenshtein distance using dynamic programming, over phonetic keys
    ref_keys = [phonetic_key(t) for t in ref_tokens]
    hyp_keys = [phonetic_key(t) for t in hyp_tokens]
    m, n = len(ref_keys), len(hyp_keys)

    # Create DP table
    dp = [[0] * (n + 1) for _ in range(m + 1)]

    # Initialize first row and column
    for i in range(m + 1):
        dp[i][0] = i
    for j in range(n + 1):
        dp[0][j] = j

    # Fill DP table
    for i in range(1, m + 1):
        for j in range(1, n + 1):
            if ref_keys[i - 1] == hyp_keys[j - 1]:
                dp[i][j] = dp[i - 1][j - 1]
            else:
                dp[i][j] = 1 + min(dp[i - 1][j], dp[i][j - 1], dp[i - 1][j - 1])

    edit_distance = dp[m][n]

    # WER = edit_distance / max(1, len(ref_tokens))
    return edit_distance / max(1, len(ref_tokens))


def _edit_ops(ref: list[str], hyp: list[str]) -> list[tuple[str, str | None, str | None]]:
    """One cheapest alignment of two token lists, compared by `phonetic_key` like `wer`: a list of
    ("same" | "changed", ref, hyp), ("dropped", ref, None) and ("added", None, hyp). Where several alignments
    cost the same, a word heard as two is a change next to an addition, never an addition at the edge."""
    ref_keys, hyp_keys = [phonetic_key(t) for t in ref], [phonetic_key(t) for t in hyp]
    m, n = len(ref), len(hyp)
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(m + 1):
        dp[i][0] = i
    for j in range(n + 1):
        dp[0][j] = j
    for i in range(1, m + 1):
        for j in range(1, n + 1):
            same = ref_keys[i - 1] == hyp_keys[j - 1]
            dp[i][j] = dp[i - 1][j - 1] if same else 1 + min(dp[i - 1][j], dp[i][j - 1], dp[i - 1][j - 1])
    ops: list[tuple[str, str | None, str | None]] = []
    i, j = m, n
    while i or j:                          # walk back, the diagonal first
        if i and j and dp[i][j] == dp[i - 1][j - 1] + (ref_keys[i - 1] != hyp_keys[j - 1]):
            ops.append(("same" if ref_keys[i - 1] == hyp_keys[j - 1] else "changed", ref[i - 1], hyp[j - 1]))
            i, j = i - 1, j - 1
        elif i and dp[i][j] == dp[i - 1][j] + 1:
            ops.append(("dropped", ref[i - 1], None))
            i -= 1
        else:
            ops.append(("added", None, hyp[j - 1]))
            j -= 1
    return ops[::-1]


def _sounds_same(a: list[str], b: list[str]) -> bool:
    """Whether two runs of words sound the same once joined ("every day" / "everyday", "to day" / "today")."""
    return bool(a) and bool(b) and phonetic_key("".join(a)) == phonetic_key("".join(b))


def word_changes(text: str, transcript: str, language: str | None = None) -> list[str]:
    """The words a transcript drops or adds compared with its text, normalised like `wer` (case, punctuation,
    numbers, same-sounding spellings): 'dropped "really"', 'added "oh"', neighbouring words together. A word heard
    one-for-one as another (mostly a transcriber misspelling a name: "kalith" for "kaelith", "ibsm" for "ibm") is
    not a change, nor is a word split or joined when it sounds the same ("to day" / "today"). Empty when none."""
    out: list[str] = []
    run: list[tuple[str, str | None, str | None]] = []

    def flush() -> None:
        ref = [r for _, r, _ in run if r]
        hyp = [h for _, _, h in run if h]
        if run and not _sounds_same(ref, hyp):
            kind = ""
            for op, r, h in run:
                if op == "changed":
                    continue
                word = r if op == "dropped" else h
                if op == kind:
                    out[-1] = out[-1][:-1] + f' {word}"'
                else:
                    out.append(f'{op} "{word}"')
                kind = op
        run.clear()

    for op in _edit_ops(normalize_text(text, language), normalize_text(transcript, language)):
        if op[0] == "same":
            flush()
        else:
            run.append(op)
    flush()
    return out


def edge_extras(text: str, transcript: str, language: str | None = None) -> list[str]:
    """Words the transcript has before the text's first matching word or after its last (like a model saying
    "Really," before every line), as reasons, also when the words around them were misheard. A word heard as two
    at an edge is not an extra."""
    ops = _edit_ops(normalize_text(text, language), normalize_text(transcript, language))
    same = [k for k, op in enumerate(ops) if op[0] == "same"]
    if not same:
        return []                         # nothing lines up: the WER says it
    reasons = []
    for where, edge in (("start", ops[:same[0]]), ("end", ops[same[-1] + 1:])):
        ref = [r for _, r, _ in edge if r]
        hyp = [h for _, _, h in edge if h]
        extra = len(hyp) - len(ref)
        if extra > 0 and not _sounds_same(ref, hyp):
            words = hyp[:extra] if where == "start" else hyp[-extra:]
            reasons.append(f'{EXTRA_WORDS_PREFIX}{where}: "{" ".join(words)}"')
    return reasons


# Reason texts that are also read back from take sidecars (see `is_length_only`).
LENGTH_REASON_PREFIX = "speech "
DROPPED_REASON = "text dropped by the engine"
UNMEASURED_REASON = "could not measure the take's length"
WORDS_REASON_PREFIX = "words differ from the text: "
EXTRA_WORDS_PREFIX = "extra words at the "
# A take asked to fill exactly the slot may come back a few milliseconds long.
LENGTH_TOLERANCE_S = 0.05


def is_length_only(reasons: list[str]) -> bool:
    """True when a failed check's only reason is that the speech is too long for the slot."""
    return len(reasons) == 1 and reasons[0].startswith(LENGTH_REASON_PREFIX)


@dataclass(frozen=True)
class CheckResult:
    """Result of a dialogue take check."""
    verdict: Literal["pass", "fail"]
    reasons: list[str]
    wer: float
    length_only: bool


def check_take(
    text: str,
    transcript: str,
    duration: float | None,
    dropped: bool,
    *,
    max_wer: float,
    allowed_speech_s: float,
    language: str | None = None,
    exact: bool = False,
) -> CheckResult:
    """Check a dialogue take against the script.

    Args:
        text: The script text for the dialogue
        transcript: The transcribed text from the voice take
        duration: Duration of the take in seconds, or None when it could not be measured
            (a failure, never a length-only one)
        dropped: Whether the text was dropped by the engine
        max_wer: Maximum allowed word error rate
        allowed_speech_s: Maximum allowed duration in seconds (a take up to
            LENGTH_TOLERANCE_S longer still fits)
        language: Language code (None, "auto", or language code like "en", "fr")
        exact: The transcript must drop and add no words (a voice audition: its text becomes the clone's
            ref_text); a word heard one-for-one as another is left to the WER (see `word_changes`).
            Otherwise only words beyond the text's first or last word fail a take whose WER is within
            `max_wer` (a mis-heard word inside the text is left to the WER).

    Returns:
        CheckResult with verdict, reasons, wer, and length_only flag
    """
    # Normalize and compute WER once
    computed_wer = wer(text, transcript, language=language)

    # Build reasons list in order: wer (or the words), dropped, length
    reasons = []
    if computed_wer > max_wer:
        reasons.append(f"wer {computed_wer:.2f} > {max_wer:.2f}")
    elif exact:
        changes = word_changes(text, transcript, language)
        if changes:
            reasons.append(WORDS_REASON_PREFIX + "; ".join(changes))
    else:
        reasons += edge_extras(text, transcript, language)
    if dropped:
        reasons.append(DROPPED_REASON)
    if duration is None:
        reasons.append(UNMEASURED_REASON)
    elif duration > allowed_speech_s + LENGTH_TOLERANCE_S:
        reasons.append(f"{LENGTH_REASON_PREFIX}{duration:.1f} s does not fit a {allowed_speech_s:.1f} s slot")

    verdict: Literal["pass", "fail"] = "pass" if not reasons else "fail"
    return CheckResult(
        verdict=verdict,
        reasons=reasons,
        wer=computed_wer,
        length_only=is_length_only(reasons),
    )
