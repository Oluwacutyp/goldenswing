"""Strategy-breadth replay: composed marginal measurement, JSON out.

Usage: python scripts/breadth_replay.py [--out PATH]
"""
import argparse
import base64
import codecs
import html
import json
import math
import re
import sys
import unicodedata
from pathlib import Path

# Repo root, never the cwd: sys.path "." let whatever directory
# the operator stood in shadow the goldenswing package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.playbooks.market_maker import gen_triggers
from goldenswing.playbooks.strategy_breadth import (
    _htf_sma_bias,
    candle_marginal,
    chart_pattern_trades,
    ichimoku_trades,
    load,
    run_trades,
    structure_states,
)



# Row basis stamping (unstamped-replay audit).
import importlib.util as _ilu_basis
from pathlib import Path as _Path_basis
_spec_basis = _ilu_basis.spec_from_file_location(
    "_gs_spread_naming_basis",
    _Path_basis(__file__).with_name("spread_naming.py"))
_sn_basis = _ilu_basis.module_from_spec(_spec_basis)
_spec_basis.loader.exec_module(_sn_basis)


def _basis(row, source, rule, scope="population"):
    return _sn_basis.basis_named_row(
        row, source, overlap=(rule, scope),
        charged=(0.24,) if source == _FLAT else ())


_FLAT = _sn_basis.FLAT_SPREAD_SOURCE

def _json_safe(obj, _seen=None, _depth=0):
    """Strict-JSON copy (scripts7a): exact stored types only —
    a lying float/dict, Decimal, huge int, cycle or int/str
    key collision (1 vs "1" mints duplicate JSON keys) becomes
    None / first-wins, never a fabricated measurement."""
    if _depth > 50:
        return None
    if type(obj) is bool or obj is None:
        return obj
    if type(obj) is str:
        # A secret-shaped string value never reaches the JSON
        # report (census9c), whatever key carried it.
        return "[redacted]" if _secret_shaped(obj) else obj
    if type(obj) is int:
        return obj if abs(obj) <= 10 ** 15 else None
    if type(obj) is float:
        return obj if math.isfinite(obj) else None
    if type(obj).__module__ == "numpy" and type(obj).__name__ in (
            "float64", "float32", "int64", "int32"):
        v = obj.item()
        return _json_safe(v, _seen, _depth + 1)
    if isinstance(obj, dict):
        # Container dress (census12c): a dict subclass
        # flattened via dict.items (stored pairs only,
        # no lying callback), never dropped to None.
        _seen = set() if _seen is None else _seen
        if id(obj) in _seen:
            return None
        _seen.add(id(obj))
        out = {}
        for k, v in dict.items(obj):
            # Split dress (census11c): {"sk-": "proj-..."}
            # joins to the secret across the pair.
            if type(k) is str and type(v) is str \
                    and _secret_shaped(k + v):
                out["[redacted]"] = "[redacted]"
                continue
            key = k if type(k) is str else (
                str(k) if type(k) is int else None)
            if key is not None and _secret_shaped(key):
                # A secret-shaped KEY leaks exactly like a
                # value (census10c): row names are JSON keys.
                # Its value is the credential (census12c):
                # redacting only the key left it verbatim.
                key = "[redacted]"
                v = "[redacted]"
            if key is None or key in out:
                continue
            if key == "fencing_token" and type(v) is not int:
                # Exact-int counter only (census12c); a
                # string fencing_token is a credential.
                out[key] = "[redacted]"
                continue
            out[key] = _json_safe(v, _seen, _depth + 1)
        _seen.discard(id(obj))
        return out
    if isinstance(obj, (list, tuple, set, frozenset)) \
            or hasattr(obj, "__next__"):
        # Generator/set dress (census12c): flatten
        # bounded, overflow fail-closed with a marker —
        # dissent in a set/generator was dropped to None.
        # Sets sort by repr: order is not evidence.
        _seen = set() if _seen is None else _seen
        if id(obj) in _seen:
            return None
        _seen.add(id(obj))
        if isinstance(obj, (set, frozenset)):
            items = sorted(obj, key=repr)
            overflow = len(items) > 10000
            items = items[:10000]
        elif hasattr(obj, "__next__") and not isinstance(
                obj, (list, tuple)):
            items, overflow = [], False
            for v in obj:
                if len(items) >= 10000:
                    overflow = True
                    break
                items.append(v)
        else:
            items = list(obj)[:10000]
            overflow = len(obj) > 10000
        out = [_json_safe(v, _seen, _depth + 1)
               for v in items]
        if overflow:
            out.append("[redacted]")
        # Split dress across neighbouring strings.
        for i in range(len(items) - 1):
            if type(items[i]) is str \
                    and type(items[i + 1]) is str \
                    and _secret_shaped(
                        items[i] + items[i + 1]):
                out[i] = out[i + 1] = "[redacted]"
        _seen.discard(id(obj))
        return out
    return None


