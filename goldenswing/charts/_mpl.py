"""Lazy matplotlib loader (perf13).

matplotlib is a render-time dependency only; importing it at module
load taxed every cold start that touched charts (alerts -> charts)
~0.8s.  First render loads it with the Agg backend pinned before
pyplot import, exactly as the old top-level imports did.
"""
from __future__ import annotations

import base64
import math
import re
import sys
import threading
import unicodedata
from decimal import Decimal
from fractions import Fraction
from urllib.parse import unquote

_plt = None
_patches = None
_LOCK = threading.Lock()


def plt():
    global _plt, _patches
    if _plt is None:
        with _LOCK:
            if _plt is None:
                import matplotlib

                # Pin Agg only before pyplot exists: calling
                # use() after another thread/module loaded pyplot
                # raises (or silently switches a live backend).
                if "matplotlib.pyplot" not in sys.modules:
                    matplotlib.use("Agg")
                import matplotlib.pyplot as _pyplot
                from matplotlib import patches

                _plt, _patches = _pyplot, patches
    return _plt


# Round10 claim/secret dress (chart10a): synonym/plural/compound/
# reversed/small-caps/double-encoded claim vocab and compound/
# session/cookie/Basic/password-is/base64/split secret dress rode
# free text past the exact-spelling scrubs.  One token fold judges
# every spelling; honest identifiers (live_scalp, session=london,
# basic structure, buying pressure) compact to longer words / lack
# a credential-shaped value and stay.
_SMALLCAPS = str.maketrans({
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\u0493": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o", "\u1d18": "p",
    "\u01eb": "q", "\u0280": "r", "\ua731": "s", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z"})
_CLAIM10 = frozenset({
    "take", "live", "pass", "buy", "sell", "signal", "signals",
    "buys", "sells", "takes", "passes", "takenow", "enternow",
    "executenow", "exitnow", "golong", "goshort", "takeprofit",
    "livefeed", "ekat", "evil", "langis", "executed",
    "guaranteed", "execute", "enter"})
_SECRET10 = frozenset({
    "token", "tokens", "password", "passwords", "passwordis",
    "passwd", "pwd", "secret", "secrets", "apikey", "apikeys",
    "sessionid", "cookie", "cookies", "jwt", "bearer", "auth",
    "authorization", "privatekey", "privatekeys", "refreshtoken",
    "refreshtokens", "accesstoken", "accesstokens", "credential",
    "credentials", "passphrase", "otp", "totp", "mnemonic",
    "seedphrase", "csrf", "xsrf"})
_LEET10 = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                         "5": "s", "7": "t", "@": "a", "$": "s"})


def _fold10(tok):
    base = unicodedata.normalize("NFKC", tok).translate(
        _SMALLCAPS).casefold()
    base = "".join(c for c in unicodedata.normalize("NFKD", base)
                   if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9@$]", "", base).translate(_LEET10)


def _decoded10(tok):
    core = tok.strip(",;()[]{}<>\"'")
    for _ in range(5):
        if "%" not in core:
            break
        nxt = unquote(core)
        if nxt == core:
            break
        core = nxt
    return core


def _encoded10(tok):
    core = tok.strip(",;()[]{}<>\"'")
    decoded = []
    if len(core) >= 8 and len(core) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", core):
        try:
            decoded.append(bytes.fromhex(core).decode(
                "ascii", "ignore"))
        except ValueError:
            decoded.append("")
    if len(core) >= 8 and re.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", core):
        try:
            decoded.append(base64.b64decode(
                core + "=" * (-len(core) % 4)).decode(
                "ascii", "ignore"))
        except Exception:  # noqa: BLE001 -- not encoded text
            decoded.append("")
    for text in decoded:
        folds = {_fold10(t) for t in re.split(r"[^A-Za-z0-9]+",
                                              text) if t}
        if folds & (_CLAIM10 | _SECRET10):
            return True
    return False


def _credentialish10(tok):
    core = tok.strip(",;()[]{}<>\"'")
    return len(core) >= 8 and (
        any(c.isdigit() for c in core) or len(core) >= 16
        or any(c in core for c in "+/=_-"))


