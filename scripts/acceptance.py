"""Clean acceptance run (audit P0) — one command, one verdict.

Runs the engine on the real 2026-09-09 cycle (the P4 proven TAKE
setup) and reports PASS/FAIL on: feed connected, bars fresh,
warmup complete, tick loop healthy, judgment recording market
context, desks + anchor present, lifecycle ledger counting,
provenance on every record.  A run that cannot prove all of it
is not a baseline — it is a claim.

Usage:
  python scripts/acceptance.py [--m1-dir DIR] [--work-dir DIR]
                               [--out FILE]
Writes the verdict JSON to --out (default: the work dir's
acceptance_verdict.json).  Exits 0 on PASS, 1 on FAIL.
"""
from __future__ import annotations

import argparse
import base64
import codecs
import html
import json
import math
import os
import re
import stat
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.execution.acceptance import run_acceptance_cycle

DEFAULT_M1_DIR = Path(
    "/home/hatch/workspace/gs-vertical-slice-verify/data")


_SECRET_VALUE_RE = re.compile(
    r"(?i)[A-Za-z0-9_-]*?(?:token|secret|password|passwd|"
    r"passphrase|pwd|api[-_]?key|access[-_]?key|"
    r"private[-_]?key|authorization|auth|credential|cookie|"
    r"session|jwt|signature|otp)[A-Za-z0-9_-]*"
    r"\s*[\"']?\s*[:=]\s*[\"']?(?:(?:Basic|Bearer)\s+)?[^\s\"',}]+"
    r"|\b(?:Bearer|Basic)\s+\S+"
    r"|\bbot\d{5,}:[A-Za-z0-9_-]{10,}"
    r"|\b\d{5,}:[A-Za-z0-9_-]{20,}"
    # URL userinfo and "password is X" carry the secret with
    # no key=value spelling at all (scripts9a).
    r"|\b[a-z][a-z0-9+.-]*://[^\s/@:]+:[^\s/@]+@"
    r"|\b(?:token|secret|password|passwd|passphrase|"
    r"api[-_ ]?key|access[-_ ]?key|private[-_ ]?key|"
    r"credential|session|cookie)\s+is\s+\S+"
    # Bare provider/JWT/email/long-token shapes carry no
    # key=value spelling at all (census9c) and reached the
    # verdict record verbatim.
    # Compound/underscore/dotted dress (census10c) carries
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
    r"|\b(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{32,}\b")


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


def _dressed_secret(text: str) -> bool:
    """Spaced/percent/entity/small-caps/reversed secret
    dress (census10c): the folded, squashed and reversed
    readings are checked whole, since no span in the
    original spelling matches the secret shape."""
    decoded = html.unescape(text)
    decoded = re.sub(
        r"%([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), decoded)
    # Encoded dress (census11c): unicode escapes,
    # zero-width/combining marks, rot13 and base64/hex
    # tokens decode to the secret a reader reconstructs.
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
        "NFKC", decoded).translate(_HOMOGLYPHS).translate(
        _SMALL_CAPS)
    squashed = re.sub(r"\s+", "", decoded)
    variants = [decoded, squashed, squashed[::-1],
                codecs.encode(decoded, "rot_13")]
    for tok in re.findall(r"[A-Za-z0-9+/=_-]{16,}", text):
        raw = tok.rstrip("=")
        if len(raw) % 4 != 1:
            try:
                variants.append(base64.b64decode(
                    raw + "=" * (-len(raw) % 4)).decode(
                    "ascii"))
            except Exception:  # noqa: BLE001, S110
                pass
        if len(tok) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", tok):
            try:
                variants.append(
                    bytes.fromhex(tok).decode("ascii"))
            except Exception:  # noqa: BLE001, S110
                pass
    return any(_SECRET_VALUE_RE.search(variant)
               for variant in variants
               if variant.isprintable())


