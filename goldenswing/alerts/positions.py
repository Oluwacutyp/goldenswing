"""Position-lifecycle notifications for the live manager.

A real desk narrates its positions: fills, partial banks, stop moves to
breakeven / profit-lock, and closes with PnL + R.  ``_LiveManager`` calls
into :class:`PositionNotifier`; the notifier formats and sends.  Routine
chatter is silent (``disable_notification``); closes buzz — the outcome
is what the human is waiting for.  Mined from the v18 bot's
``notify_trade_update`` (per-action semantics), minus its ML confetti.
"""
from __future__ import annotations

import re

from .model import (
    MAX_MONEY,
    MAX_R,
    bounded_number,
    direction_value,
    exact_int,
    exact_str,
    neutralise_verdict_line,
    phrase_dissent,
    price_number,
    redact_alert_secrets,
    send_failure_detail,
    single_line_text,
)
from .narrator import _redact16_text
from .telegram import TelegramSender


def _fmt(x: float) -> str:
    """A positive sane price or unknown (1e308 never formats).
    A small real price keeps enough precision to not read as
    a fabricated 0.0."""
    f = price_number(x)
    if f is None:
        return "unknown"
    if f < 0.00005:
        return f"{f:.4g}"       # never a fabricated "0."
    if f < 0.05:
        return f"{f:.4f}".rstrip("0").rstrip(".")
    return f"{f:,.1f}"


def _arrow(direction, long: str, short: str) -> str:
    side = direction_value(direction)
    if side == 1:
        return long
    if side == -1:
        return short
    return "• UNKNOWN"


def _lots(x) -> str:
    # Foreign-scale volume (shares/units) is not lots
    # (tg11c: 100000 units wore "100000.00 lots" FILLED).
    f = bounded_number(x, 1000.0)
    if f is None or f <= 0:
        return "unknown"
    if f < 0.00005:
        return f"{f:.4g}"
    if f < 0.005:
        return f"{f:.4f}".rstrip("0").rstrip(".")
    shown = f"{f:.2f}"
    # Never round across the 0.01 minimum lot (tg10c:
    # 0.0051 lots wore "0.01 lots").
    if (float(shown) >= 0.01) != (f >= 0.01) or (
            f < 0.1 and abs(float(shown) - f) > 0.001):
        return f"{f:.4f}".rstrip("0").rstrip(".")
    return shown


def _pnl(x) -> str:
    f = bounded_number(x, MAX_MONEY)
    if f is None:
        return "PnL unknown"
    # Sub-cent PnL carries no sign (tg8c: "PnL +0.00" wore
    # the money-bag icon over a breakeven close).
    return "PnL 0.00" if abs(f) < 0.005 else f"PnL {f:+.2f}"


_SECRET_LABEL_RE = re.compile(
    # Labelled values in every dress (tg9c: authorization /
    # cookie / session_id / chat+owner id, leet keyword,
    # percent-encoded separator all rendered verbatim).
    r"(?i)\b(?:access[\s_-]?token|api[\s_-]?key|"
    r"secret[\s_-]?key|private[\s_-]?key|token|t0ken|"
    r"secret|s3cret|password|p4ssword|passwd|auth|"
    r"authorization|credential|cookie|"
    r"session[\s_-]?id|chat[\s_-]?id|owner[\s_-]?id|"
    r"mirror[\s_-]?id|account[\s_-]?id|passcode|iban|cvv|"
    r"otp|seed[\s_-]?phrase|recovery[\s_-]?phrase|"
    r"account[\s_-]?number|card[\s_-]?number)"
    r"\s*(?:[:=]|%3[dD]|\bis\b|\s)\s*"
    r"(?:basic\s+|bearer\s+)?\S+"
    r"|\bBearer\s*:?\s*\S+"
    r"|\b\d{5,}:[A-Za-z0-9_-]{20,}\b"
    r"|\b(?:gh[pousr]_|github_pat_|sk_live_|sk_test_|"
    r"sk-proj-|sk-|glpat-|xai-|hf_|npm_|pypi-|dop_v1_|"
    r"xox[baprs]-)[A-Za-z0-9_-]{8,}\b"
    r"|\bSG\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\bAIza[A-Za-z0-9_-]{20,}\b"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}\b"
    r"|://[^\s/@:]+:[^\s/@]+@"
    r"|-{3,}BEGIN [A-Z ]*PRIVATE KEY-{3,}")