def scrub_claim_secret_text(text):
    """Drop claim tokens/phrases, redact secret values (10a)."""
    if type(text) is not str:
        return ""
    toks = text.split(" ")
    out = []
    i = 0
    while i < len(toks):
        tok = toks[i]
        if not tok:
            i += 1
            continue
        decoded = _decoded10(tok)
        fold = _fold10(decoded)
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        nfold = _fold10(_decoded10(nxt)) if nxt else ""
        # split secret key: "tok en=X" / "pass word X" / "api key is X"
        if nxt and fold + nfold in _SECRET10 | {"apikey"}:
            out.append("[redacted]")
            i += 2
            if "=" not in nxt and ":" not in nxt:
                if i < len(toks) and _fold10(toks[i]) in (
                        "is", "was"):
                    i += 1
                if i < len(toks):
                    i += 1
            continue
        if fold == "api" and nfold == "key":
            out.append("[redacted]")
            i += 2
            if i < len(toks) and _fold10(toks[i]) in ("is", "was"):
                i += 1
            if i < len(toks):
                i += 1
            continue
        # claim phrases: enter/execute/go/long/short/buying now,
        # go long/short, take profit, live feed
        if nxt and ((nfold == "now" and fold in (
                "enter", "execute", "go", "long", "short",
                "buying", "selling", "buy", "sell", "take"))
                or (fold == "go" and nfold in ("long", "short"))
                or (fold, nfold) in (("take", "profit"),
                                     ("live", "feed"))):
            i += 2
            continue
        if fold in _CLAIM10 or _encoded10(decoded):
            i += 1
            continue
        # auth scheme with a credential-shaped value: "Basic <v>"
        # (honest "basic structure" has no such value and stays)
        if fold in ("basic", "bearer", "digest", "negotiate") \
                and nxt and _credentialish10(nxt):
            out.append(tok)
            out.append("[redacted]")
            i += 2
            continue
        if "=" in decoded or ":" in decoded:
            key = re.split(r"[:=]", decoded, maxsplit=1)[0]
            kfold = _fold10(key)
            parts = {_fold10(part) for part in
                     re.split(r"[_-]", key)}
            if kfold in _SECRET10 or parts & _SECRET10:
                out.append("[redacted]")
                value = re.split(r"[:=]", decoded, maxsplit=1)[1]
                i += 1
                if not value.strip(",;()[]{}<>\"'") \
                        and i < len(toks):
                    i += 1  # "password-is: <v>" value is next
                continue
        if fold in _SECRET10:
            out.append(tok)
            i += 1
            if i < len(toks) and toks[i]:
                out.append("[redacted]")
                if _fold10(toks[i]) in ("is", "was", "basic",
                                        "bearer", "digest") \
                        and i + 1 < len(toks):
                    i += 1
                i += 1
            continue
        out.append(tok)
        i += 1
    joined = " ".join(out)
    # unchanged text keeps its exact spacing: a collector
    # label " ENTRY 2,010.0 " is canonical with its spaces
    return joined if joined.split() != text.split() else text


def _finite_dim(x) -> float:
    """One finite exact-numeric patch dimension: an arbitrary
    ``__float__`` or lying float subclass is not geometry."""
    if type(x) not in (int, float, Decimal, Fraction):
        # numpy scalars without importing numpy at module
        # load: isinstance against the LOADED numpy, never the
        # forgeable __module__ string -- a class merely
        # claiming module "numpy" with a lying __float__
        # minted geometry (chart9a)
        numpy = sys.modules.get("numpy")
        if numpy is None or not isinstance(x, numpy.generic) \
                or isinstance(x, (numpy.bool_, numpy.object_,
                                   numpy.str_, numpy.bytes_,
                                   numpy.datetime64,
                                   numpy.timedelta64,
                                   numpy.void)):
            raise ValueError("patch dimension is not a number")
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(
            "patch dimension is not a number") from None
    if not math.isfinite(v) or abs(v) >= 1e15:
        raise ValueError("patch dimension is not finite")
    return v


def _check_patch_args(args, *, fancy=False):
    """(xy, width, height) with finite, non-negative geometry.

    A NaN/inf or negative-size rectangle renders as nothing (or
    flipped) while the chart claims the zone was drawn — the
    corrupt geometry is refused at construction, never drawn.
    Positional extras are geometry too: a NaN Rectangle angle or
    FancyBboxPatch mutation_aspect poisoned the patch exactly
    like a NaN width, so they are checked, never passed raw."""
    if len(args) < 3:
        raise ValueError("patch needs (xy, width, height)")
    xy = args[0]
    if type(xy) not in (list, tuple) or len(xy) != 2:
        raise ValueError("patch xy is not a pair")
    clean_xy = (_finite_dim(xy[0]), _finite_dim(xy[1]))
    width, height = _finite_dim(args[1]), _finite_dim(args[2])
    if width <= 0 or height <= 0:
        # a zero-size patch is an invisible zone the chart
        # claims was drawn (chart8a)
        raise ValueError("patch width/height must be positive")
    extra = list(args[3:])
    if fancy:
        # (boxstyle, bbox_trans, mutation_scale, mutation_aspect)
        if len(extra) > 4:
            raise ValueError("too many patch arguments")
        for i in (2, 3):
            if len(extra) > i and extra[i] is not None:
                v = _finite_dim(extra[i])
                if v < 0:
                    raise ValueError(
                        "patch mutation geometry must be "
                        "non-negative")
                extra[i] = v
    else:
        # Rectangle(xy, width, height, angle)
        if len(extra) > 1:
            raise ValueError("too many patch arguments")
        if extra:
            extra[0] = _finite_dim(extra[0])
    return (clean_xy, width, height) + tuple(extra)