def _redact_secret_values(text: str) -> str:
    """A secret in a VALUE leaks exactly like a secret-named
    key — redact both, under respellings too (scripts7a:
    quoted JSON keys, access_token=/api_key= prefixes,
    homoglyph/fullwidth names, Basic auth and bare bot
    tokens all leaked verbatim)."""
    if _dressed_secret(text):
        return "[redacted]"
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_HOMOGLYPHS)
    return _SECRET_VALUE_RE.sub("[redacted]", text)


def _one_line(value) -> str:
    # Stored string, never a lying subclass's claimed __str__.
    raw = str.__str__(value) if isinstance(value, str) \
        else str(value)
    text = _redact_secret_values(raw)
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"\x1b.", "", text)
    text = "".join(
        ch if ch >= " " and ch != "\x7f"
        and unicodedata.category(ch) != "Cf" else " "
        for ch in text)
    return " ".join(text.split())[:500]


#: The checks a PASS must prove (module docstring).  A verdict
#: carrying one trivial ok check and missing the rest is not a
#: baseline — it is a claim with the evidence left out.
REQUIRED_CHECKS = (
    "feed_connected", "bars_fresh", "warmup_complete",
    "tick_loop_healthy", "market_context_recorded",
    "desks_anchor_present", "lifecycle_ledger_counting",
    "provenance_complete")

_SECRET_KEY_PARTS = ("token", "secret", "password", "passwd",
                     "passphrase", "apikey", "accesskey",
                     "authorization", "auth", "credential",
                     "privatekey", "bearer", "cookie", "session",
                     "jwt", "signature", "otp", "pwd")

#: Canonical record keys — a respelled twin (fullwidth/case/
#: zero-width "Verdict") beside the real one is a second,
#: contradictory verdict for any case-insensitive reader.
_CANONICAL_KEYS = {"verdict": "verdict", "checks": "checks",
                   "runid": "run_id", "commit": "commit",
                   "dirtytree": "dirty_tree", "asof": "as_of"}


def _norm_key(key) -> str:
    stored = str.__str__(key) if isinstance(key, str) else str(key)
    text = unicodedata.normalize("NFKC", stored)
    text = text.translate(_HOMOGLYPHS).casefold()
    return "".join(ch for ch in text if ch.isalnum())


def _has_dup_keys(mapping) -> bool:
    if type(mapping) is not dict:
        return True
    seen = set()
    for key in mapping:
        norm = _norm_key(key)
        if norm in seen:
            return True
        seen.add(norm)
    return False

# Cyrillic/Greek lookalikes that respell a secret key past a
# substring check ("t\u043eken" is not "token" to `in`).
_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u04bb": "h", "\u03b1": "a", "\u03bf": "o",
    "\u03c1": "p", "\u03b5": "e", "\u0455": "s",
})


def _secret_key(key) -> bool:
    """Secret-named under any respelling: fullwidth, zero-width,
    separators, camelCase and homoglyphs all normalize away
    before the substring check (api-key / privateKey /
    \uff54\uff4f\uff4b\uff45\uff4e leaked verbatim before)."""
    stored = str.__str__(key) if isinstance(key, str) else str(key)
    text = unicodedata.normalize("NFKC", stored)
    text = text.translate(_HOMOGLYPHS).casefold()
    text = "".join(ch for ch in text if ch.isalnum())
    return any(part in text for part in _SECRET_KEY_PARTS)


def _redact(value, depth=0):
    """Secret-named fields never reach the verdict record,
    however they arrived in the cycle's verdict dict.  Exact
    container types only: a dict/list subclass can lie about
    its items between the check and the write."""
    if depth > 20:
        return "[truncated]"
    if type(value) is dict:
        out = {}
        seen = set()
        for k, v in value.items():
            norm = _norm_key(k)
            if norm in seen:
                continue  # duplicate/respelled key: first wins
            seen.add(norm)
            stored_k = str.__str__(k) if isinstance(k, str) \
                else str(k)
            if norm in _CANONICAL_KEYS \
                    and stored_k != _CANONICAL_KEYS[norm]:
                continue  # respelled canonical key: dropped
            # Split dress (census11c): {"sk-": "proj-..."}
            # joins across the pair to the whole secret.
            split = type(v) is str and (
                _SECRET_VALUE_RE.search(stored_k + v)
                or _dressed_secret(stored_k + v))
            out[stored_k] = ("[redacted]"
                             if _secret_key(k) or split
                             else _redact(v, depth + 1))
        return out
    if type(value) in (list, tuple):
        return [_redact(v, depth + 1) for v in value]
    if type(value) is str:
        return _redact_secret_values(value)
    return value


