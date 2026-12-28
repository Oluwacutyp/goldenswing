"""perf17b parity pins: int64 clocks and exact-plain fast
paths, identical verdicts/values.

- _F.end_ns orders exactly like the object/Timestamp ``end``
  array (aware clock); naive/NaT/object clocks keep end_ns
  None and fall back to the original path.
- _bias_ok (ema/ha/ema_counter/h4_ema) matches a brute
  reference over stamps, directions, freshness boundaries.
- sound_ohlc_frame verdicts match the original expressions
  over corrupt/degenerate frames.
- frame_content_key digest is byte-identical to the
  reference construction incl. duplicate columns and
  non-ns clocks.
- _plain_copy/_exact_dir/_finite_pos/_frame_sound/
  _spacing_ok and the clean-frame Wilder ATR keep values.
"""
import hashlib
import math

import numpy as np
import pandas as pd
import pytest

from goldenswing.frame_identity import frame_content_key
from goldenswing.live.atr import _wilder_from_tr
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks.base import _plain_copy, sound_ohlc_frame


def _frame(n=300, freq="4h", tz="UTC", start="2026-01-01",
           slope=0.05):
    c = 3700.0 + slope * np.arange(n)
    return pd.DataFrame({
        "time": pd.date_range(start, periods=n, freq=freq, tz=tz),
        "open": c, "high": c + 1.0, "low": c - 1.0, "close": c,
        "tick_volume": np.arange(n, dtype=np.int64)})


def test_end_ns_matches_object_clock():
    f = H._F("H4", _frame(tz="UTC"))
    assert f.end_ns is not None and f.end_aware is True
    want = np.array([pd.Timestamp(x).value for x in f.end])
    assert np.array_equal(f.end_ns, want)
    stamps = [f.end[0], f.end[10], f.end[-1],
              pd.Timestamp(f.end[10]) + pd.Timedelta(hours=1),
              pd.Timestamp(f.end[0]) - pd.Timedelta(hours=1),
              pd.Timestamp(f.end[-1]) + pd.Timedelta(days=30)]
    for t in stamps:
        ref = int(np.searchsorted(f.end, t, side="right")) - 1
        assert f.closed_idx(t) == ref
    # naive frame: no int64 clock (old object/datetime64
    # path preserved whole, incl. its fail-closed raises)
    naive = H._F("H4", _frame(tz=None))
    assert naive.end_ns is None
    assert naive.closed_idx(np.datetime64(naive.end[10])) == 10
    # NaT bar / object clock: no int64 clock, fallback intact
    df = _frame()
    df.loc[5, "time"] = pd.NaT
    assert H._F("H4", df).end_ns is None
    df2 = _frame()
    df2 = df2.astype({"time": object})
    f2 = H._F("H4", df2)
    assert f2.end_ns is None
    assert f2.closed_idx(f2.end[10]) == 10


def _bias_ref(pb, fr, t, d):
    if d not in (1, -1) or t is None or pd.isna(t):
        return False

    def fresh(tf, f, i):
        return i >= 200 and np.timedelta64(0, "ns") <= (
            t - f.end[i]) <= np.timedelta64(
                H.TF_MIN[tf], "m") + H._STALE_EXTRA

    if pb.bias_kind == "ha":
        f = fr.get("H4")
        if f is None:
            return False
        i = int(np.searchsorted(f.end, t, side="right")) - 1
        if not fresh("H4", f, i):
            return False
        ha_o, _h, _l, ha_c = f.ha
        return bool(np.isfinite(ha_c[i]) and np.isfinite(ha_o[i])
                    and np.isfinite(f.ema200[i])
                    and (ha_c[i] - ha_o[i]) * d > 0
                    and (ha_c[i] - f.ema200[i]) * d > 0)
    want = -d if pb.bias_kind == "ema_counter" else d
    tfs = ("H4",) if pb.bias_kind == "h4_ema" else ("D1", "H4")
    for tf in tfs:
        f = fr.get(tf)
        if f is None:
            return False
        i = int(np.searchsorted(f.end, t, side="right")) - 1
        if not fresh(tf, f, i) or not np.isfinite(f.c[i]) \
                or not np.isfinite(f.ema200[i]) \
                or (f.c[i] - f.ema200[i]) * want <= 0:
            return False
    return True