_PATCH_KWARGS = frozenset({
    "alpha", "linewidth", "zorder", "mutation_scale", "angle",
    "mutation_aspect", "facecolor", "edgecolor", "color",
    "linestyle", "dashes", "boxstyle", "capstyle", "joinstyle",
    "snap", "clip_on", "antialiased", "fill"})


def _check_patch_kwargs(kwargs):
    """Numeric patch kwargs must be finite and in range: a NaN
    alpha / inf linewidth is an invisible or axis-poisoning
    patch the chart still claims. Unknown kwargs (visible=
    False, transform=, hatch=<secret>) are refused whole: a
    patch the caller hid or reprojected is not the geometry
    the chart claims (chart8a)."""
    unknown = set(kwargs) - _PATCH_KWARGS
    if unknown:
        raise ValueError("patch kwarg is not allowed")
    if kwargs.get("fill") is False:
        raise ValueError("patch fill=False is invisible")
    for key in ("snap", "clip_on", "antialiased", "fill"):
        if key in kwargs and type(kwargs[key]) is not bool:
            raise ValueError(f"patch {key} is not a bool")
    if "capstyle" in kwargs and kwargs["capstyle"] not in (
            "butt", "round", "projecting"):
        raise ValueError("patch capstyle is not known")
    if "joinstyle" in kwargs and kwargs["joinstyle"] not in (
            "miter", "round", "bevel"):
        raise ValueError("patch joinstyle is not known")
    if "boxstyle" in kwargs:
        box = kwargs["boxstyle"]
        if type(box) is not str or not re.fullmatch(
                r"(round|square|round4|sawtooth|roundtooth)"
                r"(,[a-z_]+=[0-9]+(?:\.[0-9]+)?)*", box):
            raise ValueError("patch boxstyle is not known")
        for _param in re.findall(r"=[0-9]+(?:\.[0-9]+)?", box):
            if float(_param[1:]) > 10.0:
                # pad=999999 blew the patch geometry off the
                # panel while claiming a drawn tile (chart9a)
                raise ValueError("patch boxstyle is not known")
    for key in ("alpha", "linewidth", "zorder", "mutation_scale",
                "angle", "mutation_aspect"):
        if key in kwargs and kwargs[key] is not None:
            raw = kwargs[key]
            v = _finite_dim(raw)
            # Decimal/Fraction/longdouble hair past a bound
            # (alpha=1+1e-16, linewidth=1e-17) floats onto the
            # boundary: judge the exact value, not its float
            # shadow (chart10a)
            if key == "alpha" and (
                    not 0.01 <= v <= 1.0
                    or (type(raw) in (Decimal, Fraction)
                        and not Decimal("0.01") <= raw <= 1)
                    or (type(raw).__name__ == "longdouble"
                        and not 0.01 <= raw <= 1)):
                raise ValueError("patch alpha outside 0-1")
            if key == "linewidth" and 0 < v < 0.01:
                raise ValueError("patch linewidth is invisible")
            if key in ("linewidth", "mutation_scale",
                       "mutation_aspect") and v < 0:
                raise ValueError(f"patch {key} must be non-negative")
            kwargs[key] = v
    for key in ("facecolor", "edgecolor", "color"):
        v = kwargs.get(key)
        if isinstance(v, (list, tuple)):
            # an RGB(A) tuple with a NaN / out-of-range channel
            # is an invisible or clamped patch the chart claims;
            # a subclass reads at its STORED items (chart7a)
            raw = (list.__getitem__(v, slice(None))
                   if isinstance(v, list)
                   else tuple.__getitem__(v, slice(None)))
            if len(raw) not in (3, 4):
                raise ValueError(f"patch {key} is not RGB(A)")
            kwargs[key] = tuple(
                _finite_dim(c) for c in raw)
            if any(not 0.0 <= c <= 1.0 for c in kwargs[key]):
                raise ValueError(f"patch {key} channel outside 0-1")
        elif type(v).__module__ == "numpy" \
                and type(v).__name__ == "ndarray":
            # an array colour bypassed the tuple check whole:
            # facecolor=array([nan,0,0]) drew invisible (chart7a)
            if getattr(v.dtype, "kind", "") not in "fiu" \
                    or v.shape not in ((3,), (4,)):
                raise ValueError(f"patch {key} is not RGB(A)")
            kwargs[key] = tuple(
                _finite_dim(c) for c in v.tolist())
            if any(not 0.0 <= c <= 1.0 for c in kwargs[key]):
                raise ValueError(f"patch {key} channel outside 0-1")
    for key in ("facecolor", "edgecolor", "color"):
        v = kwargs.get(key)
        if isinstance(v, tuple) and len(v) == 4 and v[3] < 0.01:
            raise ValueError(f"patch {key} is transparent")
        if type(v) is str and v.startswith("#") \
                and len(v) in (5, 9) \
                and v[-2 if len(v) == 9 else -1:].strip("0") == "":
            # alpha-hex (#RRGGBB00 / #RGBA0): invisible ink
            # the string-colour check waved through (chart9a)
            raise ValueError(f"patch {key} is transparent")
        if type(v) is str:
            if v in ("none", "transparent"):
                if key != "edgecolor":
                    edge = kwargs.get("edgecolor")
                    if edge is None or edge in (
                            "none", "transparent"):
                        raise ValueError(
                            "patch is invisible")
            elif not re.fullmatch(
                    r"#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,30}", v):
                raise ValueError(f"patch {key} is not a colour")
        elif v is not None and not isinstance(v, tuple):
            raise ValueError(f"patch {key} is not a colour")
    _face = kwargs.get("facecolor", kwargs.get("color"))
    if _face in ("none", "transparent") or _face is None \
            and kwargs.get("color") in ("none", "transparent"):
        _edge = kwargs.get("edgecolor")
        _lw = kwargs.get("linewidth")
        _ls = kwargs.get("linestyle")
        if _edge in (None, "none", "transparent") \
                or (_lw is not None and _lw == 0) \
                or _ls in ("none", "", " "):
            # outline-only patch with a zero-width / no-style
            # edge draws nothing while claiming the zone
            raise ValueError("patch is invisible")
    for key in ("linestyle", "dashes"):
        if key in kwargs and kwargs[key] is not None:
            kwargs[key] = _check_dashes(kwargs[key],
                                        pair=key == "linestyle")
    return kwargs


