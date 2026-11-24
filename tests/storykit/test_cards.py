import hashlib

import pytest
from PIL import Image

from pathlib import Path

from storykit.models import Beat, Card, CardTheme
from storykit.render import cards
from storykit.render.cards import (SETTLED_S, Anim, Layer, apply_vignette, build_chapter, build_term, build_title,
                                   card_background, compose, layer_state, CardInfo, card_info)
from storykit.render.text import load_font, wrap
from .conftest import assert_golden

THEME = CardTheme()
SIZES = {"16x9": (1920, 1080), "9x16": (1080, 1920)}
TITLE = ("The Fall of Constantinople", "Spring, 1453")
TERM = ("Greek fire", "An incendiary weapon used by the Byzantine navy. Its recipe was a state secret and is still lost.")


def sha(img):
    return hashlib.sha256(img.tobytes()).hexdigest()


def gradient_bg():
    im = Image.new("RGB", (1600, 900))
    im.putdata([(x * 255 // 1599, y * 255 // 899, 120) for y in range(900) for x in range(1600)])
    return im


OVERLAY_GOLDEN = {
    ('overlay', '16x9'): 'e0ce2a9bbf355d57fcd698799a56cc1cbfebd66b5b7dc33f87c9afc3aad9f9da',
    ('overlay', '9x16'): '84d8d2cc1808c9df4918bc8f6cea74acbcd1f5c5c2da6aa18a7b0220a7abc471',
}


def test_overlay_alpha_zero_leaves_frame():
    frame = Image.new("RGB", (1920, 1080), (90, 100, 110))
    before = frame.tobytes()
    cards.draw_overlay(frame, THEME, "1452 — Rumeli Hisarı", 0.0)
    assert frame.tobytes() == before


def test_overlay_draws_and_fades():
    def run(a):
        f = Image.new("RGB", (1920, 1080), (90, 100, 110))
        cards.draw_overlay(f, THEME, "1452 — Rumeli Hisarı", a)
        return f
    full, half = run(1.0), run(0.5)
    assert full.tobytes() != Image.new("RGB", (1920, 1080), (90, 100, 110)).tobytes()
    assert half.tobytes() != full.tobytes()
    # band is top-left: nothing above 8 % of the height, nothing below the band
    assert full.getpixel((100, int(1080 * 0.08) - 3)) == (90, 100, 110)
    assert full.getpixel((100, int(1080 * 0.30))) == (90, 100, 110)
    assert_golden(sha(full), OVERLAY_GOLDEN[("overlay", "16x9")])


def test_overlay_portrait_golden():
    f = Image.new("RGB", (1080, 1920), (90, 100, 110))
    cards.draw_overlay(f, THEME, "1452 — Rumeli Hisarı", 1.0)
    assert f.getpixel((100, int(1920 * 0.12) - 3)) == (90, 100, 110)
    assert f.getpixel((100, int(1920 * 0.30))) == (90, 100, 110)
    assert_golden(sha(f), OVERLAY_GOLDEN[("overlay", "9x16")])


def test_load_font_families_weights_and_cache():
    a = load_font("serif", 60, 600, THEME)
    b = load_font("sans", 40, 400, THEME)
    assert a is load_font("serif", 60, 600, THEME)
    assert a is not load_font("serif", 60, 700, THEME)
    assert a.getlength("Hello") != b.getlength("Hello")
    assert load_font("sans", 40, 800, THEME).getlength("Hello world") > load_font("sans", 40, 300, THEME).getlength("Hello world")
    assert load_font("serif", 300, 400, THEME).getlength("H") > 0  # opsz clamped to the axis range


def test_wrap_widths_and_split():
    font = load_font("sans", 40, 400, THEME)
    lines = wrap("An incendiary weapon used by the Byzantine navy. Its recipe was a state secret.", font, 500)
    assert len(lines) > 2 and all(font.getlength(l) <= 500 for l in lines)
    assert " ".join(lines) == "An incendiary weapon used by the Byzantine navy. Its recipe was a state secret."
    long = wrap("x" + "W" * 60 + " ok", font, 300)
    assert all(font.getlength(l) <= 300 for l in long)
    assert "".join(long).replace(" ", "") == "x" + "W" * 60 + "ok"
    assert wrap("", font, 300) == []


@pytest.mark.parametrize("aspect,size,rows", [("16:9", (1920, 1080), 2), ("9:16", (1080, 1920), 3)])
def test_overlay_never_meets_max_row_caption(aspect, size, rows):
    from storykit.render.captions import LIMITS, draw_caption
    frame = Image.new("RGB", size, (90, 100, 110))
    ov = cards.draw_overlay(frame, THEME, "1452 — Rumeli Hisarı, the fortress on the Bosphorus", 1.0)
    chars = LIMITS[aspect][0]
    text = "\n".join(["W" * chars] * rows)
    cap = draw_caption(frame, text, THEME, aspect)
    assert ov[3] <= cap[1] or cap[3] <= ov[1] or ov[2] <= cap[0] or cap[2] <= ov[0]
    assert ov[1] == round(size[1] * (0.12 if aspect == "9:16" else 0.08))


def test_overlay_alpha_zero_returns_none():
    assert cards.draw_overlay(Image.new("RGB", (100, 100)), THEME, "x", 0) is None


LONG_OVERLAY = "Spring 1453 — the Theodosian Walls of Constantinople, besieged by land"  # 70 characters


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920), (960, 540), (540, 960)])
def test_long_overlay_stays_inside_the_frame(size):
    assert len(LONG_OVERLAY) == 70
    w, h = size
    frame = Image.new("RGB", size, (90, 100, 110))
    box = cards.draw_overlay(frame, THEME, LONG_OVERLAY, 1.0)
    margin = round(min(w, h) * 0.06)
    assert box[0] == margin and box[2] <= w - margin and 0 <= box[1] < box[3] <= h
    assert box[1] == round(h * (0.12 if h > w else 0.08))
    normal = round(min(w, h) * 0.04)
    assert box[3] - box[1] <= 2 * round(normal * 1.25) + 2 * round(min(w, h) * 0.02)  # at most 2 rows


