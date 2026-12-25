"""Feed watchdog — a trading system that silently stops is worse than
no system (Phase 10).

Three independent guards for the live loop:

1. **Bar staleness**: no new bar in N x the timeframe -> alert + halt
   new entries.  The market doesn't pause; if our feed does, we're
   blind and must not trade.

2. **Terminal connectivity**: MT5 terminal check each loop.  A dead
   terminal means no fills and no position visibility.

3. **Dead-man's alert**: the loop itself dying.  A heartbeat file is
   touched every loop; an external watcher (or the operator's cron)
   raises the alarm if it goes stale.  The loop ALSO sends a
   "dying" alert on clean shutdown, so silence always means
   something unexpected happened.

All three report through the same alert path (Telegram/outbox) so a
failure of the primary sender still leaves the outbox file.
"""
from __future__ import annotations

import math
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path, PosixPath, WindowsPath

from ..state_io import safe_tmp_prefix, validate_state_path


def _creatable(path):
    """``path`` if the package may create a file there, else
    None: a reserved-device / ADS / trailing-dot heartbeat or
    marker path must never be written (CON is the console,
    NUL discards silently) — the guard refuses and stays
    silent rather than killing the loop it watches."""
    if path is None:
        return None
    try:
        return validate_state_path(path)
    except ValueError:
        return None


def _positive_finite(value, default):
    """A config number that must be real: bool/string/NaN/inf/
    non-positive degenerate values fall back to the calibrated
    default.  A NaN staleness limit compared False against every
    age — the halt silently never fired (fail-open); a zero or
    negative limit halted entries forever on a healthy feed."""
    if type(value) not in (int, float):
        # Exact types only: a float subclass lying through
        # __le__ smuggled a 1e308 limit past validation.
        return default
    # Bound BEFORE isfinite: math.isfinite(10**400) raises
    # OverflowError, crashing config construction on junk.
    # Denormal/tiny values are junk too, not a ~zero limit
    # halting a healthy feed forever.
    if not 1e-9 <= value <= 1e7 or not math.isfinite(value):
        # Exec5: 1e308 config -> inf limit / timedelta overflow.
        return default
    return value


def _path_or_none(value):
    if value is None:
        return None
    if type(value) is str or type(value) in (
            Path, PosixPath, WindowsPath):
        # Exact types only: a str/Path subclass lying through
        # __str__ flips the path between check and write.
        text = str(value).strip()
        return Path(text) if text else None
    return None


def _under_symlinked_ancestor(path) -> bool:
    """True when any ancestor of the absolute path is a
    symlink: reading/writing through it touches the link
    target's files exactly like a symlinked final component."""
    try:
        absolute = Path(path) if Path(path).is_absolute() \
            else Path.cwd() / Path(path)
        return any(a.is_symlink() for a in absolute.parents)
    except (OSError, TypeError, ValueError):
        return True


def _read_regular_capped(path, cap: int = 65536) -> str | None:
    """A regular file's text, capped: None when missing, a
    symlink/FIFO/device/dir (read_text on a FIFO blocks the
    watcher forever; a symlink reads its target as a fresh
    heartbeat), or oversized.  Never raises."""
    import stat as _stat

    try:
        if type(cap) is not int or not 0 < cap <= 10_000_000:
            return None
        if _under_symlinked_ancestor(path):
            return None
        if not _stat.S_ISREG(os.lstat(path).st_mode):
            return None
        fd = os.open(path, os.O_RDONLY
                     | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0))
        try:
            info = os.fstat(fd)
            if not _stat.S_ISREG(info.st_mode) \
                    or info.st_nlink > 1:
                # Hardlinked heartbeat/marker is its victim's
                # other name, not this loop's evidence.
                return None
            data = os.read(fd, cap + 1)
        finally:
            os.close(fd)
    except (OSError, TypeError, ValueError):
        return None
    if len(data) > cap:
        return None
    return data.decode("utf-8-sig", errors="replace")