def test_bias_ok_matches_reference():
    fr = {"H4": H._F("H4", _frame(300, "4h")),
          "D1": H._F("D1", _frame(300, "1D", start="2025-06-01"))}
    h4_end = pd.Timestamp(fr["H4"].end[-1])
    stamps = [h4_end, h4_end + pd.Timedelta(hours=3),
              h4_end + pd.Timedelta(hours=4 + 96),
              h4_end + pd.Timedelta(hours=4 + 96, seconds=1),
              pd.Timestamp(fr["H4"].end[150]),
              pd.Timestamp(fr["H4"].end[199]),
              pd.Timestamp(fr["H4"].end[200]),
              h4_end - pd.Timedelta(days=365)]
    for cls in (H.MacdHierM1Playbook, H.CisdHaHierPlaybook,
                H.RsiDivCounterM1Playbook,
                H.BbReversionCounterM1Playbook):
        pb = cls()
        for t in stamps:
            for d in (1, -1, 0, 2, True, 1.0, -1.0):
                assert pb._bias_ok(fr, t, d) == \
                    _bias_ref(pb, fr, t, d if type(d) is int
                              else H._exact_dir(d)), (cls, t, d)
    pb = H.MacdHierM1Playbook()
    assert pb._bias_ok(fr, pd.NaT, 1) is False
    assert pb._bias_ok(fr, None, 1) is False
    assert pb._bias_ok({}, h4_end, 1) is False


def _sound_ref(df):
    if type(df) is not pd.DataFrame:
        return False
    cols = list(df.columns)
    if len(cols) != len(set(cols)):
        return False
    for col in ("open", "high", "low", "close"):
        if cols.count(col) != 1:
            return False
        dtype = df[col].dtype
        if pd.api.types.is_bool_dtype(dtype) \
                or pd.api.types.is_complex_dtype(dtype) \
                or not pd.api.types.is_numeric_dtype(dtype):
            return False
    if isinstance(df.index, pd.DatetimeIndex) and (
            df.index.hasnans
            or not df.index.is_monotonic_increasing):
        return False
    if cols.count("time") > 1:
        return False
    if cols.count("time") == 1:
        raw = df["time"]
        if pd.api.types.is_datetime64_any_dtype(raw):
            asi8 = raw.array.asi8
            tz = getattr(raw.dtype, "tz", None)
        elif pd.api.types.is_numeric_dtype(raw) \
                or pd.api.types.is_bool_dtype(raw):
            return False
        else:
            try:
                times = pd.DatetimeIndex(pd.to_datetime(
                    raw, utc=True, errors="raise"))
            except (TypeError, ValueError, OverflowError):
                return False
            asi8, tz = times.asi8, times.tz
        if len(asi8) and ((asi8 == np.iinfo(np.int64).min).any()
                          or (asi8[1:] < asi8[:-1]).any()):
            return False
        if isinstance(df.index, pd.DatetimeIndex) and len(df) \
                and (tz is None) == (df.index.tz is None) \
                and not (asi8 == df.index.asi8).all():
            return False
    if len(df) == 0:
        return True
    try:
        o, h, lo, c = (df[x].to_numpy(dtype=float)
                       for x in ("open", "high", "low", "close"))
    except (TypeError, ValueError, OverflowError):
        return False
    if not all(math.isfinite(float(x.max()))
               and math.isfinite(float(x.min()))
               for x in (o, h, lo, c)):
        return False
    tol = 1e-6 * h
    return bool((o > 1e-12).all() and (h > 1e-12).all()
                and (lo > 1e-12).all() and (c > 1e-12).all()
                and (h >= lo - tol).all()
                and (o >= lo - tol).all()
                and (o <= h + tol).all()
                and (c >= lo - tol).all()
                and (c <= h + tol).all())