def test_overlay_shrinks_before_wrapping():
    frame = Image.new("RGB", (1920, 1080), (90, 100, 110))
    text = "Spring 1453 — the Theodosian Walls of Constantinople, besieged by land and by sea, at dawn on Tuesday"
    box = cards.draw_overlay(frame, THEME, text, 1.0)
    u, normal = 1080, round(1080 * 0.04)
    one_row = round(normal * 1.25) + 2 * round(u * 0.02)
    assert box[3] - box[1] < one_row and box[2] <= 1920 - round(u * 0.06)  # one smaller row


def test_overlay_very_long_text_two_rows():
    frame = Image.new("RGB", (1080, 1920), (90, 100, 110))
    box = cards.draw_overlay(frame, THEME, " ".join(["Constantinople"] * 20), 1.0)
    assert box[2] <= 1080 - round(1080 * 0.06)
    assert box[3] - box[1] <= 2 * round(round(1080 * 0.04) * 1.25) + 2 * round(1080 * 0.02)


def test_display_font_loads_bold_oswald():
    f = load_font("display", 120, 700, THEME)
    assert f.getname()[0] == "Oswald"
    assert f.getlength("MOON") < load_font("sans", 120, 700, THEME).getlength("MOON")  # condensed
    assert CardTheme().font_display == "Oswald"


@pytest.mark.parametrize("kind,s0", [("punch", 1.25), ("pop", 0.6), ("fade", 1.0), ("rise", 1.0)])
def test_layer_state_before_during_after(kind, s0):
    a = Anim(kind, 0.2, 0.4)
    al, sc, dy = layer_state(a, 0.1)
    assert al == 0.0 and sc == pytest.approx(s0) and dy == pytest.approx(0.25 if kind == "rise" else 0.0)
    al, sc, dy = layer_state(a, 0.4)
    assert 0.0 < al < 1.0
    if s0 != 1.0:
        assert min(s0, 1.0) < sc < max(s0, 1.0)
    assert layer_state(a, 0.6) == (1.0, 1.0, 0.0) == layer_state(a, 5.0)


def test_ease_out_is_front_loaded():
    al, _, _ = layer_state(Anim("fade", 0.0, 1.0), 0.5)
    assert al > 0.8  # ease-out cubic: 1 - 0.5**3 = 0.875


def _square(colour=(255, 0, 0, 255), n=40):
    return Image.new("RGBA", (n, n), colour)


