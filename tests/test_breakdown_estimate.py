import pytest

from filmkit.breakdown.estimate import Estimate, estimate, fmt_minutes, video_minutes
from filmkit.models import RenderMinutes


class TestVideoMinutes:
    """Test video_minutes function with various table lookups."""

    def test_exact_key(self):
        """Exact key lookup."""
        assert video_minutes(3, {2: 6.5, 3: 12, 4: 23}) == 12

    def test_interpolation_between_keys(self):
        """Linear interpolation between two keys."""
        assert video_minutes(2.5, {2: 6.5, 3: 12, 4: 23}) == pytest.approx(9.25)

    def test_below_smallest_key_proportional_scale(self):
        """Below smallest key: scale proportionally."""
        assert video_minutes(1, {2: 6.5, 3: 12, 4: 23}) == pytest.approx(3.25)

    def test_above_largest_key_extrapolate(self):
        """Above largest key: extrapolate with last slope."""
        assert video_minutes(5, {2: 6.5, 3: 12, 4: 23}) == pytest.approx(34)

    def test_single_key_table_proportional(self):
        """Single key: scale proportionally."""
        assert video_minutes(6, {3: 12}) == pytest.approx(24)


class TestFmtMinutes:
    """Test fmt_minutes formatting."""

    def test_basic_minutes(self):
        """Basic minute formatting."""
        assert fmt_minutes(45.2) == "45 min"

    def test_one_hour_format(self):
        """Format with hours."""
        assert fmt_minutes(65) == "1 h 05 min"

    def test_round_up_small_values(self):
        """Round up to 1 min when value > 0 but small."""
        assert fmt_minutes(0.4) == "1 min"

    def test_zero_minutes(self):
        """Zero minutes formatting."""
        assert fmt_minutes(0) == "0 min"

    def test_multiple_hours(self):
        """Multiple hours formatting."""
        assert fmt_minutes(150) == "2 h 30 min"

    def test_rounding_before_hour_conversion_65_7(self):
        """Rounding 65.7 minutes should give 66 minutes = 1 h 06 min."""
        assert fmt_minutes(65.7) == "1 h 06 min"

    def test_rounding_before_hour_conversion_119_9(self):
        """Rounding 119.9 minutes should give 120 minutes = 2 h 00 min."""
        assert fmt_minutes(119.9) == "2 h 00 min"

    def test_rounding_before_hour_conversion_59_6(self):
        """Rounding 59.6 minutes should give 60 minutes = 1 h 00 min."""
        assert fmt_minutes(59.6) == "1 h 00 min"


class TestEstimate:
    """Test estimate function."""

    def test_estimate_with_defaults(self):
        """Estimate with default RenderMinutes."""
        defaults = RenderMinutes()  # keyframe=1.2, video={2:6.5, 3:12, 4:23}
        result = estimate([2, 3, 4], defaults)

        # shots count
        assert result.shots == 3

        # screen_s = sum of durations
        assert result.screen_s == pytest.approx(9)

        # render_min = 3*1.2 + (6.5 + 12 + 23) = 3.6 + 41.5 = 45.1
        assert result.render_min == pytest.approx(45.1)

    def test_estimate_fields(self):
        """Verify Estimate has correct fields."""
        defaults = RenderMinutes()
        result = estimate([2], defaults)
        assert hasattr(result, "shots")
        assert hasattr(result, "screen_s")
        assert hasattr(result, "render_min")
