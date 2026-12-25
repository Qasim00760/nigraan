"""Masks personal data before anything leaves the agent's machine."""

import re

_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
    # Pakistani CNIC: 12345-1234567-1 or 13 digits
    (re.compile(r"\b\d{5}-\d{7}-\d\b"), "[cnic]"),
    (re.compile(r"\b(?:sk|gsk|AIza|ngr)_?[A-Za-z0-9_\-]{16,}\b"), "[secret]"),
    # Provider account ids that appear in rate-limit messages
    (re.compile(r"\borg[_-][A-Za-z0-9]{16,}\b"), "[org]"),
    (re.compile(r"\b(?:\d[ -]?){13,16}\b"), "[number]"),
    (re.compile(r"(?<![\w.])\+?\d[\d\s().-]{8,}\d(?![\w.])"), "[phone]"),
]


def redact(text: str) -> str:
    if not text:
        return text
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text