def test_compose_settled_pastes_layer_and_keeps_base():
    base = Image.new("RGB", (200, 100), (10, 10, 10))
    out = compose(base, [Layer(_square(), 20, 30, Anim("punch", 0.0, 0.45))], SETTLED_S)
    assert out.getpixel((40, 50)) == (255, 0, 0) and out.getpixel((5, 5)) == (10, 10, 10)
    assert base.getpixel((40, 50)) == (10, 10, 10)  # base untouched


def test_compose_before_start_shows_only_base():
    base = Image.new("RGB", (200, 100), (10, 10, 10))
    out = compose(base, [Layer(_square(), 20, 30, Anim("fade", 0.5, 0.4))], 0.2)
    assert out.tobytes() == base.tobytes()


def test_compose_scales_about_centre_and_clips_at_edges():
    base = Image.new("RGB", (100, 100), (0, 0, 0))
    big = Layer(_square(n=100), 0, 0, Anim("punch", 0.0, 1.0))
    out = compose(base, [big], 0.0001)  # alpha ~0 but scale 1.25 overhangs every edge: must not raise
    assert out.size == (100, 100)
    mid = compose(base, [Layer(_square(n=40), 30, 30, Anim("pop", 0.0, 1.0))], 0.05)
    xs = [x for x in range(100) if mid.getpixel((x, 50))[0] > 0]
    assert xs and abs((min(xs) + max(xs)) / 2 - 49.5) <= 1.5  # centred on the settled centre


def test_compose_rise_offsets_down_then_settles():
    base = Image.new("RGB", (100, 200), (0, 0, 0))
    lay = Layer(_square(n=40), 30, 80, Anim("rise", 0.0, 1.0))
    early = compose(base, [lay], 0.2)
    ys = [y for y in range(200) if early.getpixel((50, y))[0] > 0]
    assert min(ys) > 80
    late = compose(base, [lay], 1.5)
    assert [y for y in range(200) if late.getpixel((50, y))[0] > 0][0] == 80


def test_vignette_darkens_edges_more_than_centre():
    img = apply_vignette(Image.new("RGB", (400, 300), (200, 200, 200)))
    centre, corner = img.getpixel((200, 150))[0], img.getpixel((2, 2))[0]
    assert centre == pytest.approx(200 * 0.70, abs=6)  # 30 % black at the centre
    assert corner < 200 * 0.25  # about 82 % black at the edges


SAFE = 0.07
LONG_TITLE = "The Extraordinary and Improbable Voyage of the Lunar Module Eagle to the Sea of Tranquility"
LONG_WORD = "Pneumonoultramicroscopicsilicovolcanoconiosis"
LONG_BODY = " ".join(["A quantum bit can hold a blend of zero and one until it is measured."] * 6)
PREVIEW = {"16x9": (960, 540), "9x16": (540, 960)}


def inside(layers, size):
    w, h = size
    for lay in layers:
        assert lay.x >= SAFE * w - 1 and lay.y >= SAFE * h - 1, (lay.x, lay.y)
        assert lay.x + lay.image.width <= (1 - SAFE) * w + 1, (lay.x, lay.image.width)
        assert lay.y + lay.image.height <= (1 - SAFE) * h + 1, (lay.y, lay.image.height)


@pytest.mark.parametrize("size", [*SIZES.values(), *PREVIEW.values()])
@pytest.mark.parametrize("title", ["Man on the Moon", LONG_TITLE, LONG_WORD])
def test_title_layers_stay_in_the_safe_area(size, title):
    layers = build_title(size, THEME, title, "Can a quantum computer learn?")
    inside(layers, size)
    assert [lay.anim.kind for lay in layers] == ["punch", "fade"]


@pytest.mark.parametrize("size", [*SIZES.values(), *PREVIEW.values()])
@pytest.mark.parametrize("name", ["Bits and Qubits", LONG_TITLE, LONG_WORD])
def test_chapter_layers_stay_in_the_safe_area(size, name):
    layers = build_chapter(size, THEME, name, 12)
    inside(layers, size)
    assert [lay.anim.kind for lay in layers] == ["pop", "punch"]


@pytest.mark.parametrize("size", [*SIZES.values(), *PREVIEW.values()])
@pytest.mark.parametrize("body", ["short body", LONG_BODY])
def test_term_layers_stay_in_the_safe_area(size, body):
    layers = build_term(size, THEME, "Qubit", body)
    inside(layers, size)
    assert [lay.anim.kind for lay in layers] == ["fade", "punch", "rise"]
    left = round(0.08 * size[0])
    for lay in layers:  # pill, heading and definition share the visible left edge
        assert abs(lay.x + lay.image.getchannel("A").getbbox()[0] - left) <= 3


