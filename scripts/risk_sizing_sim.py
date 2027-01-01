"""Predeclared sizing-policy simulation (risk lane 2026-12-12).

Declared BEFORE measuring. R-stream: block-bootstrap (block=20,
preserves loss clustering) of an empirical R population built
from the real export: every M15 bar, direction = sign of
close vs EMA200, stop = 1.0x Wilder ATR14, target 1.5R,
stop-first intrabar, $0.24 spread charged in R. This is a
sizing-policy testbed, not a strategy claim.

Variants (fraction of equity risked per trade, max 3 concurrent
slots approximated by sequential compounding with 3-trade overlap
batches):
  flat_0.5, flat_1, flat_2 (cap), quarter_kelly_live (current:
  floor .005 cap .02 cold .01, all-history), quarter_kelly_recency
  (last 100), half_kelly_cap2, kelly_zero_excluded (breakeven
  excluded from payoff), dd_throttle (quarter-Kelly, fraction
  halved when equity < 92.5% of peak), streak_throttle (halved
  after 3 consecutive losses).
Metrics: median terminal equity (start 1000, 500 trades),
P(ruin: equity<50% start), P(daily-style 15% peak DD breach),
median max DD. 500 paths, seed fixed.
"""
import argparse
import csv
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.live.sizing import kelly_fraction

EXP = Path.home()/"workspace/gs-mt5-export-20261211/mt5-M15-20251201-20261211.csv"


# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def r_stream(path=None):
    """Empirical R population from the export CSV, strict:
    junk/non-finite/non-positive bars, missing columns, a
    non-monotonic time column or a too-short export are a
    refusal (ValueError), never a silently thinned population
    the sizing verdict then pretends was the market."""
    path = Path(path) if path is not None else EXP
    _abs = path if path.is_absolute() else Path.cwd() / path
    if str(path).strip() in ("-", "--") or path.is_symlink() \
            or any(a.is_symlink() for a in _abs.parents) \
            or not path.is_file():
        raise ValueError("export CSV not found")  # size9c: path may be secret-shaped, never echoed
    with open(path, newline="", encoding="utf-8-sig") as fh:
        # DictReader silently skips blank rows: a thinned
        # population dressed as the export (scripts9c).
        if any(not line.strip() for line in fh):
            raise ValueError("export CSV has a blank row")
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        fields = reader.fieldnames or []
        if len(fields) != len(set(fields)):
            # DictReader last-wins: a duplicated close column
            # silently replaced the first claim (scripts8a).
            raise ValueError("export CSV duplicate columns")
        # Respelled twin of a required column (size9c): a
        # second contradictory read of close/open/... beside
        # the exact column is ambiguous, never an extra.
        import unicodedata as _ud
        def _fold_col(name):
            folded = _ud.normalize("NFKD", str(name))
            folded = "".join(
                ch for ch in folded
                if _ud.category(ch) not in ("Cf", "Mn", "Me"))
            return "".join(
                ch for ch in folded.casefold()
                if ch.isalnum())
        _folded = [_fold_col(f) for f in fields]
        if len(_folded) != len(set(_folded)):
            raise ValueError(
                "export CSV respelled twin columns")
        missing = [c for c in ("time", "open", "high", "low",
                               "close")
                   if c not in fields]
        if missing:
            raise ValueError(
                f"export CSV missing columns {missing}")
        rows = list(reader)
    if len(rows) > 2_000_000:
        raise ValueError(f"export CSV implausibly large: "
                         f"{len(rows)} rows")
    if len(rows) < 241:
        raise ValueError(
            f"export CSV has {len(rows)} bars; the EMA200 "
            "warmup + 40-bar horizon needs at least 241")
    bars = []
    prev_time = None
    prev_close = None
    import re as _re

    for i, r in enumerate(rows):
        # Extra fields (restkey), blank rows and respelled
        # floats (1_00 / unicode digits) silently thinned or
        # re-priced the population (scripts9c).
        if None in r or any(
                r.get(k) is None or not str(r[k]).strip()
                for k in ("time", "open", "high", "low",
                          "close")):
            raise ValueError(
                f"export row {i + 2} is blank/extra-field")
        if any(not _re.fullmatch(
                r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)"
                r"([eE][+-]?[0-9]{1,3})?", r[k])
               for k in ("open", "high", "low", "close")):
            raise ValueError(
                f"export row {i + 2} is not a plain "
                "ASCII number")
        o, h, low, c = (float(r["open"]), float(r["high"]),
                        float(r["low"]), float(r["close"]))
        if not all(_fin(v) is not None and 0.01 <= v <= 1e6
                   for v in (o, h, low, c)) or h < low \
                or o > h or o < low or c > h or c < low \
                or (prev_close is not None and not (
                    0.1 <= c / prev_close <= 10.0)):
            raise ValueError(
                f"export row {i + 2} is not a real bar")
        stamp = r.get("time")
        # Instants, not spellings: mixed-offset stamps sort
        # lexicographically while running backwards in time,
        # and a missing/future stamp is not a bar time (8a).
        from datetime import datetime, timedelta, timezone
        if not isinstance(stamp, str) or not stamp.isascii() \
                or ":" not in stamp:
            # Date-only / respelled-digit stamps are not bar
            # times (size9c).
            raise ValueError(
                f"export row {i + 2} time is not a bar stamp")
        try:
            instant = datetime.fromisoformat(
                str(stamp).strip().replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(
                f"export row {i + 2} time is not ISO") from None
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=timezone.utc)
        if instant > datetime.now(timezone.utc) \
                + timedelta(days=1):
            raise ValueError(
                f"export row {i + 2} is future-stamped")
        if prev_time is not None and instant <= prev_time:
            raise ValueError(
                f"export time not strictly increasing at "
                f"row {i + 2} — "
                "a shuffled export is lookahead")
        prev_time = instant
        prev_close = c
        bars.append((o, h, low, c))
    closes = [b[3] for b in bars]
    ema = closes[0]
    emas = []
    for c in closes:
        ema = c * 2 / 201 + ema * (1 - 2 / 201)
        emas.append(ema)
    trs = []
    for i, (_o, h, low, _c) in enumerate(bars):
        pc = closes[i - 1] if i else closes[0]
        trs.append(max(h - low, abs(h - pc), abs(low - pc)))
    atr = sum(trs[:14]) / 14
    atrs = [atr] * 14
    for tr in trs[14:]:
        atr = (atr * 13 + tr) / 14
        atrs.append(atr)
    out = []
    for i in range(200, len(bars) - 40):
        d = 1 if closes[i] > emas[i] else -1
        stop = atrs[i]
        entry = closes[i]
        if _fin(stop) is None or stop <= 0.24:
            # Stop at/below the $0.24 spread: spread alone is
            # >=1R, a degenerate geometry, not a sizing sample.
            continue
        spread_r = 0.24 / stop
        res = None
        for j in range(i + 1, min(i + 41, len(bars))):
            h, low = bars[j][1], bars[j][2]
            adverse = (entry - low) if d > 0 else (h - entry)
            favour = (h - entry) if d > 0 else (entry - low)
            if adverse >= stop:
                res = -1.0
                break
            if favour >= 1.5 * stop:
                res = 1.5
                break
        if res is None:
            res = d * (closes[min(i + 40, len(bars) - 1)]
                       - entry) / stop
            res = max(-1.0, min(1.5, res))
        out.append(res - spread_r)
    return out