def _check_dashes(v, *, pair):
    """A dash pattern with finite non-negative geometry: a NaN
    dash drew an invisible edge the chart claimed (chart7a)."""
    if pair and isinstance(v, str):
        plain = str.__str__(v)
        if plain not in ("-", "--", "-.", ":", "solid",
                         "dashed", "dashdot", "dotted",
                         "none", "", " "):
            raise ValueError("patch linestyle is not known")
        return plain
    if not isinstance(v, (list, tuple)):
        raise TypeError("patch linestyle is not a dash pattern")
    raw = (list.__getitem__(v, slice(None))
           if isinstance(v, list)
           else tuple.__getitem__(v, slice(None)))
    if pair:
        if len(raw) != 2:
            raise ValueError("patch linestyle is not a pair")
        offset, dashes = raw
        offset = None if offset is None else _finite_dim(offset)
        if dashes is None:
            return (offset, None)
        raw = dashes
        if not isinstance(raw, (list, tuple)):
            raise ValueError("patch dashes are not a sequence")
        raw = (list.__getitem__(raw, slice(None))
               if isinstance(raw, list)
               else tuple.__getitem__(raw, slice(None)))
    if len(raw) > 32:
        raise ValueError("patch dashes are unbounded")
    clean = tuple(
        None if d is None else _finite_dim(d) for d in raw)
    if any(d is not None and d < 0 for d in clean):
        raise ValueError("patch dashes must be non-negative")
    if clean and all(d == 0 for d in clean if d is not None) \
            and any(d is not None for d in clean):
        # an all-zero dash pattern is an invisible edge
        raise ValueError("patch dashes are invisible")
    return (offset, clean) if pair else clean


def rect(*args, **kwargs):
    plt()
    return _patches.Rectangle(*_check_patch_args(args),
                              **_check_patch_kwargs(kwargs))


def fancy_box(*args, **kwargs):
    plt()
    return _patches.FancyBboxPatch(
        *_check_patch_args(args, fancy=True),
        **_check_patch_kwargs(kwargs))
