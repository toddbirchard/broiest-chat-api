"""Redact sensitive values (IPs, emails, phone numbers) from chat message text."""

import re

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

_IPV4 = re.compile(r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![\w])")

_HEX = r"[0-9A-Fa-f]{1,4}"
# Full form needs 5+ groups, so clock times like 12:30:45 are never mistaken for an address.
# Compressed form needs a `::`.
_IPV6 = re.compile(
    rf"(?<![\w:])(?:"
    rf"(?:{_HEX}:){{4,7}}{_HEX}"
    rf"|(?:{_HEX}:){{1,7}}:(?:{_HEX}(?::{_HEX}){{0,6}})?"
    rf"|::{_HEX}(?::{_HEX}){{0,6}}"
    rf")(?![\w:])"
)

_PHONE = re.compile(
    r"(?<![\w+])(?:"
    r"\+\d{1,3}[\s.-]?(?:\(?\d{1,4}\)?[\s.-]?){2,4}\d{2,4}"  # international: +44 20 7946 0958
    r"|(?:1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}"  # North American: (555) 867-5309
    r")(?!\w)"
)

_RULES: tuple[tuple[re.Pattern, str], ...] = (
    (_EMAIL, "[email]"),
    (_IPV6, "[ip]"),
    (_IPV4, "[ip]"),
    (_PHONE, "[phone]"),
)


def redact(text: str) -> str:
    """Replace IP addresses, email addresses and phone numbers in `text` with placeholders."""
    if not text:
        return text
    for pattern, placeholder in _RULES:
        text = pattern.sub(placeholder, text)
    return text