#: Phrase secrets (tg13c): one-token redaction left the
#: tail of "password is correct horse battery" /
#: "wallet seed: alpha bravo" in a label, and 2fa/mfa/
#: auth/one-time code labels rode whole.
_PHRASE_SECRET_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_-])"
    r"((?:recovery|seed|secret|private|backup|wallet|pass)"
    r"[\s_-]phrase|wallet[\s_-]seed|seed[\s_-]words"
    r"|passphrase|password|passcode|pass[\s_-]code"
    r"|mnemonic"
    r"|(?:2fa|mfa|auth|one[\s_-]time|verification|security"
    r"|login|backup|recovery|reset|access|totp)[\s_-]code"
    r"|authorization)"
    r"(\s+(?:is|was)\s+|\s*[:=]\s*|\s+-\s+)"
    r"(?!(?:count|hint|reset|expired|changed|required"
    r"|incorrect|invalid|missing|empty|not|never|policy"
    r"|length|strength|manager|field|prompt|entry|screen"
    r"|format|valid|check)\b)"
    r"(?:(?:basic|bearer|digest)\s+)?[^\n;|]+")


def _redact_label(text: str, _regex=_SECRET_LABEL_RE,
                  _redact=redact_alert_secrets,
                  _phrase=_PHRASE_SECRET_RE) -> str:
    """Credential-shaped fragments in a data label are
    redacted, never rendered to the lifecycle surface
    (tg8c: a close reason carried its token verbatim)."""
    # tg10c dress: pwd/session labels, encoded separators,
    # fullwidth/small-caps label spellings.
    text = _redact16_text(text)
    text = _phrase.sub(r"\1\2<redacted>", text)
    return _redact16_text(
        _redact(_regex.sub("<redacted>", text)))


def _label_dissent(*values, _phrase=phrase_dissent) -> bool:
    """Phrase dissent in a lifecycle label (tg13c): an
    instrument/alert reading "order was not filled" /
    "mirror only" / "broker rejected it" beside a FILLED
    or CLOSED head is a second truth -- the event is
    unproven, never a proven claim over its own dissent."""
    return any(_phrase(exact_str(value) or "")
               for value in values)


_LEET_FOLD = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
    "7": "t", "@": "a", "$": "s", "l": "i", "|": "i"})
_VERDICT_SKELETONS = frozenset(
    word.translate(_LEET_FOLD) for word in (
        "take", "takes", "taken", "filled", "fills",
        "execute", "executed", "executing", "entered",
        "closed", "closes", "long", "longs", "short",
        "shorts", "buy", "buys", "sell", "sells", "live",
        "signal", "signals", "skipped", "blocked"))


def _dressed_verdict(text: str) -> bool:
    """A verdict head in leet/spaced/dotted/encoded dress
    (tg9c: "T4KE" / "T A K E" / "T.A.K.E" / "%54AKE" as the
    instrument rode beside the real direction)."""
    import html as _html
    import unicodedata
    from urllib.parse import unquote
    folded = text
    for _ in range(3):
        decoded = unquote(_html.unescape(folded))
        if decoded == folded:
            break
        folded = decoded
    folded = unicodedata.normalize("NFKD", folded).casefold()
    folded = "".join(
        ch for ch in folded
        if not unicodedata.category(ch).startswith("M"))
    tokens = [tok.translate(_LEET_FOLD)
              for tok in re.findall(r"[a-z0-9@$|]+", folded)]
    if not tokens:
        return False
    if tokens[0] in _VERDICT_SKELETONS or tokens[:2] == [
            "not", "taken".translate(_LEET_FOLD)]:
        return True
    # Compound/reversed dress (tg10c: TAKELONG / EKAT).
    complements = {c.translate(_LEET_FOLD) for c in (
        "filled", "long", "short", "now", "live", "trade")}
    if len(tokens) > 1 and (
            tokens[0][::-1] in _VERDICT_SKELETONS
            and tokens[1] in complements):
        return True
    if any(tokens[0] == head + comp
           for head in _VERDICT_SKELETONS
           for comp in complements):
        return True
    singles = []
    for tok in tokens:
        if len(tok) != 1:
            break
        singles.append(tok)
    return "".join(singles) in _VERDICT_SKELETONS