def _strict_jsonable(value, depth=0):
    """Non-finite floats become named strings — the record is
    strict JSON (allow_nan=False), never an Infinity literal."""
    if type(value) is float and not math.isfinite(value):
        return "inf" if value > 0 else "-inf" if value < 0 else "nan"
    if type(value) is int and abs(value) > 10 ** 18:
        # A 5000-digit int crashed json.dumps on the digit cap
        # and the FAIL record was never written.
        return "[huge-int]"
    if depth > 20:
        return "[truncated]"
    if type(value) is dict:
        return {str(k): _strict_jsonable(v, depth + 1)
                for k, v in value.items()}
    if type(value) in (list, tuple):
        return [_strict_jsonable(v, depth + 1) for v in value]
    if type(value) in (str, int, float, bool) or value is None:
        return value
    return "[truncated]"


def _derive_verdict(verdict) -> tuple[str, dict]:
    """PASS is derived, never trusted: the claimed verdict must
    say PASS *and* checks must be a non-empty dict whose every
    ``ok`` is exactly True (the string "false" is not ok)."""
    if type(verdict) is not dict or _has_dup_keys(verdict):
        return "FAIL", {}
    checks = verdict.get("checks")
    if type(checks) is not dict or not checks \
            or _has_dup_keys(checks):
        return "FAIL", checks if type(checks) is dict else {}
    # Exact types: a lying str/dict subclass forged PASS over
    # checks whose real ok was False.  A bare PASS — no run,
    # no commit, no instant, dirty as the string "false" — is
    # a claim, not a baseline.
    def _named(v):
        return type(v) is str and bool(v.strip()) \
            and not _SECRET_VALUE_RE.search(v)

    # A future-dated or unparseable as_of is a run that
    # never happened (census10c).
    def _real_as_of(v):
        if not _named(v):
            return False
        text = v.strip()
        if not re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
                r"([T ][0-9]{2}:[0-9]{2}(:[0-9]{2})?"
                r"(\.[0-9]+)?(Z|[+-][0-9]{2}:?[0-9]{2})?)?",
                text):
            # An unparseable stamp is not provenance
            # (census10c): "not-a-date" derived PASS.
            return False
        try:
            from datetime import datetime, timedelta, timezone
            stamp = datetime.fromisoformat(
                text.replace("Z", "+00:00"))
        except ValueError:
            return False
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        # Ancient dress (census11c): a 2000 stamp is not
        # provenance for this system's acceptance run.
        return datetime(2020, 1, 1, tzinfo=timezone.utc) \
            <= stamp <= datetime.now(timezone.utc) \
            + timedelta(days=1)

    provenance = (
        _named(verdict.get("run_id"))
        and _named(verdict.get("commit"))
        and verdict["commit"].strip().casefold() != "unknown"
        and type(verdict.get("dirty_tree")) is bool
        and _real_as_of(verdict.get("as_of")))
    # Restore identity (census11c): exactly the required
    # checks, each exactly {ok, detail}; an extra check or
    # a secret-bearing extra field is a second identity.
    # Synonym/nested verdict keys (commit_sha, a nested
    # verdict) beside the canonical ones likewise.
    synonym_keys = {"commitsha", "sha", "gitcommit",
                    "runid2", "verdict2", "nested"}
    identity_ok = (
        set(checks) == set(REQUIRED_CHECKS)
        and not any(_norm_key(k) in synonym_keys
                    or (type(v) is dict
                        and "verdict" in v)
                    for k, v in verdict.items()
                    if k not in ("checks", "runner"))
        and all(type(c) is dict
                and set(c) <= {"ok", "detail"}
                for c in checks.values()))
    all_ok = identity_ok and all(
        type(c) is dict and not _has_dup_keys(c)
        and c.get("ok") is True
        and type(c.get("detail")) is str
        and bool(c["detail"].strip())
        for c in checks.values())
    claimed = verdict.get("verdict")
    return ("PASS" if type(claimed) is str
            and claimed == "PASS" and all_ok and provenance
            else "FAIL"), checks