_SECRET_SHAPE = re.compile(
    r"(?i)(pass\s*word|passwd|passcode|"
    r"(?:recovery|seed)[ _-]?phrase|\biban\b|\bcvv\b|"
    r"\botp\b|\btotp\b|api[ _-]?key|secret|token|"
    r"bearer|credential|cookie|authorization"
    # Compound/underscore/dotted dress (census10c):
    # "xsk-proj-...", "sk_proj_...", "sk.proj...." carry
    # no word boundary / hyphen for the old shape to see.
    # Dotted generic sk. glued to a word is an honest code
    # (risk.geometry, desk.conflict_lost — battery63b), not
    # a token: dotted sk. needs token start, or a provider
    # subsegment (proj/live/ant/test) when glued.
    r"|(?:sk[-_](?:proj[-_.])?|(?<![A-Za-z0-9])sk\."
    r"(?:proj[-_.])?|sk\.(?:proj|live|ant|test)[-_.]|"
    r"ghp[-_.]|gho[-_.]|"
    r"github_pat[-_.]|glpat[-_.]|npm[-_.]|pypi[-_.]|hf[-_.]|"
    r"xox[baprs][-_.])[A-Za-z0-9_-]{8,}"
    r"|AKIA[0-9A-Z]{12,}|AIza[A-Za-z0-9_-]{20,}"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}"
    r"|\b[\w.+-]+@[\w-]+\.[\w.-]+\b"
    r"|\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
    r"|(?<!\d)\d{5,}:[A-Za-z0-9_-]{20,})")

_SMALL_CAPS = str.maketrans({
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u0280": "r", "\ua731": "s",
    "\u01b1": "s", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z"})


_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0443": "y",
    "\u0445": "x", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u03b1": "a",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t"})


def _decoded_tokens(text):
    """Base64/hex token readings (census11c): an encoded
    secret decodes to the secret; only printable ASCII
    decodings are readings, never a false shape."""
    out = []
    for tok in re.findall(r"[A-Za-z0-9+/=_-]{16,}", text):
        raw = tok.rstrip("=")
        if len(raw) % 4 != 1:
            try:
                out.append(base64.b64decode(
                    raw + "=" * (-len(raw) % 4),
                    validate=False).decode("ascii"))
            except Exception:  # noqa: BLE001, S110
                pass
        if len(tok) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", tok):
            try:
                out.append(bytes.fromhex(tok).decode("ascii"))
            except Exception:  # noqa: BLE001, S110
                pass
    return [t for t in out if t.isprintable()]


