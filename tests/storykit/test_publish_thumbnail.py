import io

import pytest
from PIL import Image, ImageStat

from storykit.models import CardTheme
from storykit.publish.thumbnail import (COVER_SIZE, THUMB_SIZE, HookTooLong, draw_thumbnail, enlargement,
                                        jpeg_bytes, size_of)

THEME = CardTheme()


def picture(size=(2048, 1152)):
    img = Image.new("RGB", size, (200, 180, 160))
    for x in range(0, size[0], 64):                       # some texture so brightness differences show
        img.paste((90, 120, 200), (x, 0, x + 32, size[1]))
    return img


def mean(img, box):
    return ImageStat.Stat(img.convert("L").crop(box)).mean[0]


def test_sizes_and_enlargement():
    assert size_of("thumbnail") == THUMB_SIZE == (1280, 720) and size_of("cover") == COVER_SIZE == (1080, 1920)
    assert enlargement((2048, 1152), THUMB_SIZE) < 1
    assert enlargement((2048, 1152), COVER_SIZE) == pytest.approx(1920 / 1152)
    assert enlargement((1024, 576), THUMB_SIZE) == pytest.approx(1.25)


def test_landscape_left_and_right_darken_the_text_side():
    left = draw_thumbnail(picture(), THUMB_SIZE, "A war with no battles", "left", THEME)
    right = draw_thumbnail(picture(), THUMB_SIZE, "A war with no battles", "right", THEME)
    assert left.size == THUMB_SIZE
    far_left, far_right = (0, 0, 60, 720), (1220, 0, 1280, 720)
    assert mean(left, far_left) < mean(left, far_right)
    assert mean(right, far_right) < mean(right, far_left)


def test_portrait_cover_darkens_the_bottom():
    cover = draw_thumbnail(picture(), COVER_SIZE, "Thirteen days", "left", THEME)
    assert cover.size == COVER_SIZE
    assert mean(cover, (0, 1700, 1080, 1760)) < mean(cover, (0, 100, 1080, 160))


def test_same_input_same_bytes_and_under_two_megabytes():
    a = jpeg_bytes(draw_thumbnail(picture(), THUMB_SIZE, "The wall falls", "left", THEME))
    b = jpeg_bytes(draw_thumbnail(picture(), THUMB_SIZE, "The wall falls", "left", THEME))
    assert a == b and len(a) <= 2_000_000
    assert Image.open(io.BytesIO(a)).format == "JPEG"


def test_noisy_picture_steps_quality_down():
    import random
    rnd = random.Random(1)
    noisy = Image.frombytes("RGB", (1280, 720), bytes(rnd.getrandbits(8) for _ in range(1280 * 720 * 3)))
    data = jpeg_bytes(noisy)
    assert len(data) <= 2_000_000


def test_hook_that_cannot_fit_raises():
    with pytest.raises(HookTooLong, match="shorten"):
        draw_thumbnail(picture(), THUMB_SIZE, "Incomprehensibilitiesnotwithstandingly extraordinarily", "left", THEME)
