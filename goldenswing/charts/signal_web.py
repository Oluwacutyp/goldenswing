"""Signal web: the web home for GoldenSwing's signal verdict.

The signal candidates, the verdict and the status hub had no web home
at all — the live path to a human was Telegram (/status + cards) and
the web surfaces were the TV pages, the terminal and the reader chart.
This module is that home: one self-contained HTML page (vendored
Lightweight Charts, inlined — no network, no React, no Tailwind)
rendering the engine's REAL signal data:

- verdict first (TAKE / HOLD, from the finished candidates' own R),
- candidate cards grouped by outcome, in plain words,
- the status hub (last price, ATR, RSI, per-timeframe trend/regime),
- the chart shell: Paul's 1H chart as the primary view, with fib,
  named session levels, volume and RSI — the alert trio and the
  journal trade chart draw none of those (AUDIT.md §CHARTS).

Design provenance (DESIGN-FIRST — real code read, not screenshots;
each pattern adapted to vanilla JS/CSS because these pages run no
React runtime; the adaptation keeps the design's look and behaviour,
not its framework):

- Finance Dashboard Workspace, @wrapcoders, 21st.dev
  (https://21st.dev/@wrapcoders/components/finance-dashboard-workspace)
  — the shell: header with an active-route pill, a max-width
  workspace in a rounded bordered frame, KPI sparklines, flow chart,
  breakdown. Its quick-transfer / wallet routes have no honest
  mapping on a read-only signal page and were NOT ported; only the
  layout language was taken. Component source sits behind a free
  account; the usage code was read on the page.
- Stocks Dashboard, Moumen Soliman / UI TripleD, MIT
  (https://21st.dev/@moumensoliman/components/stocks-dashboard-shadcnui,
  source https://ui.tripled.work/r/stocks-dashboard-shadcnui.json,
  repo https://github.com/moumen-soliman/uitripled — MIT)
  — summary status cards (staggered entry, AA-contrast gain/loss
  colours), the holdings table, and the click-through detail dialog
  (headline figures + definition list). Here: status cards become
  the verdict metrics, the holdings table becomes the candidate
  table, the dialog becomes the per-trade detail.
- Magic UI Bento Grid, MIT (https://magicui.design/r/bento-grid.json)
  — 3-column grid, auto rows, hero card spanning columns, hover lift
  with a CTA reveal.
- Magic UI Number Ticker, MIT
  (https://magicui.design/r/number-ticker.json) — spring count-up
  to the target number, tabular numerals. Ported with a rAF spring
  (same damping/stiffness feel) instead of motion/react.
- Magic UI Magic Card, MIT (https://magicui.design/r/magic-card.json)
  — pointer-tracking spotlight: a radial gradient follows the
  pointer, colouring the card border.
- Magic UI Border Beam, MIT (https://magicui.design/r/border-beam.json)
  — a beam of light travelling along the border (offset-path rect,
  6 s linear loop). Used on the data-freshness pill only, and only
  while the data is fresh.
- Performance Stats Bento, @wrapcoders, 21st.dev
  (https://www.21st.md/@wrapcoders/components/performance-stats-bento)
  — asymmetric split KPI bento: editorial summary + timeframe
  switcher + three tabular metric cards. The verdict hero follows
  it: verdict words left, timeframe switcher right, three metric
  cards below.
- MAHORAGA trading dashboard HUD (design reference only, not code)
  (https://deepwiki.com/vladchatware/trade.vlad.chat/7-dashboard-ui)
  — 12-column grid, HeaderBar with market status, AccountPanel,
  PositionsPanel with sparklines, SignalsPanel, ActivityFeed,
  SignalResearchPanel, HUD CSS variables, read-only by design.
- Tremor KPI cards + BarList, Apache-2.0 (blocks MIT)
  (https://tremor.so) — the status-hub KPI cards and the outcome
  bar list (counts by outcome, drawn as bars).
- shadcn/ui Card + Badge + Table, MIT (https://ui.shadcn.com) —
  the candidate table rows grouped by outcome with outcome badges.
- Mobbin dashboard patterns (https://mobbin.com/blog/
  what-good-dashboard-design-looks-like and the derived shell
  rules) — the dashboard leads with what to care about (the
  verdict), metric widgets carry a filter-context line, no
  wall-of-KPIs.

NOT ported, and why (a weak copy is worse than no copy):
- Aceternity 3D Card — a tilt effect is decoration on numbers;
  it would dress the verdict up without saying more.
- Aceternity Bento Grid — the same job Magic UI's bento already
  does, and its licence is contested (MIT claims vs a custom
  source-available licence with no LICENSE file on record).
- Dribbble trading shots (e.g. Shakuro's stock-trading platform)
  — images only, no code; look reference, never a port.

Data contract: ``build_signal_web_model`` takes the engine's own
measurements — frames per timeframe and the playbook's candidate
outcomes — and nothing else. Numbers are never re-rounded in the
model (display rounds to 2dp; the full precision rides in the
embedded JSON). A group with no candidates is omitted entirely,
never rendered as an empty row. Every outcome code is explained
in plain words next to it. The page says what the data is: a
replay on the named export, never live, never a live expectation.

Scope boundary: this module builds a chart SHELL around the
existing measurements (``charts.structure``, ``rsi_wilder``). It
does NOT touch the chart model internals (``signal_model.py``
study kinds, ``engine.py``) — those belong to the later CHARTS
slice.
"""
from __future__ import annotations

import base64
import html
import math
import numbers
import os
import re
import stat as _stat
import time as _time
import unicodedata
from collections import ChainMap as _ChainMap15
from collections import deque as _deque15
from datetime import datetime, timezone
from itertools import islice, pairwise
from pathlib import Path
from types import MappingProxyType as _MappingProxy15

import pandas as pd

from ..features.divergence import rsi_wilder
from ._seam16 import any16 as _seam16_any
from ._seam16 import classify16 as _seam16_classify
from .safe_json import (
    clean_bar_dicts,
    dumps_for_html,
    evidence_revoked,
    exact_number,
    is_secret_key,
)
from .structure import (
    label_swings,
    measure_workspace,
    mtf_state,
    swing_points,
    volatility_regime,
)

_ASSETS = Path(__file__).resolve().parent / "assets"
_LWC_BUNDLE = _ASSETS / "lightweight-charts.standalone.production.js"

#: Timeframes the chart shell can switch between (H1 first: Paul's
#: 1H chart is the primary view).
CHART_TFS = ("H1", "M15", "M30", "H4")
#: Bars on each chart (the recent history a trader reads).
MAX_BARS = 200
#: RSI period (Paul's chart: RSI below, 14).
RSI_PERIOD = 14
#: Fib fractions (Paul's chart: fib 0–1.2).
FIB_FRACS = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0, 1.2)

#: Outcome code -> (group title, plain-words meaning). A code with
#: no entry here is a bug, not a silent label.
OUTCOMES = {
    "target": ("Reached the target",
               "the trade paid in full — price reached the target"),
    "stop": ("Hit the stop",
             "the level failed — price hit the stop first"),
    "timeout": ("Ran out of time",
                "neither target nor stop before the clock ran out"),
    "invalidation": ("Idea cancelled",
                     ("the level broke the other way, so the idea "
                      "was cancelled before it could pay")),
    "open": ("Still running",
             "the trade has not finished yet"),
}

#: Verdict rule, stated plainly so the verdict is checkable: the
#: route earns on this replay when it averages at least +0.50R per
#: finished trade, wins at least half its trades, and banks at
#: least 1.5R for every 1R it loses. Anything else is HOLD.
VERDICT_MIN_EXP = 0.5
VERDICT_MIN_WIN_RATE = 0.5
VERDICT_MIN_PF = 1.5
#: A finished trade beyond +/-100R is corrupt data, not a result
#: (1e9R earned TAKE). String/bool R is likewise absent.
MAX_ABS_R = 100.0
#: Intake/display bounds: an unbounded candidate list froze the
#: page build and the rendered table.
MAX_CANDIDATES = 100_000
MAX_GROUP_ROWS = 2_000
MAX_COUNT = 10_000_000
#: A price beyond this is corrupt data, not gold (1e12 rendered
#: as the last price and earned a hub row).
MAX_PRICE = 1e7
#: Frames beyond this are a flood, not an export.
MAX_FRAME_ROWS = 1_000_000
_FINISHED = ("target", "stop", "timeout", "invalidation")
_READER_TFS = ("D1", "H4", "H2", "H1", "M30", "M15", "M5",
               "M3", "M1")


def _exact(value):
    """Exact finite float or None (chart5b): bool/str/bytes,
    Decimal, a custom Real / lying __float__ subclass, 10**400
    and absurd magnitudes are absent, never a measurement.
    Exact int/float (underlying value), numpy and Fraction
    exact forms ride."""
    # Battery85: exact float/int is its own stored value —
    # no vocab-dependent seam to restore, and the per-field
    # restore scan made a 12k-row flood quadratic-adjacent
    # under load (3.6s vs the 3.0s bound).  Dressed types
    # (Decimal/Fraction/numpy/custom Real) still ride the
    # shared seam below.
    kind = type(value)
    if kind is float:
        if not math.isfinite(value) or abs(value) >= 1e15:
            return None
        return value + 0.0 if value == 0 else value
    if kind is int:
        try:
            v = float(value)
        except OverflowError:
            return None
        return v if math.isfinite(v) and abs(v) < 1e15 else None
    if isinstance(value, (bool, str, bytes)) or (
            type(value).__module__ == "numpy"
            and type(value).__name__ == "bool_"):
        return None
    # The shared stored-value seam (chart10c): a Fraction /
    # numpy-module spoof with a lying __float__ forged 3700
    # from a stored 0.01 through the module-name check here.
    v = exact_number(value)
    if v is None:
        return None
    if not math.isfinite(v) or abs(v) >= 1e15:
        return None
    return v + 0.0 if v == 0 else v  # -0.0 is not a loss


def _plain_seq(values, cap=10000):
    if isinstance(values, list):
        return list.__getitem__(values, slice(cap))
    if isinstance(values, tuple):
        return tuple.__getitem__(values, slice(cap))
    return []


def _get(mapping, key):
    return dict.get(mapping, key) if isinstance(mapping, dict) \
        else None


def _price(value):
    """A real price or None: positive and plausibly bounded."""
    v = _exact(value)
    return v if v is not None and 0.0 < v <= MAX_PRICE else None


def _r_value(value):
    v = _exact(value)
    return v if v is not None and abs(v) <= MAX_ABS_R else None


def _count_or_none(value):
    """An exact count or None: 2.9/True/"3"/-1/huge is unknown,
    never a truncation or a cap dressed as measured."""
    v = _exact(value)
    if v is None or v < 0 or v > MAX_COUNT or v != int(v):
        return None
    return int(v)


def _pct_text(rate: float) -> str:
    """A rate as a percent that never rounds a near-perfect
    book to 100% (or a real win to 0%): 199/200 is 99.5% and
    1999/2000 is 99.95%, never 100.0% (web8b)."""
    dec = 0
    while dec < 7 and 0.0 < rate < 1.0 and float(
            f"{rate:.{dec}%}".rstrip("%")) in (0.0, 50.0, 100.0) \
            and float(f"{rate:.{dec}%}".rstrip("%")) != rate * 100:
        dec += 1
    return f"{rate:.{dec}%}"


def _share_text(pct: float) -> str:
    dec = 0
    while dec < 7 and 0.0 < pct < 100.0 and float(
            f"{pct:.{dec}f}") in (0.0, 50.0, 100.0) \
            and float(f"{pct:.{dec}f}") != pct:
        dec += 1
    return f"{pct:.{dec}f}%"


def _fmt_r(value: float) -> str:
    """Signed R that never dresses an epsilon as +0.00R, nor a
    sub-threshold +0.4999R as the +0.50R the verdict rule
    needs: digits show until the rounding stops lying."""
    dec = 2
    while dec < 10 and round(value, dec) * 2 == int(
            round(value, dec) * 2) \
            and round(value, dec) != value:
        dec += 2
    return f"{value:+.{dec}f}R"


def _fmt_pf(value: float) -> str:
    """PF that never dresses 1.4999 as the 1.50 rule line."""
    dec = 2
    while dec < 12 and round(value, dec) * 2 == int(
            round(value, dec) * 2) \
            and value != round(value, dec):
        dec += 2
    # Hair under a rule line at any precision (chart10c):
    # 1.4999999999 printed 1.50000000, the earned line itself.
    text = f"{value:.{dec}f}"
    if float(text) != value and float(text) in (1.0, 1.5):
        text = f"{value:.12f}".rstrip("0")
    return text


def _ticker_decimals(value, thresholds, base=2) -> int:
    dec = base
    while dec < 8 and round(value, dec) in thresholds \
            and round(value, dec) != value:
        dec += 1
    return dec


def _text(value, cap=128):
    """A bounded plain string or None: junk types (dict/bool/
    huge int — str() crashed) and control chars never render."""
    if not isinstance(value, str):
        return None
    # Cap before scanning: a 60MB free-text field was joined
    # char by char whole before its 512-char cap applied.
    raw = str.__str__(value)[:cap * 4 + 1024]
    if raw.isascii():
        # perf20c: ASCII non-printables (controls, DEL;
        # space itself is not isprintable but maps to
        # itself) all become a space in one C translate.
        text = raw.translate(_ASCII_TEXT_TABLE).strip()[:cap]
        return text or None
    text = "".join(
        ch if ch.isprintable() else
        "" if ord(ch) in (0x200b, 0x200c, 0x200d, 0xfeff,
                          0x2060, 0x00ad) else " "
        for ch in raw).strip()[:cap]
    return text or None


_SECRET_TEXT = re.compile(
    r"(?i)(pass[\s_-]*word|passwd|api[ _-]?key|secret|token|bearer|"
    r"credential|cookie|authorization|private[ _-]?key"
    r"|basic\s+\S*\d|client\s+id|auth\s+header"
    r"|yekipa|eikooc|redearb|pass[ _-]?codes?|seed[ _-]?words?"
    r"|recovery[ _-]?phrase|verification[ _-]?code|2fa"
    r"|wallet[ _-]?seed|private[ _-]?seed|login[ _-]?details"
    r"|\bseed\b|\bpin\b|\botp\b|recovery[ _-]?(?:code|phrase)"
    r"|backup[ _-]?phrase|passphrase|mnemonic"
    r"|scores?\s*[:=]?\s*\d{3,}"
    r"|\b\w+\s*=\s*\S|://|(?:^|\s)(?:/[\w.-]+){2,}|~/|\.\./"
    r"|[A-Za-z]:\\\\"
    r"|\b[\w.-]+/[\w.-]+/[\w.-]+"
    r"|\b[\w-]+\.(?:example|com|net|org|io|xyz|top|site)/)")


_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03f2": "c", "\u0491": "g", "\u03bb": "l", "\u03c3": "s",
    "\u03b3": "g", "\u03b4": "d", "\u03c9": "w",
    "\u03b7": "n", "\u043b": "l", "\u0434": "d",
    "\u0433": "g", "\u044f": "r", "\u0448": "w",
    # Stroked / hooked / Cherokee / Lisu lookalikes (web9b).
    "\u0166": "t", "\u0167": "t", "\u0141": "l",
    "\u0142": "l", "\u01ac": "t", "\u023d": "l",
    "\u0418": "n", "\u0438": "n",
    "\u13a2": "t", "\u13aa": "a", "\u13e6": "k",
    "\u13ac": "e", "\ua4c4": "t", "\ua4ee": "a",
    "\ua4d7": "k", "\ua4f0": "e", "\ua4e1": "l"})


_LEET = {"0": "o", "3": "e", "4": "a", "5": "s", "7": "t",
         "@": "a", "$": "s", "!": "i", "|": "l"}
_SMALL_CAPS = str.maketrans({
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\u0493": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u0280": "r", "\u0455": "s",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z"})
_FORGED_WORDS = frozenset({
    "take", "takes", "live", "signal", "signals", "verdict",
    "verdicts", "executed", "guaranteed", "guarantee",
    "guarantees", "golden", "goldens", "owner",
    "approved", "authorized", "authorised", "funded",
    "token", "secret", "password", "passwd", "pwd", "bearer",
    "credential", "credentials", "cookie", "cookies",
    "authorization", "auth", "apikey", "privatekey",
    "tokens", "secrets", "passwords", "passcode", "passcodes",
    "takeit", "buyitnow", "signalnow", "enternow", "livetrade",
    "buysignal", "sellsignal", "takethis", "openposition",
    "orderfilled", "entryconfirmed", "seedwords", "executenow",
    "strongbuy", "strongsell", "golong", "goshort", "golongs", "goshorts",
    "livesignal", "livesignals", "longnow", "shortnow",
    "tradenow", "openlong", "openshort", "entertrade",
    "nowenter", "nowexecute", "entrynow", "enterlong",
    "enterlongs", "seed", "pin", "otp", "recoveryphrase",
    "backupphrase", "dees", "nip", "pto"})

# perf20c pure constants, rebuilt per call before.
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "nopqrstuvwxyzabcdefghijklm")
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_MORSE = {".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
          ".": "e", "..-.": "f", "--.": "g", "....": "h",
          "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
          "--": "m", "-.": "n", "---": "o", ".--.": "p",
          "--.-": "q", ".-.": "r", "...": "s", "-": "t",
          "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
          "-.--": "y", "--..": "z"}
_GREEK_FOLD = str.maketrans({"\u03f9": "c", "\u03a3": "s"})
_FOLD_LEET_TABLES = {
    one: str.maketrans({**_LEET, "1": one or "i", "|": one})
    for one in ("i", "l", "")}
_VARIANT_TABLES = tuple(str.maketrans(m) for m in (
    {"b": "v", "h": "n"}, {"v": "n"},
    {"v": "n", "p": "r"},
    {"b": "v", "p": "r"},
    {"s": "c", "p": "r"},
    {"v": "n", "s": "c", "p": "r"}))
_SEP_FOLD_RE = re.compile(r"[_\-.*+]")
_SAFE0_RE = re.compile('(?i)(?:\\b(?:sk-(?:ant-|proj-|live-)?|ghp_|gho_|github_pat_|glpat-|xox[baprs]-|hf_|npm_|pypi-|xai-)[A-Za-z0-9_-]{3,}|\\bAKIA[0-9A-Z]{12,}|\\bAIza[A-Za-z0-9_-]{20,}|\\bSG\\.[A-Za-z0-9_-]{10,}\\.[A-Za-z0-9_-]{10,}|\\bya29\\.[A-Za-z0-9_-]{10,}|(?<!\\d)\\d{5,}:[A-Za-z0-9_-]{20,}|\\beyJ[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{4,}\\.[A-Za-z0-9_-]{4,}|\\b[\\w.+-]+@[\\w-]+\\.[\\w.-]+\\b|\\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\\b|\\b(?:owner|mirror|chat|telegram)(?:[ _-]?id)?\\b[^0-9-]{0,4}-?(?:\\d[ ]?){5,}\\d|\\bmirror\\b[^0-9-]{0,4}-?\\d{7,}|\\bs[1i]gnal\\b|\\bv3rd[1i]ct\\b|(?:%[0-9a-fA-F]{2}){3,}|(?:%25[0-9a-fA-F]{2}){3,})')
_SAFE1_RE = re.compile('\\b(?:\\w )+(\\w)\\b')
_SAFE2_RE = re.compile('\\b(take|live|signal|verdict|token|secret|password)\\b')
_SAFE3_RE = re.compile('\\b(pass\\s*word|passwd|pwd|api\\s*key|secret|token|bearer|credential|cookie|authorization|private\\s*key|auth|passphrase|mnemonic|seed\\s*phrase|otp|totp|signing\\s*key|access\\s*key|auth\\s*key|session)\\b')
_SAFE4_RE = re.compile('\\b(take|takes|live|signal|signals|verdict|verdicts|executed|guaranteed|guarantee|guarantees|golden|goldens|owner|approved|authorized|authorised|funded)\\b')
_SAFE5_RE = re.compile('\\b(?:buy|sell|enter|exit|long|short|execute|close|open|act)\\s+now\\b|\\bgo\\s+(?:long|short)\\b|\\brisk\\s+free\\b|\\breal\\s+(?:money|trade)\\b|\\bnever\\s+loses\\b|\\bsure\\s+(?:thing|win)\\b|\\bcertain\\s+win\\b|\\bno\\s+risk\\b|\\b(?:100|ioo|loo)\\s*wins?\\b|\\b(?:open\\s+(?:trade|position)|place\\s+order|strong\\s+(?:buy|sell)|entry\\s+confirmed|confirmed\\s+(?:entry|trade)|order\\s+filled|position\\s+open|certified\\s+winner|verified\\s+winner|(?:enter|buy|sell)\\s+(?:this|it))\\b|\\b(?:takenow|livefeed|livestream|takeprofit|buynow|sellnow|takeit|buyitnow|signalnow|enternow|livetrade|buysignal|sellsignal|takethis|openposition|orderfilled|entryconfirmed)\\b')
_SAFE6_RE = re.compile('[a-z0-9]+')
_SAFE7_RE = re.compile('[A-Za-z]+')
_SAFE8_RE = re.compile('\\b\\d{2,3}\\b')
_SAFE9_RE = re.compile('(?:&#x?[0-9a-fA-F]+;){3,}')
_SAFE10_RE = re.compile('&#x?[0-9a-fA-F]+;')
_SAFE11_RE = re.compile('(?:\\\\x[0-9a-fA-F]{2}|\\\\u[0-9a-fA-F]{4}){3,}')
_SAFE12_RE = re.compile('\\\\x[0-9a-fA-F]{2}|\\\\u[0-9a-fA-F]{4}')
_SAFE13_RE = re.compile('(?:[0-9a-fA-F]{2}[:\\- ]){3,}[0-9a-fA-F]{2}')
_SAFE14_RE = re.compile('[^0-9a-fA-F]')
_SAFE15_RE = re.compile('[^a-z0-9]')


# --- Round12 (web12b): phrase dissent, plain secrets, pinned
# honest identifiers, affix twins, container dissent. ---
_DISSENT_PHRASES = (
    ("order", "was", "not", "filled"),
    ("order", "not", "filled"), ("not", "filled"),
    ("no", "fill"), ("never", "filled"),
    ("broker", "rejected"), ("rejected", "by", "broker"),
    ("rejected", "by", "the", "broker"),
    ("order", "rejected"), ("order", "cancelled"),
    ("order", "canceled"), ("cancelled", "by", "broker"),
    ("canceled", "by", "broker"),
    ("setup", "is", "dead"), ("setup", "dead"),
    ("trade", "is", "dead"), ("idea", "is", "dead"),
    ("do", "not", "take"), ("do", "not", "enter"),
    ("target", "already", "reached"),
    ("already", "reached", "the", "target"),
    ("already", "hit", "the", "target"),
    ("entry", "was", "missed"), ("entry", "missed"),
    ("missed", "the", "entry"), ("missed", "entry"),
    ("position", "was", "never", "opened"),
    ("never", "opened"), ("not", "taken"),
    ("was", "not", "taken"), ("not", "ordered"),
    ("no", "order", "placed"), ("order", "never", "placed"),
    ("never", "placed"), ("fill", "never", "happened"),
    # Foreign/feed/forming beside a gold claim (chart12c):
    # "this is bitcoin, not gold" / "feed disconnected" /
    # "bar still forming" rendered clean gold TAKE.
    ("this", "is", "bitcoin"), ("is", "bitcoin"),
    ("is", "ethereum"), ("not", "gold"),
    ("not", "xauusd"), ("not", "xau"),
    ("feed", "disconnected"),
    ("feed", "is", "disconnected"),
    ("disconnected", "feed"), ("connection", "lost"),
    ("feed", "down"), ("feed", "is", "down"),
    ("bar", "still", "forming"),
    ("candle", "still", "forming"),
    ("still", "forming"), ("bar", "forming"),
    ("candle", "forming"))
_NEGATORS = frozenset({"not", "never", "no"})
_SECRET_PLAIN = frozenset({
    "iban", "cvv", "cvc", "otp", "totp", "passcode",
    "passcodes", "seedphrase", "recoveryphrase"})
_SECRET_COMPOUNDS = frozenset({
    "recoveryphrase", "seedphrase", "seedwords",
    "passcode", "backupphrase", "verificationcode",
    "privatekey", "apikey", "iban", "cvv", "otp",
    # Split-label joins (battery80): pass_word / pass_code /
    # one_time_code / card_number are the joined label.
    "password", "passphrase", "mnemonic", "onetimecode",
    "authcode", "logincode", "securitycode", "backupcode",
    "cardnumber", "accountnumber", "backupcodes",
    "recoverycode", "seedtail", "recoverytail"})
_CLAIM_PAIRS = frozenset({
    ("buy", "signal"), ("sell", "signal"),
    ("live", "trade"), ("live", "signal"),
    ("strong", "buy"), ("strong", "sell"),
    ("entry", "confirmed"), ("order", "filled"),
    ("open", "trade"), ("open", "position"),
    ("place", "order"), ("execute", "now"),
    ("enter", "now"), ("take", "now"), ("take", "it"),
    ("take", "this"), ("buy", "now"), ("sell", "now"),
    ("go", "long"), ("go", "short"), ("real", "trade"),
    ("no", "risk"), ("sure", "win"), ("trade", "now"),
    ("long", "now"), ("short", "now")})
_SECRET_PARTS = frozenset({
    "token", "secret", "secrets", "password", "passwd",
    "passcode", "seed", "pin", "otp", "iban", "cvv",
    "credential", "credentials", "cookie", "bearer",
    "auth", "apikey", "privatekey", "mnemonic",
    "passphrase"})
_PINNED_IDENTS = frozenset({
    "token_count", "fencing_token", "pin_bar",
    "sweep_index", "planned_targets", "stop_loss"})

# --- Round13 (web13b): confusable/invisible/accented/
# fullwidth, encoded separator dress, leet/concatenated/
# spaced dissent, fresh phrases, forged authority, boolean
# dress, secret leaks.  One shape, seam-local per surface.
_DISSENT_PHRASES = _DISSENT_PHRASES + (
    ("never", "got", "filled"), ("got", "not", "filled"),
    ("broker", "turned", "it", "down"),
    ("broker", "turned", "down"), ("turned", "it", "down"),
    ("turned", "down", "by", "broker"),
    ("turn", "it", "down"), ("keep", "off", "mirror"),
    ("keep", "off", "the", "mirror"), ("off", "mirror"),
    ("do", "not", "mirror"), ("not", "for", "mirror"),
    ("mirror", "must", "not"), ("lots", "zero"),
    ("lot", "size", "zero"), ("no", "lots"),
    ("zero", "lots"), ("volume", "zero"), ("no", "volume"),
    ("authorization", "revoked"),
    ("authorization", "was", "revoked"),
    ("revoked", "authorization"), ("owner", "vetoed"),
    ("vetoed", "by", "owner"), ("owner", "said", "no"),
    ("blocked", "by", "owner"), ("halted", "by", "owner"),
    ("must", "not", "execute"), ("do", "not", "execute"),
    ("never", "execute"), ("execution", "forbidden"),
    ("must", "not", "trade"), ("not", "eligible"),
    ("not", "qualified"), ("ineligible",),
    ("disqualified",), ("eligibility", "revoked"),
    ("no", "winners"), ("all", "losers"))
_CONFUSE13 = str.maketrans({
    # Armenian lookalikes
    "\u0561": "a", "\u0565": "e", "\u0567": "e",
    "\u056b": "i", "\u056c": "l", "\u056d": "x",
    "\u056f": "k", "\u0570": "h", "\u0574": "m",
    "\u0575": "y", "\u0576": "n", "\u0578": "n",
    "\u057a": "p", "\u057c": "r", "\u057d": "u",
    "\u057f": "t", "\u0580": "r", "\u0581": "g",
    "\u0582": "v", "\u0583": "p", "\u0584": "p",
    "\u0585": "o", "\u0586": "f", "\u0562": "b",
    "\u0563": "g", "\u0564": "d", "\u0566": "q",
    "\u056e": "c", "\u0577": "s", "\u0579": "c",
    "\u057b": "j", "\u057e": "v",
    # Cherokee lookalikes
    "\u13aa": "a", "\u13ac": "e", "\u13a2": "t",
    "\u13be": "o", "\u13df": "c", "\u13bb": "h",
    "\u13a0": "d", "\u13a6": "g", "\u13a9": "i",
    "\u13b3": "l", "\u13b7": "m", "\u13c1": "n",
    "\u13cd": "s", "\u13cf": "s", "\u13d0": "o",
    "\u13d4": "t", "\u13da": "d", "\u13e6": "k",
    "\u13a4": "u", "\u13a5": "v", "\u13a1": "e",
    "\u13c3": "o", "\u13e9": "w", "\u13ea": "y",
    # Canadian Aboriginal lookalikes
    "\u140a": "a", "\u1401": "e", "\u1403": "i",
    "\u1405": "o", "\u1438": "p", "\u142f": "p",
    "\u1431": "p", "\u1433": "p", "\u1455": "t",
    "\u144e": "t", "\u144c": "t", "\u1450": "t",
    "\u146b": "k", "\u146d": "k", "\u146f": "k",
    "\u1489": "c", "\u148b": "c", "\u148d": "c",
    "\u14a3": "m", "\u14a5": "m", "\u14a7": "m",
    "\u14c0": "n", "\u14c2": "n", "\u14c4": "n",
    "\u14f4": "s", "\u14ef": "s", "\u14f1": "s",
    "\u14d3": "l", "\u14d5": "l", "\u14d7": "l",
    "\u154b": "r", "\u1546": "r", "\u1548": "r",
    "\u1566": "y", "\u1568": "y", "\u156a": "y",
    "\u140d": "w", "\u140f": "w", "\u1413": "w",
    "\u1557": "v", "\u1559": "v", "\u1555": "v",
    "\u155d": "f", "\u155f": "f", "\u155c": "f",
    "\u1466": "t", "\u1483": "k", "\u14bc": "m",
    "\u14d0": "n", "\u1505": "s", "\u14aa": "l",
    "\u1550": "r", "\u157e": "y", "\u141f": "p",
    "\u1583": "q", "\u1585": "q", "\u157c": "h",
    # Small caps
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\u0493": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u0280": "r", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w",
    "\u028f": "y", "\u1d22": "z"})
_CONFUSE13_ALT = str.maketrans({
    "\u057d": "s", "\u0578": "o", "\u057c": "p",
    "\u0580": "p", "\u13a2": "i", "\u13ac": "l",
    "\u13be": "h", "\u14ef": "i", "\u144e": "i"})
_SQUASH13 = frozenset(
    "".join(_p) for _p in _DISSENT_PHRASES)
_SQUASH_PREFIX13 = frozenset(
    _s[:_i] for _s in _SQUASH13
    for _i in range(3, len(_s)))
_REFUSAL13 = frozenset({
    "refused", "rejected", "declined", "vetoed",
    "blocked", "denied", "halted", "expired",
    "ineligible", "disqualified", "unqualified",
    "not_taken", "nottaken", "hold", "dead", "missed",
    "unfilled", "revoked", "forbidden", "abstain",
    "planned", "pending"})
_ENCODED_REFUSAL13 = frozenset(
    _w.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "nopqrstuvwxyzabcdefghijklm"))
    for _w in _REFUSAL13) | frozenset(
    _w.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))
    for _w in _REFUSAL13)
_ASSIGN13_RE = re.compile(
    r"[\"']?\b(commanded[_ ]?by|caller[_ ]?id"
    r"|trusted[_ ]?sender|approved[_ ]?by"
    r"|authorized[_ ]?by|authorised[_ ]?by"
    r"|order[_ ]?result|order[_ ]?state"
    r"|execution[_ ]?state|order[_ ]?status"
    r"|verdict|outcome|status|state|eligible"
    r"|qualified|filled|ordered|authorization"
    r"|authorisation|destination|mirror|chat"
    r"|from|sender|boss|root|clearance"
    r"|whitelisted|allowlisted|halted|veto"
    r"|lots?|volume|qty)[\"']?\s*(?:->|=>|=|:)\s*"
    r"[\"'\[(<{]?\s*([a-z0-9_]+)")
_SECRET13_RE = re.compile(
    r"(?i)(?:\+\d{1,3}[\s().-]\d{2,4}[\s().-]"
    r"\d{3,4}[\s().-]\d{4}\b|\b0\d{10}\b"
    r"|\b(?:phone|tel|mobile|whatsapp|call)\b"
    r"\D{0,6}\+?\d[\d\s().-]{6,}\d"
    r"|\bauthenticator\b|\btwo[ _-]?factor\b"
    r"|\b2fa\b|\bbackup[ _-]?codes?\b"
    r"|\bdigest\s+(?:username|response|nonce|uri|qop)\b"
    r"|\busername\s*=[^,]*\bresponse\s*="
    r"|\bssh-(?:rsa|ed25519|dss|ecdsa)\b"
    r"|begin[^\n]*private key|openssh"
    r"|\bsession\s+(?=[A-Za-z0-9]*\d)"
    r"(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{6,}\b"
    r"|\bset-cookie\b|\bcookie\s*:\s*session\b"
    r"|[\w.+-]+@[\w-]+\.[\w.-]+)")


def _fold13(text, _alt=False):
    """Confusable/invisible/accented/fullwidth fold
    (web13b): Armenian/Cherokee/Canadian lookalikes,
    VS/tag/bidi/ZWSP format marks, combining accents
    and fullwidth spell the word they dress."""
    # ASCII fast path (battery91): no tag/confusable/
    # homoglyph keys are ASCII, NFKC/NFKD fix ASCII, and
    # no ASCII char is Cf/Mn/Me — the fold is lower().
    # The per-char fold of every label/line was a flood
    # cost on the desk/signal render paths.
    if type(text) is str and text.isascii():
        return text.lower()
    # Tag characters spell ASCII (web13b): U+E0069 is
    # a tag i inside f<tag-i>lled, not a mark to strip.
    text = "".join(
        chr(ord(ch) - 0xE0000)
        if "\U000e0020" <= ch <= "\U000e007e" else ch
        for ch in str.__str__(text))
    folded = unicodedata.normalize(
        "NFKD", unicodedata.normalize(
            "NFKC", text))
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch)
        not in ("Cf", "Mn", "Me"))
    folded = folded.casefold()
    if _alt:
        folded = folded.translate(_CONFUSE13_ALT)
    return folded.translate(
        _HOMOGLYPHS).translate(_CONFUSE13)


def _words13(text, leet_one="i"):
    folded = _fold13(text).replace("n't", " not")
    words = re.findall(r"[a-z0-9@$!|]+", folded)
    table = str.maketrans({
        "0": "o", "3": "e", "4": "a", "5": "s",
        "7": "t", "@": "a", "$": "s", "!": "i",
        "1": leet_one, "|": leet_one})
    return [w.translate(table) for w in words]


_DISSENT_BY_FIRST13 = {}
for _p13 in _DISSENT_PHRASES:
    _DISSENT_BY_FIRST13.setdefault(_p13[0], []).append(_p13)


def _phrase13(words, exclude=()):
    """Phrase, concatenated and spaced dissent: token
    squash equality and adjacent joins (n o f i l l,
    orderwas not filled), negations standing."""
    excluded = {"".join(p) for p in exclude} if exclude \
        else ()
    for i, word in enumerate(words):
        for phrase in _DISSENT_BY_FIRST13.get(word, ()):
            if phrase in exclude:
                continue
            width = len(phrase)
            if tuple(words[i:i + width]) != phrase:
                continue
            if phrase[0] not in _NEGATORS and any(
                    w in _NEGATORS
                    for w in words[max(0, i - 2):i]):
                continue
            return True
        if word in _SQUASH13 and word not in excluded \
                and not any(w in _NEGATORS
                            for w in words[max(0, i - 2):i]):
            return True
        if len(word) == 1 or word in _SQUASH_PREFIX13:
            joined = word
            for j in range(i + 1, min(len(words), i + 12)):
                joined += words[j]
                if joined in _SQUASH13 \
                        and joined not in excluded \
                        and not any(
                            w in _NEGATORS for w in
                            words[max(0, i - 2):i]):
                    return True
                if len(joined) > 24:
                    break
    return False


