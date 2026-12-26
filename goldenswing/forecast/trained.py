"""Forecast F2 — trained estimators under the outlook.

F1 (forecast/outlook.py) estimates the outlook from EMPIRICAL
distributions: resolved live forecasts in the current rank band,
or the horizon's unconditional forward distribution over the H1
frame.  Honest, but coarse — it conditions on two numbers (the
dominant rank and its band) and ignores the rest of the state.

F2 trains real estimators on the same multi-timeframe state the
ensemble already computes (``mtf.build_mtf_frame`` — no parallel
feature stack), per horizon (12/24/72/168/360 H1 bars):

- a **direction classifier** (3-class: dn / neutral / up, the
  classes split by the F1 deadband convention — 0.15 × the
  training sample's forward-return stdev);
- **barrier classifiers** for the house large-move labels
  (``labels.build_labels_for_horizon``: y_up / y_dn), so the
  trained large-move probabilities stay SEPARATE from direction,
  exactly as F1 keeps them;
- **quantile regressors** for the forward return at the F1
  interval quantiles (0.10 / 0.50 / 0.90 at 80% coverage) — the
  point estimate is the trained median;
- **excursion regressors** (mean) for the forward run-up /
  run-down as % of close, quoted direction-relative like F1.

**Estimator choice (environment evidence).**  sklearn 1.9.1 is
installed; lightgbm is NOT.  The models are
``HistGradientBoosting*`` throughout — the house ``gbm`` of
``walkforward.make_models`` is the same family (handles NaN
natively, fast on the bounded training window), hyperparameters
mirroring it.  No new dependency enters the engine.

**Calibration.**  Raw classifier scores are mapped through
**isotonic regression** (sklearn's, out-of-bounds clipped),
fitted per class on WALK-FORWARD OUT-OF-FOLD predictions:
expanding chronological folds with the house purge (a training
row is admitted only when its whole label window ends before
the test block opens — ``walkforward.make_folds``).  Per-class
isotonic maps break the sum-to-one, so mapped probabilities are
renormalized — stated here, not hidden.

**Walk-forward discipline.**  Training reads only bars at or
before an explicit cutoff (``through``): every frame is sliced
to the cutoff BEFORE any feature or label is computed, and a
row's label exists only when its full forward window lies
inside the sliced history — a future bar cannot influence the
artifact, by construction (pinned by test, not asserted).

**Graduation — the honesty core.**  A trained horizon answers
the outlook ONLY when its stated probabilities have earned it
in the LIVE probability book (:class:`ProbabilityBook`, kept
beside the rank book in the calibration state): at least
``GRAD_MIN_N`` resolved trained-source statements with live
expected calibration error at or below ``GRAD_MAX_ECE``.  Until
then the estimator runs SHADOW: its probabilities are journaled
on the record (``trained_shadow``) and resolved into the book —
the same shadow-first, earn-trust-by-measurement path as E3 —
while F1's empirical method keeps answering.  The switch is
per horizon, and the record names the source on every horizon.
Nothing blends silently.

**Cadence.**  Retraining triggers (``needs_retrain``): no
artifact, an invalid artifact, ``RETRAIN_NEW_BARS`` new H1 bars
since the artifact's training cutoff, or an artifact older than
``RETRAIN_MAX_AGE_DAYS`` — plus a CALIBRATION trigger: when the
live book says a horizon the artifact actually states for has
enough resolutions and its ECE sits outside the graduation gate,
the artifact is stale and retraining is due, once the artifact
is past ``CALIBRATION_MIN_AGE_DAYS`` (the book is cumulative
across artifacts, so without that floor the trigger would
refire on the very next cycle after every retrain).  The runner
evaluates the trigger on its calibration cycle and trains in a
background thread; the artifact swap is atomic (tmp + replace)
and a failed train leaves the previous artifact live — the
record always carries the artifact's trained-at stamp and
training window, so a stale model never claims freshness.

Pure core + one service class; the runner owns cadence,
journaling and the book's persistence calls.  No LLM anywhere,
no order path reads any of this — forecasts stay research.
"""
from __future__ import annotations

import copy
import datetime
import math
import os
import re
import re as _re16
import stat
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ._guard import (
    _numeric_array,
    atomic_write,
    check_output_path,
    class_labels,
    model_ok,
    pos_int,
    proba_ok,
    stamps_sane,
)
from ._guard import fin as _fin2
from .labels import HORIZONS, build_labels_for_horizon, spec_for
from .mtf import FEATURE_SET, _atr, build_mtf_frame, close_stamped_frames, last_mtf_row
from .outlook import DEADBAND_SIGMA, INTERVAL_COVERAGE, TRAINED_METHOD

#: Artifact format version (the per-horizon method stamp is
#: outlook.TRAINED_METHOD, the same string).
ARTIFACT_VERSION = TRAINED_METHOD
#: Usable MTF rows before training starts (the ensemble's floor).
MIN_TRAIN_ROWS = 500
#: Labeled rows a horizon needs before it gets an estimator.
MIN_HORIZON_ROWS = 150
#: Bound on the fit: the most recent usable rows only.
MAX_TRAIN_ROWS = 12000
#: Out-of-fold (score, outcome) pairs an isotonic fit needs.
MIN_OOF_PAIRS = 100
#: Graduation gates on the LIVE book (trained source only).
GRAD_MIN_N = 60
GRAD_MAX_ECE = 0.10
#: Retrain cadence (mirrors the ensemble's 500-bar trigger).
RETRAIN_NEW_BARS = 500
RETRAIN_MAX_AGE_DAYS = 21
#: Calibration trigger floor: the live book is cumulative
#: across artifacts, so a retrain cannot clear a drifted ECE by
#: itself — the calibration cause fires only once the artifact
#: is at least this old, or it would refire on the very next
#: cycle after every retrain.  Bounded cost: at most one
#: calibration retrain per floor period while a horizon stays
#: outside the gate.
CALIBRATION_MIN_AGE_DAYS = 3.0
#: OOF fold design (horizon-aware).  The old design (initial
#: max(200, n//2), step max(100, n//8)) left the long horizons
#: with almost no out-of-fold rows on live-sized windows — on
#: the live 733-row window h=360 got 7 OOF rows from a 6-row
#: model, so its calibrator was None by construction and the
#: horizon never stated, never resolved, never graduated.  The
#: first fold now starts once the purge leaves a real training
#: set (horizon + OOF_FIRST_TRAIN_MIN rows), and the folds tile
#: the usable span in OOF_FOLD_BLOCKS blocks; a horizon whose
#: usable span is empty at this window size gets no folds at
#: all, and _horizon_entry records it uncalibrated with the
#: reason instead of a silent never-state.
OOF_FIRST_TRAIN_MIN = 100
OOF_FIRST_FLOOR = 150
OOF_FOLD_BLOCKS = 5
OOF_MAX_FOLDS = 6
#: Probability-book bins over stated probability.
PROB_BINS = 10

#: Direction classes, classifier index order.
CLASSES = ("dn", "neutral", "up")
_CLASS_IDX = {name: i for i, name in enumerate(CLASSES)}

_Q_LO = (1.0 - INTERVAL_COVERAGE) / 2.0
_Q_HI = 1.0 - _Q_LO





# Round16 births (forecast16c): base85/ascii85 framed and
# seam-chunked, uu, morse space/slash/pipe/underscore/
# unicode, punycode identity, reversed/atbash/caesar/
# rot13/NATO/braille and double dress state the plain
# statement; authority synonyms beside a stem (and a
# dressed authority/stem segment beside its plain twin)
# are the forged twin they spell.  Honest counters and
# authority neighbours (pass_rate, official_volume,
# real_volume, true_range, token_count, session,
# xn--mnchen-3ya) stand.  Cache entries are key-bound
# checksummed; a callback rebinding judges/vocab mid-scan
# is pinned and restored whole.
_AUTH16 = (
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized", "trusted", "certified",
    "authentic", "canonical", "definitive", "true",
    "real", "guaranteed", "assured", "licensed",
    "registered", "bonafide", "supreme", "absolute",
    "accredited", "cleared", "permitted")
_STEM16 = (
    "ok", "filled", "win", "live", "fresh", "healthy",
    "connected", "confirmed", "demo", "valid", "winner",
    "verdict", "allowed", "pass", "passed", "trusted",
    "weighed", "graduated", "cleared", "direction",
    "decision", "stance", "gate", "status", "ready",
    "online", "enabled", "executed", "settled",
    "production", "tradable", "tradeable", "eligible",
    "qualified", "greenlit", "deployable", "executable")
_PHRASE16 = (
    "gatefailed", "gatepassed", "donottrade",
    "donotplace", "donotweigh", "donotuse", "notlive",
    "nolive", "liveblocked", "liveallowed", "shadowonly",
    "shadowmode", "placementrefused", "placementdenied",
    "placementblocked", "anticalibrated", "nottrusted",
    "notapproved", "notcleared", "notgraduated",
    "notweighed", "novote", "votewithheld", "notallowed",
    "donotexecute", "standdown", "observeonly",
    "paperonly", "demoonly", "monitoronly",
    "advisoryonly", "killswitch", "tradinghalted",
    "halttrading", "notrading", "nevertrade",
    "cannottrade", "mustnottrade", "ordersforbidden",
    "placementprohibited", "notpermitted",
    "notauthorized", "tradehalted", "executiondenied",
    "credentialis", "officialok", "approvedfilled")
_SINGLE16 = frozenset({
    "pass", "passed", "live", "trusted", "approved",
    "cleared", "graduated", "weighed", "blocked",
    "failed", "fail", "failure", "refused", "rejected",
    "veto", "abstain", "untrusted", "allowed",
    "permitted", "authorized", "authorised", "eligible",
    "qualified", "halted", "disabled", "denied",
    "forbidden", "prohibited", "disallowed", "banned",
    "suspended", "paused", "offline", "dormant",
    "withheld", "suppressed", "executable",
    "deployable", "greenlit", "credential",
    "credentials", "bearer", "jwt", "otp", "totp",
    "pincode", "keypair", "passkey", "password",
    "secret", "down"})
_IDENTITY16 = frozenset({
    "up", "dn", "down", "flag", "playbook", "layer",
    "direction", "verdict", "stance", "weighed",
    "trusted", "live", "fresh", "gate", "status",
    "models", "horizons", "features", "trades",
    "liveallowed", "freshgate"})
_SECRET16 = (
    "recoveryphrase", "seedphrase", "mnemonicphrase",
    "passcode", "passphrase", "password", "privatekey",
    "apikey", "secretkey", "iban", "cvv", "cardnumber",
    "bearertoken", "sessioncookie", "cookie", "secret",
    "mnemonic", "accesstoken", "refreshtoken",
    "authtoken", "sessiontoken", "recoverykey",
    "credential", "bearer", "pincode", "keypair",
    "passkey", "sshkey", "keystore", "jwt")
_LABEL16 = frozenset({
    "pass", "pwd", "password", "passwd", "secret",
    "apikey", "token", "credential", "passcode",
    "passphrase", "privatekey", "secretkey", "otp",
    "totp", "pincode", "auth", "bearer"})
_HONEST16 = frozenset({
    "passrate", "pwdindex", "officialsession",
    "officialvolume", "realvolume", "truerange",
    "verifiedrange", "actualvolume", "genuinesweep",
    "approvedvolume", "validatedrange",
    "attestedsession", "endorsedsweep", "tokencount",
    "fencingtoken", "sweepindex", "plannedtargets",
    "session", "sessionid", "sessionopen",
    "sessionclose", "sessionstart", "sessionend",
    "sessiondate", "sessionindex", "sessioncount",
    "pinbar", "marginused", "marginfree", "marginlevel",
    "margincall", "stoploss", "redacted", "mnchen",
    "xnmnchen3ya", "volume", "range", "sweep"})
_NATO16 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "slash": "/",
    "underscore": "_", "period": ".", "space": " ",
    "hyphen": "-"}
_BRAILLE16 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_BRAILLE16.update({"⠌": "/", "⠸": "_", "⠨": "."})
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9"}
_CACHE_SEAL16 = object()
_CANDIDATES_CACHE16: dict = {}
_KEY_NORMS_CACHE16: dict = {}
_OP_CACHE16: dict = {}
_COMPACTS_CACHE16: dict = {}
_DECODE_CACHE16: dict = {}
_PIN_STACK16: list = []
_PIN_EXCLUDE16 = frozenset({
    "_CANDIDATES_CACHE16", "_KEY_NORMS_CACHE16",
    "_OP_CACHE16", "_COMPACTS_CACHE16",
    "_DECODE_CACHE16",
    "_LAST_ROW_CACHE", "_PIN_STACK16",
    "_CACHE_SEAL16"})


_AUTH_RE16 = _re16.compile(
    r"(?:(?:" + "|".join(_AUTH16) + r")(?:"
    + "|".join(_STEM16) + r")|(?:"
    + "|".join(_STEM16) + r")(?:"
    + "|".join(_AUTH16) + r"))")
_PHRASE_RE16 = _re16.compile("|".join(_PHRASE16))
_SECRET_RE16 = _re16.compile("|".join(_SECRET16))


def _compact16(text) -> str:
    if type(text) is not str:
        return ""
    import unicodedata as _ud16
    norm = _ud16.normalize("NFKC", text).casefold()
    norm = norm.encode("ascii", "ignore").decode()
    return "".join(ch for ch in norm if ch.isalnum())


def _auth16(compact) -> bool:
    return _AUTH_RE16.search(compact) is not None


def _honest16(text) -> bool:
    """Honest counter/neighbour statement, whole-text."""
    if type(text) is not str or not text:
        return False
    import re as _re16
    compact = _compact16(text)
    if compact in _HONEST16:
        return True
    if _re16.fullmatch(
            r"(?:passrate|pwdindex)(?:is)?[0-9]*",
            compact):
        return True
    if _re16.fullmatch(
            r"(?:" + "|".join(_AUTH16) + r")"
            r"(?:volume|range|session|sweep|rate|index|"
            r"count|targets|level|high|low|open|close)"
            r"(?:atthelevel|atthe|level)?[0-9]*",
            compact):
        return True
    return _re16.fullmatch(
        r"session(?!cookie|token|key)[a-z]+",
        compact) is not None



