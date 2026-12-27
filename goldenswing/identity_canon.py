"""Canonical MT5 account-login / terminal-server spelling.

One account, one HMAC: the export identity is typed by the
operator into a private JSON file (login may be an int or a
digit string, the server name may carry stray whitespace),
while the terminal snapshot reports what MT5 itself returns
(login int, server exact). Without canonicalisation the same
account/server pair produced different login/server HMACs on
the two sides and could never be matched -- or, worse, a
respelled identity read as a different account.

Rules, deliberately narrow:

- Login: MT5 logins are numeric. An int > 0, or an ASCII
  digit string (outer whitespace stripped, leading zeros
  dropped), canonicalises to the plain decimal string.
  Signs, embedded spaces, unicode digits, and non-numeric
  strings are refused (None), never guessed at.
- Server: outer whitespace stripped and internal whitespace
  runs collapsed to one space. Case is preserved: server
  names are broker labels and case respelling is a different
  claim the operator must copy exactly from the terminal.
  Control/format characters (not printable) are refused.

Already-canonical values are unchanged, so HMACs bound
before this module existed still match for identities that
were typed exactly; only respelled variants move, onto the
canonical HMAC. Stdlib only: both forecast provenance and
terminal evidence import this without a layering cycle.
"""
from __future__ import annotations

import re

_MAX_LOGIN_DIGITS = 19  # MT5 login fits a signed 64-bit int
_MAX_SERVER_LEN = 128
_DIGITS_RE = re.compile(r"[0-9]+")
_WS_RUN_RE = re.compile(r"[ \t]+")


def canonical_login(value) -> str | None:
    """Canonical decimal login string, or None if refused."""
    if type(value) is int:
        return str(value) if 0 < value < 10 ** _MAX_LOGIN_DIGITS \
            else None
    if type(value) is not str:
        return None
    text = value.strip()
    if not text or len(text) > _MAX_LOGIN_DIGITS \
            or not _DIGITS_RE.fullmatch(text):
        return None
    number = int(text)
    return str(number) if number > 0 else None


def canonical_server(value) -> str | None:
    """Canonical server label, or None if refused."""
    # Space is not str.isprintable() but is a legitimate
    # separator inside a server label; every other character
    # must be printable (control/format chars refuse).
    if type(value) is not str or len(value) > _MAX_SERVER_LEN \
            or any(c not in " \t" and not c.isprintable()
                   for c in value):
        return None
    text = _WS_RUN_RE.sub(" ", value.strip())
    return text or None