def test_sound_ohlc_verdicts_match_reference():
    base = _frame(50, "5min")
    variants = [base, base.iloc[:0], base.drop(columns=["time"]),
                base.assign(open=(base["open"].round() * 2).astype(
                    np.int64)),
                base.assign(close=base["close"].astype("float32")),
                base.assign(open=(base["open"].round() * 2).astype(
                    "Int64")),
                base.assign(open=True),
                base.assign(close=base["close"].astype(complex)),
                base.assign(note=["x"] * 50),
                base.set_index("time")]
    for col, val in [("close", np.nan), ("high", np.inf),
                     ("low", -np.inf), ("open", 0.0),
                     ("close", -5.0), ("close", 5e-324),
                     ("close", 1e-12), ("high", 1.0)]:
        df = base.copy()
        df.loc[10, col] = val
        variants.append(df)
    tol_edge = base.copy()  # open a hair above high, within tol
    tol_edge.loc[10, "open"] = tol_edge.loc[10, "high"] * (
        1 + 5e-7)
    variants.append(tol_edge)
    tol_edge2 = base.copy()  # beyond tol
    tol_edge2.loc[10, "open"] = tol_edge2.loc[10, "high"] * (
        1 + 5e-6)
    variants.append(tol_edge2)
    for mutate in ("desc_time", "nat", "dup_col", "num_time",
                   "str_time", "dup_time"):
        df = base.copy()
        if mutate == "desc_time":
            df = df.iloc[::-1].reset_index(drop=True)
        elif mutate == "nat":
            df.loc[3, "time"] = pd.NaT
        elif mutate == "dup_col":
            df = pd.concat([df, df[["close"]]], axis=1)
        elif mutate == "num_time":
            df["time"] = np.arange(len(df))
        elif mutate == "str_time":
            df["time"] = df["time"].astype(str)
        else:
            df = pd.concat([df, df[["time"]]], axis=1)
        variants.append(df)
    for df in variants:
        assert sound_ohlc_frame(df) == _sound_ref(df)
    assert sound_ohlc_frame(None) is False
    assert sound_ohlc_frame("junk") is False


def _ref_key(frame, columns=None):
    def upd(h, label, data):
        h.update(label.encode("utf-8"))
        h.update(len(data).to_bytes(8, "little"))
        h.update(data)

    def series_bytes(series):
        dtype = series.dtype
        if isinstance(dtype, pd.DatetimeTZDtype) or \
                pd.api.types.is_datetime64_any_dtype(dtype):
            return pd.DatetimeIndex(series).as_unit(
                "ns").asi8.tobytes()
        if isinstance(dtype, np.dtype) and (
                pd.api.types.is_numeric_dtype(dtype)
                or pd.api.types.is_bool_dtype(dtype)):
            return np.asarray(series.to_numpy()).tobytes()
        return pd.util.hash_pandas_object(
            series, index=False).to_numpy().tobytes()

    wanted = None if columns is None else set(columns)
    h = hashlib.blake2b(digest_size=16)
    upd(h, "shape", repr(frame.shape).encode("utf-8"))
    index = frame.index
    upd(h, "index-type", type(index).__name__.encode("utf-8"))
    upd(h, "index-tz", str(getattr(index, "tz", None)).encode())
    upd(h, "index-dtype", str(index.dtype).encode("utf-8"))
    upd(h, "index-name", repr(index.name).encode("utf-8"))
    upd(h, "columns-name", repr(frame.columns.name).encode("utf-8"))
    if isinstance(index, pd.DatetimeIndex):
        upd(h, "index", index.as_unit("ns").asi8.tobytes())
    else:
        upd(h, "index",
            pd.util.hash_pandas_object(index).to_numpy().tobytes())
    seen = set()
    for pos, col in enumerate(frame.columns):
        if wanted is not None and col not in wanted:
            continue
        seen.add(col)
        series = frame.iloc[:, pos]
        upd(h, f"col:{col!r}", str(series.dtype).encode("utf-8"))
        upd(h, f"val:{col!r}", series_bytes(series))
    if wanted is not None and not wanted <= seen:
        return None
    return h.hexdigest()


def test_frame_content_key_digest_identical():
    base = _frame(50, "5min")
    us = base.copy()
    us["time"] = us["time"].dt.tz_localize(None).astype(
        "datetime64[us]")
    frames = [base, base.set_index("time"),
              base.assign(close=base["close"].astype("float32")),
              base.assign(open=(base["open"].round() * 2).astype(
                  "Int64")),
              base.assign(flag=[True, False] * 25),
              base.assign(z=base["close"].astype(complex)),
              base.assign(note=["x"] * 50), us,
              pd.concat([base, base[["close"]]], axis=1),
              base.iloc[::2]]
    for frame in frames:
        assert frame_content_key(frame) == _ref_key(frame)
        cols = ("time", "open", "high", "low", "close")
        if "time" in frame.columns:
            assert frame_content_key(frame, columns=cols) == \
                _ref_key(frame, columns=cols)