def test_short_916_title_is_big():
    w, h = SIZES["9x16"]
    title = build_title((w, h), THEME, "Man on the Moon", "")[0]
    assert title.px >= 0.18 * w
    assert len(build_title((w, h), THEME, "Man on the Moon", "")) == 1  # no subtitle, no pill


def test_long_title_shrinks_to_three_lines():
    w, h = SIZES["9x16"]
    short = build_title((w, h), THEME, "Moon", "")[0]
    long = build_title((w, h), THEME, LONG_TITLE, "")[0]
    assert long.px < short.px
    f = load_font("display", long.px, 700, THEME)
    asc, desc = f.getmetrics()
    three = 2 * round(0.95 * long.px) + asc + desc + 2 * round(0.15 * long.px)
    assert long.image.height <= three + 2  # at most 3 lines (plus the shadow pad)


def test_chapter_without_number_has_only_the_name():
    assert [lay.anim.kind for lay in build_chapter(SIZES["16x9"], THEME, "Part Two", None)] == ["punch"]


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])
def test_chapter_number_sits_close_above_the_name(size):
    num, name = build_chapter(size, THEME, "The Walls", 2)

    def ink(lay):  # the visible ink (alpha > 200): the stroke and letters, not the soft shadow's tail
        l, t, r, b = lay.image.getchannel("A").point(lambda v: 255 if v > 200 else 0).getbbox()
        return lay.y + t, lay.y + b

    gap = ink(name)[0] - ink(num)[1]
    assert 0.01 * min(size) <= gap <= 0.05 * min(size)


def test_whitespace_subtitle_gives_no_pill():
    layers = build_title(SIZES["16x9"], THEME, "Title", "   ")
    assert [lay.anim.kind for lay in layers] == ["punch"]


LIGHT = CardTheme(ink="#1A1A1A", paper="#F4EFE6")


def _lum(rgb):
    r, g, b = rgb[:3]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("kind", ["title", "chapter"])
@pytest.mark.parametrize("name", SIZES)
def test_light_theme_text_over_a_picture_is_lighter_than_the_picture(kind, name):
    size = SIZES[name]
    base = card_background(size, LIGHT, gradient_bg())
    if kind == "title":
        text = build_title(size, LIGHT, *TITLE, on_picture=True)[0]
    else:
        text = build_chapter(size, LIGHT, "The Walls", 2, on_picture=True)[1]
    out = compose(base, [text], SETTLED_S + 1.0)
    mask = text.image.getchannel("A").point(lambda v: 255 if v > 200 else 0)
    box = (text.x, text.y, text.x + text.image.width, text.y + text.image.height)
    ink_px = [p for p, m in zip(out.crop(box).get_flattened_data(), mask.get_flattened_data()) if m]
    around = list(base.crop(box).get_flattened_data())
    assert sum(map(_lum, ink_px)) / len(ink_px) > 2 * sum(map(_lum, around)) / len(around)


@pytest.mark.parametrize("kind", ["title", "chapter"])
def test_light_theme_text_on_paper_keeps_ink(kind):
    size = SIZES["16x9"]
    text = (build_title(size, LIGHT, *TITLE)[0] if kind == "title"
            else build_chapter(size, LIGHT, "The Walls", 2)[1])
    a = text.image.getchannel("A")
    x, y = next((x, y) for y in range(a.height) for x in range(a.width) if a.getpixel((x, y)) == 255)
    assert text.image.getpixel((x, y))[:3] == (0x1A, 0x1A, 0x1A)


