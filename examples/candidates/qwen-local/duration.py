import re

_PATTERN = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$")


def parse_duration(s: str) -> int:
    """Convierte '1h2m3s' a segundos. Lanza ValueError si el formato es inválido."""
    if not isinstance(s, str):
        raise ValueError("se esperaba str")
    text = s.strip().lower()
    match = _PATTERN.fullmatch(text)
    if not text or not match:
        raise ValueError(f"duración inválida: {s!r}")
    h, m, sec = (int(g) if g else 0 for g in match.groups())
    return h * 3600 + m * 60 + sec