def _secret_fold(text):
    """Decoded/squashed readings (census10c): entity,
    percent, small-caps and spaced dress fold to the
    secret a reader reconstructs; the reversed reading
    catches a secret written backwards.  Census11c:
    unicode-escape, zero-width/combining, homoglyph,
    rot13 and base64/hex dress fold the same way."""
    decoded = html.unescape(text)
    decoded = re.sub(
        r"%([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), decoded)
    decoded = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16)), decoded)
    decoded = re.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), decoded)
    decoded = unicodedata.normalize("NFKD", decoded)
    decoded = "".join(
        c for c in decoded
        if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
    decoded = unicodedata.normalize(
        "NFKC", decoded).translate(_SMALL_CAPS).translate(
        _HOMOGLYPHS)
    squashed = re.sub(r"\s+", "", decoded)
    return (decoded, squashed, squashed[::-1],
            codecs.encode(decoded, "rot_13"),
            *_decoded_tokens(text))


_HONEST_KEY_RE = re.compile(
    r"(?i)^(?:token_count|fencing_token|session_[a-z]+|"
    r"pin_bar|sweep_index|planned_targets|margin_[a-z]+|"
    r"currency_[a-z]+|stop_loss)(?:\s*[:=]\s*\d+)?$")


def _secret_shaped(text):
    # Honest vocabulary (census12c): token_count /
    # fencing_token / session_* counters are not
    # credentials and must not be redacted.
    if _HONEST_KEY_RE.fullmatch(text.strip()):
        return False
    if any(_SECRET_SHAPE.search(variant)
           for variant in (text,) + _secret_fold(text)):
        return True
    return any(
        len(tok) >= 32 and tok.isalnum()
        for tok in text.split())


def _safe_label(value, fallback="row"):
    """One-line label (census7c): a row name carrying newline/
    bidi/secret text cannot fake a result row or echo a
    secret into the report.  Census9c: provider/JWT/email/
    long-token shapes carry no secret keyword and rendered
    verbatim (truncated at 64 chars, still a leak)."""
    if type(value) is not str:
        return fallback
    if _secret_shaped(value):
        # Check the raw spelling too: cleaning strips
        # "#"/"=" and un-dresses an entity-encoded secret
        # past the shape check (census10c).
        return fallback
    clean = " ".join(
        "".join(c if c.isprintable() else " "
                for c in value if c not in "=#").split())
    if not clean or _secret_shaped(clean):
        return fallback
    return clean[:64]


def _row_sound(s):
    """A measured row must agree with itself (census7c):
    pf/h1/h2 finite and bounded, total == exp*n and the
    halves recompose exp within rounding — a forged or
    NaN row is n/a, never a top earner."""
    if type(s) is not dict:
        return False
    # Extra keys ride into the JSON report unexamined
    # (census9c); a measured row carries exactly its stats.
    if not set(s) <= {"n", "n1", "n2", "exp", "total",
                      "h1", "h2", "pf"}:
        return False
    n, n1, n2 = s.get("n"), s.get("n1"), s.get("n2")
    exp, total = s.get("exp"), s.get("total")
    if not (type(n) is int and type(n1) is int
            and type(n2) is int and 0 <= n1 and 0 <= n2
            and n1 + n2 == n and n <= 10 ** 7):
        return False
    def fin(v, cap):
        # Huge-int dress (census12c): isfinite(10**400)
        # raised OverflowError instead of refusing.
        return type(v) in (int, float) and abs(v) <= cap \
            and math.isfinite(v)
    if n == 0:
        # An n=0 row carrying a forged exp/total/pf is not a
        # measurement (census8c); stats([]) carries none.
        return all(s.get(k) is None
                   for k in ("exp", "total", "pf", "h1", "h2"))
    if not (fin(exp, 1e6) and fin(total, 1e9)):
        return False
    # stats() rounds exp to 3dp and total to 1dp, so the
    # honest slack is 0.0005*n + 0.05 — the old 0.01*n
    # waved a 10%-inflated total through (census10c).
    if abs(total - exp * n) > 0.0005 * n + 0.06:
        return False
    for key, half_n in (("h1", n1), ("h2", n2)):
        v = s.get(key)
        if half_n and not fin(v, 1e6):
            return False
        # An empty half carrying a number is forged dressing
        # (census9c): stats() leaves it None.
        if not half_n and v is not None:
            return False
    # Producer precision (census11c): stats() rounds
    # exp/halves 3dp, total 1dp, pf 2dp; a restored row
    # carrying more digits was not measured here.
    def _precise(v, places):
        return v is None or (type(v) in (int, float)
                             and abs(v) <= 1e12
                             and abs(v - round(v, places))
                             <= 1e-9)
    if not (_precise(exp, 3) and _precise(total, 1)
            and _precise(s.get("h1"), 3)
            and _precise(s.get("h2"), 3)
            and _precise(s.get("pf"), 2)):
        return False
    pf = s.get("pf")
    if pf is not None and not (fin(pf, 1e6) and pf >= 0):
        return False
    # Single-trade pf (census11c): a finite pf above zero
    # needs a win AND a loss; one trade cannot carry both.
    if n == 1 and pf not in (None, 0, 0.0):
        return False
    # pf agrees with the total's sign (census8c/9c): pf is
    # wins/losses, None only when there were no losses, and
    # pf == 1 exactly is a zero total, not a boundary pass.
    if total > 0.05 and pf is not None and pf <= 1:
        return False
    if total < -0.05 and (pf is None or pf >= 1):
        return False
    if pf == 0 and total >= -0.05:
        return False
    # Boundary dressing (census10c): pf<1 is a negative
    # total and pf>1 a positive one, whatever the rounded
    # total says; exp (3dp) fixes the sign past its slack.
    if exp > 0.0005 and pf is not None and pf < 1:
        return False
    if exp < -0.0005 and (pf is None or pf > 1):
        return False
    # Halves recompose exp even when one half is empty — the
    # surviving half IS the expectancy (census8c).
    recomposed = ((s["h1"] * n1 if n1 else 0)
                  + (s["h2"] * n2 if n2 else 0)) / n
    # Halves/exp round to 3dp: honest recompose slack is
    # ~0.001.  The old 0.01 let an earner exp ride on two
    # negative halves (census10c).
    return abs(recomposed - exp) <= 0.0015


_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0443": "y",
    "\u0445": "x", "\u03b1": "a", "\u03bf": "o",
    "\u03c1": "p", "\u03c4": "t"})


