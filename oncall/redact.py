"""Secret / PII redaction applied before any text reaches the model, a report or the DB."""

import re

_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)\b(authorization:?\s*bearer)\s+[A-Za-z0-9._\-~+/=]{6,}"), r"\1 <redacted>"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|apikey)(\s*[=:]\s*)\S+"), r"\1\2<redacted>"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "<aws-key>"),
    (re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"), "<email>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<ip>"),
    (re.compile(r"(?i)\b(postgres(?:ql)?|mysql|redis)://[^\s:@/]+:[^\s@]+@"), r"\1://<user>:<redacted>@"),
]


def redact(text: str) -> tuple[str, int]:
    """Return (clean text, number of substitutions)."""
    n = 0
    for pat, repl in _RULES:
        text, k = pat.subn(repl, text)
        n += k
    return text, n
