import pytest

from duration import parse_duration


@pytest.mark.parametrize("s,expected", [
    ("45s", 45), ("2h", 7200), ("1h30m", 5400), ("1h2m3s", 3723), ("  1H5M ", 3900),
])
def test_valid(s, expected):
    assert parse_duration(s) == expected


@pytest.mark.parametrize("s", ["", "   ", "5x", "3s2m", "1h1h", "-5s", "h"])
def test_invalid(s):
    with pytest.raises(ValueError):
        parse_duration(s)