def _label_ident(name, label):
    # Identity from the full name, never the 64-char display
    # truncation (census9c); zero-width/combining/leet
    # respellings ("fl\\u200bag", "fla\\u0301g", "f1ag",
    # "fIag") are the same row, not independent earners.
    raw = name if type(name) is str and label != "row" \
        else label
    # Encoded/small-caps dress (census10c): "%66lag",
    # "&#102;lag" and the small-caps spelling are "flag".
    raw = html.unescape(raw)
    raw = re.sub(
        r"%([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), raw)
    decomposed = unicodedata.normalize("NFKD", raw)
    stripped = "".join(
        c for c in decomposed
        if unicodedata.category(c) not in ("Mn", "Cf"))
    ident = unicodedata.normalize(
        "NFKC", stripped).casefold().translate(
        _SMALL_CAPS).translate(
        _CONFUSABLES).translate(str.maketrans({
            "1": "l", "i": "l", "0": "o"}))
    # Compound/plural dress (census10c): "flag_pattern",
    # "flag-pattern", "flag pattern" and "flags" are the
    # same earner row as "flag", not independent earners.
    ident = re.sub(r"[^a-z0-9]+", "", ident)
    # Encoded dress (census11c): a base64 label decodes to
    # the earner name it duplicates.
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", raw.strip()) \
            and len(raw.strip().rstrip("=")) % 4 != 1:
        try:
            word = base64.b64decode(
                raw.strip().rstrip("=")
                + "=" * (-len(raw.strip().rstrip("=")) % 4)
            ).decode("ascii")
            if word.isalpha():
                ident = word.casefold()
        except Exception:  # noqa: BLE001, S110
            pass
    # Synonym dress (census11c): pattern_flag / the flag /
    # flag copy / flag_v2 / flagged / flag-patterns are
    # the flag row renamed, not independent earners.
    for prefix in ("pattern", "the"):
        if ident.startswith(prefix) \
                and len(ident) > len(prefix):
            ident = ident[len(prefix):]
            break
    if len(ident) > 3 and ident.endswith("s") \
            and not ident.endswith("ss"):
        ident = ident[:-1]
    for suffix in ("pattern", "playbook", "strategy",
                   "setup", "copy"):
        if ident.endswith(suffix) and len(ident) > len(suffix):
            ident = ident[:-len(suffix)]
            break
    # Currency-affix twins (census12c): flag_usd /
    # usd_flag / flag_xau / xauusd_flag / flagusd are
    # the flag earner renamed, not independent earners.
    for affix in ("xauusd", "usd", "xau"):
        if ident.startswith(affix) \
                and len(ident) > len(affix):
            ident = ident[len(affix):]
        if ident.endswith(affix) \
                and len(ident) > len(affix):
            ident = ident[:-len(affix)]
    ident = re.sub(r"v[0-9]+$", "", ident) or ident
    if ident.endswith("ged") and len(ident) > 4:
        ident = ident[:-3]
    # Reversed / rot13 dress is the same identity read in
    # costume; canonicalising to the least reading merges
    # the twins fail-closed (leet precedent, census9c).
    return min(ident, ident[::-1],
               codecs.encode(ident, "rot_13"))


def show(title, rows):
    print(f"\n== {_safe_label(title, 'results')}")
    seen = set()
    seen_labels = set()
    for name, s in rows:
        label = _safe_label(name)
        ident = _label_ident(name, label)
        # Truncation dress (census10c): two rows whose
        # 64-char display labels are identical read as one
        # earner twice, whatever follows the cut.
        if label != "row" and label in seen_labels:
            print(f"{label:28s} duplicate — counted once")
            continue
        seen_labels.add(label)
        if ident in seen:
            print(f"{label:28s} duplicate — counted once")
            continue
        seen.add(ident)
        if not _row_sound(s):
            print(f"{label:28s} n/a")
        elif s["n"]:
            print(f"{label:28s} n={s['n']:4d} "
                  f"exp={s['exp']:+.3f} pf={s.get('pf')} "
                  f"total={s['total']:+.1f} "
                  f"h1={s.get('h1')} (n{s['n1']}) "
                  f"h2={s.get('h2')} (n{s['n2']})")
        else:
            print(f"{label:28s} n=0")


class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0: values is [] — the const IS the flag;
        # storing [] read every boolean flag as absent.
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            f"must be an ASCII integer, got {value!r}")
    return int(value)