def _write_record_atomic(out: Path, record: dict) -> None:
    """Atomic strict-JSON write, never through a symlink
    (target or any ancestor)."""
    absolute = out if out.is_absolute() else Path.cwd() / out
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"refusing to write through symlinked ancestor "
                f"{ancestor}")
    if out.is_symlink() or out.is_dir():
        raise ValueError(f"refusing to write through symlink: {out}")
    try:
        mode = os.lstat(out).st_mode
    except FileNotFoundError:
        mode = None
    if mode is not None and not stat.S_ISREG(mode):
        raise ValueError(f"refusing to replace non-regular {out}")
    text = json.dumps(_strict_jsonable(record), indent=2,
                      allow_nan=False, default=str)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.is_symlink():
        raise ValueError(f"refusing to write through symlink: {out}")
    fd, tmp = tempfile.mkstemp(dir=out.parent,
                               prefix=out.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if out.is_symlink():
            raise ValueError(
                f"refusing to write through symlink: {out}")
        os.replace(tmp, out)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _path_arg(value: str) -> Path:
    if value.strip() in ("", "-"):
        raise argparse.ArgumentTypeError(
            "path must not be blank (blank once meant the cwd)")
    return Path(value)



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in duplicate-only parse_args (hostile17)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) not in (list, tuple):
        # Exact snapshot (hostile29): dict/generator/set
        # dispatched as tokens, generator consumed.
        parser.error("argv must be a token list")
    else:
        tokens = list(argv)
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
    # Abbreviated (--ou) and duplicated options are refused:
    # argv identity is exact, last-wins is not a verdict input.
    argv = _argv_guard(_Parser(allow_abbrev=False), argv)
    seen_options = set()
    for token in argv:
        if type(token) is str and token.startswith("--"):
            name = token.split("=", 1)[0]
            if name in seen_options:
                print(f"duplicate option refused: {_one_line(name)}")
                raise SystemExit(2)
            seen_options.add(name)
    parser = _Parser(
        allow_abbrev=False,
        description="GoldenSwing clean acceptance run (audit P0).")
    parser.add_argument("--m1-dir", type=_path_arg,
                        default=DEFAULT_M1_DIR,
                        help="real Dukascopy M1 data dir")
    parser.add_argument("--work-dir", type=_path_arg, default=None,
                        help="work dir for the acceptance journal "
                             "(default: a fresh temp dir)")
    parser.add_argument("--out", type=_path_arg, default=None,
                        help="verdict JSON path (default: "
                             "<work-dir>/acceptance_verdict.json)")
    args = parser.parse_args(_argv_guard(parser, argv))
    tree = Path(__file__).resolve().parent.parent
    if args.work_dir is not None and (
            args.work_dir.is_symlink()
            or any(a.is_symlink() for a in
                   (args.work_dir if args.work_dir.is_absolute()
                    else Path.cwd() / args.work_dir).parents)
            or (args.work_dir.exists()
                and not args.work_dir.is_dir())):
        # The cycle writes its journal into the work dir; a
        # symlinked/file work dir writes through the link or
        # crashes — refuse before anything runs.
        print(f"work dir refused (symlink or not a directory): "
              f"{_one_line(args.work_dir)}")
        return 2
    _m1_abs = (args.m1_dir if args.m1_dir.is_absolute()
               else Path.cwd() / args.m1_dir)
    if args.m1_dir.is_symlink() or any(
            a.is_symlink() for a in _m1_abs.parents):
        # A symlinked M1 dir reads whatever it points at as
        # the acceptance evidence (scripts9a).
        print(f"m1 dir refused (symlink): "
              f"{_one_line(args.m1_dir)}")
        return 2
    if args.m1_dir.exists() and not args.m1_dir.is_dir():
        print(f"m1 dir is not a directory: {_one_line(args.m1_dir)}")
        return 2
    if "--m1-dir" in seen_options and not args.m1_dir.is_dir():
        print(f"m1 dir is not a directory: {_one_line(args.m1_dir)}")
        return 2
    work_dir = args.work_dir or Path(
        tempfile.mkdtemp(prefix="gs-acceptance-"))
    out = args.out or (work_dir / "acceptance_verdict.json")
    try:
        _out_resolved = out.resolve()
        _m1_resolved = args.m1_dir.resolve()
        _inside_m1 = (_out_resolved == _m1_resolved
                      or _m1_resolved in _out_resolved.parents)
    except OSError:
        _inside_m1 = False
    if _inside_m1:
        # The verdict overwriting an M1 evidence file destroys
        # the input the cycle measured (scripts9a).
        print("--out is inside the M1 data dir; refusing")
        return 2
    # The verdict must never overwrite the cycle's own evidence
    # (journal / risk state / KILL in the work dir), by spelling
    # or by hardlink alias.
    for evidence in ("mt5_journal.jsonl", "mt5_risk.json",
                     "mt5_KILL"):
        target = work_dir / evidence
        try:
            alias = out.resolve() == target.resolve() or (
                out.exists() and target.exists()
                and os.path.samefile(out, target))
        except OSError:
            alias = False
        if alias:
            print(f"--out aliases the cycle's {evidence}; "
                  "refusing to overwrite evidence")
            return 2
    out_absolute = out if out.is_absolute() else Path.cwd() / out
    out_bad = (
        out.is_symlink() or out.is_dir()
        or any(a.is_symlink() for a in out_absolute.parents)
        or (out.parent.exists() and not out.parent.is_dir()))
    if not out_bad:
        try:
            out_mode = os.lstat(out).st_mode
        except FileNotFoundError:
            out_mode = None
        except OSError:
            out_mode = -1
        out_bad = out_mode is not None and (
            out_mode == -1 or not stat.S_ISREG(out_mode))
    if out_bad:
        print(f"acceptance record not written: refusing "
              f"symlink/non-regular out {_one_line(out)}")
        print(f"ACCEPTANCE: FAIL — record: {_one_line(out)}")
        return 1
    try:
        verdict = run_acceptance_cycle(
            data_dir=tree / "data", m1_dir=args.m1_dir,
            work_dir=work_dir)
    except Exception as exc:  # noqa: BLE001 - FAIL record, not a crash
        verdict = {"verdict": "FAIL", "checks": {},
                   "error": _one_line(exc)}
    derived, checks = _derive_verdict(verdict)
    if type(verdict) is dict:
        record = _redact({k: v for k, v in verdict.items()
                          if k != "runner"})
    else:
        record = {"claimed_verdict": _one_line(verdict)}
    record["verdict"] = derived
    try:
        _write_record_atomic(out, record)
    except (ValueError, OSError) as exc:
        print(f"acceptance record not written: {_one_line(exc)}")
        print(f"ACCEPTANCE: FAIL — record: {_one_line(out)}")
        return 1
    shown = verdict if type(verdict) is dict else {}
    dirty = shown.get("dirty_tree")
    print(f"acceptance run {_one_line(shown.get('as_of'))} "
          f"run {_one_line(shown.get('run_id'))} "
          f"commit {_one_line(shown.get('commit'))} "
          f"dirty_tree={dirty if isinstance(dirty, bool) else '?'}")
    if not checks:
        print("  [FAIL] no checks reported — nothing was proven")
    for name in REQUIRED_CHECKS:
        if name not in checks:
            print(f"  [FAIL] {_one_line(name)}: check missing — "
                  "a PASS must prove it")
    for name, check in checks.items():
        ok = type(check) is dict and check.get("ok") is True
        detail = check.get("detail") if type(check) is dict \
            else check
        mark = "ok " if ok else "FAIL"
        print(f"  [{mark}] {_one_line(name)}: {_one_line(detail)}")
    print(f"ACCEPTANCE: {derived} — record: {_one_line(out)}")
    return 0 if derived == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