def _read_regular_capped_stat(path, cap: int = 65536):
    """(text, mtime) from one open, or None: the heartbeat
    watcher cross-checks content stamp against file mtime, so
    both evidences must come from the same inode snapshot."""
    import stat as _stat

    try:
        if type(cap) is not int or not 0 < cap <= 10_000_000:
            return None
        if _under_symlinked_ancestor(path):
            return None
        if not _stat.S_ISREG(os.lstat(path).st_mode):
            return None
        fd = os.open(path, os.O_RDONLY
                     | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0))
        try:
            info = os.fstat(fd)
            if not _stat.S_ISREG(info.st_mode) \
                    or info.st_nlink > 1:
                return None
            data = os.read(fd, cap + 1)
            mtime = info.st_mtime
        finally:
            os.close(fd)
    except (OSError, TypeError, ValueError):
        return None
    if len(data) > cap:
        return None
    return data.decode("utf-8-sig", errors="replace"), mtime


def _append_regular(path, text: str) -> bool:
    """Append to a REGULAR file only, never through a symlink
    and never into a FIFO/device (opening one blocks forever).
    A missing file is created; anything else is refused."""
    import stat as _stat

    if type(text) is not str:
        return False
    try:
        if _under_symlinked_ancestor(path):
            return False
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            mode = None
        if mode is not None and not _stat.S_ISREG(mode):
            return False
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND
                     | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0), 0o644)
        try:
            info = os.fstat(fd)
            if not _stat.S_ISREG(info.st_mode) \
                    or info.st_nlink > 1:
                # A hardlinked outbox is its victim's other
                # name: appending writes through into it.
                return False
            data = memoryview(text.encode("utf-8", "replace"))
            while data:
                written = os.write(fd, data)
                if written <= 0:
                    return False
                data = data[written:]
        finally:
            os.close(fd)
        return True
    except (OSError, TypeError, ValueError):
        return False


def _write_regular(path, text: str) -> bool:
    """Truncate-write a REGULAR file only (same refusal shape
    as _append_regular: symlink/FIFO/device never written)."""
    import stat as _stat

    if type(text) is not str:
        return False
    try:
        if _under_symlinked_ancestor(path):
            return False
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            mode = None
        if mode is not None and not _stat.S_ISREG(mode):
            return False
        # No O_TRUNC at open: a hardlinked marker is its
        # victim's other name, and truncating first destroyed
        # the victim before any check could run.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT
                     | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0), 0o644)
        try:
            info = os.fstat(fd)
            if not _stat.S_ISREG(info.st_mode) \
                    or info.st_nlink > 1:
                return False
            os.ftruncate(fd, 0)
            data = memoryview(text.encode("utf-8", "replace"))
            while data:
                # Partial write tore the armed marker.
                written = os.write(fd, data)
                if written <= 0:
                    return False
                data = data[written:]
        finally:
            os.close(fd)
        return True
    except (OSError, TypeError, ValueError):
        return False


def _coerce_dt(value):
    """A real datetime in UTC, or None.  Naive reads as UTC
    (bar stamps are UTC in this system); junk is absent, never
    a TypeError into the live loop."""
    if not isinstance(value, datetime):
        return None
    try:
        # Rebuild an exact datetime from fields read once: a
        # subclass with lying tzinfo/comparisons must not
        # crash or poison the loop it watches.
        exact = datetime(value.year, value.month, value.day,
                         value.hour, value.minute, value.second,
                         value.microsecond, tzinfo=value.tzinfo)
        if exact.tzinfo is None:
            return exact.replace(tzinfo=timezone.utc)
        return exact.astimezone(timezone.utc)
    except Exception:  # noqa: BLE001 - junk stamp is absent
        return None


@dataclass
class WatchdogConfig:
    # bar staleness: halt entries if no new bar within this many
    # timeframe-multiples (H1 -> 3h default)
    staleness_bars: int = 3
    timeframe_seconds: int = 3600
    # heartbeat: touched every loop; external watcher alarms if older
    # than this (seconds)
    heartbeat_path: Path | None = None
    heartbeat_stale_s: int = 300
    # dead-man's: alert text sent on unclean death (via outbox)
    deadman_outbox: Path | None = None

    def __post_init__(self):
        self.staleness_bars = _positive_finite(self.staleness_bars, 3)
        self.timeframe_seconds = _positive_finite(
            self.timeframe_seconds, 3600)
        self.heartbeat_stale_s = _positive_finite(
            self.heartbeat_stale_s, 300)
        self.heartbeat_path = _path_or_none(self.heartbeat_path)
        self.deadman_outbox = _path_or_none(self.deadman_outbox)

    @property
    def staleness_limit_s(self) -> float:
        # Re-validated at use: a mutated config must not re-arm
        # the NaN-limit fail-open after construction.
        limit = (_positive_finite(self.staleness_bars, 3)
                 * _positive_finite(self.timeframe_seconds, 3600))
        return limit if limit >= 1e-6 else 3 * 3600.0