class _EvilFloat(float):
    pass


class _EvilInt(int):
    pass


class _EvilStr(str):
    pass


def test_plain_copy_and_exact_scalars():
    assert _plain_copy(5) == 5 and type(_plain_copy(5)) is int
    assert _plain_copy(1.5) == 1.5
    assert _plain_copy("x") == "x"
    assert _plain_copy(True) is True
    assert _plain_copy(None) is None
    out = _plain_copy({"a": [_EvilFloat(2.0), _EvilInt(3),
                             _EvilStr("y")]})
    assert out == {"a": [2.0, 3, "y"]}
    assert [type(v) for v in out["a"]] == [float, int, str]
    src = {"a": [1, 2]}
    copied = _plain_copy(src)
    copied["a"].append(3)
    assert src == {"a": [1, 2]}
    for value, want in [(1, 1), (-1, -1), (1.0, 1), (-1.0, -1),
                        (2, 0), (0, 0), (True, 0), ("1", 0),
                        (_EvilInt(1), 0), (_EvilFloat(1.0), 0),
                        (np.int64(-1), -1), (np.float64(1.0), 1),
                        (None, 0)]:
        assert H._exact_dir(value) == want, value
    for value, want in [(2.5, 2.5), (3, 3.0), (0, None),
                        (-1.0, None), (float("nan"), None),
                        (float("inf"), None), (True, None),
                        (_EvilFloat(2.0), None),
                        (np.float64(2.0), 2.0), ("2", None)]:
        assert H._finite_pos(value) == want, value


def test_spacing_and_frame_sound_parity():
    good = _frame(100, "5min")
    f = H._F("M5", good)
    assert H._spacing_ok("M5", good) is True
    assert H._spacing_ok("M5", good, end_ns=f.end_ns) is True
    assert H._spacing_ok("H4", good) is False
    assert H._spacing_ok("H4", good, end_ns=f.end_ns) is False
    assert H._frame_sound(f, "M5") is True
    # Cached prep arrays are frozen (round12): a caller's
    # in-place edit cannot poison later scans, so corrupt
    # bars enter through the source frame, never by writing
    # into the prep.
    assert not f.c.flags.writeable
    with pytest.raises(ValueError):
        f.c[10] = np.nan
    for col, val in [("close", np.nan), ("high", np.inf),
                     ("close", 0.0), ("close", -1.0)]:
        bad = good.copy(deep=True)
        bad.loc[bad.index[10], col] = val
        g = H._F("M5", bad)
        assert H._frame_sound(g, "M5") is False
    bad = good.copy(deep=True)
    bad.loc[bad.index[10], "open"] = bad["high"].iloc[10] + 1.0
    g = H._F("M5", bad)  # impossible bar
    assert H._frame_sound(g, "M5") is False


def test_wilder_clean_path_exact():
    rng = np.random.default_rng(17)
    for n in (1, 14, 50):
        tr = rng.uniform(0.1, 30.0, size=500)
        # reference: the pre-perf17b construction
        out = np.zeros(len(tr))
        seed = float(tr[:n].mean())
        x = np.where(np.isfinite(tr[n - 1:]), tr[n - 1:],
                     np.nan).astype(float, copy=True)
        x[0] = seed
        out[n - 1:] = pd.Series(x).ewm(
            alpha=1.0 / n, adjust=False,
            ignore_na=True).mean().to_numpy()
        assert np.array_equal(_wilder_from_tr(tr, n), out)


def test_prep_bos_key_param_matches_rehash():
    H._PREP_CACHE.clear()
    f = H._prep_frame("M1", H._norm(_frame(400, "1min")))
    assert f._key is not None
    assert H._prep_bos(f, fk=f._key) == H._prep_bos(f)
    assert H._prep_bos_levels(f, fk=f._key) == \
        H._prep_bos_levels(f)



# --- Round17 (perf17): mixed seams, morse bars, authority
# synonyms in playbooks/base + signal_sanity judges.
def _r17b_chunk(text, sep=";", width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _r17b_mixed(text, width=2):
    seps = [",", " ", ";", "|"]
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % 4])
    return "".join(out)