def _label(value, limit: int = 64,
           _redact_fn=_redact_label,
           _neutralise=neutralise_verdict_line) -> str:
    """Text field as one sanitized line (no injected fake lines,
    no junk reprs)."""
    # Redact BEFORE truncation (tg9c: truncating first left a
    # partial secret riding at the label boundary), and a
    # label opening as a verdict ("✅ TAKE filled" as the
    # instrument, any dress) is demoted to a note, never a
    # fill claim riding beside the real direction (tg8c).
    # tg16c: redact dressed labels before single-line
    # cleaning respells their alphabet (backtick -> ').
    _raw = exact_str(value)
    if _raw is not None:
        value = _redact16_text(_raw)
    text = _redact_fn(
        single_line_text(value, "unknown", 4096))
    text = _neutralise(text)
    if _dressed_verdict(text) \
            and not text.startswith("note:"):
        text = f"note: {text}"
    if len(text) > limit:
        cut = text[:limit - 1]
        # Never reveal a partial token at the cut (tg9c).
        if cut and not cut[-1].isspace() \
                and not text[limit - 1].isspace() \
                and " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        text = cut.rstrip() + "…" if limit > 1 else "…"
    return text or "unknown"


def _ticket(value) -> str:
    ticket = exact_int(value)
    return str(ticket) if ticket is not None and ticket > 0 \
        else "unknown"


def _count(value) -> str:
    count = exact_int(value)
    return str(count) if count is not None and count >= 0 \
        else "unknown"


def _r_text(r: float) -> str:
    """Signed R that never rounds across an integer
    (tg13c: 0.996R wore +1.00R on a close, the trail
    shape of tg11c in the close formatter) or across
    the 1.50R floor (tg15c: 1.4999R wore +1.50R, the
    pass it did not earn)."""
    if abs(r) < 0.005:
        return "0.00R"
    shown = f"{r:+.2f}"
    for prec in (3, 4, 5, 6, 8, 10):
        parsed = float(shown)
        if int(parsed) == int(r) and all(
                (abs(parsed) >= floor) == (abs(r) >= floor)
                and not (abs(parsed) == floor
                         and abs(r) != floor)
                for floor in (1.0, 1.5)):
            break
        shown = f"{r:+.{prec}f}"
    return shown + "R"