class FeedWatchdog:
    """Tracks feed health across loop iterations."""

    def __init__(self, cfg: WatchdogConfig | None = None,
                 on_alert=None) -> None:
        self.cfg = cfg
        self.on_alert = on_alert  # callable(str) -> None
        self.last_bar_time: datetime | None = None
        self._future_poison_at: datetime | None = None
        self.stale_halted = False
        self.checks = 0
        self.stale_trips = 0

    @property
    def cfg(self) -> WatchdogConfig:
        return self._cfg

    @cfg.setter
    def cfg(self, value) -> None:
        # A mutated junk cfg must not crash the loop it watches
        # (attribute access on a string raised in note_bar).
        # A subclass is snapshotted into an exact config read
        # once: a lying getter flipping timeframe_seconds
        # between validation and use smuggled a huge staleness
        # limit past every check.
        if type(value) is WatchdogConfig:
            self._cfg = value
        elif isinstance(value, WatchdogConfig):
            try:
                self._cfg = WatchdogConfig(
                    staleness_bars=value.staleness_bars,
                    timeframe_seconds=value.timeframe_seconds,
                    heartbeat_path=value.heartbeat_path,
                    heartbeat_stale_s=value.heartbeat_stale_s,
                    deadman_outbox=value.deadman_outbox)
            except Exception:  # noqa: BLE001 - junk cfg
                self._cfg = WatchdogConfig()
        else:
            self._cfg = WatchdogConfig()

    # ------------------------------------------------------------ bars
    def note_bar(self, bar_time: datetime) -> None:
        """Record a fresh bar.  Returns to healthy if we were halted.

        Junk stamps are absent.  A bar stamped implausibly far in
        the future (clock poison / unconverted server time) is
        refused: accepted, it would push the staleness horizon
        out by the same offset and the halt could not fire while
        the feed was dead.  One timeframe of skew is tolerated.
        Recovery clears the halt only when the arriving bar is
        itself inside the staleness limit — a lagging feed
        resuming with old bars must not re-enable entries."""
        bar = _coerce_dt(bar_time)
        if bar is None:
            return
        now = datetime.now(timezone.utc)
        skew = timedelta(seconds=_positive_finite(
            self.cfg.timeframe_seconds, 3600))
        if bar > now + skew:
            # Refused as a baseline, but remembered: a feed
            # sending ONLY future bars has no baseline and
            # would otherwise read healthy forever.
            self._future_poison_at = now
            return
        self._future_poison_at = None
        last = _coerce_dt(self.last_bar_time)
        if last is not None and bar <= last:
            return  # not a new bar
        self.last_bar_time = bar
        if self.stale_halted and (
                (now - bar).total_seconds()
                <= self.cfg.staleness_limit_s):
            self.stale_halted = False
            self._alert(f"FEED RECOVERED: new bar {bar.isoformat()} — "
                        f"entries re-enabled")

    def check_staleness(self, now: datetime | None = None) -> bool:
        """True if entries are allowed.  Halts + alerts on staleness."""
        _restore_pin14()
        if _PHRASE_HALTED_PIN14(self):
            return False
        now = _coerce_dt(now) or datetime.now(timezone.utc)
        self.checks = self.checks + 1 \
            if type(self.checks) is int else 1
        # Exec5: poison halt aged out into entries-allowed on a
        # dead feed; it clears only on a sane bar (note_bar).
        if self._future_poison_at is not None:
            if not self.stale_halted:
                self.stale_halted = True
                self.stale_trips = self.stale_trips + 1 \
                    if type(self.stale_trips) is int else 1
                self._alert(
                    "FEED STALE: bars stamped implausibly in "
                    "the future (clock poison) — new entries "
                    "HALTED")
            return False
        if self.last_bar_time is None:
            return True  # no baseline yet
        last = _coerce_dt(self.last_bar_time)
        if last is None:
            # A baseline existed and is now unreadable (junk
            # mutation/corruption): reading it as "no baseline
            # yet" allowed entries on a dead feed forever.
            if not self.stale_halted:
                self.stale_halted = True
                self.stale_trips = self.stale_trips + 1 \
                    if type(self.stale_trips) is int else 1
                self._alert(
                    "FEED STALE: bar baseline unreadable "
                    f"({type(self.last_bar_time).__name__}) — "
                    "new entries HALTED")
            return False
        age_s = (now - last).total_seconds()
        limit_s = self.cfg.staleness_limit_s
        # A last bar far in the future is clock poison, not
        # freshness: negative age beyond one timeframe halts too.
        future_poison = age_s < -_positive_finite(
            self.cfg.timeframe_seconds, 3600)
        if (age_s > limit_s or future_poison) \
                and not self.stale_halted:
            self.stale_halted = True
            self.stale_trips = self.stale_trips + 1 \
                if type(self.stale_trips) is int else 1
            detail = (f"last bar stamped {-age_s/3600:.1f}h in "
                      f"the future (clock poison)"
                      if future_poison else
                      f"no new bar for {age_s/3600:.1f}h")
            self._alert(
                f"FEED STALE: {detail} "
                f"(limit {_positive_finite(self.cfg.staleness_bars, 3)}x "
                f"timeframe) — "
                f"new entries HALTED")
            return False
        return not self.stale_halted

    def _phrase_halted(self) -> bool:
        # Config twin phrase dissent (config12a):
        # cfg.note="do not trade" beside a healthy feed
        # allowed entries.  Literal vocab, negations stand.
        try:
            stored = object.__getattribute__(
                self.cfg, "__dict__")
        except Exception:  # noqa: BLE001
            return False
        if type(stored) is not dict:
            return False
        from .mt5_config import _twin_dissent13
        for key, value in list(dict.items(stored)):
            if key not in ("staleness_bars",
                           "timeframe_seconds",
                           "heartbeat_path",
                           "heartbeat_stale_s",
                           "deadman_outbox"):
                # Encoded/confusable/bool-dress twin
                # (config13a) beside a healthy feed.
                _dis, _pause, _rc, _pc = _twin_dissent13(
                    key, value, demo_only=True)
                if _dis:
                    return True
            if key in ("staleness_bars",
                       "timeframe_seconds",
                       "heartbeat_path",
                       "heartbeat_stale_s",
                       "deadman_outbox"):
                continue
            texts = []
            if isinstance(value, str):
                texts = [str.__str__(value)]
            elif isinstance(value, (list, tuple, set,
                                    frozenset)):
                texts = [str.__str__(x) for x in value
                         if isinstance(x, str)]
            for text in texts:
                words = " ".join(re.findall(
                    r"[a-z0-9]+",
                    text.casefold().replace(
                        "n't", " not")))
                padded = f" {words} "
                for safe in ("not demo only",
                             "live trading is not off",
                             "kill switch off", "not paused",
                             "not halted",
                             "do not stand down"):
                    padded = padded.replace(
                        f" {safe} ", " ")
                if any(f" {phrase} " in padded
                       for phrase in (
                           "do not trade", "stand down",
                           "live trading is off",
                           "trading is paused",
                           "trading is halted", "no trading",
                           "kill switch on", "manual only",
                           "no new orders", "orders off",
                           # Fresh halt phrases (exec14c).
                           "halt all trading",
                           "entries are off", "no entries",
                           "freeze trading",
                           "do not open positions",
                           "trading is frozen")):
                    return True
            if value is True and type(key) is str and \
                    re.sub(r"[^a-z]", "", key.casefold()) \
                    in ("standdown", "manualonly",
                        "donottrade", "paused",
                        "killswitch"):
                return True
        return False

    @property
    def entries_allowed(self) -> bool:
        _restore_pin14()
        return not self.stale_halted \
            and not _PHRASE_HALTED_PIN14(self)

    # ------------------------------------------------------------ heartbeat
    def beat(self) -> None:
        """Touch the heartbeat file (call every loop).  Never
        raises: a heartbeat path that is a directory or sits
        under a file must not kill the loop it watches.  Atomic
        tmp+replace so the external watcher never reads a torn
        stamp and reads the loop as unknown."""
        p = _creatable(_path_or_none(self.cfg.heartbeat_path))
        if p is None or _under_symlinked_ancestor(p):
            return
        # Fd-pinned publish (exec13c): the direct
        # mkstemp(dir=parent)+os.replace(tmp, p) path let a
        # parent swapped for a symlink between the ancestor
        # check and the replace publish the heartbeat into
        # the link target.  Walk the parent by dir_fd with
        # O_NOFOLLOW, create the tmp in that pinned dir, and
        # renameat inside it.  (Resurrection behaviour is
        # untouched; this is publish hygiene only.)
        if os.name == "posix" and hasattr(os, "O_NOFOLLOW"):
            dir_fd = None
            tmp_name = None
            try:
                absolute = p if p.is_absolute() \
                    else Path.cwd() / p
                dir_fd = os.open(
                    "/", os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0))
                for part in absolute.parent.parts[1:]:
                    try:
                        nxt = os.open(
                            part, os.O_RDONLY
                            | getattr(os, "O_DIRECTORY", 0)
                            | os.O_NOFOLLOW, dir_fd=dir_fd)
                    except FileNotFoundError:
                        os.mkdir(part, 0o755, dir_fd=dir_fd)
                        nxt = os.open(
                            part, os.O_RDONLY
                            | getattr(os, "O_DIRECTORY", 0)
                            | os.O_NOFOLLOW, dir_fd=dir_fd)
                    os.close(dir_fd)
                    dir_fd = nxt
                for _attempt in range(64):
                    tmp_name = (
                        safe_tmp_prefix(p.name)
                        + os.urandom(6).hex() + ".tmp")
                    try:
                        fd = os.open(
                            tmp_name,
                            os.O_WRONLY | os.O_CREAT
                            | os.O_EXCL | os.O_NOFOLLOW,
                            0o644, dir_fd=dir_fd)
                        break
                    except FileExistsError:
                        continue
                else:
                    return
                try:
                    data = memoryview(datetime.now(
                        timezone.utc).isoformat().encode())
                    while data:
                        written = os.write(fd, data)
                        if written <= 0:
                            raise OSError("short heartbeat write")
                        data = data[written:]
                finally:
                    os.close(fd)
                os.replace(tmp_name, p.name,
                           src_dir_fd=dir_fd,
                           dst_dir_fd=dir_fd)
                tmp_name = None
            except OSError:
                pass
            finally:
                if tmp_name is not None and dir_fd is not None:
                    try:
                        os.unlink(tmp_name, dir_fd=dir_fd)
                    except OSError:
                        pass
                if dir_fd is not None:
                    try:
                        os.close(dir_fd)
                    except OSError:
                        pass
            return
        tmp = None
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(
                prefix=safe_tmp_prefix(p.name), suffix=".tmp",
                dir=str(p.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(datetime.now(timezone.utc).isoformat())
            os.replace(tmp, p)
            tmp = None
        except OSError:
            pass
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    @staticmethod
    def heartbeat_age_s(path: Path) -> float | None:
        """How stale the heartbeat is (for the external watcher)."""
        p = _path_or_none(path)
        if p is None:
            return None
        got = _read_regular_capped_stat(p)
        if got is None:
            return None
        text, mtime = got
        try:
            ts = _coerce_dt(datetime.fromisoformat(text.strip()))
        except Exception:
            return None
        if ts is None:
            return None
        now = datetime.now(timezone.utc)
        age = (now - ts).total_seconds()
        # A heartbeat stamped far in the future would read
        # fresh for that whole offset even if the loop is dead:
        # clock poison is unknown, never fresh.  Small skew
        # clamps to zero.
        if age < -60:
            return None
        # beat() writes content and mtime together: fresh
        # content over an old mtime is a copied/forged stamp
        # over a dead loop.  Age is the OLDER evidence; a
        # future mtime is clock poison, unknown.
        mtime_age = now.timestamp() - mtime
        if mtime_age < -60:
            return None
        return max(age, mtime_age, 0.0)

    # ------------------------------------------------------------ dead-man
    def arm_deadman(self) -> None:
        """Write the armed marker.  On clean shutdown call
        :meth:`disarm_deadman`; if the marker is still armed on the
        next start, the previous loop died uncleanly."""
        outbox = _path_or_none(self.cfg.deadman_outbox)
        if outbox is None:
            return
        marker = _creatable(Path(str(outbox) + ".armed"))
        if marker is None or _under_symlinked_ancestor(marker):
            return  # never mkdir through a link into its target
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            _write_regular(
                marker, datetime.now(timezone.utc).isoformat())
        except OSError:
            pass  # arming must never kill the loop it watches

    def disarm_deadman(self, reason: str = "clean shutdown") -> None:
        outbox = _path_or_none(self.cfg.deadman_outbox)
        if outbox is None:
            return
        marker = _creatable(Path(str(outbox) + ".armed"))
        try:
            if marker is not None \
                    and not _under_symlinked_ancestor(marker):
                marker.unlink(missing_ok=True)
        except OSError:
            pass  # a stuck marker reads as unclean death, loud
        # the "dying" alert: silence must always mean something
        if type(reason) is not str:
            try:
                reason = str(reason)
            except Exception:  # noqa: BLE001 - junk reason
                reason = "clean shutdown"
        self._alert(f"RUNNER STOPPED ({reason[:200]}) — this is "
                    f"the clean-shutdown notice.  If you didn't "
                    f"stop it, investigate.")

    def check_previous_death(self) -> bool:
        """True if the previous loop died without disarming.  Call on
        startup; alerts if so."""
        outbox = _path_or_none(self.cfg.deadman_outbox)
        if outbox is None:
            return False
        marker = _creatable(Path(str(outbox) + ".armed"))
        if marker is None:
            return False
        if os.path.lexists(marker):
            text = _read_regular_capped(marker)
            ts = (text.strip()[:120] if text else "") or "unknown"
            self._alert(f"DEAD-MAN: previous loop died uncleanly "
                        f"(armed {ts}) — check logs before trusting state")
            return True
        return False

    # ------------------------------------------------------------ internals
    def _alert(self, text: str) -> None:
        if type(text) is not str:
            try:
                text = str(text)
            except Exception:  # noqa: BLE001 - junk alert
                text = ""
        # Marker/evidence text carried ANSI/Cf into the outbox
        # and console, forging alert lines visually.
        text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "",
                      text[:4000])
        text = re.sub(r"\x1b.", "", text)
        text = "".join(
            ch if unicodedata.category(ch) != "Cf" else " "
            for ch in text)
        # Twin/encoded/bare/fresh dress (exec14c) first:
        # enclosed/entity/base85 labels, bare JWT/IBAN
        # shapes and fresh phrases leaked past the regex.
        from .mt5_config import _redact_encoded_label13
        text = _redact_encoded_label13(text)
        # Credential values never ride an alert into the
        # outbox/Telegram (underscore names included:
        # GS_MT5_PASSWORD= has no word boundary before
        # PASSWORD).
        text = re.sub(
            r"(?i)(token|secret|password|passwd|pwd"
            r"|api[_-]?key|credential|auth)"
            r"(?:[_-]?(?:key|token|secret|value))?"
            r"(\s*[:=]\s*|\s+)\S+", r"\1=***", text)
        text = re.sub(r"(?i)\bBearer\s+\S+", "Bearer ***", text)
        text = re.sub(r"(://[^/\s:@]+):[^/\s@]+@",
                      r"\1:***@", text)
        text = " ".join(text.splitlines())[:1000]
        if self.on_alert is not None:
            try:
                self.on_alert(text)
            except Exception:
                pass
            finally:
                # Callback rebinding (exec14c): an alert
                # callback rebinding the phrase judge must
                # not disarm the halt.
                _restore_pin14()
        # outbox fallback: the alert must survive sender failure
        outbox = _creatable(_path_or_none(self.cfg.deadman_outbox))
        if outbox is not None \
                and not _under_symlinked_ancestor(outbox):
            try:
                p = outbox
                p.parent.mkdir(parents=True, exist_ok=True)
                _append_regular(
                    p, f"{datetime.now(timezone.utc).isoformat()} "
                       f"{text}\n")
            except Exception:
                pass


# Callback pin (exec14c): an alert callback rebinding
# FeedWatchdog._phrase_halted must not disarm the halt.
_PHRASE_HALTED_PIN14 = FeedWatchdog._phrase_halted


def _restore_pin14() -> None:
    if FeedWatchdog.__dict__.get(
            "_phrase_halted") is not _PHRASE_HALTED_PIN14:
        FeedWatchdog._phrase_halted = _PHRASE_HALTED_PIN14