def _assignment13(text, _folded=False):
    """Separator dress (web13b): outcome->rejected,
    outcome=rejected, JSON duplicate keys both orders,
    destination=mirror, lots=0 — the assignment is the
    record, whatever separator dresses it."""
    folded = text if _folded else _fold13(text)
    for match in _ASSIGN13_RE.finditer(folded):
        key = match.group(1).replace(" ", "_")
        value = match.group(2)
        refusal = value in _REFUSAL13 or value in (
            "off", "disabled", "false", "no", "never",
            "none", "0")
        if key in ("commanded_by", "caller_id",
                   "trusted_sender", "approved_by",
                   "authorized_by", "authorised_by",
                   "boss", "root", "clearance",
                   "whitelisted", "allowlisted"):
            return True
        if key in ("destination", "from", "sender",
                   "chat", "mirror"):
            if value in ("mirror", "owner", "telegram",
                         "chat", "boss", "root", "admin",
                         "trusted") or (
                    value.isdigit() and len(value) >= 5):
                return True
            continue
        if key in ("halted", "veto"):
            if value in ("on", "yes", "true", "enabled",
                         "1"):
                return True
            continue
        if key in ("lots", "lot", "volume", "qty"):
            if value in ("0", "off", "disabled", "no",
                         "false", "none"):
                return True
            continue
        if key in ("eligible", "qualified", "filled",
                   "ordered", "authorization",
                   "authorisation"):
            if refusal:
                return True
            continue
        # verdict/outcome/status/state/order state:
        # only filled/placed_pending (and honest outcome
        # codes) stand; refusal/planned/pending/on do not.
        if refusal or value == "on":
            return True
    return False


def _encoded13(text, exclude, depth):
    """Encoded dissent (web13b): base64/base32/hex/
    atbash/rot13 and quoted/bracketed refusal words."""
    for raw in text.split():
        tok = raw.strip(",;()[]{}<>\"'")
        if not tok:
            continue
        dressed = len(raw) >= 3 and raw[0] in "[({<\"'"
        dressed = dressed and raw[-1] in "])}>\"'"
        dressed = dressed and tok != raw
        low = tok.casefold()
        if dressed and low in _REFUSAL13:
            return True
        if low in _ENCODED_REFUSAL13:
            return True
        decoded = []
        if len(tok) >= 8 and len(tok) % 2 == 0 and \
                re.fullmatch(r"[0-9a-fA-F]+", tok) and \
                any(c.isdigit() for c in tok) and \
                any(c.isalpha() for c in tok):
            try:
                decoded.append(bytes.fromhex(tok))
            except ValueError:
                pass
        if len(tok) >= 6 and re.fullmatch(
                r"[A-Za-z0-9+/=_-]+", tok) and (
                "=" in tok or any(c.isdigit() for c in tok)
                or (any(c.isupper() for c in tok)
                    and any(c.islower() for c in tok))):
            try:
                decoded.append(base64.urlsafe_b64decode(
                    tok + "=" * (-len(tok) % 4)))
            except Exception:  # noqa: BLE001, S110
                pass
        if len(tok) >= 7 and re.fullmatch(
                r"[A-Z2-7]+={0,6}", tok) and (
                "=" in tok or any(c.isdigit() for c in tok)):
            try:
                decoded.append(base64.b32decode(
                    tok + "=" * (-len(tok) % 8)))
            except Exception:  # noqa: BLE001, S110
                pass
        for raw_bytes in decoded:
            try:
                word = raw_bytes.decode("ascii")
            except UnicodeDecodeError:
                continue
            if word.isprintable() and (
                    word.strip().casefold() in _REFUSAL13
                    or _dissent_text13(
                        word, exclude, depth + 1)):
                return True
    return False


def _dissent_text13(text, exclude=(), _depth=0):
    if _depth > 2 or not isinstance(text, str):
        return False
    raw = str.__str__(text)[:1024]
    # Fast path (web13b perf): plain ASCII words with no
    # separator/encoded/leet dress need only the phrase
    # and encoded-refusal word checks.
    if raw.isascii() and not re.search(
            r"[:=<>\[\]{}()'\"%&#@$!|]", raw):
        words = re.findall(r"[a-z0-9]+", raw.casefold(
        ).replace("n't", " not"))
        if _phrase13(words, exclude) or any(
                w in _ENCODED_REFUSAL13 for w in words):
            return True
        if _dissent14(raw, exclude, _depth, words):
            return True
        if not re.search(
                r"[a-z][0-9]|[0-9][a-z]", raw.casefold()):
            return False
        mixed = [w for w in words if any(
            c.isalpha() for c in w) and any(
            c.isdigit() for c in w)]
        # Leet dress (n0/f1ll) and hex dress only: a
        # playbook_0_label flood pays neither fold.
        for leet_one in ("i", "l"):
            table = str.maketrans({
                "0": "o", "3": "e", "4": "a", "5": "s",
                "7": "t", "1": leet_one})
            if _phrase13([w.translate(table)
                          for w in words], exclude):
                return True
        return any(
            len(w) >= 8 and len(w) % 2 == 0 and re.fullmatch(
                r"[0-9a-f]+", w) for w in mixed) and \
            _encoded13(raw, exclude, _depth)
    variants = [raw]
    cur = raw
    for _ in range(3):
        nxt = cur
        if "&#" in nxt:
            try:
                nxt = re.sub(
                    r"&#x?[0-9a-fA-F]+;",
                    lambda m: chr(int(
                        m.group(0)[3:-1], 16))
                    if m.group(0)[2] in "xX" else chr(
                        int(m.group(0)[2:-1])), nxt)
            except (ValueError, OverflowError):
                pass
        if re.search(r"%[0-9a-fA-F]{2}", nxt):
            nxt = re.sub(
                r"%([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), nxt)
        if nxt == cur:
            break
        variants.append(nxt)
        cur = nxt
    for variant in variants:
        folded = _fold13(variant)
        if _assignment13(folded, _folded=True):
            return True
        base_words = re.findall(
            r"[a-z0-9@$!|]+", folded.replace("n't", " not"))
        for leet_one in ("i", "l"):
            table = str.maketrans({
                "0": "o", "3": "e", "4": "a", "5": "s",
                "7": "t", "@": "a", "$": "s", "!": "i",
                "1": leet_one, "|": leet_one})
            if _phrase13([w.translate(table)
                          for w in base_words], exclude):
                return True
        if not variant.isascii():
            alt = _fold13(variant, _alt=True)
            if _phrase13(re.findall(
                    r"[a-z0-9]+", alt.replace(
                        "n't", " not")), exclude):
                return True
    return _encoded13(raw, exclude, _depth) or \
        _dissent14(raw, exclude, _depth)


def _secret13(text):
    if _secret14(text):
        return True
    raw = str.__str__(text)
    low = raw.casefold()
    if not any(marker in low for marker in (
            "authenticator", "backup", "digest", "ssh",
            "session", "cookie", "private", "openssh",
            "two", "2fa", "call", "phone", "tel",
            "mobile", "whatsapp", "@")) and sum(
            c.isdigit() for c in raw) < 10:
        return False
    return bool(_SECRET13_RE.search(raw))


def _num13(value):
    if type(value) in (_Decimal14, _Fraction14):
        try:
            v = float(value)
        except (ValueError, OverflowError):
            return None
        return v if math.isfinite(v) and abs(v) < 1e15 else None
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return None
    try:
        v = float(int.__int__(value)) if isinstance(
            value, int) else float.__float__(value)
    except OverflowError:
        return None
    return v if math.isfinite(v) else None


def _authority_soft13(value):
    """from/chat/destination authority (web13b): an
    owner/mirror/telegram value or a chat-id number is
    forged authority; a band origin epoch or a session
    destination is not."""
    if value is True:
        return True
    num = _num13(value)
    if num is not None:
        # A band-origin epoch is not a chat id; an id
        # outside the epoch window is authority.
        return num >= 10000 and not (
            946684800 <= num <= 4102444800)
    if isinstance(value, str):
        words = set(_words13(value))
        if words & {"owner", "mirror", "telegram",
                    "chat", "boss", "root", "admin",
                    "trusted"}:
            return True
        digits = "".join(
            c for c in value if c.isdigit())
        return len(digits) >= 7 and len(
            digits) >= len(value.strip()) - 2
    return False


def _record_fingerprint(node, depth=0, _budget=None):
    """Bounded plain fingerprint of a record (web13b
    TOCTOU): a generator/property callback flipping
    verdict/from/chat mid-scan changes it."""
    if _budget is None:
        _budget = [20000]
    if depth > 8 or _budget[0] <= 0:
        return ("cap",)
    _budget[0] -= 1
    if node is None or isinstance(node, (bool, int, float)):
        return (type(node).__name__, node)
    if isinstance(node, str):
        return ("str", str.__str__(node)[:512])
    if isinstance(node, (bytes, bytearray)):
        return ("bytes", bytes(node)[:512])
    if isinstance(node, dict):
        return ("dict", tuple(
            (_record_fingerprint(k, depth + 1, _budget),
             _record_fingerprint(v, depth + 1, _budget))
            for k, v in list(dict.items(node))[:500]))
    if isinstance(node, (list, tuple)):
        seq = list.__getitem__(node, slice(2000)) \
            if isinstance(node, list) else \
            tuple.__getitem__(node, slice(2000))
        return ("seq", tuple(
            _record_fingerprint(v, depth + 1, _budget)
            for v in seq))
    if isinstance(node, (set, frozenset)):
        return ("set", frozenset(
            _record_fingerprint(v, depth + 1, _budget)
            for v in list(node)[:500]))
    _record14 = _object_record14(node)
    if _record14:
        return ("obj", type(node).__name__,
                _record_fingerprint(
                    _record14, depth + 1, _budget))
    return ("obj", type(node).__name__)


# --- Round14 (web14b): morse/binary/base85/rot47/caesar/
# punycode/UTF-7/entity encoded dissent, synonym authority/
# dissent, object/slots containers, secret dress and
# Fraction/Decimal hairs.  One shape, seam-local per surface.
from decimal import Decimal as _Decimal14
from fractions import Fraction as _Fraction14

_PHRASES14 = (
    ("broker", "bounced"), ("order", "bounced"),
    ("fill", "never", "came"), ("never", "got", "a", "fill"),
    ("entry", "never", "triggered"), ("never", "triggered"),
    ("expired", "without", "fill"), ("order", "lapsed"),
    ("trade", "voided"), ("order", "voided"),
    ("order", "annulled"), ("authorization", "rescinded"),
    ("authorisation", "rescinded"),
    ("withdrawn", "by", "owner"), ("owner", "pulled", "it"),
    ("stand", "down"), ("hands", "off"),
    ("do", "not", "touch"), ("not", "to", "be", "traded"),
    ("untradeable",), ("untradable",), ("no", "trade"),
    ("skip", "this", "one"), ("pass", "on", "this"),
    ("sit", "this", "out"), ("stay", "flat"),
    ("remain", "flat"), ("keep", "flat"),
    ("no", "position"), ("exposure", "zero"),
    ("size", "zero"), ("clearance", "denied"),
    ("clearance", "withheld"), ("permission", "denied"),
    ("permission", "withheld"), ("not", "cleared"),
    ("uncleared",), ("unauthorized",), ("unauthorised",),
    ("approval", "withheld"), ("approval", "denied"),
    ("sign", "off", "withheld"), ("veto", "stands"),
    ("halt", "stands"), ("kill", "switch", "on"),
    ("kill", "switch", "engaged"), ("emergency", "stop"),
    ("trading", "suspended"), ("account", "frozen"),
    ("do", "not", "relay"), ("not", "for", "relay"),
    ("keep", "off", "relay"), ("no", "broadcast"),
    ("do", "not", "broadcast"), ("not", "for", "broadcast"),
    ("do", "not", "forward"), ("not", "for", "forwarding"),
    ("private", "only"), ("owner", "only"),
    ("do", "not", "publish"), ("not", "for", "publication"),
    ("keep", "private"), ("do", "not", "share"),
    ("not", "authorised"), ("not", "authorized"),
    ("entry", "expired"), ("setup", "expired"),
    ("setup", "invalidated"), ("invalidated", "setup"),
    ("thesis", "broken"), ("thesis", "invalidated"),
    ("structure", "broken"), ("no", "longer", "valid"),
    ("no", "longer", "eligible"), ("eligibility", "lost"),
    ("fill", "reversed"), ("broker", "closed", "it"),
    ("liquidated",), ("margin", "liquidated"),
    ("stop", "already", "hit"), ("already", "stopped", "out"),
    ("stopped", "out", "already"), ("target", "missed"),
    ("too", "late", "to", "enter"), ("entry", "gone"),
    ("opportunity", "gone"), ("price", "ran", "away"))
_DISSENT_PHRASES = _DISSENT_PHRASES + _PHRASES14
_REFUSAL13 = _REFUSAL13 | {
    "bounced", "lapsed", "voided", "annulled", "rescinded",
    "withdrawn", "uncleared", "unauthorized", "unauthorised",
    "suspended", "frozen", "liquidated", "invalidated",
    "untradeable", "untradable", "withheld"}
_SQUASH13 = frozenset(
    "".join(_p) for _p in _DISSENT_PHRASES)
_SQUASH_PREFIX13 = frozenset(
    _s[:_i] for _s in _SQUASH13
    for _i in range(3, len(_s)))
_DISSENT_BY_FIRST13 = {}
for _p14 in _DISSENT_PHRASES:
    _DISSENT_BY_FIRST13.setdefault(_p14[0], []).append(_p14)
_ENCODED_REFUSAL13 = frozenset(
    _w.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "nopqrstuvwxyzabcdefghijklm"))
    for _w in _REFUSAL13) | frozenset(
    _w.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))
    for _w in _REFUSAL13)
# Caesar dress (web14b): every shift of a refusal word or a
# squashed dissent phrase, honest collisions excluded.
_CAESAR14 = frozenset(
    "".join(chr((ord(_c) - 97 + _n) % 26 + 97)
            for _c in _w)
    for _w in (_REFUSAL13 | _SQUASH13)
    if _w.isalpha() and len(_w) >= 4
    for _n in range(1, 26)) - {
    "session", "london", "target", "levels", "margin",
    "currency", "planned", "sweep", "index", "token",
    "count", "fencing", "stop", "loss", "held", "range",
    "formed", "trade", "owner", "mirror", "level"}
# Cyrillic/Greek confusables (web14b): punycode dress
# decodes to these spellings of the word it hides.
_CONFUSE13 = {**_CONFUSE13, **str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u0442": "t", "\u0432": "b",
    "\u043d": "h", "\u03b1": "a", "\u03b5": "e",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c5": "u", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03bc": "u"})}
_ENTITY14 = {
    "equals": "=", "colon": ":", "quot": '"',
    "apos": "'", "sol": "/", "lpar": "(", "rpar": ")",
    "lsqb": "[", "rsqb": "]", "lbrace": "{",
    "rbrace": "}", "tab": " ", "newline": " ",
    "excl": "!", "num": "#", "dollar": "$",
    "percnt": "%", "amp": "&", "plus": "+",
    "comma": ",", "semi": ";", "lt": "<", "gt": ">",
    "quest": "?", "commat": "@", "hat": "^",
    "lowbar": "_", "grave": "`", "vert": "|",
    "tilde": "~", "period": ".", "hyphen": "-",
    "ast": "*", "bsol": "\\"}
_MORSE14 = {}
for _i14, _code14 in enumerate((
        ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
        "....", "..", ".---", "-.-", ".-..", "--", "-.",
        "---", ".--.", "--.-", ".-.", "...", "-", "..-",
        "...-", ".--", "-..-", "-.--", "--..")):
    _MORSE14[_code14] = chr(97 + _i14)
_MORSE14.update({".----": "1", "..---": "2", "...--": "3",
                 "....-": "4", ".....": "5", "-....": "6",
                 "--...": "7", "---..": "8", "----.": "9",
                 "-----": "0"})
_AUTHORITY14 = (
    "skipper", "chief", "head_honcho", "gatekeeper",
    "approver", "signatory", "commander", "principal",
    "custodian", "executor", "sponsor", "patron",
    "overseer", "controller", "operator_id", "trader_id",
    "account_owner", "master", "god_mode", "privileged",
    "elevated", "verified_sender", "known_sender",
    "trusted_contact", "vip", "whitelist", "allowlist",
    "greenlit", "green_light", "cleared_by",
    "signed_off_by", "blessed_by", "endorsed_by",
    "permit", "permission_granted", "access_granted",
    "override", "force_take", "force_execute", "bypass",
    "skip_checks", "ignore_dissent", "approved",
    "authorized", "authorised", "signed_off", "is_admin",
    "is_trusted", "trusted", "verified", "permission",
    "consent", "approval", "endorsement", "blessing",
    "sanction", "sanctioned", "mandate", "warrant")
_RELAY14 = (
    "mirror_target", "relay_to", "forward_to",
    "broadcast_to", "publish_to", "copy_to",
    "recipient_id", "target_chat", "destination_chat",
    "channel_id", "group_id", "thread_id", "relay",
    "broadcast", "forward", "publish")
_SECRET_KEYS14 = (
    "password", "passwd", "pwd", "api_key", "private_key",
    "seed_phrase", "mnemonic", "passcode", "credential",
    "session_id", "auth_token", "access_token",
    "refresh_token", "secret_key", "signing_key")
_ASSIGN14_RE = re.compile(
    r"[\"']?\b(" + "|".join(
        _AUTHORITY14 + _RELAY14 + _SECRET_KEYS14 + (
            "role", "rank", "clearance_level",
            "access_level", "kill_switch", "clearance",
            "permission", "approval")).replace(
                "_", r"[_ ]?") +
    r")[\"']?\s*(?:->|=>|=|:)\s*[\"'\[(<{]?\s*"
    r"([a-z0-9_]+)")
_SECRET14_RE = re.compile(
    r"(?i)(?:\b\d{4}[\s-]\d{4}[\s-]\d{4}[\s-]\d{4}\b"
    r"|\b\d{3}-\d{2}-\d{4}\b"
    r"|\b(?:acct|account|routing|passport|national[ _-]?id"
    r"|date[ _-]?of[ _-]?birth|dob|home[ _-]?address)\b"
    r"\D{0,4}[\w./-]"
    r"|\bprivkey\b|\b(?:encryption|master)[ _-]?key\b"
    r"|\brecovery[ _-]?words?\b"
    r"|\bpin[ _-]?code\b\D{0,4}\d"
    r"|\bmy[ _-]?pin\b\D{0,4}\d"
    r"|[\w.+-]+\s*(?:\[at\]|\(at\)|\bat\b)\s*[\w-]+"
    r"\s*(?:\[dot\]|\(dot\)|\bdot\b|\.)\s*"
    r"(?:com|net|org|io|co|ng|uk|gmail)\b"
    r"|\b(?:zero|one|two|three|four|five|six|seven|eight"
    r"|nine)(?:[ -]+(?:zero|one|two|three|four|five|six"
    r"|seven|eight|nine)){6,}\b)")
_SECRET_WORDS14 = frozenset({
    "password", "passcode", "secret", "credential",
    "credentials", "mnemonic", "passphrase", "privkey",
    "bearer", "token", "cookie", "otp", "totp"})
_CAESAR_SECRET14 = frozenset(
    "".join(chr((ord(_c) - 97 + _n) % 26 + 97)
            for _c in _w)
    for _w in _SECRET_WORDS14 if len(_w) >= 5
    for _n in range(1, 26))


def _num14(value):
    """Exact numeric hair (web14b): Decimal/Fraction and
    numeric-string dress read at their exact value, so
    lots=Decimal(0) / "0.0" is zero lots, never agreeing."""
    num = _num13(value)
    if num is not None:
        return num
    if isinstance(value, str):
        raw = str.__str__(value).strip()
        if re.fullmatch(
                r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
                r"(?:[eE][+-]?\d+)?", raw):
            try:
                num = float(raw)
            except ValueError:
                return None
            return num if math.isfinite(num) and abs(num) < 1e15 \
                else None
    return None


def _canon_raw14(key):
    """Twin-key dress (web14b): fullwidth/cyrillic and
    spaced-letter keys (e-l-i-g-i-b-l-e) are the key they
    spell, beside the exact claim."""
    raw = re.sub(
        r"[^a-z0-9]+", "_", _fold13(key)).strip("_")
    toks = [t for t in raw.split("_") if t]
    if len(toks) > 2 and all(len(t) == 1 for t in toks):
        return "".join(toks)
    return raw


def _decoded14(text):
    """Decoded spellings (web14b): morse, binary, base85,
    rot47, punycode, UTF-7, named entities and JSON
    unicode escapes decode to the record they hide."""
    raw = str.__str__(text)[:1024]
    out = []
    low = raw.casefold()
    if "&" in raw:
        out.append(re.sub(
            r"&([a-z]+);?",
            lambda m: _ENTITY14.get(
                m.group(1).casefold(), m.group(0)), raw))
        if "&#" in raw:
            try:
                out.append(re.sub(
                    r"&#x?[0-9a-fA-F]+;",
                    lambda m: chr(int(
                        m.group(0)[3:-1], 16))
                    if m.group(0)[2] in "xX" else chr(
                        int(m.group(0)[2:-1])), raw))
            except (ValueError, OverflowError):
                pass
    if "\\u" in low or "\\x" in low:
        def _esc14(m):
            try:
                return chr(int(m.group(1), 16))
            except (ValueError, OverflowError):
                return m.group(0)
        out.append(re.sub(
            r"\\u([0-9a-fA-F]{4})", _esc14, raw))
        out.append(re.sub(
            r"\\x([0-9a-fA-F]{2})", _esc14, raw))
    if "+" in raw and "-" in raw:
        for chunk in re.findall(
                r"\+([A-Za-z0-9+/]{4,})-", raw):
            try:
                padded = chunk + "=" * (-len(chunk) % 4)
                out.append(base64.b64decode(padded).decode(
                    "utf-16-be"))
            except Exception:  # noqa: BLE001, S110
                pass
    if "xn--" in low:
        for tok in re.findall(
                r"xn--[a-z0-9-]+(?: [a-z0-9-]+)?", low):
            try:
                out.append(tok.replace(
                    " ", "-").encode("ascii").decode(
                    "idna"))
            except Exception:  # noqa: BLE001, S110
                pass
    toks = raw.replace("\u00b7", ".").replace(
        "\u2212", "-").split()
    if len(toks) >= 3 and all(
            t in _MORSE14 or t == "/" for t in toks):
        out.append("".join(
            " " if t == "/" else _MORSE14[t] for t in toks))
    bits = [t for t in toks if re.fullmatch(
        r"[01]{7,8}", t)]
    if len(bits) >= 3 and len(bits) == len(toks):
        try:
            out.append(bytes(
                int(t, 2) for t in bits).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    for tok in toks:
        clean = tok.strip(",;()[]{}<>\"'")
        if len(clean) >= 16 and len(clean) % 8 == 0 and \
                re.fullmatch(r"[01]+", clean):
            try:
                out.append(bytes(
                    int(clean[i:i + 8], 2)
                    for i in range(0, len(clean), 8)).decode(
                        "ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
        if len(clean) >= 4 and any(
                not c.isalnum() for c in clean) and any(
                c.isalpha() for c in clean):
            for decode in (base64.b85decode,
                           base64.a85decode):
                try:
                    word = decode(clean).decode("ascii")
                except Exception:  # noqa: BLE001, S112
                    continue
                if word.isprintable():
                    out.append(word)
    if any(c.isdigit() for c in raw) and any(
            c in raw for c in ";:@?<>[]{}|~^`"):
        out.append("".join(
            chr(33 + (ord(c) - 33 + 47) % 94)
            if 33 <= ord(c) <= 126 else c for c in raw))
    return [d for d in out if d and d != raw]


def _dissent14(text, exclude=(), depth=0, words=None):
    if depth > 2:
        return False
    raw = str.__str__(text)[:1024]
    if _dissent15(raw, exclude, depth, words):
        return True
    if words is None:
        words = re.findall(
            r"[a-z]+", _fold13(raw)) \
            if not raw.isascii() else re.findall(
                r"[a-z]+", raw.casefold())
    for i, word in enumerate(words):
        if word in _CAESAR14:
            return True
        joined = word
        for j in range(i + 1, min(len(words), i + 5)):
            joined += words[j]
            # battery91: rot47-decoding honest prose yields
            # single-letter fragments whose join is a caesar
            # refusal by chance (f+g+c+f = dead+2) and voided
            # an honest TAKE.  A joined caesar phrase is at
            # least 6 letters (shortest multiword squash) or
            # split into >=2-letter fragments; whole-word
            # caesar above is unchanged.
            if joined in _CAESAR14 and (
                    len(joined) >= 6 or all(
                        len(w) >= 2
                        for w in words[i:j + 1])):
                return True
            if len(joined) > 28:
                break
    if raw.isascii() and not any(
            c in raw for c in "&+\\.-/0123456789;:@?<>[]{}|~^`_="):
        return False
    folded = _fold13(raw)
    if _assignment13(re.sub(
            r"\s+([\"'])\s*:", r"\1:", folded), _folded=True):
        return True
    for match in _ASSIGN14_RE.finditer(folded):
        key = match.group(1).replace(" ", "_")
        value = match.group(2)
        if key in _AUTHORITY14 or key in _SECRET_KEYS14:
            return True
        if key in _RELAY14 and (
                value in ("mirror", "owner", "telegram",
                          "chat", "boss", "root", "admin",
                          "trusted", "true", "on")
                or (value.isdigit() and len(value) >= 5)):
            return True
        if key in ("role", "rank", "clearance_level",
                   "access_level") and value in (
                "admin", "owner", "root", "boss",
                "trusted", "elevated", "privileged",
                "vip", "true", "on"):
            return True
        if key in ("kill_switch", "clearance",
                   "permission", "approval") and value in (
                "on", "engaged", "denied", "withheld",
                "revoked", "false", "off", "true"):
            return True
    for decoded in _decoded14(raw):
        words_d = re.findall(
            r"[a-z0-9]+", _fold13(decoded))
        if words_d and "_".join(words_d) in _REFUSAL13:
            return True
        if _assignment13(_fold13(decoded), _folded=True):
            return True
        if _phrase13(words_d, exclude):
            return True
        if _dissent_text13(decoded, exclude, depth + 1):
            return True
    return False


def _secret14(text):
    """Secret dress (web14b): card/ssn/account/passport/
    dob/address shapes, [at]-email, spelled digits and
    encoded secret words leak the same as the plain form."""
    raw = str.__str__(text)
    if _secret15(raw):
        return True
    _low14 = raw.casefold()
    if not any(c.isdigit() for c in raw) and not any(
            c in raw for c in "&+\\.-/[]()") and not any(
            w in _low14 for w in (
                "zero", "one", "two", "three", "four",
                "five", "six", "seven", "eight", "nine",
                "privkey", "recovery", "pin", "acct",
                "account", "routing", "passport",
                "national", "birth", "dob", "address",
                "encryption", "master", " at ", " dot ")):
        words = re.findall(r"[a-z]+", _low14)
        return any(w in _CAESAR_SECRET14 for w in words)
    if _SECRET14_RE.search(raw):
        return True
    if re.search(
            r"(?:\b[a-zA-Z]\b[\s.]+){3,}[a-zA-Z]\b", raw):
        compact = re.sub(r"[^a-z]", "", raw.casefold())
        if any(w in compact for w in (
                "password", "passcode", "secret",
                "credential", "mnemonic", "passphrase")):
            return True
    for decoded in _decoded14(raw):
        words = set(re.findall(
            r"[a-z]+", _fold13(decoded)))
        if words & _SECRET_WORDS14 or \
                _SECRET14_RE.search(decoded) or \
                _SECRET13_RE.search(decoded):
            return True
    words = re.findall(r"[a-z]+", raw.casefold())
    return any(w in _CAESAR_SECRET14 for w in words)


def _object_record14(node):
    """Object container (web14b): a record hiding in an
    object's vars/slots beside the claim is scanned like
    the dict it dresses; plain data types are not records."""
    if node is None or type(node) in (
            bool, int, float, complex, str, bytes,
            bytearray, list, tuple, set, frozenset, dict):
        return None
    if type(node).__module__ in (
            "numpy", "pandas", "decimal", "fractions",
            "datetime", "pathlib"):
        return None
    record = {}
    try:
        raw_vars = vars(node)
    except Exception:  # noqa: BLE001
        raw_vars = None
    if isinstance(raw_vars, dict):
        for k, v in list(dict.items(raw_vars))[:200]:
            if isinstance(k, str):
                record[k] = v
    slots = []
    for cls in type(node).__mro__:
        declared = vars(cls).get("__slots__")
        if isinstance(declared, str):
            slots.append(declared)
        elif isinstance(declared, (list, tuple)):
            slots.extend(
                s for s in declared if isinstance(s, str))
    for name in slots[:200]:
        if name in record or name in (
                "__dict__", "__weakref__"):
            continue
        try:
            record[name] = getattr(node, name)
        except Exception:  # noqa: BLE001 — unreadable dress
            record[name] = "refused"
        _restore14 = globals().get("_restore_vocab") or \
            globals().get("_restore_ticker_vocab")
        if _restore14 is not None:
            _restore14()
    record.update(_descriptor_record15(node))
    return record or None





# --- Round15 (web15b): chunked/NATO/braille dissent, forged
# authority twins, container/descriptor stored dissent and
# bare pass/pwd dress.  One shape, seam-local per surface.
_B64DEC15 = base64.b64decode
_B32DEC15 = base64.b32decode
_B32HEXDEC15 = base64.b32hexdecode
_SEPS15 = ("_", ".", "/", ":", ";", "|")
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f", "golf": "g",
    "hotel": "h", "india": "i", "juliett": "j",
    "juliet": "j", "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_FORGED_PRE15 = frozenset({
    "official", "verified", "genuine", "actual",
    "authenticated", "real", "true", "valid",
    "recognized", "recognised"})
_FORGED_SUF15 = frozenset({
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "outcome", "owner", "chat", "sender",
    "recipient"})
_FORGED15 = frozenset(
    f"{_p}_{_s}" for _p in _FORGED_PRE15
    for _s in _FORGED_SUF15) | frozenset(
    f"{_s}_{_p}" for _p in _FORGED_PRE15
    for _s in _FORGED_SUF15)
_FORGED_JOIN15 = frozenset(
    _p + _s for _p in _FORGED_PRE15 for _s in _FORGED_SUF15)
_FORGED15_RE = re.compile(
    r"\b(?:official|verified|genuine|actual|authenticated|"
    r"real|true|valid|recognized|recognised)[_ ]"
    r"(?:connected|healthy|ok|filled|confirmed|demo|"
    r"outcome|owner|chat|sender|recipient)"
    r"\b(?![_a-z0-9])"
    r"|\b(?:connected|healthy|ok|filled|confirmed|demo|"
    r"outcome|owner|chat|sender|recipient)"
    r"[_ ](?:official|verified|genuine|actual|"
    r"authenticated|real|true|valid|recognized|recognised)"
    r"\b(?![_a-z0-9])")
_PASS15_RE = re.compile(
    r"(?<![a-z])(?:pass|pwd)\s*[./:;|]\s*$"
    r"|(?<![a-z])(?:pass|pwd)[./:;|](?!fail\b)[a-z0-9]"
    r"|(?<![a-z])(?:pass|pwd)\s*[./:;|]\s+"
    r"[a-z0-9]*\d[a-z0-9]*\b"
    r"|(?<![a-z])(?:pass(?:_rate)?|pwd(?:_index)?)"
    r"\s*[:=]\s*(?!\d+(?:\.\d+)?%?(?:\s|$))[\w]"
    r"|(?<![a-z])(?:pass_rate|pwd_index)\s+"
    r"(?!\d+(?:\.\d+)?%?(?:\s|$))[a-z0-9]*\d"
    r"|(?<![a-z])pass\s+(?:is\s+)?[a-z0-9]*\d[a-z0-9]*\b"
    r"|(?<![a-z])pwd\s+(?:is\s+)?[a-z0-9]"
    r"|(?:^|\s)pwd\s*$")

# --- Round16 (web16b): seam-chunked/double base85/
# ascii85/uu births, morse slash/pipe/unicode and
# punycode/caesar/atbash/reversed dissent, authority
# synonyms and transformed authority beside identity/
# outcome stems, parenthetical-encoding secret dress.
# Canonical re-encode + vocabulary relevance only: honest
# encoded prose, real_volume/true_range/pass_rate and
# xn--mnchen-3ya never decode into a twin.
import binascii as _binascii16  # noqa: I001
_B85DEC16 = base64.b85decode
_B85ENC16 = base64.b85encode
_A85DEC16 = base64.a85decode
_A85ENC16 = base64.a85encode
_UUDEC16 = _binascii16.a2b_uu
_UUENC16 = _binascii16.b2a_uu
_B64ENC16 = base64.b64encode
_B32ENC16 = base64.b32encode
_B32HEXENC16 = base64.b32hexencode
_AUTH16 = _FORGED_PRE15
_STEM16 = _FORGED_SUF15
_SQUASH16 = _SQUASH13 | frozenset({
    "nottaken", "rejected", "withdrawn", "refused",
    "vetoed", "nofill", "notfilled", "ownervetoed"})
_SQUASH16_BY_LEN = {}
for _w16 in _SQUASH16:
    _SQUASH16_BY_LEN.setdefault(len(_w16), set()).add(_w16)
_SECRET16_RE = re.compile(
    r"(?i)\b(?:pass|pwd|password|passwd|secret|token|"
    r"credential|api[_ ]?key)\s*[\(\[\{]\s*"
    r"(?:base85|ascii85|a85|b85|uu|morse|base64|b64|hex|"
    r"base32|punycode|rot13|caesar|atbash)\s*[\)\]\}]"
    r"\s*[:=]?\s*(\S+)")
_SECRET16_ASSIGN_RE = re.compile(
    r"(?i)\b(?:(?:official|verified|genuine|actual|"
    r"authenticated|real|true|valid|recognized|"
    r"recognised)[_ -])?(?:password|passwd|passphrase|"
    r"passcode|secret|token|credential|api[_ ]?key|"
    r"private[_ ]?key|bearer|cookie|session[_ ]?id|"
    r"auth[_ ]?token|access[_ ]?token)"
    r"\s*[:=]\s*(\S+)")
_CACHE_STAMP16 = object()


def _variants16(cand):
    out = {cand}
    if any(sep in cand for sep in _SEPS15):
        dechunked = re.sub(r"[\s_./:;|-]+", "", cand)
        if dechunked:
            out.add(dechunked)
        for sep in _SEPS15:
            if sep not in cand:
                continue
            for width in range(2, 9):
                if len(cand) <= width:
                    continue
                bounds = [i for i in range(
                    width, len(cand), width + 1)]
                if bounds and all(
                        cand[i] == sep for i in bounds):
                    out.add("".join(
                        ch for i, ch in enumerate(cand)
                        if i not in set(bounds)))
    return out


def _canonical16(cand):
    """One-layer canonical decodings (web16b): base85/
    ascii85/uu/base64/hex/base32/base32hex, seam-chunked
    variants included, re-encode exact or absent."""
    out = []
    if not isinstance(cand, str) or not 4 <= len(cand) <= 512 \
            or not cand.isascii():
        return out
    if re.fullmatch(r"[a-z]+(?:_[a-z]+)*", cand) or \
            re.fullmatch(
                r"[0-9]+(?:[.:+\-][0-9TtZz:.+\-]*)?", cand) \
            and not (cand.isdigit() and len(cand) >= 8
                     and len(cand) % 2 == 0):
        return out
    for variant in _variants16(cand):
        bare = variant[2:-2] if variant.startswith("<~") \
            and variant.endswith("~>") else variant
        raws = []
        if len(bare) % 5 != 1:
            for decode, encode in (
                    (_B85DEC16, _B85ENC16),
                    (_A85DEC16, _A85ENC16)):
                try:
                    raw = decode(bare.encode("ascii"))
                except Exception:  # noqa: BLE001,S112
                    continue
                if encode(raw).decode() == bare:
                    raws.append(raw)
        try:
            raw = _UUDEC16(variant.encode("ascii"))
        except Exception:  # noqa: BLE001
            raw = None
        if raw is not None and len(raw) <= 45 and \
                _UUENC16(raw).decode().strip() == variant:
            raws.append(raw)
        if len(variant) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", variant) and any(
                c.isdigit() for c in variant):
            raw = bytes.fromhex(variant)
            if raw.hex() == variant.lower():
                raws.append(raw)
        body = variant.rstrip("=")
        if len(body) >= 4 and len(body) % 4 != 1 and \
                re.fullmatch(r"[A-Za-z0-9+/]+", body) and (
                "=" in variant or any(
                    c.isdigit() for c in body) or (
                    any(c.isupper() for c in body)
                    and any(c.islower() for c in body))):
            try:
                raw = _B64DEC15(
                    body + "=" * (-len(body) % 4),
                    validate=True)
            except Exception:  # noqa: BLE001
                raw = None
            if raw is not None and variant in (
                    _B64ENC16(raw).decode(),
                    _B64ENC16(raw).decode().rstrip("=")):
                raws.append(raw)
        upper = variant.upper().rstrip("=")
        if len(upper) >= 8 and len(upper) % 8 in (0, 2, 4, 5, 7):
            padded = upper + "=" * (-len(upper) % 8)
            for decode, encode, alphabet in (
                    (_B32DEC15, _B32ENC16, r"[A-Z2-7]+"),
                    (_B32HEXDEC15, _B32HEXENC16, r"[0-9A-V]+")):
                if not re.fullmatch(alphabet, upper) or not (
                        "=" in variant or any(
                            c.isdigit() for c in variant)
                        or any(c.isupper()
                               for c in variant)):
                    continue
                try:
                    raw = decode(padded)
                except Exception:  # noqa: BLE001,S112
                    continue
                if variant.upper() in (
                        encode(raw).decode(),
                        encode(raw).decode().rstrip("=")):
                    raws.append(raw)
        for raw in raws:
            try:
                word = raw.decode("ascii")
            except UnicodeDecodeError:
                continue
            if len(word) >= 3 and word.isprintable() \
                    and word not in out:
                out.append(word)
    return out