def _write_report(path, text) -> bool:
    """Report write that cannot write through an alias
    (scripts7a): the pre-compute symlink check left hardlink
    truncation, ancestor-symlink and swap-to-symlink during
    the long measurement open.  O_NOFOLLOW + fstat nlink on
    the OPEN fd closes all three; False = refused, victim
    untouched."""
    import os as _os
    import stat as _stat
    p = Path(path)
    try:
        absolute = p if p.is_absolute() else Path.cwd() / p
        if p.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            return False
        fd = _os.open(p, _os.O_WRONLY | _os.O_CREAT
                      | getattr(_os, "O_NOFOLLOW", 0) | getattr(_os, "O_NONBLOCK", 0), 0o644)
    except OSError:
        return False
    try:
        st = _os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return False
        _os.ftruncate(fd, 0)
        view = memoryview(text.encode())
        while view:
            view = view[_os.write(fd, view):]
        return True
    except OSError:
        return False
    finally:
        _os.close(fd)



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    --help-plus-junk exit 0, unknown/positional echo and
    non-list/non-str crash in duplicate-only parse_args
    (hostile18)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) in (str, bytes):
        parser.error("argv must be a token list")
    else:
        try:
            tokens = list(argv)
        except TypeError:
            parser.error("argv must be a token list")
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen and name not in repeat:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(argv: list[str] | None = None) -> int:
    if argv is not None and type(argv) not in (list, tuple):
        print('argv is not a list — refusing', file=sys.stderr)
        return 2
    # argv used to be ignored: --help started the replay and
    # wrote through a fixed /tmp path (symlink-followed).
    ap = _Parser(allow_abbrev=False, description=__doc__)
    ap.add_argument("--out", action=_OnceAction, type=Path,
                    default=Path("/tmp/breadth_results.json"),
                    help="JSON results path")
    args = ap.parse_args(_argv_guard(ap, argv))
    if str(args.out) == "-" or any(
            ord(c) < 32 for c in str(args.out)):
        # "--out=-" is not stdout here; it silently wrote a
        # literal "-" file and exited 0 (census8c).
        print("--out - is not a report path — refusing",
              file=sys.stderr)
        return 2
    absolute = args.out if args.out.is_absolute() \
        else Path.cwd() / args.out
    if args.out.is_symlink() or any(
            a.is_symlink() for a in absolute.parents) or (
            args.out.exists() and not args.out.is_file()):
        # Before any compute or mkdir (census7c): mkdir through
        # a symlinked ancestor creates dirs in the victim tree
        # even when the final write is refused.
        print(f"--out {_safe_label(str(args.out), 'path')} is "
              "a symlink/directory — refusing", file=sys.stderr)
        return 2
    try:
        m15, m5, h1, h4 = (load("M15"), load("M5"),
                           load("H1"), load("H4"))
    except (OSError, ValueError, KeyError) as exc:
        # Missing/corrupt input is inconclusive, never a
        # traceback dressed as a result (census8c).
        print(f"INCONCLUSIVE: input load failed: "
              f"{_safe_label(type(exc).__name__, 'error')}")
        return 3
    if len(m15) < 500:
        print(f"INCONCLUSIVE: {len(m15)} M15 bars below the "
              f"500-bar floor for a breadth reading.")
        return 3
    results = {}

    ich = ichimoku_trades(m15, h1, h4)
    results["ichimoku"] = {k: _basis(run_trades(m15, v), _FLAT, "busy_suppression_entry_plus_1_v1", "per_subset_bucket") for k, v in ich.items()}
    show("ICHIMOKU (M15 entries, H1 organ)",
         sorted(results["ichimoku"].items()))

    triggers = gen_triggers(m15)
    print(f"\nbase triggers: {len(triggers)}")
    by_fam, any_conf, same, all_trig = candle_marginal(m15, triggers)
    results["candles"] = {k: _basis(run_trades(m15, v), _FLAT, "busy_suppression_entry_plus_1_v1", "per_subset_bucket")
                          for k, v in sorted(by_fam.items())}
    results["candles"]["ANY_CONFIRM"] = _basis(run_trades(m15, any_conf), _FLAT, "busy_suppression_entry_plus_1_v1", "per_subset_bucket")
    results["candles"]["TRIGGER_ONLY_SAME_SUBSET"] = _basis(run_trades(m15, same), _FLAT, "busy_suppression_entry_plus_1_v1", "per_subset_bucket")
    results["candles"]["TRIGGER_ONLY_ALL"] = _basis(run_trades(m15, all_trig), _FLAT, "busy_suppression_entry_plus_1_v1", "per_subset_bucket")
    bias = _htf_sma_bias(m15, h1, h4)
    gated = [t for t in any_conf if bias[t[0]] == t[1]]
    gated_trig = [t for t in same if bias[t[0]] == t[1]]
    results["candles"]["ANY_CONFIRM_HTFBIAS"] = _basis(run_trades(m15, gated), _FLAT, "busy_suppression_entry_plus_1_v1", "per_subset_bucket")
    results["candles"]["TRIGGER_ONLY_HTFBIAS"] = _basis(run_trades(m15, gated_trig), _FLAT, "busy_suppression_entry_plus_1_v1", "per_subset_bucket")
    for fam, tr in sorted(by_fam.items()):
        g = [t for t in tr if bias[t[0]] == t[1]]
        results["candles"][fam + "_htfbias"] = _basis(run_trades(m15, g), _FLAT, "busy_suppression_entry_plus_1_v1", "per_subset_bucket")
    show("CANDLESTICK confirmation marginal", results["candles"].items())

    chart = chart_pattern_trades(h1, h4)
    results["chart"] = {k: _basis(run_trades(h1, v, timeout=48), _FLAT, "busy_suppression_entry_plus_1_v1", "per_subset_bucket")
                        for k, v in sorted(chart.items())}
    show("CHART PATTERNS (H1 breakout)", results["chart"].items())

    # internal/external structure census read on composed entries:
    # any-confirm trades split by state at entry
    ext, internal, align = structure_states(m15, m5, h1, h4)
    groups = {}
    for i, d, stop, _tag in any_conf:
        if ext[i] == 0 or internal[i] == 0:
            state = "no_external_or_internal"
        elif internal[i] == d and ext[i] == d:
            state = "aligned_int_ext"
        elif ext[i] == d and internal[i] == -d:
            state = "counter_internal_pullback"
        elif ext[i] == -d and internal[i] == d:
            state = "internal_choch_against_external"
        else:
            state = "against_both"
        groups.setdefault(state, []).append((i, d, stop, state))
        a = int(align[i]) * d
        groups.setdefault(f"fractal_align_{a:+d}", []).append(
            (i, d, stop, "align"))
    results["structure"] = {k: _basis(run_trades(m15, v), _FLAT, "busy_suppression_entry_plus_1_v1", "per_subset_bucket")
                            for k, v in sorted(groups.items())}
    show("INTERNAL/EXTERNAL structure read", results["structure"].items())

    # gate ablation: aligned-only vs all composed entries
    gated = [t for t in any_conf
             if internal[t[0]] == t[1] and ext[t[0]] == t[1]]
    results["structure"]["GATE_aligned_only"] = _basis(run_trades(m15, gated), _FLAT, "busy_suppression_entry_plus_1_v1", "per_subset_bucket")
    results["structure"]["GATE_none_all"] = _basis(run_trades(m15, any_conf), _FLAT, "busy_suppression_entry_plus_1_v1", "per_subset_bucket")
    show("STRUCTURE GATE ablation",
         [(k, results["structure"][k]) for k in
          ("GATE_none_all", "GATE_aligned_only")])

    measured = sum(
        row.get("n", 0) for section in results.values()
        if type(section) is dict
        for row in section.values()
        if type(row) is dict and type(row.get("n")) is int)
    if not measured:
        # An all-zero census is inconclusive, not a PASS
        # report (census7c): rc0 + JSON would be cited as a
        # measurement that never happened.
        print("INCONCLUSIVE: zero measured trades in every "
              "section — report not written")
        return 3
    try:
        args.out.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        print(f"--out {_safe_label(str(args.out), 'path')} "
              "parent not creatable — refusing",
              file=sys.stderr)
        return 2
    if not _write_report(args.out, json.dumps(
            _json_safe(results), indent=1, allow_nan=False)):
        print(f"--out {_safe_label(str(args.out), 'path')} "
              "aliased — refusing", file=sys.stderr)
        return 2
    print(f"\nJSON {_safe_label(str(args.out), 'path')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