from math import isfinite as _isfinite


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf/lying subclasses are dropped and counted,
    never coerced into expectancy or PF; None (invalid/timeout
    simulate) is censored, counted, never silently vanished
    from the denominator story.  |R|>1e6 is corrupt.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        v = _fin(r)
        if v is None or abs(v) > 1e6:
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite float or None; exact plain/numpy numbers only — a
    float subclass lies through __float__ (stored -5 claims
    +999) and can flip between check and use (scripts7c)."""
    if type(x).__name__ in ("Decimal", "Fraction") \
            and type(x).__module__ in ("decimal", "fractions"):
        # Honest dress binds (size9c): Decimal losses dropped
        # as junk read an all-loss book as cold start.
        try:
            v = float(x)
        except (TypeError, ValueError, OverflowError):
            return None
        return v if _isfinite(v) else None
    if type(x).__module__ not in ("builtins", "numpy") \
            or type(x).__name__ not in (
                "int", "float", "int64", "int32",
                "float64", "float32"):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    return (type(d).__module__ in ("builtins", "numpy") and type(d).__name__ in ("int", "int64", "int32")) and int(d) in (1, -1)


def _idx_ok(i, n):
    return ((type(i).__module__ in ("builtins", "numpy") and type(i).__name__ in ("int", "int64", "int32"))
            and 0 <= int(i) < n)

def kelly_fast(hist,mult=0.25):
    if type(hist) not in (list, tuple):
        # A string history iterated characters, all dropped,
        # and read as a cold-start book (scripts9c).
        raise ValueError(f"kelly history is not a list: "
                         f"{type(hist).__name__}")
    if len(hist)>200_000: return 0.01
    hist,_nf,_cen=_finite_rs(hist)
    if _nf or _cen:
        # Unreadable rows never vanish (size9c): 20 wins beside
        # 100 NaN losses minted the cap from a censored book.
        return 0.005
    n=len(hist)
    if n<20: return 0.01
    if _fin(mult) is None or not float(mult)>0: return 0.005
    mult=min(float(mult),1.0)
    # Decided trades only, like live kelly_fraction (size9c):
    # breakevens counted as zero-size losses diluted the
    # average loss and padded one win to the cap.
    wins=[r for r in hist if r>0]; losses=[-r for r in hist if r<0]
    decided=len(wins)+len(losses)
    if decided==0: return 0.005
    if decided<20: return 0.01
    if not wins: return 0.005
    if not losses: full=len(wins)/decided
    elif _fin(sum(wins)) is None or _fin(sum(losses)) is None:
        return 0.005
    else:
        b=(sum(wins)/len(wins))/(sum(losses)/len(losses))
        p=len(wins)/decided; full=p-(1-p)/b
    if _fin(full) is None: return 0.005
    return min(max(mult*full,0.005),0.02)

def frac(variant,hist,equity,peak,streak):
    if type(variant) is not str:
        raise TypeError(f"unknown sizing variant {variant!r}")
    if variant.startswith("flat_"):
        import re as _re
        if not _re.fullmatch(
                r"flat_(0|[1-9]\d*)(\.\d+)?", variant):
            raise ValueError(
                f"unknown sizing variant {variant!r}")
        v=float(variant[5:])
        if _fin(v) is None or not 0<v<=2:
            raise ValueError(f"flat fraction out of range {variant!r}")
        return v/100
    if variant=="quarter_kelly_recency": return kelly_fast(hist[-100:])
    if variant=="half_kelly_cap2": return kelly_fast(hist,0.5)
    if variant not in ("quarter_kelly_live","kelly_zero_excluded",
                       "dd_throttle","streak_throttle"):
        raise ValueError(f"unknown sizing variant {variant!r}")
    f=kelly_fast(hist)
    if variant=="dd_throttle" and (_fin(equity) is None
            or _fin(peak) is None or not float(peak)>0
            or float(equity)<0.925*float(peak)):
        f*=0.5
    if variant=="streak_throttle":
        _streak=_fin(streak)
        if _streak is None or _streak!=int(_streak) \
                or _streak<0 or isinstance(streak,bool):
            raise ValueError(f"bad streak {streak!r}")
        if _streak>=3: f*=0.5
    return f


def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(t in ("-h", "--help") for t in toks
           if type(t) is str):
        return None
    seen = set()
    for tok in toks:
        if type(tok) is not str:
            return "non-text"
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return name
            seen.add(name)
    return None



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


def main(argv=None):
    if argv is not None and type(argv) not in (list, tuple):
        print('argv is not a list — refusing', file=sys.stderr)
        return 2
    if _duplicate_flag(argv, ('--export',)):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap = _Parser(
        description="Predeclared sizing-policy simulation.",
        allow_abbrev=False)
    ap.add_argument("--export", default=None,
                    help="MT5 M15 export CSV "
                         f"(default: {EXP})")
    try:
        args = ap.parse_args(_argv_guard(ap, argv))
    except SystemExit as exc:
        # rc contract (size9c): respelled/missing flags and
        # --help are return codes, never an escaping exit.
        return exc.code if type(exc.code) is int else 2
    print(_reg_basis.basis_line("risk_sizing_sim.py", charged=(0.24,), label="population_only_sizing_sims_unstamped"))
    if args.export is not None and args.export.strip() in ("", "-"):
        print("--export must not be blank")
        return 2
    try:
        stream = r_stream(args.export)
    except (ValueError, OSError) as exc:
        print(f"cannot build R population: {exc}")
        return 2
    wins = [r for r in stream if r > 0]
    losses = [r for r in stream if r <= 0]
    if len(stream) < 320 or not wins or not losses:
        # The block bootstrap + 300-trade Kelly equivalence
        # sample need a real population; a one-sided or thin
        # stream is inconclusive, never a sizing verdict.
        print(f"INCONCLUSIVE: R population n={len(stream)} "
              f"wins={len(wins)} losses={len(losses)} — below "
              "the 320-sample / two-sided floor.")
        return 3
    print(f"R population n={len(stream)} win%={len(wins)/len(stream):.3f} "
          f"exp={statistics.mean(stream):+.4f}R avgW={statistics.mean(wins):.3f} "
          f"avgL={statistics.mean(losses):.3f}")
    variants=["flat_0.5","flat_1","flat_2","quarter_kelly_live",
              "quarter_kelly_recency","half_kelly_cap2",
              "dd_throttle","streak_throttle"]
    sample=[{"r_net":r} for r in stream[:300]]
    # Explicit check, never an assert (python -O strips those):
    # the fast Kelly must equal the live sizing Kelly.
    if abs(kelly_fast(stream[:300])-
           kelly_fraction(sample,cap=0.02)["fraction"])>=1e-12:
        print("FAILED: kelly_fast disagrees with the live "
              "kelly_fraction on the equivalence sample")
        return 1
    rng=random.Random(20261212)
    for v in variants:
        terms=[]; ruins=0; breaches=0; mdds=[]
        for _ in range(500):
            trades=[]
            while len(trades)<500:
                start=rng.randrange(len(stream)-20)
                trades+=stream[start:start+20]
            trades=trades[:500]
            eq=peak=1000.0; hist=[]; streak=0; mdd=0.0; breach=False
            for r in trades:
                f=frac(v,hist,eq,peak,streak)
                eq*= (1+f*r)
                hist.append(r)
                streak=streak+1 if r<0 else 0
                peak=max(peak,eq); dd=1-eq/peak; mdd=max(mdd,dd)
                if dd>=0.15: breach=True
                if eq<=0: eq=0.0; break
            terms.append(eq); mdds.append(mdd)
            ruins+= eq<500; breaches+=breach
        print(f"{v:24s} median_term={statistics.median(terms):9.1f} "
              f"P(ruin<50%)={ruins/500:.3f} P(15%DD)={breaches/500:.3f} "
              f"median_maxDD={statistics.median(mdds):.3f}")
    return 0


def positive_scenario():
    """Declared scenario (not a measurement): win 45%, avg win
    1.6R, avg loss -1.0R (exp +0.17R, in line with registered
    earner expectancy), iid draws, same variants/metrics."""
    rng=random.Random(777)
    variants=["flat_0.5","flat_1","flat_2","quarter_kelly_live",
              "quarter_kelly_recency","half_kelly_cap2",
              "dd_throttle","streak_throttle"]
    print("positive scenario win45 W1.6 L-1.0 exp+0.17R")
    for v in variants:
        terms=[];ruins=0;breaches=0;mdds=[]
        for _ in range(500):
            trades=[1.6 if rng.random()<0.45 else -1.0
                    for _ in range(500)]
            eq=peak=1000.0;hist=[];streak=0;mdd=0.0;breach=False
            for r in trades:
                f=frac(v,hist,eq,peak,streak)
                eq*=(1+f*r);hist.append(r)
                streak=streak+1 if r<0 else 0
                peak=max(peak,eq);dd=1-eq/peak;mdd=max(mdd,dd)
                breach=breach or dd>=0.15
            terms.append(eq);mdds.append(mdd)
            ruins+=eq<500;breaches+=breach
        print(f"{v:24s} median_term={statistics.median(terms):9.1f} "
              f"P(ruin<50%)={ruins/500:.3f} P(15%DD)={breaches/500:.3f} "
              f"median_maxDD={statistics.median(mdds):.3f}")

if __name__=="__main__":
    _rc = main(sys.argv[1:])
    if _rc == 0:
        positive_scenario()
    raise SystemExit(_rc)