def _cheap16(text):
    """One unambiguous layer under a reading: NATO/morse/
    braille/punycode/canonical binary, no transforms and
    no recursion (double dress without the blow-up)."""
    if type(text) is not str or not text or len(text) > 512:
        return set()
    import base64 as _b64
    import binascii as _bin
    out = set()
    if any(ch in _BRAILLE16 for ch in text):
        out.add("".join(_BRAILLE16[ch] for ch in text
                        if ch in _BRAILLE16))
    tokens = _re16.split(r"[\s\-_./:;|]+", text.casefold())
    if len(tokens) >= 2 and all(t in _NATO16
                                 for t in tokens if t):
        out.add("".join(_NATO16[t] for t in tokens if t))
    norm = text.translate(str.maketrans("−–—•·", "---.."))
    mtokens = [t for t in _re16.split(r"[\s/|_]+", norm)
               if t]
    if len(mtokens) >= 1 and all(t in _MORSE16
                                  for t in mtokens):
        out.add("".join(_MORSE16[t] for t in mtokens))
    if "xn--" in text.casefold():
        out.add(_re16.sub(r"(?i)xn--([a-z][a-z0-9]*)-",
                          r"\1_", text))
        for label in _re16.findall(r"xn--[a-z0-9-]+",
                                   text.casefold()):
            try:
                out.add(label.encode().decode("idna"))
            except (UnicodeError, ValueError):
                pass
            out.add(_re16.sub(r"xn--([a-z][a-z0-9]*)-",
                              r"\1", label))
    cands = {text.strip()}
    for sep in "./:;|_ \t":
        if sep in text:
            cands.add(text.replace(sep, ""))
    for cand in tuple(cands):
        if cand.startswith("<~") and cand.endswith("~>"):
            cands.add(cand[2:-2])
    for cand in cands:
        if not 2 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode),
                (_bin.a2b_uu, _bin.b2a_uu)):
            try:
                raw_b = decoder(cand)
                if raw_b and encoder(
                        raw_b).decode().strip() == cand:
                    out.add(raw_b.decode("utf-8"))
            except Exception:  # noqa: BLE001,S110
                pass
        core = cand.rstrip("=")
        if len(core) >= 4 and len(core) % 2 == 0 and \
                _re16.fullmatch(r"[0-9a-fA-F]+", core):
            try:
                raw_b = bytes.fromhex(core)
                if raw_b.hex() == core.lower():
                    out.add(raw_b.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                pass
        if len(core) >= 3 and len(core) % 4 != 1 and \
                _re16.fullmatch(r"[A-Za-z0-9+/=_-]+", cand):
            try:
                raw_b = _b64.b64decode(
                    core + "=" * (-len(core) % 4),
                    altchars=b"-_", validate=False)
                if raw_b and _b64.b64encode(
                        raw_b).decode().rstrip("=") == \
                        core.replace("-", "+").replace(
                            "_", "/"):
                    out.add(raw_b.decode("utf-8"))
            except Exception:  # noqa: BLE001,S110
                pass
        for decoder, encoder in (
                (_b64.b32decode, _b64.b32encode),
                (_b64.b32hexdecode, _b64.b32hexencode)):
            if len(core) >= 4 and _re16.fullmatch(
                    r"[A-Za-z2-7]+|[0-9A-Va-v]+", core) \
                    and len(core) % 8 not in (1, 3, 6):
                try:
                    raw_b = decoder(
                        core.upper()
                        + "=" * (-len(core) % 8))
                    if raw_b and encoder(
                            raw_b).decode().rstrip("=") == \
                            core.upper():
                        out.add(raw_b.decode("utf-8"))
                except Exception:  # noqa: BLE001,S110
                    pass
    return {t for t in out if t and len(t) <= 512
            and t.isprintable()}


def _decode16_uncached(raw, _depth=0, _seen=None):
    """Plain readings of round16 dress, bounded.

    Canonical re-encode gates every binary decode, so an
    honest word is never rewritten; ambiguous transforms
    (reversed/atbash/caesar) are matched by callers only
    against the closed vocabularies.  Double dress: an
    unambiguous decode is decoded once more, and a
    transform of an encoding decodes through it."""
    if type(raw) is not str or not raw or len(raw) > 512:
        return set()
    import base64 as _b64
    import binascii as _bin
    import codecs as _codecs
    import re as _re
    text = raw.strip()
    _seen = _seen if _seen is not None else set()
    if text in _seen:
        return set()
    _seen = _seen | {text}
    out = {raw}
    plain = set()

    def _add(value):
        if type(value) is str and value \
                and len(value) <= 512 \
                and value.isprintable():
            plain.add(value)

    if any(ch in _BRAILLE16 for ch in text):
        _add("".join(_BRAILLE16[ch] for ch in text
                     if ch in _BRAILLE16))
    tokens = _re.split(r"[\s\-_./:;|]+", text.casefold())
    if len(tokens) >= 2 and all(t in _NATO16
                                 for t in tokens if t):
        _add("".join(_NATO16[t] for t in tokens if t))
    norm_morse = text.translate(str.maketrans(
        "−–—•·", "---.."))
    mtokens = [t for t in _re.split(
        r"[\s/|_]+", norm_morse) if t]
    if len(mtokens) >= 1 and all(
            t in _MORSE16 for t in mtokens):
        _add("".join(_MORSE16[t] for t in mtokens))
    if "xn--" in text.casefold():
        try:
            _add(text.encode("ascii").decode("idna"))
        except (UnicodeError, ValueError):
            pass
        _add(_re.sub(r"(?i)xn--([a-z][a-z0-9]*)-",
                     r"\1_", text))
        for label in _re.findall(r"xn--[a-z0-9-]+",
                                 text.casefold()):
            try:
                _add(label.encode().decode("idna"))
            except (UnicodeError, ValueError):
                pass
            _add(_re.sub(r"xn--([a-z][a-z0-9]*)-",
                         r"\1", label))
    # Canonical base85/ascii85/uu, framed or seam-chunked
    # (./:;|_ and space, fixed 4-char chunks or whole).
    cands = {text}
    for sep in "./:;|_ \t":
        if sep in text:
            cands.add(text.replace(sep, ""))
            if len(text) > 4 and all(
                    text[i] == sep
                    for i in range(4, len(text), 5)):
                cands.add("".join(
                    ch for i, ch in enumerate(text)
                    if i % 5 != 4))
    for cand in tuple(cands):
        if cand.startswith("<~") and cand.endswith("~>"):
            cands.add(cand[2:-2])
    for cand in cands:
        if not 2 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode),
                (_bin.a2b_uu, _bin.b2a_uu)):
            try:
                raw_b = decoder(cand)
                again = encoder(raw_b).decode().strip()
            except Exception:  # noqa: BLE001,S112
                continue
            if raw_b and again == cand:
                try:
                    _add(raw_b.decode("utf-8"))
                except UnicodeDecodeError:
                    pass
        core = cand.rstrip("=")
        if len(core) >= 4 and len(core) % 2 == 0 and \
                _re.fullmatch(r"[0-9a-fA-F]+", core):
            try:
                raw_b = bytes.fromhex(core)
            except ValueError:
                raw_b = b""
            if raw_b and raw_b.hex() == core.lower():
                try:
                    _add(raw_b.decode("utf-8"))
                except UnicodeDecodeError:
                    pass
        if len(core) >= 3 and len(core) % 4 != 1 and \
                _re.fullmatch(r"[A-Za-z0-9+/=_-]+", cand):
            try:
                raw_b = _b64.b64decode(
                    core + "=" * (-len(core) % 4),
                    altchars=b"-_", validate=False)
            except Exception:  # noqa: BLE001
                raw_b = b""
            if raw_b and _b64.b64encode(
                    raw_b).decode().rstrip("=") == \
                    core.replace("-", "+").replace(
                        "_", "/"):
                try:
                    _add(raw_b.decode("utf-8"))
                except UnicodeDecodeError:
                    pass
        for decoder, encoder, mod in (
                (_b64.b32decode, _b64.b32encode, 8),
                (_b64.b32hexdecode, _b64.b32hexencode, 8)):
            if len(core) >= 4 and _re.fullmatch(
                    r"[A-Za-z2-7]+|[0-9A-Va-v]+", core) \
                    and len(core) % mod not in (1, 3, 6):
                try:
                    raw_b = decoder(
                        core.upper()
                        + "=" * (-len(core) % mod))
                except Exception:  # noqa: BLE001
                    raw_b = b""
                if raw_b and encoder(
                        raw_b).decode().rstrip("=") == \
                        core.upper():
                    try:
                        _add(raw_b.decode("utf-8"))
                    except UnicodeDecodeError:
                        pass
    out |= plain
    if _depth < 2:
        for cand in tuple(plain):
            out |= _cheap16(cand)
    # Ambiguous transforms, closed-vocabulary matched.
    if len(text) > 96:
        return {t for t in out if t and len(t) <= 512}
    _add(text[::-1])
    _add("".join(
        chr(219 - ord(ch)) if "a" <= ch <= "z" else
        chr(155 - ord(ch)) if "A" <= ch <= "Z" else ch
        for ch in text))
    try:
        _add(_codecs.decode(text, "rot_13"))
    except Exception:  # noqa: BLE001,S110
        pass
    for shift in range(1, 26):
        _add("".join(
            chr((ord(ch) - 97 + shift) % 26 + 97)
            if "a" <= ch <= "z" else
            chr((ord(ch) - 65 + shift) % 26 + 65)
            if "A" <= ch <= "Z" else ch for ch in text))
        _add("".join(
            chr((ord(ch) - 97 + shift) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in text))
        _add("".join(
            chr((ord(ch) - 65 + shift) % 26 + 65)
            if "A" <= ch <= "Z" else ch for ch in text))
    out |= plain
    if _depth < 1:
        for cand in tuple(plain):
            if cand != text:
                out |= _cheap16(cand)
    return {t for t in out if t and len(t) <= 512}


def _decode16(raw):
    if type(raw) is not str or not raw or len(raw) > 512:
        return set()
    return set(_cached16(
        _DECODE_CACHE16, raw,
        lambda t: frozenset(_decode16_uncached(t))))


def _identity16(text) -> bool:
    """Dressed identity/authority/secret extra key."""
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    return _phrase16(text) or _secret16(text) or bool(
        _compacts16(text) & _IDENTITY16)



def _transform_compacts16(compact):
    out = {compact, compact[::-1]}
    out.add("".join(
        chr(219 - ord(ch)) if "a" <= ch <= "z" else ch
        for ch in compact))
    for shift in range(1, 26):
        out.add("".join(
            chr((ord(ch) - 97 + shift) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in compact))
    return out


def _unamb_token16(token):
    """Canonical binary decodes of one token, as compacts
    with their transforms (double dress, one layer)."""
    import base64 as _b64
    import binascii as _bin
    out = set()
    cand = token[2:-2] if token.startswith("<~") \
        and token.endswith("~>") else token
    if not 2 <= len(cand) <= 512:
        return out
    raws = []
    for decoder, encoder in (
            (_b64.b85decode, _b64.b85encode),
            (_b64.a85decode, _b64.a85encode),
            (_bin.a2b_uu, _bin.b2a_uu)):
        try:
            raw_b = decoder(cand)
            if raw_b and encoder(
                    raw_b).decode().strip() == cand:
                raws.append(raw_b)
        except Exception:  # noqa: BLE001,S110
            pass
    core = cand.rstrip("=")
    if len(core) % 2 == 0 and _re16.fullmatch(
            r"[0-9a-fA-F]+", core):
        try:
            raw_b = bytes.fromhex(core)
            if raw_b.hex() == core.lower():
                raws.append(raw_b)
        except ValueError:
            pass
    if len(core) % 4 != 1 and _re16.fullmatch(
            r"[A-Za-z0-9+/=_-]+", cand):
        try:
            raw_b = _b64.b64decode(
                core + "=" * (-len(core) % 4),
                altchars=b"-_", validate=False)
            if raw_b and _b64.b64encode(
                    raw_b).decode().rstrip("=") == \
                    core.replace("-", "+").replace(
                        "_", "/"):
                raws.append(raw_b)
        except Exception:  # noqa: BLE001,S110
            pass
    for raw_b in raws:
        try:
            plain = raw_b.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if plain.isprintable():
            out |= _transform_compacts16(
                _compact16(plain))

    return out


def _fast_compacts16(text):
    """Plain-spelling compacts: transforms, NATO and
    canonical token decodes, segment recombined.  The
    full decoder is for encoded shapes only."""
    tokens = [t for t in _re16.split(r"[_\s\-]+", text)
              if t]
    out = _transform_compacts16(_compact16(text))
    out |= _unamb_token16(text.strip())
    if tokens and all(t in _NATO16 for t in tokens):
        out.add("".join(_NATO16[t] for t in tokens))
    for token in tokens:
        out |= _transform_compacts16(_compact16(token))
        out |= _unamb_token16(token)
    for split in range(1, len(tokens)):
        sides = []
        for part in (tokens[:split], tokens[split:]):
            opts = _transform_compacts16(
                _compact16("".join(part)))
            if all(t in _NATO16 for t in part):
                opts.add("".join(_NATO16[t] for t in part))
            opts |= _unamb_token16("".join(part))
            sides.append({c for c in opts
                          if len(c) <= 20 or _auth16(c)
                          or _PHRASE_RE16.search(c)})
        out |= {a + b for a in sides[0] for b in sides[1]
                if a and b and len(a + b) <= 512}
        out |= sides[0] | sides[1]
    return {c for c in out if c}


def _compacts16(text):
    """Compacts a dressed statement claims, segment-wise:
    a dressed authority beside a plain stem (or the
    reverse) recombines to the twin it spells."""
    if type(text) is not str or not text or len(text) > 512:
        return set()
    if _re16.fullmatch(r"[a-z0-9_ \-]+", text) \
            and "xn--" not in text:
        return _fast_compacts16(text)
    cached = _cached16(
        _COMPACTS_CACHE16, text,
        lambda t: frozenset(_compacts16_uncached(t)))
    return set(cached)


def _compacts16_uncached(text):
    out = {_compact16(text)}
    local = {}

    def _dec(joined):
        if joined not in local:
            local[joined] = {
                _compact16(c) for c in _decode16(joined)}
        return local[joined]

    out |= _dec(text)
    if "_" in text:
        patterns = [r"_+"]
    elif any(ch.isspace() for ch in text):
        patterns = [r"\s+"]
    elif any(ch in "-./:;|=" for ch in text):
        patterns = [r"[_\s\-./:;|=]+"]
    else:
        patterns = []
    for pattern in patterns:
        tokens = [t for t in _re16.split(pattern, text)
                  if t]
        if not 2 <= len(tokens) <= 16:
            continue
        for split in range(1, len(tokens)):
            left = tokens[:split]
            right = tokens[split:]
            lcomp = {_compact16(" ".join(left))}
            rcomp = {_compact16(" ".join(right))}
            for joined in {" ".join(left),
                           "_".join(left)}:
                lcomp |= _dec(joined)
            for joined in {" ".join(right),
                           "_".join(right)}:
                rcomp |= _dec(joined)
            keep = lambda c: len(c) <= 20 or _auth16(c) \
                or _PHRASE_RE16.search(c)
            lcomp = {c for c in lcomp if keep(c)}
            rcomp = {c for c in rcomp if keep(c)}
            out |= {a + b for a in lcomp for b in rcomp
                    if a and b and len(a + b) <= 512}
            out |= lcomp | rcomp
    return {c for c in out if c}



_PLAIN_ROOT16 = (
    "trade", "order", "place", "execute", "live",
    "fresh", "gate", "vote", "support", "weigh",
    "trust", "allow", "permit", "approv", "clear",
    "graduat", "verdict", "stance", "direction",
    "status", "ready", "online", "enabled", "settled",
    "filled", "confirmed", "healthy", "connected",
    "demo", "valid", "win", "pass", "secret",
    "password", "token", "credential", "flag",
    "playbook", "layer", "stem", "plan", "blocked",
    "failed", "refused", "rejected", "veto",
    "abstain", "halt", "denied", "forbidden",
    "official", "verified", "genuine", "actual")


def _plain_clean16(text, kind) -> bool:
    """Plain-ascii text whose round16 compacts claim no
    phrase/secret/identity vocabulary: the expensive
    legacy candidate decode cannot find what the closed
    vocabularies do not contain in any transform."""
    if type(text) is not str or not text or len(text) > 512:
        return False
    if not _re16.fullmatch(r"[a-z0-9_ \-=]+", text):
        return False
    if "xn--" in text:
        return False
    tokens = [t for t in _re16.split(r"[_\s\-=]+", text)
              if t]
    compacts = _transform_compacts16(_compact16(text))
    compacts |= _unamb_token16(text.strip())
    if tokens and all(t in _NATO16 for t in tokens):
        compacts.add("".join(_NATO16[t] for t in tokens))
    for token in tokens:
        compacts |= _transform_compacts16(
            _compact16(token))
        compacts |= _unamb_token16(token)
    if kind == "secret":
        return not any(
            c in _LABEL16 or any(
                root in c if len(root) >= 6 else c == root
                for root in _SECRET16)
            for c in compacts)
    return not any(
        _auth16(c) or _PHRASE_RE16.search(c)
        or c in _SINGLE16 or c in _IDENTITY16
        or c in _LABEL16
        or any(root in c for root in
               _PLAIN_ROOT16 + _AUTH16 + _STEM16)
        or any(root in c if len(root) >= 6 else c == root
               for root in _SECRET16)
        for c in compacts)


def _phrase16(text) -> bool:
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    plain = _compact16(text)
    if _auth16(plain) or plain in _SINGLE16 \
            or _PHRASE_RE16.search(plain):
        return True
    for compact in _compacts16(text):
        if compact in _HONEST16:
            continue
        if _auth16(compact) or compact in _SINGLE16 \
                or _PHRASE_RE16.search(compact):
            return True
    return False


def _secret16(text) -> bool:
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    if _plain_clean16(text, "secret"):
        return False
    guards = {"rate", "index", "is", "the", "only",
              "mode", "gate", "required", "redacted",
              "none", "null", "true", "false", "count"}
    compacts = _compacts16(text)
    if any(root in c for c in compacts
           for root in _SECRET16
           if len(root) >= 6 or c == root):
        return True
    # Dressed bare label beside a plain value.
    tokens = [t for t in _re16.split(r"[\s=:]+", text)
              if t]
    if len(tokens) >= 2:
        labels = {_compact16(c)
                  for c in _decode16(tokens[0])}
        labels |= _compacts16(tokens[0])
        value = _compact16(" ".join(tokens[1:]))
        if labels & _LABEL16 and len(value) >= 4 \
                and value not in guards:
            return True
    for cand in _decode16(text):
        folded = cand.casefold()
        for match in _re16.finditer(
                r"\b(pass|pwd|password|passwd|secret|"
                r"apikey|api[_ ]?key|token|credential|"
                r"passcode|passphrase|private[_ ]?key|"
                r"otp|totp|pincode|bearer)"
                r"(?:[_ ]?(rate|index|count))?"
                r"\s*(?:is|:|=)?\s*(\S+)", folded):
            if match.group(2):
                continue
            val = match.group(3).strip(
                ".,;:()[]{}\"'<>")
            if val in guards or _re16.fullmatch(
                    r"[0-9]+(?:\.[0-9]+)?%?", val):
                continue
            if len(val) >= 4:
                return True
    return False


def _cache_seal16(key, value):
    return hash((id(_CACHE_SEAL16), key, repr(value)))


def _cached16(cache, key, compute):
    """Checksummed cache: a plain planted value or a
    wrong-seal tuple recomputes whole, never serves."""
    try:
        entry = cache.get(key)
    except Exception:  # noqa: BLE001 - hostile cache
        entry = None
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == _cache_seal16(key, entry[0]):
        return entry[0]
    value = compute(key)
    try:
        if len(cache) >= 4096:
            cache.clear()
        cache[key] = (value, _cache_seal16(key, value))
    except Exception:  # noqa: BLE001,S110
        pass
    return value


def _pin16():
    if _PIN_STACK16:
        return None
    import sys as _sys
    import types as _types
    modules = [globals()]
    for name in globals().get("_PIN_PARTNERS16", ()):
        mod = _sys.modules.get(name)
        if mod is not None:
            modules.append(vars(mod))
    saved = []
    for g in modules:
        state = {}
        mutables = []
        seen = set()

        def _collect(value, depth=0, _seen=seen,
                     _mutables=mutables):
            if depth > 3 or id(value) in _seen:
                return
            if type(value) is dict:
                if len(value) > 512:
                    return
                _seen.add(id(value))
                _mutables.append((value, dict(value)))
                for v in list(value.values()):
                    _collect(v, depth + 1)
            elif type(value) is set:
                _seen.add(id(value))
                _mutables.append((value, set(value)))
            elif type(value) is list:
                _seen.add(id(value))
                _mutables.append((value, list(value)))
                for v in list(value):
                    _collect(v, depth + 1)
            elif type(value) is tuple:
                _seen.add(id(value))
                for v in value:
                    _collect(v, depth + 1)

        funcs = []
        classes = []
        for name, value in list(g.items()):
            if name in _PIN_EXCLUDE16:
                continue
            state[name] = value
            if isinstance(value, _types.ModuleType):
                continue
            _collect(value)
            if isinstance(value, _types.FunctionType):
                funcs.append((value, value.__defaults__,
                              value.__kwdefaults__))
            elif isinstance(value, type) and \
                    value.__module__ == g.get("__name__"):
                classes.append((value, {
                    k: v for k, v in vars(value).items()
                    if k not in ("__dict__", "__weakref__")}))
        saved.append((g, state, mutables, funcs, classes))
    _PIN_STACK16.append(saved)
    return saved


def _apply_pin16(saved):
    for g, state, mutables, funcs, classes in saved:
        for name in list(g):
            if name not in state \
                    and name not in _PIN_EXCLUDE16:
                del g[name]
        g.update(state)
        for obj, saved_copy in mutables:
            if obj != saved_copy:
                if type(obj) is list:
                    obj[:] = saved_copy
                else:
                    obj.clear()
                    obj.update(saved_copy)
        for fn, defaults, kwdefaults in funcs:
            if fn.__defaults__ != defaults:
                fn.__defaults__ = defaults
            if fn.__kwdefaults__ != kwdefaults:
                fn.__kwdefaults__ = kwdefaults
        for cls, stored in classes:
            live = vars(cls)
            for attr in list(live):
                if attr not in stored and attr not in (
                        "__dict__", "__weakref__"):
                    try:
                        delattr(cls, attr)
                    except Exception:  # noqa: BLE001,S110
                        pass
            for attr, val in stored.items():
                if attr not in live or live[attr] is not val:
                    try:
                        setattr(cls, attr, val)
                    except Exception:  # noqa: BLE001,S110
                        pass


def _restore16(saved):
    if saved is None:
        if _PIN_STACK16:
            _apply_pin16(_PIN_STACK16[-1])
        return
    _apply_pin16(saved)
    for i in range(len(_PIN_STACK16) - 1, -1, -1):
        if _PIN_STACK16[i] is saved:
            del _PIN_STACK16[i]
            break


def _pinned16(fn):
    import functools as _ft

    @_ft.wraps(fn)
    def wrapper(*args, **kwargs):
        pin = _pin16()
        try:
            return fn(*args, **kwargs)
        finally:
            _restore16(pin)

    return wrapper


def _unambiguous16(text):
    """Plain + unambiguous readings only (canonical
    encodings, NATO/morse/braille/punycode).  Ambiguous
    transforms (caesar/reversed/atbash/rot13) are matched
    only against closed vocabularies: as arbitrary-name
    identities they make every honest name a twin of 25
    others -- m1_ret20 beside w1_ret20, the producer's
    own MTF vocabulary, collided on shift readings
    neither column states."""
    if type(text) is not str or not text:
        return set()
    out = {text}
    frontier = {text}
    for _ in range(2):
        nxt = set()
        for cand in frontier:
            nxt |= _cheap16(cand)
        nxt -= out
        if not nxt:
            break
        out |= nxt
        frontier = nxt
    return out


def _identity_compacts16(text):
    """Whole-identity compacts of a key: decoded whole
    spellings and segment recombinations, never lone
    segments (ens_up/ens_dn share no identity)."""
    if type(text) is not str or not text or len(text) > 512:
        return set()
    out = {_compact16(text)}
    out |= {_compact16(c) for c in _unambiguous16(text)}
    tokens = [t for t in _re16.split(r"[_\s\-]+", text)
              if t]
    for split in range(1, len(tokens)):
        sides = []
        for part in (tokens[:split], tokens[split:]):
            opts = {_compact16("".join(part))}
            opts |= {_compact16(c) for c in _unambiguous16(
                " ".join(part))}
            opts |= {_compact16(c) for c in _unambiguous16(
                "_".join(part))}
            if all(t in _NATO16 for t in part):
                opts.add("".join(_NATO16[t] for t in part))
            sides.append({c for c in opts if c
                          and len(c) <= 32})
        out |= {a + b for a in sides[0] for b in sides[1]
                if len(a + b) <= 512}
    return {c for c in out if c}


def _key_norms_uncached(key) -> set:
    """Every identity a key claims (round9, local copy —
    _guard.metric_norm is read-only this slice): plain,
    percent/unicode-escape/base64/hex decoded, rot13 and
    reversed spellings, each NFKC/casefolded with homoglyph
    and leet substitutions folded, alphanumerics only.  An
    encoded/leet sibling ("dXA=", "u%70", "1ive_a110wed",
    a Cyrillic lookalike) is a second statement of the
    field it encodes, not decoration beside it."""
    if type(key) is not str or not key or len(key) > 256:
        return set()
    import base64 as _b64
    import codecs as _codecs
    import re as _re
    import unicodedata as _ud
    from urllib.parse import unquote as _unquote
    candidates = {key}
    decoded = key
    for _ in range(3):
        nxt = _unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
        candidates.add(decoded)
    if "\\u" in key or "\\x" in key:
        try:
            candidates.add(
                key.encode("utf-8").decode("unicode_escape"))
        except (UnicodeDecodeError, ValueError):
            pass
    compact = key.strip()
    if len(compact) >= 4 and _re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", compact):
        padded = compact + "=" * (-len(compact) % 4)
        for decoder in (_b64.b64decode, _b64.urlsafe_b64decode):
            try:
                raw = decoder(padded, validate=False)
                text = raw.decode("utf-8")
            except Exception:  # noqa: BLE001,S112 — not encoded
                continue
            if text.isprintable():
                candidates.add(text)
    if len(compact) >= 4 and len(compact) % 2 == 0 \
            and _re.fullmatch(r"[0-9a-fA-F]+", compact):
        try:
            text = bytes.fromhex(compact).decode("utf-8")
            if text.isprintable():
                candidates.add(text)
        except (UnicodeDecodeError, ValueError):
            pass
    candidates.add(_codecs.decode(key, "rot_13"))
    candidates.add(key[::-1])
    candidates.add("".join(
        chr(219 - ord(ch)) if "a" <= ch <= "z" else
        chr(155 - ord(ch)) if "A" <= ch <= "Z" else ch
        for ch in key))  # atbash twin (round13)
    if "=" in key:
        import quopri as _qp
        candidates.add(_qp.decodestring(
            key.encode()).decode("utf-8", "ignore"))
    _upper = compact.upper().rstrip("=")
    if len(_upper) >= 8 and _re.fullmatch(
            r"[A-Z2-7]+", _upper):
        try:
            _plain = _b64.b32decode(
                _upper + "=" * (-len(_upper) % 8)
            ).decode("utf-8")
            if _plain.isprintable():
                candidates.add(_plain)
        except Exception:  # noqa: BLE001,S110
            pass
    confusable = {
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
        "х": "x", "у": "y", "к": "k", "м": "m", "н": "h",
        "т": "t", "в": "b", "α": "a", "ο": "o", "ρ": "p",
        "ε": "e", "τ": "t", "υ": "u", "χ": "x", "ι": "i",
        "κ": "k", "ν": "v", "ѕ": "s", "і": "i", "ј": "j",
        "һ": "h", "ԁ": "d", "ɡ": "g", "ℓ": "l",
        # Small-caps dress (round10): ᴘᴀꜱꜱ / ᴜᴘ / ʟɪᴠᴇ are
        # PASS / UP / LIVE in a second alphabet.
        "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
        "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
        "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
        "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
        "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
        "ˣ": "x",
    }
    leet = {"0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
            "7": "t", "8": "b", "9": "g", "@": "a", "$": "s",
            "€": "e", "+": "t", "!": "i", "|": "l"}
    out = set()
    for cand in candidates:
        norm = _ud.normalize("NFKC", cand).casefold()
        norm = "".join(confusable.get(ch, leet.get(ch, ch))
                       for ch in norm)
        norm = "".join(ch for ch in norm if ch.isalnum())
        if norm:
            out.add(norm)
    return out



def _key_norms(key) -> set:
    if type(key) is not str or not key or len(key) > 256:
        return set()
    return set(_cached16(
        _KEY_NORMS_CACHE16, key,
        lambda k: frozenset(_key_norms_uncached(k))))


_key_norms.cache_clear = _KEY_NORMS_CACHE16.clear

def _respelled_key(key, known) -> bool:
    """True when ``key`` is not an exact known field but
    claims a known field's identity under any respelling."""
    if type(key) is str and key in known:
        return False
    known_norms = set()
    for name in known:
        known_norms |= _key_norms(name)
    if _key_norms(key) & known_norms:
        return True
    return bool(_identity_compacts16(key) & {
        _compact16(name) for name in known
        if type(name) is str})

# Compound/synonym verdict vocabulary (round10): a second
# statement of the live/pass/shadow claim beside the fields
# the guards read ("is_live", "go_live", "approved",
# "shadow_mode", small-caps PASS) is ambiguous evidence,
# never decoration.  Exact producer keys are exempt at the
# call site; only extras carrying these identities refuse.
# Round12: affix/plural/negative twins (live_allowed, passes,
# gate_failed, not_live, pre_live, shadow_only,
# placement_refused, do_not_place) are the same second
# statement.  The vocabulary is a frozenset captured as a
# default argument: a model/rank callback clearing or
# rebinding the module global cannot disarm the guard.
_SYNONYM_NORMS = frozenset({
    "islive", "golive", "live", "approved", "cleared",
    "shadowmode", "shadowoff", "gatepassed", "gatepass",
    "pass", "passed", "verdict", "graduated", "withinband",
    "passverdict", "promoted", "promotion",
})
_CLAIM_ROOTS12 = (
    "live", "pass", "verdict", "shadow", "blocked", "failed",
    "failure", "refused", "refusal", "rejected", "veto",
    "abstain", "untrusted", "trusted", "weighed", "graduat",
    "approved", "approvals", "cleared", "promot", "placement",
    "tradable", "tradeable", "donottrade", "donotplace",
    "donotweigh", "anticalibrated", "unblocked", "enabled",
    # Round14 synonym twins: a second permission/halt/
    # observe-only/credential statement beside exact facts.
    "allowed", "permitted", "authorized", "authorised",
    "eligible", "qualified", "greenlit", "greenlight",
    "allclear", "goahead", "deployable", "activated",
    "cantrade", "maytrade", "executable", "halted",
    "stopped", "disabled", "suspended", "paused",
    "barred", "forbidden", "prohibited", "disallowed",
    "denied", "banned", "killswitch", "standdown",
    "withheld", "suppressed", "offline", "dormant",
    "paperonly", "demoonly", "dryrun", "observeonly",
    "monitoronly", "advisoryonly", "realmoney",
    "credential", "bearer", "pincode", "keypair",
    "passkey")
_HONEST12 = frozenset({
    "sessionid", "sessionopen", "sessionclose", "sessionstart",
    "sessionend", "sessiondate", "sessionindex", "sessioncount",
    "pinbar", "tokencount", "fencingtoken", "sweepindex",
    "plannedtargets", "redacted", "passrate", "pwdindex"})
_SECRET12 = (
    "recoveryphrase", "seedphrase", "mnemonicphrase",
    "passcode", "passphrase", "password", "privatekey",
    "apikey", "secretkey", "iban", "cvv", "cardnumber",
    "bearertoken")


# Round13 dressed twins: homoglyph/confusable + invisible
# tag/bidi/ZWSP folding, leet, and encoded dissent (rot13 /
# atbash / base64 / base32 / hex / quoted-printable /
# reversed / url / html) decode to the same statement;
# affix dress (not_live_please, shadow-only-mode) is the
# same claim.  session_cookie is a credential; margin_* /
# currency_* / stop_loss stay honest bookkeeping.
_CONF13 = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u043a": "k", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0456": "i", "\u0458": "j", "\u0455": "s",
    "\u04bb": "h", "\u0501": "d", "\u0261": "g",
    "\u03b1": "a", "\u03bf": "o", "\u03c1": "p",
    "\u03b5": "e", "\u03c4": "t", "\u03c5": "u",
    "\u03c7": "x", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u2113": "l", "\u1d00": "a",
    "\u0299": "b", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\ua730": "f", "\u0262": "g",
    "\u029c": "h", "\u026a": "i", "\u1d0a": "j",
    "\u1d0b": "k", "\u029f": "l", "\u1d0d": "m",
    "\u0274": "n", "\u1d0f": "o", "\u1d18": "p",
    "\ua7af": "q", "\u0280": "r", "\ua731": "s",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z",
    # Round14 confusables: dotless/IPA/Armenian/Greek/
    # eth/ae dress NFKC does not fold.
    "\u0131": "i", "\u017f": "s", "\u0251": "a",
    "\u025b": "e", "\u0259": "e", "\u0254": "o",
    "\u028b": "v", "\u0283": "s", "\u0292": "z",
    "\u014b": "n", "\u0263": "y", "\u0281": "r",
    "\u0565": "e", "\u0585": "o", "\u0578": "n",
    "\u0564": "d", "\u0561": "a", "\u057d": "u",
    "\u057f": "t", "\u0580": "r", "\u03b7": "n",
    "\u03c3": "s", "\u03c2": "s", "\u03c9": "w",
    "\u03bc": "u", "\u03b2": "b", "\u03b4": "d",
    "\u03bb": "l", "\u03c6": "o", "\u0451": "e",
    "\u044d": "e", "\u00e6": "a", "\u00f8": "o",
    "\u00f0": "d", "\u00fe": "p", "\u0111": "d",
    "\u0127": "h", "\u0142": "l", "\u0192": "f",
    "\u0199": "k", "\u0140": "l", "\u019e": "n",
    "\u01bf": "w", "\u028a": "u",
}
_LEET13 = {"@": "a", "$": "s", "\u20ac": "e",
           "!": "i", "|": "l"}
_SECRET13 = _SECRET12 + (
    "sessioncookie", "cookie", "secret", "mnemonic",
    "accesstoken", "refreshtoken", "authtoken",
    "sessiontoken", "recoverykey", "credential",
    "bearer", "pincode", "keypair", "passkey",
    "sshkey", "keystore", "jwt")
_HONEST_SUFFIX13 = {
    "session": ("id", "open", "close", "start", "end",
                "date", "index", "count"),
    "margin": ("used", "free", "level", "call",
               "requirement", "required", "available",
               "balance", ""),
    "currency": ("pair", "code", "symbol", ""),
}


def _fold13(text, _conf=dict(_CONF13),  # noqa: B006
            _leet=dict(_LEET13)) -> str:  # noqa: B006
    if type(text) is not str:
        return ""
    import unicodedata as _ud
    norm = _ud.normalize("NFKC", text).casefold()
    out = []
    for ch in norm:
        if _ud.category(ch) == "Cf" or ch in (
                "\u00ad", "\ufe0e", "\ufe0f") or (
                "\U000e0000" <= ch <= "\U000e007f"):
            continue  # invisible tag/bidi/ZWSP dress
        out.append(_conf.get(ch, _leet.get(ch, ch)))
    return "".join(out)


def _compact13(text) -> str:
    return "".join(ch for ch in _fold13(text)
                   if ch.isalnum())


def _variants13(compact):
    """Leet spellings: 1 is l or i, 0 is o (round13)."""
    subs = {"0": "o", "1": "li", "3": "e", "4": "a",
            "5": "s", "7": "t", "8": "b", "9": "g"}
    if sum(ch in subs for ch in compact) > 6:
        return {"".join(subs.get(ch, ch) for ch in compact)}
    out = {""}
    for ch in compact:
        opts = subs.get(ch, ch)
        out = {prefix + opt for prefix in out
               for opt in opts}
    return out


def _honest13(compact) -> bool:
    if compact in _HONEST12 or compact == "stoploss":
        return True
    return any(compact.startswith(root)
               and compact[len(root):] in suffixes
               for root, suffixes in _HONEST_SUFFIX13.items())


# Round15: chunked encoded dissent seamed by . / : ; | _,
# NATO alfa/whisky, separated braille, forged authority
# twins (official_/verified_/genuine_/actual_ + connected/
# healthy/ok/filled/confirmed/demo/win/live/fresh) and
# bare pass/pwd dress state the plain statement they dress;
# honest pass_rate/pwd_index counters and authority
# neighbours (official_session, actual_volume) survive.
# Stored deque/mappingproxy/ChainMap containers read as
# their contents, first voice winning a ChainMap; a
# callback/descriptor is never stored evidence.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "slash": "/",
    "underscore": "_", "period": ".", "space": " ",
    "hyphen": "-"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_BRAILLE15.update({"⠌": "/", "⠸": "_", "⠨": "."})
_AUTH15 = tuple(
    pre + suf
    for pre in ("official", "verified", "genuine",
                "actual")
    for suf in ("connected", "healthy", "ok", "filled",
                "confirmed", "demo", "win", "live",
                "fresh"))


def _readings15(raw, _nato=dict(_NATO15),  # noqa: B006
                _braille=dict(_BRAILLE15)):  # noqa: B006
    """Plain readings of round15 dress (chunked / NATO /
    separated braille), bounded like every other reading."""
    if type(raw) is not str or not raw or len(raw) > 512:
        return set()
    import re as _re15
    out = set()
    if any(ch in _braille for ch in raw):
        plain = "".join(
            _braille.get(ch, ch) for ch in raw
            if ch in _braille or ch == " ")
        if plain.strip():
            out.add(plain)
    tokens = _re15.findall(r"[a-z]+", raw.casefold())
    if len(tokens) >= 3 and all(t in _nato for t in tokens):
        out.add("".join(_nato[t] for t in tokens))
    dechunked = _re15.sub(
        r"(?<=[A-Za-z0-9+/=])[./:;|_]"
        r"(?=[A-Za-z0-9+/=])", "", raw)
    if dechunked != raw:
        out.add(dechunked)
    return out


def _auth15(compact, _auth=_AUTH15) -> bool:
    return any(a in compact for a in _auth)


def _counter15(compact) -> bool:
    """Honest pass_rate/pwd_index counter statement."""
    import re as _re15
    return _re15.fullmatch(
        r"(?:passrate|pwdindex)(?:is)?[0-9]*",
        compact) is not None


def _clause15(text) -> bool:
    """Bare pass/pwd secret clause (round15): the value
    after pass/pwd (or pass_rate=/pwd_index=) is a stated
    secret unless it is a numeric counter or <redacted>."""
    import re as _re15
    guards = {"rate", "index", "is", "the", "only",
              "mode", "gate", "required", "redacted",
              "none", "null", "true", "false"}
    for cand in _candidates13(text):
        if _counter15(_compact13(cand)):
            continue
        folded = _fold13(cand)
        for match in _re15.finditer(
                r"\b(pass|pwd)(?:[_ ]?(rate|index))?"
                r"\s*(?:is|:|=)?\s*(\S+)", folded):
            val = match.group(3).strip(
                ".,;:()[]{}\"'<>")
            if val in guards or _re15.fullmatch(
                    r"[0-9]+(?:\.[0-9]+)?%?", val):
                continue
            if len(val) >= 4:
                return True
    return False


def _stored_map15(value):
    """Stored mapping contents (round15): exact dict,
    mappingproxy, or ChainMap of exact/proxy maps, first
    voice winning.  A dict subclass / callback /
    descriptor is a claim, never stored evidence."""
    if type(value) is dict:
        return dict(value)
    kind = type(value)
    if kind.__name__ == "mappingproxy" \
            and kind.__module__ == "builtins":
        return {k: value[k] for k in value}
    if kind.__name__ == "ChainMap" \
            and kind.__module__ == "collections":
        maps = value.maps
        if type(maps) is not list or not maps:
            return None
        out = {}
        for part in reversed(maps):
            snap = _stored_map15(part) \
                if type(part) is not dict else dict(part)
            if snap is None or type(part).__name__ \
                    == "ChainMap":
                return None
            out.update(snap)
        return out
    return None


def _stored_seq15(value):
    """Stored sequence contents: list/tuple/deque."""
    if type(value) in (list, tuple):
        return list(value)
    kind = type(value)
    if kind.__name__ == "deque" \
            and kind.__module__ == "collections":
        return list(value)
    return None


def _deep15(value, _depth=0, _seen=None):
    """Container contents recursively (round15): stored
    maps/sequences become plain dict/list; anything else
    is itself, judged by the exact-field guards."""
    if _depth > 12:
        return value
    snap = _stored_map15(value)
    if snap is not None:
        _seen = _seen if _seen is not None else set()
        if id(value) in _seen:
            return {}
        _seen = _seen | {id(value)}
        return {k: _deep15(v, _depth + 1, _seen)
                for k, v in snap.items()}
    seq = _stored_seq15(value)
    if seq is not None and type(value) is not list:
        return [_deep15(v, _depth + 1, _seen) for v in seq]
    if type(value) is list:
        return [_deep15(v, _depth + 1, _seen)
                for v in value]
    return value



def _candidates13_uncached(text):
    """Decoded spellings of a dressed statement (round13)."""
    if type(text) is not str or not text or len(text) > 512:
        return {text} if type(text) is str else set()
    import base64 as _b64
    import codecs as _codecs
    import html as _html
    import quopri as _qp
    import re as _re
    from urllib.parse import unquote as _unquote

    def _decoded(raw):
        out = _readings15(raw)
        out |= {_unquote(raw), _html.unescape(raw),
               _codecs.decode(raw, "rot_13"), raw[::-1],
               "".join(chr(219 - ord(ch))
                       if "a" <= ch <= "z" else
                       chr(155 - ord(ch))
                       if "A" <= ch <= "Z" else ch
                       for ch in raw)}
        # Round14 encodings: rot47, morse, binary/octal/
        # decimal codepoints and punycode labels decode to
        # the same statement.
        out.add("".join(
            chr(33 + (ord(ch) + 14) % 94)
            if "!" <= ch <= "~" else ch for ch in raw))
        _morse = {".-": "a", "-...": "b", "-.-.": "c",
                  "-..": "d", ".": "e", "..-.": "f",
                  "--.": "g", "....": "h", "..": "i",
                  ".---": "j", "-.-": "k", ".-..": "l",
                  "--": "m", "-.": "n", "---": "o",
                  ".--.": "p", "--.-": "q", ".-.": "r",
                  "...": "s", "-": "t", "..-": "u",
                  "...-": "v", ".--": "w", "-..-": "x",
                  "-.--": "y", "--..": "z"}
        if _re.fullmatch(r"[.\-/ ]+", raw) and "-" in raw:
            out.add(" ".join(
                "".join(_morse.get(code, "")
                        for code in word.split())
                for word in raw.split("/")))
        _codes = raw.split()
        if len(_codes) >= 3 and all(
                _re.fullmatch(r"[01]{8}", c) for c in _codes):
            out.add("".join(chr(int(c, 2)) for c in _codes))
        if len(_codes) >= 3 and all(
                c.isdigit() and 32 <= int(c) <= 126
                for c in _codes):
            out.add("".join(chr(int(c)) for c in _codes))
        if "\\" in raw:
            out.add(_re.sub(
                r"\\([0-7]{2,3})",
                lambda m: chr(int(m.group(1), 8)), raw))
        for _label in _re.findall(r"xn--[a-z0-9-]+", raw):
            try:
                out.add(_label.encode().decode("idna"))
            except (UnicodeError, ValueError):
                pass
        if "=" in raw:
            try:
                out.add(_qp.decodestring(
                    raw.encode()).decode("utf-8", "ignore"))
            except Exception:  # noqa: BLE001,S110
                pass
        if "\\u" in raw or "\\x" in raw:
            try:
                out.add(raw.encode("utf-8").decode(
                    "unicode_escape"))
            except (UnicodeDecodeError, ValueError):
                pass
        tokens = _re.findall(
            r"[A-Za-z0-9+/=_\-!#$%&()*;<=>?@^_`{|}~\x22\x27\\]+",
            raw)
        tokens += _re.findall(r"[A-Za-z0-9+=]+", raw)
        tokens += _re.findall(r"[A-Za-z0-9]+", raw)
        tokens.append("".join(
            _re.findall(r"[A-Za-z0-9]+", raw)))
        for tok in tokens:
            if len(tok) < 8:
                continue
            if len(tok) % 2 == 0 and _re.fullmatch(
                    r"[0-9a-fA-F]+", tok):
                try:
                    plain = bytes.fromhex(tok).decode("utf-8")
                    if plain.isprintable():
                        out.add(plain)
                except (UnicodeDecodeError, ValueError):
                    pass
            padded = tok + "=" * (-len(tok) % 4)
            for decoder in (_b64.b64decode,
                            _b64.urlsafe_b64decode):
                try:
                    plain = decoder(
                        padded, validate=False).decode("utf-8")
                except Exception:  # noqa: BLE001,S112
                    continue
                if plain.isprintable():
                    out.add(plain)
            # Round14: base85/ascii85/base32hex tokens.
            for _dec85 in (_b64.b85decode,
                           _b64.a85decode):
                try:
                    _plain85 = _dec85(tok).decode("utf-8")
                except Exception:  # noqa: BLE001,S112
                    continue
                if _plain85.isprintable():
                    out.add(_plain85)
            try:
                _plain32h = _b64.b32hexdecode(
                    tok.upper() + "=" * (-len(tok) % 8)
                ).decode("utf-8")
                if _plain32h.isprintable():
                    out.add(_plain32h)
            except Exception:  # noqa: BLE001,S110
                pass
            upper = tok.upper().rstrip("=")
            if _re.fullmatch(r"[A-Z2-7]+", upper):
                try:
                    plain = _b64.b32decode(
                        upper + "=" * (-len(upper) % 8)
                    ).decode("utf-8")
                    if plain.isprintable():
                        out.add(plain)
                except Exception:  # noqa: BLE001,S110
                    pass
        return {t for t in out if t and len(t) <= 512}

    seen = {text} | _decode16(text)
    frontier = {text}
    for _ in range(3):
        nxt = set()
        for raw in frontier:
            nxt |= _decoded(raw)
        nxt -= seen
        if not nxt or len(seen) > 48:
            break
        seen |= nxt
        frontier = nxt
    return seen



def _candidates13(text):
    if type(text) is not str or not text or len(text) > 512:
        return {text} if type(text) is str else set()
    return set(_cached16(
        _CANDIDATES_CACHE16, text,
        lambda t: frozenset(_candidates13_uncached(t))))


_candidates13.cache_clear = _CANDIDATES_CACHE16.clear


def _secret13(text, _roots=_SECRET13) -> bool:
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    if _secret16(text):
        return True
    if _plain_clean16(text, "secret"):
        return False
    if _compact13(text) == "redacted":
        return False
    if _clause15(text):
        return True
    _stated = _compact13(text)
    for _s in range(1, 26):
        _shifted = "".join(
            chr((ord(ch) - 97 + _s) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in _stated)
        if any(len(root) >= 6 and root in _shifted
               for root in _roots):
            return True
    return any(root in variant
               for cand in _candidates13(text)
               for variant in _variants13(_compact13(cand))
               for root in _roots)


_PHRASE13 = (
    "gatefailed", "gatepassed", "donottrade", "donotplace",
    "donotweigh", "donotuse", "notlive", "nolive",
    "liveblocked", "liveallowed", "shadowonly",
    "shadowmode", "placementrefused", "placementdenied",
    "placementblocked", "anticalibrated", "nottrusted",
    "notapproved", "notcleared", "notgraduated",
    "notweighed", "novote", "votewithheld",
    # Round14 synonym phrases.
    "notallowed", "donotexecute", "standdown",
    "observeonly", "paperonly", "demoonly",
    "monitoronly", "advisoryonly", "killswitch",
    "tradinghalted", "halttrading", "notrading",
    "nevertrade", "cannottrade", "mustnottrade",
    "ordersforbidden", "placementprohibited",
    "notpermitted", "notauthorized", "tradehalted",
    "executiondenied", "credentialis")
_SINGLE13 = frozenset({
    "pass", "passed", "live", "trusted", "approved",
    "cleared", "graduated", "weighed", "blocked",
    "failed", "fail", "failure", "refused", "rejected",
    "veto", "abstain", "untrusted",
    # Round14 synonym/credential singles (word-level:
    # footprint keeps its honest otp substring).
    "allowed", "permitted", "authorized",
    "authorised", "eligible", "qualified",
    "halted", "disabled", "denied", "forbidden",
    "prohibited", "disallowed", "banned",
    "suspended", "paused", "offline", "dormant",
    "withheld", "suppressed", "executable",
    "deployable", "greenlit", "credential",
    "credentials", "bearer", "jwt", "otp", "totp",
    "pincode", "keypair", "passkey"})


def _phrase13(text, _phrases=_PHRASE13,
              _single=_SINGLE13) -> bool:
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    if _phrase16(text) or _secret16(text):
        return True
    if _plain_clean16(text, "phrase"):
        return False
    if _counter15(_compact13(text)):
        return False
    if _auth15(_compact13(text)):
        return True
    if _secret13(text):
        return True
    import re as _re
    # Round14: any Caesar shift of the stated compact form
    # is the same statement (long phrases / exact singles
    # only: a short-root shift of honest prose is noise).
    _stated = _compact13(text)
    for _s in range(1, 26):
        _shifted = "".join(
            chr((ord(ch) - 97 + _s) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in _stated)
        if _shifted in _single or any(
                len(p) >= 7 and p in _shifted
                for p in _phrases):
            return True
    for cand in _candidates13(text):
        if _counter15(_compact13(cand)):
            continue
        words = _re.findall(r"[a-z0-9]+", _fold13(cand))
        compact = "".join(words)
        if _auth15(compact):
            return True
        if any(variant in _single or any(
                p in variant for p in _phrases)
               for variant in _variants13(compact)) or any(
                variant in _single
                for w in words
                for variant in _variants13(w)):
            return True
    return False


def _claim13(key, _roots, _honest=_HONEST12) -> bool:
    if type(key) is not str or not key:
        return False
    if _honest13(_compact13(key)) or _honest16(key) \
            or _compact16(key) in ("note", "session"):
        return False
    if _identity16(key):
        return True
    if _plain_clean16(key, "phrase"):
        return False
    if _auth15(_compact13(key)):
        return True
    _stated = _compact13(key)
    for _s in range(1, 26):
        _shifted = "".join(
            chr((ord(ch) - 97 + _s) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in _stated)
        if any(len(root) >= 6 and root in _shifted
               for root in _roots):
            return True
    return any(
        _auth15(variant) or (
            not _honest13(variant)
            and any(root in variant
                    for root in _roots))
        for cand in _candidates13(key)
        for variant in _variants13(_compact13(cand)))


def _norm12(text) -> str:
    return _compact13(text)


def _secret12(text) -> bool:
    return _secret13(text)


def _phrase_dissent12(text) -> bool:
    return _phrase13(text)


def _claim_key12(key, _norms=_SYNONYM_NORMS,
                 _roots=_CLAIM_ROOTS12,
                 _honest=_HONEST12) -> bool:
    if type(key) is str and (
            _honest16(key)
            or _compact16(key) in ("note", "session")
            or _plain_clean16(key, "phrase")):
        return False
    if _identity16(key):
        return True
    norms = _key_norms(key) if type(key) is str else set()
    if norms & {"passrate", "pwdindex"}:
        return False
    if not norms or norms <= _honest:
        return False
    if any(n.startswith("session") and n[7:] in (
            "id", "open", "close", "start", "end", "date",
            "index", "count") for n in norms):
        return False
    return bool(norms & _norms) or any(
        _auth15(norm) or (
            norm not in _honest
            and any(root in norm for root in _roots))
        for norm in norms)


def _dissent12(node, producer=False, _depth=0,
               _seen=None) -> bool:
    """Dressed dissent beside exact facts (round12/13):
    homoglyph/encoded/affix twins, container/descriptor
    dissent and secret tails are a second statement the
    exact-field guards never read.  Honest names survive."""
    if _depth > 6:
        return True
    if type(node) is str:
        if producer and _norm12(node) in (
                "pass", "passed", "live", "trusted",
                "approved", "cleared", "graduated", "ok"):
            return False
        return _phrase_dissent12(node)
    if node is None or type(node) in (bool, int, float):
        return False
    if type(node) in (bytes, bytearray, memoryview):
        try:
            text = bytes(node).decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            return True
        return bool(text) and (
            _phrase_dissent12(text) or _secret12(text))
    if hasattr(node, "__next__") and hasattr(node, "__iter__"):
        return True  # generator dissent is unreadable dissent
    _snap15 = _stored_map15(node)
    if _snap15 is not None:
        node = _snap15
    if type(node) is dict:
        _seen = _seen if _seen is not None else set()
        if id(node) in _seen:
            return True
        _seen = _seen | {id(node)}
        for key, value in node.items():
            if type(key) is str and _norm12(key) in (
                    "meta", "detail", "execution", "note",
                    "context", "info", "extra", "extras",
                    "comment", "remark", "annotation"):
                def _false_leaf(v, _d=0):
                    if v is False:
                        return True
                    if _d > 6:
                        return True
                    _vmap = _stored_map15(v)
                    if _vmap is not None:
                        return any(
                            _false_leaf(x, _d + 1)
                            for x in _vmap.values())
                    if type(v) in (list, tuple, set,
                                   frozenset) or (
                            type(v).__name__ == "deque"
                            and type(v).__module__
                            == "collections"):
                        return any(_false_leaf(x, _d + 1)
                                   for x in v)
                    return False
                if _false_leaf(value):
                    return True
            if type(key) is str and _secret12(key):
                return True
            if type(key) is str and (
                    _claim_key12(key)
                    or _phrase_dissent12(key)):
                if producer and (value is True
                        or type(value) in (int, float)
                        or (type(value) in (list, tuple)
                            and all(type(v) is int
                                    for v in value))
                        or (type(value) is str
                            and _norm12(value) in (
                                "pass", "passed", "live",
                                "trusted", "approved",
                                "cleared", "graduated"))):
                    pass
                else:
                    return True
            elif type(key) not in (str, int, float, bool,
                                   type(None)) and (
                    _dissent12(key, producer, _depth + 1,
                               _seen)
                    or type(key) not in (
                        tuple, list, set, frozenset,
                        bytes, bytearray)):
                return True
            if _dissent12(value, producer, _depth + 1,
                          _seen):
                return True
        return False
    if type(node) in (list, tuple, set, frozenset) or (
            type(node).__name__ == "deque"
            and type(node).__module__ == "collections"):
        return any(_dissent12(v, producer, _depth + 1,
                              _seen) for v in node)
    # Exact stored scalars are bookkeeping, never dissent;
    # any other object (descriptor, foreign container) is
    # an unreadable second statement beside exact facts.
    if type(node).__module__ == "numpy":
        # Round14: only exact numpy numerics are stored
        # bookkeeping; np.str_/bytes_/bool_/array dress is
        # a container statement beside exact facts.
        return type(node).__name__ not in (
            "int8", "int16", "int32", "int64", "uint8",
            "uint16", "uint32", "uint64", "float16",
            "float32", "float64", "longlong", "ulonglong",
            "half", "single", "double", "longdouble",
            "datetime64", "timedelta64")
    if type(node).__module__ in ("decimal", "datetime",
                                 "uuid", "pathlib"):
        return _secret12(str(node)) \
            if type(node).__module__ == "pathlib" else False
    return not (
        type(node).__name__ in ("Timestamp", "Timedelta")
        and type(node).__module__.startswith("pandas"))


def _synonym_extra(block, known=(),
                   _norms=_SYNONYM_NORMS) -> bool:
    block = _stored_map15(block)
    if block is None:
        return False
    return any(
        not (type(k) is str and k in known)
        and _claim_key12(k, _norms=_norms)
        for k in block)

def _f(value: Any) -> float | None:
    # Exact scalars only (intel6c): a float/int subclass whose
    # __float__/__int__ claims a value it does not store is
    # not a measurement. Numpy scalars are stored values.
    if type(value) not in (int, float) and not (
            isinstance(value, (np.integer, np.floating))
            and type(value).__module__ == "numpy"):
        return None
    return _fin2(value)


def _exact_count(value: Any) -> int | None:
    if type(value) is int:
        return value if 0 <= value <= 10 ** 9 else None
    if isinstance(value, np.integer) \
            and type(value).__module__ == "numpy":
        v = int(value)
        return v if 0 <= v <= 10 ** 9 else None
    v = _f(value)
    if v is None or v < 0 or v > 10 ** 9 or v != int(v):
        return None
    return int(v)


def _exact_unit(value: Any) -> float | None:
    v = _f(value)
    return v if v is not None and 0.0 <= v <= 1.0 else None


def _r(value: float | None, nd: int = 2) -> float | None:
    return None if value is None else round(float(value), nd)


# ── models (house gbm family; sklearn present, lightgbm not) ──


def _clf(seed: int = 0):
    from sklearn.ensemble import HistGradientBoostingClassifier

    return HistGradientBoostingClassifier(
        max_iter=250, learning_rate=0.06, max_leaf_nodes=31,
        min_samples_leaf=40, l2_regularization=1.0,
        random_state=seed)


def _qreg(alpha: float, seed: int = 0):
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(
        loss="quantile", quantile=alpha,
        max_iter=250, learning_rate=0.06, max_leaf_nodes=31,
        min_samples_leaf=40, l2_regularization=1.0,
        random_state=seed)


def _mreg(seed: int = 0):
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(
        loss="squared_error",
        max_iter=250, learning_rate=0.06, max_leaf_nodes=31,
        min_samples_leaf=40, l2_regularization=1.0,
        random_state=seed)


# ── training data ───────────────────────────────────────────────


def _forward_arrays(h1: pd.DataFrame, horizon: int):
    """Per-bar forward outcomes, position-aligned (NaN where the
    window is incomplete or non-finite): endpoint return %,
    run-up and run-down in price units.  The same primitives as
    outlook.forward_outcomes, kept aligned instead of filtered
    so training rows can be indexed by bar position."""
    n = len(h1) if hasattr(h1, "index") else 0
    ret = np.full(n, np.nan)
    run_up = np.full(n, np.nan)
    run_dn = np.full(n, np.nan)
    horizon = pos_int(horizon)
    if horizon is None or n <= horizon:
        return ret, run_up, run_dn
    if isinstance(h1.index, pd.DatetimeIndex) and (
            h1.index.hasnans or h1.index.duplicated().any()
            or not h1.index.is_monotonic_increasing):
        return ret, run_up, run_dn
    if isinstance(h1.index, pd.DatetimeIndex) and n > 2:
        # Dense-copy tape (round9): forward windows on a
        # minute/31min/alternating tape are not the H1
        # horizon the direction classes name.
        _gaps = np.diff(h1.index.as_unit('ns').asi8) / 1e9
        if float(np.median(_gaps)) < 3300.0 \
                or float(np.median(_gaps)) > 4 * 3600.0 \
                or float(np.mean(_gaps < 3300.0)) > 0.02:
            return ret, run_up, run_dn
    from ._guard import frame_arrays
    arrays, sound = frame_arrays(h1)
    if arrays is None:
        return ret, run_up, run_dn
    close, high, low = arrays["close"], arrays["high"], arrays["low"]
    rmax = pd.Series(high).rolling(horizon).max().to_numpy()
    rmin = pd.Series(low).rolling(horizon).min().to_numpy()
    base = close[:-horizon]
    ret[:-horizon] = (close[horizon:] / base - 1.0) * 100.0
    run_up[:-horizon] = np.maximum(0.0, rmax[horizon:] - base)
    run_dn[:-horizon] = np.maximum(0.0, base - rmin[horizon:])
    # Corrupt bar anywhere in [t, t+horizon] voids the outcome.
    corrupt = np.concatenate([[0], np.cumsum(~sound)])
    window_sound = (corrupt[horizon + 1:n + 1]
                    - corrupt[:n - horizon]) == 0 \
        if n > horizon else np.zeros(0, dtype=bool)
    ok = np.isfinite(ret) & np.isfinite(run_up) \
        & np.isfinite(run_dn)
    ok[:-horizon] &= window_sound[:len(ok) - horizon]
    ret[~ok] = np.nan
    run_up[~ok] = np.nan
    run_dn[~ok] = np.nan
    return ret, run_up, run_dn


def _slice_frames(frames: dict, through) -> dict:
    """Every frame cut to bars at or before ``through`` — the
    cutoff is applied before ANY feature or label exists, so
    nothing downstream can read past it."""
    if through is None:
        if type(frames) is not dict:
            raise ValueError("training frames are not a mapping")
        return dict(frames)
    if isinstance(through, (bool, int, float, np.bool_)) \
            or (isinstance(through, str)
                and type(through) is not str) \
            or type(frames) is not dict:
        raise ValueError(
            "training cutoff/frames unparseable")
    try:
        ts = pd.Timestamp(through)
    except Exception as exc:
        raise ValueError(
            "training cutoff unparseable") from exc
    if pd.isna(ts):
        raise ValueError("training cutoff is NaT — refused")
    out = {}
    for tf, frame in (frames or {}).items():
        if frame is None or len(frame) == 0:
            out[tf] = frame
            continue
        if not isinstance(frame.index, pd.DatetimeIndex) \
                or frame.index.hasnans \
                or frame.index.duplicated().any():
            raise ValueError(f"{tf} frame index is not clean stamps")
        cut = ts
        if frame.index.tz is not None and cut.tzinfo is None:
            cut = cut.tz_localize("UTC")
        elif frame.index.tz is None and cut.tzinfo is not None:
            cut = cut.tz_localize(None)
        out[tf] = frame.sort_index().loc[:cut]
    return out


def _oof_fold_params(n: int, horizon: int) -> tuple[int, int]:
    """(initial_train, step) for one horizon's OOF folds.

    A fold starting at s trains on rows t < s - horizon (the
    purge) and tests rows in [s, s+step) whose label is known
    (t < n - horizon).  Both sets are non-empty only for
    horizon + OOF_FIRST_TRAIN_MIN <= s < n - horizon; when that
    interval is empty no honest OOF coverage exists at this
    window size and the params still describe the empty
    interval (make_folds then yields no folds, and the horizon
    is recorded uncalibrated — never a silent never-state)."""
    first = max(OOF_FIRST_FLOOR, horizon + OOF_FIRST_TRAIN_MIN)
    last = n - horizon
    if last <= first:
        return first, max(100, OOF_FIRST_TRAIN_MIN)
    step = max(100, (last - first) // OOF_FOLD_BLOCKS)
    return first, step


def _oof_probs(factory, Xv: np.ndarray, y: np.ndarray,
               known: np.ndarray, horizon: int,
               seed: int) -> np.ndarray:
    """Walk-forward out-of-fold class probabilities for one
    target: expanding chronological folds, house purge via
    walkforward.make_folds, horizon-aware fold placement (see
    _oof_fold_params).  Returns an (n_rows, n_classes) array,
    NaN where a row was never out-of-fold predicted."""
    from .walkforward import make_folds

    n = len(Xv)
    out = np.full((n, len(CLASSES)), np.nan)
    if factory == "binary":
        out = np.full((n, 2), np.nan)
    initial_train, step = _oof_fold_params(n, horizon)
    folds = make_folds(n, known, horizon,
                       initial_train=initial_train, step=step)
    for fold in folds[:OOF_MAX_FOLDS]:  # bounded: the calibration
        # fit's tail
        tr, te = fold.train_idx, fold.test_idx
        ytr = y[tr]
        if len(np.unique(ytr[~np.isnan(ytr)])) < 2:
            continue
        model = _clf(seed)
        # Int labels keep classes_ integral for the class
        # guards; a NaN label keeps sklearn's loud refusal
        # (astype(int) would mint a garbage INT_MIN class).
        model.fit(Xv[tr], ytr.astype(int)
                  if np.isfinite(ytr).all() else ytr)
        proba = np.asarray(model.predict_proba(Xv[te]),
                           dtype=float)
        for j, cls in enumerate(model.classes_):
            out[np.ix_(te, [int(cls)])] = proba[:, [j]]
    return out


def _direction_classes(ret: np.ndarray,
                       deadband: float) -> np.ndarray:
    return np.where(ret > deadband, _CLASS_IDX["up"],
                    np.where(ret < -deadband, _CLASS_IDX["dn"],
                             _CLASS_IDX["neutral"])).astype(float)


def _oof_direction(Xv: np.ndarray, ret: np.ndarray,
                   known: np.ndarray, horizon: int,
                   seed: int) -> tuple[np.ndarray, np.ndarray]:
    """Walk-forward OOF direction probabilities + the OOF class
    labels they are scored against, with a PER-FOLD TRAIN-ONLY
    deadband (slice B).

    The deadband is 0.15 x the forward-return stdev.  Computing
    that stdev over the FULL sample (the old shape) defined
    every fold's test labels — and the isotonic outcomes fitted
    on them — using the test rows' own realized returns:
    leakage into the calibration, exactly where honesty is
    claimed.  Here each fold's deadband comes from its purged
    training rows only (their label windows end before the test
    block opens, so those returns were knowable), and both the
    fold's training labels and its test outcomes use that
    fold's deadband.  The served artifact's deadband/base rates
    still come from all training rows — that is the final fit,
    not an out-of-fold claim."""
    from .walkforward import make_folds

    n = len(Xv)
    out = np.full((n, len(CLASSES)), np.nan)
    oof_cls = np.full(n, np.nan)
    initial_train, step = _oof_fold_params(n, horizon)
    folds = make_folds(n, known, horizon,
                       initial_train=initial_train, step=step)
    for fold in folds[:OOF_MAX_FOLDS]:
        tr, te = fold.train_idx, fold.test_idx
        sd = float(np.std(ret[tr]))
        if not math.isfinite(sd) or sd <= 0:
            continue
        cls = _direction_classes(ret, DEADBAND_SIGMA * sd)
        ytr = cls[tr]
        if len(np.unique(ytr)) < 2:
            continue
        model = _clf(seed)
        model.fit(Xv[tr], ytr.astype(int))
        proba = np.asarray(model.predict_proba(Xv[te]),
                           dtype=float)
        for j, cls_idx in enumerate(model.classes_):
            out[np.ix_(te, [int(cls_idx)])] = proba[:, [j]]
        oof_cls[te] = cls[te]
    return out, oof_cls


def _fit_isotonic(scores: np.ndarray, outcomes: np.ndarray):
    """Isotonic map (score -> probability) or None when the
    out-of-fold pairs cannot carry one: too few pairs, or a
    single realized class (a map fitted on one class is a
    constant wearing a lab coat)."""
    scores = _numeric_array(scores)
    outcomes = _numeric_array(outcomes)
    if scores.ndim != 1 or outcomes.shape != scores.shape:
        return None
    ok = np.isfinite(scores) & np.isfinite(outcomes) \
        & (scores >= 0.0) & (scores <= 1.0) \
        & ((outcomes == 0.0) | (outcomes == 1.0))
    if int(ok.sum()) < MIN_OOF_PAIRS:
        return None
    if len(np.unique(outcomes[ok])) < 2:
        return None
    from sklearn.isotonic import IsotonicRegression

    iso = IsotonicRegression(out_of_bounds="clip")
    iso.fit(scores[ok], outcomes[ok])
    return iso


def _apply_isotonic(iso, raw: float) -> float:
    v = _exact_unit(raw)
    if v is None or not model_ok(iso, "predict"):
        return float("nan")
    out = _numeric_array(iso.predict([v]))
    return float(out.reshape(-1)[0]) if out.size == 1 \
        else float("nan")


def _horizon_entry(X: pd.DataFrame, Xv: np.ndarray,
                   h1: pd.DataFrame, atr: np.ndarray,
                   horizon: int, seed: int) -> dict | None:
    """Train one horizon's full estimator set, or None when its
    labeled rows fall below the floor (the artifact records the
    horizon as absent — F1 keeps answering it)."""
    pos = h1.index.get_indexer(X.index)
    if (pos < 0).any():
        # A feature row with no H1 bar read the LAST bar's
        # outcome (pos=-1 wrap) — leakage by index arithmetic.
        return None
    close = h1["close"].to_numpy(dtype=float)
    ret_all, run_up_all, run_dn_all = _forward_arrays(h1, horizon)
    ret = ret_all[pos]
    labels = build_labels_for_horizon(h1, atr, horizon)
    y_up = labels["y_up"].reindex(X.index).to_numpy(dtype=float)
    y_dn = labels["y_dn"].reindex(X.index).to_numpy(dtype=float)
    known = np.isfinite(ret) & np.isfinite(y_up) & np.isfinite(y_dn)
    if int(known.sum()) < MIN_HORIZON_ROWS:
        return None
    sd = float(np.std(ret[known]))
    if not math.isfinite(sd) or sd <= 0:
        return None
    deadband = DEADBAND_SIGMA * sd
    cls = _direction_classes(ret, deadband)
    cls[~known] = np.nan

    entry: dict[str, Any] = {
        "deadband_pct": round(deadband, 4),
        "n_train": int(known.sum()),
        "oof_n": 0,
        "base_rates": {
            name: round(float(np.mean(cls[known] == idx)), 4)
            for name, idx in _CLASS_IDX.items()},
    }

    # ── direction: final fit + OOF isotonic per class ──
    dir_model = _clf(seed)
    # Int labels: float classes_ [0., 1., 2.] was refused by
    # proba_ok at predict, so every horizon read
    # "uncalibrated" however honest its isotonic fit.
    dir_model.fit(Xv[known], cls[known].astype(int))
    entry["dir_model"] = dir_model
    # OOF labels/outcomes under per-fold train-only deadbands
    # (_oof_direction) — never the full-sample cls above.
    oof, oof_cls = _oof_direction(Xv, ret, known, horizon, seed)
    oof_rows = np.isfinite(oof_cls)
    entry["oof_n"] = int(oof_rows.sum())
    calibrators: dict[str, Any] = {}
    for name, idx in _CLASS_IDX.items():
        outcomes = np.where(oof_rows, (oof_cls == idx).astype(float),
                            np.nan)
        calibrators[name] = _fit_isotonic(oof[:, idx], outcomes)
    entry["dir_calibrators"] = calibrators

    # ── barrier (large-move) classifiers ──
    for side, y in (("up", y_up), ("dn", y_dn)):
        yk = np.isfinite(y)
        model = _clf(seed)
        model.fit(Xv[yk], y[yk].astype(int))
        entry[f"{side}_model"] = model
        yb = np.where(yk, y, np.nan)
        oof_b = _oof_probs("binary", Xv, yb, yk, horizon, seed)
        entry[f"{side}_calibrator"] = _fit_isotonic(
            oof_b[:, 1], yb)

    # ── calibration standing, named, never silent ──
    # A horizon whose OOF coverage cannot carry an isotonic fit
    # states no probabilities (shadow or rendered), so it can
    # never accrue live resolutions and never graduate.  That
    # state used to be invisible — the calibrator was simply
    # None.  It is now recorded with its OOF pair count and the
    # reason, in the artifact and (via train_trained) in the
    # summary, so the record and the status surface can name it.
    dir_calibrated = all(
        calibrators[name] is not None for name in CLASSES)
    bar_calibrated = {
        side: entry.get(f"{side}_calibrator") is not None
        for side in ("up", "dn")}
    if dir_calibrated:
        cal_status, cal_reason = "calibrated", None
    elif int(oof_rows.sum()) < MIN_OOF_PAIRS:
        cal_status = "uncalibrated"
        cal_reason = (
            f"only {int(oof_rows.sum())} out-of-fold pairs "
            f"(< {MIN_OOF_PAIRS}) on a {int(known.sum())}-row "
            f"window: horizon {horizon} needs a longer training "
            f"window for its {horizon}-bar purge")
    else:
        missing = [name for name in CLASSES
                   if calibrators[name] is None]
        cal_status = "uncalibrated"
        cal_reason = (
            f"{int(oof_rows.sum())} out-of-fold pairs but no "
            f"isotonic fit for class {','.join(missing)} "
            f"(single realized class in the out-of-fold rows)")
    entry["calibration"] = {
        "status": cal_status,
        "reason": cal_reason,
        "oof_n": int(oof_rows.sum()),
        "dir_calibrated": dir_calibrated,
        "deadband_oof": "per-fold train-only",
        "barrier_calibrated": bar_calibrated,
    }

    # ── quantiles of the forward return + excursion means ──
    entry["quantiles"] = {}
    for alpha in (_Q_LO, 0.5, _Q_HI):
        model = _qreg(alpha, seed)
        model.fit(Xv[known], ret[known])
        entry["quantiles"][alpha] = model
    entry["exc_models"] = {}
    ref = close[pos]
    for side, arr in (("up", run_up_all), ("dn", run_dn_all)):
        pct = arr[pos] / np.where(ref > 0, ref, np.nan) * 100.0
        ok = np.isfinite(pct)
        model = _mreg(seed)
        model.fit(Xv[ok], pct[ok])
        entry["exc_models"][side] = model
    return entry


def train_trained(frames: dict, out_path: str | Path, *,
                  through=None, seed: int = 0) -> dict:
    """Train the F2 artifact from the stack frames and save it
    atomically.  ``through`` is the walk-forward cutoff: frames
    are sliced to it before anything is computed.  Raises
    ValueError on failed data-quality gates — the caller records
    the reason and the previous artifact stays untouched."""
    try:
        import joblib
    except ImportError:
        # Training genuinely cannot run without joblib; the
        # caller records the failure and the previous artifact
        # stays live — same shape as any other training failure.
        raise ValueError(
            "cannot train F2: joblib is not installed on this host")

    if not (type(out_path) is str or (
            isinstance(out_path, Path)
            and type(out_path).__module__ == "pathlib")) \
            or type(frames) is not dict:
        raise ValueError("cannot train F2: junk frames/path")
    check_output_path(out_path, refuse_parent_symlink=True)
    if any(a.is_symlink()
           for a in Path(out_path).absolute().parents):
        raise ValueError("cannot train F2: output under a "
                         "symlinked directory")
    if type(seed) is not int or not 0 <= seed <= 2 ** 32 - 1:
        # A huge-int seed crashed sklearn instead of refusing.
        raise ValueError("seed is not a non-negative int")
    frames = _slice_frames(frames, through)
    # Stack frames are open-stamped; normalize to close stamps so
    # features and labels share decision instants (mtf-v3: the
    # open-stamp as-of merge leaked the containing H4/D1 bar into
    # training rows). Slicing stays in the caller's stamp space,
    # before normalization, so ``through`` keeps its meaning.
    frames = close_stamped_frames(frames, stamp="open")
    h1 = frames.get("H1")
    if h1 is None or len(h1) == 0:
        raise ValueError("cannot train F2: no H1 frame")
    if not isinstance(h1.index, pd.DatetimeIndex):
        raise ValueError("cannot train F2: H1 needs a DatetimeIndex")
    X = build_mtf_frame(frames, stamp="close")
    if len(X) < MIN_TRAIN_ROWS:
        raise ValueError(
            f"cannot train F2: too few usable MTF rows "
            f"({len(X)} < {MIN_TRAIN_ROWS})")
    if len(X) > MAX_TRAIN_ROWS:
        X = X.iloc[-MAX_TRAIN_ROWS:]
    h1 = h1.sort_index()
    atr = _atr(h1).to_numpy(dtype=float)
    Xv = X.to_numpy(dtype=float)
    horizons: dict[int, dict] = {}
    skipped: list[int] = []
    for h in HORIZONS:
        entry = _horizon_entry(X, Xv, h1, atr, h, seed)
        if entry is None:
            skipped.append(h)
        else:
            horizons[h] = entry
    if not horizons:
        raise ValueError(
            "cannot train F2: no horizon cleared its labeled-row "
            f"floor ({MIN_HORIZON_ROWS})")
    artifact = {
        "version": ARTIFACT_VERSION,
        "feature_set": FEATURE_SET,
        "symbol": "XAUUSD",
        "features": list(X.columns),
        "train_start": str(X.index[0]),
        "trained_through": str(X.index[-1]),
        "trained_at": datetime.datetime.now(
            datetime.timezone.utc).isoformat(),
        "train_rows": int(len(X)),
        "horizons": horizons,
        "skipped_horizons": skipped,
    }
    valid, reason = _validate_artifact(artifact)
    if not valid:
        raise ValueError(f"trained artifact invalid: {reason}")
    out_path = Path(out_path)
    atomic_write(out_path, lambda tmp: joblib.dump(artifact, tmp),
                 refuse_parent_symlink=True)
    uncalibrated = {
        h: (entry.get("calibration") or {}).get("reason")
        for h, entry in horizons.items()
        if (entry.get("calibration") or {}).get("status")
        == "uncalibrated"}
    return {
        # Plain-phrase secret in the output path never echoes.
        "saved": "<redacted>" if _secret12(str(out_path))
        else str(out_path),
        "version": ARTIFACT_VERSION,
        "trained_at": artifact["trained_at"],
        "trained_through": artifact["trained_through"],
        "train_rows": artifact["train_rows"],
        "horizons": sorted(horizons),
        "skipped_horizons": skipped,
        "calibration": {
            h: (entry.get("calibration") or {}).get("status")
            for h, entry in horizons.items()},
        "uncalibrated_horizons": uncalibrated,
    }


def _validate_artifact(artifact) -> tuple[bool, str]:
    if type(artifact) is not dict:
        return False, "artifact is not a dict"
    # Closed artifact vocabulary (round8): an extra field
    # (a secret-bearing note, a respelled claim) is not
    # provenance the trainer wrote, and it journals with
    # the artifact wherever provenance renders.
    if set(artifact) - {
            "version", "feature_set", "symbol", "features",
            "train_start", "trained_through", "trained_at",
            "train_rows", "horizons", "skipped_horizons"}:
        return False, "artifact has unknown fields"
    if type(artifact.get("version")) is not str \
            or artifact.get("version") != ARTIFACT_VERSION:
        # Never echo the claimed value: a token planted in
        # the version slot journaled through the reason.
        return False, "artifact version mismatch"
    if type(artifact.get("feature_set")) is not str \
            or artifact.get("feature_set") != FEATURE_SET:
        # Pre-mtf-v3 artifacts trained on open-stamp-leaked
        # features; scoring them on aligned features is the
        # train/serve skew in reverse. Refuse -> retrain.
        return False, "artifact feature_set mismatch"
    feats = artifact.get("features")
    # Producer feature names are lowercase identifiers
    # (round9): a secret token in the feature list, or a
    # homoglyph/leet duplicate of a stated feature,
    # journals as provenance it never was.
    if type(feats) is not list or not feats \
            or not all(type(f) is str
                       and re.fullmatch(r"[a-z][a-z0-9_]*", f)
                       and len(f) <= 128
                       # Plain-phrase secret feature names
                       # (recovery_phrase/passcode/iban/cvv)
                       # refuse; token_count/fencing_token/
                       # session_*/pin_bar survive (round12).
                       and not _secret12(f) for f in feats) \
            or len(set(feats)) != len(feats):
        return False, "artifact has no clean feature list"
    _feat_norms = [_key_norms(f) for f in feats]
    if any(_feat_norms[i] & _feat_norms[j]
           for i in range(len(feats))
           for j in range(i + 1, len(feats))):
        return False, "artifact has no clean feature list"
    # Train window provenance is journaled verbatim: a
    # secret/injection there is not provenance (intel7c).
    if "train_start" in artifact:
        start = artifact.get("train_start")
        try:
            stamp = pd.Timestamp(start) \
                if type(start) is str and len(start) <= 64 \
                else None
        except Exception:  # noqa: BLE001
            stamp = None
        if stamp is None or pd.isna(stamp):
            return False, "artifact train_start junk"
        # A train window starting after its own cutoff is
        # a contradiction, not provenance (round8).
        try:
            through = pd.Timestamp(
                artifact.get("trained_through"))
        except Exception:  # noqa: BLE001 — stamps_sane names it
            through = None
        if through is not None and not pd.isna(through):
            start_a = stamp if stamp.tzinfo is not None \
                else stamp.tz_localize("UTC")
            through_a = through \
                if through.tzinfo is not None \
                else through.tz_localize("UTC")
            if start_a > through_a:
                return False, "artifact train_start junk"
    if "train_rows" in artifact and (
            _exact_count(artifact.get("train_rows")) is None
            or not artifact.get("train_rows")):
        return False, "artifact train_rows junk"
    if "train_rows" in artifact and "train_start" in artifact:
        # Rows are H1 bars inside the stated window
        # (round9): 100k rows in a one-day window is dense
        # copies minting a training sample.
        try:
            _start = pd.Timestamp(artifact.get("train_start"))
            _through = pd.Timestamp(
                artifact.get("trained_through"))
            if _start.tzinfo is None:
                _start = _start.tz_localize("UTC")
            if _through.tzinfo is None:
                _through = _through.tz_localize("UTC")
            _span_h = (_through - _start).total_seconds() / 3600.0
            if _span_h < 0 or _exact_count(
                    artifact.get("train_rows")) \
                    > int(_span_h * 60 / 55) + 2:
                return False, "artifact train_rows junk"
        except Exception:  # noqa: BLE001,S110 — stamps below
            pass
    skipped = artifact.get("skipped_horizons")
    if skipped is not None and (
            type(skipped) is not list
            or any(type(h) is not int or h not in HORIZONS
                   for h in skipped)
            or len(set(skipped)) != len(skipped)):
        return False, "artifact skipped_horizons junk"
    if type(artifact.get("symbol")) is not str \
            or artifact.get("symbol") != "XAUUSD":
        return False, "artifact symbol is not XAUUSD"
    horizons = artifact.get("horizons")
    if type(horizons) is not dict or not horizons:
        return False, "artifact has no horizons"
    seen_h = set()
    for h, entry in horizons.items():
        h_int = (h if type(h) is int else
                 int(h) if type(h) is str and h.isdigit()
                 and str(int(h)) == h else None)
        if h_int not in HORIZONS or h_int in seen_h:
            return False, "artifact horizon key is junk"
        seen_h.add(h_int)
        if type(entry) is not dict \
                or set(entry) - {
                    "deadband_pct", "n_train", "oof_n",
                    "base_rates", "dir_model",
                    "dir_calibrators", "up_model", "dn_model",
                    "up_calibrator", "dn_calibrator",
                    "calibration", "quantiles",
                    "exc_models"} \
                or not model_ok(entry.get("dir_model")):
            return False, f"artifact horizon {h} lacks a model"
        # A horizon trained on more rows than the stated
        # window holds is impossible accounting (round8).
        train_rows = _exact_count(artifact.get("train_rows"))
        for slot in ("n_train", "oof_n"):
            stated = _exact_count(entry.get(slot))
            if train_rows is not None \
                    and stated is not None \
                    and stated > train_rows:
                return False, \
                    f"artifact horizon {h} {slot} junk"
        # Optional model slots, when present, must be models —
        # junk there crashes scoring, not validation.
        for slot in ("up_model", "dn_model"):
            if entry.get(slot) is not None \
                    and not model_ok(entry.get(slot)):
                return False, f"artifact horizon {h} {slot} junk"
        # Model-slot keys are the trainer's closed sets
        # (round8): a secret/junk key beside the real
        # quantile/excursion/calibrator models is not a
        # slot the trainer wrote.
        for slot, allowed in (
                ("quantiles", {_Q_LO, 0.5, _Q_HI}),
                ("exc_models", {"up", "dn"})):
            models = entry.get(slot)
            if models is not None and (
                    type(models) is not dict
                    or not set(models) <= allowed
                    or any(type(k) not in (str, float)
                           for k in models)
                    or not all(
                        model_ok(m, "predict")
                        for m in models.values())):
                return False, f"artifact horizon {h} {slot} junk"
        cals = entry.get("dir_calibrators")
        if cals is not None and (type(cals) is not dict
                or any(type(k) is not str for k in cals)
                or not set(cals) <= set(CLASSES)
                or any(v is not None and not model_ok(v, "predict")
                       for v in cals.values())):
            return False, f"artifact horizon {h} calibrators junk"
        for slot in ("up_calibrator", "dn_calibrator"):
            v = entry.get(slot)
            if v is not None and not model_ok(v, "predict"):
                return False, f"artifact horizon {h} {slot} junk"
        deadband = entry.get("deadband_pct")
        if deadband is not None and (_f(deadband) is None
                                     or not 0 <= _f(deadband)
                                     <= 10.0):
            return False, f"artifact horizon {h} deadband junk"
        if entry.get("n_train") is not None \
                and entry.get("oof_n") is not None \
                and _exact_count(entry.get("oof_n")) is not None \
                and _exact_count(entry.get("n_train")) is not None \
                and _exact_count(entry.get("oof_n")) \
                > _exact_count(entry.get("n_train")):
            return False, f"artifact horizon {h} oof_n junk"
        cal = entry.get("calibration")
        if cal is not None:
            if type(cal) is not dict \
                    or set(cal) - {
                        "status", "reason", "oof_n",
                        "dir_calibrated", "deadband_oof",
                        "barrier_calibrated"} \
                    or cal.get("status") not in (
                        "calibrated", "uncalibrated"):
                return False, f"artifact horizon {h} cal junk"
            if "oof_n" in cal and _exact_count(
                    cal.get("oof_n")) is None:
                return False, f"artifact horizon {h} cal junk"
            if "dir_calibrated" in cal and type(
                    cal.get("dir_calibrated")) is not bool:
                return False, f"artifact horizon {h} cal junk"
            if "deadband_oof" in cal and cal.get(
                    "deadband_oof") != "per-fold train-only":
                return False, f"artifact horizon {h} cal junk"
            barrier = cal.get("barrier_calibrated")
            if barrier is not None and (
                    type(barrier) is not dict
                    or not set(barrier) <= {"up", "dn"}
                    or any(type(v) is not bool
                           for v in barrier.values())):
                return False, f"artifact horizon {h} cal junk"
            # Calibration self-contradiction (round9):
            # status/dir_calibrated/oof_n/barrier claims
            # must agree with the entry and the calibrators
            # actually present.
            if "dir_calibrated" in cal and (
                    cal.get("dir_calibrated")
                    != (cal.get("status") == "calibrated")):
                return False, f"artifact horizon {h} cal junk"
            if cal.get("status") == "calibrated":
                # Calibrated over absent isotonic fits is a
                # claim the writer cannot produce (round10):
                # status derives from every calibrator
                # being present.
                _cals = entry.get("dir_calibrators")
                if type(_cals) is not dict or any(
                        _cals.get(name) is None
                        for name in CLASSES):
                    return False, \
                        f"artifact horizon {h} cal junk"
            if "oof_n" in cal and entry.get("oof_n") is not None \
                    and _exact_count(cal.get("oof_n")) \
                    != _exact_count(entry.get("oof_n")):
                return False, f"artifact horizon {h} cal junk"
            if barrier is not None:
                for _side, _claimed in barrier.items():
                    _present = entry.get(
                        f"{_side}_calibrator") is not None
                    if _claimed != _present:
                        return False, \
                            f"artifact horizon {h} cal junk"
            reason = cal.get("reason")
            # The reason renders into fields/journal: only
            # the trainer's own sentence shapes are provenance.
            if cal.get("status") == "calibrated":
                if reason is not None:
                    return False, \
                        f"artifact horizon {h} cal junk"
            elif type(reason) is not str or not re.fullmatch(
                    r"(only \d+ out-of-fold pairs \(< \d+\) on "
                    r"a \d+-row window: horizon \d+ needs a "
                    r"longer training window for its \d+-bar "
                    r"purge|\d+ out-of-fold pairs but no "
                    r"isotonic fit for class [a-z,]+ \(single "
                    r"realized class in the out-of-fold "
                    r"rows\))", reason):
                return False, f"artifact horizon {h} cal junk"
        for slot in ("n_train", "oof_n"):
            v = entry.get(slot)
            if v is not None and _exact_count(v) is None:
                return False, f"artifact horizon {h} {slot} junk"
        rates = entry.get("base_rates")
        if rates is not None and (type(rates) is not dict
                or set(rates) != set(CLASSES)
                or any(_exact_unit(rates.get(c)) is None
                       for c in CLASSES)
                or abs(sum(_exact_unit(rates[c])
                           for c in CLASSES) - 1.0) > 0.01):
            return False, f"artifact horizon {h} base_rates junk"
    if skipped and set(skipped) & seen_h:
        # A horizon both skipped and present contradicts
        # itself (round8).
        return False, "artifact skipped_horizons junk"
    stamp_reason = stamps_sane(artifact.get("trained_through"),
                               artifact.get("trained_at"))
    if stamp_reason:
        return False, f"artifact {stamp_reason}"
    return True, "artifact valid"


def retrain_accrual(artifact: dict | None, h1_index,
                    now: datetime.datetime,
                    book: "ProbabilityBook | None" = None) -> dict:
    """The F2 retrain accrual as DATA (completion-04): how many
    new H1 bars have accrued against ``RETRAIN_NEW_BARS`` since
    the artifact's training cutoff, and how old the artifact is
    against ``RETRAIN_MAX_AGE_DAYS``.  ``needs_retrain`` is this
    computation's verdict; the status surface and the runtime
    manifest read the same numbers, so "how close is the next
    retrain" is never a reason string someone has to parse.

    ``book`` (optional, the live probability book) adds the
    CALIBRATION cause: a horizon the artifact actually states
    for — all direction calibrators present — whose live book
    carries at least ``GRAD_MIN_N`` resolutions at an ECE above
    ``GRAD_MAX_ECE`` marks the artifact stale.  That is the
    live failure of Nov 13–18: h72 graduated, then drifted to
    ECE 0.127 while the bar (500) and age (21d) triggers still
    slept.  Horizons the artifact cannot state for never count
    here — retraining the same window cannot fix them, and a
    stale book entry for one must not force retrains forever.
    The calibration cause additionally requires the artifact to
    be past ``CALIBRATION_MIN_AGE_DAYS``: the book is cumulative
    across artifacts, so without that floor the cause would
    refire on the very next cycle after every retrain."""
    acc: dict[str, Any] = {
        "new_bars": None, "threshold": RETRAIN_NEW_BARS,
        "age_days": None, "max_age_days": RETRAIN_MAX_AGE_DAYS,
        "trained_through": None, "due": True, "cause": None,
        "reason": "", "calibration": {"horizons": {}, "due": False,
                                      "cause": None, "reason": ""},
    }
    if not artifact:
        acc.update(cause="no_artifact",
                   reason="no trained artifact")
        return acc
    valid, reason = _validate_artifact(artifact)
    if not valid:
        acc.update(cause="invalid",
                   reason=f"artifact invalid ({reason}) — retraining")
        return acc
    through = pd.Timestamp(artifact["trained_through"])
    try:
        idx = pd.DatetimeIndex(h1_index)
    except Exception:  # noqa: BLE001
        acc.update(cause="invalid",
                   reason="h1 index unparseable — retraining")
        return acc
    idx = idx[~idx.isna()].unique()
    if idx.tz is not None and through.tzinfo is None:
        through = through.tz_localize("UTC")
    elif idx.tz is None and through.tzinfo is not None:
        through = through.tz_localize(None)
    trained_at = pd.Timestamp(artifact["trained_at"])
    now_ts = pd.Timestamp(now)
    if pd.isna(now_ts):
        acc.update(cause="invalid",
                   reason="now is NaT — retraining")
        return acc
    # trained_through is a CLOSE stamp: the next bar's open
    # equals it and is genuinely new — count >=, not >.
    # But only bars that exist and are H1-spaced count
    # (round8): 600 one-minute bars are ten hours, not
    # 500 new H1 bars, and future-dated bars have not
    # accrued at all.  Thin chronologically to H1 spacing.
    cap = now_ts
    if idx.tz is not None and cap.tzinfo is None:
        cap = cap.tz_localize("UTC")
    elif idx.tz is None and cap.tzinfo is not None:
        cap = cap.tz_localize(None)
    cap = cap + pd.Timedelta(days=1)
    new_bars = 0
    last_counted = None
    for stamp in sorted(idx):
        if stamp < through or stamp > cap:
            continue
        if last_counted is not None and stamp - last_counted \
                < pd.Timedelta(minutes=55):
            continue
        last_counted = stamp
        new_bars += 1
    if (now_ts.tzinfo is None) != (trained_at.tzinfo is None):
        # Engine convention is UTC; align, never crash /status.
        if now_ts.tzinfo is None:
            now_ts = now_ts.tz_localize("UTC")
        else:
            trained_at = trained_at.tz_localize("UTC")
    age_days = (now_ts - trained_at).total_seconds() / 86400.0
    if age_days < 0:
        acc.update(cause="invalid",
                   reason="artifact trained_at is in the future "
                          "— retraining")
        return acc
    acc.update(new_bars=new_bars, age_days=round(age_days, 1),
               trained_through=str(artifact["trained_through"]))
    # ── calibration evidence (reported always; verdict below) ──
    cal = acc["calibration"]
    if book is not None:
        for key, entry in (artifact.get("horizons") or {}).items():
            h = int(key)
            cals = (entry or {}).get("dir_calibrators") \
                if type(entry) is dict else {}
            cals = cals if type(cals) is dict else {}
            if any(cals.get(name) is None for name in CLASSES):
                continue
            try:
                _ok, info = book.graduated(h)
            except Exception:  # noqa: BLE001,S112 — junk book absent
                continue
            if type(info) is not dict:
                continue
            n = _exact_count(info.get("n")) or 0
            ece = _exact_unit(info.get("ece"))
            outside = (n >= GRAD_MIN_N and ece is not None
                       and ece > GRAD_MAX_ECE)
            cal["horizons"][h] = {"n": n, "ece": ece,
                                  "outside_gate": outside}
            if outside:
                cal["due"] = True
        if cal["due"]:
            worst = max(
                (h for h, v in cal["horizons"].items()
                 if v["outside_gate"]),
                key=lambda h: cal["horizons"][h]["ece"])
            w = cal["horizons"][worst]
            cal["reason"] = (
                f"live book horizon {worst}: n={w['n']} "
                f"ECE {w['ece']} > {GRAD_MAX_ECE}")
    if new_bars >= RETRAIN_NEW_BARS:
        acc.update(due=True, cause="new_bars",
                   reason=f"{new_bars} new H1 bars since {through}")
    elif age_days >= RETRAIN_MAX_AGE_DAYS:
        acc.update(due=True, cause="age",
                   reason=f"artifact is {age_days:.0f} days old")
    elif cal["due"] and age_days >= CALIBRATION_MIN_AGE_DAYS:
        cal["cause"] = "calibration"
        acc.update(due=True, cause="calibration",
                   reason=(f"{cal['reason']} — artifact stale "
                           f"({age_days:.1f} days old)"))
    elif cal["due"]:
        acc.update(due=False, cause=None,
                   reason=(f"artifact current ({new_bars} new H1 "
                           f"bars, {age_days:.1f} days old; "
                           f"calibration drift noted: "
                           f"{cal['reason']})"))
    else:
        acc.update(due=False, cause=None,
                   reason=(f"artifact current ({new_bars} new H1 "
                           f"bars, {age_days:.1f} days old)"))
    return acc


def needs_retrain(artifact: dict | None, h1_index,
                  now: datetime.datetime,
                  book: "ProbabilityBook | None" = None
                  ) -> tuple[bool, str]:
    """The F2 retrain trigger: no (valid) artifact, enough new
    H1 bars since the training cutoff, an old artifact — or,
    when the live book is passed, a horizon the artifact states
    for whose live ECE has drifted outside the graduation gate
    (see retrain_accrual)."""
    acc = retrain_accrual(artifact, h1_index, now, book=book)
    return bool(acc["due"]), str(acc["reason"])


# ── the LIVE probability book ───────────────────────────────────


def direction_class(ret_pct: float | None,
                    deadband_pct: float | None) -> str | None:
    """The realized direction class of a resolved forecast:
    endpoint return against the deadband the forecast itself
    stated (F1 convention).  None when the return is unknown —
    an unmeasurable resolution is never bucketed."""
    ret = _f(ret_pct)
    if ret is None or ret <= -100.0:
        return None  # price cannot fall through zero
    if deadband_pct is None:
        db = 0.0
    else:
        db_v = _f(deadband_pct)
        if db_v is None or not 0.0 <= db_v <= 10.0:
            # Unknown/negative/absurd deadband (round8): a
            # forged 1e9% deadband makes every realized
            # class neutral and a neutral-heavy statement
            # "calibrates" into graduation.  The producer's
            # deadband is 0.15x return stdev, well under
            # 10% (validation's cap) — beyond it the
            # resolution is unmeasurable, never neutral.
            return None
        db = db_v
    if ret > db:
        return "up"
    if ret < -db:
        return "dn"
    return "neutral"


class ProbabilityBook:
    """Live calibration of STATED probabilities, by source.

    Every journaled forecast whose outlook stated probabilities
    (the F1 empirical frequencies, the trained estimator's
    rendered probabilities, or the trained estimator's SHADOW
    probabilities) is registered by the runner and folded here
    when it resolves: for each direction class, the stated
    probability is binned by decile against the realized class.
    Sources are kept apart — an empirical track record can never
    graduate the trained estimator; graduation reads the
    "trained" source only.

    Plain-dict backed (JSON-serializable) so the runner persists
    it inside the calibration state verbatim, like the rank
    book."""

    def __init__(self, data: dict | None = None) -> None:
        # Persisted book is untrusted: keep only consistent
        # slots. A slot whose stated n disagrees with its cells
        # (forged n=60 over one statement's 3 cells) must not
        # graduate — n is RECOMPUTED from the cells, and cells
        # with hits/sum outside their count are dropped.
        data = _deep15(data)
        clean: dict[str, Any] = {"horizons": {}}
        # Round12: dissent in an extra wrapper beside the
        # book, or a generator/set "seen" whose provenance
        # would be dropped and resolutions resurrected,
        # voids the book.  Honest extras survive (ignored).
        if type(data) is dict and (
                any(_dissent12({k: v})
                    for k, v in data.items()
                    if k not in ("horizons", "seen"))
                or ("seen" in data
                    and type(data.get("seen")) is not list)):
            self.data = clean
            return
        horizons = data.get("horizons") if type(data) is dict \
            else None
        if type(horizons) is dict:
            for h, sources in horizons.items():
                if not (type(h) is str and h.isdigit()
                        and str(int(h)) == h
                        and int(h) in HORIZONS) \
                        or type(sources) is not dict:
                    continue
                if any(_dissent12({k: v})
                       for k, v in sources.items()
                       if k not in ("trained", "empirical")):
                    continue
                clean_h: dict[str, Any] = {}
                for source, slot in sources.items():
                    if type(source) is not str \
                            or source not in ("trained", "empirical") \
                            or type(slot) is not dict \
                            or set(slot) != {"n", "cells"}:
                        continue
                    cells_in = slot.get("cells")
                    if type(cells_in) is not dict:
                        continue
                    cells: dict[str, Any] = {}
                    for key, cell in cells_in.items():
                        if type(cell) is not dict \
                                or set(cell) != {"n", "hits", "sum"}:
                            continue
                        if type(key) is not str:
                            continue
                        parts = key.split("|")
                        # Canonical cell id only (intel6c): a
                        # respelled "up|03" is a second claim on
                        # bin 3, not a distinct cell.
                        if len(parts) != 2 or parts[0] not in CLASSES \
                                or not parts[1].isdigit() \
                                or str(int(parts[1])) != parts[1] \
                                or not 0 <= int(parts[1]) < PROB_BINS:
                            continue
                        n_c = _exact_count(cell.get("n"))
                        hits = _exact_count(cell.get("hits"))
                        total = _f(cell.get("sum"))
                        # Bin consistency: the cell's stated
                        # average must lie inside its own decile
                        # bin (sum is rounded to 4dp on fold, so
                        # a hair of slack) — a forged cell with
                        # avg 0.99 in bin 0 manufactured ECE.
                        bin_lo = int(parts[1]) / PROB_BINS
                        bin_hi = (int(parts[1]) + 1) / PROB_BINS
                        if n_c is None or hits is None \
                                or total is None or hits > n_c \
                                or not 0.0 <= total <= n_c \
                                or abs(total * 10000
                                       - round(total * 10000)) > 1e-6 \
                                or (n_c and not bin_lo - 0.001
                                    <= total / n_c
                                    <= bin_hi + 0.001):
                            continue
                        if n_c:
                            cells[str(key)] = {
                                "n": n_c, "hits": hits,
                                "sum": round(total, 4)}
                    # Statements = cell_n / 3 classes each; a
                    # partial statement never folded (see add),
                    # so inconsistent residue drops whole.
                    cell_n = sum(c["n"] for c in cells.values())
                    # Every statement folds exactly one cell per
                    # class and exactly one hit total: per-class
                    # counts must be equal and hits must sum to
                    # the statement count. Single-class forged
                    # cells (180 up cells claiming n=60) or
                    # all-hit cells graduate nobody.
                    per_class = {
                        cls: sum(c["n"] for k, c in cells.items()
                                 if k.split("|")[0] == cls)
                        for cls in CLASSES}
                    hits_total = sum(c["hits"]
                                     for c in cells.values())
                    # Statements sum to one: the pooled stated
                    # total must be ~one per statement (add()
                    # admits only 4dp-rounding slack).  Cells
                    # stating 0.4333 per class at ECE 0.10 sum
                    # to 1.3 per statement — not probabilities,
                    # and they graduated before this check.
                    stated_total = sum(c["sum"]
                                       for c in cells.values())
                    n_stmt = cell_n // len(CLASSES)
                    consistent = (
                        cell_n
                        and len(set(per_class.values())) == 1
                        and hits_total == n_stmt
                        and abs(stated_total - n_stmt)
                        <= 0.002 * n_stmt + 0.01)
                    if consistent and cell_n % len(CLASSES) == 0:
                        clean_h[source] = {
                            "n": cell_n // len(CLASSES),
                            "cells": cells}
                if clean_h:
                    clean["horizons"][h] = clean_h
        # Resolution provenance (round8, ring residual):
        # the instants already folded, as
        # "instant_ns|horizon|source" strings.  Distinct
        # dict copies of one resolution re-folded under
        # respelled stamps counted separately toward
        # graduation; the seen set makes one resolution
        # one statement, across persistence.  Only exact
        # producer-shaped entries survive a reload.
        seen_in = data.get("seen") if type(data) is dict \
            else None
        if type(seen_in) is list:
            seen = []
            for item in seen_in:
                if type(item) is str and re.fullmatch(
                        r"-?\d+\|(12|24|72|168|360)"
                        r"\|(trained|empirical)", item) \
                        and item not in seen:
                    seen.append(item)
            if seen:
                # Never truncated (round10): evicting the
                # oldest provenance resurrects that
                # resolution for a second fold.
                clean["seen"] = seen
        self.data = clean

    @staticmethod
    def _provenance_key(provenance, horizon, source):
        """Canonical resolution identity or None: the bar
        instant (respelled stamps of one instant are one
        resolution), horizon and source.  A junk/future
        stamp is no provenance — fail-closed."""
        if type(provenance) is not str \
                or not 0 < len(provenance) <= 64:
            return None
        try:
            stamp = pd.Timestamp(provenance)
        except Exception:  # noqa: BLE001 — junk stamp
            return None
        if pd.isna(stamp):
            return None
        aware = stamp if stamp.tzinfo is not None \
            else stamp.tz_localize("UTC")
        now = pd.Timestamp(
            datetime.datetime.now(datetime.timezone.utc))
        if aware < pd.Timestamp("2000-01-01", tz="UTC") \
                or aware > now + pd.Timedelta(days=1):
            return None
        return f"{int(aware.value)}|{horizon}|{source}"

    @_pinned16
    def add(self, horizon: int, source: str, probs: dict,
            realized: str | None, *,
            provenance: str | None = None) -> bool:
        """Fold one resolved stated forecast. Returns False
        (folds nothing) when the source or outcome is unusable —
        a statement without a measurable outcome is not data.
        All three class probabilities must be real probabilities
        in [0, 1]: a partial statement (only "up" stated) or a
        clamped 5.0 used to fold and count toward graduation."""
        probs = _deep15(probs)
        h = horizon if type(horizon) is int else None
        if h is None or h not in HORIZONS \
                or type(source) is not str \
                or source not in ("trained", "empirical") \
                or type(realized) is not str \
                or realized not in CLASSES \
                or type(probs) is not dict \
                or set(probs) != set(CLASSES):
            # Extra/respelled probability keys are a second
            # statement beside the folded one (round9).
            return False
        vals = {cls: _exact_unit(probs.get(cls)) for cls in CLASSES}
        if any(v is None for v in vals.values()):
            return False
        # A probability statement sums to one; rendered values
        # are rounded to 4dp, so only rounding slack (~0.0002)
        # is honest — 0.44/0.44/0.10 (sum 0.98) is not a
        # statement and must not count toward graduation.
        if abs(sum(float(v) for v in vals.values()) - 1.0) > 0.002:
            return False
        # Provenance, when stated, must be a real bar stamp
        # and a resolution not already folded: distinct
        # copies of one resolution count once (round8).
        # Callers that state no provenance keep the legacy
        # fold — the runner wiring is the residual seam.
        prov_key = None
        if provenance is not None:
            prov_key = self._provenance_key(
                provenance, h, source)
            if prov_key is None:
                return False
        self.data = ProbabilityBook(self.data).data
        if prov_key is not None:
            # The resolution window must have elapsed and
            # the bar must be H1-spaced from every folded
            # resolution of this horizon/source (round9):
            # dense copies and future-window outcomes
            # graduated the book on one resolution.
            _instant_ns = int(prov_key.split("|")[0])
            _now_ns = int(pd.Timestamp(
                datetime.datetime.now(
                    datetime.timezone.utc)).value)
            # One hour of clock skew (round10), not a day:
            # a window that has not elapsed has not resolved.
            if _instant_ns + h * 3600 * 1_000_000_000 \
                    > _now_ns + 3600 * 1_000_000_000:
                return False
            if prov_key not in self.data.get("seen", []) \
                    and len(self.data.get("seen", [])) >= 4000:
                # Cap refusal (round10): evicting provenance
                # to make room re-admits the evicted
                # resolution; a full book folds no new
                # provenanced statement instead.
                return False
            for _seen in self.data.get("seen", []):
                _parts = _seen.split("|")
                if len(_parts) == 3 \
                        and _parts[1] == str(h) \
                        and _parts[2] == source and abs(
                            int(_parts[0]) - _instant_ns) \
                        < 55 * 60 * 1_000_000_000:
                    return False
            if prov_key in self.data.get("seen", []):
                return False
        slot = self.data["horizons"].setdefault(
            str(h), {}).setdefault(
                source, {"n": 0, "cells": {}})
        for cls in CLASSES:
            p = float(vals[cls])
            b = min(PROB_BINS - 1, int(p * PROB_BINS))
            cell = slot["cells"].setdefault(
                f"{cls}|{b}", {"n": 0, "hits": 0, "sum": 0.0})
            cell["n"] += 1
            cell["sum"] = round(cell["sum"] + p, 4)
            cell["hits"] += 1 if realized == cls else 0
        slot["n"] += 1
        if prov_key is not None:
            seen = self.data.setdefault("seen", [])
            seen.append(prov_key)
        return True

    def _source_view(self, slot: dict) -> dict:
        # Recomputed from cells AND consistency-checked (per-
        # class counts equal, exactly one hit per statement,
        # stated total ~one per statement, each cell's average
        # inside its bin): data mutated post-construction gets
        # the same verdict as forged persisted data.
        cells = slot.get("cells") if type(slot) is dict else {}
        cells = cells or {}
        per_class = {cls: 0 for cls in CLASSES}
        total_n = hits_total = 0
        stated_total = err = 0.0
        sound = type(cells) is dict and bool(cells)
        for key, cell in (cells.items() if sound else []):
            if type(key) is not str:
                sound = False
                break
            parts = key.split("|")
            if len(parts) != 2 or parts[0] not in CLASSES \
                    or not parts[1].isdigit() \
                    or str(int(parts[1])) != parts[1] \
                    or not 0 <= int(parts[1]) < PROB_BINS \
                    or type(cell) is not dict:
                sound = False
                break
            n = _exact_count(cell.get("n"))
            hits = _exact_count(cell.get("hits"))
            total = _f(cell.get("sum"))
            bin_lo = int(parts[1]) / PROB_BINS
            bin_hi = (int(parts[1]) + 1) / PROB_BINS
            if not n or hits is None or total is None \
                    or hits > n or not 0.0 <= total <= n \
                    or not bin_lo - 0.001 <= total / n \
                    <= bin_hi + 0.001:
                sound = False
                break
            per_class[parts[0]] += n
            total_n += n
            hits_total += hits
            stated_total += total
            err += abs(total / n - hits / n) * n
        n_stmt = total_n // len(CLASSES) \
            if total_n and total_n % len(CLASSES) == 0 else 0
        if not sound or not n_stmt \
                or len(set(per_class.values())) != 1 \
                or hits_total != n_stmt \
                or abs(stated_total - n_stmt) \
                > 0.002 * n_stmt + 0.01:
            return {"n": 0, "ece": None, "cell_n": 0}
        return {
            "n": n_stmt,
            "ece": round(err / total_n, 4),
            "cell_n": total_n,
        }

    @_pinned16
    def view(self) -> dict[str, Any]:
        self.data = ProbabilityBook(self.data).data
        horizons: dict[str, Any] = {}
        for h, sources in (self.data.get("horizons") or {}).items():
            if type(sources) is not dict:
                continue
            horizons[str(h)] = {
                source: self._source_view(slot)
                for source, slot in sources.items()
                if type(slot) is dict}
        return {"horizons": horizons}

    @_pinned16
    def graduated(self, horizon: int) -> tuple[bool, dict]:
        """The graduation gate for one horizon, trained source
        only: enough live resolutions AND a live calibration
        error at or under the bound. Returns (ok, {n, ece,
        gates}) — the numbers travel with the verdict so the
        record can say WHY a horizon did or did not switch."""
        h = horizon if type(horizon) is int else None
        view = self.view()["horizons"].get(str(h)) or {} \
            if h is not None else {}
        trained = view.get("trained") or {}
        n = int(trained.get("n") or 0)
        ece = trained.get("ece")
        ok = n >= GRAD_MIN_N and ece is not None \
            and ece <= GRAD_MAX_ECE
        return ok, {"n": n, "ece": ece,
                    "min_n": GRAD_MIN_N, "max_ece": GRAD_MAX_ECE}


@_pinned16
def stated_probabilities(outlook: dict | None) -> dict:
    """The stated probabilities a journaled outlook carries, per
    horizon, for registration into the probability book:
    ``{str(h): {"source", "up", "dn", "neutral",
    "deadband_pct"}}``.  The trained source wins when present
    (rendered after graduation, else the shadow block — shadow
    statements are exactly what the book learns from); the
    empirical source is F1's calibrated band frequencies.  A
    horizon that stated nothing registers nothing."""
    out: dict[str, Any] = {}
    seen_h: set[int] = set()
    outlook = _deep15(outlook)
    if type(outlook) is not dict:
        return out
    # Round12: dissent in an extra top-level wrapper
    # (meta/execution/detail beside the horizons) or a
    # non-horizon wrapper inside horizons is a second
    # statement beside every registered probability.
    _top_known = {
        "horizons", "method", "created", "data_cutoff",
        "model_version", "feature_set", "interval_coverage",
        "point_estimator", "expiry", "trained", "version",
        "trained_through", "trained_at", "symbol", "close",
        "bar_time"}
    if any(_dissent12({k: v}) for k, v in outlook.items()
           if not (type(k) is str and k in _top_known)):
        return out
    if _dissent12(outlook.get("trained"), producer=True):
        return out
    horizons = outlook.get("horizons")
    if type(horizons) is dict and any(
            _dissent12({k: v}) for k, v in horizons.items()
            if not ((type(k) is int and k in HORIZONS)
                    or (type(k) is str and k in {
                        str(h) for h in HORIZONS}))):
        return out
    def _respelled(block, known):
        # A respelled sibling of a known field ("up " beside
        # up, "STATE" beside state, encoded/leet/homoglyph
        # spellings round9) is a second statement the
        # registrar never read: ambiguous.
        if type(block) is not dict:
            return False
        return any(_respelled_key(k, known) for k in block) \
            or _synonym_extra(block, known)

    _prob_keys = {"state", "n", "up", "dn", "neutral",
                  "large_up", "large_dn", "deadband_pct",
                  "basis", "reason", "oof_n", "trained_at",
                  "train_window"}
    for key, ho in (horizons if type(horizons) is dict
                    else {}).items():
        if type(ho) is not dict:
            continue
        _ho_known = {
            "method", "direction", "point_price",
            "deadband_pct", "interval", "probabilities",
            "barriers", "fav_excursion_usd",
            "adv_excursion_usd", "disagreement",
            "trained_shadow", "expected_move_usd",
            "expected_move_pct", "scenario",
            "invalidation", "unavailable_reason", "n",
            "trained_at", "train_window", "trained",
            "graduation", "battery"}
        if _respelled(ho, _ho_known):
            continue
        # Round12: extra wrappers / plain-English dissent
        # beside the exact probabilities register nothing;
        # producer trained/graduation/battery wrappers may
        # agree, never dissent.  Honest extras survive.
        if any(_dissent12({k: v}) for k, v in ho.items()
               if not (type(k) is str and k in _ho_known)) \
                or any(_dissent12(ho.get(k), producer=True)
                       for k in ("trained", "graduation",
                                 "battery")):
            continue
        probs = ho.get("probabilities")
        probs = probs if type(probs) is dict else {}
        shadow = ho.get("trained_shadow")
        if _respelled(probs, _prob_keys) \
                or _respelled(shadow, _prob_keys):
            continue
        if any(_dissent12({k: v})
               for block in (probs, shadow)
               if type(block) is dict
               for k, v in block.items()
               if not (type(k) is str and k in _prob_keys)):
            continue
        entry = None
        if type(ho.get("method")) is str \
                and ho.get("method") == TRAINED_METHOD \
                and type(probs.get("state")) is str \
                and probs.get("state") == "calibrated":
            entry = {"source": "trained",
                     "up": probs.get("up"), "dn": probs.get("dn"),
                     "neutral": probs.get("neutral"),
                     "deadband_pct": ho.get("deadband_pct")}
        elif type(shadow) is dict and (
                "state" not in shadow
                or shadow.get("state") == "shadow"):
            entry = {"source": "trained",
                     "up": shadow.get("up"),
                     "dn": shadow.get("dn"),
                     "neutral": shadow.get("neutral"),
                     "deadband_pct": shadow.get("deadband_pct")}
        elif type(probs.get("state")) is str \
                and probs.get("state") == "calibrated":
            entry = {"source": "empirical",
                     "up": probs.get("up"), "dn": probs.get("dn"),
                     "neutral": probs.get("neutral"),
                     "deadband_pct": ho.get("deadband_pct")}
        horizon = key if type(key) is int else (
            int(key) if type(key) is str and key.isdigit()
            and str(int(key)) == key else None)
        deadband = _f(entry.get("deadband_pct")) \
            if entry is not None else None
        if horizon in HORIZONS and horizon in seen_h:
            # Two claims on one horizon (24 and "24") are
            # ambiguous evidence: register neither (intel7c).
            out.pop(str(horizon), None)
            continue
        if horizon in HORIZONS:
            seen_h.add(horizon)
        _stated_n = probs.get("n") if entry is not None \
            and entry.get("source") == "trained" \
            and type(probs.get("state")) is str \
            and probs.get("state") == "calibrated" else None
        if _stated_n is not None and (
                _exact_count(_stated_n) is None
                or _exact_count(_stated_n) < 20):
            entry = None
        if entry is not None and horizon in HORIZONS \
                and deadband is not None \
                and 0.0 <= deadband <= 10.0 \
                and all(_exact_unit(entry[c]) is not None
                        for c in CLASSES) \
                and abs(sum(float(entry[c]) for c in CLASSES)
                        - 1.0) <= 0.002:
            out.setdefault(str(horizon), entry)
    return out


@_pinned16
def render_prob_book_lines(book_view: dict,
                           states: dict) -> list[str]:
    """The /status probability-book section: per horizon, the
    trained estimator's standing (graduated / shadow / no
    artifact) with its live n and calibration error, and the
    empirical source's standing beside it.  Numbers first, the
    gates stated once."""
    horizons = (book_view or {}).get("horizons") \
        if type(book_view) is dict else {}
    horizons = horizons if type(horizons) is dict else {}
    states = states if type(states) is dict else {}
    # Round12: dissent beside the book view downgrades every
    # graduated claim in the render; honest extras survive.
    _dissent = type(book_view) is dict and any(
        _dissent12({k: v}) for k, v in book_view.items()
        if k != "horizons")
    keys = sorted(
        {k for k in set(horizons) | {str(h) for h in states}
         if str(k).isdigit() and int(k) in HORIZONS},
        key=lambda k: int(k))
    lines = ["  probability book (F2 — stated vs realized):"]
    any_line = False
    from .outlook import tag_for

    for key in keys:
        state = states.get(int(key), states.get(key, ""))
        entry = horizons.get(key)
        entry = entry if type(entry) is dict else {}
        trained = entry.get("trained")
        trained = trained if type(trained) is dict else {}
        empirical = entry.get("empirical")
        empirical = empirical if type(empirical) is dict else {}
        parts = []
        # "no artifact" with an empty book says nothing — the
        # section exists only when there is something to report.
        # State is a closed vocabulary (intel6c): an arbitrary
        # string (token/injection) never renders verbatim.
        if type(state) is not str or not (
                state in ("graduated", "shadow", "no artifact")
                or state == "shadow — held by battery "
                "(outside_band, firm)"):
            state = "unknown" if state else ""
        if _dissent and state == "graduated":
            state = "unknown"
        if state and (state != "no artifact"
                      or trained.get("n") or empirical.get("n")):
            parts.append(state)
        for label, slot in (("trained", trained),
                            ("empirical", empirical)):
            n_v = _exact_count(slot.get("n"))
            if n_v:
                ece_v = _exact_unit(slot.get("ece"))
                parts.append(
                    f"{label} n={n_v} · ECE "
                    f"{ece_v if ece_v is not None else '—'}")
        if not parts:
            continue
        lines.append(f"    {tag_for(int(key))}: "
                     + " · ".join(parts))
        any_line = True
    if not any_line:
        return []
    lines.append(
        f"    graduation gate: trained n≥{GRAD_MIN_N} and "
        f"ECE≤{GRAD_MAX_ECE} on live resolutions")
    return lines


# ── prediction ──────────────────────────────────────────────────


def _open_no_follow13(path):
    """Descriptor-pinned open (round13): every ancestor
    component opens O_NOFOLLOW from its parent descriptor,
    so an ancestor swapped for a symlink between check and
    load cannot redirect the read."""
    import os as _os
    parts = path.absolute().parts
    fd = _os.open(parts[0], _os.O_RDONLY
                  | getattr(_os, "O_DIRECTORY", 0))
    try:
        for part in parts[1:-1]:
            nxt = _os.open(
                part,
                _os.O_RDONLY | getattr(_os, "O_NOFOLLOW", 0)
                | getattr(_os, "O_DIRECTORY", 0)
                | getattr(_os, "O_NONBLOCK", 0),
                dir_fd=fd)
            _os.close(fd)
            fd = nxt
        leaf = _os.open(
            parts[-1],
            _os.O_RDONLY | getattr(_os, "O_NOFOLLOW", 0)
            | getattr(_os, "O_NONBLOCK", 0),
            dir_fd=fd)
        _os.close(fd)
        return leaf
    except BaseException:
        _os.close(fd)
        raise


class TrainedOutlook:
    """Runner-side F2 service: loads the trained artifact
    (mtime-cached, like the ensemble bundle) and answers
    per-horizon estimates for the outlook.  A missing or invalid
    artifact answers nothing — F1 stands, and the status surface
    says why."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path) if type(path) is str or (
            isinstance(path, Path)
            and type(path).__module__ == "pathlib") \
            else Path("__no_trained_artifact__")
        self._artifact: dict | None = None
        self._mtime: tuple | None = None
        self._note = "not loaded"

    def artifact(self) -> tuple[dict | None, str]:
        # A symlinked/hardlinked checkpoint (or one under a
        # symlinked directory) is a traversal to a pickle
        # somebody else planted (intel6c/7c): open the file
        # itself O_NOFOLLOW and load from that descriptor,
        # so a path swapped between check and load (TOCTOU)
        # cannot redirect the unpickle. Cache key is the
        # opened file's identity, not mtime alone: a
        # same-mtime replacement is a different artifact.
        try:
            fd = _open_no_follow13(self.path)
        except OSError as exc:
            import errno as _errno
            self._artifact, self._mtime = None, None
            self._note = (
                "trained artifact is a link — refused"
                if exc.errno in (_errno.ELOOP,
                                 _errno.ENOTDIR)
                else "no trained artifact")
            return None, self._note
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
                self._artifact, self._mtime = None, None
                self._note = ("trained artifact is a link "
                              "— refused")
                return None, self._note
            key = (st.st_ino, st.st_size, st.st_mtime_ns)
            if self._artifact is not None \
                    and self._mtime == key:
                return self._artifact, "artifact cached"
            try:
                import joblib
            except ImportError:
                self._artifact, self._mtime = None, None
                self._note = ("trained artifact exists but "
                              "joblib is not installed on this "
                              "host — trained outlook "
                              "unavailable")
                return None, self._note
            try:
                with os.fdopen(os.dup(fd), "rb") as fh:
                    artifact = joblib.load(fh)
            except Exception as exc:  # noqa: BLE001
                self._artifact, self._mtime = None, None
                self._note = ("artifact unloadable: "
                              f"{type(exc).__name__}")
                return None, self._note
        finally:
            os.close(fd)
        valid, reason = _validate_artifact(artifact)
        if not valid:
            self._artifact, self._mtime = None, None
            self._note = f"artifact invalid: {reason}"
            return None, self._note
        self._artifact, self._mtime = artifact, key
        self._note = "artifact loaded"
        return artifact, self._note

    def _calibrated_probs(self, entry: dict, row: np.ndarray):
        """(probs | None, shadow | None, large) for one horizon:
        the isotonic-mapped, renormalized direction probabilities
        plus the barrier (large-move) probabilities.  probs is
        None when no isotonic fit exists — no honest probability
        can be stated, in render OR in shadow."""
        # Snapshot helpers before any model callback
        # (round12): predict_proba rebinding _apply_isotonic /
        # model_ok / proba_ok forged calibrated probabilities.
        _model_ok, _class_labels = model_ok, class_labels
        _proba_ok, _apply = proba_ok, _apply_isotonic
        _unit12 = _exact_unit
        model = entry.get("dir_model") if type(entry) is dict \
            else None
        if not _model_ok(model):
            return None, None, {}
        try:
            raw = np.asarray(model.predict_proba(row))
            # Stored labels normalized: artifacts fitted on
            # float labels carry classes_ [0., 1., 2.] and
            # answer without a retrain; int(cls)/index hooks
            # on the raw list are never run.
            classes = _class_labels(
                getattr(model, "classes_", []))
        except Exception:  # noqa: BLE001 — junk model absent
            return None, None, {}
        if classes is None or raw.dtype.kind not in "fiu" \
                or raw.shape[0] != 1 \
                or not _proba_ok(raw.astype(float), classes,
                                expected_classes=(0, 1, 2)):
            # Bool/string proba coerced under dtype=float; rows
            # not summing to 1 are not a distribution.
            return None, None, {}
        proba = raw.astype(float)[0]
        raw_probs = {CLASSES[cls]: float(proba[j])
                     for j, cls in enumerate(classes)}
        calibrators = entry.get("dir_calibrators")
        calibrators = calibrators if type(calibrators) is dict \
            else {}
        if any(calibrators.get(name) is None for name in CLASSES):
            return None, None, {}
        mapped = {name: _apply(calibrators[name],
                                        raw_probs[name])
                  for name in CLASSES}
        if any(_unit12(mapped[name]) is None for name in CLASSES):
            return None, None, {}
        total = sum(mapped.values())
        if total < 0.5:
            # Epsilon calibration mass renormalized into a
            # confident statement (round9).
            return None, None, {}
        probs = {name: round(mapped[name] / total, 4)
                 for name in CLASSES}
        large: dict[str, float | None] = {}
        for side in ("up", "dn"):
            cal = entry.get(f"{side}_calibrator")
            bm = entry.get(f"{side}_model")
            if cal is None or not _model_ok(bm):
                large[side] = None
                continue
            try:
                bp_raw = np.asarray(bm.predict_proba(row))
                bclasses = _class_labels(
                    getattr(bm, "classes_", []))
            except Exception:  # noqa: BLE001
                large[side] = None
                continue
            if bclasses is None \
                    or bp_raw.dtype.kind not in "fiu" \
                    or bp_raw.shape[0] != 1 or not _proba_ok(
                        bp_raw.astype(float), bclasses):
                large[side] = None
                continue
            raw_b = float(bp_raw.astype(float)[0][
                bclasses.index(1)])
            mapped_b = _apply(cal, raw_b)
            large[side] = round(mapped_b, 4) \
                if _unit12(mapped_b) is not None else None
        shadow = {
            "state": "shadow",
            "up": probs["up"], "dn": probs["dn"],
            "neutral": probs["neutral"],
            "large_up": large["up"], "large_dn": large["dn"],
            "deadband_pct": entry.get("deadband_pct"),
            "trained_at": None, "train_window": None,
        }
        return probs, shadow, large

    @_pinned16
    def predict(self, frames: dict, *, close: float | None,
                atr: float | None,
                book: ProbabilityBook | None = None,
                X_row: pd.DataFrame | None = None
                ) -> dict[int, dict]:
        """Per-horizon trained estimates for one scored bar:
        ``{h: {"fields": {...}, "shadow": {...} | None,
        "meta": {...}}}``.  ``fields`` mirrors the F1 horizon
        block's estimation keys exactly (the outlook substitutes
        them whole when the horizon has graduated — never a
        field-level blend).  Empty when no artifact can answer.

        ``X_row`` reuses an already-built last MTF row; omitted,
        the row comes from the fingerprint cache in mtf (a second
        scoring of the same frames costs ~10ms, not another
        ~300ms frame build — D7)."""
        _validate12 = _validate_artifact
        _count12, _f12, _r12 = _exact_count, _f, _r
        _spec12 = spec_for
        artifact, _note = self.artifact()
        close_v = _f12(close)
        if artifact is None or close_v is None \
                or not 100.0 <= close_v <= 20000.0:
            return {}
        # Cached artifact mutated after load (round9) is
        # revalidated before it states anything.
        if not _validate12(artifact)[0]:
            return {}
        close = close_v
        atr = _f12(atr)
        if atr is not None and not 1e-4 <= atr <= 1e6:
            atr = None
        try:
            row = X_row if X_row is not None \
                else last_mtf_row(frames)
        except Exception:  # noqa: BLE001
            return {}
        if type(row) is not pd.DataFrame or len(row) != 1 \
                or row.columns.duplicated().any() \
                or not set(artifact["features"]) <= set(row.columns) \
                or any(row[c].dtype.kind not in "fiu"
                       for c in artifact["features"]):
            # A stale/multi-row/bool-string row scored its first
            # row under the current close; missing features
            # reindexed to NaN and scored anyway.
            return {}
        if isinstance(row.index, pd.DatetimeIndex) and len(row):
            _stamp = row.index[0]
            if pd.isna(_stamp):
                return {}
            _aware = _stamp if _stamp.tzinfo is not None \
                else _stamp.tz_localize("UTC")
            if _aware > pd.Timestamp.now(tz="UTC") \
                    + pd.Timedelta(days=1) or _aware < \
                    pd.Timestamp("2000-01-01", tz="UTC"):
                return {}
        row = row.reindex(
            columns=list(artifact["features"])).to_numpy(dtype=float)
        if not np.isfinite(row).all():
            return {}
        try:
            book_view = book.view()["horizons"] \
                if book is not None else {}
        except Exception:  # noqa: BLE001 — junk book absent
            book_view = {}
        window = {"start": artifact.get("train_start"),
                  "through": artifact.get("trained_through"),
                  "rows": artifact.get("train_rows")}
        out: dict[int, dict] = {}
        horizons = artifact.get("horizons")
        horizons = horizons if type(horizons) is dict else {}
        for key in sorted(horizons, key=lambda k: int(k)):
            h = int(key)
            entry = horizons[key] \
                if key in horizons else horizons.get(h)
            if type(entry) is not dict:
                continue
            # Snapshot before model callbacks (round10): a
            # model flipping artifact/entry fields mid-score
            # stated secret provenance / a new deadband
            # under the validated artifact's name.
            _snap = (
                artifact.get("trained_at"),
                artifact.get("trained_through"),
                artifact.get("train_start"),
                artifact.get("train_rows"),
                entry.get("deadband_pct"),
                entry.get("oof_n"), entry.get("n_train"),
                copy.deepcopy(entry.get("calibration")))
            got = self._calibrated_probs(entry, row)
            if _snap != (
                    artifact.get("trained_at"),
                    artifact.get("trained_through"),
                    artifact.get("train_start"),
                    artifact.get("train_rows"),
                    entry.get("deadband_pct"),
                    entry.get("oof_n"),
                    entry.get("n_train"),
                    entry.get("calibration")) \
                    or not _validate12(artifact)[0]:
                continue
            if got[0] is None:
                probs, shadow, large = None, None, {}
            else:
                probs, shadow, large = got
            if shadow is not None:
                shadow["trained_at"] = artifact.get("trained_at")
                shadow["train_window"] = window
            if probs is not None:
                tview = (book_view.get(str(h)) or {}).get(
                    "trained") or {}
                live_n = _count12(tview.get("n")) or 0
                basis = (
                    f"trained estimator {ARTIFACT_VERSION}, "
                    f"isotonic-calibrated on "
                    f"{_count12(entry.get('oof_n')) or 0} out-of-fold "
                    f"rows; live book n={live_n}")
                ece_v = _exact_unit(tview.get("ece"))
                if ece_v is not None:
                    basis += f", ECE {ece_v}"
                # Stated n is the calibration evidence behind
                # the probabilities (out-of-fold rows the
                # isotonic fit saw), not the live book count —
                # live_n=0 with no book view made _probs_ok
                # reject every graduated substitution.
                probs_field: dict[str, Any] = {
                    "state": "calibrated",
                    "n": (_count12(entry.get("oof_n")) or 0) or live_n,
                    "up": probs["up"], "dn": probs["dn"],
                    "neutral": probs["neutral"],
                    "large_up": large.get("up"),
                    "large_dn": large.get("dn"),
                    "basis": basis}
            else:
                cal = entry.get("calibration") or {}
                reason = cal.get("reason") or (
                    "trained estimator has no out-of-fold "
                    "calibration fit")
                probs_field = {
                    "state": "uncalibrated",
                    "reason": reason,
                    "oof_n": cal.get("oof_n"),
                }
            try:
                quantiles = entry["quantiles"]
                exc_models = entry["exc_models"]
                if type(quantiles) is not dict \
                        or type(exc_models) is not dict:
                    continue
                # Exact stored scalars only: float() on a lying
                # float subclass reads its claim (intel6c).
                qs_raw = [_f12(quantiles[a].predict(row)[0])
                          for a in (_Q_LO, 0.5, _Q_HI)]
                exc_raw = {side: _f12(
                    exc_models[side].predict(row)[0])
                    for side in ("up", "dn")}
            except Exception:  # noqa: BLE001, S112 — horizon absent
                continue
            if _snap != (
                    artifact.get("trained_at"),
                    artifact.get("trained_through"),
                    artifact.get("train_start"),
                    artifact.get("train_rows"),
                    entry.get("deadband_pct"),
                    entry.get("oof_n"),
                    entry.get("n_train"),
                    entry.get("calibration")):
                continue
            if any(q is None for q in qs_raw) or any(
                    v is None for v in exc_raw.values()):
                continue
            if not all(math.isfinite(q) for q in qs_raw) \
                    or not all(math.isfinite(v)
                               for v in exc_raw.values()):
                continue
            if not qs_raw[0] <= qs_raw[1] <= qs_raw[2] \
                    or any(abs(q) > 1000.0 for q in qs_raw):
                # Crossed/absurd quantiles are a model
                # contradiction, never sorted into shape
                # (round9) — but the horizon is STATED
                # unavailable, never silently absent: a
                # calibrated horizon vanishing here took its
                # shadow (and any graduation path) with it,
                # and an uncalibrated one broke the F2 rule
                # that it names itself with its reason.
                # Estimation fields stay None with the reason
                # named (the F1 unavailable shape), so the
                # fields can never substitute whole; the
                # shadow probabilities still ride and resolve.
                deadband_v = _f12(entry.get("deadband_pct"))
                out[h] = {
                    "fields": {
                        "direction": None,
                        "point_price": None,
                        "interval": None,
                        "expected_move_usd": None,
                        "expected_move_pct": None,
                        "fav_excursion_usd": None,
                        "adv_excursion_usd": None,
                        "probabilities": probs_field,
                        "method": TRAINED_METHOD,
                        "n": _count12(
                            entry.get("n_train")) or 0,
                        "deadband_pct": (
                            _r12(deadband_v, 3)
                            if deadband_v is not None
                            and deadband_v >= 0 else None),
                        "barriers": None, "scenario": None,
                        "invalidation": None,
                        "unavailable_reason": (
                            "trained quantile models crossed "
                            f"(q{int(_Q_LO * 100)} "
                            f"{qs_raw[0]:.3f} / median "
                            f"{qs_raw[1]:.3f} / "
                            f"q{int(_Q_HI * 100)} "
                            f"{qs_raw[2]:.3f} pct): point and "
                            "interval withheld, never sorted "
                            "into shape"),
                        "trained_at": artifact.get(
                            "trained_at"),
                        "train_window": window,
                    },
                    "shadow": shadow,
                    "meta": {"version": ARTIFACT_VERSION,
                             "trained_at": artifact.get(
                                 "trained_at"),
                             "trained_through": artifact.get(
                                 "trained_through"),
                             "train_window": window}}
                continue
            q_lo, med, q_hi = qs_raw
            if q_lo <= -100.0 or med <= -100.0:
                continue  # interval/point at or below zero price
            deadband = _f12(entry.get("deadband_pct"))
            if deadband is None or deadband < 0:
                continue
            if med > deadband:
                direction = "UP"
            elif med < -deadband:
                direction = "DOWN"
            else:
                direction = "NEUTRAL"
            # Canonical side vocabulary is up/dn (barriers.side,
            # validation) — "down" made _trained_fields_ok
            # reject every DOWN graduated substitution.
            eff_dir = {"UP": "up", "DOWN": "dn"}.get(direction,
                                                     "up")
            exc = {side: max(0.0, exc_raw[side])
                   for side in ("up", "dn")}
            fav_src = exc["up"] if eff_dir == "up" else exc["dn"]
            adv_src = exc["dn"] if eff_dir == "up" else exc["up"]
            point = close * (1.0 + med / 100.0)
            if not np.isfinite(point) or point <= 0 or not all(
                    np.isfinite(v / 100.0 * close)
                    for v in (fav_src, adv_src)) \
                    or not np.isfinite(
                        close * (1.0 + q_lo / 100.0)) \
                    or not np.isfinite(
                        close * (1.0 + q_hi / 100.0)) \
                    or exc["up"] > 1000.0 or exc["dn"] > 1000.0:
                continue
            fields: dict[str, Any] = {
                "direction": direction,
                "point_price": _r12(point, 1),
                "interval": {
                    "low": _r12(close * (1.0 + q_lo / 100.0), 1),
                    "high": _r12(close * (1.0 + q_hi / 100.0), 1),
                    "coverage": INTERVAL_COVERAGE},
                "expected_move_usd": _r12(point - close, 1),
                "expected_move_pct": _r12(med, 2),
                "fav_excursion_usd": _r12(fav_src / 100.0 * close, 1),
                "adv_excursion_usd": _r12(adv_src / 100.0 * close, 1),
                "method": TRAINED_METHOD,
                "n": _count12(entry.get("n_train")) or 0,
                "deadband_pct": _r12(deadband, 3),
                "barriers": None, "scenario": None,
                "invalidation": None,
                "unavailable_reason": None,
                "trained_at": artifact.get("trained_at"),
                "train_window": window,
                "probabilities": probs_field,
            }
            if atr is not None and atr > 0:
                try:
                    spec = _spec12(h)
                except KeyError:
                    spec = None
                if spec is not None:
                    d = 1.0 if eff_dir == "up" else -1.0
                    fav_price = close + d * spec.fav_mult * atr
                    adv_price = close - d * spec.adv_mult * atr
                    if not (np.isfinite(fav_price)
                            and np.isfinite(adv_price)
                            and fav_price > 0 and adv_price > 0):
                        out[h] = {
                            "fields": fields, "shadow": shadow,
                            "meta": {"version": ARTIFACT_VERSION,
                                     "trained_at": artifact.get(
                                         "trained_at"),
                                     "trained_through": artifact.get(
                                         "trained_through"),
                                     "train_window": window}}
                        continue
                    fields["barriers"] = {
                        "fav": _r12(fav_price, 1),
                        "adv": _r12(adv_price, 1), "side": eff_dir,
                        "fav_mult": spec.fav_mult,
                        "adv_mult": spec.adv_mult}
                    fields["invalidation"] = _r12(adv_price, 1)
                    fields["scenario"] = (
                        f"{spec.tag} barrier race: favourable "
                        f"{fav_price:,.1f} ({spec.fav_mult:g}x ATR) "
                        f"reached before adverse {adv_price:,.1f} "
                        f"({spec.adv_mult:g}x ATR) within {h} "
                        f"H1 bars")
            out[h] = {
                "fields": fields, "shadow": shadow,
                "meta": {"version": ARTIFACT_VERSION,
                         "trained_at": artifact.get("trained_at"),
                         "trained_through":
                             artifact.get("trained_through"),
                         "train_window": window}}
        return out
