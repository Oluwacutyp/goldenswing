"""Live pages for long Telegram command results (owner order 2026-12-04).

A result too long for one Telegram message used to fall back to
fresh split messages — /status dumped 7–9 messages into the chat.
A live-page view keeps it to ONE message that edits in place: page 0
is a compact hub (title + one key line per picked section + one
button per section), later pages are the sections themselves, and a
section longer than one message paginates into several pages of the
same message.  Taps carry the command (``mt5:page:<command>:<page>``)
and re-render the command fresh — no page state is kept anywhere, so
a tap works after a restart and always shows fresh data.

Splitting reuses :func:`goldenswing.alerts.markup._is_header` — the
same predicate :func:`render_messages` packs sections by — so page
boundaries align with the renderer's own sectioning.
:func:`build_live_pages` returns ``None`` when it cannot build page
callbacks (unknown command, or a callback that would exceed
Telegram's 64-byte cap): the caller then falls back to the old
split-send shape, never silence.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..alerts.markup import (
    _clean_text,
    _is_claim_line,
    _is_header,
    render_messages,
)

_CALLBACK_PREFIX = "mt5:page:"
_CALLBACK_LIMIT = 64           # Telegram callback_data hard limit
_BUTTON_LABEL_LIMIT = 30       # section buttons stay tappable
#: A command result past this is not a page view — the caller
#: falls back to the split send (web5c: a 400k headerless text
#: built 100 cached pages and rendered for seconds).
_MAX_TEXT_CHARS = 262144
_MAX_PAGES = 128
_TITLE_LIMIT = 128
#: The command rides every button's callback_data and a tap
#: re-renders it: only a plain command + simple args may ride
#: (a colon breaks the ``mt5:page:<command>:<n>`` parse, an
#: ``=`` embeds a secret assignment in the payload).
_COMMAND_RE = re.compile(
    r"^/[A-Za-z][A-Za-z0-9_]{0,31}"
    r"(?: [A-Za-z0-9][A-Za-z0-9._+\-]{0,31}){0,2}$")


def _exact_str(value) -> str | None:
    """The underlying text of a str (subclass overrides of
    split/strip/__str__ never get to lie or raise — web5c)."""
    if not isinstance(value, str):
        return None
    return str.__str__(value)

#: Hub picks per command (base name -> section-title substrings, in
#: order): the key lines the owner reads first on the hub.  Commands
#: without an entry get the first line of every section instead.
#: /status shows the condensed hub only (owner order 2026-12-07):
#: Feed, Engine, Open Positions, Today, Live Setup (why no trades),
#: Health.  The Live Setup first line is the why-no-trades answer.
HUB_PICKS = {
    "/status": ("Feed", "Engine", "Open Positions",
                "Today (trading day)", "Live Setup", "Health"),
}


@dataclass
class LivePage:
    """One message of a live-page view: rendered HTML + keyboard."""

    html: str
    title: str                    # nav title (section title / "hub")
    reply_markup: dict | None = None


@dataclass
class _Section:
    title: str                    # header line, e.g. "📡 Feed"
    body: str                     # lines after the header, joined


def split_sections(text: str) -> list[_Section]:
    """Split plain text on section headers (the renderer's predicate).

    Section 0 is the document title (its header + any lines before
    the next header); a text with no headers is one section with an
    empty title.  Mirrors :func:`render_messages` grouping: a header
    line starts a new section only when the current one is non-empty.
    """
    text = _exact_str(text)
    if text is None or len(text) > _MAX_TEXT_CHARS:
        return []
    groups: list[list[str]] = []
    current: list[str] = []
    for line in text.split("\n"):
        if _is_header(line) and current:
            groups.append(current)
            current = []
        current.append(line)
    if current:
        groups.append(current)
    out: list[_Section] = []
    for group in groups:
        if group and _is_header(group[0]):
            out.append(_Section(group[0], "\n".join(group[1:])))
        else:
            out.append(_Section("", "\n".join(group)))
    return out


def _first_line(body: str) -> str:
    for line in body.split("\n"):
        if line.strip():
            return line
    return ""


def _is_dissent_line(line: str) -> bool:
    stripped = line.strip()
    if _is_claim_line(stripped):
        return True
    lowered = stripped.lower()
    return any(word in lowered for word in (
        "not taken", "halt", "blocked", "refused",
        "skipped", "unproven", "rejected"))


def _key_lines(body: str) -> list[str]:
    """First line plus the first dissent line (tg11c: a
    clean first line hid the NOT TAKEN under it on the hub,
    and a duplicate clean twin hid its dissenting twin)."""
    out = []
    first = _first_line(body)
    if first:
        out.append(first)
    for line in body.split("\n"):
        if line.strip() and line != first \
                and _is_dissent_line(line):
            out.append(line)
            break
    return out


def _fit_one_part(lines: list[str]) -> str | None:
    """Join lines to one rendered part, dropping the longest
    droppable line until it fits (or None when even the bare frame
    cannot fit — the caller falls back to the split send).  The
    first (title) and last (footer) lines are never dropped."""
    while True:
        text = "\n".join(lines)
        if len(render_messages(text)) == 1:
            return text
        # Dissent lines are never dropped to fit (tg11c);
        # if they alone cannot fit, no page view — the
        # caller falls back to the lossless split send.
        droppable = [i for i in range(1, len(lines) - 1)
                     if lines[i].strip()
                     and not _is_dissent_line(lines[i])]
        if not droppable:
            return None
        longest = max(droppable, key=lambda i: len(lines[i]))
        lines = [ln for j, ln in enumerate(lines) if j != longest]


def _page_callback(command: str, page: int) -> str | None:
    if not isinstance(command, str) or isinstance(page, bool) \
            or not isinstance(page, int):
        return None
    # Stored int wins (tg11c: an int subclass __format__
    # forged "0:/execute" into the callback route).
    page = int.__int__(page)
    if page < 0:
        return None
    data = f"{_CALLBACK_PREFIX}{command}:{page}"
    try:
        if len(data.encode("utf-8")) > _CALLBACK_LIMIT:
            return None
    except UnicodeEncodeError:
        return None
    if _clean_text(data) != data:
        return None
    return data


def _section_rows(command: str, sections: list[_Section],
                  first_page: dict[int, int]) -> list | None:
    """One button per section (2 per row); None when any callback
    would exceed the cap."""
    rows: list = []
    row: list = []
    seen_labels: dict[str, int] = {}
    for idx, sec in enumerate(sections[1:], start=1):
        # Labels are cleaned (tg5c): a surrogate/control in a
        # section title once rode into the button and made
        # Telegram refuse the whole edit.
        label = " ".join(_clean_text(sec.title).split()) \
            or f"Section {idx}"
        if len(label) > _BUTTON_LABEL_LIMIT:
            label = label[:_BUTTON_LABEL_LIMIT - 1].rstrip() + "…"
        # Duplicate section twins get distinct buttons
        # (tg11c: two identical "Feed" buttons, one hiding
        # the dissenting twin).
        seen_labels[label] = seen_labels.get(label, 0) + 1
        if seen_labels[label] > 1:
            suffix = f" ({seen_labels[label]})"
            label = label[:_BUTTON_LABEL_LIMIT
                          - len(suffix)].rstrip() + suffix
        data = _page_callback(command, first_page[idx])
        if data is None:
            return None
        row.append({"text": label, "callback_data": data})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return rows


def _has_refresh(rows: list) -> bool:
    return any(b.get("callback_data") == "mt5:refresh"
               for row in rows for b in row)


def _nav_buttons(command: str, page: int, last: int) -> list | None:
    """Prev / Hub / Next row for a section page (page 0 is the hub,
    so it has no nav row); None when a callback would exceed the
    cap.  Page 1 shows Hub instead of Prev (both go to page 0)."""
    if page == 0:
        return []
    row: list = []
    if page > 1:
        data = _page_callback(command, page - 1)
        if data is None:
            return None
        row.append({"text": "‹ Prev", "callback_data": data})
    data = _page_callback(command, 0)
    if data is None:
        return None
    row.append({"text": "« Hub", "callback_data": data})
    if page < last:
        data = _page_callback(command, page + 1)
        if data is None:
            return None
        row.append({"text": "Next ›", "callback_data": data})
    return [row]


def _pages_valid(pages) -> bool:
    """Every page is one sendable HTML part with a valid grid."""
    from ..alerts.telegram import _markup_json
    for page in pages:
        if not isinstance(page.html, str) or not page.html \
                or len(page.html) > 4096:
            return False
        if page.reply_markup is not None and \
                _markup_json(page.reply_markup) is None:
            return False
    return bool(pages)


def _bounded_title(value: str) -> str:
    title = " ".join(_clean_text(value).split())
    return title[:_TITLE_LIMIT]


def _exact_base_rows(base_markup) -> list:
    """Base keyboard rows as exact dicts/lists/strings.

    A lying dict/list/str subclass in the base markup crashed
    the build or smuggled values past _markup_json; a base
    button carrying our own ``mt5:page:`` route is a forged
    navigation button and never rides (web5c)."""
    from ..alerts.telegram import _markup_json
    if not isinstance(base_markup, dict) or not base_markup:
        return []
    try:
        exact = {}
        for key in dict.keys(base_markup):
            if not isinstance(key, str):
                return []
            name = str.__str__(key)
            if name in exact:
                return []   # duplicate-key twin (tg11c)
            exact[name] = dict.__getitem__(base_markup, key)
        if set(exact) - {"inline_keyboard"}:
            return []  # unknown top-level keys drop, as before
        raw_rows = exact.get("inline_keyboard")
        if not isinstance(raw_rows, list):
            return []
        rows = []
        for i in range(list.__len__(raw_rows)):
            raw_row = list.__getitem__(raw_rows, i)
            if not isinstance(raw_row, list):
                return []
            row = []
            for j in range(list.__len__(raw_row)):
                btn = list.__getitem__(raw_row, j)
                if not isinstance(btn, dict):
                    return []
                exact_btn = {}
                for k in dict.keys(btn):
                    if not isinstance(k, str):
                        return []
                    name = str.__str__(k)
                    if name in exact_btn:
                        return []   # duplicate-key twin
                    v = dict.__getitem__(btn, k)
                    exact_btn[name] = (
                        str.__str__(v) if isinstance(v, str) else v)
                callback = exact_btn.get("callback_data")
                if isinstance(callback, str) and callback.startswith(
                        _CALLBACK_PREFIX):
                    continue  # forged page route: never rides
                row.append(exact_btn)
            if row:
                rows.append(row)
    except Exception:  # noqa: BLE001 — junk markup drops
        return []
    if not rows or _markup_json(
            {"inline_keyboard": rows}) is None:
        return []
    return rows


def build_live_pages(text: str, *, command: str,
                     base_markup: dict | None = None,
                     ) -> list[LivePage] | None:
    """Build the live-page view for one command result.

    ``command`` is the full typed command line (``/status``,
    ``/assess all``) — page taps re-render it.  ``base_markup`` is
    the result's effective keyboard; its rows ride on every page.
    Returns ``None`` when no page view can be built (see the module
    docstring) — the caller falls back to the split send.
    """
    text = _exact_str(text)
    command = _exact_str(command)
    if text is None or command is None \
            or len(text) > _MAX_TEXT_CHARS:
        return None
    command = command.strip()
    if not _COMMAND_RE.fullmatch(command) or not text.strip() \
            or _clean_text(command) != command:
        return None
    # Base markup is validated + deep-copied (tg5c): junk rows
    # crashed the build, invalid buttons propagated to every
    # page (refusing every edit), and shared button dicts let a
    # mutation of one page rewrite the result/cached pages.
    # Invalid base markup drops — the pages still land.
    base_rows = _exact_base_rows(base_markup)
    sections = split_sections(text)
    if not sections:
        return None
    title = _bounded_title(
        sections[0].title or _first_line(sections[0].body))

    if len(sections) < 2:
        # Headerless text: no hub, no section buttons — paginate the
        # raw rendered parts with Prev/Next only.
        parts = render_messages(text)
        if len(parts) > _MAX_PAGES:
            return None
        pages: list[LivePage] = []
        for i, part in enumerate(parts):
            rows = [[dict(b) for b in r] for r in base_rows]
            row: list = []
            if i > 0:
                data = _page_callback(command, i - 1)
                if data is None:
                    return None
                row.append({"text": "‹ Prev", "callback_data": data})
            if i < len(parts) - 1:
                data = _page_callback(command, i + 1)
                if data is None:
                    return None
                row.append({"text": "Next ›", "callback_data": data})
            if row:
                rows.append(row)
            pages.append(LivePage(
                html=part, title=title or "page",
                reply_markup={"inline_keyboard": rows} if rows else None))
        return pages if _pages_valid(pages) else None

    # Hub grid bound (tg5c): base rows + section rows (2/row) +
    # Refresh must fit the markup limits, else Telegram refuses
    # the whole hub edit — fall back to the split send instead.
    _section_rows_needed = (len(sections) - 1 + 1) // 2
    if len(base_rows) + _section_rows_needed + 1 > 32:
        return None
    # Flat section pages: hub is page 0, section pages are 1..last.
    html_pages: list[tuple[str, str]] = []  # (html, nav title)
    first_page: dict[int, int] = {}
    for idx, sec in enumerate(sections[1:], start=1):
        first_page[idx] = len(html_pages) + 1  # +1 for the hub
        sec_text = sec.title
        if sec.body.strip():
            sec_text += "\n" + sec.body
        for part in render_messages(sec_text):
            html_pages.append((part, _bounded_title(sec.title)))
            if len(html_pages) >= _MAX_PAGES:
                return None
    last = len(html_pages)

    picks = HUB_PICKS.get(command.split()[0].lower())
    if picks:
        picked: list[str] = []
        for pick in picks:
            # Every matching twin contributes (tg11c: the
            # first clean Feed hid the dissenting Feed).
            for sec in sections[1:]:
                if pick.lower() in sec.title.lower():
                    picked.extend(_key_lines(sec.body))
        if not picked:
            # A pick set that matches nothing (e.g. "/status
            # details" inheriting the /status picks) must not blank
            # the hub — fall back to key lines per section.
            picked = [ln for sec in sections[1:]
                      for ln in _key_lines(sec.body)]
    else:
        # Dissent lines from unpicked sections still ride
        # the hub (tg11c: a Risk section's NOT TAKEN was
        # dropped to fit beside clean key lines).
        picked = [ln for sec in sections[1:]
                  for ln in _key_lines(sec.body)]
    # Dissent from ANY section rides the hub, picked or
    # not (tg11c).
    for sec in sections[1:]:
        for line in sec.body.split("\n"):
            if line.strip() and _is_dissent_line(line) \
                    and line not in picked:
                picked.append(line)
    hub_text = _fit_one_part(
        [title, ""] + [ln[:1024] for ln in picked] + [
            "",
            (f"📑 {len(sections) - 1} sections — tap one to read it "
             "in place."),
        ])
    if hub_text is None:
        return None
    # The hub is HTML like every other page (tg5c): it once
    # shipped as raw plain text into parse_mode=HTML edits, so a
    # ``<b>``/``&`` in a title or key line injected markup or
    # broke the edit outright.  Fresh sends strip tags back to
    # plain for the sender's re-render (see _send_live_page).
    _hub_parts = render_messages(hub_text)
    if len(_hub_parts) != 1:
        return None
    hub_html = _hub_parts[0]
    section_rows = _section_rows(command, sections, first_page)
    if section_rows is None:
        return None

    pages = []
    hub_rows = [[dict(b) for b in r] for r in base_rows]
    hub_rows += section_rows
    if not _has_refresh(hub_rows):
        data = _page_callback(command, 0)
        if data is None:
            return None
        hub_rows.append([{"text": "🔄 Refresh", "callback_data": data}])
    pages.append(LivePage(html=hub_html, title=title or "hub",
                          reply_markup={"inline_keyboard": hub_rows}))
    for n, (html, sec_title) in enumerate(html_pages, start=1):
        rows = [[dict(b) for b in r] for r in base_rows]
        nav = _nav_buttons(command, n, last)
        if nav is None:
            return None
        rows += nav
        pages.append(LivePage(
            html=html, title=sec_title or title or "page",
            reply_markup={"inline_keyboard": rows} if rows else None))
    return pages if _pages_valid(pages) else None