def _r17b_encs(text):
    import base64 as _b64
    import binascii as _bin
    raw = text.encode()
    return {
        "b64": _b64.b64encode(raw).decode(),
        "b85": _b64.b85encode(raw).decode(),
        "a85": _b64.a85encode(raw).decode(),
        "uu": _bin.b2a_uu(raw).decode().strip(),
        "hex": raw.hex(),
        "b32": _b64.b32encode(raw).decode(),
    }


_R17B_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.", "....",
     "..", ".---", "-.-", ".-..", "--", "-.", "---", ".--.",
     "--.-", ".-.", "...", "-", "..-", "...-", ".--",
     "-..-", "-.--", "--..", "..--.-"]))
_R17B_AUTH = ("accepted", "ratified", "licensed",
              "registered", "notarized", "witnessed",
              "sealed", "stamped")


def test_r17_authority17_direction_key_dissents():
    from goldenswing.playbooks.base import _key_dissent15
    from goldenswing.playbooks.signal_sanity import _authority_readings15
    for auth in _R17B_AUTH:
        for stem in ("direction", "entry", "verdict",
                     "connected", "live", "frame", "cache"):
            assert _key_dissent15(f"{auth}_{stem}"), \
                (auth, stem)
        assert "direction" in _authority_readings15(
            f"{auth}_direction"), auth


def test_r17_mixed_seam_direction_key_dissents():
    import base64 as _b64

    from goldenswing.playbooks.base import _key_dissent15
    from goldenswing.playbooks.signal_sanity import _round15_identity
    for name, enc in _r17b_encs("direction").items():
        for dressed in (_r17b_chunk(enc, ";"),
                        _r17b_chunk(enc, "|"),
                        _r17b_mixed(enc)):
            assert _key_dissent15(dressed), (name, dressed)
            assert _round15_identity(dressed) == \
                "direction", (name, dressed)
        double = _b64.b64encode(enc.encode()).decode()
        assert _key_dissent15(_r17b_chunk(double, ";", 3)), \
            name
    for sep in ("¦", "｜", "_", ";"):
        dressed = sep.join(
            _R17B_MORSE[c] for c in "direction")
        assert _key_dissent15(dressed), sep
        assert _round15_identity(dressed) == "direction", sep
        dissent = sep.join(
            _R17B_MORSE[c] for c in "do_not_take")
        assert _key_dissent15(dissent), sep


def test_r17_transformed_and_puny_twins_dissent():
    import base64 as _b64

    from goldenswing.playbooks.base import _key_dissent15
    caesar = lambda t: "".join(
        chr((ord(c) - 97 + 3) % 26 + 97) if c.islower()
        else c for c in t)
    keys = [
        caesar("sealed") + "_" + caesar("direction"),
        "sealed"[::-1] + "_" + "direction"[::-1],
        _r17b_mixed(_b64.b85encode(b"sealed").decode())
        + "_connected",
        "sealed_" + _b64.b85encode(b"direction").decode(),
        ("se\u0430led_direction").encode("idna").decode(),
        (b"\\u0430ccepted_live").decode(
            "unicode_escape").encode("idna").decode(),
    ]
    for key in keys:
        assert _key_dissent15(key), key


def test_r17_secret_assignment_key_dissents():
    from goldenswing.playbooks.base import _key_dissent15
    from goldenswing.playbooks.signal_sanity import secret_shaped
    assign = "pass" + "word=" + "abcd" + "1234" + "efgh"
    for name, enc in _r17b_encs(assign).items():
        for dressed in (_r17b_chunk(enc, ";"),
                        _r17b_mixed(enc)):
            assert _key_dissent15(dressed), (name, dressed)
            assert secret_shaped(dressed), (name, dressed)


def test_r17_honest_keys_stand():
    from goldenswing.playbooks.base import _key_dissent15
    from goldenswing.playbooks.signal_sanity import _authority_readings15, secret_shaped
    for key in ("pass_rate", "pwd_index", "token_count",
                "official_volume", "sealed_volume",
                "registered_agent", "official_session",
                "sealed_session", "true_range", "real_volume",
                "direction", "session", "direction_label",
                "xn--mnchen-3ya"):
        assert not _key_dissent15(key), key
        assert not _authority_readings15(key), key
    assert not secret_shaped("pass_rate=0.87")
    assert not secret_shaped("session range held")