class PositionNotifier:
    """Formats position events and sends them via a TelegramSender.

    ``sender`` may be None (dry-run / tests) — events are then formatted
    and returned but not sent, so the manager never depends on Telegram
    being up to manage the position.
    """

    def __init__(self, sender: TelegramSender | None = None):
        send_text = getattr(sender, "send_text", None) \
            if sender is not None else None
        if sender is not None and not callable(send_text):
            raise TypeError("sender has no callable send_text")
        self.sender = sender
        # Snapshot the bound verb (tg6a): mutating .sender (or a
        # flipping send_text property) after construction once
        # rerouted lifecycle notices to a different sender than
        # the one validated here.
        self._send_text = send_text

    def _send(self, text: str, *, silent: bool) -> str:
        if self._send_text is None:
            return text
        try:
            res = self._send_text(text, silent=silent)
        except Exception as exc:  # noqa: BLE001 — notify never breaks
            try:
                detail = single_line_text(
                    f"{type(exc).__name__}: {exc}", "unknown", 300)
            except Exception:  # noqa: BLE001 — tg7c: an exception
                detail = type(exc).__name__  # whose __str__ raises
            return (f"{text}\n[send failed: "
                    f"{_redact_label(detail)}]")
        # One contract (model.send_failure_detail): a sender
        # returning None reported nothing and counts delivered;
        # only delivered-is-True or None avoids the failure note.
        detail = send_failure_detail(res)
        if detail is None:
            return text
        return (f"{text}\n[send failed: "
                f"{_redact_label(detail)}]")

    # ------------------------------------------------------------------ #
    def on_fill(self, *, ticket: int, alert_id: str, direction: int,
                fill_price: float, volume: float, stop: float,
                instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲ LONG", "▼ SHORT")
        # A wrong-side (or at-entry) stop is not a protective
        # stop: it reads unknown, never presented as placed.
        side = direction_value(direction)
        fill = price_number(fill_price)
        stop_v = price_number(stop)
        if side is None or fill is None or stop_v is None or (
                stop_v >= fill if side == 1 else stop_v <= fill):
            stop_v = None
        # Entry/stop that round to the same 1dp figure are
        # shown at the precision that separates them (tg8c:
        # entry 2650.04 / stop 2649.96 both read 2,650.0, a
        # stop apparently AT entry).
        if fill is not None and stop_v is not None \
                and _fmt(fill) == _fmt(stop_v) and fill != stop_v:
            entry_txt = f"{fill:,.2f}"
            stop_txt = f"{stop_v:,.2f}"
        else:
            entry_txt = _fmt(fill_price)
            stop_txt = _fmt(stop_v) \
                if stop_v is not None else "unknown"
        # An event whose ticket/direction/entry/volume are
        # all unproven is not a fill claim (tg9c).
        proven = side is not None and fill is not None \
            and _ticket(ticket) != "unknown" \
            and _lots(volume) != "unknown" \
            and not _label_dissent(instrument, alert_id)
        head = "🎯 FILLED" if proven else "⚠️ UNPROVEN FILL"
        text = (
            f"{head} {arrow} {_label(instrument)}\n"
            f"ticket {_ticket(ticket)} · alert {_label(alert_id)}\n"
            f"entry {entry_txt} · {_lots(volume)} lots\n"
            f"stop {stop_txt}")
        return self._send(text, silent=True)

    def on_partial(self, *, ticket: int, direction: int,
                   fill_price: float, volume_closed: float,
                   pnl_money: float | None,
                   instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲", "▼")
        pnl_s = _pnl(pnl_money)
        proven = direction_value(direction) is not None \
            and _ticket(ticket) != "unknown" \
            and price_number(fill_price) is not None \
            and _lots(volume_closed) != "unknown" \
            and not _label_dissent(instrument)
        head = "🔔 PARTIAL" if proven else "⚠️ UNPROVEN BANK"
        text = (
            f"{head} {arrow} {_label(instrument)} "
            f"(ticket {_ticket(ticket)})\n"
            f"banked {_lots(volume_closed)} lots @ {_fmt(fill_price)} · "
            f"{pnl_s}")
        return self._send(text, silent=True)

    def on_breakeven(self, *, ticket: int, direction: int,
                     instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲", "▼")
        proven = direction_value(direction) is not None \
            and _ticket(ticket) != "unknown" \
            and not _label_dissent(instrument)
        if proven:
            text = (f"🛡️ BREAKEVEN {arrow} {_label(instrument)} "
                    f"(ticket {_ticket(ticket)})\n"
                    "stop moved to entry — risk off")
        else:
            text = (f"⚠️ UNPROVEN STOP MOVE {arrow} "
                    f"{_label(instrument)} "
                    f"(ticket {_ticket(ticket)})\n"
                    "breakeven unproven — ticket/direction "
                    "unknown")
        return self._send(text, silent=True)

    def on_trail(self, *, ticket: int, direction: int, new_stop: float,
                 locked_r: float, instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲", "▼")
        _lr = bounded_number(locked_r, MAX_R)
        if _lr is not None and _lr < 0:
            _lr = None          # negative "locked" R is unknown
        proven = direction_value(direction) is not None \
            and _ticket(ticket) != "unknown" \
            and price_number(new_stop) is not None \
            and not _label_dissent(instrument)
        head = "🔒 TRAIL" if proven else "⚠️ UNPROVEN STOP MOVE"
        # Never round across 1R/1.50R (tg11c/tg15c).
        _lr_txt = "unknown R"
        if _lr is not None:
            _lr_txt = _r_text(_lr).lstrip("+")
        text = (f"{head} {arrow} {_label(instrument)} "
                f"(ticket {_ticket(ticket)})\n"
                f"stop → {_fmt(new_stop)} · locking "
                + _lr_txt)
        return self._send(text, silent=True)

    def on_close(self, *, ticket: int, direction: int, exit_price: float,
                 reason: str, pnl_money: float | None, r_net: float,
                 hold_bars: int, instrument: str = "XAUUSD",
                 _phrase=phrase_dissent) -> str:
        arrow = _arrow(direction, "▲", "▼")
        _p = bounded_number(pnl_money, MAX_MONEY)
        icon = ("⚪" if _p is None or abs(_p) < 0.005
                else "💰" if _p > 0 else "💸")
        _reason = exact_str(reason) or ""
        # Plain-English phrase dissent (tg12c): a close whose
        # own reason says the order was not filled / broker
        # rejected it / mirror only is not a proven exit
        # beside a money-bag PnL -- unproven, named.
        _refused = _phrase(_reason)
        # Reason synonyms are the same claim (tg11c: "TP" /
        # "target_hit" beside a loss, "SL" beside a win).
        _reason_key = _reason.strip().lower().replace(
            "-", "_").replace(" ", "_")
        _tp_reasons = ("tp", "target", "take_profit",
                       "target_hit", "profit_target")
        _sl_reasons = ("sl", "stop_loss", "stop_hit",
                       "stopped_out")
        if _refused:
            reason_txt = "exit reason unproven (not taken)"
        elif _reason_key in _tp_reasons and (
                _p is None or _p < 0.005):
            # A target claim beside a loss/breakeven is
            # incoherent (tg10c): reason unproven, never
            # "tp @ ..." over a red close.
            reason_txt = "exit reason unproven"
        elif _reason_key in _sl_reasons and (
                _p is None or _p > -0.005):
            reason_txt = "exit reason unproven"
        else:
            reason_txt = {"stop": "stopped",
                          "trail": "trailed stop",
                          "timeout": "time stop",
                          "tp": "target hit",
                          "target": "target hit",
                          "take_profit": "target hit",
                          "target_hit": "target hit",
                          "profit_target": "target hit",
                          "sl": "stopped",
                          "stop_loss": "stopped",
                          "stop_hit": "stopped",
                          "stopped_out": "stopped"}.get(
                              _reason_key,
                              # Unknown reason is data at line
                              # start (tg7c): it cannot open
                              # as TAKE.
                              neutralise_verdict_line(
                                  _label(reason)))
        pnl_s = _pnl(pnl_money)
        _r = bounded_number(r_net, MAX_R)
        if _r is not None and _p is not None and (
                # Sub-cent on both sides is one breakeven
                # (tg9c); sub-cent beside a real magnitude, or
                # opposite real signs, contradict: R unknown.
                (abs(_p) < 0.005) != (abs(_r) < 0.005)
                or (abs(_p) >= 0.005 and abs(_r) >= 0.005
                    and (_p > 0) != (_r > 0))):
            _r = None       # PnL/R sign contradiction: R unknown
        proven = direction_value(direction) is not None \
            and _ticket(ticket) != "unknown" \
            and price_number(exit_price) is not None \
            and not _refused \
            and not _label_dissent(instrument)
        if not proven:
            icon = "⚠️"
        head = "CLOSED" if proven else "UNPROVEN EXIT"
        text = (
            f"{icon} {head} {arrow} {_label(instrument)} "
            f"(ticket {_ticket(ticket)})\n"
            f"{reason_txt} @ {_fmt(exit_price)} · {pnl_s}"
            + (f" · {_r_text(_r)}"
               if _r is not None else " · R unknown")
            + f" · held {_count(hold_bars)} bars")
        # closes buzz — the outcome is what the human waits for
        return self._send(text, silent=False)

    def on_broker_close(self, *, ticket: int, alert_id: str,
                        instrument: str = "XAUUSD") -> str:
        head = ("⚠️ POSITION GONE"
                if _ticket(ticket) != "unknown"
                and not _label_dissent(instrument, alert_id)
                else "⚠️ UNPROVEN POSITION REPORT")
        text = (
            f"{head} {_label(instrument)} "
            f"(ticket {_ticket(ticket)}, "
            f"alert {_label(alert_id)})\nclosed broker-side (SL/TP in the terminal) "
            f"— outcome is in the terminal history, not the journal")
        return self._send(text, silent=False)