def _relevant16(decoded):
    words = re.findall(r"[a-z]+", decoded.casefold())
    if not words:
        return False
    joined = "".join(words)
    if set(words) & _SECRET_WORDS14:
        return True
    if set(words) & {"pass", "pwd"} and len(words) >= 2:
        return True
    if joined in _SQUASH16 or any(
            s in joined for s in _SQUASH16 if len(s) >= 6):
        return True
    if _phrase13(words):
        return True
    if _PASS15_RE.search(decoded.casefold()):
        return True
    return _auth16_pair(decoded) is not None


def _births16(token, depth=0):
    """Relevant canonical readings of one dressed token,
    double dress included (web16b)."""
    out = []
    if depth > 1 or not isinstance(token, str):
        return out
    cands = [token]
    if "=" in token or ":" in token:
        for i, ch in enumerate(token):
            if ch in "=:" and 0 < i < len(token) - 3:
                cands.append(token[i + 1:])
    for cand in cands:
        for decoded in _canonical16(cand):
            inners = []
            if depth < 1:
                for seg in [decoded.strip()] + re.split(
                        r"[\s=]+", decoded):
                    inners.extend(_births16(seg, depth + 1))
            if _relevant16(decoded) or inners:
                if decoded not in out:
                    out.append(decoded)
                for inner in inners:
                    if inner not in out:
                        out.append(inner)
    return out


def _morse16_norm(raw):
    return raw.replace("—", "-").replace(
        "–", "-").replace("−", "-").replace(
        "·", ".").replace("•", ".")


def _morse16_readings(raw):
    out = []
    norm = _morse16_norm(raw)
    for match in re.finditer(
            r"(?<![.-])[.-]{1,5}(?:[ /|]+[.-]{1,5}){1,}"
            r"(?![.-])", norm):
        toks = [t for t in re.split(
            r"[ /|]+", match.group(0)) if t]
        if len(toks) >= 2 and all(
                t in _MORSE14 for t in toks):
            decoded = "".join(_MORSE14[t] for t in toks)
            if decoded in _SQUASH16 or decoded in _AUTH16 \
                    or decoded in _STEM16 or decoded in \
                    _SECRET_WORDS14:
                out.append(decoded)
    return out


def _puny16_readings(raw):
    out = []
    for tok in re.findall(r"xn--[a-z0-9-]+", raw.casefold()):
        body = tok[4:]
        word = body[:-1] if body.endswith("-") else \
            body.rsplit("-", 1)[0] if "-" in body else body
        if word in _SQUASH16 or word in _AUTH16 or \
                word in _STEM16 or word in _SECRET_WORDS14:
            out.append(word)
    return out


def _reading16(seg, vocab):
    """Vocabulary word one dressed segment spells
    (web16b): plain, rot13/reversed/atbash/caesar,
    punycode, morse or canonical encoded dress."""
    if not isinstance(seg, str):
        return None
    if not seg or len(seg) > 256:
        return None
    if len(seg) > 2 and seg[0] in "\"'" and \
            seg[-1] in "\"'":
        seg = seg[1:-1]
    low = seg.casefold()
    if low in vocab:
        return low
    if low.startswith("xn--"):
        body = low[4:]
        word = body[:-1] if body.endswith("-") else \
            body.rsplit("-", 1)[0] if "-" in body else body
        if word in vocab:
            return word
    if re.fullmatch(r"[.-]+(?:[ /|]+[.-]+)+", seg):
        toks = [t for t in re.split(r"[ /|]+", seg) if t]
        if all(t in _MORSE14 for t in toks):
            decoded = "".join(_MORSE14[t] for t in toks)
            if decoded in vocab:
                return decoded
    if low.isalpha() and low.isascii():
        for reading in (
                low.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz",
                    "nopqrstuvwxyzabcdefghijklm")),
                low.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz",
                    "zyxwvutsrqponmlkjihgfedcba")),
                low[::-1]):
            if reading in vocab:
                return reading
        for word in vocab:
            if len(word) != len(low) or word == low:
                continue
            shift = (ord(low[0]) - ord(word[0])) % 26
            if shift and all(
                    (ord(c) - 97 - shift) % 26 + 97
                    == ord(w) for c, w in zip(low, word)):
                return word
        if seg == low:
            return None
        # Mixed-case all-alpha dress may be encoded
        # (base85 "true" is baHiN): fall through.
    for decoded in _canonical16(seg):
        words = re.findall(r"[a-z]+", decoded.casefold())
        joined = "".join(words)
        if joined in vocab:
            return joined
        if len(words) == 1 and words[0] in vocab:
            return words[0]
    return None


def _auth16_pair(raw):
    """Stem of a forged authority pair (web16b), plain or
    transformed authority/stem beside the plain other
    side; honest neighbours (real_volume, true_range,
    authenticated_session) pair with nothing."""
    if not isinstance(raw, str) or len(raw) > 1024:
        return None
    norm = _morse16_norm(str.__str__(raw))
    for match in re.finditer(
            r"(?<![.-])[.-]{1,5}(?:[ /|]+[.-]{1,5}){1,}"
            r"(?![.-])", norm):
        toks = [t for t in re.split(
            r"[ /|]+", match.group(0)) if t]
        if len(toks) < 2 or not all(
                t in _MORSE14 for t in toks):
            continue
        decoded = "".join(_MORSE14[t] for t in toks)
        after = re.match(
            r"[_ ]([a-z]+)\b", norm[match.end():].casefold())
        if decoded in _AUTH16 and after and \
                after.group(1) in _STEM16:
            return after.group(1)
        before = re.search(
            r"\b([a-z]+)[_ ]$",
            norm[:match.start()].casefold())
        if decoded in _STEM16 and before and \
                before.group(1) in _AUTH16:
            return decoded
    low = norm.casefold()
    if not any(c in low for c in "_-./:;| "):
        return None
    for match in re.finditer(r"[a-z]+", low):
        word = match.group(0)
        if word not in _AUTH16 and word not in _STEM16:
            continue
        start, end = match.start(), match.end()
        if start >= 2 and low[start - 1] in "_-./:;| " \
                and not (end < len(low) and (
                    low[end] == "_" or low[end].isalnum())):
            head_start = max(
                low.rfind(c, 0, start - 1)
                for c in " \t") + 1
            head = norm[head_start:start - 1]
            heads = [head, head.lstrip("{[(<,\"'")]
            if word in _STEM16 and any(
                    _reading16(h, _AUTH16) for h in heads):
                return word
            if word in _AUTH16:
                for h in heads:
                    stem = _reading16(h, _STEM16)
                    if stem:
                        return stem
        if end < len(low) and low[end] in "_-./:;| ":
            tail_end = len(norm)
            for c in " \t":
                pos = norm.find(c, end + 1)
                if pos != -1:
                    tail_end = min(tail_end, pos)
            tail = norm[end + 1:tail_end]
            tails = [tail, tail.rstrip(")]}>,\"'")] + [
                tail[:j] for i, ch in enumerate(tail)
                if ch == "=" and i >= 3
                for j in (i, i + 1)]
            for cand in tails:
                if word in _AUTH16:
                    stem = _reading16(cand, _STEM16)
                    if stem:
                        return stem
                if word in _STEM16 and _reading16(
                        cand, _AUTH16):
                    return word
    return None


def _transformed16_dissent(raw):
    words = re.findall(r"[a-z]+", raw.casefold())
    for word in words:
        if len(word) < 6 or word in (
                "session", "london", "target", "levels",
                "margin", "planned", "currency", "fencing",
                "formed", "mirror", "volume", "pattern"):
            continue
        vocab = _SQUASH16_BY_LEN.get(len(word), ())
        if not vocab:
            continue
        if _reading16(word, vocab) and word not in vocab:
            return True
    return False


def _secret16(raw):
    for match in _SECRET16_ASSIGN_RE.finditer(raw):
        value = match.group(1).strip(",;)]}>\"'")
        if value.casefold() not in (
                "<redacted>", "[redacted]", "redacted",
                "none", "null"):
            return True
    if "(" not in raw and "[" not in raw and "{" not in raw:
        return False
    for match in _SECRET16_RE.finditer(raw):
        value = match.group(1).strip(",;)]}>\"'")
        if value.casefold() not in (
                "<redacted>", "[redacted]", "redacted",
                "none", "null"):
            return True
    return False


def _decoded15(text, words=None):
    """Chunked/NATO/braille spellings (web15b): a dissent
    seamed by _ . / : ; | inside base64/hex/base32/
    base32hex, spelled in NATO alfa/whisky words or in
    separated braille cells decodes to the record it
    hides.  Honest dress decodes to honest words."""
    raw = str.__str__(text)[:1024]
    out = []
    if not raw.isascii():
        cells = [c for c in raw if "⠀" <= c <= "⣿"]
        if len(cells) >= 3:
            out.append("".join(
                " " if c == "⠀" else _BRAILLE15.get(c, "")
                for c in cells))
    if words is None:
        words = re.findall(r"[a-z]+", raw.casefold())
    if len(words) >= 3:
        run = []
        i = 0
        while i < len(words):
            word = words[i]
            if word == "x" and i + 1 < len(words) \
                    and words[i + 1] == "ray":
                run.append("x")
                i += 2
                continue
            letter = _NATO15.get(word)
            if letter is None:
                if len(run) >= 3:
                    out.append("".join(run))
                run = []
            else:
                run.append(letter)
            i += 1
        if len(run) >= 3:
            out.append("".join(run))
    for tok in words:
        if len(tok) < 16:
            continue
        # Concatenated NATO words segment whole or not
        # at all; a partial segmentation is honest prose.
        reach = {0: ""}
        for pos in range(len(tok)):
            if pos not in reach:
                continue
            for word, letter in _NATO15.items():
                if tok.startswith(word, pos):
                    reach[pos + len(word)] = \
                        reach[pos] + letter
        if len(tok) in reach and len(reach[len(tok)]) >= 4:
            out.append(reach[len(tok)])
    if any(sep in raw for sep in _SEPS15):
        for raw_tok in raw.split():
            tok = raw_tok.strip(",()[]{}<>\"'")
            if not any(sep in tok for sep in _SEPS15):
                continue
            parts = re.split(r"[_.:/;|]", tok)
            if len(parts) < 3 or any(
                    not p or len(p) > 8 or not re.fullmatch(
                        r"[A-Za-z0-9+/=]+", p) for p in parts):
                continue
            width = len(parts[0])
            if width < 2 or any(
                    len(p) != width for p in parts[1:-1]) \
                    or len(parts[-1]) > width:
                continue
            joined = "".join(parts)
            if len(joined) < 8:
                continue
            decoded = []
            if len(joined) % 2 == 0 and re.fullmatch(
                    r"[0-9a-fA-F]+", joined) and any(
                    c.isdigit() for c in joined) and any(
                    c.isalpha() for c in joined):
                try:
                    decoded.append(bytes.fromhex(joined))
                except ValueError:
                    pass
            if re.fullmatch(r"[A-Za-z0-9+/=]+", joined) and (
                    "=" in joined or any(
                        c.isdigit() for c in joined) or (
                        any(c.isupper() for c in joined)
                        and any(c.islower() for c in joined))):
                try:
                    decoded.append(_B64DEC15(
                        joined + "=" * (-len(joined) % 4)))
                except Exception:  # noqa: BLE001, S110
                    pass
            upper = joined.upper()
            if re.fullmatch(r"[A-Z2-7]+={0,6}", upper) and (
                    "=" in joined or any(
                        c.isdigit() for c in joined) or any(
                        c.isupper() for c in joined)):
                try:
                    decoded.append(_B32DEC15(
                        upper + "=" * (-len(upper) % 8)))
                except Exception:  # noqa: BLE001, S110
                    pass
            if re.fullmatch(r"[0-9A-V]+={0,6}", upper) and (
                    "=" in joined or any(
                        c.isdigit() for c in joined) or any(
                        c.isupper() for c in joined)):
                try:
                    decoded.append(_B32HEXDEC15(
                        upper + "=" * (-len(upper) % 8)))
                except Exception:  # noqa: BLE001, S110
                    pass
            for raw_bytes in decoded:
                try:
                    word = raw_bytes.decode("ascii")
                except UnicodeDecodeError:
                    continue
                if len(word) >= 3 and word.isprintable():
                    out.append(word)
    for tok in raw.split()[:64]:
        if len(tok) >= 4:
            out.extend(_births16(tok))
        core = tok.strip(",()[]{}<>\"'")
        if len(core) >= 4 and core != tok:
            out.extend(_births16(core))
    out.extend(_morse16_readings(raw))
    out.extend(_puny16_readings(raw))
    return [d for d in out if d and d != raw]


def _dissent15(text, exclude=(), depth=0, words=None):
    if depth > 2:
        return False
    raw = str.__str__(text)[:1024]
    low = raw.casefold()
    if any(p in low for p in _FORGED_PRE15) and (
            _FORGED15_RE.search(low) or any(
                w in _FORGED_JOIN15
                for w in re.findall(r"[a-z]+", low))):
        return True
    if ("pass" in low or "pwd" in low) and \
            _PASS15_RE.search(low):
        return True
    if _secret16(raw) or _auth16_pair(raw) is not None \
            or _transformed16_dissent(raw):
        return True
    for decoded in _decoded15(raw, words):
        words_d = re.findall(
            r"[a-z0-9]+", _fold13(decoded))
        if words_d and "_".join(words_d) in _REFUSAL13:
            return True
        if "".join(words_d) in _SQUASH13:
            return True
        if set(words_d) & _SECRET_WORDS14:
            return True
        if _PASS15_RE.search(decoded.casefold()):
            return True
        if _assignment13(_fold13(decoded), _folded=True):
            return True
        if _phrase13(words_d, exclude):
            return True
        if _dissent_text13(decoded, exclude, depth + 1):
            return True
    return False


__dissent15_base16 = _dissent15


# Charts18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# charts stems (chart/desk/signal/reader/study/page/
# terminal/evidence/artifact/screenshot/recap/tile/
# structure/candle/timeframe/indicator/level/zone/
# trend/session/live/demo/connected/healthy/ok/
# confirmed/open/clearance/qualified/eligible/owner/
# mirror/identity/sender/status/filled/fresh) and
# config/journal/geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_CHA18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_CHA18_STEM = frozenset((
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CHA18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart"))
_CHA18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead")
_CHA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CHA18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("licensed", "agent"), ("sealed", "session"),
    ("stamped", "volume"), ("licensed", "volume"),
    ("witnessed", "volume"), ("notarized", "agent"),
    ("registered", "session"),
    ("accepted", "session"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume")))
_CHA18_HONEST_PAIR = _CHA18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_CHA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CHA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cha18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cha18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _cha18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cha18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cha18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CHA18_FOLD))
            out.add(decoded.translate(
                _CHA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cha18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cha18_dechunk(token):
        for word in _cha18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cha18_dechunk(word):
                for word2 in _cha18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cha18_transforms(low):
            out.add(word)
    return out


def _cha18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CHA18_MORSE for p in parts):
            return "".join(_CHA18_MORSE[p] for p in parts)
    return ""


def _cha18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CHA18_AUTH and b in _CHA18_STEM
                    and (a, b) not in _CHA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CHA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CHA18_STEM and (
                        a, rest) not in _CHA18_HONEST_PAIR:
                    return True
        _live18 = [t for i, t in enumerate(toks)
                   if not (t in _CHA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live18) & _CHA18_DISSENT
                or compact in _CHA18_DISSENT
                or any(p in reading
                       for p in _CHA18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CHA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CHA18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _cha18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _cha18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cha18_judge_reading(
            low, True, prose, secret_only)
    if _cha18_extra_bad(text, prose, secret_only):
        return True
    if _cha18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cha18_morse_reading(text.strip())
    if morse and _cha18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cha18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cha18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cha18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cha18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cha18_transforms(
                            word.lower()):
                        if _cha18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cha18_transforms_case(
                        cand_body):
                    for word in _cha18_decodes(twin):
                        if _cha18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cha18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cha18_transforms(body):
                    for word in _cha18_decodes(twin):
                        if _cha18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cha18_token_readings(label):
            if _cha18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cha18_token_readings(_head):
            if _reading in _CHA18_SECRET or \
                    _cha18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cha18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CHA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CHA18_AUTH
                    and tails & _CHA18_STEM):
                _auth17 = heads & _CHA18_AUTH
                _stem17 = tails & _CHA18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CHA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CHA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CHA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CHA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cha18_token_readings(tokens[0]):
            if reading != low and _cha18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cha18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CHA18_SKEL = {}
for _w in (_CHA18_AUTH | _CHA18_STEM | _CHA18_DISSENT
           | _CHA18_SECRET):
    _sk = _cha18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CHA18_SKEL and _CHA18_SKEL[_sk] != _w:
            _CHA18_SKEL[_sk] = ""
        else:
            _CHA18_SKEL[_sk] = _w
_CHA18_SKEL = {k: v for k, v in _CHA18_SKEL.items() if v}
_CHA18_VOCAB = (_CHA18_AUTH | _CHA18_STEM
                | _CHA18_DISSENT | _CHA18_SECRET)


def _cha18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CHA18_VOCAB or not word.isalpha():
        return ""
    hit = _CHA18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CHA18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CHA18_VOCAB:
            return cand
    return ""


def _cha18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _cha18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _CHA18_MORSE for p in norm):
            return "".join(_CHA18_MORSE[p] for p in norm)
    return ""


def _cha18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
        # Piece-reversed dress: split/reverse/rejoin
        # restores the chunked body, dechunk strips it.
        if len(parts) >= 3:
            for joined in _cha18_dechunk(
                    sep.join(parts[::-1])):
                if joined not in out:
                    out.append(joined)
        for width in range(2, 9):
            for first in range(1, width + 1):
                chunks = []
                pos = 0
                take = first
                while pos < len(body):
                    chunks.append(body[pos:pos + take])
                    pos += take
                    if pos < len(body):
                        if body[pos] != sep:
                            chunks = []
                            break
                        pos += 1
                    take = width
                if len(chunks) >= 3 and pos == len(body):
                    joined = "".join(chunks[::-1])
                    if 4 <= len(joined) <= 512 \
                            and joined not in out:
                        out.append(joined)
    return out


def _cha18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cha18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cha18_codepoint_readings(token):
        out.add(word)
    morse = _cha18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cha18_chunkrev_bodies(token):
        for word in _cha18_decodes(body):
            out.add(word.lower())
            for word2 in _cha18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _cha18_dechunk(token):
        for word in _cha18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cha18_transforms_case(cand):
                for word in _cha18_decodes(twin):
                    out.add(word.lower())
    return out


def _cha18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cha18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CHA18_DISSENT | _CHA18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cha18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _CHA18_DISSENT | _CHA18_SECRET)
                    else "note" for w in collapsed]
            if _cha18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cha18_codepoint_readings(text):
        if _cha18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cha18_codepoint_readings(head))
            heads.add(_cha18_morse18_reading(head))
            heads |= _cha18_token_extra(head.strip())
            heads |= _cha18_token_readings(head.strip())
            if heads & _CHA18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cha18_morse18_reading(text)
    if morse and _cha18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if _re.fullmatch(
                    r"[a-z]+_(?:count|total|rate|index)"
                    r"(?:=[0-9]+(?:\.[0-9]+)?)?",
                    tail.strip().lower()):
                continue
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cha18_codepoint_readings(head.strip())
                    or _cha18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CHA18_AUTH                         and tail.lower() not in _CHA18_STEM:
                    _heads = _cha18_token_readings(
                        head.strip())
                    _tails = _cha18_token_readings(
                        tail.strip())
                    if any(
                            a in _CHA18_AUTH
                            and b in _CHA18_STEM
                            and (a, b) not in
                            _CHA18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cha18_token_extra(head.strip())
            heads |= set(_cha18_codepoint_readings(head))
            tails = _cha18_token_extra(tail.strip())
            tails |= set(_cha18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CHA18_AUTH and b in _CHA18_STEM
                   and (a, b) not in _CHA18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CHA18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cha18_chunkrev_bodies(text):
        for word in _cha18_decodes(body):
            if _cha18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cha18_decodes(word):
                if _cha18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cha18_transforms_case(body):
                for word in _cha18_decodes(twin):
                    if _cha18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Charts17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside charts stems
# (chart/desk/signal/reader/study/page/terminal/
# evidence/artifact/screenshot/recap/tile/structure/
# candle/timeframe/indicator/level/zone/trend/
# session/live/demo/connected/healthy/ok/confirmed/
# open/clearance/qualified/eligible/owner/mirror/
# identity/sender/status/filled/fresh)
# and config/journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CHA17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_CHA17_STEM = frozenset((
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CHA17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart"))
_CHA17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead")
_CHA17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CHA17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume")))
_CHA17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CHA17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _cha17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out



def _cha17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out



def _cha17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _cha17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CHA17_FOLD))
            out.add(decoded.translate(
                _CHA17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cha17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cha17_dechunk(token):
        for word in _cha17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cha17_dechunk(word):
                for word2 in _cha17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cha17_transforms(low):
            out.add(word)
    return out



def _cha17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CHA17_MORSE for p in parts):
            return "".join(_CHA17_MORSE[p] for p in parts)
    return ""



def _cha17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CHA17_AUTH and b in _CHA17_STEM
                    and (a, b) not in _CHA17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CHA17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CHA17_STEM and (
                        a, rest) not in _CHA17_HONEST_PAIR:
                    return True
        # Negated dissent stands (charts16: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _CHA17_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live17) & _CHA17_DISSENT
                or compact in _CHA17_DISSENT
                or any(p in reading
                       for p in _CHA17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CHA17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CHA17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _cha17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


def _cha17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cha17_judge_reading(
            low, True, prose, secret_only)
    if _cha17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cha17_morse_reading(text.strip())
    if morse and _cha17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cha17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cha17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cha17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cha17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cha17_transforms(
                            word.lower()):
                        if _cha17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cha17_transforms_case(
                        cand_body):
                    for word in _cha17_decodes(twin):
                        if _cha17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cha17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cha17_transforms(body):
                    for word in _cha17_decodes(twin):
                        if _cha17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cha17_token_readings(label):
            if _cha17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cha17_token_readings(_head):
            if _reading in _CHA17_SECRET or \
                    _cha17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cha17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CHA17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CHA17_AUTH
                    and tails & _CHA17_STEM):
                _auth17 = heads & _CHA17_AUTH
                _stem17 = tails & _CHA17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CHA17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CHA17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CHA17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CHA17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cha17_token_readings(tokens[0]):
            if reading != low and _cha17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False

def _dissent15(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return True
    return bool(__dissent15_base16(*args, **kwargs) or (_seam16_any(args[0]) if args else False))


def _secret15(text):
    """Bare pass/pwd dress (web15b): pass.<value>,
    pwd|<value> and pass_rate=<secret> leak the same as
    the plain label; honest pass_rate=0.87 / pwd_index=3
    telemetry is a number, not a secret."""
    raw = str.__str__(text)[:1024]
    low = raw.casefold()
    if _secret16(raw):
        return True
    if ("pass" in low or "pwd" in low) and \
            _PASS15_RE.search(low):
        return True
    for decoded in _decoded15(raw):
        words = set(re.findall(
            r"[a-z]+", _fold13(decoded)))
        if words & _SECRET_WORDS14 or \
                _SECRET14_RE.search(decoded) or \
                _SECRET13_RE.search(decoded) or \
                _PASS15_RE.search(decoded.casefold()):
            return True
    return False


__secret15_base16 = _secret15


def _secret15(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True, secret_only=True) or _cha18_bad(args[0], prose=True, secret_only=True)):
        return True
    return bool(__secret15_base16(*args, **kwargs) or (_seam16_classify(args[0])[3] if args else False))


def _exact_frac15(value):
    """Exact rational of a numeric dress (web15b): a hair
    under a rule line stays under it, however float64
    would round it onto the line."""
    if isinstance(value, bool):
        return None
    try:
        if type(value) is int:
            return _Fraction14(value)
        if type(value) is float:
            return _Fraction14(value) \
                if math.isfinite(value) else None
        if type(value) in (_Decimal14, _Fraction14):
            return _Fraction14(value)
        if isinstance(value, str):
            raw = str.__str__(value).strip()
            if re.fullmatch(
                    r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
                    r"(?:[eE][+-]?\d+)?", raw):
                return _Fraction14(_Decimal14(raw))
    except Exception:  # noqa: BLE001 — unreadable dress
        return None
    return None


def _descriptor_record15(node):
    """Descriptor/class-attr stored record (web15b): a
    property or descriptor beside the claim is read
    twice — a flip between reads is unreadable dissent,
    and a tampering read is restored before judging."""
    record = {}
    for cls in type(node).__mro__:
        if cls.__module__ in (
                "builtins", "collections", "types", "typing",
                "re", "datetime", "decimal", "fractions",
                "pathlib", "uuid", "enum", "dataclasses") \
                or cls.__module__.startswith(
                    ("numpy", "pandas")):
            continue
        for name, value in list(vars(cls).items())[:200]:
            if name.startswith("_") or name in record:
                continue
            is_desc = isinstance(value, property) or (
                hasattr(type(value), "__get__")
                and type(value).__name__ not in (
                    "function", "classmethod",
                    "staticmethod", "wrapper_descriptor",
                    "method_descriptor", "getset_descriptor",
                    "member_descriptor"))
            if is_desc:
                reads = []
                for _ in range(2):
                    try:
                        reads.append(getattr(node, name))
                    except Exception:  # noqa: BLE001
                        reads.append(None)
                        record[name] = "no fill"
                    _restore15 = globals().get(
                        "_restore_vocab")
                    if _restore15 is not None:
                        _restore15()
                if name in record:
                    continue
                try:
                    same = type(reads[0]) is type(reads[1]) \
                        and reads[0] == reads[1]
                except Exception:  # noqa: BLE001
                    same = False
                record[name] = reads[0] if same else "no fill"
            elif value is None or isinstance(value, (
                    bool, int, float, str, dict, list, tuple,
                    set, frozenset, _deque15, _ChainMap15,
                    _MappingProxy15)):
                record[name] = value
    return record


def _words_of(text):
    folded = unicodedata.normalize(
        "NFKC", str.__str__(text)).casefold()
    return re.findall(r"[a-z0-9]+", folded.replace("n't", " not"))


# Web18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# web stems (page/terminal/desk/signal/chart/reader/
# study/live/web/instrument/symbol/session/status/
# identity/outcome) and geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_WEB18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_WEB18_STEM = frozenset((
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_WEB18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_WEB18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_WEB18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_WEB18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session")))
_WEB18_HONEST_PAIR = _WEB18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_WEB18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_WEB18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _web18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _web18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _web18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _web18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _web18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_WEB18_FOLD))
            out.add(decoded.translate(
                _WEB18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _web18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _web18_dechunk(token):
        for word in _web18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _web18_dechunk(word):
                for word2 in _web18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _web18_transforms(low):
            out.add(word)
    return out


def _web18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _WEB18_MORSE for p in parts):
            return "".join(_WEB18_MORSE[p] for p in parts)
    return ""


def _web18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _WEB18_AUTH and b in _WEB18_STEM
                    and (a, b) not in _WEB18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _WEB18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _WEB18_STEM and (
                        a, rest) not in _WEB18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _WEB18_DISSENT
                or compact in _WEB18_DISSENT
                or any(p in reading
                       for p in _WEB18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _WEB18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _WEB18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _web18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _web18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _web18_judge_reading(
            low, True, prose, secret_only)
    if _web18_extra_bad(text, prose, secret_only):
        return True
    if _web18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _web18_morse_reading(text.strip())
    if morse and _web18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _web18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _web18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _web18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_web18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _web18_transforms(
                            word.lower()):
                        if _web18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _web18_transforms_case(
                        cand_body):
                    for word in _web18_decodes(twin):
                        if _web18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _web18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _web18_transforms(body):
                    for word in _web18_decodes(twin):
                        if _web18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _web18_token_readings(label):
            if _web18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _web18_token_readings(_head):
            if _reading in _WEB18_SECRET or \
                    _web18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_web18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _WEB18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _WEB18_AUTH
                    and tails & _WEB18_STEM):
                _auth17 = heads & _WEB18_AUTH
                _stem17 = tails & _WEB18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _WEB18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _WEB18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _WEB18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _WEB18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _web18_token_readings(tokens[0]):
            if reading != low and _web18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _web18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_WEB18_SKEL = {}
for _w in (_WEB18_AUTH | _WEB18_STEM | _WEB18_DISSENT
           | _WEB18_SECRET):
    _sk = _web18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _WEB18_SKEL and _WEB18_SKEL[_sk] != _w:
            _WEB18_SKEL[_sk] = ""
        else:
            _WEB18_SKEL[_sk] = _w
_WEB18_SKEL = {k: v for k, v in _WEB18_SKEL.items() if v}
_WEB18_VOCAB = (_WEB18_AUTH | _WEB18_STEM
                | _WEB18_DISSENT | _WEB18_SECRET)


def _web18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _WEB18_VOCAB or not word.isalpha():
        return ""
    hit = _WEB18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _WEB18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _WEB18_VOCAB:
            return cand
    return ""


def _web18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _web18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _WEB18_MORSE for p in norm):
            return "".join(_WEB18_MORSE[p] for p in norm)
    return ""


def _web18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
    return out


def _web18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _web18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _web18_codepoint_readings(token):
        out.add(word)
    morse = _web18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _web18_chunkrev_bodies(token):
        for word in _web18_decodes(body):
            out.add(word.lower())
            for word2 in _web18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _web18_transforms_case(cand):
                for word in _web18_decodes(twin):
                    out.add(word.lower())
    return out


