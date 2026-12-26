"""Look-ahead guard (audit P5): the feature builder refuses future
timestamps.

A feature row is a function of bars at or before its own time.
The builders in this package are causal by construction (trailing
windows, as-of merges) — but none of them ever checked the input
against the DECISION instant. A frame built from a later snapshot
scores as if it were the decision instant, and nothing refused
it. This module is the structural check: given the decision
instant (``as_of``), any input timestamp after it is a leak, and
the builder raises instead of building.

Labels look ahead BY DESIGN (a label is the forward outcome) and
are handled by the horizon purge in validation, not by this
guard — this guard is for FEATURES, the inputs a decision reads.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import numpy as np
import pandas as pd

from ._guard import stored_list, stored_str
from .labels import (
    _auth_stem16,
    _dissent16,
    _secret_label16,
    _whole_identities16,
)


def _exact_stamp(value) -> bool:
    """A stamp of an exact honest type (round7): a datetime/
    Timestamp subclass with a flipping tzinfo is a claim."""
    import datetime as _dt
    return stored_str(value) is not None or type(value) in (
        pd.Timestamp, _dt.datetime, _dt.date, np.datetime64,
        type(pd.NaT))


def _stored_items(value):
    """Stored container items only (round14 TOCTOU): a set
    subclass whose __iter__ yields past stamps hid its
    stored future stamp from the guard, and a dict-keys
    view stated keys while values hid behind them.  Exact
    list/tuple/set/frozenset/ndarray/pandas containers are
    the honest shapes; a custom iterable is a claim."""
    snap = stored_list(value)
    if snap is not None:
        return snap
    # Round15: a deque states its stored stamps in
    # order; a mappingproxy/ChainMap states keys, not
    # stamps, and a callback/descriptor states nothing.
    if type(value).__name__ == "deque" \
            and type(value).__module__ == "collections":
        return list(value)
    if isinstance(value, (set, frozenset)):
        try:
            return list(set.__iter__(value)) \
                if isinstance(value, set) else \
                list(frozenset.__iter__(value))
        except Exception:  # noqa: BLE001 — forged container
            return None
    if isinstance(value, np.ndarray) \
            and not isinstance(value, np.ma.MaskedArray):
        return list(np.asarray(value, dtype=object).ravel()) \
            if value.ndim == 1 else None
    if type(value) in (pd.Series, pd.Index, pd.RangeIndex,
                       pd.DatetimeIndex):
        return list(value)
    return None


def check_cutoff(timestamps: Iterable, as_of, *, what: str) -> None:
    """Raise ValueError if any timestamp is after ``as_of``.

    ``timestamps`` is any iterable of pandas-compatible
    timestamps (a DatetimeIndex, a list of Timestamps, or the
    ``timestamp`` column of states). ``what`` names the source
    in the error so a refusal says exactly what leaked.
    A timestamp equal to ``as_of`` is the decision instant
    itself and is allowed; anything after it is future data.

    Fail-closed on degenerate clocks: an unparseable/NaT
    ``as_of`` is not "no cutoff" (a NaN cutoff compared False
    against every future bar and waved the leak through), and
    a tz-naive stamp against a tz-aware cutoff (or the reverse)
    is refused, never guessed into a timezone."""
    # Closed shape for the source name (round9): an
    # arbitrary string in `what` rendered verbatim into
    # every refusal the guard raised.
    _what = stored_str(what)
    what = _what if _what in (
        "input", "MarketState", "H1 frame", "M5 frame",
        "M15 frame", "M30 frame", "H2 frame", "H4 frame",
        "D1 frame") else "input"
    if as_of is None:
        return
    if isinstance(as_of, (bool, int, float, np.integer,
                          np.floating, np.bool_)):
        raise ValueError(  # noqa: TRY004 — guard channel
            "look-ahead guard: as_of is not a "
            f"timestamp for {what} — an epoch number admits "
            "nothing")
    if not _exact_stamp(as_of):
        raise ValueError(
            "look-ahead guard: as_of is not a "
            f"timestamp for {what}")
    def _tz_ok(ts) -> bool:
        # Evil tzinfo (round13): an exact datetime carrying a
        # flipping custom tzinfo minted its own instant.
        tz = getattr(ts, "tzinfo", None)
        if tz is None:
            return True
        mod = type(tz).__module__
        return mod.startswith((
            "datetime", "zoneinfo", "dateutil", "pytz",
            "pandas"))

    if not _tz_ok(as_of):
        raise ValueError(
            "look-ahead guard: as_of tzinfo is not a clock "
            f"for {what}")
    plain_as_of = stored_str(as_of)
    try:
        cutoff = pd.Timestamp(
            plain_as_of if plain_as_of is not None else as_of)
    except Exception as exc:
        raise ValueError(
            "look-ahead guard: unparseable as_of "
            f"for {what}") from exc
    if pd.isna(cutoff):
        raise ValueError(
            f"look-ahead guard: as_of is NaT for {what} — "
            "a missing decision instant admits nothing")
    _cutoff_aware = cutoff if cutoff.tzinfo is not None \
        else cutoff.tz_localize("UTC")
    if _cutoff_aware > pd.Timestamp.now(tz="UTC") \
            + pd.Timedelta(days=1) or _cutoff_aware < \
            pd.Timestamp("2000-01-01", tz="UTC"):
        # A future decision clock admits every future bar
        # (round9); an ancient one is no decision instant.
        raise ValueError(
            f"look-ahead guard: as_of is not a sane decision "
            f"instant for {what}")
    if timestamps is None or isinstance(
            timestamps, (str, bytes, dict)) \
            or type(timestamps).__name__ in (
                "ChainMap", "mappingproxy"):
        # A mapping states keys, not timestamps: future
        # values hid behind past keys and passed.
        raise ValueError(
            f"look-ahead guard: no timestamps stated for {what}")
    # Read once into a snapshot: a flipping iterable that
    # yields past stamps to the guard and future stamps to
    # the caller is checked on exactly what it stated here.
    if isinstance(timestamps, np.ma.MaskedArray):
        raise ValueError(  # noqa: TRY004 — guard channel
            f"look-ahead guard: masked timestamps in {what} "
            "are absent, not past")
    snap = _stored_items(timestamps)
    if snap is None:
        raise ValueError(
            f"look-ahead guard: no timestamps stated "
            f"for {what}")
    for ts in snap:
        # An int/float stamp is an epoch number (RangeIndex
        # read as 1970), not a bar time; NaT is a missing
        # decision input, not a pass. Both refuse.
        if isinstance(ts, (bool, int, float, np.integer,
                           np.floating, np.bool_)) \
                or not _exact_stamp(ts):
            raise ValueError(
                f"look-ahead guard: timestamp in {what} "
                "is not a timestamp")
        if not _tz_ok(ts):
            raise ValueError(
                f"look-ahead guard: timestamp in {what} "
                "tzinfo is not a clock")
        plain_ts = stored_str(ts)
        try:
            stamp = pd.Timestamp(
                plain_ts if plain_ts is not None else ts)
        except Exception as exc:
            raise ValueError(
                "look-ahead guard: unparseable timestamp "
                f"in {what}") from exc
        if pd.isna(stamp):
            raise ValueError(
                f"look-ahead guard: NaT timestamp in {what} — "
                "a missing bar time admits nothing")
        if (stamp.tzinfo is None) != (cutoff.tzinfo is None):
            raise ValueError(
                f"look-ahead guard: {what} timestamp {stamp} and "
                f"as_of {cutoff} disagree on timezone — refused, "
                "never guessed")
        if stamp > cutoff:
            raise ValueError(
                f"look-ahead: {what} contains a timestamp after "
                f"the decision instant (as_of={cutoff}, "
                f"offending={stamp})")


def frame_cutoff(frame: pd.DataFrame, as_of, *, what: str) -> None:
    """Refuse a bar frame containing any bar after ``as_of``."""
    if frame is None:
        # Still validate the clock: an empty/absent frame with
        # a NaT decision instant is a broken guard call, not a
        # pass the caller can lean on.
        check_cutoff((), as_of, what=what)
        return
    if type(frame) is not pd.DataFrame:
        # Exact frame only (round7): a subclass index
        # flipping after the guard leaks future bars.
        raise ValueError(
            f"look-ahead guard: {what} is not a bar frame")
    for column in frame.columns:
        if type(column) is str and (
                _auth_stem16(column)
                or _secret_label16(column)
                or _dissent16(column, {
                    "future", "label", "target",
                    "outcome"})):
            raise ValueError(
                f"look-ahead guard: {what} states a "
                "future/label column beside its bars")
    check_cutoff(frame.index, as_of, what=what)


def states_cutoff(states: Iterable[Any], as_of) -> None:
    """Refuse states dated after ``as_of`` (``MarketState.timestamp``)."""
    if isinstance(states, (str, bytes, dict)) \
            or type(states).__name__ in (
                "ChainMap", "mappingproxy"):
        raise ValueError(
            "look-ahead guard: states is not a state sequence")
    snap = _stored_items(states)
    if snap is None:
        if states is None:
            snap = []
        else:
            raise ValueError(
                "look-ahead guard: states is not "
                "a stored state sequence")
    def _stored_timestamp(state):
        """The timestamp the state STORES (round7): instance
        dict, slots member, or namedtuple field.  A property
        flipping past->future, or a class-level shared
        stamp, is a claim — absent, and the guard refuses."""
        inst = getattr(state, "__dict__", None)
        if isinstance(inst, dict) and "timestamp" in inst:
            return inst["timestamp"]
        for klass in type(state).__mro__:
            if "timestamp" in klass.__dict__:
                attr = klass.__dict__["timestamp"]
                if type(attr).__name__ in (
                        "member_descriptor", "_tuplegetter"):
                    return getattr(state, "timestamp", None)
                return None
        return None

    for state in snap:
        inst = getattr(state, "__dict__", None)
        keys = list(inst) if isinstance(inst, dict) else []
        for klass in type(state).__mro__:
            keys.extend(klass.__dict__)
        for key in keys:
            if type(key) is str and key != "timestamp" and (
                    "timestamp" in _whole_identities16(key)
                    or _auth_stem16(key)
                    or _secret_label16(key)):
                # A birth/authority timestamp twin beside
                # the stored stamp is a second decision
                # clock the guard never read (round16).
                raise ValueError(
                    "look-ahead guard: state states a "
                    "dressed timestamp twin")
    check_cutoff([_stored_timestamp(s) for s in snap],
                 as_of, what="MarketState")