def test_chapter_number_is_an_outline():
    num = build_chapter(SIZES["16x9"], THEME, "Bits and Qubits", 1)[0]
    a = num.image.getchannel("A")
    assert a.getextrema()[1] == 255
    # transparent inside (bar the faint shadow): along the middle row every opaque run is a thin stroke, never a filled stem
    stroke = max(3, round(0.012 * 1080))
    row = [a.getpixel((x, num.image.height // 2)) > 200 for x in range(a.width)]
    runs, n = [], 0
    for v in row + [False]:
        if v:
            n += 1
        elif n:
            runs.append(n)
            n = 0
    assert len(runs) >= 4 and max(runs) <= stroke + 2
    assert sorted(runs)[len(runs) // 2] >= 0.8 * stroke


def test_card_background_vignettes_a_picture_and_falls_back_to_paper():
    assert card_background((320, 180), THEME, None).getpixel((5, 5)) == (0x15, 0x12, 0x0F)
    pic = card_background((320, 180), THEME, gradient_bg())
    flat = Image.new("RGB", (320, 180), (200, 200, 200))
    v = card_background((320, 180), THEME, flat)
    assert v.getpixel((2, 2))[0] < v.getpixel((160, 90))[0] < 200
    assert pic.size == (320, 180)
    assert abs(v.getpixel((160, 90))[0] - 200 * 0.60 * 0.70) <= 6  # dimmed to 60 %, then the 30 % centre vignette
    assert v.getpixel((2, 2))[0] < v.getpixel((160, 90))[0]


def make(kind, size):
    if kind == "title":
        return cards.draw_title(size, THEME, *TITLE, None)
    if kind == "title_bg":
        return cards.draw_title(size, THEME, *TITLE, gradient_bg())
    if kind == "chapter":
        return cards.draw_chapter(size, THEME, "The Walls", 2, gradient_bg())
    return cards.draw_term(size, THEME, *TERM)


# pinned after a visual check of the rendered PNGs (one machine, bundled fonts)
GOLDEN = {
    ('title', '16x9'): 'a6863e3677a13ff451c7239608e92474f9001c85666a51d376eef7ae8979ee9d',
    ('title', '9x16'): 'ce29ef5e5b45a9c21016bbeadeaa8777b5ddde563e708de584b811c20ee80aaf',
    ('title_bg', '16x9'): '0452d8ea527b372c65ebbb385a07b60aa69eb25eec5db7fb516de105170d6f24',
    ('title_bg', '9x16'): 'a8e243435d3a44f3f8f696ba79875cc358b31f818c4769865232cb62a0c0a7a6',
    ('chapter', '16x9'): '95b3290ea7b8e8753044870add107b59e886c2a0b292263a1dd1872094f9b960',
    ('chapter', '9x16'): 'a51315acfc8ecc9ad8cb0480f4eceaac8ca68b86c6d0826e025823ee7e79b9f6',
    ('term', '16x9'): '144f4e3e8b284badb4133016cb166e7756020f62adaaf2a93c7a87f1d2773b9b',
    ('term', '9x16'): '13ac840f71f81276a0a25edd5a7d6078e3524903e1de1a9984bd4378fb9e4772',
}


@pytest.mark.parametrize("kind", ["title", "title_bg", "chapter", "term"])
@pytest.mark.parametrize("name", SIZES)
def test_card_still_size_mode_and_golden(kind, name):
    img = make(kind, SIZES[name])
    assert img.size == SIZES[name] and img.mode == "RGB"
    assert sha(img) == sha(make(kind, SIZES[name]))  # deterministic
    assert_golden(sha(img), GOLDEN[(kind, name)])


def _b(i, kind, ctype=None):
    if kind == "card":
        title = "T" if ctype != "term" else ""
        card = Card(type=ctype, title=title, heading="H" if ctype == "term" else "", body="b" if ctype == "term" else "")
        return Beat(id=f"b{i:03d}", kind="card", card=card)
    return Beat(id=f"b{i:03d}", kind="image", picture="p", hold=1.0)


def test_card_info_numbers_chapters_and_picks_their_pictures():
    p = lambda n: Path(f"/x/{n}.png")
    beats = [(_b(1, "card", "title"), None), (_b(2, "card", "chapter"), None), (_b(3, "image"), None),
             (_b(4, "image"), p(4)), (_b(5, "card", "term"), None), (_b(6, "card", "chapter"), None),
             (_b(7, "image"), p(7)), (_b(8, "card", "chapter"), None)]
    info = card_info(beats)
    assert info == {0: CardInfo(None, p(4)), 1: CardInfo(1, p(4)), 4: CardInfo(None, None),
                    5: CardInfo(2, p(7)), 7: CardInfo(3, None)}


def test_card_info_with_no_pictures():
    beats = [(_b(1, "card", "title"), None), (_b(2, "card", "chapter"), None), (_b(3, "image"), None)]
    assert card_info(beats) == {0: CardInfo(None, None), 1: CardInfo(1, None)}