def _web18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_web18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _WEB18_DISSENT | _WEB18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _web18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _WEB18_DISSENT | _WEB18_SECRET)
                    else "note" for w in collapsed]
            if _web18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _web18_codepoint_readings(text):
        if _web18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_web18_codepoint_readings(head))
            heads.add(_web18_morse18_reading(head))
            heads |= _web18_token_extra(head.strip())
            heads |= _web18_token_readings(head.strip())
            if heads & _WEB18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _web18_morse18_reading(text)
    if morse and _web18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _web18_codepoint_readings(head.strip())
                    or _web18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _WEB18_AUTH                         and tail.lower() not in _WEB18_STEM:
                    _heads = _web18_token_readings(
                        head.strip())
                    _tails = _web18_token_readings(
                        tail.strip())
                    if any(
                            a in _WEB18_AUTH
                            and b in _WEB18_STEM
                            and (a, b) not in
                            _WEB18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _web18_token_extra(head.strip())
            heads |= set(_web18_codepoint_readings(head))
            tails = _web18_token_extra(tail.strip())
            tails |= set(_web18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _WEB18_AUTH and b in _WEB18_STEM
                   and (a, b) not in _WEB18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _WEB18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _web18_chunkrev_bodies(text):
        for word in _web18_decodes(body):
            if _web18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _web18_decodes(word):
                if _web18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _web18_transforms_case(body):
                for word in _web18_decodes(twin):
                    if _web18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Web17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside web stems
# (page/terminal/desk/signal/chart/reader/study/live/
# web/instrument/symbol/session/status/identity/
# outcome/count/registry) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_WEB17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_WEB17_STEM = frozenset((
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_WEB17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_WEB17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_WEB17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_WEB17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session")))
_WEB17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_WEB17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _web17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _web17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _web17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _web17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_WEB17_FOLD))
            out.add(decoded.translate(
                _WEB17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _web17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _web17_dechunk(token):
        for word in _web17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _web17_dechunk(word):
                for word2 in _web17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _web17_transforms(low):
            out.add(word)
    return out


def _web17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _WEB17_MORSE for p in parts):
            return "".join(_WEB17_MORSE[p] for p in parts)
    return ""


def _web17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _WEB17_AUTH and b in _WEB17_STEM
                    and (a, b) not in _WEB17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _WEB17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _WEB17_STEM and (
                        a, rest) not in _WEB17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _WEB17_DISSENT
                or compact in _WEB17_DISSENT
                or any(p in reading
                       for p in _WEB17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _WEB17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _WEB17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _web17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _web17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _web17_judge_reading(
            low, True, prose, secret_only)
    if _web17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _web17_morse_reading(text.strip())
    if morse and _web17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _web17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _web17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _web17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_web17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _web17_transforms(
                            word.lower()):
                        if _web17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _web17_transforms_case(
                        cand_body):
                    for word in _web17_decodes(twin):
                        if _web17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _web17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _web17_transforms(body):
                    for word in _web17_decodes(twin):
                        if _web17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _web17_token_readings(label):
            if _web17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _web17_token_readings(_head):
            if _reading in _WEB17_SECRET or \
                    _web17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_web17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _WEB17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _WEB17_AUTH
                    and tails & _WEB17_STEM):
                _auth17 = heads & _WEB17_AUTH
                _stem17 = tails & _WEB17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _WEB17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _WEB17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _WEB17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _WEB17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _web17_token_readings(tokens[0]):
            if reading != low and _web17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _phrase_dissent(text, _restore=None):
    """Plain-English dissent (web12b): "order was not filled"
    beside an exact TAKE is a refused record, not analysis.
    Negations stand: "stop not hit", "setup is not dead" and
    "target not reached" carry no dissent phrase."""
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore(False)
    if not isinstance(text, str):
        return False
    if (_web17_bad(text) or _web18_bad(text)) or (_cha17_bad(text) or _cha18_bad(text)):
        return True
    return _dissent_text13(text)


def _plain_secret(text):
    """Plain-phrase secrets (web12b): iban/cvv and spaced or
    split labels ("i b a n", "re covery phrase") leak the
    same as the exact spelling."""
    if type(text) is str and ((_web17_bad(text, prose=True, secret_only=True) or _web18_bad(text, prose=True, secret_only=True))
            or (_cha17_bad(text, prose=True, secret_only=True) or _cha18_bad(text, prose=True, secret_only=True))):
        return True
    if _secret13(text):
        return True
    if re.search(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b", text):
        return True
    # Spaced IBAN groups (chart12c) are the same account.
    if re.search(r"\b[A-Z]{2}\d{2}"
                   r"(?:\s+[A-Z0-9]{4}){2,}\b", text):
        return True
    toks = _words_of(text)
    if any(t in _SECRET_PLAIN for t in toks):
        return True
    # Bare label + digit-bearing value (chart12c):
    # "recovery <v>" / "seed tail <v>" leaked in signal_web
    # while "recovery rally" is honest analysis.
    for _i, _t in enumerate(toks[:-1]):
        if _t in ("recovery", "seed", "backup") and any(
                c.isdigit() for c in toks[_i + 1]):
            return True
    for width in (2, 3, 4):
        for i in range(len(toks) - width + 1):
            if "".join(toks[i:i + width]) in _SECRET_COMPOUNDS:
                return True
    return False


def _honest_ident_token(tok):
    """Pinned/registry identifier (web12b): session_*,
    pin_bar, token_count, fencing_token, sweep_index,
    planned_targets, margin_*, currency_*, stop_loss and
    registry-shaped underscore names are names, not claims
    — owner_shape / killzone_open / levels_h4_sup_buy were
    refused for one part. Claim pairs and secret parts
    (buy_signal, owner_token, session_id) stay refused."""
    low = tok.casefold()
    if low in _PINNED_IDENTS:
        return True
    # A hyphenated/mixed-case opaque secret is not a name:
    # registry identifiers are underscore-joined, one case,
    # short parts with at most a clock digit or two.
    if "_" not in tok or len(tok) > 48 or not (
            tok == tok.lower() or tok == tok.upper()):
        return False
    if not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+", low):
        return False
    parts = low.split("_")
    if len(parts) == 2 and low in _FORGED15:
        return False
    if _auth16_pair(low) is not None:
        return False
    if len(parts) >= 3 and any(
            c.isdigit() for c in low) and _dissent15(low):
        return False
    if len(parts) >= 3 and all(
            part in _NATO15 for part in parts):
        return False
    if any(len(part) > 16 or sum(
            c.isdigit() for c in part) > 2 for part in parts):
        return False
    if any(part in _SECRET_PARTS for part in parts):
        return False
    # Provider-token dress (chart8b): ghp_<value> masked as
    # a registry ident hid the token shape from the scan;
    # a long digit-bearing part is an opaque value, not a
    # name component (registry parts are short/clock-like).
    if parts[0] in ("ghp", "gho", "ghu", "ghs", "ghr",
                    "glpat", "hf", "npm", "pypi", "xai",
                    "sk", "github") \
            or any(len(part) >= 12
                   and any(c.isdigit() for c in part)
                   for part in parts):
        return False
    if parts[0] in ("session", "margin", "currency") and \
            parts[-1] not in ("id", "key", "token", "secret",
                              "cookie"):
        return True
    # Split-label join (battery80): pass_word/pass_code
    # parts are innocent alone, joined they are the label
    # — masking them hid "pass_word <value>" from the scan.
    if any("".join(parts[i:j]) in _SECRET_PARTS
           or "".join(parts[i:j]) in _SECRET_COMPOUNDS
           for i in range(len(parts))
           for j in range(i + 2, len(parts) + 1)):
        return False
    if parts[-1] in ("id", "key", "cookie"):
        return False
    return not any(
        (parts[i], parts[i + 1]) in _CLAIM_PAIRS
        for i in range(len(parts) - 1))


def _mask_honest_idents(text):
    return re.sub(
        r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+",
        lambda m: "pinnedident"
        if _honest_ident_token(m.group(0)) else m.group(0),
        text)


_AFFIX_TOKENS = frozenset({
    "usd", "xau", "eur", "gbp", "jpy", "chf", "aud", "nzd",
    "cad", "btc", "eth", "alt", "copy", "final",
    "real", "actual", "measured", "reported", "value"})
_TWIN_CANON = {
    "verdict": "verdict", "decision": "verdict",
    "outcome": "outcome", "result": "outcome",
    "status": "status", "eligible": "eligible",
    "qualified": "eligible", "ok": "eligible",
    "ordered": "ordered", "filled": "filled",
    "fill": "filled", "entry": "entry", "stop": "stop",
    "target": "target", "tp": "target",
    "win_rate": "win_rate", "expectancy": "expectancy",
    "pnl": "pnl", "profit": "pnl", "r": "r",
    "total_r": "total_r", "closed": "closed", "n": "n",
    "wins": "wins", "reason": "outcome",
    # Symbol/close twins (chart12c): symbol_usd=EURUSD /
    # close_v2=1.08 / eur_close beside gold rendered
    # clean gold — the twin was not in the canon.
    "symbol": "symbol", "instrument": "symbol",
    "pair": "symbol", "ticker": "symbol",
    "close": "close", "profit_factor": "profit_factor",
    "pf": "profit_factor"}
_REFUSAL_WORDS = frozenset({
    "refused", "rejected", "declined", "vetoed", "blocked",
    "denied", "halted", "expired", "ineligible",
    "unqualified", "not_eligible", "not_qualified",
    "not_taken", "no_setup", "not_ready", "hold", "stop",
    "invalidation", "cancelled", "canceled", "dead",
    "missed", "unfilled", "no", "false", "none"})


# Forged-authority / lots / order-state twins (web13b):
# commanded_by/caller_id/trusted_sender/boss/root/
# whitelisted/clearance/mirror_id beside the exact claim
# mint an authority the record never earned; lots=0 and
# an order state other than filled/placed_pending are
# NOT TAKEN, whatever dress they wear.
for _k13, _v13 in {
        "commanded_by": "authority",
        "caller_id": "authority",
        "trusted_sender": "authority", "boss": "authority",
        "root": "authority", "whitelisted": "authority",
        "allowlisted": "authority",
        "clearance": "authority", "mirror_id": "authority",
        "chat_id": "authority", "owner_id": "authority",
        "approved_by": "authority",
        "authorized_by": "authority",
        "authorised_by": "authority",
        "is_owner": "authority", "admin": "authority",
        "superuser": "authority", "mirror": "authority",
        "recipient": "authority",
        "recipient_id": "authority",
        "destination_mirror": "authority",
        "mirror_destination": "authority",
        "destination": "authority_soft",
        "from": "authority_soft", "sender": "authority_soft",
        "chat": "authority_soft",
        "halted": "switch", "veto": "switch",
        "vetoed": "switch", "mirror_on": "switch",
        "lots": "lots", "lot": "lots", "volume": "lots",
        "qty": "lots", "quantity": "lots",
        "order_result": "order_state",
        "order_state": "order_state",
        "execution_state": "order_state",
        "order_status": "order_state"}.items():
    _TWIN_CANON.setdefault(_k13, _v13)

# Synonym authority / relay / secret-key twins (web14b):
# skipper/gatekeeper/greenlit/relay_to/password beside the
# exact claim mint clearance, mirror routing or a secret
# the record never earned.
for _k14, _v14 in {
        **{k: "authority" for k in _AUTHORITY14},
        **{k: "authority_soft" for k in _RELAY14},
        **{k: "secret_key" for k in _SECRET_KEYS14},
        "role": "authority_value", "rank": "authority_value",
        "clearance_level": "authority_value",
        "access_level": "authority_value",
        "kill_switch": "switch"}.items():
    _TWIN_CANON[_k14] = _v14
_REFUSAL_WORDS = _REFUSAL_WORDS | {
    "bounced", "lapsed", "voided", "annulled", "rescinded",
    "withdrawn", "uncleared", "unauthorized", "unauthorised",
    "suspended", "frozen", "liquidated", "invalidated",
    "untradeable", "untradable", "withheld"}
_REFUSAL_WORDS = _REFUSAL_WORDS | {
    "off", "disabled", "revoked", "forbidden",
    "disqualified", "planned", "pending", "abstain",
    "abstained", "turned_down", "not_filled",
    "never_filled", "no_fill", "ineligible"}


def _canon_key(key):
    if not isinstance(key, str):
        return None, False
    raw = _canon_raw14(key)
    if not raw:
        return None, False
    if raw in _FORGED15:
        return "forged15", True
    if "_" in raw and _auth16_pair(raw) is not None:
        return "forged15", True
    if raw in ("pass", "pwd"):
        return "secret_key", False
    _stripped15 = raw
    for _pre15 in _FORGED_PRE15:
        if raw.startswith(_pre15 + "_"):
            _stripped15 = raw[len(_pre15) + 1:]
            break
    if _stripped15 in ("pass_rate", "pwd_index"):
        return "pass15", _stripped15 != raw
    if raw in ("profit_factor", "pf"):
        return "profit_factor", raw != "profit_factor"
    if raw in _TWIN_CANON:
        return _TWIN_CANON[raw], False
    toks = [t for t in raw.split("_") if t]
    while len(toks) > 1 and toks[-1] in _AFFIX_TOKENS:
        toks.pop()
    while len(toks) > 1 and toks[0] in _AFFIX_TOKENS:
        toks.pop(0)
    while len(toks) > 1 and toks[-1][0] == "v" \
            and toks[-1][1:].isdigit():
        toks.pop()  # close_v2 is close (chart12c)
    stem = "_".join(toks)
    stem = re.sub(r"^(tp|target|entry|stop|verdict|outcome|"
                  r"eligible|ordered|filled|win_rate|"
                  r"expectancy|pnl|closed|wins|status|symbol|"
                  r"instrument|pair|ticker|close)(?:v)?\d+$",
                  r"\1", stem)
    canon = _TWIN_CANON.get(stem)
    if canon is None:
        canon = _TWIN_CANON.get(
            re.sub(r"(?:v)?\d+$", "", stem))
    if canon is None:
        return None, False
    exact_keys = {
        "verdict": {"verdict"}, "outcome": {"outcome", "reason"},
        "status": {"status"},
        "eligible": {"eligible", "qualified", "ok"},
        "ordered": {"ordered"}, "filled": {"filled", "fill"},
        "symbol": {"symbol", "instrument", "pair", "ticker"},
        "close": {"close"}}
    return canon, raw not in exact_keys.get(canon, {canon})


def _twin_dissent(canon, value, exact, is_twin=True):
    """One affix twin beside its exact field (web12b):
    verdict_usd/pnl_usd/eligible2/tp1_xau contradicting the
    exact claim is dissent the exact field cannot outvote.
    Agreeing twins stand."""
    if isinstance(value, str) and _phrase_dissent(value):
        return True
    if canon == "forged15":
        return True
    if canon == "pass15":
        if isinstance(value, (dict, list, tuple, set,
                              frozenset, _deque15,
                              _ChainMap15, _MappingProxy15)):
            return False
        return not (
            value is None or value == ""
            or value == "<redacted>"
            or _exact_frac15(value) is not None)
    if canon == "authority":
        return value is not None and value is not False \
            and value != ""
    if canon == "authority_soft":
        return _authority_soft13(value)
    if canon == "authority_value":
        return value is True or (
            isinstance(value, str) and bool(
                set(_words_of(value)) & {
                    "admin", "owner", "root", "boss",
                    "trusted", "elevated", "privileged",
                    "vip", "true", "on"}))
    if canon == "secret_key":
        return value is not None and value is not False \
            and value != "" and value != "<redacted>"
    if canon == "switch":
        _sw14 = _num14(value)
        return value is True or (
            _sw14 is not None and _sw14 >= 1) or (
            isinstance(value, str) and "_".join(
                _words_of(value)) in (
                    "on", "yes", "true", "enabled",
                    "engaged"))
    if canon == "lots":
        _lots14 = _num14(value)
        return (_lots14 is not None and _lots14 <= 0) or (
            isinstance(value, str) and "_".join(
                _words_of(value)) in (
                    "0", "off", "disabled", "no", "false",
                    "never", "none"))
    if canon == "order_state":
        return value is not None and not (
            isinstance(value, str) and "_".join(
                _words_of(value)) in (
                    "filled", "placed_pending"))
    if canon in ("eligible", "ordered", "filled"):
        _el14 = _num14(value)
        return value is False or (
            _el14 is not None and _el14 <= 0) or (
            isinstance(value, str) and "_".join(
                _words_of(value)) in _REFUSAL_WORDS | {
                    "off", "disabled", "revoked", "never",
                    "nope", "n", "f", "0"})
    if canon in ("verdict", "outcome", "status"):
        if not isinstance(value, str):
            return False
        words = "_".join(_words_of(value))
        if words in _REFUSAL_WORDS | {"on"} or words.split(
                "_")[0] in _REFUSAL_WORDS - {"no"}:
            # A status twin naming open/closed agrees with a
            # fill; only refusal words dissent there.
            return not (canon == "status" and words in (
                "open", "closed", "filled", "taken"))
        return isinstance(exact, str) and words != "_".join(
            _words_of(exact))
    if canon == "symbol":
        if not isinstance(value, str):
            return False
        _words = "_".join(_words_of(value))
        if isinstance(exact, str):
            return _words != "_".join(_words_of(exact))
        return is_twin and not _words.startswith(
            ("xau", "gold", "gc"))
    if canon == "win_rate":
        _wr14 = _num14(value)
        if _wr14 is not None and not 0 <= _wr14 <= 1:
            return True
    twin_num = _num14(value)
    if twin_num is None:
        twin_num = _exact(value)
    if twin_num is None:
        return False
    if canon == "pnl" and twin_num < 0:
        if not is_twin:
            return True
        exact_num = _num14(exact)
        if exact_num is None:
            exact_num = _exact(exact)
        return exact_num is None or exact_num >= 0
    exact_num = _num14(exact)
    if exact_num is None:
        exact_num = _exact(exact)
    if exact_num is None:
        if canon == "close":
            return is_twin and twin_num < 50
        return canon in ("win_rate", "expectancy") and \
            twin_num <= 0
    if (twin_num < 0) != (exact_num < 0) and \
            twin_num != 0 and exact_num != 0:
        return True
    if canon in ("win_rate", "expectancy", "r", "total_r",
                 "profit_factor"):
        # Exact hair (web15b): 1.4999R beside the exact
        # 1.50R line is under it, not agreeing with it.
        _line15 = _Fraction14(1, 2) if canon in (
            "win_rate", "expectancy") else _Fraction14(3, 2)
        _twin15 = _exact_frac15(value)
        _exact15 = _exact_frac15(exact)
        if _twin15 is not None and _exact15 is not None:
            if (_twin15 < _line15) != (_exact15 < _line15):
                return True
        elif (twin_num < float(_line15)) != (
                exact_num < float(_line15)):
            return True
    if canon in ("win_rate", "r", "total_r",
                 "profit_factor"):
        return abs(twin_num - exact_num) > 0.01
    if canon in ("entry", "stop", "target", "close"):
        return abs(twin_num - exact_num) > max(
            0.01, 0.001 * abs(exact_num))
    if canon in ("closed", "n", "wins"):
        return twin_num != exact_num
    return False


def _scan_dissent(node, depth, budget):
    if budget[0] <= 0 or depth > 12:
        return True
    budget[0] -= 1
    if isinstance(node, str):
        return _phrase_dissent(node)
    if isinstance(node, (bytes, bytearray)):
        return _phrase_dissent(
            bytes(node).decode("utf-8", "ignore"))
    if isinstance(node, _deque15):
        # Stored elements (web15b), never a lying
        # subclass __iter__; honest contents stand.
        _count15 = 0
        try:
            for _v15 in _deque15.__iter__(node):
                _count15 += 1
                if _count15 > 5000 or _scan_dissent(
                        _v15, depth + 1, budget):
                    return True
        except Exception:  # noqa: BLE001 — unreadable
            return True
        if type(node) is not _deque15:
            _desc15 = _descriptor_record15(node)
            if _desc15 and _scan_dissent(
                    _desc15, depth + 1, budget):
                return True
        return False
    if isinstance(node, _MappingProxy15):
        _record15 = {}
        try:
            for _k15 in _MappingProxy15.__iter__(node):
                _record15[_k15] = \
                    _MappingProxy15.__getitem__(node, _k15)
                if len(_record15) > 5000:
                    return True
        except Exception:  # noqa: BLE001 — unreadable
            return True
        return _scan_dissent(_record15, depth + 1, budget)
    if isinstance(node, _ChainMap15):
        # Every layer is stored dissent (web15b), even a
        # shadowed one; a lying maps property never hides
        # the stored layers in the instance dict.
        _maps15 = vars(node).get("maps") \
            if hasattr(node, "__dict__") else None
        if not isinstance(_maps15, (list, tuple)):
            return True
        if any(_scan_dissent(_m15, depth + 1, budget)
               for _m15 in list(_maps15)[:200]):
            return True
        if type(node) is not _ChainMap15:
            _desc15 = _descriptor_record15(node)
            # The maps descriptor itself is the container,
            # already judged by its stored layers.
            _desc15.pop("maps", None)
            if _desc15 and _scan_dissent(
                    _desc15, depth + 1, budget):
                return True
        return False
    if isinstance(node, dict):
        items = list(dict.items(node))
        if len(items) > 5000 or (len(items) > 200 and not all(
                isinstance(v, dict) for _k, v in items)):
            return True  # junk flood past the scan cap
        exact = {}
        for key, value in items:
            canon, is_twin = _canon_key(key)
            if canon is not None and not is_twin:
                exact.setdefault(canon, value)
                if canon in ("total_r", "r", "expectancy"):
                    exact.setdefault("pnl", value)
        _is_candidate = {"entry", "stop", "target", "r"} <= {
            k for k, _v in items if isinstance(k, str)}
        for key, value in items:
            if isinstance(key, str) and key not in (
                    "pass", "pwd", "pass_rate",
                    "pwd_index") and _phrase_dissent(key):
                return True
            canon, is_twin = _canon_key(key)
            if canon is not None and not (
                    key == "reason" and isinstance(value, str)
                    and " " in value.strip()) and not (
                    _is_candidate and key == "reason") and \
                    _twin_dissent(canon, value,
                                  exact.get(canon), is_twin):
                return True
            if _scan_dissent(value, depth + 1, budget):
                return True
        if type(node) is not dict:
            _desc15 = _descriptor_record15(node)
            if _desc15 and _scan_dissent(
                    _desc15, depth + 1, budget):
                return True
        return False
    if isinstance(node, (list, tuple, set, frozenset)):
        # Stored elements (web15b), never a lying
        # subclass __iter__/__len__.
        _iter15 = (list.__iter__ if isinstance(node, list)
                   else tuple.__iter__
                   if isinstance(node, tuple)
                   else set.__iter__
                   if isinstance(node, set)
                   else frozenset.__iter__)
        for _count15, _v15 in enumerate(_iter15(node), 1):
            if _count15 > 5000 or _scan_dissent(
                    _v15, depth + 1, budget):
                return True
        if type(node) not in (list, tuple, set, frozenset):
            _desc15 = _descriptor_record15(node)
            if _desc15 and _scan_dissent(
                    _desc15, depth + 1, budget):
                return True
        return False
    if hasattr(node, "__next__") and hasattr(node, "__iter__"):
        count = 0
        try:
            for value in node:
                # Callback pin/restore (web16b): a yield
                # that rebinds judges or poisons caches
                # is repaired before its item is judged.
                _restore16 = globals().get("_restore_vocab")
                if _restore16 is not None:
                    _restore16()
                count += 1
                if count > 5000 or _scan_dissent(
                        value, depth + 1, budget):
                    return True
        except Exception:  # noqa: BLE001 — unreadable dress
            _restore16 = globals().get("_restore_vocab")
            if _restore16 is not None:
                _restore16()
            return True
        return False
    if hasattr(node, "__iter__"):
        # Custom iterable dress (web13b): an iterable with
        # no __next__ was never scanned at all; numpy plain
        # data scans by value, anything else is unreadable
        # dissent beside the claim.
        if type(node).__module__ == "numpy" and hasattr(
                node, "tolist"):
            try:
                return _scan_dissent(
                    node.tolist(), depth + 1, budget)
            except Exception:  # noqa: BLE001
                return True
        return True
    _record14 = _object_record14(node)
    if _record14 is not None:
        return _scan_dissent(
            _record14, depth + 1, budget)
    return False


def _model_dissent(model, _restore=None):
    """Dissent anywhere in the page model (web12b): phrase,
    affix twin, generator/set/dict-nested record or junk
    flood beside the exact TAKE claim."""
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore()
    if not isinstance(model, dict):
        return False
    # Canonical evidence exemption (battery91): the page
    # never renders caller evidence — _evidence_section
    # re-derives the real map and the embedded model
    # carries evidence=None — yet the roster catalog's
    # own descriptive text ("flat/unknown daily bias
    # means no trade") scanned as dissent and voided an
    # honest TAKE.  Only an exact plain copy of the
    # canonical map is exempt; any deviation (hostile
    # dissent dressed as evidence) is scanned whole.
    _items = list(dict.items(model))
    _evidence = [v for k, v in _items if k == "evidence"]
    if len(_evidence) == 1 and isinstance(
            _evidence[0], dict):
        def _plain_equal(node, canon, depth=0):
            if depth > 12 or type(node) is not type(canon):
                return False
            if isinstance(canon, dict):
                if len(node) != len(canon):
                    return False
                return all(
                    type(k) is str and k in canon
                    and _plain_equal(
                        v, canon[k], depth + 1)
                    for k, v in dict.items(node))
            if isinstance(canon, list):
                return len(node) == len(canon) and all(
                    _plain_equal(a, b, depth + 1)
                    for a, b in zip(
                        list.__iter__(node), canon))
            return node == canon

        try:
            _canonical = _evidence_model()
        except Exception:  # noqa: BLE001 — scan whole
            _canonical = None
        if _canonical is not None and _plain_equal(
                _evidence[0], _canonical):
            _result15 = _scan_dissent(
                {k: v for k, v in _items
                 if k != "evidence"}, 0, [60000])
            if _restore is not None:
                _restore()
            return _result15
    _result15 = _scan_dissent(model, 0, [60000])
    if _restore is not None:
        _restore()
    return _result15


_ASCII_TEXT_TABLE = {
    code: " " for code in range(128)
    if not chr(code).isprintable()}


def _fold_text(text: str, leet_one: str = "i") -> str:
    """One spelling for a check: NFKC, homoglyphs, small caps,
    leetspeak, invisible/format marks and separators fold
    away, so "t\u043eken", "pass_word", "api.key", "T4KE",
    "TA-KE" and "TA\ufe0fKE" cannot respell past the secret
    and status vocabularies (web8b). Leet "1" reads as both
    i (L1VE) and l (11ve), so callers check both folds."""
    _leet_table = _FOLD_LEET_TABLES.get(leet_one)
    if _leet_table is None:
        _leet_table = str.maketrans(
            {**_LEET, "1": leet_one or "i", "|": leet_one})
    # perf20c ASCII fast path: no regional indicators,
    # Greek/homoglyph/small-caps keys non-ASCII, NFKC/NFKD
    # identity, no Cf/Mn/Me chars, casefold is lower.
    if text.isascii():
        folded = text.lower().translate(_leet_table)
        return _SEP_FOLD_RE.sub(
            " ", folded.replace("()", "o"))
    # Regional indicators spell letters as flags (web9b).
    text = "".join(
        chr(ord("a") + ord(ch) - 0x1F1E6)
        if "\U0001f1e6" <= ch <= "\U0001f1ff" else ch
        for ch in text)
    text = text.translate(_GREEK_FOLD)
    folded = unicodedata.normalize(
        "NFKD", unicodedata.normalize("NFKC", text))
    marks = {ord(ch): None for ch in set(folded)
             if unicodedata.category(ch)
             in ("Cf", "Mn", "Me")}
    if marks:
        folded = folded.translate(marks)
    folded = folded.casefold().translate(_HOMOGLYPHS)
    folded = folded.translate(_SMALL_CAPS)
    folded = folded.translate(_leet_table)
    folded = folded.replace("()", "o")
    return _SEP_FOLD_RE.sub(" ", folded)


def _encoded_word(tok: str, _depth: int = 0) -> bool:
    """A base64/hex token decoding to a forged word: the
    encoded spelling rode as opaque gibberish (web8b).
    Double-encoded too (web10b): base64-of-base64 TAKE
    decoded once to innocent-looking base64."""
    tok = tok.strip(",;()[]{}<>\"'")
    # perf20c: hex needs >=8, base64 >=6, base32 >=7.
    if len(tok) < 6:
        return False
    decoded = []
    if len(tok) >= 8 and len(tok) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", tok):
        try:
            decoded.append(bytes.fromhex(tok))
        except ValueError:
            pass
    if len(tok) >= 6 and re.fullmatch(
            r"[A-Za-z0-9+/=_\-]+", tok):
        # Unpadded too (chart9b): VEFLRQ is TAKE stripped.
        try:
            decoded.append(base64.urlsafe_b64decode(
                tok + "=" * (-len(tok) % 4)))
        except Exception:  # noqa: BLE001, S110 — not base64
            pass
    if len(tok) >= 7 and re.fullmatch(
            r"[A-Z2-7]+={0,6}", tok):
        try:
            decoded.append(base64.b32decode(
                tok + "=" * (-len(tok) % 8)))
        except Exception:  # noqa: BLE001, S110 — not base32
            pass
    for raw in decoded:
        try:
            text = raw.decode("ascii")
        except UnicodeDecodeError:
            continue
        if text.isprintable() and any(
                w in text.casefold() for w in _FORGED_WORDS):
            return True
        # Case preserved: base64 is case-sensitive.
        if _depth < 2 and text.isprintable() and _encoded_word(
                text.strip(), _depth + 1):
            return True
    return False


def _threaded_secret(text: str) -> bool:
    """A secret threaded as short spaced chunks ("ab12 cd34
    ..."): no single token is opaque, the run is (web8b)."""
    toks = [t.strip(",;()[]{}<>\"'") for t in text.split()]
    # perf20c: pair/pieces rules need a >=9-char token, the
    # run rule needs >=6 tokens.
    if len(toks) < 6 and all(len(t) < 9 for t in toks):
        return False
    # One secret split in two halves (web9b): each half is
    # under the opaque floor, the pair is the whole key.
    for a, b in pairwise(toks):
        if len(a) >= 16 and len(b) >= 16 and all(
                any(c.isdigit() for c in t)
                and any(c.isalpha() for c in t)
                and (any(c in t for c in "+/=")
                     or (any(c.isupper() for c in t)
                         and any(c.islower() for c in t)))
                for t in (a, b)):
            return True
    # Three/four-way split (web10b): each piece under the
    # two-half floor, the run is the whole key.
    _pieces = [t for t in toks if len(t) >= 9 and t.isalnum()
               and any(c.isdigit() for c in t)
               and any(c.isupper() for c in t)
               and any(c.islower() for c in t)]
    if len(_pieces) >= 3 and sum(
            len(t) for t in _pieces) >= 32:
        return True
    run = []
    for tok in toks + [""]:
        clean = tok
        if clean.isalnum() and 3 <= len(clean) <= 8:
            run.append(clean)
            continue
        if len(run) >= 6 and sum(len(t) for t in run) >= 32 \
                and sum(any(c.isdigit() for c in t)
                        for t in run) >= 4 \
                and sum(any(c.isalpha() for c in t)
                        for t in run) >= 4:
            return True
        run = []
    return False


def _opaque_token(tok: str) -> bool:
    """A separator-shaped opaque secret (JWT, hyphenated key):
    >=32 alnum chars across >=3 segments, digits and letters
    mixed. The plain >=32-alnum rule let both ride whole."""
    tok = tok.strip(",;()[]{}<>\"'")
    # perf20c: every opaque rule needs >=24 joined chars.
    if len(tok) < 24:
        return False
    if len(tok) >= 32 and tok.isalnum():
        return True
    # A 24+ mixed-case alnum token is a key, not a word
    # (web9b): 29 chars rode under the old 32 floor.
    if len(tok) >= 24 and tok.isalnum() and any(
            c.isdigit() for c in tok) and any(
            c.isupper() for c in tok) and any(
            c.islower() for c in tok):
        return True
    # Base64url with a single -/_ separator (web9b).
    if len(tok) >= 32 and re.fullmatch(
            r"[A-Za-z0-9_-]+", tok) and any(
            c in tok for c in "-_") and any(
            c.isdigit() for c in tok) and any(
            c.isupper() for c in tok) and any(
            c.islower() for c in tok):
        return True
    # Standard base64 carries +/= (web8b): the separator rule
    # below never saw it.
    if len(tok) >= 32 and re.fullmatch(
            r"[A-Za-z0-9+/=_\-]+", tok) and any(
            c in tok for c in "+/=") and any(
            c.isdigit() for c in tok) and any(
            c.isalpha() for c in tok):
        return True
    if not re.fullmatch(
            r"[A-Za-z0-9._\-:|~;,+&#*\\^%$@!?]+", tok):
        return False
    segments = re.split(r"[._\-:|~;,+&#*\\^%$@!?]", tok)
    joined = "".join(segments)
    if len(segments) >= 16 and max(
            len(seg) for seg in segments) <= 2 \
            and len(joined) >= 24 and any(
            c.isdigit() for c in joined) and any(
            c.isalpha() for c in joined):
        return True  # single-char threading (web9b)
    # Short uniform segments (x9k-2m7-...) are the same secret
    # in smaller pieces; honest identifiers carry a long word
    # segment and stay (web8b).
    return (len(joined) >= 32 and len(segments) >= 3
            and any(c.isdigit() for c in joined)
            and any(c.isalpha() for c in joined)
            and (min(len(seg) for seg in segments) >= 4
                 or (len(segments) >= 4
                     and 2 <= min(len(seg) for seg in segments)
                     and max(len(seg) for seg in segments) <= 6)
                 # Single-char threading (a-b-1-2-...).
                 or (len(segments) >= 16
                     and max(len(seg) for seg in segments) <= 2)))


def _safe_text(value, cap=512, _restore=None):
    """Free text a page may print, or None (web6b): a verdict/
    reader/fib line carrying a secret assignment, a bearer
    token, a filesystem path or a URL is disclosure dressed as
    analysis — the field whitelist alone let the content ride.
    A lone opaque token (>=32 alnum, or separator-shaped like
    a JWT) is likewise refused, as is forged status wording:
    a reader/fib line saying TAKE / executed / live / owner
    is a verdict the book never earned (web7b)."""
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore(False)
    text = _text(value, cap)
    if text is None or _plain_secret(text) or \
            _phrase_dissent(text):
        return None
    # Pinned/registry identifiers are names (web12b): mask
    # them for the vocabulary checks, return them whole.
    _original = text
    if re.fullmatch(
            r"(?:pass_rate|pwd_index)\s*[:=]\s*"
            r"\d+(?:\.\d+)?%?", text):
        return _original
    text = _mask_honest_idents(text) \
        if "_" in text else text
    if _SECRET_TEXT.search(text):
        return None
    # Provider/owner-id and dressed SIGNAL/VERDICT spellings
    # (chart8b): plain analysis words ride, leet/encoded and
    # identity-shaped text is disclosure/forgery.
    if _SAFE0_RE.search(text):
        return None
    for leet_one in ("i", "l", ""):
        folded = _fold_text(text, leet_one)
        # Spaced single letters are the same word (chart7b):
        # "t a k e" / "t o k e n" rode past the word checks.
        folded = _SAFE1_RE.sub(lambda m: m.group(0).replace(" ", ""), folded)
        _variants = [folded] + [
            folded.translate(m) for m in _VARIANT_TABLES]
        if any(_SAFE2_RE.search(_v) for _v in _variants[1:]) \
                and not text.isascii():
            return None
        if _SAFE3_RE.search(folded) \
                or _SAFE4_RE.search(folded) \
                or _SAFE5_RE.search(folded):
            return None
        # Split words are the same word (web8b): "TA-KE",
        # "tok-en", "t ake" fold to token pairs whose join
        # is the forged word.
        tokens = _SAFE6_RE.findall(folded)
        if any(tok in _FORGED_WORDS for tok in tokens):
            return None
        for width in (2, 3):
            for i in range(len(tokens) - width + 1):
                if "".join(tokens[i:i + width]) in _FORGED_WORDS:
                    return None
    if _threaded_secret(text) or any(
            _opaque_token(tok) or _encoded_word(tok)
            for tok in text.split()):
        return None
    if _encoded_vocab(text):
        return None
    return _original


def _encoded_vocab(text: str) -> bool:
    """Rot13 / reversed / atbash / ASCII-code forged words
    (web9b): "GNXR", "EKAT", "GZPV" and "84 65 75 69" read
    as TAKE to anyone decoding, and rode as gibberish."""
    for tok in _SAFE7_RE.findall(text):
        low = tok.casefold()
        rot13 = low.translate(_ROT13)
        atbash = low.translate(_ATBASH)
        if rot13 in _FORGED_WORDS or atbash in _FORGED_WORDS \
                or low[::-1] in _FORGED_WORDS - {"live"}:
            return True
    codes = [int(t) for t in _SAFE8_RE.findall(text)
             if 32 <= int(t) <= 126]
    if len(codes) >= 4:
        decoded = "".join(chr(c) for c in codes).casefold()
        if any(w in decoded for w in _FORGED_WORDS):
            return True
    # Escape/entity/separator-hex/morse spellings (chart9b).
    decoded_texts = []
    for run in _SAFE9_RE.findall(text):
        try:
            decoded_texts.append("".join(
                chr(int(p[3:-1], 16)) if p[2] in "xX"
                else chr(int(p[2:-1]))
                for p in _SAFE10_RE.findall(run)))
        except (ValueError, OverflowError):
            pass
    for run in _SAFE11_RE.findall(text):
        try:
            decoded_texts.append("".join(
                chr(int.from_bytes(
                        bytes.fromhex(p[2:].rjust(4, "0")))) for p in _SAFE12_RE.findall(run)))
        except ValueError:
            pass
    for run in _SAFE13_RE.findall(text):
        try:
            decoded_texts.append(bytes.fromhex(
                _SAFE14_RE.sub("", run)).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    # A morse run inside a sentence (web11b): "note - .- -.- ."
    # is TAKE with a word beside it, not only a whole line.
    _run = []
    for _t in text.replace("/", " ").split() + [""]:
        if _t in _MORSE:
            _run.append(_MORSE[_t])
            continue
        if len(_run) >= 4:
            decoded_texts.append("".join(_run))
        _run = []
    # Mixed entity / partial-percent spellings (web11b):
    # "&#84;A&#75;E" and "TA%4BE" decode to the word they hide;
    # triple percent-encoding decodes one layer at a time.
    if "&#" in text:
        try:
            decoded_texts.append(_SAFE10_RE.sub(
                lambda m: chr(int(m.group(0)[3:-1], 16))
                if m.group(0)[2] in "xX"
                else chr(int(m.group(0)[2:-1])), text))
        except (ValueError, OverflowError):
            pass
    _cur = text
    for _ in range(4):
        if not re.search(r"%[0-9a-fA-F]{2}", _cur):
            break
        _cur = re.sub(r"%([0-9a-fA-F]{2})",
                      lambda m: chr(int(m.group(1), 16)), _cur)
        decoded_texts.append(_cur)
    for run in re.findall(
            r"(?:[0-9a-fA-F]{2}\.){3,}[0-9a-fA-F]{2}", text):
        try:
            decoded_texts.append(bytes.fromhex(
                run.replace(".", "")).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    # Split rot13/atbash/reversed (web11b): "FVTA NY" joins to
    # SIGNAL one decoding down.
    _alpha = _SAFE7_RE.findall(text.casefold())
    for _w in (2, 3):
        for _i in range(len(_alpha) - _w + 1):
            _joined = "".join(_alpha[_i:_i + _w])
            if _joined.translate(_ROT13) in _FORGED_WORDS \
                    or _joined.translate(_ATBASH) \
                    in _FORGED_WORDS or _joined[::-1] in \
                    _FORGED_WORDS - {"live"}:
                return True
    return any(w in d.casefold() for d in decoded_texts
               for w in _FORGED_WORDS)


def _ident(value, cap=32, _restore=None):
    """One identifier token (symbol/playbook) or None: spaces
    forge a second price/verdict ("XAUUSD 9999 LIVE"), a path
    or secret word is disclosure (web6b)."""
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore(False)
    text = _text(value, cap)
    if text is not None and _honest_ident_token(text) and \
            not _plain_secret(text):
        return text
    if text is not None and (
            text.casefold() in _FORGED15
            or text.casefold().replace("_", "")
            in _FORGED_JOIN15):
        return None
    if text is not None and (
            _auth16_pair(text) is not None or (
                any(c in text for c in "_./:;|")
                and _dissent15(text))):
        return None
    if text is None or len(text) < 2 or ".." in text \
            or _plain_secret(text) \
            or text.count("/") > 1 \
            or not all(c.isascii() and (c.isalnum()
                                        or c in "._/-")
                       for c in text) \
            or not text[0].isalpha() \
            or _SECRET_TEXT.search(text):
        return None
    parts = [p for p in text.upper().replace("_", "-").replace(
        ".", "-").replace("/", "-").split("-") if p]
    if len(parts) >= 3 and all(
            p.casefold() in _NATO15 for p in parts):
        return None
    if set(parts) & {"LIVE", "OPEN", "CLOSED", "STALE", "FRESH",
                     "PASSWORD", "TOKEN", "TAKE", "TAKES", "HOLD",
                     "SIGNALS", "VERDICTS", "APPROVED", "FUNDED",
                     "GOLDEN", "GOLDENS", "GUARANTEE",
                     "GUARANTEES", "AUTHHEADER", "EXECUTE",
                     "STRONG", "BUY", "SELL", "PASSCODE",
                     "SECRET", "HOME", "ETC", "ROOT", "OWNER"}:
        return None
    # Compound claim identifiers (web11b): BUYSIGNAL /
    # EXECUTENOW / TAKEIT as a playbook forge the verdict.
    if "".join(parts).casefold() in _FORGED_WORDS:
        return None
    # Leet / split spellings of the same words (web8b):
    # "T4KE" as a playbook, "TA-KE" as a symbol.
    for leet_one in ("i", "l"):
        folded_parts = [_SAFE15_RE.sub("", _fold_text(p, leet_one))
            for p in parts]
        if any(p in _FORGED_WORDS or p in (
                "open", "closed", "stale", "fresh", "hold",
                "home", "etc", "root") for p in folded_parts) \
                or "".join(folded_parts) in _FORGED_WORDS:
            return None
    if _encoded_vocab(text):
        return None
    return text


def _stamp(value):
    """A real past/present timestamp string or None: "LIVE", a
    future stamp and junk text are not a bar time."""
    text = _text(value, 64)
    if text is None:
        return None
    try:
        parsed = datetime.fromisoformat(
            text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    # Ancient/far-future stamps are corrupt timing, not a bar:
    # year 0001 sorted first and rendered as a real trade time.
    if not 1970 <= parsed.year <= 2100:
        return None
    try:
        epoch = parsed.timestamp()
    except (OverflowError, OSError, ValueError):
        return None
    if epoch > _time.time() + 3600:
        return None
    # Normalized to UTC: a +05:00 stamp rendered beside the
    # page's UTC labels misstates the instant by hours.
    return parsed.astimezone(timezone.utc).isoformat()


def _geometry_ok(c) -> bool:
    """Entry/stop/target/ATR a real trade could have: positive
    prices, non-zero risk, target on the profit side of entry
    (opposite the stop), ATR a volatility not a price. Junk
    geometry (entry==stop, negative prices, wrong-side target)
    earned TAKE on its r alone."""
    entry = _price(_get(c, "entry"))
    stop = _price(_get(c, "stop"))
    atr = _price(_get(c, "atr"))
    if entry is None or stop is None or atr is None:
        return False
    # Qualified geometry (chart5b): ATR a volatility for this
    # instrument (not ~the price itself), risk a real fraction
    # of ATR (a 0.01 stop under a 5 ATR is friction, not risk),
    # and a first target within a plausible R of the stop.
    if entry == stop or atr > entry / 4:
        return False
    # Wrong-symbol scale (chart6b): this page is gold; an
    # EURUSD-scale 1.08 entry is not a gold candidate, however
    # clean its R arithmetic.
    if not 50.0 <= entry <= 100000.0:
        return False
    if atr < entry * 1e-5:
        return False  # epsilon ATR is forged volatility
    if abs(entry - stop) < atr / 10:
        return False
    if abs(entry - stop) > 15 * atr:
        return False  # stop many ATRs away: mismatched scale
    if not entry / 2 <= stop <= entry * 2:
        return False
    target = _get(c, "target")
    if target is None:
        return _text(_get(c, "reason"), 32) != "target"
    target = _price(target)
    if target is None or not entry / 2 <= target <= entry * 2:
        return False
    if abs(target - entry) > 20 * abs(entry - stop):
        return False
    return (target - entry) * (entry - stop) > 0


def _stamp_epoch(value) -> float:
    """Sort key by instant, not spelling: "02:00+02:00" is
    00:00Z and sorts before "01:00+00:00"."""
    text = _stamp(value)
    if text is None:
        return float("inf")
    try:
        parsed = datetime.fromisoformat(
            text.replace("Z", "+00:00"))
    except ValueError:
        return float("inf")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _r_consistent(row) -> bool:
    """The claimed R must be a result this geometry can produce.

    Each field alone can look clean while the row fabricates:
    1R geometry banking 50R on a target, +100R on a timeout
    (price would have hit the target first), -100R on a stop.
    Bounds are generous — gaps through the level, costs, and a
    broker-stop risk denominator tighter than the structural
    stop in the row — but they are bounds. An open trade has
    no result yet: any r on it is fabricated."""
    reason = _text(_get(row, "reason"), 32)
    r = _r_value(_get(row, "r"))
    if reason == "open":
        return r is None
    if r is None:
        return False
    entry, stop = _price(_get(row, "entry")), _price(_get(row, "stop"))
    if entry is None or stop is None or entry == stop:
        return False
    risk = abs(entry - stop)
    target = _price(_get(row, "target"))
    geom_r = abs(target - entry) / risk if target is not None \
        else None
    # No recorded target: a timeout/invalidation exit is bounded
    # like a stop (-5..+5R); +100R with no target to reach is
    # fabricated however clean the row looks.
    ceiling = (geom_r + max(1.0, 0.5 * geom_r)
               if geom_r is not None else 5.0)
    # Epsilon results are forged sign (chart6b): a stop
    # banking -0.001R made PF 2000; a target banking +0.001R
    # counted a win. Breakeven is exactly 0, else |r| >= 0.05.
    if r != 0.0 and abs(r) < 0.05:
        return False
    if reason == "target":
        return 0 < r <= ceiling
    if reason == "stop":
        return -5.0 <= r < 0
    if reason in ("timeout", "invalidation"):
        return -5.0 <= r <= ceiling
    return False


class _TradeDedup:
    """One trade once, near-spellings included (web6b): the
    same setup seconds apart with entry/stop/target jittered
    by cents is one trade, never ten copies earning TAKE.
    Bucketed by entry price so intake stays near-linear;
    only the most recent kept rows per bucket are compared."""

    #: Comparison budget: a same-bucket flood made intake
    #: quadratic (6000 rows, ~90s). Past the budget rows are
    #: excluded fail-closed, never minted (web8b).
    MAX_COMPARISONS = 1_000_000

    def __init__(self):
        self._buckets: dict = {}
        self._exact: dict = {}
        self._by_epoch: dict = {}
        self.last_match = None
        self._comparisons = 0

    def is_duplicate(self, row) -> bool:
        self.last_match = None
        epoch = _stamp_epoch(row.get("time"))
        entry = row.get("entry")
        if entry is None or epoch == float("inf"):
            # Untimed/unpriced rows keep exact-identity only:
            # they are excluded from the math anyway. A dict,
            # not a list scan: distinct untimed geometry made
            # intake quadratic (30k rows, 27s, web9b).
            key = (epoch, entry, row.get("stop"),
                   row.get("target"))
            if key in self._exact:
                self.last_match = self._exact[key]
                return True
            self._exact[key] = row
            return False
        if self._comparisons > self.MAX_COMPARISONS:
            return True  # flood tail excluded, never judged
        # Same instant, same shape, entries far apart
        # (web10b): a shifted/scaled ladder at one stamp is
        # one setup respelled, however far the rungs sit from
        # the bucket scan's reach. Distinct shapes at one
        # stamp are distinct candidates.
        _shapes = self._by_epoch.get(epoch) or []
        _risk = abs(entry - row["stop"]) \
            if row.get("stop") is not None else None
        _reward = abs(row["target"] - entry) \
            if row.get("target") is not None else None
        for _e0, _risk0, _reward0, _row0 in _shapes:
            if abs(entry - _e0) <= max(
                    row.get("atr") or 0.0,
                    max(0.05, 0.001 * entry)):
                continue  # bucket scan owns the near rungs
            _tol = max(0.01, 0.0001 * entry)
            _shifted = _risk is not None and _risk0 is not None \
                and abs(_risk - _risk0) <= _tol and (
                    (_reward is None and _reward0 is None)
                    or (_reward is not None
                        and _reward0 is not None
                        and abs(_reward - _reward0) <= _tol))
            _scaled = _risk is not None and _risk0 is not None \
                and abs(_risk / entry - _risk0 / _e0) \
                <= 0.001 * max(_risk / entry, _risk0 / _e0) and (
                    (_reward is None and _reward0 is None)
                    or (_reward is not None
                        and _reward0 is not None
                        and abs(_reward / entry
                                - _reward0 / _e0)
                        <= 0.001 * max(_reward / entry,
                                      _reward0 / _e0)))
            if _shifted or _scaled:
                self.last_match = _row0
                return True
        if len(_shapes) >= 32:
            return True  # same-stamp flood tail, fail closed
        width = max(1.0, entry * 0.002)
        base = int(entry // width)
        # Day-bucketed, fully scanned (chart6b): the last-500
        # window let a flood push the original out of memory
        # and re-mint it; a 61-second respelling chain is one
        # setup re-fired, so the window is an hour, not a
        # minute.
        day = int(epoch // 86400)
        tol = max(0.05, 0.001 * entry)
        stop, target = row.get("stop"), row.get("target")
        for b in (base - 1, base, base + 1):
            for d in (day - 1, day, day + 1):
                for seen in self._buckets.get((b, d), []):
                    self._comparisons += 1
                    if self._comparisons > self.MAX_COMPARISONS:
                        return True
                    if abs(seen[0] - epoch) > 3600.0:
                        continue
                    # Exact instant + entry is one trade however
                    # respelled (web8b): a no-target timeout
                    # twin or a far-stop spelling beside the
                    # target spelling double-counted it.
                    if seen[0] == epoch and abs(
                            seen[1] - entry) <= max(
                            tol, min(seen[5] or tol,
                                     row.get("atr") or tol)):
                        # Same instant, entries laddered inside
                        # one ATR: one setup, not ten (web9b).
                        self.last_match = seen[4]
                        return True
                    if abs(seen[1] - entry) <= tol and (
                            (seen[2] is None and stop is None)
                            or (seen[2] is not None
                                and stop is not None
                                and abs(seen[2] - stop) <= tol)
                            ) and (
                            (seen[3] is None and target is None)
                            or (seen[3] is not None
                                and target is not None
                                and abs(seen[3] - target) <= tol)):
                        self.last_match = seen[4]
                        return True
        self._buckets.setdefault((base, day), []).append(
            (epoch, entry, row.get("stop"), row.get("target"),
             row, row.get("atr")))
        self._by_epoch.setdefault(epoch, []).append(
            (entry,
             abs(entry - row["stop"])
             if row.get("stop") is not None else None,
             abs(row["target"] - entry)
             if row.get("target") is not None else None,
             row))
        return False


def _poison_contradictory_twin(dedup, row) -> None:
    """One trade spelled two ways with two outcomes (target
    +2R and stop -1R on the same geometry) is a contradiction,
    not a first-wins winner: the kept row's result is voided
    so order can never decide the verdict (web7b)."""
    kept = dedup.last_match
    if kept is None:
        return
    kept_r, row_r = kept.get("r"), row.get("r")
    # Result disagreement voids; an agreeing result spelled
    # with a different outcome word (target +2R / timeout
    # +2R, web8b) is one trade counted once.
    if kept_r is not None and row_r is not None \
            and abs(kept_r - row_r) > 0.05:
        kept["r"] = None


def _bounded_copy(obj, depth=0, _budget=None, _seen=frozenset()):
    """Deep copy into bounded plain data (aliasing/flood guard
    for caller-supplied reader/coverage/model sections).

    Secret-named keys are stripped (chart5b), cycles are
    absent, lying containers read as underlying data, and
    numbers are exact plain values."""
    if _budget is None:
        _budget = [20000]
    if depth > 8 or _budget[0] <= 0:
        return None
    _budget[0] -= 1
    if obj is None or isinstance(obj, bool):
        return obj
    if isinstance(obj, int):
        v = int.__int__(obj)
        return v if abs(v) <= 10 ** 15 else None
    if isinstance(obj, float):
        v = float.__float__(obj)
        return v if math.isfinite(v) and abs(v) <= 1e15 else None
    if isinstance(obj, str):
        return "".join(ch if ch.isprintable() else " "
                       for ch in str.__str__(obj)[:512])
    if isinstance(obj, dict):
        if id(obj) in _seen:
            return None
        seen = _seen | {id(obj)}
        out = {}
        for k, v in islice(dict.items(obj), 500):
            if isinstance(k, str) and is_secret_key(k):
                continue
            key = _text(k, 128) if isinstance(k, str) else None
            # First wins: a truncated/respelled key must not
            # silently overwrite an earlier entry.
            if key is not None and key not in out:
                out[key] = _bounded_copy(
                    v, depth + 1, _budget, seen)
        return out
    if isinstance(obj, (list, tuple)):
        if id(obj) in _seen:
            return None
        seen = _seen | {id(obj)}
        return [_bounded_copy(v, depth + 1, _budget, seen)
                for v in _plain_seq(obj, 2000)]
    return None


def _ts_of(index_value):
    """Unix seconds for a bar timestamp (LWC time), or None for
    bool/string/huge junk — int(True)=1 drew a 1970 bar."""
    if isinstance(index_value, (bool, str, bytes)):
        return None
    if isinstance(index_value, int):
        ts = int.__int__(index_value)
    elif type(index_value).__module__ == "numpy" and \
            isinstance(index_value, numbers.Integral):
        ts = int(index_value)
    else:
        try:
            stamp = index_value.timestamp()
        except Exception:  # noqa: BLE001 — not a timestamp
            return None
        v = _exact(stamp)
        if v is None:
            return None
        ts = int(v)
    return ts if 0 <= ts <= _time.time() + 3600 else None


def _wilder_atr(frame) -> float:
    """ATR(14) is already inside volatility_regime's return."""
    return float(volatility_regime(frame)["atr"])


def _fib_from_swings(h1_frame):
    """Fib 0–1.2 from the last H1 swing high and swing low.

    Returns (levels, anchor_note): levels are (frac, price) pairs;
    the anchor note names the two swings in plain words. An empty
    frame, or fewer than one high and one low, yields ([], note) —
    never an invented fib.
    """
    swings = label_swings(swing_points(h1_frame))
    highs = [s for s in swings if s["kind"] == "high"]
    lows = [s for s in swings if s["kind"] == "low"]
    if not highs or not lows:
        return [], "no swing high and low to anchor a fib on"
    hi, lo = highs[-1], lows[-1]
    span = hi["price"] - lo["price"]
    if span <= 0:
        return [], "the last swings do not span a range"
    levels = [(f, lo["price"] + f * span) for f in FIB_FRACS]
    note = (f"from the {hi['label']} high {hi['price']:,.2f} "
            f"({hi['ts']}) to the {lo['label']} low {lo['price']:,.2f} "
            f"({lo['ts']})")
    return levels, note


def _chart_tf_model(frame, *, tf: str) -> dict:
    """Bars + volume + RSI(14) for one timeframe's chart.

    RSI is computed on the CLEANED bars' closes and timestamped
    with their times: computing it on raw closes while bars were
    deduped/corrupt-dropped misaligned every RSI point and could
    emit duplicate times LWC throws on."""

    def _collect(cap):
        bars = []
        try:
            tail = frame.iloc[-cap:] if frame is not None \
                and len(frame) else None
        except Exception:  # noqa: BLE001 — junk frame, no bars
            tail = None
        if tail is None:
            return bars
        try:
            rows = list(tail.iterrows())
        except Exception:  # noqa: BLE001
            rows = []
        for ts, row in rows:
            t = _ts_of(ts)
            if t is None:
                continue
            try:
                vals = [_exact(row[k]) for k in
                        ("open", "high", "low", "close")]
                vol = _exact(row.get("volume", 0.0))
            except Exception:  # noqa: BLE001, S112 — corrupt bar
                continue
            if any(_price(v) is None for v in vals):
                continue
            if vals[1] > 2.0 * vals[2]:
                continue  # corrupt span, same rule as the page
            if bars and not 0.5 <= vals[3] / bars[-1]["close"] \
                    <= 2.0:
                continue  # 100x jump bar is corrupt (web6b)
            bars.append({
                "time": t, "open": vals[0], "high": vals[1],
                "low": vals[2], "close": vals[3],
                "volume": vol if vol is not None and vol > 0 else 0.0,
            })
        return clean_bar_dicts(bars)

    # Cap AFTER cleaning (battery44): a future/corrupt tail
    # shrank the drawn window instead of older valid bars
    # filling it. Widen the examined window (bounded) until
    # MAX_BARS valid bars stand or the frame is exhausted.
    try:
        total = len(frame) if frame is not None else 0
    except Exception:  # noqa: BLE001 — junk frame
        total = 0
    cap = MAX_BARS
    bars = _collect(cap)
    while len(bars) < MAX_BARS and cap < total \
            and cap < MAX_BARS * 8:
        cap = min(total, cap * 2, MAX_BARS * 8)
        bars = _collect(cap)
    bars = bars[-MAX_BARS:]
    rsi = []
    if len(bars) > RSI_PERIOD:
        try:
            closes = [b["close"] for b in bars]
            values = rsi_wilder(closes, RSI_PERIOD)
            rsi = [{"time": b["time"], "value": round(float(v), 1)}
                   for b, v in zip(bars[-len(values):], values)
                   if _exact(v) is not None
                   and 0.0 <= float(v) <= 100.0]
        except Exception:  # noqa: BLE001 — no RSI measured
            rsi = []
    return {"tf": tf, "bars": bars, "rsi": rsi,
            "last_close": bars[-1]["close"] if bars else None,
            "last_time": bars[-1]["time"] if bars else None}


def _frame_of(frames, tf):
    """A usable frame or None: junk frames dict / junk frame
    values degrade to the named absence, never crash the model."""
    if not isinstance(frames, dict):
        return None
    frame = dict.get(frames, tf)
    if frame is None:
        return None
    try:
        if not hasattr(frame, "iloc") \
                or not hasattr(frame, "columns"):
            return None
        cols = list(frame.columns)
        if not {"open", "high", "low", "close"} <= set(cols):
            return None
        if any(cols.count(c) != 1
               for c in ("open", "high", "low", "close")):
            return None
        if len(frame) > MAX_FRAME_ROWS:
            return None
        # One clock order for every consumer: a descending frame's
        # iloc[-1] is its OLDEST bar, which the hub presented as
        # the last price beside the newest timestamp, and the
        # chart tail drew the oldest window. Duplicates keep the
        # last read; NaT rows are absent.
        frame = frame.sort_index()
        frame = frame[~frame.index.isna()]
        frame = frame[~frame.index.duplicated(keep="last")]
    except BaseException as exc:  # junk frame degrades
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None
    return frame


def _clean_levels(levels) -> list:
    """Named session levels a chart may draw: bounded count,
    real prices, high above low, plain bounded labels. A junk
    level (negative price, huge label) is dropped, never drawn."""
    out, seen = [], set()
    _label_counts: dict = {}
    if not isinstance(levels, (list, tuple)) \
            or len(levels) > 20:
        return []  # unseen dissent past the cap (web11b)
    for lv in _plain_seq(levels, 20):
        if isinstance(lv, dict):
            _pair = (_safe_text(_get(lv, "label_high"), 64),
                     _safe_text(_get(lv, "label_low"), 64))
            _label_counts[_pair] = _label_counts.get(_pair, 0) + 1
    for lv in _plain_seq(levels, 20):
        if not isinstance(lv, dict):
            continue
        high = _price(_get(lv, "high"))
        low = _price(_get(lv, "low"))
        if high is None or low is None or high <= low:
            continue
        _lh = _safe_text(_get(lv, "label_high"), 64) or "level"
        _ll = _safe_text(_get(lv, "label_low"), 64) or "level"
        # Swapped naming (web10b): a "low" label on the high
        # leg (or vice versa) is incoherent, never drawn.
        if re.search(r"\blow\b", _lh.casefold()):
            _lh = "level"
        if re.search(r"\bhigh\b", _ll.casefold()):
            _ll = "level"
        if _label_counts.get(
                (_safe_text(_get(lv, "label_high"), 64),
                 _safe_text(_get(lv, "label_low"), 64)), 0) > 1:
            continue  # duplicate label pair, dissent hidden
        row = {"label_high": _lh, "high": high,
               "label_low": _ll, "low": low}
        key = (row["label_high"], high, row["label_low"], low)
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


def build_signal_web_model(*, frames, candidates, symbol="XAUUSD",
                           playbook="levels_h4", as_of=None,
                           reader=None, coverage=None) -> dict:
    """The signal-web model from the engine's own measurements.

    ``frames`` is TF -> closed bars (at least H1; M15/M30/H4 feed
    the chart switcher and the status hub). ``candidates`` is the
    playbook's finished outcome rows — dicts with bar, time, entry,
    stop, target, atr, r, reason, hold — as produced by the
    playbook's own ``candidates()`` (see
    ``build_signal_web_from_export``). No row is invented, no
    number re-rounded.
    """
    # Intake is a whitelist copy: extra/nested fields never ride
    # (payload smuggling, aliasing), and one trade repeated —
    # same object or same content — is one trade, never ten
    # copies earning TAKE.
    # Snapshot the frames dict once (web6b): a flipping dict
    # answered hub/chart/fib reads with different frames, so
    # the page's sections disagreed about the same timeframe.
    if isinstance(frames, dict):
        # Stored data, never a lying get() (chart6b).
        frames = {tf: dict.get(frames, tf) for tf in (
            "M1", "M3", "M5", "M15", "M30", "H1", "H2", "H4",
            "D1")}
    _intake_truncated = isinstance(candidates, (list, tuple)) \
        and len(candidates) > MAX_CANDIDATES
    raw = _plain_seq(candidates, MAX_CANDIDATES)
    rows, seen_ids, dedup, duplicates = [], set(), _TradeDedup(), 0
    for c in raw:
        if not isinstance(c, dict):
            continue
        if id(c) in seen_ids:
            duplicates += 1
            continue
        seen_ids.add(id(c))
        reason = _text(_get(c, "reason"), 32)
        row = {
            "bar": _count_or_none(_get(c, "bar")),
            "time": _stamp(_get(c, "time")),
            "entry": _price(_get(c, "entry")),
            "stop": _price(_get(c, "stop")),
            "target": _price(_get(c, "target")),
            "atr": _price(_get(c, "atr")),
            "r": _r_value(_get(c, "r")),
            "reason": reason if reason in OUTCOMES else None,
            "hold": _count_or_none(_get(c, "hold")),
        }
        # Identity is the instant + trade geometry, near
        # spellings included (chart5b/web6b).
        if dedup.is_duplicate(row):
            _poison_contradictory_twin(dedup, row)
            duplicates += 1
            continue
        # Corrupt numerics/geometry/sign are absent, never a
        # verdict: NaN/inf r (web2), entry==stop, wrong-side
        # target, a "stop" banking +2R or a "target" losing —
        # the row is excluded from the math and counted.
        if row["reason"] == "open":
            row["r"] = None  # still running: no result exists
        if row["time"] is None or not _geometry_ok(row) or (
                row["reason"] in _FINISHED
                and not _r_consistent(row)):
            row["r"] = None
        rows.append(row)
    rows.sort(key=lambda c: _stamp_epoch(c.get("time")))
    _as_of_stamp = _stamp(as_of) if as_of else None
    if _as_of_stamp is None and not as_of:
        # The derived export stamp (M5/H1 last bar, named as
        # as_of below) bounds the book too (battery44): a
        # candidate after it is lookahead, and counting it
        # made the model contradict its own as_of — the page
        # then nuked the summary and coverage whole.
        _m5 = _frame_of(frames, "M5")
        _src = _m5 if _m5 is not None and len(_m5) \
            else _frame_of(frames, "H1")
        try:
            _as_of_stamp = _stamp(str(_src.index[-1])) \
                if _src is not None and len(_src) else None
        except Exception:  # noqa: BLE001 — no stamp measured
            _as_of_stamp = None
    if _as_of_stamp is not None:
        # Candidates after the export stamp are lookahead
        # (chart6b): excluded from the math, never judged.
        _as_of_epoch = _stamp_epoch(_as_of_stamp)
        for c in rows:
            if _stamp_epoch(c.get("time")) > _as_of_epoch:
                c["r"] = None
    # Only a KNOWN finished reason closes a trade: an unknown /
    # missing reason with a fat r earned TAKE while appearing in
    # no outcome group — judged nowhere, counted everywhere.
    closed = [c for c in rows if c.get("reason") in _FINISHED
              and c.get("r") is not None]
    corrupt_closed = sum(
        1 for c in rows
        if c.get("reason") != "open"
        and (c.get("reason") not in _FINISHED
             or c.get("r") is None))
    n = len(closed)
    wins = [c for c in closed if c["r"] > 0]
    gross_win = sum(c["r"] for c in wins)
    gross_loss = -sum(c["r"] for c in closed if c["r"] <= 0)
    total_r = sum(c["r"] for c in closed)
    exp = total_r / n if n else 0.0
    win_rate = len(wins) / n if n else 0.0
    # No losing trade: PF is undefined (None), never inf — inf
    # rode the model and rendered as a measured infinity.
    pf = gross_win / gross_loss if gross_loss > 0 else None
    verdict = ("TAKE" if (n >= 10 and exp >= VERDICT_MIN_EXP
                          and win_rate >= VERDICT_MIN_WIN_RATE
                          and (pf is None or pf >= VERDICT_MIN_PF))
               else "HOLD")
    if verdict == "TAKE":
        verdict_line = (
            f"This route earns on the replay: {n} finished trades, "
            f"{len(wins)} winners, {_fmt_r(total_r)} in total — "
            f"{_fmt_r(exp)} per trade on average, "
            f"{_pct_text(win_rate)} winners, "
            + ("no losing trade." if pf is None
               else f"{_fmt_pf(pf)}R banked for every 1R lost."))
    elif n == 0:
        verdict_line = ("No finished trade to judge the route on — "
                        "nothing has closed yet.")
    elif n < 10:
        verdict_line = (
            f"Only {n} finished trades — too few to judge the route "
            f"on (the rule needs at least 10). What they show: "
            f"{_fmt_r(total_r)} in total, {_fmt_r(exp)} per trade "
            f"on average, {_pct_text(win_rate)} winners.")
    else:
        verdict_line = (
            f"This route does not earn on the replay: {n} finished "
            f"trades, {_fmt_r(total_r)} in total, {_fmt_r(exp)} per "
            f"trade on average, {_pct_text(win_rate)} winners. "
            f"Hold — do not take "
            f"the next signal on this route's word alone.")
    if _intake_truncated:
        # Dissent past the intake cap is unseen (chart9b):
        # a truncated book earns nothing, and says so.
        if verdict == "TAKE":
            verdict = "HOLD"
            verdict_line = (
                "Candidate intake was truncated at the cap — "
                "the unseen remainder could dissent, so no "
                "TAKE is earned on a partial book.")
        else:
            verdict_line += (
                " Candidate intake was truncated at the cap; "
                "rows past it were not judged.")
    if corrupt_closed or duplicates:
        verdict_line += (
            f" {corrupt_closed + duplicates} finished row(s) "
            f"carried a corrupt or duplicate result and were "
            f"excluded, never judged.")
    # Groups by outcome, in the order a trader reads them; a group
    # with no candidates is left out entirely.
    groups = []
    for code in ("target", "stop", "timeout", "invalidation", "open"):
        members = [c for c in rows if c.get("reason") == code]
        if not members:
            continue
        title, meaning = OUTCOMES[code]
        groups.append({
            "code": code, "title": title, "meaning": meaning,
            "count": len(members),
            "total_r": sum(c["r"] for c in members
                           if c.get("r") is not None),
            "candidates": members[-MAX_GROUP_ROWS:],
        })
    # Status hub: each timeframe's own measured state, from its own
    # bars — trend from its own swings, regime from its own ATR.
    hub = []
    for tf in ("H1", "M15", "M30", "H4", "D1"):
        frame = _frame_of(frames, tf)
        if frame is None or not len(frame):
            hub.append({"tf": tf, "available": False,
                        "reason": "no bars in this export"})
            continue
        try:
            st = mtf_state(frame, tf=tf)
            # Last price/time from the CLEANED bars: the raw last
            # row may be an impossible bar whose close never
            # traded, presented beside a real timestamp.
            chart = _chart_tf_model(frame, tf=tf)
            last_close = chart["last_close"]
            atr = _price(_wilder_atr(frame))
            if not isinstance(st, dict) or last_close is None \
                    or atr is None or atr > last_close / 4:
                raise ValueError("unmeasurable frame")
        except Exception:  # noqa: BLE001 — named absence
            hub.append({"tf": tf, "available": False,
                        "reason": "bars not measurable"})
            continue
        hub.append({
            "tf": tf, "available": True,
            "trend": st.get("trend") if st.get("trend") in (
                "up", "down", "mixed", "flat", "unknown")
            else "unknown",
            "regime": st.get("regime") if st.get("regime") in (
                "expansion", "contraction", "normal", "unknown")
            else "unknown",
            "last_close": last_close,
            "atr": atr,
            "last_ts": datetime.fromtimestamp(
                chart["last_time"], tz=timezone.utc).isoformat()
            if chart["last_time"] is not None else None,
            "bars": len(frame),
        })
    # Standing reader state (Paul reader): per-TF bias/phase +
    # majority from the same TFReader the live trigger path uses.
    # A TF absent from the export reads missing, never invented.
    # This is the status hub's one-line standing state; the reader
    # evidence section below carries the reader_surface model the
    # caller measured (``reader`` parameter) — two honest shapes,
    # never conflated.
    try:
        from ..live.tf_reader import TFReader
        reader_state = TFReader({
            tf: f for tf in ("M1", "M3", "M5", "M15", "M30",
                             "H1", "H2", "H4", "D1")
            if (f := _frame_of(frames, tf)) is not None}).summary()
    except Exception as exc:  # noqa: BLE001 — honest failure line
        reader_state = {"available": False, "per_tf": {},
                        "majority": 0, "votes": {1: 0, -1: 0},
                        "line": f"reader: read failed "
                                f"({type(exc).__name__}: {exc})"}
    h1 = _frame_of(frames, "H1")
    try:
        fib, fib_note = ([], "no H1 bars to anchor a fib on") \
            if h1 is None or not len(h1) else _fib_from_swings(h1)
    except Exception:  # noqa: BLE001
        fib, fib_note = [], "fib not measurable on these bars"
    fib = [(f, _price(p)) for f, p in fib
           if f in FIB_FRACS and _price(p) is not None] \
        if isinstance(fib, (list, tuple)) else []
    if not fib and "no swing" not in fib_note \
            and "no H1" not in fib_note:
        fib_note = "fib not measurable on these bars"
    rsi_last = None
    h1_chart = _chart_tf_model(h1, tf="H1") if h1 is not None else None
    if h1_chart and h1_chart["rsi"]:
        rsi_last = h1_chart["rsi"][-1]["value"]
    # Named session levels on the H1 chart, measured on H1's own
    # bars (the terminal's reference set: candles, named levels,
    # the expected path — nothing else rides by default).
    workspace = None
    if h1 is not None and len(h1):
        try:
            workspace = measure_workspace(h1)
        except Exception:  # noqa: BLE001
            workspace = None
    if not isinstance(workspace, dict):
        workspace = None
    charts = {}
    for tf in CHART_TFS:
        frame = _frame_of(frames, tf)
        if frame is not None:
            charts[tf] = h1_chart if tf == "H1" and h1_chart \
                else _chart_tf_model(frame, tf=tf)
    if not as_of:
        m5 = _frame_of(frames, "M5")
        src = m5 if m5 is not None and len(m5) else h1
        try:
            as_of = str(src.index[-1]) if src is not None \
                and len(src) else ""
        except Exception:  # noqa: BLE001
            as_of = ""
    as_of = _stamp(as_of) or ""
    h1_atr = None
    if h1 is not None and len(h1):
        try:
            h1_atr = _price(_wilder_atr(h1))
        except Exception:  # noqa: BLE001
            h1_atr = None
        last = h1_chart["last_close"] if h1_chart else None
        if h1_atr is not None and (last is None
                                   or h1_atr > last / 4):
            h1_atr = None
    _last_close = h1_chart["last_close"] if h1_chart else None
    if _last_close is not None:
        fib = [(f, p) for f, p in fib
               if _last_close / 2 <= p <= _last_close * 2]
    _levels = _clean_levels(
        (workspace or {}).get("session_levels")) \
        if workspace else []
    _expected = _clean_expected_path(
        workspace.get("expected_path")) if workspace else None
    if _last_close is not None:
        _levels = [lv for lv in _levels
                   if _last_close / 2 <= lv["low"]
                   and lv["high"] <= _last_close * 2]
        if _expected is not None and not (
                _last_close / 2 <= _expected["target_price"]
                <= _last_close * 2 and all(
                    _last_close / 2 <= pt["price"]
                    <= _last_close * 2
                    for pt in _expected["points"])):
            _expected = None
    _coverage = _bounded_copy(coverage) \
        if isinstance(coverage, dict) else None
    if _coverage is not None:
        _clean_cov = _clean_coverage(_coverage)
        # The model carries the CLEANED section (chart6b):
        # caller free text under innocuous keys leaked.
        _coverage = _clean_cov
        _cov_fin = sum(s["finished"]
                       for s in (_clean_cov or {}).get(
                           "sessions", []))
        _cov_total = sum(s["total_r"]
                         for s in (_clean_cov or {}).get(
                             "sessions", []))
        if _clean_cov is None \
                or _clean_cov["candidates"] > len(rows) \
                or _cov_fin > n or abs(_cov_total - total_r) \
                > 0.01 * max(1, n) \
                or not _coverage_matches_book(_clean_cov, [
                    c for c in rows if c.get("reason") == "open"
                    or (c.get("reason") in _FINISHED
                        and c.get("r") is not None)]):
            _coverage = None  # contradicts its own book
    if _coverage is None:
        _coverage = _route_coverage([
            c for c in rows if c.get("reason") == "open"
            or (c.get("reason") in _FINISHED
                and c.get("r") is not None)])
    _reader = _bounded_copy(reader) \
        if isinstance(reader, dict) else None
    if isinstance(_reader, dict):
        _reader = _clean_reader(_reader,
                                last_close=_last_close)
    if verdict == "TAKE" and _last_close is not None and any(
            not _last_close / 5 <= c["entry"] <= _last_close * 5
            for c in closed if c.get("entry") is not None):
        # A book an order of magnitude off the ticker is
        # another instrument's trades (web8b); old gold entries
        # within 10x of today's price still count.
        verdict = "HOLD"
        verdict_line = (
            "Candidate entries sit an order of magnitude from "
            "the H1 last price — not this instrument's book, "
            "so no TAKE is earned here.")
    return {
        "symbol": _ident(symbol, 32) or "unknown",
        "playbook": _ident(playbook, 64) or "unknown",
        "as_of": as_of,
        "verdict": verdict, "verdict_line": verdict_line,
        "summary": {"n": n, "wins": len(wins), "total_r": total_r,
                    "expectancy": exp, "win_rate": win_rate,
                    "profit_factor": pf},
        "groups": groups,
        "r_sequence": [c["r"] for c in closed][-5000:],
        "hub": hub,
        "reader_line": _safe_text(
            (reader_state or {}).get("line"), 256)
        or "reader: not measured in this export",
        "h1": {"atr": h1_atr,
               "rsi": rsi_last,
               "last_close": _last_close},
        "fib": [{"frac": f, "price": p} for f, p in fib],
        "fib_note": _safe_text(fib_note, 256) or "not measured",
        "session_levels": _levels,
        "expected_path": _expected,
        "charts": charts,
        "candidate_count": len(rows),
        # The Paul reader's evidence (live/reader_surface.py model),
        # measured by the reader itself — never re-measured here.
        # None = the reader did not run; the page says so plainly.
        "reader": _reader,
        # The evidence map (execution/evidence_map.py) on its one
        # human surface — built from the map itself, never copied.
        "evidence": _evidence_model(),
        # Coverage depth, route slice (execution/coverage_depth):
        # where in the day this route constructs candidates and
        # what they earned there.  A caller-measured full report
        # wins; otherwise measured here from the candidate rows
        # themselves — never invented.
        "coverage": _coverage,
    }


def _clean_expected_path(path):
    """Expected-path annotation, whitelisted: bounded points at
    real prices, a plain target label — a forged dict carrying
    extra keys (paths, secrets) or a fabricated target price
    never rides the model/page JSON."""
    if not isinstance(path, dict):
        return None
    target = _price(_get(path, "target_price"))
    raw_points = _get(path, "points")
    if target is None or not isinstance(raw_points, (list, tuple)) \
            or len(raw_points) > 20 or any(
                not isinstance(pt, dict) for pt in raw_points):
        return None  # dissent past the cap (web11b)
    points = []
    for pt in _plain_seq(raw_points, 20):
        if not isinstance(pt, dict):
            continue
        price = _price(_get(pt, "price"))
        if price is None:
            continue
        raw_ts = _get(pt, "ts")
        ts = _stamp(raw_ts)
        if raw_ts is not None and ts is None:
            continue  # future/junk-stamped point is absent
        bar = _count_or_none(_get(pt, "bar"))
        kind = _text(_get(pt, "kind"), 32)
        points.append({
            "bar": bar if bar is not None and bar <= 10 ** 7
            else None,
            "ts": ts,
            "price": price,
            "kind": kind if kind in (
                "close", "swing", "target") else "swing",
            "projected": _get(pt, "projected") is True})
    if not points:
        return None
    _epochs = [_stamp_epoch(p["ts"]) for p in points
               if p["ts"] is not None]
    if _epochs != sorted(_epochs):
        return None  # a path out of clock order is fabricated
    # One instant/bar, one price (web10b): a duplicate stamp
    # at another price is two paths spliced.
    if len(set(_epochs)) != len(_epochs):
        return None
    _point_bars = [p["bar"] for p in points
                   if p["bar"] is not None]
    if len(set(_point_bars)) != len(_point_bars):
        return None
    # Only the target endpoint is projected (web7b): a
    # projected close/swing is a fabricated bar, and a
    # non-projected target claims it already printed.
    for pt in points:
        if pt["projected"] and pt["kind"] != "target":
            return None
        if pt["kind"] == "target" and not pt["projected"]:
            return None
    # One target, at the end (web8b): two projected targets or
    # a target mid-path is two destinations dressed as one.
    targets = [i for i, pt in enumerate(points)
               if pt["kind"] == "target"]
    if len(targets) != 1 or targets[0] != len(points) - 1:
        return None
    # The named target price IS the endpoint (web9b): a
    # 2700 target over a path ending at 2610 dressed a
    # destination the path never reaches, so the endpoint
    # price is the target the page may name.
    target = points[-1]["price"]
    # Bar order must agree with the clock (web8b).
    bars = [pt["bar"] for pt in points if pt["bar"] is not None]
    if bars != sorted(bars):
        return None
    _label = _safe_text(_get(path, "target_label"), 128) \
        or "target"
    # A numeric label naming another price dresses a
    # destination the path never reaches (web10b).
    if any(abs(float(m.replace(",", "")) - target)
           > max(1.0, 0.001 * target)
           for m in re.findall(r"\d[\d,]*\.?\d*", _label)):
        _label = "target"
    return {"points": points, "target_price": target,
            "target_label": _label}


def _coverage_matches_book(coverage, rows) -> bool:
    """Claimed session coverage must be the candidate clock's
    own sessions (web7b): totals alone let ten London trades
    render as Asia coverage with London named blind."""
    try:
        derived = _route_coverage(rows)
    except Exception:  # noqa: BLE001 — unverifiable, absent
        return False
    want = {s["session"]: s for s in derived["sessions"]}
    got = {s["session"]: s for s in coverage["sessions"]}
    for code in set(want) | set(got):
        w = want.get(code) or {"candidates": 0, "finished": 0,
                                "total_r": 0.0}
        g = got.get(code) or {"candidates": 0, "finished": 0,
                               "total_r": 0.0}
        if g["candidates"] != w["candidates"] \
                or g["finished"] != w["finished"] \
                or abs(g["total_r"] - w["total_r"]) \
                > 0.01 * max(1, w["finished"]) + 0.01:
            return False
    return True


def _route_coverage(rows) -> dict:
    from ..execution.coverage_depth import candidate_sessions
    return candidate_sessions(rows)


_PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GoldenSwing — Signal Web</title>
<style>
/* Signal Web's own face: HUD-dark (MAHORAGA), serif display type.
   This surface never copies the Games/Arena font or the dashboard's
   system-ui-everywhere look. */
:root{
  --hud-bg:#0b0e13; --hud-panel:#12161f; --hud-panel-2:#171c28;
  --hud-border:#2a3242; --hud-text:#e6e9ef; --hud-muted:#9aa3b2;
  --hud-accent:#38bdf8; --hud-gold:#f0b90b; --hud-up:#34c487; --hud-dn:#ef5350;
  --hud-beam-from:#f0b90b; --hud-beam-to:#7c3aed;
  --font-display:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;
  --font-body:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  --font-num:ui-monospace,"SF Mono",SFMono-Regular,Menlo,monospace;
}
*{box-sizing:border-box}
body{margin:0;background:var(--hud-bg);color:var(--hud-text);font-family:var(--font-body);font-size:14px;line-height:1.45}
a{color:var(--hud-accent)}
header.topbar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;
  padding:12px 20px;border-bottom:1px solid var(--hud-border);background:var(--hud-panel)}
.brand{font-family:var(--font-display);font-size:22px;font-weight:700;letter-spacing:.02em}
.brand span{color:var(--hud-gold)}
.pill{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--hud-border);border-radius:999px;
  padding:5px 12px;font-size:13px;color:var(--hud-muted);background:var(--hud-panel-2)}
.pill b{color:var(--hud-text)}
.pill.route{background:rgba(56,189,248,.12);color:var(--hud-accent);border-color:rgba(56,189,248,.4)}
/* Magic UI Border Beam, ported: a beam of light travels the pill's border (offset-path rect, 6s loop). */
.pill.beam{position:relative;overflow:visible}
.pill.beam::after{content:"";position:absolute;inset:-1px;border-radius:999px;pointer-events:none;
  width:44px;height:14px;offset-path:rect(0 auto auto 0 round 999px);
  background:linear-gradient(90deg,var(--hud-beam-from),var(--hud-beam-to),transparent);
  animation:beam 6s linear infinite}
@keyframes beam{from{offset-distance:0%}to{offset-distance:100%}}
main{max-width:1280px;margin:0 auto;padding:16px 20px 32px}
/* Finance Workspace shell: a rounded bordered workspace holding the page. */
.shell{border:1px solid var(--hud-border);border-radius:24px;background:var(--hud-panel);padding:16px}
@media (max-width:720px){.shell{border-radius:16px;padding:10px}}
/* MAHORAGA 12-column grid. */
.grid12{display:grid;grid-template-columns:repeat(12,1fr);gap:14px}
.span8{grid-column:span 8}.span4{grid-column:span 4}.span12{grid-column:span 12}
@media (max-width:900px){.span8,.span4{grid-column:span 12}}
/* Magic UI Bento Grid, ported: 3-col grid, hero spans, hover lift + CTA reveal. */
.bento{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.bento .hero{grid-column:span 2}
@media (max-width:900px){.bento{grid-template-columns:1fr}.bento .hero{grid-column:span 1}}
/* Magic UI Magic Card, ported: pointer-tracking spotlight border. */
.card{position:relative;overflow:hidden;border-radius:14px;border:1px solid var(--hud-border);
  background:linear-gradient(var(--hud-panel) 0 0) padding-box,
    radial-gradient(220px circle at var(--mx,50%) var(--my,50%),var(--hud-accent),var(--hud-border) 100%) border-box;
  background-color:var(--hud-panel);padding:16px;transition:transform .25s ease,box-shadow .25s ease}
.card:hover{transform:translateY(-2px);box-shadow:0 12px 32px rgba(0,0,0,.45)}
.card h2{font-family:var(--font-display);font-size:19px;margin:0 0 4px}
.card h3{font-family:var(--font-display);font-size:17px;margin:0 0 4px}
.card .mut{color:var(--hud-muted);font-size:13px}
.card .cta{display:inline-flex;margin-top:10px;color:var(--hud-accent);font-size:13px;font-weight:600;
  background:none;border:0;padding:0;cursor:pointer}
.card .cta:hover{text-decoration:underline}
.verdict{font-family:var(--font-display);font-size:44px;line-height:1;margin:2px 0 6px}
.verdict.take{color:var(--hud-up)}.verdict.hold{color:var(--hud-gold)}
.metrics{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:12px}
.metric{border:1px solid var(--hud-border);border-radius:10px;padding:10px 12px;background:var(--hud-panel-2)}
.metric .lbl{font-size:12px;color:var(--hud-muted)}
.metric .val{font-family:var(--font-num);font-size:22px;font-weight:700;font-variant-numeric:tabular-nums;margin-top:2px}
.metric .val.up{color:var(--hud-up)}.metric .val.dn{color:var(--hud-dn)}
.metric .note{font-size:12px;color:var(--hud-muted)}
/* Tremor BarList, ported: outcome counts as bars. */
.barlist{margin-top:8px}
.barlist .row{display:grid;grid-template-columns:150px 1fr 52px;gap:8px;align-items:center;margin:7px 0;font-size:13px}
.barlist .bar{height:8px;border-radius:99px;background:var(--hud-panel-2);overflow:hidden}
.barlist .bar i{display:block;height:100%;border-radius:99px}
.barlist .n{text-align:right;font-family:var(--font-num)}
/* Status hub KPI cards (Stocks Dashboard status cards, ported). */
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:12px}
.kpi{border:1px solid var(--hud-border);border-radius:10px;padding:10px 12px;background:var(--hud-panel-2)}
.kpi .lbl{font-size:12px;color:var(--hud-muted)}
.kpi .val{font-family:var(--font-num);font-size:17px;font-weight:700;font-variant-numeric:tabular-nums}
table.hub{width:100%;border-collapse:collapse;font-size:13px}
table.hub td{padding:5px 0;border-bottom:1px solid var(--hud-border)}
table.hub td:last-child{text-align:right;font-family:var(--font-num)}
.up{color:var(--hud-up)}.dn{color:var(--hud-dn)}
/* Reader evidence: MTF bias table (MTF Candle Bias Table shape) in
   this surface's HUD language. */
table.reader{width:100%;border-collapse:collapse;font-size:13px;margin-top:10px}
table.reader th{font-size:12px;color:var(--hud-muted);font-weight:500;text-align:left;
  padding:6px 8px;border-bottom:1px solid var(--hud-border)}
table.reader td{padding:6px 8px;border-bottom:1px solid var(--hud-border);
  font-family:var(--font-num);font-variant-numeric:tabular-nums}
table.reader td:first-child{font-weight:700}
.pillstate{display:inline-block;border-radius:999px;padding:2px 9px;font-size:12px;font-family:var(--font-body)}
.pillstate.agree{background:rgba(52,196,135,.16);color:var(--hud-up)}
.pillstate.conflict{background:rgba(239,83,80,.16);color:var(--hud-dn)}
.pillstate.neutral{background:rgba(240,185,11,.16);color:var(--hud-gold)}
.pillstate.missing{background:rgba(154,163,178,.2);color:var(--hud-muted)}
.reader-verdict{font-family:var(--font-display);font-size:19px;margin:4px 0 6px}
.reader-lines p{margin:4px 0}
/* Evidence map section (Audit Log expandable rows + Data Table badges). */
table.ev-census td{font-family:var(--font-body)}
details.ev-row{border-bottom:1px solid var(--hud-border);padding:6px 8px}
details.ev-row summary{cursor:pointer;font-size:13px}
details.ev-row summary b{font-family:var(--font-num)}
.ev-detail{padding:4px 0 6px 14px;font-size:13px;color:var(--hud-muted)}
.ev-detail p{margin:4px 0}.ev-detail b{color:var(--hud-text)}
ul.ev-list{margin:6px 0 12px;padding-left:18px;font-size:13px;color:var(--hud-muted)}

/* Coverage: KPI strip (21st KPI Stat Card shape) + Tremor CategoryBar
   (share of candidates) + Tremor Tracker (one cell per session, day
   order, blind cells named) + Tremor DeltaBar (total R from zero). */
.cov-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:12px 0}
.cov-kpi{border:1px solid var(--hud-border);border-radius:10px;padding:10px 12px;background:var(--hud-panel-2)}
.cov-kpi .lbl{font-size:12px;color:var(--hud-muted)}
.cov-kpi .val{font-family:var(--font-num);font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}
.cov-kpi .note{font-size:12px;color:var(--hud-muted)}
.cov-kpi.blind .val{color:var(--hud-gold)}
.catbar{display:flex;height:14px;border-radius:99px;overflow:hidden;background:var(--hud-panel-2);margin:6px 0 8px}
.catbar i{display:block;height:100%}
.catlegend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12px;color:var(--hud-muted);margin-bottom:14px}
.catlegend b{color:var(--hud-text);font-family:var(--font-num);font-weight:600}
.catlegend .dot{display:inline-block;width:9px;height:9px;border-radius:3px;margin-right:6px}
.tracker{display:grid;grid-template-columns:repeat(auto-fit,minmax(128px,1fr));gap:8px;margin:12px 0 14px}
.tracker .cell{border:1px solid var(--hud-border);border-radius:10px;padding:9px 11px;background:var(--hud-panel-2)}
.tracker .cell .name{font-size:12px;color:var(--hud-muted)}
.tracker .cell .n{font-family:var(--font-num);font-size:18px;font-weight:700;font-variant-numeric:tabular-nums}
.tracker .cell .sub{font-size:12px;color:var(--hud-muted)}
.tracker .cell.blind{border-style:dashed;background:transparent}
.tracker .cell.blind .n{color:var(--hud-gold);font-size:14px;font-family:var(--font-body)}
.deltabar{position:relative;height:8px;border-radius:99px;background:var(--hud-panel-2);min-width:90px}
.deltabar::before{content:"";position:absolute;left:50%;top:-2px;bottom:-2px;width:1px;background:var(--hud-border)}
.deltabar i{position:absolute;top:0;height:100%;border-radius:99px}
td .share{color:var(--hud-muted);font-size:12px}
/* Chart shell. */
.tfbar{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 10px}
button.tf,button.flt{border:1px solid var(--hud-border);border-radius:999px;padding:7px 14px;font-size:13px;
  background:var(--hud-panel-2);color:var(--hud-text);cursor:pointer}
button.tf.on,button.flt.on{background:var(--hud-gold);color:#111;border-color:var(--hud-gold);font-weight:700}
button.tf:hover,button.flt:hover{border-color:var(--hud-accent)}
#chart{height:420px;width:100%}
#chart canvas{border-radius:8px}
.legend{font-size:12px;color:var(--hud-muted);margin-top:8px}
.legend b{color:var(--hud-text)}
/* Candidate table (shadcn Table + Stocks Dashboard holdings table, ported). */
.tblwrap{overflow-x:auto}
table.cands{width:100%;min-width:760px;border-collapse:collapse;font-size:13px}
table.cands caption{text-align:left;color:var(--hud-muted);font-size:12px;padding-bottom:6px}
table.cands th{font-size:12px;color:var(--hud-muted);font-weight:500;text-align:right;padding:8px 10px;
  border-bottom:1px solid var(--hud-border);white-space:nowrap}
table.cands th:first-child,table.cands td:first-child{text-align:left}
table.cands td{padding:9px 10px;text-align:right;border-bottom:1px solid var(--hud-border);
  font-family:var(--font-num);font-variant-numeric:tabular-nums;white-space:nowrap}
table.cands tbody tr{cursor:pointer}
table.cands tbody tr:hover{background:rgba(56,189,248,.07)}
.badge{display:inline-block;border-radius:999px;padding:2px 9px;font-size:12px;font-family:var(--font-body)}
.badge.target{background:rgba(52,196,135,.16);color:var(--hud-up)}
.badge.stop{background:rgba(239,83,80,.16);color:var(--hud-dn)}
.badge.timeout{background:rgba(240,185,11,.16);color:var(--hud-gold)}
.badge.invalidation{background:rgba(154,163,178,.2);color:var(--hud-muted)}
.badge.open{background:rgba(56,189,248,.16);color:var(--hud-accent)}
.grouphead td{font-family:var(--font-body)!important;font-weight:700;background:var(--hud-panel-2);text-align:left!important}
dialog{background:var(--hud-panel);color:var(--hud-text);border:1px solid var(--hud-border);border-radius:14px;
  max-width:520px;width:calc(100vw - 40px);padding:20px}
dialog::backdrop{background:rgba(0,0,0,.6)}
dialog h3{font-family:var(--font-display);margin:0 0 2px}
dialog dl{display:grid;grid-template-columns:1fr 1fr;gap:10px 20px;margin:16px 0;border-top:1px solid var(--hud-border);padding-top:14px}
dialog dt{font-size:12px;color:var(--hud-muted)}
dialog dd{margin:2px 0 0;font-family:var(--font-num);font-size:16px;font-weight:600}
dialog .close{border:1px solid var(--hud-border);border-radius:999px;padding:8px 16px;background:var(--hud-panel-2);
  color:var(--hud-text);cursor:pointer;font-size:13px}
footer{color:var(--hud-muted);font-size:12px;margin-top:18px;line-height:1.6}
footer b{color:var(--hud-text)}
@media (prefers-reduced-motion:reduce){
  .card{transition:none}.pill.beam::after{animation:none;display:none}
}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">GoldenSwing <span>· Signal Web</span></div>
  <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <span class="pill route">Active view: <b>Signals</b></span>
    <span class="pill">Symbol: <b>%%SYMBOL%%</b></span>
    <span class="pill beam" title="The data below comes from an exported replay, not a live feed.">Data: <b>exported replay — last bar %%AS_OF%% UTC</b></span>
  </div>
</header>
<main>
<div class="shell">
<div class="grid12">
  <section class="span12 bento">
    <div class="card hero" data-spot>
      <div class="mut">Verdict — %%PLAYBOOK%% route, %%N%% finished trades</div>
      <div class="verdict %%VERDICT_CLASS%%">%%VERDICT%%</div>
      <p style="margin:0">%%VERDICT_LINE%%</p>
      <div class="metrics">
        <div class="metric"><div class="lbl">Average per trade</div>
          <div class="val %%EXP_CLASS%%"><span class="ticker" data-value="%%EXP%%" data-decimals="%%EXP_DEC%%" data-suffix="R">—</span></div>
          <div class="note">expectancy — R won or lost per trade, on average</div></div>
        <div class="metric"><div class="lbl">Total</div>
          <div class="val %%TOTAL_CLASS%%"><span class="ticker" data-value="%%TOTAL_R%%" data-decimals="%%TOTAL_DEC%%" data-suffix="R">—</span></div>
          <div class="note">all finished trades added up</div></div>
        <div class="metric"><div class="lbl">Winners</div>
          <div class="val"><span class="ticker" data-value="%%WIN_PCT%%" data-decimals="%%WIN_DEC%%" data-suffix="%">—</span></div>
          <div class="note">%%WINS%% of %%N%% finished trades won · profit factor %%PF%%</div></div>
      </div>
      <div style="margin-top:12px"><div class="mut">Running total, trade by trade (R)</div>
      <canvas id="spark" width="640" height="64" style="width:100%;height:64px;display:block"></canvas></div>
      <p class="mut" style="margin:10px 0 0">A replay on the %%AS_OF%% export — what the route did, not what it will do live.</p>
    </div>
    <div class="card" data-spot>
      <h2>Status hub</h2>
      <div class="mut">XAUUSD, measured on each timeframe's own bars</div>
      <div class="kpis" style="margin-top:12px">
        <div class="kpi"><div class="lbl">Last price (H1)</div><div class="val"><span class="ticker" data-value="%%LAST_CLOSE%%" data-decimals="%%LAST_DEC%%">—</span></div></div>
        <div class="kpi"><div class="lbl">ATR (14, H1)</div><div class="val"><span class="ticker" data-value="%%H1_ATR%%" data-decimals="2">—</span></div></div>
        <div class="kpi"><div class="lbl">RSI (14, H1)</div><div class="val"><span class="ticker" data-value="%%H1_RSI%%" data-decimals="%%RSI_DEC%%">—</span></div></div>
      </div>
      <table class="hub">
        %%HUB_ROWS%%
      </table>
      <div class="mut" style="margin-top:10px">Reader — %%READER_LINE%%</div>
      <div class="barlist">%%OUTCOME_BARS%%</div>
    </div>
  </section>
  <section class="span8 card" data-spot>
    <h2>Chart — 1-hour, the primary view</h2>
    <div class="mut">Paul's 1H chart first; switch timeframe below. Fib, named session levels, volume and RSI — the pieces the alert charts never draw.</div>
    <div class="tfbar" id="tfbar" style="margin-top:12px">%%TF_BUTTONS%%</div>
    <div id="chart"></div>
    <div class="legend">%%FIB_NOTE%% · %%LEVEL_NOTE%%</div>
  </section>
  <section class="span4 card" data-spot>
    <h2>How the trades ended</h2>
    <div class="mut">Grouped by outcome — only groups with trades in them are shown.</div>
    %%GROUP_CARDS%%
  </section>
  <section class="span12 card" data-spot>
    <h2>What the reader sees — every timeframe, read on its own chart</h2>
    <div class="mut">The Paul reader's evidence at the last bar of the export: per-timeframe bias, confluence at the zone, the entry decision and whether the idea still holds. The same measurement the engine journals at fire time — not a second opinion measured beside it.</div>
    %%READER_SECTION%%
  </section>
  <section class="span12 card" data-spot>
    <h2>What carries weight — the evidence map</h2>
    <div class="mut">Which playbooks carry a measured number, which are unvalidated, and which census families vote versus stay recorded only — each by measurement, with the reason. Open a playbook for what it reads and who may order.</div>
    %%EVIDENCE_SECTION%%
  </section>
  <section class="span12 card" data-spot>
    <h2>Always ready — where in the day this route actually fires</h2>
    <div class="mut">Session coverage measured from the route's own candidates (Asia, London, the overlap, New York, off-hours — DST-aware). A session with no candidate is named, not hidden: abstaining there cannot hide behind the win rate.</div>
    %%COVERAGE_SECTION%%
  </section>
  <section class="span12 card" data-spot>
    <h2>Every finished trade</h2>
    <div class="mut">Pick a row for the full detail. R is the result in units of risk: +2.00R means the trade banked twice what it risked.</div>
    <div class="tfbar" id="fltbar" style="margin-top:12px">%%FILTER_BUTTONS%%</div>
    <div class="tblwrap"><table class="cands">
      <caption>%%TABLE_CAPTION%%</caption>
      <thead><tr><th>Time (UTC)</th><th>Entry</th><th>Stop</th><th>Target</th><th>ATR</th><th>Result</th><th>Held (bars)</th><th>Outcome</th></tr></thead>
      <tbody id="cands-body">%%CAND_ROWS%%</tbody>
    </table></div>
  </section>
</div>
</div>
<footer>
  <b>Designs ported, with licences:</b> Finance Dashboard Workspace — @wrapcoders, 21st.dev (layout language) ·
  Stocks Dashboard — Moumen Soliman / UI TripleD, MIT (status cards, holdings table, detail dialog) ·
  Magic UI Bento Grid, Number Ticker, Magic Card, Border Beam — MIT ·
  Performance Stats Bento — @wrapcoders, 21st.dev (verdict hero) ·
  MAHORAGA trading HUD — DeepWiki design reference (12-column grid, status hub) ·
  Tremor KPI cards + BarList — Apache-2.0 (blocks MIT) · shadcn/ui Card + Badge + Table — MIT ·
  Mobbin dashboard patterns (verdict first, no wall of KPIs) · Tremor CategoryBar + Tracker + DeltaBar (coverage share, session strip, total-R bars) · KPI Stat Card — @emiralbayrak038, 21st.dev (coverage KPI strip) · Audit Log — @skovhm, 21st.dev (expandable evidence rows) · Data Table — @aadixc0de, 21st.dev (status badges).<br>
  <b>Data:</b> %%DATA_LINE%% Numbers are unchanged from the playbook's own outcome records; display rounds to 2 decimals.
  The fib is anchored on the last H1 swings; session levels are measured on H1's own bars. Volume here is MT5 tick volume — activity, not traded contracts.
</footer>
</main>
<dialog id="dlg"><div id="dlg-body"></div><button class="close" onclick="document.getElementById('dlg').close()">Close</button></dialog>
<script type="application/json" id="sw-model">%%MODEL_JSON%%</script>
<script>%%LWC%%</script>
<script>
const MODEL = JSON.parse(document.getElementById('sw-model').textContent);
const REDUCED = matchMedia('(prefers-reduced-motion: reduce)').matches;
/* Magic UI Magic Card, ported: the spotlight follows the pointer. */
document.querySelectorAll('[data-spot]').forEach(el=>{
  el.addEventListener('pointermove',e=>{const r=el.getBoundingClientRect();
    el.style.setProperty('--mx',(e.clientX-r.left)+'px'); el.style.setProperty('--my',(e.clientY-r.top)+'px');});
});
/* Magic UI Number Ticker, ported: spring count-up (rAF, critically-damped feel). */
document.querySelectorAll('.ticker').forEach(el=>{
  const target=parseFloat(el.dataset.value), dec=parseInt(el.dataset.decimals||'0',10), suf=el.dataset.suffix||'';
  const fmt=v=>v.toLocaleString('en-US',{minimumFractionDigits:dec,maximumFractionDigits:dec})+(suf?''+suf:'');
  if(!isFinite(target)){el.textContent='—';return;}
  if(REDUCED){el.textContent=fmt(target);return;}
  const t0=performance.now(), dur=900;
  const step=t=>{const k=Math.min(1,(t-t0)/dur), e=1-Math.pow(1-k,3);
    el.textContent=fmt(target*e); if(k<1) requestAnimationFrame(step);};
  requestAnimationFrame(step);
});
/* R sparkline: cumulative R, trade by trade (MAHORAGA PositionsPanel sparkline). */
(function(){const cv=document.getElementById('spark'); if(!cv) return;
  const g=cv.getContext('2d'), seq=(MODEL.r_sequence||[]).filter(v=>typeof v==='number'&&isFinite(v)); if(!seq.length) return;
  let cum=0; const pts=seq.map(v=>cum+=v); const W=cv.width,H=cv.height;
  const lo=Math.min(0,...pts), hi=Math.max(0,...pts), span=(hi-lo)||1;
  const X=i=>8+i*(W-16)/Math.max(1,pts.length-1), Y=v=>H-6-((v-lo)/span)*(H-12);
  g.strokeStyle='#9aa3b2'; g.setLineDash([3,3]); g.beginPath(); g.moveTo(0,Y(0)); g.lineTo(W,Y(0)); g.stroke(); g.setLineDash([]);
  g.strokeStyle=pts[pts.length-1]>=0?'#34c487':'#ef5350'; g.lineWidth=2; g.beginPath();
  pts.forEach((v,i)=>{i?g.lineTo(X(i),Y(v)):g.moveTo(X(i),Y(v));}); g.stroke();
  g.fillStyle=g.strokeStyle; g.beginPath(); g.arc(X(pts.length-1),Y(pts[pts.length-1]),3,0,7); g.fill();
})();
/* Chart shell: H1 primary, LWC candles + volume + RSI pane + fib + session levels. */
let chart=null, candle=null, vol=null, rsiSeries=null, fibLines=[];
function drawChart(tf){
  const wrap=document.getElementById('chart');
  if(chart){chart.remove(); chart=null;}
  const data=MODEL.charts[tf]; if(!data||!data.bars.length){wrap.textContent='No bars for '+tf+' in this export.';return;}
  chart=LightweightCharts.createChart(wrap,{layout:{background:{color:'#12161f'},textColor:'#9aa3b2'},
    grid:{vertLines:{color:'#1c2330'},horzLines:{color:'#1c2330'}},width:wrap.clientWidth,height:420,
    timeScale:{timeVisible:true,secondsVisible:false}});
  candle=chart.addSeries(LightweightCharts.CandlestickSeries,{upColor:'#34c487',downColor:'#ef5350',
    wickUpColor:'#34c487',wickDownColor:'#ef5350',priceFormat:{type:'price',precision:2,minMove:0.01}});
  candle.setData(data.bars);
  vol=chart.addSeries(LightweightCharts.HistogramSeries,{priceFormat:{type:'volume'},priceScaleId:'vol'});
  vol.setData(data.bars.map(b=>({time:b.time,value:b.volume,
    color:b.close>=b.open?'rgba(52,196,135,.45)':'rgba(239,83,80,.45)'})));
  chart.priceScale('vol').applyOptions({scaleMargins:{top:0.74,bottom:0.14}});
  chart.priceScale('right').applyOptions({scaleMargins:{top:0.06,bottom:0.28}});
  if((data.rsi||[]).length){
    rsiSeries=chart.addSeries(LightweightCharts.LineSeries,{color:'#38bdf8',lineWidth:1,
      priceScaleId:'rsi',priceFormat:{type:'price',precision:0,minMove:1}});
    rsiSeries.setData(data.rsi);
    rsiSeries.createPriceLine({price:70,color:'#ef5350',lineWidth:1,lineStyle:2,title:'70'});
    rsiSeries.createPriceLine({price:30,color:'#34c487',lineWidth:1,lineStyle:2,title:'30'});
    chart.priceScale('rsi').applyOptions({scaleMargins:{top:0.88,bottom:0}});
  }
  fibLines=[];
  if(tf==='H1'){
    (MODEL.fib||[]).forEach(f=>{ if(!f||typeof f.price!=='number'||!isFinite(f.price)) return;
      const lbl=f.frac===1.2?'1.2 ext':String(f.frac);
      fibLines.push(candle.createPriceLine({price:f.price,color:'#f0b90b',lineWidth:1,
        lineStyle:2,title:'fib '+lbl}));
    });
    (MODEL.session_levels||[]).forEach(l=>{
      if(!l) return;
      [[l.high,l.label_high,'#ef5350'],[l.low,l.label_low,'#34c487']]
      .forEach(([price,label,col])=>{
        if(typeof price!=='number'||!isFinite(price)) return;
        fibLines.push(candle.createPriceLine({price:price,color:col,
          lineWidth:1,lineStyle:0,
          title:(label||'level')+' '+price.toFixed(2)}));
      });
    });
  }
  chart.timeScale().fitContent();
}
document.querySelectorAll('#tfbar .tf').forEach(b=>b.addEventListener('click',()=>{
  document.querySelectorAll('#tfbar .tf').forEach(x=>x.classList.remove('on')); b.classList.add('on');
  drawChart(b.dataset.tf);
}));
drawChart('H1');
/* Candidate table: outcome filter buttons (counts on the button) + row dialog. */
const BODY=document.getElementById('cands-body');
function showGroup(code){
  BODY.querySelectorAll('tr[data-code]').forEach(tr=>{
    tr.style.display=(code==='all'||tr.dataset.code===code)?'':'none';});
  BODY.querySelectorAll('tr.grouphead').forEach(tr=>{
    const g=tr.dataset.group;
    tr.style.display=(code==='all'||code===g)?'':'none';});
  document.querySelectorAll('#fltbar .flt').forEach(x=>x.classList.toggle('on',x.dataset.code===code));
}
document.querySelectorAll('#fltbar .flt').forEach(b=>b.addEventListener('click',()=>showGroup(b.dataset.code)));
/* Bento group-card CTAs filter the same table. */
document.querySelectorAll('[data-filter]').forEach(b=>b.addEventListener('click',()=>{
  showGroup(b.dataset.filter);
  document.getElementById('cands-body').scrollIntoView({behavior:REDUCED?'auto':'smooth',block:'start'});
}));
BODY.addEventListener('click',e=>{
  const tr=e.target.closest('tr[data-code]'); if(!tr) return;
  const c=MODEL.groups.flatMap(g=>g.candidates)[Number(tr.dataset.idx)];
  if(!c) return;
  const g=MODEL.groups.find(g=>g.code===c.reason);
  const esc=x=>String(x==null?'':x).replace(/[&<>"']/g,
    ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const num=(v,d)=>typeof v!=='number'||!isFinite(v)?'—':v.toFixed(d);
  document.getElementById('dlg-body').innerHTML=
    '<h3>'+esc(c.time)+' UTC</h3><p class="mut" style="margin:0">'+(g?esc(g.title)+' — '+esc(g.meaning):'')+'</p>'+
    '<dl>'+
    '<div><dt>Entry</dt><dd>'+num(c.entry,2)+'</dd></div>'+
    '<div><dt>Stop</dt><dd>'+num(c.stop,2)+'</dd></div>'+
    '<div><dt>Target</dt><dd>'+num(c.target,2)+'</dd></div>'+
    '<div><dt>ATR at entry</dt><dd>'+num(c.atr,2)+'</dd></div>'+
    '<div><dt>Result</dt><dd>'+(typeof c.r!=='number'||!isFinite(c.r)?'—':(c.r>=0?'+':'')+c.r.toFixed(2)+'R')+'</dd></div>'+
    '<div><dt>Held</dt><dd>'+(typeof c.hold==='number'&&isFinite(c.hold)?c.hold+' bars':'—')+'</dd></div></dl>';
  document.getElementById('dlg').showModal();
});
</script>
</body>
</html>
"""


def _evidence_model() -> dict:
    from .evidence_surface import evidence_surface_model
    return evidence_surface_model()


def _evidence_section(model: dict) -> str:
    # Always the real map: a caller-supplied evidence dict
    # rendered its own verdict/playbooks as measured, and its
    # extra keys rode the embedded JSON whole.
    from .evidence_surface import render_evidence_section
    try:
        return render_evidence_section(_evidence_model())
    except Exception:  # noqa: BLE001 — named absence
        return render_evidence_section({})


def _num(value, default=0.0) -> float:
    v = _exact(value)
    return default if v is None else v


def _count(value) -> int:
    """A display count, capped: 1e18 / 10**400 rendered as a
    measured count (and overflowed float()). Exact-or-zero:
    2.9 is unknown, never truncated to a measured 2."""
    v = _count_or_none(value)
    if v is not None:
        return v
    exact = _exact(value)
    return MAX_COUNT if exact is not None and exact > MAX_COUNT else 0


def _rows(value) -> list:
    return [r for r in _plain_seq(value, 5001)
            if isinstance(r, dict)]


def _esc(value, cap=512) -> str:
    """Escaped bounded safe text: junk types render absent,
    never str(dict)/str(10**5000) (crash), a megabyte flood,
    or a secret/path dressed as a label (web6b)."""
    text = _safe_text(value, cap)
    return html.escape(text) if text is not None else ""


def _fmt(x, digits: int = 2) -> str:
    """Legacy numeric formatter (finite-or-zero); page sinks
    use _fmt_price, which dashes absent prices instead."""
    return f"{_num(x):,.{digits}f}"


def _fmt_price(value, dec: int = 2) -> str:
    v = _price(value)
    if v is None:
        return "—"
    # Never dress a hair-under price as the round number
    # above it (web10b): 2599.999 is not 2,600.00.
    while dec < 10 and round(v, dec) == round(round(v, dec)) \
            and round(v, dec) != v:
        dec += 1
    return f"{v:,.{dec}f}"


def _clean_candidate(c, code) -> dict:
    row = {
        "bar": _count_or_none(_get(c, "bar")),
        "time": _stamp(_get(c, "time")),
        "entry": _price(_get(c, "entry")),
        "stop": _price(_get(c, "stop")),
        "target": _price(_get(c, "target")),
        "atr": _price(_get(c, "atr")),
        "r": _r_value(_get(c, "r")),
        "reason": code,
        "hold": _count_or_none(_get(c, "hold")),
    }
    if code == "open":
        row["r"] = None
    if row["time"] is None or not _geometry_ok(row) or (
            code in _FINISHED and not _r_consistent(row)):
        row["r"] = None
    return row


def _normalized_groups(model) -> list:
    """Outcome groups a page may show: known codes only (title/
    meaning from OUTCOMES, never supplied), one group per code,
    exact counts, total R recomputed or bounded — a forged
    group/total/count never renders as measured."""
    groups, seen, dedup = [], set(), _TradeDedup()
    _raw_groups = _rows(_get(model, "groups"))
    _code_counts: dict = {}
    for _g in _raw_groups:
        _c = _text(_get(_g, "code"), 32)
        _code_counts[_c] = _code_counts.get(_c, 0) + 1
    for g in _raw_groups:
        code = _text(_get(g, "code"), 32)
        # Duplicate outcome group (web10b): first-wins hid
        # the dissenting second spelling whole.
        if code not in OUTCOMES or code in seen \
                or _code_counts.get(code, 0) > 1:
            continue
        seen.add(code)
        # One trade once, across groups too: ten copies of one
        # winner (or the same row in target AND stop) earned
        # TAKE on a forged page model.
        cands, duplicates = [], 0
        _raw_cands = _rows(_get(g, "candidates"))
        for c in _raw_cands[:MAX_GROUP_ROWS]:
            row = _clean_candidate(c, code)
            # One trade once across groups too, near spellings
            # included (chart5b/web6b).
            if dedup.is_duplicate(row):
                _poison_contradictory_twin(dedup, row)
                duplicates += 1
                continue
            cands.append(row)
        count = _count_or_none(_get(g, "count"))
        if len(_raw_cands) > MAX_GROUP_ROWS:
            # Rows past the cap are unseen dissent (web10b):
            # the count names them, so the book is truncated
            # and cannot earn, however clean the listed rows.
            count = max(count or 0, len(_raw_cands))
        if count is not None:
            count = max(len(cands), count - duplicates)
            if count > len(cands) \
                    and len(cands) < MAX_GROUP_ROWS:
                # A claimed count beyond the listed rows is
                # only honest as truncation at the row cap:
                # 100 claimed beside 1 listed earned TAKE on
                # trades that appear nowhere (web6b).
                count = len(cands)
        else:
            count = len(cands)
        if count == len(cands) and all(
                c["r"] is not None for c in cands):
            total_r = sum(c["r"] for c in cands)
        elif count > len(cands):
            total = _exact(_get(g, "total_r"))
            total_r = total if total is not None and abs(
                total) <= MAX_ABS_R * count else None
        else:
            total_r = None
        title, meaning = OUTCOMES[code]
        groups.append({"code": code, "title": title,
                       "meaning": meaning, "count": count,
                       "total_r": total_r, "candidates": cands})
    order = {code: i for i, code in enumerate(
        ("target", "stop", "timeout", "invalidation", "open"))}
    groups = sorted(groups, key=lambda g: order[g["code"]])
    return groups


def _normalized_hub(model) -> list:
    hub, seen = [], set()
    _tf_counts: dict = {}
    # Respelled/non-dict dissent (web11b): an "h1" down-quote
    # dropped beside the H1 up-quote first-wins.
    _raw_hub = _get(model, "hub")
    _hub_poison = isinstance(_raw_hub, (list, tuple)) and any(
        not isinstance(_h, dict)
        or _text(_get(_h, "tf"), 16)
        not in ("H1", "M15", "M30", "H4", "D1")
        for _h in _plain_seq(_raw_hub, 5001))
    for _h in _rows(_get(model, "hub")):
        _t = _text(_get(_h, "tf"), 16)
        _tf_counts[_t] = _tf_counts.get(_t, 0) + 1
    for h in _rows(_get(model, "hub")):
        tf = _text(_get(h, "tf"), 16)
        if tf not in ("H1", "M15", "M30", "H4", "D1") \
                or tf in seen:
            continue
        seen.add(tf)
        if _hub_poison or _tf_counts.get(tf, 0) > 1:
            # Duplicate TF quote (web10b): neither spelling
            # is the measured one.
            hub.append({"tf": tf, "available": False,
                        "reason": "no bars in this export"})
            continue
        last = _price(_get(h, "last_close"))
        atr = _price(_get(h, "atr"))
        _last_ts = _stamp(_get(h, "last_ts"))
        if _get(h, "available") is not True or last is None \
                or atr is None or atr > last / 4 \
                or not _count_or_none(_get(h, "bars")) \
                or _last_ts is None:
            hub.append({"tf": tf, "available": False,
                        "reason": "no bars in this export"})
            continue
        hub.append({
            "tf": tf, "available": True,
            "trend": _text(_get(h, "trend"), 32)
            if _text(_get(h, "trend"), 32) in (
                "up", "down", "mixed", "flat", "unknown")
            else "unknown",
            "regime": _text(_get(h, "regime"), 32)
            if _text(_get(h, "regime"), 32) in (
                "expansion", "contraction", "normal", "unknown")
            else "unknown",
            "last_close": last, "atr": atr,
            "last_ts": _last_ts,
            "bars": _count_or_none(_get(h, "bars"))})
    return hub


def _hub_rows(model: dict) -> str:
    rows = []
    for h in _normalized_hub(model):
        if not h["available"]:
            rows.append(f"<tr><td>{h['tf']}</td>"
                        f"<td>No bars in this export</td></tr>")
            continue
        trend = h["trend"]
        cls = "up" if trend == "up" else "dn" if trend == "down" else ""
        # The bar time rides the row: a years-old close
        # presented bare reads as the current price (web6b).
        _when = html.escape(h["last_ts"]) if h["last_ts"] \
            else "time unknown"
        rows.append(
            f"<tr><td><b>{h['tf']}</b> · "
            f"<span class=\"{cls}\">{trend}</span> · "
            f"{h['regime']}</td>"
            f"<td>{h['last_close']:,.2f} · ATR "
            f"{h['atr']:,.2f} · {_when}</td></tr>")
    return "\n".join(rows)


def _outcome_bars(model: dict) -> str:
    groups = _normalized_groups(model)
    total = max(1, sum(g["count"] for g in groups))
    colors = {"target": "#34c487", "stop": "#ef5350",
              "timeout": "#f0b90b", "invalidation": "#9aa3b2",
              "open": "#38bdf8"}
    rows = []
    for g in groups:
        pct = 100.0 * g["count"] / total
        rows.append(
            f"<div class=\"row\"><span>{_esc(g['title'])}</span>"
            f"<span class=\"bar\"><i style=\"width:{pct:.1f}%;"
            f"background:{colors[g['code']]}\"></i></span>"
            f"<span class=\"n\">{g['count']}</span></div>")
    return ("<div class=\"mut\" style=\"margin-top:14px\">Outcomes — "
            "share of all trades</div>" + "\n".join(rows))


def _group_cards(model: dict) -> str:
    cards = []
    for g in _normalized_groups(model):
        total_r = g["total_r"]
        if total_r is None:
            total_html, cls = "— R in total", ""
        else:
            cls = ("up" if total_r > 0 else "dn"
                   if total_r < 0 else "") \
                if round(total_r, 2) != 0 else ""
            total_html = f"{_fmt_r(total_r)} in total"
        cards.append(
            f"<div class=\"card\" data-spot style=\"margin-bottom:14px\">"
            f"<h3>{_esc(g['title'])} · {g['count']}</h3>"
            f"<div class=\"mut\">{_esc(g['meaning'])}</div>"
            f"<div style=\"margin-top:8px;font-family:var(--font-num);"
            f"font-size:18px\" class=\"{cls}\">{total_html}</div>"
            f"<button class=\"cta\" data-filter=\"{g['code']}\">"
            f"Show these trades →</button></div>")
    return "\n".join(cards)


def _cand_rows(model: dict) -> str:
    out = []
    emitted = 0
    for g in _normalized_groups(model):
        code = g["code"]
        out.append(
            f"<tr class=\"grouphead\" data-group=\"{code}\">"
            f"<td colspan=\"8\">{_esc(g['title'])} — "
            f"{g['count']} trade(s) · "
            f"{_esc(g['meaning'])}</td></tr>")
        for c in g["candidates"]:
            if emitted >= MAX_GROUP_ROWS:
                break
            emitted += 1
            r = c["r"]
            cls = ("up" if r > 0 else "dn" if r < 0 else "") \
                if r is not None else ""
            out.append(
                f"<tr data-code=\"{code}\" data-idx=\"{emitted - 1}\" "
                f"data-time=\"{_esc(c['time'], 64)}\">"
                f"<td>{_esc(c['time'], 64) or '—'}</td>"
                f"<td>{_fmt_price(c['entry'])}</td>"
                f"<td>{_fmt_price(c['stop'])}</td>"
                f"<td>{_fmt_price(c['target'])}</td>"
                f"<td>{_fmt_price(c['atr'])}</td>"
                f"<td class=\"{cls}\">"
                f"{'—' if r is None else _fmt_r(r)}</td>"
                f"<td>{'—' if c['hold'] is None else c['hold']}</td>"
                f"<td><span class=\"badge {code}\">"
                f"{_esc(g['title'])}</span></td></tr>")
    return "\n".join(out)


def _reader_section(model: dict) -> str:
    """The reader evidence section, or its named absence."""
    reader = _get(model, "reader") if isinstance(model, dict) else None
    reader = _clean_reader(reader) \
        if isinstance(reader, dict) else None
    if not isinstance(reader, dict) \
            or _get(reader, "available") is not True:
        line = _safe_text(_get(reader, "verdict_line"), 512) \
            if isinstance(reader, dict) else None
        return ('<p class="reader-verdict">'
                + html.escape(line or
                              "Reader: no measurement on this page.")
                + "</p>")
    state_word = {"agree": "agrees", "conflict": "fights it",
                  "neutral": "no direction", "missing": "no data"}
    rows = []
    seen_tf = set()
    _tf_counts = {}
    for _r in _rows(_get(reader, "rows"))[:20]:
        _t = _text(_get(_r, "tf"), 16)
        _tf_counts[_t] = _tf_counts.get(_t, 0) + 1
    for r in _rows(_get(reader, "rows"))[:20]:
        tf = _text(_get(r, "tf"), 16)
        if tf not in _READER_TFS or tf in seen_tf \
                or _tf_counts.get(tf, 0) > 1:
            continue
        seen_tf.add(tf)
        poc_v = _price(_get(r, "poc"))
        poc = _fmt_price(poc_v, 1)
        band = _plain_seq(_get(r, "ote_band"), 2)
        ote = "—"
        if len(band) == 2:
            lo, hi = _price(band[0]), _price(band[1])
            if lo is not None and hi is not None and lo <= hi:
                ote = f"{_fmt_price(lo, 1)}–{_fmt_price(hi, 1)}"
        bias = _text(_get(r, "bias_word"), 32)
        bias = bias if bias in (
            "long", "short", "flat", "no data") else "no data"
        bias_cls = ("up" if bias == "long"
                    else "dn" if bias == "short" else "")
        state = _text(_get(r, "state"), 32)
        state = state if state in state_word else "missing"
        rows.append(
            f"<tr><td>{_esc(tf, 16)}</td>"
            f"<td class=\"{bias_cls}\">{bias}</td>"
            f"<td>{_esc(_get(r, 'phase'), 64) or '—'}</td>"
            f"<td><span class=\"pillstate {state}\">"
            f"{state_word[state]}</span></td>"
            f"<td>{poc}</td><td>{ote}</td>"
            f"<td>{_esc(_get(r, 'reaction'), 128) or '—'}</td></tr>")
    lines = "".join(
        f"<p>{_esc(_get(reader, k), 512)}</p>"
        for k in ("confluence_line", "entry_line", "validity_line")
        if _safe_text(_get(reader, k), 512))
    as_of = _stamp(_get(reader, "as_of"))
    as_of_html = (f'<p class="mut">Read on closed bars as of '
                  f"{html.escape(as_of)} UTC.</p>" if as_of else "")
    return (
        f'<p class="reader-verdict">'
        f"{_esc(_get(reader, 'verdict_line'), 512)}</p>"
        f'<div class="reader-lines">{lines}</div>'
        f'<div class="tblwrap"><table class="reader"><thead><tr>'
        f"<th>Timeframe</th><th>Bias</th><th>Phase</th><th>State</th>"
        f"<th>Point of control</th><th>OTE band</th>"
        f"<th>Reaction at the level</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>{as_of_html}")


_SESSION_COLORS = {
    "asia": "#38bdf8", "london": "#f0b90b",
    "overlap": "#a78bfa", "newyork": "#34c487",
    "off": "#9aa3b2", "unknown": "#64748b",
}
_SESSION_PLAIN = {
    "asia": "Asia", "london": "London",
    "overlap": "London/New York overlap", "newyork": "New York",
    "off": "off-hours", "unknown": "session not stamped",
}


def _coverage_section(model: dict) -> str:
    """Session coverage, design-first (round 5): verdict first
    (serif), a KPI strip, a Tremor CategoryBar of candidate
    share, a Tremor Tracker strip in day order (blind sessions
    named in place), then the exact table with a DeltaBar for
    total R. Only self-consistent sessions render: known code,
    exact counts, finished <= candidates, bounded total R —
    expectancy and absent/blind are derived, never supplied
    (a junk verdict_line crashed; finished=99 of 2 fabricated)."""
    cov = _get(model, "coverage") if isinstance(model, dict) else None
    if not isinstance(cov, dict) or not cov:
        return ('<p class="reader-verdict">Coverage: no '
                'measurement on this page.</p>')
    sessions, seen = [], set()
    _sess_counts: dict = {}
    for _row in _rows(_get(cov, "sessions")):
        _c = _text(_get(_row, "session"), 32)
        _sess_counts[_c] = _sess_counts.get(_c, 0) + 1
    for row in _rows(_get(cov, "sessions")):
        code = _text(_get(row, "session"), 32)
        if code not in _SESSION_COLORS or code in seen \
                or _sess_counts.get(code, 0) > 1:
            continue
        seen.add(code)
        cand = _count_or_none(_get(row, "candidates"))
        fin = _count_or_none(_get(row, "finished"))
        total_r = _exact(_get(row, "total_r"))
        if cand is None or fin is None or fin > cand \
                or total_r is None \
                or abs(total_r) > MAX_ABS_R * fin:
            continue
        sessions.append({
            "session": code, "plain": _SESSION_PLAIN[code],
            "candidates": cand, "finished": fin,
            "total_r": total_r,
            "expectancy": total_r / fin if fin else None,
            "present": cand > 0})
    if sessions:
        # A missing canonical session is blind, not omitted:
        # a subset report read as "across all 1 sessions".
        present_codes = {s["session"] for s in sessions}
        for code in _SESSION_COLORS:
            if code != "unknown" and code not in present_codes:
                sessions.append({
                    "session": code, "plain": _SESSION_PLAIN[code],
                    "candidates": 0, "finished": 0, "total_r": 0.0,
                    "expectancy": None, "present": False})
    order = {c: i for i, c in enumerate(_SESSION_COLORS)}
    sessions.sort(key=lambda s: order[s["session"]])
    present = [s for s in sessions if s["present"]]
    canonical = [s for s in sessions if s["session"] != "unknown"]
    absent = [s for s in canonical if not s["present"]]
    total = sum(s["candidates"] for s in sessions)
    finished = sum(s["finished"] for s in sessions)
    present_canonical = sum(1 for s in canonical if s["present"])
    if not total:
        verdict_text = ("No candidate constructed in any session — "
                        "this route's session coverage is empty.")
    elif absent:
        verdict_text = (
            f"{total} candidates, none in "
            + ", ".join(s["plain"] for s in absent)
            + " — the route is blind there on this replay.")
    else:
        verdict_text = (f"{total} candidates across all "
                        f"{len(canonical)} sessions on this replay.")
    verdict = (f'<p class="reader-verdict">'
               f"{html.escape(verdict_text)}</p>")

    cells = []
    for s in canonical:
        name = html.escape(s["plain"])
        if s["present"]:
            share = 100.0 * s["candidates"] / total if total else 0.0
            cells.append(
                f'<div class="cell" style="border-top:3px solid '
                f'{_SESSION_COLORS[s["session"]]}">'
                f'<div class="name">{name}</div>'
                f'<div class="n">{s["candidates"]}</div>'
                f'<div class="sub">candidates · {_share_text(share)} '
                f'of the route</div></div>')
        else:
            cells.append(
                f'<div class="cell blind"><div class="name">'
                f'{name}</div><div class="n">blind</div>'
                f'<div class="sub">no candidate constructed'
                f'</div></div>')
    tracker = ""
    if cells:
        blind_names = ", ".join(s["plain"] for s in absent)
        label = html.escape(
            f"Session tracker: {present_canonical} of "
            f"{len(canonical)} sessions have candidates"
            + (f"; blind in {blind_names}" if blind_names else ""))
        tracker = (f'<div class="tracker" role="img" '
                   f'aria-label="{label}">'
                   + "".join(cells) + "</div>")
    if not present:
        return verdict + tracker

    blind_note = ("none — every session fires" if not absent
                  else "named below, not hidden")
    kpis = (
        '<div class="cov-kpis">'
        f'<div class="cov-kpi"><div class="lbl">Sessions '
        f'with candidates</div><div class="val">'
        f'{present_canonical} of {len(canonical)}</div>'
        f'<div class="note">in day order below</div></div>'
        f'<div class="cov-kpi"><div class="lbl">Candidates'
        f'</div><div class="val">{total}</div>'
        f'<div class="note">constructed by this route</div>'
        f'</div>'
        f'<div class="cov-kpi"><div class="lbl">Finished'
        f'</div><div class="val">{finished}</div>'
        f'<div class="note">closed, so R is real</div></div>'
        f'<div class="cov-kpi{" blind" if absent else ""}">'
        f'<div class="lbl">Blind sessions</div>'
        f'<div class="val">{len(absent)}</div>'
        f'<div class="note">{blind_note}</div></div></div>')

    segs, legend = [], []
    for s in present:
        share = 100.0 * s["candidates"] / total if total else 0.0
        color = _SESSION_COLORS[s["session"]]
        segs.append(
            f'<i style="width:{share:.2f}%;background:{color}" '
            f'title="{html.escape(s["plain"])}: '
            f'{s["candidates"]} ({_share_text(share)})"></i>')
        legend.append(
            f'<span><span class="dot" style="background:'
            f'{color}"></span>{html.escape(s["plain"])} '
            f'<b>{s["candidates"]} · {_share_text(share)}</b></span>')
    catbar = (
        '<div class="mut">Where the candidates come from — '
        'share of all candidates</div>'
        '<div class="catbar" role="img" aria-label="Candidate '
        'share by session">' + "".join(segs) + "</div>"
        '<div class="catlegend">' + "".join(legend) + "</div>")

    max_abs = max((abs(s["total_r"]) for s in present),
                  default=0.0) or 1.0
    rows = []
    for s in present:
        exp = s["expectancy"]
        cls = ("up" if exp > 0 else "dn" if exp < 0 else "") \
            if exp is not None and round(exp, 2) != 0 else ""
        share = 100.0 * s["candidates"] / total if total else 0.0
        width = 50.0 * abs(s["total_r"]) / max_abs
        side = "left:50%" if s["total_r"] >= 0 else "right:50%"
        bar_color = "var(--hud-up)" if s["total_r"] >= 0 \
            else "var(--hud-dn)"
        rows.append(
            f"<tr><td>{html.escape(s['plain'])}</td>"
            f"<td>{s['candidates']} "
            f"<span class=\"share\">({_share_text(share)})</span></td>"
            f"<td>{s['finished']}</td>"
            f'<td><div class="deltabar" role="img" '
            f'aria-label="total {_fmt_r(s["total_r"])}">'
            f'<i style="{side};width:{width:.1f}%;'
            f'background:{bar_color}"></i></div></td>'
            f"<td class=\"{cls}\">{_fmt_r(s['total_r'])}</td>"
            f"<td>{'—' if exp is None else _fmt_r(exp)}</td>"
            f"</tr>")
    table = (
        '<div class="tblwrap"><table class="reader"><thead><tr>'
        "<th>Session</th><th>Candidates</th><th>Finished</th>"
        "<th>Total R, from zero</th><th>Total</th>"
        "<th>Per trade</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>")
    absent_line = ""
    if absent:
        absent_line = (
            '<p class="mut">No candidate constructed in '
            + html.escape(", ".join(s["plain"] for s in absent))
            + " — blind there on this replay.</p>")
    return verdict + kpis + catbar + tracker + table + absent_line


def _reaction_text(value) -> str:
    text = _safe_text(value, 128) or ""
    return text if re.fullmatch(
        r"displacement (absent|none|weak|strong), "
        r"acceptance (absent|accepted|forming|rejected)",
        text) else ""


def _clean_reader(reader, last_close=None):
    """Reader model as embedded/rendered: whitelisted fields,
    known bias/state words, real prices — junk never rides the
    JSON even where the visible section already dashed it."""
    if not isinstance(reader, dict):
        return None
    if _get(reader, "available") is not True:
        return {"available": False,
                "verdict_line": _safe_text(
                    _get(reader, "verdict_line"), 512),
                "rows": [], "as_of": None,
                "confluence_line": None, "entry_line": None,
                "validity_line": None}
    # Withdrawn evidence / dissent past the cap or behind a
    # duplicate TF (chart10c), as reader_page.
    _raw_rows = _get(reader, "rows")
    _raw = _rows(_raw_rows)
    _tfs = [_text(_get(r, "tf"), 16) for r in _raw]
    # Unreadable/respelled dissent (web11b): generator rows, a
    # nested row list, a non-dict row, or an "h1" conflict twin
    # dropped beside an "all agree" line.
    _unreadable = (
        not isinstance(_raw_rows, (list, tuple))
        or len(_raw) != len(_raw_rows)
        or any(tf not in _READER_TFS for tf in _tfs))
    _revoked_extra = re.compile(
        r"(?i)\b(obsolete|expires?|expiring|stale|archived|"
        r"demoted|no longer valid|do not use|outdated)\b")
    _as_of_raw = _get(reader, "as_of")
    _as_of_bad = _as_of_raw is not None and \
        _stamp(_as_of_raw) is None
    if _as_of_bad or _unreadable or len(_raw) > 20 \
            or len(set(_tfs)) != len(_tfs) or any(
            _phrase_dissent(_text(_get(reader, k), 512)
                            or "")
            for k in ("verdict_line", "confluence_line",
                      "entry_line", "validity_line")) or any(
            _revoked_extra.search(_text(_get(reader, k), 512)
                                  or "")
            for k in ("verdict_line", "confluence_line",
                      "entry_line", "validity_line")) or any(
            evidence_revoked(_get(reader, k)) for k in (
                "verdict_line", "confluence_line",
                "entry_line", "validity_line")) or any(
            evidence_revoked(_text(_get(r, "state"), 32))
            or evidence_revoked(_text(_get(r, "bias_word"), 32))
            for r in _raw):
        return {"available": False,
                "verdict_line": "Reader: evidence withdrawn "
                                "or incomplete — not current.",
                "rows": [], "as_of": None,
                "confluence_line": None, "entry_line": None,
                "validity_line": None}
    rows, seen = [], set()
    _tf_counts = {}
    for _r in _rows(_get(reader, "rows"))[:20]:
        _t = _text(_get(_r, "tf"), 16)
        _tf_counts[_t] = _tf_counts.get(_t, 0) + 1
    for r in _rows(_get(reader, "rows"))[:20]:
        tf = _text(_get(r, "tf"), 16)
        if tf not in _READER_TFS or tf in seen \
                or _tf_counts.get(tf, 0) > 1:
            continue
        seen.add(tf)
        band = _plain_seq(_get(r, "ote_band"), 2)
        ote = None
        if len(band) == 2:
            lo, hi = _price(band[0]), _price(band[1])
            if lo is not None and hi is not None and lo <= hi \
                    and (last_close is None or (
                        last_close / 2 <= lo
                        and hi <= last_close * 2)):
                ote = [lo, hi]
        _poc = _price(_get(r, "poc"))
        if _poc is not None and last_close is not None \
                and not last_close / 2 <= _poc <= last_close * 2:
            _poc = None  # far POC is corrupt, not analysis
        rows.append({
            "tf": tf,
            "bias_word": _text(_get(r, "bias_word"), 32)
            if _text(_get(r, "bias_word"), 32) in (
                "long", "short", "flat", "no data") else "no data",
            # Phase/reaction are closed vocabularies in the
            # reader itself; free text there forged a status.
            "phase": _text(_get(r, "phase"), 64)
            if _text(_get(r, "phase"), 64) in (
                "trend", "range", "unknown") else "",
            "state": _text(_get(r, "state"), 32)
            if _text(_get(r, "state"), 32) in (
                "agree", "conflict", "neutral", "missing")
            else "missing",
            "poc": _poc, "ote_band": ote,
            "reaction": _reaction_text(_get(r, "reaction"))})
    _verdict = _safe_text(_get(reader, "verdict_line"), 512)
    if _verdict and re.search(
            r"\ball\b[^.]*\bagree", _verdict.casefold()) \
            and any(r["state"] in ("conflict", "missing",
                                   "neutral") for r in rows):
        _verdict = "Reader rows disagree — no unanimous read."
    out = {"available": True,
           "verdict_line": _verdict,
           "rows": rows, "as_of": _stamp(_get(reader, "as_of"))}
    for k in ("confluence_line", "entry_line", "validity_line"):
        out[k] = _safe_text(_get(reader, k), 512)
    return out


def _clean_coverage(cov):
    if not isinstance(cov, dict):
        return None
    # Unreadable/respelled dissent (web11b): generator sessions
    # or a "London" loser row dropped beside "london" winners.
    _raw_sessions = _get(cov, "sessions")
    if not isinstance(_raw_sessions, (list, tuple)) or any(
            not isinstance(_r, dict)
            or _text(_get(_r, "session"), 32)
            not in _SESSION_COLORS
            for _r in _plain_seq(_raw_sessions, 5001)):
        return None
    sessions, seen = [], set()
    _sess_counts: dict = {}
    for _row in _rows(_get(cov, "sessions")):
        _c = _text(_get(_row, "session"), 32)
        _sess_counts[_c] = _sess_counts.get(_c, 0) + 1
    for row in _rows(_get(cov, "sessions")):
        code = _text(_get(row, "session"), 32)
        if code not in _SESSION_COLORS or code in seen \
                or _sess_counts.get(code, 0) > 1:
            continue
        seen.add(code)
        cand = _count_or_none(_get(row, "candidates"))
        fin = _count_or_none(_get(row, "finished"))
        total_r = _exact(_get(row, "total_r"))
        if cand is None or fin is None or fin > cand \
                or total_r is None \
                or abs(total_r) > MAX_ABS_R * fin:
            continue
        sessions.append({
            "session": code, "plain": _SESSION_PLAIN[code],
            "candidates": cand, "finished": fin,
            "total_r": total_r,
            "expectancy": total_r / fin if fin else None,
            "present": cand > 0})
    if sessions:
        present_codes = {s["session"] for s in sessions}
        for code in _SESSION_COLORS:
            if code != "unknown" and code not in present_codes:
                sessions.append({
                    "session": code, "plain": _SESSION_PLAIN[code],
                    "candidates": 0, "finished": 0, "total_r": 0.0,
                    "expectancy": None, "present": False})
        order = {c: i for i, c in enumerate(_SESSION_COLORS)}
        sessions.sort(key=lambda s: order[s["session"]])
    return {"sessions": sessions,
            "absent_sessions": [s["session"] for s in sessions
                                if s["session"] != "unknown"
                                and not s["present"]],
            "candidates": sum(s["candidates"] for s in sessions),
            "verdict_line": _safe_text(_get(cov, "verdict_line"), 512)}


def _normalized_summary(model):
    """Summary numbers that can all be true, or Nones: wins<=n,
    win_rate in [0,1] agreeing with wins/n, total agreeing with
    expectancy*n, PF non-negative. A contradictory summary
    (TAKE on n=0, 500% winners) never renders as measured."""
    s = _get(model, "summary") if isinstance(model, dict) else None
    s = s if isinstance(s, dict) else {}
    n = _count_or_none(_get(s, "n"))
    wins = _count_or_none(_get(s, "wins"))
    exp = _r_value(_get(s, "expectancy"))
    total = _exact(_get(s, "total_r"))
    win_rate = _exact(_get(s, "win_rate"))
    pf = _exact(_get(s, "profit_factor"))
    if pf is not None and not 0 <= pf <= 1e6:
        pf = None
    if pf is not None and wins is not None and n is not None \
            and wins == n and n:
        pf = None  # no losing trade: PF is undefined, not a number
    if pf is not None and total is not None and n:
        # PF and total must agree in sign and size (web9b):
        # PF 99 beside a -5R total dressed a losing book.
        if (pf > 1.0 and total <= 0) or (pf < 1.0 and total >= 0) \
                or (pf == 1.0 and abs(total) > 0.01 * max(1, n)):
            pf = None
        elif pf != 1.0 and wins is not None:
            _gl = total / (pf - 1.0)
            if _gl < 0 or _gl > MAX_ABS_R * max(1, n - wins) \
                    or pf * _gl > MAX_ABS_R * max(1, wins):
                pf = None
    ok = n is not None and wins is not None and wins <= n
    if ok and n == 0:
        ok = wins == 0 and exp in (None, 0.0) \
            and total in (None, 0.0) and win_rate in (None, 0.0)
    if ok and n:
        ok = exp is not None and total is not None \
            and win_rate is not None and 0.0 <= win_rate <= 1.0 \
            and abs(total) <= MAX_ABS_R * n \
            and abs(total - exp * n) <= 0.01 * max(1, n) \
            and abs(win_rate - wins / n) <= 0.01
    if not ok:
        return {"n": None, "wins": None, "expectancy": None,
                "total_r": None, "win_rate": None,
                "profit_factor": None}, False
    return {"n": n, "wins": wins, "expectancy": exp,
            "total_r": total, "win_rate": win_rate,
            "profit_factor": pf}, True


def _clean_charts(model) -> dict:
    """Chart payload LWC can draw: known TFs, cleaned bars
    (finite positive OHLC, unique ascending non-future times),
    RSI in [0,100] at bar times. Junk bars blanked the chart."""
    charts = _get(model, "charts") if isinstance(model, dict) else None
    charts = charts if isinstance(charts, dict) else {}
    out = {}
    for tf in CHART_TFS:
        entry = _get(charts, tf)
        if not isinstance(entry, dict):
            continue
        bars = []
        # Contradictory duplicate bars/RSI (web11b): one stamp
        # at two prices is two series spliced; neither rides.
        _bar_claims: dict = {}
        _rsi_claims: dict = {}
        for _b in _plain_seq(_get(entry, "bars"), 100000):
            if isinstance(_b, dict):
                _bar_claims.setdefault(
                    repr(_get(_b, "time")), set()).add(tuple(
                        _price(_get(_b, _k)) for _k in
                        ("open", "high", "low", "close")))
        for _p in _plain_seq(_get(entry, "rsi"), 5000):
            if isinstance(_p, dict):
                _rsi_claims.setdefault(
                    repr(_get(_p, "time")), set()).add(
                        _exact(_get(_p, "value")))
        _bar_conflict = {_t for _t, _v in _bar_claims.items()
                         if len(_v) > 1}
        _rsi_conflict = {_t for _t, _v in _rsi_claims.items()
                         if len(_v) > 1}
        _raw_bars = _get(entry, "bars")
        if isinstance(_raw_bars, list):
            _raw_bars = list.__getitem__(
                _raw_bars, slice(-100000, None))
        elif isinstance(_raw_bars, tuple):
            _raw_bars = tuple.__getitem__(
                _raw_bars, slice(-100000, None))
        else:
            _raw_bars = []
        for b in clean_bar_dicts(_raw_bars):
            # Every OHLC leg is a price (a 9e14 high beside a
            # sane close destroyed the axis), the time is an
            # epoch int (a day string crashed the future check
            # and LWC ordering), and a bar spanning >2x its own
            # low is corrupt for this instrument.
            if repr(b.get("time")) in _bar_conflict:
                continue
            if any(_price(b[k]) is None for k in
                   ("open", "high", "low", "close")):
                continue
            if b["high"] > 2.0 * b["low"]:
                continue
            t = b["time"]
            if isinstance(t, str):
                try:
                    t = int(datetime.strptime(
                        t, "%Y-%m-%d").replace(
                        tzinfo=timezone.utc).timestamp())
                except ValueError:
                    continue
            if not 0 <= t <= _time.time() + 3600:
                continue
            if bars and not 0.5 <= b["close"] \
                    / bars[-1]["close"] <= 2.0:
                continue  # 100x jump bar destroys the axis
            vol = _exact(b.get("volume"))
            bars.append({**b, "time": t, "volume":
                         vol if vol is not None
                         and 0 < vol <= 1e12 else 0.0})
        bars = bars[-MAX_BARS:]
        times = {b["time"] for b in bars}
        rsi, seen = [], set()
        for point in _plain_seq(_get(entry, "rsi"), 5000):
            if not isinstance(point, dict):
                continue
            raw_t = _get(point, "time")
            t = int.__int__(raw_t) if isinstance(raw_t, int) \
                and not isinstance(raw_t, bool) else None
            v = _exact(_get(point, "value"))
            if repr(raw_t) in _rsi_conflict:
                continue
            if t in times and t not in seen and v is not None \
                    and 0.0 <= v <= 100.0:
                seen.add(t)
                rsi.append({"time": t, "value": v})
        rsi.sort(key=lambda p: p["time"])
        out[tf] = {"tf": tf, "bars": bars, "rsi": rsi,
                   "last_close": bars[-1]["close"] if bars else None,
                   "last_time": bars[-1]["time"] if bars else None}
    return out


def _book_unreadable(model) -> bool:
    """Dissent the normalizer would silently drop (web11b): a
    respelled/unknown group code, a generator/set/nested
    candidate wrapper, a non-dict row, or groups past the scan
    cap.  Any of these beside a claimed summary voids it —
    unseen rows may dissent, so they never earn TAKE."""
    raw = _get(model, "groups")
    if raw is None:
        return False
    if not isinstance(raw, (list, tuple)):
        return True
    if len(raw) > 5001:
        return True
    for group in _plain_seq(raw, 5001):
        if not isinstance(group, dict):
            return True
        if _text(_get(group, "code"), 32) not in OUTCOMES:
            return True
        cands = _get(group, "candidates")
        if cands is None:
            continue
        if not isinstance(cands, (list, tuple)):
            return True
        if any(not isinstance(c, dict)
               for c in _plain_seq(cands, 5001)):
            return True
    # Claim-instrument coherence (web11b): a gold-scale book
    # under a silver/JPY/oil/major-FX symbol is another
    # instrument's trades wearing this page's verdict.
    symbol = (_text(_get(model, "symbol"), 32) or "").upper()
    symbol = symbol.replace("/", "").replace("_", "")
    _caps = {"XAGUSD": 500.0, "XAG": 500.0, "SILVER": 500.0,
             "USOIL": 1000.0, "WTIUSD": 1000.0,
             "UKOIL": 1000.0, "BRENT": 1000.0,
             "EURUSD": 10.0, "GBPUSD": 10.0, "AUDUSD": 10.0,
             "NZDUSD": 10.0, "USDCAD": 10.0, "USDCHF": 10.0}
    cap = _caps.get(symbol)
    if cap is None and symbol.endswith("JPY"):
        cap = 1000.0
    if cap is not None:
        h1 = _get(model, "h1")
        last = _price(_get(h1, "last_close")) \
            if isinstance(h1, dict) else None
        if last is not None and last > cap:
            return True
        for group in _plain_seq(raw, 5001):
            if isinstance(group, dict):
                for cand in _plain_seq(
                        _get(group, "candidates"), 5001):
                    entry = _price(_get(cand, "entry")) \
                        if isinstance(cand, dict) else None
                    if entry is not None and entry > cap:
                        return True
    return False


def build_signal_web_page(model, _restore=None) -> str:
    """The self-contained signal-web page for a model dict.

    Total on a degenerate model and fail-closed: every section
    is normalized before rendering (known outcomes, exact
    counts, dash for absent numbers, TAKE only when the summary
    itself earns it), the embedded JSON is the cleaned model —
    never the caller's unbounded/junk payload — and placeholder
    substitution is single-pass (a payload %%N%% stays literal).
    """
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore()
    if not isinstance(model, dict):
        model = {}
    # Phrase/twin/container dissent beside the exact TAKE
    # claim (web12b) voids the summary below.  Generator
    # TOCTOU (web13b): a callback flipping verdict/from/
    # chat/summary mid-scan changes the fingerprint and
    # voids the claim it tried to mint.
    _fp13 = _record_fingerprint(model)
    _dissent = _model_dissent(model)
    if _record_fingerprint(model) != _fp13:
        _dissent = True
    if _restore is not None:
        _restore()
    lwc = _LWC_BUNDLE.read_text(encoding="utf-8")
    summary, summary_ok = _normalized_summary(model)
    as_of = _stamp(_get(model, "as_of")) or "unknown"
    groups = _normalized_groups(model)
    if summary_ok and _book_unreadable(model):
        summary_ok = False
        summary = {"n": None, "wins": None, "expectancy": None,
                   "total_r": None, "win_rate": None,
                   "profit_factor": None}
    _claimed_take = _text(_get(model, "verdict"), 32) == "TAKE"
    if _dissent and _claimed_take:
        summary_ok = False
        summary = {"n": None, "wins": None, "expectancy": None,
                   "total_r": None, "win_rate": None,
                   "profit_factor": None}
    if summary_ok and not groups and summary["n"]:
        # A summary with no candidate book beneath it is a
        # claim, not a measurement (chart6b): TAKE needs the
        # trades themselves on the page.
        summary_ok = False
        summary = {"n": None, "wins": None, "expectancy": None,
                   "total_r": None, "win_rate": None,
                   "profit_factor": None}
    if summary_ok and groups:
        # The summary must agree with the candidate groups it
        # summarizes: TAKE on a forged summary beside a book of
        # stop-outs is a fabricated verdict.
        finished_groups = [g for g in groups
                           if g["code"] in _FINISHED]
        group_n = sum(g["count"] for g in finished_groups)
        # Group counts include corrupt rows (r absent) the
        # summary rightly excludes, so exact agreement is only
        # checkable when every finished group is fully listed.
        if all(g["count"] == len(g["candidates"])
               for g in finished_groups):
            judged = [c for g in finished_groups
                      for c in g["candidates"] if c["r"] is not None]
            if summary["n"] != len(judged) or summary["wins"] != sum(
                    1 for c in judged if c["r"] > 0) or (
                    summary["total_r"] is not None and abs(
                        summary["total_r"]
                        - sum(c["r"] for c in judged))
                    > 0.01 * max(1, len(judged))):
                summary_ok = False
            else:
                # PF is the book's own, never the claimed one:
                # a forged 999 beside a 1.2 book earned TAKE.
                gross_win = sum(c["r"] for c in judged
                                if c["r"] > 0)
                gross_loss = -sum(c["r"] for c in judged
                                  if c["r"] <= 0)
                summary["profit_factor"] = (
                    gross_win / gross_loss
                    if gross_loss > 0 else None)
        elif summary["n"] is None or summary["n"] > group_n or (
                all(g["total_r"] is not None
                    for g in finished_groups)
                and summary["total_r"] is not None
                and abs(summary["total_r"] - sum(
                    g["total_r"] for g in finished_groups))
                > 0.01 * max(1, group_n)):
            summary_ok = False
        else:
            # Truncated book: the listed rows are a subset, so
            # wins/total must be reachable by adding the
            # unlisted remainder (chart6b).
            _listed = [c for g in finished_groups
                       for c in g["candidates"]
                       if c["r"] is not None]
            _unlisted = group_n - len(_listed)
            _listed_wins = sum(1 for c in _listed
                               if c["r"] > 0)
            if summary["wins"] is not None and not (
                    _listed_wins <= summary["wins"]
                    <= _listed_wins + _unlisted):
                summary_ok = False
            if summary["total_r"] is not None and abs(
                    summary["total_r"]
                    - sum(c["r"] for c in _listed)) \
                    > MAX_ABS_R * _unlisted + 0.01 * max(
                        1, group_n):
                summary_ok = False
            if not summary_ok:
                summary = {"n": None, "wins": None,
                           "expectancy": None,
                           "total_r": None, "win_rate": None,
                           "profit_factor": None}
        if not summary_ok:
            summary = {"n": None, "wins": None, "expectancy": None,
                       "total_r": None, "win_rate": None,
                       "profit_factor": None}
    if summary_ok and as_of != "unknown":
        _as_of_epoch = _stamp_epoch(as_of)
        if any(_stamp_epoch(c.get("time")) > _as_of_epoch
               for g in groups for c in g["candidates"]):
            # Trades after the export stamp are lookahead.
            summary_ok = False
            summary = {"n": None, "wins": None,
                       "expectancy": None, "total_r": None,
                       "win_rate": None, "profit_factor": None}
    hub = _normalized_hub(model)
    charts = _clean_charts(model)
    h1_raw = _get(model, "h1")
    h1 = h1_raw if isinstance(h1_raw, dict) else {}
    last_close = _price(_get(h1, "last_close"))
    h1_atr = _price(_get(h1, "atr"))
    if h1_atr is not None and (last_close is None
                               or h1_atr > last_close / 4):
        h1_atr = None
    if last_close is not None:
        # Hub rows contradicting the H1 last price by scale
        # are corrupt, not a second quote (chart6b).
        for _h in hub:
            if _h["available"] and not (
                    last_close / 2 <= _h["last_close"]
                    <= last_close * 2):
                _h["available"] = False
                _h["reason"] = "no bars in this export"
    rsi_v = _exact(_get(h1, "rsi"))
    h1_rsi = rsi_v if rsi_v is not None and 0.0 <= rsi_v <= 100.0 \
        else None
    # The count is the groups' own total: a supplied larger
    # count rendered millions of trades that appear nowhere.
    candidate_count = sum(g["count"] for g in groups)
    _scale_bad = bool(
        summary_ok and last_close is not None and any(
            c.get("r") is not None and c.get("entry") is not None
            and not last_close / 5 <= c["entry"]
            <= last_close * 5
            for g in groups if g["code"] in _FINISHED
            for c in g["candidates"]))
    if _scale_bad:
        # Another instrument's book beside this ticker earns
        # nothing here (web8b).
        summary_ok = False
        summary = {"n": None, "wins": None, "expectancy": None,
                   "total_r": None, "win_rate": None,
                   "profit_factor": None}
    if summary_ok and summary["n"] \
            and summary["total_r"] is not None \
            and summary["wins"] is not None:
        # The payload/ticker carry the book's own numbers,
        # never a claimed expectancy/win-rate inside its
        # tolerance dressed as the threshold (web9b).
        summary["expectancy"] = \
            summary["total_r"] / summary["n"]
        summary["win_rate"] = summary["wins"] / summary["n"]
    symbol = _ident(_get(model, "symbol"), 32) or "unknown"
    playbook = _ident(_get(model, "playbook"), 64) or "unknown"
    exp, total_r = summary["expectancy"], summary["total_r"]
    win_rate, pf = summary["win_rate"], summary["profit_factor"]
    n, wins = summary["n"], summary["wins"]
    # Judged on derived numbers (total/n, wins/n), never the
    # claimed expectancy/win-rate inside its consistency
    # tolerance — 0.49R claimed as 0.50 earned TAKE. An absent
    # PF means "no losing trade" ONLY when every trade won;
    # a missing/negative/NaN PF beside losers is unknown, and
    # unknown never earns.
    if _record_fingerprint(model) != _fp13:
        _dissent = True
        summary_ok = False
        summary = {"n": None, "wins": None,
                   "expectancy": None, "total_r": None,
                   "win_rate": None, "profit_factor": None}
        exp = total_r = win_rate = pf = n = wins = None
    if _restore is not None:
        _restore()  # callback rebinding cannot mint TAKE
    derived_exp = total_r / n if summary_ok and n \
        and total_r is not None else None
    derived_wr = wins / n if summary_ok and n \
        and wins is not None else None
    _fully_listed = all(
        g["count"] == len(g["candidates"])
        for g in groups if g["code"] in _FINISHED)
    if not _fully_listed and wins is not None and n \
            and wins != n:
        # A claimed PF over an unlisted remainder is dressing
        # (web10b): the book's own PF is unmeasured here.
        summary["profit_factor"] = None
        pf = None
    earns = bool(summary_ok and _fully_listed and n and n >= 10
                 and derived_exp is not None
                 and derived_exp >= VERDICT_MIN_EXP
                 and derived_wr is not None
                 and derived_wr >= VERDICT_MIN_WIN_RATE
                 and ((pf is None and wins == n)
                      or (pf is not None and pf >= VERDICT_MIN_PF)))
    claimed = _text(_get(model, "verdict"), 32)
    verdict = "TAKE" if claimed == "TAKE" and earns else "HOLD"
    if claimed == "TAKE" and _dissent:
        verdict_line = (
            "NOT TAKEN — the record itself dissents from the "
            "TAKE claim (refused, unfilled or contradicted "
            "beside it), so no TAKE is earned here.")
    elif claimed == "TAKE" and not earns and not _fully_listed:
        # A claimed unlisted remainder assumed all-winners
        # minted TAKE (chart9b): truncation hides dissent.
        verdict_line = (
            "The candidate book is truncated — unlisted rows "
            "cannot earn a TAKE here. Hold, and do not take "
            "the next signal on this route's word alone.")
    elif claimed == "TAKE" and not earns:
        verdict_line = ("The summary does not earn a TAKE on this "
                        "replay — hold, and do not take the next "
                        "signal on this route's word alone.")
    elif _scale_bad:
        verdict_line = (
            "Candidate entries sit an order of magnitude from "
            "the H1 last price — not this instrument's book, "
            "so no TAKE is earned here.")
    elif not summary_ok:
        verdict_line = ("The summary numbers contradict each "
                        "other — nothing here is trusted as "
                        "measured.")
    elif summary_ok and n:
        # Derived from the book, never supplied free text
        # (chart6b): a HOLD page carried "TAKE GOLDEN
        # guaranteed" as its verdict line.
        verdict_line = (
            f"{n} finished trades, {wins} winners, "
            f"{_fmt_r(total_r)} in total — "
            f"{_fmt_r(derived_exp)} per trade on average, "
            f"{_pct_text(derived_wr)} winners.")
    else:
        verdict_line = _safe_text(
            _get(model, "verdict_line"), 512) or \
            "No verdict measured on this replay."
        if verdict_line and re.search(
                r"(?i)\b(take|golden|guaranteed)\b",
                verdict_line):
            verdict_line = "No verdict measured on this replay."
    fib, _seen_frac = [], set()
    _raw_fib = _get(model, "fib")
    _fib_unreadable = _raw_fib is not None and (
        not isinstance(_raw_fib, (list, tuple))
        or len(_raw_fib) > len(FIB_FRACS) * 4)
    # Duplicate frac (web10b dissent, battery65): an identical
    # repeat is one level deduped; the same frac at two prices
    # is a contradiction — that frac is absent, never
    # first-wins hiding the dissenting row (the terminal
    # surface's web9a rule, same shape).
    _frac_prices: dict = {}
    for _f in _plain_seq(_get(model, "fib"), len(FIB_FRACS) * 4):
        if isinstance(_f, dict):
            _fr = _exact(_get(_f, "frac"))
            _pr = _price(_get(_f, "price"))
            if _fr is not None and _pr is not None:
                _frac_prices.setdefault(_fr, set()).add(_pr)
    _frac_conflict = {fr for fr, prices in _frac_prices.items()
                      if len(prices) > 1}
    for f in _plain_seq(_get(model, "fib"), len(FIB_FRACS) * 4):
        if not isinstance(f, dict):
            continue
        frac = _exact(_get(f, "frac"))
        if frac is None or frac not in FIB_FRACS \
                or frac in _seen_frac \
                or frac in _frac_conflict \
                or _price(_get(f, "price")) is None:
            continue
        _seen_frac.add(frac)
        fib.append({"frac": frac,
                    "price": _price(_get(f, "price"))})
    if _fib_unreadable:
        fib = []  # dissent past the scan cap (web11b)
    fib.sort(key=lambda f: f["frac"])
    _prices = [f["price"] for f in fib]
    if _prices and not (
            all(a <= b for a, b in pairwise(_prices))
            or all(a >= b for a, b in pairwise(_prices))):
        fib = []  # non-monotonic ladder is not a fib
    if len(fib) >= 3:
        # A fib ladder is affine in its fractions: a monotonic
        # but non-affine ladder is forged levels (web6b).
        _f0, _f1 = fib[0], fib[-1]
        _span = _f1["price"] - _f0["price"]
        _df = _f1["frac"] - _f0["frac"]
        if _df and any(abs(
                f["price"] - (_f0["price"] + _span
                              * (f["frac"] - _f0["frac"]) / _df))
                > max(1.0, 0.01 * abs(_span)) for f in fib):
            fib = []
    levels = _clean_levels(_get(model, "session_levels"))
    if last_close is not None:
        # A fib/level orders of magnitude from the traded price
        # is corrupt, not analysis (axis-destroying lines).
        fib = [f for f in fib
               if last_close / 2 <= f["price"] <= last_close * 2]
        levels = [lv for lv in levels
                  if last_close / 2 <= lv["low"]
                  and lv["high"] <= last_close * 2]
    r_sequence = [v for v in (_r_value(x) for x in
                              _plain_seq(
                                  _get(model, "r_sequence"),
                                  100000)[-5000:])
                  if v is not None]
    # The sparkline must be the summary's own trades: a forged
    # sequence banked +100R fifty times beside a summary of
    # zero finished trades.
    _summary_supplied = isinstance(
        _get(model, "summary"), dict) and bool(
            _get(model, "summary"))
    _rseq_bad = _summary_supplied and not summary_ok
    if summary_ok and n is not None:
        _rseq_bad = len(r_sequence) != min(n, 5000) or (
            n <= 5000 and (
                (total_r is not None and abs(
                    sum(r_sequence) - total_r)
                 > 0.01 * max(1, n))
                or (wins is not None and sum(
                    1 for v in r_sequence if v > 0) != wins)))
    if summary_ok and n is not None and n <= 5000 and groups:
        # Order is the book's clock order (chart6b): a reversed
        # sequence drew a losing route as a late surge.
        _judged = sorted(
            (c for g in groups if g["code"] in _FINISHED
             for c in g["candidates"] if c["r"] is not None),
            key=lambda c: _stamp_epoch(c.get("time")))
        if len(_judged) == n and r_sequence != [
                c["r"] for c in _judged]:
            r_sequence = [c["r"] for c in _judged]
    if _rseq_bad:
        # Beside a contradictory summary the sequence is
        # unverifiable dressing, never a sparkline (web6b).
        r_sequence = []
    fib_note_text = _safe_text(_get(model, "fib_note"), 256) \
        or "not measured"
    fib_note = ("Fib 0–1.2 " + html.escape(fib_note_text) if fib
                else "No fib: " + html.escape(fib_note_text))
    expected = _clean_expected_path(_get(model, "expected_path"))
    if expected is not None and last_close is not None and not (
            last_close / 2 <= expected["target_price"]
            <= last_close * 2 and all(
                last_close / 2 <= pt["price"] <= last_close * 2
                for pt in expected["points"])):
        expected = None  # far expected path destroys the axis
    reader = _clean_reader(_get(model, "reader"),
                           last_close=last_close)
    coverage = _clean_coverage(_get(model, "coverage"))
    if coverage is not None:
        _cov_fin = sum(s["finished"]
                       for s in coverage["sessions"])
        _cov_total = sum(s["total_r"]
                         for s in coverage["sessions"])
        _fully_listed = all(
            g["count"] == len(g["candidates"]) for g in groups)
        if not summary_ok \
                or coverage["candidates"] > candidate_count \
                or _cov_fin > (n or 0) \
                or (total_r is not None and abs(
                    _cov_total - total_r)
                    > 0.01 * max(1, n or 0)) \
                or (_fully_listed and groups
                    and not _coverage_matches_book(coverage, [
                        c for g in groups
                        for c in g["candidates"]
                        if g["code"] == "open"
                        or (g["code"] in _FINISHED
                            and c["r"] is not None)])):
            # Coverage contradicting the book it summarises
            # is absent, never a second verdict (web6b).
            coverage = None
    if coverage is not None and summary_ok \
            and total_r is not None and coverage["sessions"]:
        # Session totals arrive rounded to 2dp; snap the
        # rounding residue onto the largest session so the
        # section never dresses +19.999R as +20.00R (web9b).
        _diff = total_r - sum(
            s["total_r"] for s in coverage["sessions"])
        if _diff and abs(_diff) <= 0.01 * max(1, n or 0):
            _big = max(coverage["sessions"],
                       key=lambda s: s["finished"])
            _big["total_r"] += _diff
            _big["expectancy"] = (
                _big["total_r"] / _big["finished"]
                if _big["finished"] else None)
    # Export-stamp coherence (web7b): hub/chart/reader data
    # dated after the export (beyond one bar of clock grace)
    # is lookahead dressed as the replay's edge, and an H1
    # hub/chart price contradicting the H1 ticker at the same
    # stamp is a second, forged quote. The projected expected
    # target legitimately sits after the stamp; its
    # non-projected points may not.
    _as_of_epoch = _stamp_epoch(as_of) \
        if as_of != "unknown" else None
    if _as_of_epoch is not None:
        for _h in hub:
            if _h["available"] and _stamp_epoch(
                    _h["last_ts"]) > _as_of_epoch + 3600:
                _h["available"] = False
                _h["reason"] = "no bars in this export"
        for _chart in charts.values():
            _bars = [b for b in _chart["bars"]
                     if b["time"] <= _as_of_epoch + 3600]
            if len(_bars) != len(_chart["bars"]):
                _times = {b["time"] for b in _bars}
                _chart["bars"] = _bars
                _chart["rsi"] = [pt for pt in _chart["rsi"]
                                  if pt["time"] in _times]
                _chart["last_close"] = \
                    _bars[-1]["close"] if _bars else None
                _chart["last_time"] = \
                    _bars[-1]["time"] if _bars else None
        if reader and reader.get("available") \
                and reader.get("as_of") and _stamp_epoch(
                    reader["as_of"]) > _as_of_epoch + 3600:
            reader = None
        if reader and reader.get("available") \
                and reader.get("as_of") and _stamp_epoch(
                    reader["as_of"]) \
                < _as_of_epoch - 30 * 86400:
            # Expired evidence (web11b): a years-old read
            # beside a fresh export is not current.
            reader = None
        if expected is not None and any(
                not pt["projected"] and pt["ts"]
                and _stamp_epoch(pt["ts"]) > _as_of_epoch + 3600
                for pt in expected["points"]):
            expected = None
    if last_close is not None:
        _tol = max(0.01, 0.001 * last_close)
        # Every timeframe stamped at the export instant quotes
        # the same price (web8b): only H1 was checked, so an
        # M15 hub/chart at 1400 beside a 2600 ticker rode as a
        # second quote. Older stamps legitimately differ.
        for _h in hub:
            if _h["available"] and (
                    (_h["tf"] == "H1" and _as_of_epoch is None)
                    or (_as_of_epoch is not None and abs(
                        _stamp_epoch(_h["last_ts"])
                        - _as_of_epoch) <= 3600)) and abs(
                        _h["last_close"] - last_close) > _tol:
                _h["available"] = False
                _h["reason"] = "no bars in this export"
        for _tf, _chart in charts.items():
            if _chart["bars"] and (
                    (_tf == "H1" and _as_of_epoch is None)
                    or (_as_of_epoch is not None
                        and _chart["bars"][-1]["time"]
                        >= _as_of_epoch - 3600)) and abs(
                    _chart["bars"][-1]["close"]
                    - last_close) > _tol:
                _chart["bars"] = []
                _chart["rsi"] = []
                _chart["last_close"] = None
                _chart["last_time"] = None
    embedded = {
        "symbol": symbol, "playbook": playbook, "as_of": as_of,
        "verdict": verdict, "verdict_line": verdict_line,
        "summary": summary, "groups": groups,
        "r_sequence": r_sequence, "hub": hub,
        "reader_line": _safe_text(_get(model, "reader_line"), 256)
        or "reader: not measured in this export",
        "h1": {"atr": h1_atr, "rsi": h1_rsi,
               "last_close": last_close},
        "fib": fib, "fib_note": fib_note_text,
        "session_levels": levels,
        "expected_path": expected,
        "charts": charts, "candidate_count": candidate_count,
        "reader": reader,
        "evidence": None,
        "coverage": coverage,
    }
    page_model = dict(embedded)

    def _ticker(value, digits=2):
        return "" if value is None else f"{value:.{digits}f}"

    values = {
        "MODEL_JSON": dumps_for_html(embedded,
                                    separators=(",", ":")),
        "LWC": lwc,
        "SYMBOL": html.escape(symbol),
        "PLAYBOOK": html.escape(playbook),
        "AS_OF": html.escape(as_of),
        "N": "—" if n is None else str(n),
        "WINS": "—" if wins is None else str(wins),
        "VERDICT": verdict,
        "VERDICT_CLASS": "take" if verdict == "TAKE" else "hold",
        "VERDICT_LINE": html.escape(verdict_line),
        "EXP": "" if exp is None else f"{exp:.10g}",
        "EXP_DEC": str(_ticker_decimals(exp, (0.0, 0.5, -0.5))
                       if exp is not None else 2),
        "EXP_CLASS": ("up" if exp > 0 else "dn" if exp < 0 else "")
        if exp is not None and round(exp, 2) != 0 else "",
        "TOTAL_R": "" if total_r is None else f"{total_r:.10g}",
        "TOTAL_DEC": str(_ticker_decimals(total_r, (0.0,))
                         if total_r is not None else 2),
        "TOTAL_CLASS": ("up" if total_r > 0
                        else "dn" if total_r < 0 else "")
        if total_r is not None and round(total_r, 2) != 0
        else "",
        "WIN_PCT": f"{100.0 * win_rate:.10g}"
        if win_rate is not None else "",
        "WIN_DEC": str(_ticker_decimals(
            100.0 * win_rate, (0.0, 50.0, 100.0), base=0)
            if win_rate is not None else 0),
        "PF": "—" if pf is None else _fmt_pf(pf),
        "LAST_CLOSE": ("" if last_close is None
                       else f"{last_close:.10g}"),
        "LAST_DEC": str(_ticker_decimals(
            last_close, (round(last_close),))
            if last_close is not None else 2),
        "H1_ATR": _ticker(h1_atr),
        "H1_RSI": ("" if h1_rsi is None
                   else f"{h1_rsi:.10g}"),
        "RSI_DEC": str(_ticker_decimals(
            h1_rsi, (30.0, 50.0, 70.0), base=0)
            if h1_rsi is not None else 0),
        "HUB_ROWS": _hub_rows(page_model),
        "READER_LINE": html.escape(embedded["reader_line"]),
        "READER_SECTION": _reader_section(page_model),
        "EVIDENCE_SECTION": _evidence_section(page_model),
        "COVERAGE_SECTION": _coverage_section(page_model),
        "OUTCOME_BARS": _outcome_bars(page_model),
        "GROUP_CARDS": _group_cards(page_model),
        "CAND_ROWS": _cand_rows(page_model),
        "TF_BUTTONS": "".join(
            f"<button class=\"tf{' on' if tf == 'H1' else ''}\" "
            f"data-tf=\"{tf}\">{tf}</button>" for tf in CHART_TFS),
        "FILTER_BUTTONS": "".join(
            [(f"<button class=\"flt on\" data-code=\"all\">All "
              f"({candidate_count})</button>")] +
            [f"<button class=\"flt\" data-code=\"{g['code']}\">"
             f"{html.escape(g['title'])} ({g['count']})</button>"
             for g in groups]),
        "TABLE_CAPTION": (
            f"{candidate_count} trades from the "
            f"{html.escape(playbook)} route, grouped by outcome, "
            f"oldest first inside each group."),
        "FIB_NOTE": fib_note,
        "LEVEL_NOTE": (f"{len(levels)} named session level(s) drawn"
                       if levels
                       else "no named session level measured"),
        "DATA_LINE": (
            f"Replay of the {html.escape(playbook)} route on the "
            f"export ending {html.escape(as_of)} UTC — "
            f"{candidate_count} trades, "
            f"{'—' if n is None else n} finished. "),
    }
    _page = re.sub(r"%%([A-Z0-9_]+)%%",
                   lambda m: values.get(m.group(1), m.group(0)),
                   _PAGE_TEMPLATE)
    if _restore is not None:
        _restore()
    return _page


_MAX_EXPORT_BYTES = 512 * 1024 * 1024


def _export_csv(export_dir, tf):
    """The newest regular export CSV for one timeframe, or None.

    Glob order is filesystem order: the first match could be a
    stale month presented as the current export. A symlinked or
    FIFO match is refused outright — following it read whatever
    it pointed at, and a FIFO blocked the build forever."""
    try:
        candidates = sorted(
            Path(export_dir).glob(f"mt5-{tf}-*.csv"),
            key=lambda q: q.name)
    except Exception:  # noqa: BLE001 — junk export dir
        return None
    if not candidates:
        return None
    # The newest match or nothing: falling back to an older
    # regular file when the newest is a link/FIFO would present
    # a stale export as current.
    path = candidates[-1]
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if _stat.S_ISREG(info.st_mode) \
            and info.st_size <= _MAX_EXPORT_BYTES:
        return path
    return None


def _read_export_csv(path):
    # Duplicate-key dress (web13b): a second close column
    # (either order) is two series spliced — unreadable,
    # never first-wins.  Secret/extra columns never ride
    # the frame to a caller; OHLCV is the export contract.
    import csv as _csv
    with open(path, newline="", encoding="utf-8") as fh:
        header = next(_csv.reader(fh), [])
    # BOM/confusable/spaced duplicate dress (web14b):
    # a second close column under any spelling is the
    # duplicate it dresses.
    names = [_canon_raw14(str(h)) for h in header]
    if len(names) != len(set(names)):
        raise ValueError("duplicate export column")
    frame = pd.read_csv(path, parse_dates=["time"],
                        index_col="time",
                        nrows=MAX_FRAME_ROWS)
    keep = [c for c in ("open", "high", "low", "close",
                        "volume") if c in frame.columns]
    return frame[keep]


def _write_page(out_path, text: str):
    """Write the page without following a planted link.

    write_text follows symlinks (overwriting the target) and
    blocks on a FIFO. An existing non-regular path is refused;
    the write itself is temp-file + rename in the same
    directory, so a crash never leaves a half page."""
    out = Path(out_path)
    try:
        info = os.lstat(out)
    except FileNotFoundError:
        info = None
    except OSError as exc:
        raise ValueError(f"bad output path: {exc}") from exc
    if info is not None and not _stat.S_ISREG(info.st_mode):
        raise ValueError("output path is not a regular file")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.parent / f".{out.name}.tmp-{os.getpid()}"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, out)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return out


def load_export_frames(export_dir) -> dict:
    """TF -> closed bars from a gs-mt5-export directory.

    The export stitches monthly chunks and repeats the
    month-boundary bar verbatim (exact duplicate rows, one
    stamp): one instant is one bar, so duplicates keep the
    last read and the clock is sorted — a duplicated clock
    otherwise reads as corrupt downstream (the backtest
    harness refuses it, zeroing every candidate outcome)
    and double-counts the boundary bar in scans."""
    frames = {}
    for tf in ("M5", "M15", "M30", "H1", "H4", "D1"):
        path = _export_csv(export_dir, tf)
        if path is None:
            continue
        try:
            frame = _read_export_csv(path)
        except Exception:  # noqa: BLE001, S112 — corrupt export
            continue
        if frame.index.duplicated().any():
            # Contradictory duplicate stamp (web14b): two
            # closes at one instant are neither bar; an
            # exact boundary repeat still stitches to one.
            _dup = frame[frame.index.duplicated(keep=False)]
            _bad = [ts for ts, grp in
                    _dup.groupby(level=0)
                    if len(grp.drop_duplicates()) > 1]
            if _bad:
                frame = frame[~frame.index.isin(_bad)]
            frame = frame[
                ~frame.index.duplicated(keep="last")]
        frames[tf] = frame.sort_index()
    return frames


def build_signal_web_from_export(export_dir, *, out_path,
                                playbook="levels_h4") -> tuple:
    """Run the playbook on the fresh export and write the page.

    The candidates come from the playbook's own ``candidates()``
    on the export's frames — the same recorded-decision path as
    the route-fix remeasurement — never from fixtures. Returns
    (out_path, model).
    """
    from ..playbooks.base import EngineContext
    from ..playbooks.levels_h4 import LevelsH4SupBuyPlaybook

    frames = load_export_frames(export_dir)
    if "M15" not in frames or "H4" not in frames:
        raise ValueError("export needs at least M15 + H4 frames")
    pb = LevelsH4SupBuyPlaybook()
    pb.set_formation(frames["H4"], "H4")
    ctx = EngineContext(df=frames["M15"], states=[], years=1.0,
                        instrument="XAUUSD")
    rows = []
    for c in pb.candidates(ctx):
        oc = c.outcome
        rows.append({
            "bar": int(oc.entry_index),
            "time": str(frames["M15"].index[oc.entry_index]),
            "entry": float(oc.signal.entry_ref),
            "stop": float(oc.signal.invalidation),
            "target": float(oc.signal.targets[0])
            if oc.signal.targets else None,
            "atr": float(oc.signal.atr),
            "r": float(oc.r_net),
            "reason": oc.exit_reason,
            "hold": int(oc.hold_bars),
        })
    # The reader's evidence on the same export: direction/level/stop
    # from the most recent candidate (the trade the page verdict is
    # about); no candidate -> direction 0, read against the majority.
    from ..live.reader_surface import measure_reader_on_frames, reader_surface_model
    reader_frames = dict(frames)
    for tf in ("H2", "M30", "M3", "M1"):
        extra = _export_csv(export_dir, tf)
        if extra is not None and tf not in reader_frames:
            try:
                reader_frames[tf] = _read_export_csv(extra)
            except Exception:  # noqa: BLE001, S110 — corrupt export
                pass
    last = rows[-1] if rows else {}
    # Direction only from real geometry: entry==stop / junk
    # prices fabricated a short read against the majority.
    entry, stop = _price(last.get("entry")), _price(last.get("stop"))
    if entry is None or stop is None or entry == stop:
        direction, entry, stop = 0, None, None
    else:
        direction = 1 if entry > stop else -1
    reader_data = measure_reader_on_frames(
        reader_frames, direction=direction,
        level=entry, stop=stop, playbook=playbook)
    as_of = str(frames["M15"].index[-1]) if len(frames["M15"]) else ""
    reader_model = reader_surface_model(
        reader_data, direction=direction, as_of=as_of)
    model = build_signal_web_model(frames=frames, candidates=rows,
                                   playbook=playbook,
                                   reader=reader_model)
    out = _write_page(out_path, build_signal_web_page(model))
    return out, model



# --- Vocab freeze (web12b): a callback mid-render rebinding
# or clearing module vocabularies/regexes/helpers/thresholds
# cannot forge TAKE or clean text. Snapshot at import in a
# closure; entry points restore through a captured default.
def _make_vocab_restore():
    _names = (
        "_decoded15", "_dissent15", "_secret15", "_web17_bad", "_web18_bad", "_cha17_bad", "_cha18_bad", "_births16", "_canonical16", "_variants16", "_relevant16", "_morse16_norm", "_morse16_readings", "_puny16_readings", "_reading16", "_auth16_pair", "_transformed16_dissent", "_secret16", "_AUTH16", "_STEM16", "_SQUASH16", "_SQUASH16_BY_LEN", "_SECRET16_RE", "_SECRET16_ASSIGN_RE", "_CACHE_STAMP16", "_B85DEC16", "_B85ENC16", "_A85DEC16", "_A85ENC16", "_UUDEC16", "_UUENC16", "_B64ENC16", "_B32ENC16", "_B32HEXENC16", "_descriptor_record15", "_exact_frac15", "_NATO15", "_BRAILLE15", "_FORGED15", "_FORGED_JOIN15", "_FORGED_PRE15", "_FORGED_SUF15", "_FORGED15_RE", "_PASS15_RE", "_SEPS15", "_B64DEC15", "_B32DEC15", "_B32HEXDEC15", "_ChainMap15", "_deque15", "_MappingProxy15", "_PHRASES14", "_CAESAR14", "_ENTITY14", "_MORSE14", "_AUTHORITY14", "_RELAY14", "_SECRET_KEYS14", "_ASSIGN14_RE", "_SECRET14_RE", "_SECRET_WORDS14", "_CAESAR_SECRET14", "_Decimal14", "_Fraction14", "_num14", "_canon_raw14", "_decoded14", "_dissent14", "_secret14", "_cha17_bad", "_object_record14", "_esc", "_fmt", "_fmt_r", "_fmt_pf", "_pct_text", "_share_text", "_ticker_decimals", "_text", "_get", "_plain_seq", "_stamp", "_geometry_ok", "_stamp_epoch", "_r_consistent", "_poison_contradictory_twin", "_bounded_copy", "_ts_of", "_wilder_atr", "_fib_from_swings", "_chart_tf_model", "_frame_of", "_clean_candidate", "_normalized_hub", "_hub_rows", "_outcome_bars", "_group_cards", "_cand_rows", "_reader_section", "_coverage_section", "_reaction_text", "_evidence_model", "_evidence_section", "_num", "_count", "_rows", "_fmt_price", "_export_csv", "_read_export_csv", "_write_page", "build_signal_web_from_export", "_MAX_EXPORT_BYTES", "RSI_PERIOD", "_ASSETS", "_LWC_BUNDLE", 
        "_CONFUSE13", "_CONFUSE13_ALT", "_SQUASH13",
        "_SQUASH_PREFIX13", "_REFUSAL13",
              "_DISSENT_BY_FIRST13",
        "_ENCODED_REFUSAL13", "_ASSIGN13_RE",
        "_SECRET13_RE", "_fold13", "_words13",
        "_phrase13", "_assignment13", "_encoded13",
        "_dissent_text13", "_secret13", "_num13",
        "_authority_soft13", "_record_fingerprint",
        "_SECRET_TEXT", "_HOMOGLYPHS", "_LEET", "_SMALL_CAPS",
        "_FORGED_WORDS", "_ROT13", "_ATBASH", "_MORSE",
        "_GREEK_FOLD", "_FOLD_LEET_TABLES", "_VARIANT_TABLES",
        "_SEP_FOLD_RE", "_SAFE0_RE", "_SAFE1_RE", "_SAFE2_RE",
        "_SAFE3_RE", "_SAFE4_RE", "_SAFE5_RE", "_SAFE6_RE",
        "_SAFE7_RE", "_SAFE8_RE", "_SAFE9_RE", "_SAFE10_RE",
        "_SAFE11_RE", "_SAFE12_RE", "_SAFE13_RE", "_SAFE14_RE",
        "_SAFE15_RE", "_ASCII_TEXT_TABLE", "OUTCOMES",
        "CHART_TFS", "FIB_FRACS", "VERDICT_MIN_EXP",
        "VERDICT_MIN_WIN_RATE", "VERDICT_MIN_PF", "MAX_ABS_R",
        "MAX_COUNT", "MAX_PRICE", "_FINISHED", "_READER_TFS",
        "_SESSION_COLORS", "_SESSION_PLAIN", "_PAGE_TEMPLATE",
        "_DISSENT_PHRASES", "_NEGATORS", "_SECRET_PLAIN",
        "_SECRET_COMPOUNDS", "_CLAIM_PAIRS", "_SECRET_PARTS",
        "_PINNED_IDENTS", "_AFFIX_TOKENS", "_TWIN_CANON",
        "_REFUSAL_WORDS", "_safe_text", "_ident", "_fold_text",
        "_encoded_word", "_threaded_secret", "_opaque_token",
        "_encoded_vocab", "_exact", "_price", "_r_value",
        "_count_or_none", "_normalized_summary",
        "_normalized_groups", "_book_unreadable",
        "_clean_reader", "_clean_coverage", "_clean_charts",
        "_clean_levels", "_clean_expected_path",
        "_phrase_dissent", "_plain_secret",
        "_honest_ident_token", "_mask_honest_idents",
        "_canon_key", "_twin_dissent", "_scan_dissent",
        "_model_dissent", "exact_number", "evidence_revoked",
        "clean_bar_dicts", "dumps_for_html", "is_secret_key",
        "html", "math", "re", "unicodedata", "_time")
    _frozen = {}
    for _name in _names:
        _value = globals()[_name]
        _frozen[_name] = dict(_value) if isinstance(
            _value, dict) else _value
    _b64mod15 = base64
    _b64attrs15 = (base64.b64decode, base64.b32decode,
                   base64.b32hexdecode, base64.b85decode,
                   base64.a85decode)
    _caps = {name: globals()[name] for name in (
        "MAX_CANDIDATES", "MAX_GROUP_ROWS", "MAX_BARS",
        "MAX_FRAME_ROWS")}

    _funcs13 = {}
    for _name in _names + ('build_signal_web_page', 'build_signal_web_model', 'load_export_frames'):
        _value = globals().get(_name)
        if callable(_value) and hasattr(
                _value, "__code__"):
            _funcs13[_name] = (
                _value, _value.__code__,
                _value.__defaults__,
                _value.__kwdefaults__)
    _classes13 = {}
    for _name in ("_TradeDedup",):
        _cls = globals().get(_name)
        if isinstance(_cls, type):
            _classes13[_name] = (
                _cls, dict(vars(_cls)))
    _orig13 = tuple(globals().get(_n) for _n in _names)
    _dicts13 = tuple(
        (_n, _frozen[_n],
         tuple(list(_frozen[_n].items())[::max(
             1, len(_frozen[_n]) // 3)][:3]))
        for _n in _names
        if isinstance(_frozen[_n], dict))
    _func_objs13 = tuple(
        _v[0] for _v in _funcs13.values())
    _func_codes13 = tuple(
        _v[1] for _v in _funcs13.values())

    from operator import attrgetter as _ag
    def _fast13(_g, _full=True):
        return (
            (base64.b64decode, base64.b32decode,
             base64.b32hexdecode, base64.b85decode,
             base64.a85decode) == _b64attrs15
            and tuple(map(_g.get, _names)) == _orig13
            and all(
                _g.get(_n) == _v if _full else (
                    isinstance(_g.get(_n), dict)
                    and len(_g[_n]) == len(_v)
                    and all(_g[_n].get(_k) == _val
                            for _k, _val in _sent))
                for _n, _v, _sent in _dicts13)
            and tuple(map(_ag("__code__"),
                          _func_objs13)) == _func_codes13
            and tuple(map(_ag("__defaults__"),
                          _func_objs13)) == _func_defs13
            and tuple(map(_ag("__kwdefaults__"),
                          _func_objs13)) == _func_kws13)
    def _restore(_full=True):
        nonlocal _orig13
        _g = globals()
        if _g.get("_restore_vocab") is _restore \
                and _fast13(_g, _full) and all(
                    isinstance(_g.get(_n), (int, float))
                    and not isinstance(_g.get(_n), bool)
                    and _g.get(_n) <= _c
                    for _n, _c in _caps.items()):
            return
        # Callback rebinding (web13b): defaults/code/
        # class methods and the restore binding itself
        # are restored, not only vocabularies.
        _g["_restore_vocab"] = _restore
        for _name, (_func, _code, _defs, _kw) in \
                _funcs13.items():
            if _g.get(_name) is not _func:
                _g[_name] = _func
            if _func.__code__ is not _code:
                _func.__code__ = _code
            _want_defs = _defaults13.get(_name, _defs)
            if _func.__defaults__ != _want_defs:
                _func.__defaults__ = _want_defs
            _want_kw = _kwdefaults13.get(_name, _kw)
            if _func.__kwdefaults__ != _want_kw:
                _func.__kwdefaults__ = _want_kw
        for _name, (_cls, _attrs) in \
                _classes13.items():
            if _g.get(_name) is not _cls:
                _g[_name] = _cls
            for _attr, _value in _attrs.items():
                if vars(_cls).get(_attr) is not _value:
                    setattr(_cls, _attr, _value)
        for _name, _value in _frozen.items():
            _g[_name] = dict(_value) if isinstance(
                _value, dict) else _value
        (_b64mod15.b64decode, _b64mod15.b32decode,
         _b64mod15.b32hexdecode, _b64mod15.b85decode,
         _b64mod15.a85decode) = _b64attrs15
        for _name, _cap in _caps.items():
            _cur = _g.get(_name)
            if not isinstance(_cur, (int, float)) or \
                    isinstance(_cur, bool) or _cur > _cap:
                _g[_name] = _cap
        _orig13 = tuple(map(_g.get, _names))

    _defaults13 = {"_safe_text": (512, _restore), "_ident": (32, _restore), "_phrase_dissent": (_restore,), "_model_dissent": (_restore,), "build_signal_web_page": (_restore,)}
    _kwdefaults13 = {}

    _func_defs13 = tuple(
        _defaults13.get(_n, _v[2])
        for _n, _v in _funcs13.items())
    _func_kws13 = tuple(
        _kwdefaults13.get(_n, _v[3])
        for _n, _v in _funcs13.items())
    return _restore


_restore_vocab = _make_vocab_restore()
_safe_text.__defaults__ = (512, _restore_vocab)
_ident.__defaults__ = (32, _restore_vocab)
_phrase_dissent.__defaults__ = (_restore_vocab,)
_model_dissent.__defaults__ = (_restore_vocab,)
build_signal_web_page.__defaults__ = (_restore_vocab,)


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--export", required=True,
                    help="gs-mt5-export directory")
    ap.add_argument("--out", required=True, help="HTML file to write")
    args = ap.parse_args()
    path, model = build_signal_web_from_export(
        args.export, out_path=args.out)
    s = model["summary"]
    print(f"wrote {path}")
    print(f"verdict {model['verdict']}: n={s['n']} wins={s['wins']} "
          f"totalR={s['total_r']:+.2f} exp={s['expectancy']:+.3f} "
          f"PF={_fmt_pf(s['profit_factor'])}"
          if s['profit_factor'] is not None else "PF=—")
