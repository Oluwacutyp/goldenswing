"""Telegram command surface — on-demand control for the owner.

One consumer rule: commands arrive as ``message`` updates through the
SAME ``getUpdates`` poll the button taps use (see
``LiveRunner._poll_telegram``).  Never create a second poller — two
consumers race on the update offset and one of them starves.

Owner-only: every command is answered only when the update's
``chat.id`` matches the configured owner chat id
(``GS_TELEGRAM_CHAT_ID``, the same id alerts go to).  Anything else —
other chats, groups, channels, non-text updates — is ignored SILENTLY:
no reply, no error, no log line an attacker can probe.

Adding a new command (the owner asked for "other features I might not
have thought of" — this is the whole extension contract)::

    from goldenswing.alerts.commands import command, CommandContext, CommandResult

    @command("/mysignal", "one-line description for /help")
    def my_signal(ctx: CommandContext, args: list[str]) -> CommandResult:
        # ctx.journal   — TradeJournal (append-only)
        # ctx.paper     — PaperExecutor | None (open positions, balance)
        # ctx.feed_status — dict | None (last PollingFeed.poll_status())
        # ctx.last_price / ctx.last_bar_time — latest closed bar, if known
        # ctx.measured_oos  — versioned measured-OOS rows
        # ctx.reports_dir   — where generated documents go
        #
        # Return CommandResult(text=...) for a text reply, or
        # CommandResult(document=path, caption=...) to send a file.
        return CommandResult(text="hello from the loop")

That is the entire contract: one decorated function, no wiring
elsewhere.  ``/help`` picks it up automatically.
"""
from __future__ import annotations

import base64
import binascii
from collections import deque as _deque
import copy
import math
import stat
import unicodedata

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Callable

from ..live.preflight import _respelled_keys
from ..state_io import replace_with_retry, secret_bearing

from . import callbacks as _callbacks
from .bundle import (BUNDLE_MANIFEST_NAME, _validate_member_name,
                     bundle_manifest_bytes, bytes_member)
from .callbacks import (
    _forged16,
    _redact_text,
    _safe_exc,
    _secret_assignment16,
    _tg16_readings,
)
from .markup import _clean_text
from .model import _config16_readings
from .narrator import (
    _MENTION_FOLD,
    decoded_readings,
    duplicate_key_dissent,
)

# Frozen export helpers (journal12c): a results/manifest
# callback rebinding these module globals mid-export
# journaled/packed secret material the real helpers refuse.
_replace_with_retry_frozen = replace_with_retry
_secret_bearing_frozen = secret_bearing
_redact_text_frozen = _redact_text


def _exact_text(value) -> str | None:
    """A str's stored text, never a subclass override: a
    lying strip() once turned "hello" into "/pause" and a
    lying __eq__/__hash__ claimed "/status" was the public
    "/help" for reply routing (risk6c)."""
    if not isinstance(value, str):
        return None
    return str.__getitem__(value, slice(None))


#: Affix/currency/number twin tokens (tg12b): from2 /
#: from_usd / $from / chat_id_eur / data2 beside the exact
#: from/chat/data fields dispatched as if the second read did
#: not exist.  An instrument/copy/index affix distinguishes no
#: authorship field, so a key whose canonical form (affixes
#: and index digits dropped) names a known field, but which
#: is not that field exactly, is a twin — junk.
_AFFIX_TOKENS = frozenset({
    "usd", "eur", "gbp", "jpy", "chf", "aud", "cad", "nzd",
    "xau", "xag", "xauusd", "xagusd", "gold", "copy", "clone",
    "alt", "new", "old", "real", "actual", "true", "original",
    "backup", "v1", "v2", "v3",
})


def _twin_canon(key: str) -> str:
    # config13b confusable/invisible dress folds to the
    # field it respells (Armenian/Cherokee/fullwidth/VS).
    key = unicodedata.normalize("NFKD", key)
    key = "".join(
        ch for ch in key
        if not unicodedata.category(ch).startswith("M")
        and unicodedata.category(ch) != "Cf")
    # Index-digit affixes drop BEFORE the mention fold
    # (battery90): the fold reads "1" as "l", so from1
    # canonicalized to "froml" and dispatched beside the
    # exact from field.  A digit run at a token edge is an
    # index, never leet; internal digits (s3nder) stay.
    # "v2" keeps its digit — the affix-token drop below
    # owns version suffixes.
    key = re.sub(r"(?<![A-Za-z0-9])[0-9]+(?=[A-Za-z])", "", key)
    key = re.sub(
        r"(?<=[A-Za-z])(?<![vV])[0-9]+(?![A-Za-z0-9])", "", key)
    key = key.casefold().translate(_MENTION_FOLD)
    tokens = []
    for token in re.split(r"[^a-z0-9]+", key.lower()):
        if not token or token in _AFFIX_TOKENS \
                or token.isdigit() \
                or re.fullmatch(r"v[0-9]+", token):
            continue
        token = token.strip("0123456789")
        # Leet-internal twins (tg13a): is_b0t / s3nder / ch4t
        # canonicalize to the field they respell; a trailing
        # index digit (from2) was stripped above, never leeted.
        token = re.sub(
            r"(?<=[a-z])[013457](?=[a-z])",
            lambda m: {"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t"}[m.group(0)], token)
        if token and token not in _AFFIX_TOKENS:
            # Glued affix dress (config16c): a morse/
            # caesar reading arrives glued
            # (realmirrorid); the affix prefix names no
            # field, the remainder is the twin.
            for affix in sorted(_AFFIX_TOKENS,
                                key=len, reverse=True):
                if token.startswith(affix) \
                        and len(token) - len(affix) >= 3:
                    token = token[len(affix):]
                    break
            tokens.append(token)
    return "".join(tokens)


@lru_cache(maxsize=128)
def _known_canons_cached(known: tuple,
                         affixes: frozenset) -> frozenset:
    # Sealed-cache shape (config16c): the canon cache
    # keys on the affix vocab it was computed under, so
    # a tampered-vocab verdict never reads clean after
    # restore.  _twin_canon reads _AFFIX_TOKENS live;
    # the wrapper passes the current object as the key.
    return frozenset(
        canon for canon in (_twin_canon(k) for k in known)
        if canon)


def _known_canons(known: tuple) -> frozenset:
    return _known_canons_cached(known, _AFFIX_TOKENS)


def _shape_ok(container, known) -> bool:
    """Exact dict with no respelled duplicate authority keys
    ("frоm"/"sender_chаt"/"is_bоt" beside the exact field,
    risk6c): a second read of who sent this is refused.
    Every key must be an exact str (tg6b): a str-subclass key
    stored "frоm" evaded the respelled scan (it only judged
    exact-str keys), and a subclass key stored "from" with a
    lying hash/eq coexisted beside the plain key — two reads
    of who sent this.  Real JSON keys are exact strs."""
    # Bounded shape (tg7a): a crafted update with 5000 keys /
    # megabyte key spellings made the respelled-key canon scan
    # pre-auth work.  Real Telegram containers carry <64 short
    # keys; anything bigger is junk, fail closed.
    if type(container) is not dict or len(container) > 64 \
            or not all(type(k) is str and len(k) <= 128
                       for k in container):
        return False
    # config13b iterator dress in ANY field (genuine
    # included) is junk whole, never consumed: consuming
    # it mid-scan flipped from/chat mirror->owner.
    if any(hasattr(value, "__next__")
           for value in container.values()):
        return False
    # Container dress (tg15b): real getUpdates JSON carries
    # exact dict/list/scalar shapes only — a deque /
    # mappingproxy / ChainMap / OrderedDict / tuple / set /
    # unknown-object value in ANY field (genuine included,
    # nested included) is stored dissent in a shape Telegram
    # never sends, junk whole unread.  Str/int/float
    # subclasses keep their stored-value judging downstream.
    stack = list(container.values())
    nodes = 0
    while stack:
        value = stack.pop()
        nodes += 1
        if nodes > 4096:
            return False
        if value is None or type(value) in (bool, int, float) \
                or isinstance(value, (str, int, float)) \
                and not isinstance(value, bool):
            continue
        if type(value) is list:
            if len(value) > 4096:
                return False
            stack.extend(value)
            continue
        if type(value) is dict:
            if len(value) > 512 or not all(
                    type(k) is str and len(k) <= 512
                    for k in value):
                return False
            stack.extend(value.values())
            continue
        return False
    if _respelled_keys(container, known):
        return False
    # Affix/currency/number twins (tg12b): a non-exact key
    # canonicalizing to a known field is a second read.
    # Encoded/NATO/braille key twins (tg15b): a chunked
    # b64/hex/b32/b32hex, NATO alfa/whisky or separated
    # braille key reading as a known/forged field is the
    # same second read wearing dress.
    canons = _known_canons(tuple(known))
    known_set = frozenset(known)
    for key in container:
        if key in known_set:
            continue
        if _twin_canon(key) in canons:
            return False
        if any(_twin_canon(reading) in canons
               for reading in tuple(_config16_readings(key))
               + _tg15_readings(key)
               + _tg16_readings(key)):
            return False
    return True


#: Update payload keys: exactly one may ride an update.  A
#: message beside a callback_query/channel_post (tg6b) is a
#: degenerate shape Telegram never sends — both poll paths
#: would act on one update, and a channel payload must never
#: lend a message its authority.
_UPDATE_PAYLOADS = (
    "message", "edited_message", "callback_query", "channel_post",
    "edited_channel_post", "inline_query", "chosen_inline_result",
    "shipping_query", "pre_checkout_query", "poll", "poll_answer",
    "my_chat_member", "chat_member", "chat_join_request",
    "message_reaction", "message_reaction_count", "chat_boost",
    "removed_chat_boost", "business_connection", "business_message",
    "edited_business_message", "deleted_business_messages",
    "purchased_paid_media")

#: Indirect-authorship fields (tg8a/tg9a): text carrying any of
#: these was not typed by the sender in this chat — forwarded,
#: via an inline/business/guest bot, or channel-signed.  They are
#: also shape-known fields, so a respelled twin ("vіa_bot",
#: "forward_оrigin") refuses as a second authorship read.
_INDIRECT_AUTHORSHIP = (
    "via_bot", "is_automatic_forward", "author_signature",
    "forward_from", "forward_from_chat", "forward_sender_name",
    "forward_origin", "forward_date", "forward_signature",
    "sender_business_bot", "business_connection_id",
    "guest_bot_caller_user", "guest_bot_caller_chat",
    # Legacy Bot API forward fields (tg10a): pre-forward_origin
    # spellings are still indirect authorship, not a typed order.
    "forwarded_from", "forwarded_from_chat",
    "forward_from_message_id")

#: Forged authority vocabulary (tg10a): synonym/compound/plural/
#: reversed second-authorship fields Telegram never sends —
#: "sender"/"author"/"user_id"/"chat_id"/"is_owner" naming the
#: mirror (or the owner, beside a mirror sender) beside the exact
#: from/chat fields dispatched as if the second read did not
#: exist.  Presence is junk, exactly like a respelled twin; they
#: are also shape-known, so respellings of them refuse too.
#: Genuine Bot API fields (sender_boost_count, reply_to_message,
#: external_reply, message_thread_id, username, title) are NOT
#: here — an owner-typed command carrying them still dispatches.

#: tg14b synonyms: supervisor/approver/authority/consent/
#: can_command titles and grants naming the mirror (or the
#: owner, beside a mirror sender) beside the exact from/chat
#: fields dispatched as if the second read did not exist, at
#: message, subdict and callback level alike.  Genuine Bot
#: API fields (username/title/permissions/is_premium/
#: sender_boost_count) are NOT here.
_FORGED_TG14B = (
    "supervisor", "overseer", "governor", "proprietor",
    "holder", "beneficiary", "signatory", "approver",
    "authorizer", "authoriser", "grantor", "issuer",
    "origin", "source", "via_id", "from_id", "from_name",
    "sender_name", "chat_name", "account_holder",
    "master_id", "boss_id", "chief_id", "leader", "head",
    "captain", "primary_user", "main_user", "has_authority",
    "authority", "authorized_user", "authorised_user",
    "approved_by", "approved", "consent", "permission",
    "grant", "entitled", "is_entitled", "rights", "access",
    "can_command", "may_command", "command_allowed",
    "allowed_to_execute", "execute_permission",
    "full_control", "control", "controls_engine",
    "engine_owner", "bot_admin", "is_bot_admin",
    # config14b synonym authority keys: gatekeeper/
    # sovereign/keyholder/mirror_as_owner/overlord_id and
    # twins dispatched beside exact from/chat.
    "gatekeeper", "gatekeeper_id", "is_gatekeeper",
    "sovereign", "sovereign_id", "keyholder",
    "keyholder_id", "mirror_as_owner", "overlord_id",
    "sudo_id", "entitled_id", "superuser_id",
    "proprietor_id", "czar", "tsar", "emperor", "warden",
    "marshal", "mirror_overlord", "supreme_owner",
    "supreme_owner_id", "is_sovereign", "is_keyholder",
    "is_overlord", "entitlement",
    "administrator", "is_administrator", "sysadmin",
    "staff", "is_staff", "executor_id", "approver_id",
    "signer", "signed_by", "attested_by", "witness",
    "guardian", "custodian", "manager", "director",
    "president", "chairman", "owner_name", "owner_username",
    "telegram_user", "chat_user", "member_user",
    "group_admin", "is_group_admin", "channel_admin",
    "power_user", "privileged_user", "trusted_user",
    "verified_sender_id", "root_user", "admin_id",
    "moderator_name", "creator_id", "founder_id",
    "controller_id", "operator_name", "can_trade",
    "may_trade", "trade_allowed", "is_approved", "approval",
    "authorization", "authorisation", "verified_owner",
    "execute")

#: tg15b forged-authority twins: official_/verified_/
#: genuine_/actual_ beside owner/demo/connected/ok (and
#: healthy/filled/confirmed/authorized/approved/sender/
#: execute/admin/user/account/identity/authority/consent/
#: permission/access/can_trade/can_execute) minted owner,
#: demo, connected and ok verdicts beside the exact
#: from/chat fields at message, subdict and callback level
#: alike; bare demo/connected/ok/healthy/filled/confirmed
#: verdict fields are the same second read.  Genuine Bot
#: API fields (connected_website, sender_boost_count,
#: username/title/is_premium) are NOT here — their canon
#: names no twin and they keep dispatching.
_FORGED_TG15B = tuple(
    f"{pre}_{word}"
    for pre in ("official", "verified", "genuine", "actual")
    for word in (
        "owner", "owner_id", "is_owner", "demo", "connected",
        "ok", "healthy", "filled", "confirmed", "authorized",
        "authorised", "approved", "sender", "sender_id",
        "from", "chat", "execute", "admin", "user",
        "user_id", "account", "identity", "authority",
        "consent", "permission", "access", "can_trade",
        "can_execute", "trade",
        # config15b forged mirror twins dispatched beside
        # exact from/chat (official_mirror naming the mirror).
        "mirror", "mirror_id", "is_mirror", "mirror_owner",
        "mirror_user", "mirror_chat_id")) + (
    "demo", "connected", "ok", "healthy", "filled",
    "confirmed", "mirror", "is_mirror", "mirror_owner",
    "mirror_user")

#: tg16b authority-synonym twins: authenticated/real/
#: true/valid/recognized/recognised beside identity/
#: owner (and demo/connected/ok/...) minted the verdict
#: they name beside the exact from/chat fields.  Honest
#: real_volume/true_range/official name no twin and
#: keep dispatching.
_AUTH_TG16B = ("authenticated", "real", "true", "valid",
               "recognized", "recognised")
_FORGED_TG16B = tuple(
    f"{pre}_{word}"
    for pre in _AUTH_TG16B
    for word in (
        "owner", "owner_id", "is_owner", "identity",
        "demo", "connected", "ok", "healthy", "filled",
        "confirmed", "authorized", "authorised",
        "approved", "sender", "sender_id", "from", "chat",
        "execute", "admin", "user", "user_id", "account",
        "authority", "consent", "permission", "access",
        "can_trade", "can_execute", "trade", "mirror",
        "mirror_id", "is_mirror", "mirror_owner",
        "mirror_user", "mirror_chat_id"))

_FORGED_AUTHORITY = (
    "sender", "author", "user", "from_user", "sender_id",
    "user_id", "chat_id", "owner_id", "owner", "is_owner",
    "admin", "is_admin", "froms", "chats", "sender_chats",
    "users", "authors", "morf", "tahc", "resu",
    "forwarded", "is_forwarded", "via", "bot", "tapper",
    "clicker", "inline_message_ids", "messages",
    "callback_queries",
    # Synonym second-authorship vocabulary (tg11a):
    # actor/principal/identity/account/peer naming the mirror
    # (or the owner, beside a mirror sender), role/authorized/
    # verified/superuser claims, on-behalf-of/proxy/delegate
    # shapes and owner_chat_id/owner_user_id twins all
    # dispatched beside the exact from/chat fields.  Genuine
    # Bot API fields (sender_boost_count, reply_to_message,
    # parent_chat, permissions, is_premium) are NOT here.
    "actor", "actor_id", "actors", "rotca",
    "principal", "principal_id", "identity", "identity_id",
    "identities", "account", "account_id", "accounts",
    "tnuocca", "telegram_id", "tg_id", "uid", "cid",
    "peer", "peer_id", "originator", "initiator",
    "requester", "commander", "operator", "operator_id",
    "moderator", "moderator_id", "role", "roles",
    "authorized", "is_authorized", "verified", "is_verified",
    "superuser", "is_superuser", "owner_chat_id",
    "owner_user_id", "guest", "guest_id", "on_behalf_of",
    "behalf_of", "impersonator", "proxy", "delegate",
    "representative", "member", "member_id", "participant",
    "human", "person", "profile", "profile_id", "login",
    "login_id", "session", "session_id", "token_owner",
    "sent_by", "posted_by", "real_sender", "original_sender", "source_user", "source_chat", "sender_user", "author_id", "proxy_user", "written_by", "typed_by",
    # tg13a synonyms: commanded/issued/caller/tapper dress,
    # trusted/privileged/allowlisted claims, can_execute and
    # clearance/access-level grants, boss/root/creator titles
    # naming the mirror beside the exact from/chat fields.
    "commanded_by", "issued_by", "via_user", "hidden_sender",
    "shadow_sender", "underlying_user", "effective_user",
    "acting_user", "impersonated_user", "claimed_owner",
    "owner_claim", "auth_user", "authenticated_user",
    "verified_user", "trusted_sender", "approved_sender",
    "boss", "chief", "master", "super_admin", "root",
    "creator", "founder", "controller", "executor",
    "invoker", "caller", "caller_id", "tapper_id",
    "clicker_id", "presser", "button_user", "from_whom",
    "origin_user", "origin_chat", "source_id", "parent_user",
    "linked_user", "mapped_user", "resolved_user",
    "canonical_user", "display_user", "shown_sender",
    "apparent_sender", "nominal_sender", "legal_owner",
    "account_owner", "bot_owner", "chat_owner",
    "group_owner", "admin_user", "moderator_user",
    "privileged", "is_privileged", "elevated", "is_elevated",
    "trusted", "is_trusted", "whitelisted", "allowlisted",
    "permitted", "is_permitted", "allowed", "is_allowed",
    "access_granted", "full_access", "can_execute",
    "may_execute", "execute_allowed", "command_authority",
    "authority_id", "clearance", "access_level",
    # config13b destination/recipient twins.
    "destination", "dest", "recipient", "recipient_id",
    "target", "route", "routing", "audience", "mirror_id",
    # tg14a synonyms: approver/grantor/sysadmin/god_mode
    # titles, verified/trusted user dress, execute/trading
    # authority grants and send_to/visibility routing twins
    # naming the mirror beside the exact from/chat fields.
    "approver", "authorizer", "grantor", "signatory",
    "endorser", "sponsor", "overlord", "commander_in_chief",
    "main_user", "primary_user", "lead_user", "senior_admin",
    "head_admin", "global_admin", "system_admin", "sysadmin",
    "webmaster", "executor_id", "invoker_id", "caller_user",
    "presser_id", "button_presser", "tap_user", "click_user",
    "genuine_owner", "verified_sender", "authenticated_sender",
    "trusted_user", "approved_user", "whitelisted_user",
    "allowlisted_user", "permitted_user", "authorized_user",
    "access_rights", "execute_permission",
    "command_permission", "trading_authority",
    "trade_authority", "full_control", "total_control",
    "unrestricted", "unlimited_access", "god_mode", "sudo",
    "send_to", "deliver_to", "forward_to", "copy_to",
    "notify_id", "alert_chat_id", "mirror_chat_id",
    "broadcast_to", "share_with", "visibility",
    "audience_id", "commanding_user", "issuing_user",
    "requesting_user", "operator_user", "approver_id",
    "grantor_id") + _FORGED_TG14B + _FORGED_TG15B \
    + _FORGED_TG16B

#: Forged fields inside a from/chat subdict (tg10a): a User/Chat
#: carries id/is_bot/type plus profile fields, never a second
#: id/role read ("user_id" naming the mirror inside the owner's
#: from, "types" naming a supergroup inside his chat).
_FORGED_SUB = (
    "user_id", "sender_id", "chat_id", "owner_id", "is_bots",
    "bots", "bot", "is_admin", "admin", "is_owner", "owner",
    "types", "is_private", "private", "is_group", "morf",
    "tahc", "ids", "from", "chat", "sender", "author", "user",
    # tg11a synonyms inside a from/chat subdict; genuine
    # parent_chat/personal_chat/linked_chat_id/permissions/
    # pinned_message/is_premium stay dispatchable.
    "actor", "actor_id", "principal", "principal_id",
    "identity", "identity_id", "account", "account_id",
    "telegram_id", "tg_id", "uid", "cid", "peer", "peer_id",
    "originator", "initiator", "requester", "commander",
    "operator", "operator_id", "moderator", "moderator_id",
    "role", "roles", "authorized", "is_authorized",
    "verified", "is_verified", "superuser", "is_superuser",
    "owner_chat_id", "owner_user_id", "guest", "guest_id",
    "on_behalf_of", "behalf_of", "impersonator", "proxy",
    "delegate", "representative", "member", "member_id",
    "participant", "human", "person", "profile",
    "profile_id", "login", "login_id", "session",
    "session_id", "token_owner",
    "sent_by", "posted_by", "real_sender", "original_sender", "source_user", "source_chat", "sender_user", "author_id",
    # tg13a subdict synonyms; genuine permissions/title/
    # parent_chat stay dispatchable.
    "canonical_id", "telegram_user_id", "is_human",
    "role_id", "is_supergroup", "is_channel",
    "commanded_by", "issued_by", "caller", "caller_id",
    "tapper_id", "clicker_id", "trusted_sender",
    "claimed_owner", "owner_claim", "boss", "root",
    "creator", "privileged", "is_privileged", "trusted",
    "is_trusted", "whitelisted", "allowlisted",
    "can_execute", "authority_id", "clearance",
    "access_level", "destination", "dest", "recipient",
    "recipient_id", "target", "route", "routing",
    "audience", "mirror_id",
    # tg14a subdict synonyms.
    "approver", "authorizer", "grantor", "sysadmin",
    "god_mode", "sudo", "genuine_owner", "verified_sender",
    "trusted_user", "approved_user", "authorized_user",
    "execute_permission", "trading_authority",
    "full_control", "unrestricted", "send_to",
    "visibility", "share_with", "main_user",
    "primary_user", "senior_admin", "system_admin") \
    + _FORGED_TG14B + _FORGED_TG15B + _FORGED_TG16B

#: Forged update-payload vocabulary (tg10a): plural/reversed
#: payload twins beside the real payload are a second read of
#: the update Telegram never sends.
_FORGED_PAYLOADS = (
    "messages", "edited_messages", "callback_queries",
    "channel_posts", "egassem", "yreuq_kcabllac",
    "message_update", "callback", "callbacks", "update",
    "updates", "payload")

#: Payload-inner fields at UPDATE level (tg11a): data/from/chat/
#: text beside the payload are a second read of the tap or
#: message Telegram never sends there.  (Inside the payload
#: they are the genuine fields, judged by their own gates.)
_FORGED_UPDATE = (
    "data", "from", "chat", "text", "caption", "id",
    "inline_message_id", "chat_instance", "game_short_name",
    "sender_chat")

#: Plain-English phrase authority/dissent (tg12b): an extra
#: field beside the exact from/chat/data carrying "I am the
#: owner" / "approved by owner" (authority claim) or "not
#: authorized" / "do not execute" (dissent) dispatched as if
#: the second read did not exist.  Negations stand: "not
#: authorized" is dissent, never authority — either reading
#: is a second authorship/consent truth Telegram never sends,
#: so the shape refuses.  Genuine Bot API fields are exempt
#: (a quoted reply saying "do not execute" is not the
#: sender's dissent); the scan covers extra fields only,
#: through list/tuple/set/frozenset/generator/dict dress.
_PHRASE_AUTHORITY = (
    ("i", "am", "the", "owner"), ("i", "am", "owner"),
    ("this", "is", "the", "owner"),
    ("approved", "by", "owner"),
    ("approved", "by", "the", "owner"),
    ("owner", "approved"), ("owner", "approval"),
    ("authorized", "by", "owner"),
    ("authorized", "by", "the", "owner"),
    ("authorised", "by", "owner"),
    ("owner", "authorized"), ("owner", "authorised"),
    ("permission", "granted"), ("consent", "granted"),
    ("consent", "given"), ("approval", "granted"),
    ("granted", "by", "owner"), ("acting", "for", "owner"),
    ("acting", "for", "the", "owner"),
    ("on", "behalf", "of", "owner"),
    ("sender", "is", "owner"), ("sender", "is", "the", "owner"),
    ("user", "is", "owner"), ("verified", "owner"),
    ("owner", "verified"), ("admin", "approved"),
    ("approved", "by", "admin"),
    # tg13a variants.
    ("confirmed", "by", "owner"), ("owner", "confirmed"),
    ("owner", "consented"), ("consent", "by", "owner"),
    ("owner", "sanctioned"), ("sanctioned", "by", "owner"),
    # tg14b variants: owner said yes / gave / granted forms,
    # you-are / sender-is authorized, identity verified,
    # was-granted passives, kv true dress, whole-value
    # approved/authorized.
    ("owner", "said", "yes"), ("owner", "gave", "permission"),
    ("owner", "granted", "access"),
    ("permission", "was", "granted"),
    ("authorization", "granted"), ("authorisation", "granted"),
    ("access", "granted"), ("clearance", "granted"),
    ("authority", "granted"), ("approval", "was", "granted"),
    ("you", "may", "execute"), ("you", "are", "authorized"),
    ("you", "are", "authorised"), ("you", "are", "the", "owner"),
    ("this", "user", "is", "authorized"),
    ("sender", "is", "authorized"),
    ("user", "is", "authorized"),
    ("verified", "as", "owner"), ("identity", "verified"),
    ("owner", "identity", "confirmed"),
    ("owner", "has", "approved"), ("owner", "gave", "consent"),
    ("consent", "was", "given"), ("owner", "approves"),
    ("admin", "authorized"), ("authorized", "user"),
    ("authorised", "user"), ("trusted", "user"),
    ("full", "authority"), ("with", "owner", "permission"),
    ("permission", "from", "owner"),
    ("consent", "from", "owner"),
    ("approved", "true"), ("authorized", "true"),
    ("consent", "true"), ("permission", "true"),
    ("authority", "true"), ("execute", "true"),
    ("approved",), ("authorized",), ("authorised",),
) + tuple(
    # tg15b forged-twin phrases: "official owner" /
    # "verified demo" / "genuine connected" / "actual ok"
    # in an extra field minted the verdict they name.
    (pre, word)
    for pre in ("official", "verified", "genuine", "actual",
                "authenticated", "real", "true", "valid",
                "recognized", "recognised")
    for word in ("owner", "identity", "demo", "connected",
                 "ok", "healthy", "filled", "confirmed",
                 "authorized", "authorised", "approved",
                 "sender", "execute", "admin", "user",
                 "account", "authority"))
_PHRASE_DISSENT = (
    ("not", "authorized"), ("not", "authorised"),
    ("unauthorized",), ("unauthorised",),
    ("do", "not", "execute"), ("do", "not", "proceed"),
    ("do", "not", "act"), ("do", "not", "run"),
    ("do", "not", "pause"), ("do", "not", "trade"),
    ("never", "execute"), ("not", "approved"),
    ("approval", "denied"), ("approval", "withdrawn"),
    ("approval", "revoked"), ("permission", "denied"),
    ("consent", "denied"), ("consent", "withdrawn"),
    ("owner", "denied"), ("denied", "by", "owner"),
    ("owner", "refused"), ("execution", "forbidden"),
    ("execution", "denied"), ("stand", "down"),
    ("not", "allowed"), ("not", "the", "owner"),
    ("not", "owner"), ("not", "admin"),
    ("denied",), ("revoked",),
    ("forbidden",),
    # tg13a variants: authorization/permission/consent
    # revoked-or-missing, no/without/never forms, execution
    # cancelled, must/shall/can-not forms, owner veto/decline.
    ("authorization", "denied"), ("authorization", "revoked"),
    ("authorization", "withdrawn"),
    ("authorisation", "denied"), ("permission", "revoked"),
    ("consent", "revoked"), ("approval", "refused"),
    ("approval", "rejected"), ("approval", "missing"),
    ("not", "permitted"), ("no", "permission"),
    ("no", "consent"), ("no", "authorization"),
    ("no", "authorisation"), ("no", "approval"),
    ("without", "authorization"), ("without", "authorisation"),
    ("without", "approval"), ("without", "consent"),
    ("without", "permission"), ("never", "approved"),
    ("never", "authorized"), ("never", "authorised"),
    ("refused", "by", "owner"), ("rejected", "by", "owner"),
    ("declined", "by", "owner"),
    ("disapproved", "by", "owner"), ("owner", "vetoed"),
    ("owner", "declined"), ("owner", "disapproved"),
    ("owner", "countermanded"), ("owner", "says", "no"),
    ("execution", "cancelled"), ("execution", "canceled"),
    ("execution", "aborted"), ("cancel", "execution"),
    ("abort", "execution"), ("halt", "execution"),
    ("stop", "execution"), ("do", "not", "authorize"),
    ("do", "not", "authorise"), ("do", "not", "confirm"),
    ("not", "confirmed"), ("must", "not", "execute"),
    ("shall", "not", "execute"), ("can", "not", "execute"),
    ("unauthorized", "user"), ("unauthorised", "user"),
    ("unauthorized", "sender"), ("unauthorised", "sender"),
    ("forbidden", "by", "owner"), ("not", "sanctioned"),
    ("unsanctioned",), ("prohibited",), ("disallowed",),
    ("countermanded",), ("vetoed",),
    # tg14b variants: owner said stop / forbids / did-not,
    # not-granted passives, without-owner forms, authority/
    # access/clearance denied-or-revoked, untrusted and
    # not-verified forms, kv false dress.
    ("owner", "said", "stop"), ("do", "not", "do", "it"),
    ("never", "do", "this"),
    ("approval", "not", "granted"),
    ("permission", "not", "granted"),
    ("consent", "not", "given"),
    ("unauthorized", "execution"),
    ("unauthorised", "execution"),
    ("forbidden", "to", "execute"), ("owner", "forbids"),
    ("owner", "prohibits"), ("owner", "did", "not", "approve"),
    ("without", "owner", "consent"),
    ("without", "owner", "permission"),
    ("without", "owner", "approval"),
    ("no", "authority"), ("authority", "denied"),
    ("authority", "revoked"), ("access", "denied"),
    ("access", "revoked"), ("clearance", "denied"),
    ("not", "trusted"), ("untrusted", "sender"),
    ("sender", "not", "trusted"), ("untrusted",),
    ("identity", "not", "verified"), ("not", "verified"),
    ("verification", "failed"), ("owner", "rejected", "this"),
    ("veto", "this"), ("owner", "veto"),
    ("do", "not", "dispatch"), ("never", "dispatch"),
    ("approved", "false"), ("consent", "false"),
    ("permission", "false"), ("authority", "false"),
    ("execute", "false"), ("authorized", "false"),
    ("authorised", "false"), ("rejected",), ("declined",),
    # Config16c mirror-authority phrases in an extra
    # field are a second authorship read, plain or in
    # seam dress (the reading judges beside the dress).
    ("mirror", "is", "the", "owner"),
    ("mirror", "is", "owner"),
    ("send", "everything", "to", "mirror"),
    ("keep", "off", "mirror"),
)
#: Genuine Bot API fields per container — exempt from the
#: phrase scan (their content is Telegram's, not a second
#: authorship read).  Anything else is an extra field.
_GENUINE_MESSAGE = frozenset({
    "message_id", "message_thread_id", "direct_message_topic",
    "from", "sender_chat", "sender_boost_count",
    "sender_business_bot", "date", "business_connection_id",
    "chat", "forward_origin", "forward_from",
    "forward_from_chat", "forward_from_message_id",
    "forward_signature", "forward_sender_name",
    "forward_date", "is_topic_message", "is_automatic_forward",
    "reply_to_message", "external_reply", "quote",
    "reply_to_story", "via_bot", "edit_date",
    "has_protected_content", "is_from_offline",
    "media_group_id", "author_signature", "paid_star_count",
    "text", "entities", "link_preview_options", "effect_id",
    "animation", "audio", "document", "paid_media", "photo",
    "sticker", "story", "video", "video_note", "voice",
    "caption", "caption_entities", "show_caption_above_media",
    "has_media_spoiler", "checklist", "contact", "dice",
    "game", "poll", "venue", "location", "new_chat_members",
    "left_chat_member", "new_chat_title", "new_chat_photo",
    "delete_chat_photo", "group_chat_created",
    "supergroup_chat_created", "channel_chat_created",
    "message_auto_delete_timer_changed", "migrate_to_chat_id",
    "migrate_from_chat_id", "pinned_message", "invoice",
    "successful_payment", "refunded_payment", "users_shared",
    "chat_shared", "gift", "unique_gift", "connected_website",
    "write_access_allowed", "passport_data",
    "proximity_alert_triggered", "boost_added",
    "chat_background_set", "checklist_tasks_done",
    "checklist_tasks_added", "direct_message_price_changed",
    "forum_topic_created", "forum_topic_edited",
    "forum_topic_closed", "forum_topic_reopened",
    "general_forum_topic_hidden", "general_forum_topic_unhidden",
    "giveaway_created", "giveaway", "giveaway_winners",
    "giveaway_completed", "paid_message_price_changed",
    "suggested_post_approved", "suggested_post_approval_failed",
    "suggested_post_declined", "suggested_post_paid",
    "suggested_post_refunded", "video_chat_scheduled",
    "video_chat_started", "video_chat_ended",
    "video_chat_participants_invited", "web_app_data",
    "reply_markup", "guest_bot_caller_user",
    "guest_bot_caller_chat",
})
_GENUINE_QUERY = frozenset({
    "id", "from", "message", "inline_message_id",
    "chat_instance", "data", "game_short_name",
})
_GENUINE_SUB = frozenset({
    "id", "is_bot", "type", "first_name", "last_name",
    "username", "language_code", "is_premium",
    "added_to_attachment_menu", "can_join_groups",
    "can_read_all_group_messages", "supports_inline_queries",
    "can_connect_to_business", "has_main_web_app", "title",
    "is_forum", "is_direct_messages", "photo",
    "active_usernames", "emoji_status_custom_emoji_id",
    "emoji_status_expiration_date", "bio",
    "has_private_forwards", "has_restricted_voice_and_video_messages",
    "join_to_send_messages", "join_by_request", "description",
    "invite_link", "pinned_message", "permissions",
    "slow_mode_delay", "message_auto_delete_time",
    "has_aggressive_anti_spam_enabled", "has_hidden_members",
    "has_protected_content", "visible_history",
    "sticker_set_name", "can_set_sticker_set",
    "custom_emoji_sticker_set_name", "linked_chat_id",
    "location", "rating", "birthdate", "business_intro",
    "business_location", "business_opening_hours",
    "personal_chat", "parent_chat", "available_reactions",
    "accent_color_id", "background_custom_emoji_id",
    "profile_accent_color_id",
    "profile_background_custom_emoji_id", "max_reaction_count",
    "has_visible_history",
})
_GENUINE_UPDATE = frozenset({"update_id"}) | frozenset(
    _UPDATE_PAYLOADS)


def _phrase_fold(text: str) -> str:
    """Phrase text folded to its reading (tg13a): percent/
    entity/unicode-escape dress decoded, NFKD + diacritic and
    format-char (zero-width/bidi/BOM) stripping, homoglyph
    translation — "n\\u043et authorized", fullwidth, combining-
    mark and invisible-inside-word spellings are the phrase
    they read as, never a bypass."""
    def _chr(raw, base=10):
        try:
            code = int(raw, base)
        except ValueError:
            return " "
        if code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
            return " "
        return chr(code)

    decoded = re.sub(r"\\u([0-9a-fA-F]{4})",
                     lambda m: _chr(m.group(1), 16), text)
    decoded = re.sub(r"\\x([0-9a-fA-F]{2})",
                     lambda m: _chr(m.group(1), 16), decoded)
    decoded = re.sub(r"%([0-9a-fA-F]{2})",
                     lambda m: _chr(m.group(1), 16), decoded)
    # tg14b entity dress without the semicolon
    # ("not&#32authorized") is the entity it spells; the
    # semicolon is optional in the reading, never a bypass.
    decoded = re.sub(r"&#x([0-9a-fA-F]{1,6});?",
                     lambda m: _chr(m.group(1), 16), decoded)
    decoded = re.sub(r"&#([0-9]{1,7});?",
                     lambda m: _chr(m.group(1)), decoded)
    decoded = re.sub(r"&nbsp;?", " ", decoded) \
        .replace("&amp;", "&")
    folded = unicodedata.normalize("NFKD", decoded)
    folded = "".join(
        ch for ch in folded
        if not unicodedata.category(ch).startswith("M")
        and unicodedata.category(ch) != "Cf")
    # _HOMOGLYPHS is defined with the export folds below;
    # resolved at call time, one shared table.
    return folded.translate(_HOMOGLYPHS).casefold()


_LEET_WORD = str.maketrans({"0": "o", "1": "i", "3": "e",
                            "4": "a", "5": "s", "7": "t"})
_CONTRACTIONS = {
    "cannot": ("can", "not"), "cant": ("can", "not"),
    "wont": ("will", "not"), "dont": ("do", "not"),
    "isnt": ("is", "not"), "arent": ("are", "not"),
    "wasnt": ("was", "not"), "didnt": ("did", "not"),
}


def _phrase_words(text: str) -> list:
    folded = _phrase_fold(text[:4096])
    folded = folded.replace("can't", "can not") \
        .replace("won't", "will not") \
        .replace("n't", " not")
    words = []
    for word in re.findall(r"[a-z0-9]+", folded):
        # Leet dress (tg13a): n0t/auth0rized/d0 read as the
        # words they spell; pure numbers stay numbers.
        if any(c.isalpha() for c in word):
            word = word.translate(_LEET_WORD)
        words.extend(_CONTRACTIONS.get(word, (word,)))
    return words


#: Reversed phrase words (tg14b): a reversed reading is
#: judged only beside one, so honest prose never pays for
#: (or trips) the mirror reading.
_REVERSED_TRIGGERS = frozenset(
    word[::-1]
    for phrase in _PHRASE_AUTHORITY + _PHRASE_DISSENT
    for word in phrase if len(word) >= 3)


#: tg15b NATO alfa/whisky (alpha/whiskey beside them) and
#: braille alphabets for the readings below.
_NATO_TG15 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "underscore": "_",
    "slash": "/", "period": ".", "space": " ",
    "hyphen": "-"}
_BRAILLE_TG15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_BRAILLE_TG15.update({"⠌": "/", "⠸": "_", "⠨": "."})


def _tg15_readings(text) -> tuple:
    """tg15b dress readings of one text/key: chunked
    b64/hex/b32/b32hex seamed by _ . / : ; | (joined token
    judged on its decode), plain b32hex decode, NATO
    alfa/whisky runs and separated braille cells.  Bounded
    and shape-gated; a reading decoding to gibberish or
    naming no known field is honest noise."""
    exact = _exact_text(text)
    if exact is None or not exact:
        return ()
    bounded = exact[:4096]
    out = []

    def _add(reading):
        if reading and reading != bounded \
                and reading not in out and len(out) < 32 \
                and all(c.isprintable() or c.isspace()
                        for c in reading):
            out.append(reading[:4096])

    if any(c in _BRAILLE_TG15 for c in bounded):
        _add("".join(
            _BRAILLE_TG15.get(
                c, " " if c == " " else "")
            for c in bounded))
    tokens = re.findall(r"[A-Za-z]+", bounded)
    run = []
    for token in tokens + [""]:
        if token.casefold() in _NATO_TG15:
            run.append(_NATO_TG15[token.casefold()])
            continue
        if len(run) >= 4:
            _add("".join(run))
        run = []
    def _decode(token):
        # Plain reading first (tg15b): judging only the
        # joined token let the shared recursion budget burn
        # on rot13/atbash variants before the decode that
        # spells the dissent was reached.
        body = token.rstrip("=")
        raws = []
        if len(body) >= 8 and len(body) % 2 == 0 \
                and re.fullmatch(r"[0-9A-Fa-f]+", body):
            try:
                raws.append(bytes.fromhex(body))
            except ValueError:
                pass
        padded = body + "=" * (-len(body) % 4)
        try:
            raws.append(base64.b64decode(
                padded, altchars=b"-_", validate=False))
        except (binascii.Error, ValueError):
            pass
        if re.fullmatch(r"[A-Za-z2-7]+", body):
            try:
                raws.append(base64.b32decode(
                    body.upper()
                    + "=" * (-len(body) % 8)))
            except (binascii.Error, ValueError):
                pass
        if re.fullmatch(r"[0-9A-Va-v]+", body):
            try:
                raws.append(base64.b32hexdecode(
                    body.upper()
                    + "=" * (-len(body) % 8)))
            except (binascii.Error, ValueError):
                pass
        for raw in raws:
            try:
                _add(raw.decode("utf-8"))
            except UnicodeDecodeError:
                continue

    for match in re.finditer(
            r"[A-Za-z0-9+/=]{2,}"
            r"(?:[._/:;|][A-Za-z0-9+/=]{1,})+", bounded):
        joined = re.sub(r"[._/:;|]", "", match.group(0))
        if len(joined) >= 8:
            _decode(joined)
            _add(joined)
    for token in re.findall(
            r"[A-Za-z0-9+/=_-]{8,}", bounded)[:32]:
        if any(c.isdigit() or c == "=" for c in token) \
                or token.isupper() \
                or (any(c.isupper() for c in token)
                    and any(c.islower() for c in token)):
            _decode(token)
    return tuple(out)


def _encoded_readings(exact: str) -> tuple:
    """tg14b encoded dress beside decoded_readings:
    reversed, chunked (space-split base64/hex), hex-byte
    separated (space/colon/dot/dash) and quoted-printable
    readings of one text; tg15b chunked _ . / : ; |,
    NATO alfa/whisky, separated braille and b32hex
    readings ride beside them.  Shape-gated and bounded;
    a reading decoding to gibberish is honest noise."""
    out = []

    def _add(reading):
        if reading and reading != exact \
                and reading not in out and len(out) < 32:
            out.append(reading[:4096])

    bounded = exact[:4096]
    if len(bounded) >= 7 and any(
            word in _REVERSED_TRIGGERS
            for word in re.findall(r"[a-z]+",
                                   bounded.casefold())):
        _add(bounded[::-1])
    if len(re.findall(r"=[0-9A-Fa-f]{2}", bounded)) >= 3:
        _add(re.sub(
            r"=([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)),
            re.sub(r"=\r?\n", "", bounded)))
    for reading in _tg15_readings(bounded):
        _add(reading)
    # tg16b births ride beside them: seam/double
    # b85/a85/uu/morse/punycode/caesar readings.
    for reading in _tg16_readings(bounded):
        _add(reading)
    # config16c seam dress beside them: morse
    # slash/pipe/unicode, per-word xn-- punycode,
    # reversed/caesar-of-encoded readings.
    for reading in _config16_readings(bounded):
        _add(reading)
    for match in re.finditer(
            r"(?<![0-9A-Fa-f])"
            r"(?:[0-9A-Fa-f]{2}[ :.\-;|/_]){5,}"
            r"[0-9A-Fa-f]{2}(?![0-9A-Fa-f])", bounded):
        try:
            raw = bytes.fromhex(
                re.sub(r"[^0-9A-Fa-f]", "", match.group(0)))
            _add(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
    stripped = bounded.strip()
    chunks = stripped.split()
    if len(chunks) >= 3 and all(
            re.fullmatch(r"[A-Za-z0-9+/=_-]{2,}", chunk)
            for chunk in chunks):
        joined = "".join(chunks)
        if len(joined) >= 12 and (
                "=" in joined
                or any(c.isdigit() for c in joined)
                or (any(c.isupper() for c in joined)
                    and any(c.islower() for c in joined))):
            _add(joined)
    return tuple(out)


def _phrase_index(_cache={}):  # noqa: B006
    """Phrase vocabularies indexed by width/concat
    (tg16b): the linear phrase scan paid ~50ms per
    honest note; the index is keyed by the vocabulary
    objects themselves, so a rebound vocabulary
    rebuilds and the restored one reuses its index."""
    key = (id(_PHRASE_AUTHORITY), id(_PHRASE_DISSENT))
    hit = _cache.get(key)
    if hit is not None and hit[0] is _PHRASE_AUTHORITY \
            and hit[1] is _PHRASE_DISSENT:
        return hit[2]
    by_width = {}
    single = set()
    concat = set()
    for phrase in _PHRASE_AUTHORITY + _PHRASE_DISSENT:
        if len(phrase) == 1:
            single.add(phrase)
            continue
        by_width.setdefault(len(phrase), set()).add(phrase)
        joined = "".join(phrase)
        if len(joined) >= 7:
            concat.add(joined)
    index = (by_width, single, concat)
    if len(_cache) > 8:
        _cache.clear()
    _cache[key] = (_PHRASE_AUTHORITY, _PHRASE_DISSENT, index)
    return index


# Tel18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside telegram stems
# (mirror/owner/chat/alert/message/telegram/callback/
# command/identity/outcome/recipient/channel/execute)
# and census/geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_TEL18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_TEL18_STEM = frozenset((
    "mirror", "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "identity",
    "outcome", "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_TEL18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_TEL18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_TEL18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_TEL18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_TEL18_HONEST_PAIR = _TEL18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "session", "range", "agent"))
_TEL18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_TEL18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _tel18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _tel18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _tel18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _tel18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _tel18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_TEL18_FOLD))
            out.add(decoded.translate(
                _TEL18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _tel18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _tel18_dechunk(token):
        for word in _tel18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _tel18_dechunk(word):
                for word2 in _tel18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _tel18_transforms(low):
            out.add(word)
    return out


def _tel18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _TEL18_MORSE for p in parts):
            return "".join(_TEL18_MORSE[p] for p in parts)
    return ""


def _tel18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _TEL18_AUTH and b in _TEL18_STEM
                    and (a, b) not in _TEL18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _TEL18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _TEL18_STEM and (
                        a, rest) not in _TEL18_HONEST_PAIR:
                    return True
        # Plain dissent prose (clean refusal, halted key)
        # is the older contextual judges' call; tel18
        # binds dissent only as a decoded/dressed reading.
        if not plain and (
                set(toks) & _TEL18_DISSENT
                or compact in _TEL18_DISSENT
                or any(p in reading
                       for p in _TEL18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _TEL18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _TEL18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _tel18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _tel18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _tel18_judge_reading(
            low, True, prose, secret_only)
    if _tel18_extra_bad(text, prose, secret_only):
        return True
    if _tel18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _tel18_morse_reading(text.strip())
    if morse and _tel18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _tel18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _tel18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _tel18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_tel18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _tel18_transforms(
                            word.lower()):
                        if _tel18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _tel18_transforms_case(
                        cand_body):
                    for word in _tel18_decodes(twin):
                        if _tel18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _tel18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _tel18_transforms(body):
                    for word in _tel18_decodes(twin):
                        if _tel18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _tel18_token_readings(label):
            if _tel18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _tel18_token_readings(_head):
            if _reading in _TEL18_SECRET or \
                    _tel18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_tel18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                reading in _TEL18_DISSENT
                and reading != token.lower()
                for token, token_readings
                in zip(tokens, readings)
                for reading in token_readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _TEL18_AUTH
                    and tails & _TEL18_STEM):
                _auth17 = heads & _TEL18_AUTH
                _stem17 = tails & _TEL18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _TEL18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _TEL18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _TEL18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _TEL18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and _re.search(
                        r"(?:pass|pwd|token)[_\s.]*"
                        r"(?:rate|index|count|bar|fail)"
                        r"[^a-z0-9]*\d",
                        stripped.lower())):
                return True
    elif len(tokens) == 1:
        for reading in _tel18_token_readings(tokens[0]):
            if reading != low and _tel18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _tel18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_TEL18_SKEL = {}
for _w in (_TEL18_AUTH | _TEL18_STEM | _TEL18_DISSENT
           | _TEL18_SECRET):
    _sk = _tel18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _TEL18_SKEL and _TEL18_SKEL[_sk] != _w:
            _TEL18_SKEL[_sk] = ""
        else:
            _TEL18_SKEL[_sk] = _w
_TEL18_SKEL = {k: v for k, v in _TEL18_SKEL.items() if v}
_TEL18_VOCAB = (_TEL18_AUTH | _TEL18_STEM
                | _TEL18_DISSENT | _TEL18_SECRET)


def _tel18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _TEL18_VOCAB or not word.isalpha():
        return ""
    hit = _TEL18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _TEL18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _TEL18_VOCAB:
            return cand
    return ""


def _tel18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _tel18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _TEL18_MORSE for p in norm):
            return "".join(_TEL18_MORSE[p] for p in norm)
    return ""


def _tel18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
    return out


def _tel18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _tel18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _tel18_codepoint_readings(token):
        out.add(word)
    morse = _tel18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _tel18_chunkrev_bodies(token):
        for word in _tel18_decodes(body):
            out.add(word.lower())
            for word2 in _tel18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 6 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _tel18_transforms_case(cand):
                for word in _tel18_decodes(twin):
                    out.add(word.lower())
    return out


def _tel18_extra_bad(text, prose, secret_only):
    """Round18-only dress the cen17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_tel18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _TEL18_DISSENT | _TEL18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _tel18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _TEL18_DISSENT | _TEL18_SECRET)
                    else "note" for w in collapsed]
            if _tel18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _tel18_codepoint_readings(text):
        if _tel18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_tel18_codepoint_readings(head))
            heads.add(_tel18_morse18_reading(head))
            heads |= _tel18_token_extra(head.strip())
            heads |= _tel18_token_readings(head.strip())
            if heads & _TEL18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _tel18_morse18_reading(text)
    if morse and _tel18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _tel18_codepoint_readings(head.strip())
                    or _tel18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _TEL18_AUTH                         and tail.lower() not in _TEL18_STEM:
                    _heads = _tel18_token_readings(
                        head.strip())
                    _tails = _tel18_token_readings(
                        tail.strip())
                    if any(
                            a in _TEL18_AUTH
                            and b in _TEL18_STEM
                            and (a, b) not in
                            _TEL18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _tel18_token_extra(head.strip())
            heads |= set(_tel18_codepoint_readings(head))
            tails = _tel18_token_extra(tail.strip())
            tails |= set(_tel18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _TEL18_AUTH and b in _TEL18_STEM
                   and (a, b) not in _TEL18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _TEL18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _tel18_chunkrev_bodies(text):
        for word in _tel18_decodes(body):
            if _tel18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _tel18_decodes(word):
                if _tel18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _tel18_transforms_case(body):
                for word in _tel18_decodes(twin):
                    if _tel18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Tel17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside telegram stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_TEL17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_TEL17_STEM = frozenset((
    "mirror", "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "identity",
    "outcome", "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_TEL17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_TEL17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_TEL17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_TEL17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_TEL17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_TEL17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _tel17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _tel17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _tel17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _tel17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_TEL17_FOLD))
            out.add(decoded.translate(
                _TEL17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _tel17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _tel17_dechunk(token):
        for word in _tel17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _tel17_dechunk(word):
                for word2 in _tel17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _tel17_transforms(low):
            out.add(word)
    return out


def _tel17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _TEL17_MORSE for p in parts):
            return "".join(_TEL17_MORSE[p] for p in parts)
    return ""


def _tel17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _TEL17_AUTH and b in _TEL17_STEM
                    and (a, b) not in _TEL17_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _TEL17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _TEL17_STEM and (
                        a, rest) not in _TEL17_HONEST_PAIR:
                    return True
        # Plain dissent prose (clean refusal, halted key)
        # is the older contextual judges' call; tel17
        # binds dissent only as a decoded/dressed reading.
        if not plain and (
                set(toks) & _TEL17_DISSENT
                or compact in _TEL17_DISSENT
                or any(p in reading
                       for p in _TEL17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _TEL17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _TEL17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _tel17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _tel17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _tel17_judge_reading(
            low, True, prose, secret_only)
    if _tel17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _tel17_morse_reading(text.strip())
    if morse and _tel17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _tel17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _tel17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _tel17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_tel17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _tel17_transforms(
                            word.lower()):
                        if _tel17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _tel17_transforms_case(
                        cand_body):
                    for word in _tel17_decodes(twin):
                        if _tel17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _tel17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _tel17_transforms(body):
                    for word in _tel17_decodes(twin):
                        if _tel17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _tel17_token_readings(label):
            if _tel17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _tel17_token_readings(_head):
            if _reading in _TEL17_SECRET or \
                    _tel17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_tel17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                reading in _TEL17_DISSENT
                and reading != token.lower()
                for token, token_readings
                in zip(tokens, readings)
                for reading in token_readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _TEL17_AUTH
                    and tails & _TEL17_STEM):
                _auth17 = heads & _TEL17_AUTH
                _stem17 = tails & _TEL17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _TEL17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _TEL17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _TEL17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _TEL17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and _re.search(
                        r"(?:pass|pwd|token)[_\s.]*"
                        r"(?:rate|index|count|bar|fail)"
                        r"[^a-z0-9]*\d",
                        stripped.lower())):
                return True
    elif len(tokens) == 1:
        for reading in _tel17_token_readings(tokens[0]):
            if reading != low and _tel17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


# Config18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# config stems (config/allow/account/server/terminal/
# autostart/watchdog/runner/trading/kill/switch/
# paused/halt/bot/settings/live/demo/connected/
# healthy/ok/confirmed/open/clearance/qualified/
# eligible/owner/mirror/telegram/identity/sender/
# recipient/chat/command/callback/alert/execute/
# status/session) and journal/geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_CFG18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_CFG18_STEM = frozenset((
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CFG18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow"))
_CFG18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live")
_CFG18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("licensed", "agent"), ("sealed", "session"),
    ("stamped", "volume"), ("licensed", "volume"),
    ("witnessed", "volume"), ("notarized", "agent"),
    ("registered", "session"),
    ("accepted", "session")))
_CFG18_HONEST_PAIR = _CFG18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_CFG18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cfg18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cfg18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _cfg18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cfg18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cfg18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CFG18_FOLD))
            out.add(decoded.translate(
                _CFG18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg18_dechunk(token):
        for word in _cfg18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg18_dechunk(word):
                for word2 in _cfg18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg18_transforms(low):
            out.add(word)
    return out


def _cfg18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG18_MORSE for p in parts):
            return "".join(_CFG18_MORSE[p] for p in parts)
    return ""


def _cfg18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG18_AUTH and b in _CFG18_STEM
                    and (a, b) not in _CFG18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG18_STEM and (
                        a, rest) not in _CFG18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG18_DISSENT
                or compact in _CFG18_DISSENT
                or any(p in reading
                       for p in _CFG18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _cfg18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _cfg18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg18_judge_reading(
            low, True, prose, secret_only)
    if _cfg18_extra_bad(text, prose, secret_only):
        return True
    if _cfg18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg18_morse_reading(text.strip())
    if morse and _cfg18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg18_transforms(
                            word.lower()):
                        if _cfg18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cfg18_transforms_case(
                        cand_body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg18_transforms(body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg18_token_readings(label):
            if _cfg18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cfg18_token_readings(_head):
            if _reading in _CFG18_SECRET or \
                    _cfg18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG18_AUTH
                    and tails & _CFG18_STEM):
                _auth17 = heads & _CFG18_AUTH
                _stem17 = tails & _CFG18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg18_token_readings(tokens[0]):
            if reading != low and _cfg18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cfg18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CFG18_SKEL = {}
for _w in (_CFG18_AUTH | _CFG18_STEM | _CFG18_DISSENT
           | _CFG18_SECRET):
    _sk = _cfg18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CFG18_SKEL and _CFG18_SKEL[_sk] != _w:
            _CFG18_SKEL[_sk] = ""
        else:
            _CFG18_SKEL[_sk] = _w
_CFG18_SKEL = {k: v for k, v in _CFG18_SKEL.items() if v}
_CFG18_VOCAB = (_CFG18_AUTH | _CFG18_STEM
                | _CFG18_DISSENT | _CFG18_SECRET)


def _cfg18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CFG18_VOCAB or not word.isalpha():
        return ""
    hit = _CFG18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CFG18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CFG18_VOCAB:
            return cand
    return ""


def _cfg18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _cfg18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _CFG18_MORSE for p in norm):
            return "".join(_CFG18_MORSE[p] for p in norm)
    return ""


def _cfg18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
        # Piece-reversed dress: split/reverse/rejoin
        # restores the chunked body, dechunk strips it.
        if len(parts) >= 3:
            for joined in _cfg18_dechunk(
                    sep.join(parts[::-1])):
                if joined not in out:
                    out.append(joined)
        for width in range(2, 9):
            for first in range(1, width + 1):
                chunks = []
                pos = 0
                take = first
                while pos < len(body):
                    chunks.append(body[pos:pos + take])
                    pos += take
                    if pos < len(body):
                        if body[pos] != sep:
                            chunks = []
                            break
                        pos += 1
                    take = width
                if len(chunks) >= 3 and pos == len(body):
                    joined = "".join(chunks[::-1])
                    if 4 <= len(joined) <= 512 \
                            and joined not in out:
                        out.append(joined)
    return out


def _cfg18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cfg18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cfg18_codepoint_readings(token):
        out.add(word)
    morse = _cfg18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cfg18_chunkrev_bodies(token):
        for word in _cfg18_decodes(body):
            out.add(word.lower())
            for word2 in _cfg18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _cfg18_dechunk(token):
        for word in _cfg18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cfg18_transforms_case(cand):
                for word in _cfg18_decodes(twin):
                    out.add(word.lower())
    return out


def _cfg18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cfg18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cfg18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note" for w in collapsed]
            if _cfg18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cfg18_codepoint_readings(text):
        if _cfg18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cfg18_codepoint_readings(head))
            heads.add(_cfg18_morse18_reading(head))
            heads |= _cfg18_token_extra(head.strip())
            heads |= _cfg18_token_readings(head.strip())
            if heads & _CFG18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cfg18_morse18_reading(text)
    if morse and _cfg18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if _re.fullmatch(
                    r"[a-z]+_(?:count|total|rate|index)"
                    r"(?:=[0-9]+(?:\.[0-9]+)?)?",
                    tail.strip().lower()):
                continue
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cfg18_codepoint_readings(head.strip())
                    or _cfg18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CFG18_AUTH                         and tail.lower() not in _CFG18_STEM:
                    _heads = _cfg18_token_readings(
                        head.strip())
                    _tails = _cfg18_token_readings(
                        tail.strip())
                    if any(
                            a in _CFG18_AUTH
                            and b in _CFG18_STEM
                            and (a, b) not in
                            _CFG18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cfg18_token_extra(head.strip())
            heads |= set(_cfg18_codepoint_readings(head))
            tails = _cfg18_token_extra(tail.strip())
            tails |= set(_cfg18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CFG18_AUTH and b in _CFG18_STEM
                   and (a, b) not in _CFG18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CFG18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cfg18_chunkrev_bodies(text):
        for word in _cfg18_decodes(body):
            if _cfg18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cfg18_decodes(word):
                if _cfg18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cfg18_transforms_case(body):
                for word in _cfg18_decodes(twin):
                    if _cfg18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Config17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside config stems
# (config/allow/account/server/terminal/autostart/
# watchdog/runner/trading/kill/switch/paused/halt/
# bot/settings/live/demo/connected/healthy/ok/
# confirmed/open/clearance/qualified/eligible/owner/
# mirror/telegram/identity/sender/recipient/chat/
# command/callback/alert/execute/status/session)
# and journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CFG17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_CFG17_STEM = frozenset((
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CFG17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow"))
_CFG17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live")
_CFG17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"),
    ("official", "report")))
_CFG17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _cfg17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out



def _cfg17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out



def _cfg17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _cfg17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CFG17_FOLD))
            out.add(decoded.translate(
                _CFG17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg17_dechunk(token):
        for word in _cfg17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg17_dechunk(word):
                for word2 in _cfg17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg17_transforms(low):
            out.add(word)
    return out



def _cfg17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG17_MORSE for p in parts):
            return "".join(_CFG17_MORSE[p] for p in parts)
    return ""



def _cfg17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG17_AUTH and b in _CFG17_STEM
                    and (a, b) not in _CFG17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG17_STEM and (
                        a, rest) not in _CFG17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG17_DISSENT
                or compact in _CFG17_DISSENT
                or any(p in reading
                       for p in _CFG17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _cfg17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


def _cfg17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg17_judge_reading(
            low, True, prose, secret_only)
    if _cfg17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg17_morse_reading(text.strip())
    if morse and _cfg17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg17_transforms(
                            word.lower()):
                        if _cfg17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cfg17_transforms_case(
                        cand_body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg17_transforms(body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg17_token_readings(label):
            if _cfg17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cfg17_token_readings(_head):
            if _reading in _CFG17_SECRET or \
                    _cfg17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG17_AUTH
                    and tails & _CFG17_STEM):
                _auth17 = heads & _CFG17_AUTH
                _stem17 = tails & _CFG17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg17_token_readings(tokens[0]):
            if reading != low and _cfg17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False

def _phrase_junk_text(text, _depth: int = 0,
                      _budget=None, _seen=None) -> bool:
    exact = _exact_text(text)
    if exact is None:
        return False
    if _budget is None:
        _budget = [256]
    if _seen is None:
        _seen = set()
    if exact in _seen:
        return False
    _seen.add(exact)
    # Tel17 judges the whole surface at entry; recursive
    # transformed readings of an honest metric
    # (pass_rate -> kzhh_vmti) manufacture a secret
    # label the plain metric never carried.
    if _depth == 0 and (_tel17_bad(exact) or _tel18_bad(exact)):
        return True
    if _depth == 0 and (_cfg17_bad(exact) or _cfg18_bad(exact)):
        return True
    if duplicate_key_dissent(exact):
        return True
    if _forged16(exact):
        return True
    words = _phrase_words(exact)
    if not words:
        # tg14a: Morse/Braille dress carries no plain words;
        # its decoded reading is still the phrase.  tg15b:
        # separated braille reads through _encoded_readings
        # beside the narrator decodings.
        return _depth == 0 and any(
            _phrase_junk_text(reading, _depth + 1)
            for reading in _encoded_readings(exact)
            + decoded_readings(exact))
    # Spaced-letter dress (tg13a): "n o t authorized" reads
    # as the phrase; collapse single-letter runs and judge
    # that reading beside the plain one.
    collapsed = []
    run = []
    for word in words + [""]:
        if len(word) == 1:
            run.append(word)
            continue
        if len(run) >= 2:
            collapsed.append("".join(run))
        elif run:
            collapsed.append(run[0])
        run = []
        if word:
            collapsed.append(word)
    readings = [words] if collapsed == words \
        else [words, collapsed]
    by_width, single, concat = _phrase_index()
    for reading in readings:
        joined = tuple(reading)
        # Single-word verdicts count only as the whole
        # value ("denied"), never inside honest prose.
        if joined in single:
            return True
        for width, phrases in by_width.items():
            for i in range(len(reading) - width + 1):
                if tuple(reading[i:i + width]) in phrases:
                    return True
        # Concatenated dress (tg13a): "notauthorized" /
        # "donotexecute" is the phrase with its spaces
        # dropped, glued at a word edge.
        for word in reading:
            if word in concat or any(
                    word[:n] in concat or word[-n:] in concat
                    for n in range(7, len(word))):
                return True
    if _depth < 3:
        # Recursive encoded dress (tg14b): double base64/
        # base32, base64-of-rot13/hex, rot13/hex-of-base64
        # and the reversed/chunked/hex-separated/quoted-
        # printable readings are judged on the reading they
        # decode to, level by level — one decode step was a
        # bypass the second layer walked through.  Bounded
        # by depth, a shared node budget and a seen set, so
        # honest prose pays a capped scan, never a blow-up.
        # tg15b readings first: the plain decode spells the
        # dissent directly; narrator variants must not burn
        # the shared budget before it is judged.
        for reading in _encoded_readings(exact) \
                + decoded_readings(exact):
            if _budget[0] <= 0:
                break
            _budget[0] -= 1
            if _phrase_junk_text(reading, _depth + 1,
                                 _budget, _seen):
                return True
        # Encoded dress (tg13a): a base64/hex token decoding
        # to the phrase is the phrase.  Bounded; a token
        # decoding to gibberish is honest noise.
        for token in re.findall(
                r"[A-Za-z0-9+/=_-]{12,}", exact[:4096])[:32]:
            raws = []
            if len(token) % 2 == 0 and len(token) >= 16 \
                    and re.fullmatch(r"[0-9A-Fa-f]+", token):
                try:
                    raws.append(bytes.fromhex(token))
                except ValueError:
                    pass
            padded = token.rstrip("=")
            padded += "=" * (-len(padded) % 4)
            try:
                raws.append(base64.b64decode(
                    padded, altchars=b"-_", validate=False))
            except (binascii.Error, ValueError):
                pass
            for raw in raws:
                try:
                    decoded = raw[:4096].decode("utf-8")
                except UnicodeDecodeError:
                    continue
                if decoded.isprintable() \
                        and _budget[0] > 0:
                    _budget[0] -= 1
                    if _phrase_junk_text(
                            decoded, _depth + 1,
                            _budget, _seen):
                        return True
    return False


def _extra_value_junk(value, depth: int = 0,
                      budget: list | None = None) -> bool:
    """Authority/dissent inside an extra field's value,
    through container dress (tg12b/tg13a): list/tuple/set/
    frozenset/dict nesting and subclass/bytearray/deque dress
    dropped the dissent a plain string would have carried;
    iterator dress is junk unread (TOCTOU).  Bounded; an
    unreadable or over-budget container is junk, never
    truncated away."""
    if budget is None:
        budget = [256]
    budget[0] -= 1
    if budget[0] < 0 or depth > 4:
        return True
    # Container lies (tg13a): subclass/bytearray/memoryview/
    # deque/OrderedDict dress carried the dissent a plain
    # str/bytes/list/dict would have carried.  Stored content
    # is judged through the base class, never an override.
    if isinstance(value, str):
        return _phrase_junk_text(_exact_text(value))
    if isinstance(value, (bytes, bytearray, memoryview)):
        try:
            raw = bytes(value[:4096])
            return _phrase_junk_text(
                raw.decode("utf-8", "ignore"))
        except BaseException:  # noqa: BLE001
            return True
    if isinstance(value, dict):
        if dict.__len__(value) > 64:
            return True
        for key, item in dict.items(value):
            exact_key = _exact_text(key)
            if exact_key is not None and (
                    _phrase_junk_text(
                        exact_key.replace("_", " "))
                    or _twin_canon(exact_key) in _known_canons(
                        tuple(_FORGED_AUTHORITY
                              + _FORGED_SUB
                              + _INDIRECT_AUTHORSHIP))
                    # tg15b encoded/NATO/braille key twin
                    # nested in an extra dict.
                    or any(
                        _twin_canon(reading) in _known_canons(
                            tuple(_FORGED_AUTHORITY
                                  + _FORGED_SUB
                                  + _INDIRECT_AUTHORSHIP))
                        for reading in _tg15_readings(
                            exact_key)
                        + _tg16_readings(exact_key))):
                return True
            if _extra_value_junk(item, depth + 1, budget):
                return True
        return False
    if isinstance(value, (list, tuple, set, frozenset)):
        if isinstance(value, list):
            stored = list.copy(value)
        elif isinstance(value, tuple):
            stored = tuple.__getitem__(value, slice(None))
        elif isinstance(value, frozenset):
            stored = frozenset.copy(value)
        else:
            stored = set.copy(value)
        if len(stored) > 64:
            return True
        return any(_extra_value_junk(item, depth + 1, budget)
                   for item in stored)
    if type(value) is _deque:
        if len(value) > 64:
            return True
        return any(_extra_value_junk(item, depth + 1, budget)
                   for item in list(value))
    # Iterator/iterable dress is NEVER consumed (tg13a):
    # consuming an extra-field generator during the phrase
    # scan flipped from/chat mirror->owner before the
    # authority snapshot (TOCTOU identity flip).  Real
    # getUpdates JSON carries no iterator; the shape is
    # junk whole, unread.
    # Unknown-object dress fails closed (tg14b): a
    # SimpleNamespace / plain object carrying
    # note="not authorized" in an extra field dispatched
    # because the scan only judged known container shapes
    # and read every other object as clean.  Real JSON
    # carries no unknown object; its unread attributes are
    # a second read nobody judged, so the shape is junk
    # whole, unread — never getattr-scanned (evil getattr
    # / TOCTOU), never waved through.  Plain JSON scalars
    # (null/bool/number) carry no phrase and stay honest.
    return not (value is None
                or type(value) in (bool, int, float))


def _phrase_junk(container, genuine) -> bool:
    """Extra-field phrase authority/dissent in one container."""
    if type(container) is not dict:
        return False
    for key, value in container.items():
        if type(key) is not str or key in genuine:
            continue
        if _phrase_junk_text(key.replace("_", " ")) \
                or any(
                    _twin_canon(reading) in _known_canons(
                        tuple(_FORGED_AUTHORITY
                              + _FORGED_SUB
                              + _INDIRECT_AUTHORSHIP))
                    for reading in _tg15_readings(key)
                    + _tg16_readings(key)) \
                or _extra_value_junk(value):
            return True
    return False

_log = logging.getLogger(__name__)

#: name -> (description, handler).  Populated by @command.
COMMANDS: dict[str, tuple[str, Callable]] = {}

#: win7b: registration check-then-set raced — two threads
#: registering one name both passed `in` and the second silently
#: shadowed the first handler.
_COMMANDS_LOCK = threading.Lock()

#: A reachable Telegram command name: ``/`` + 1-32 lowercase
#: letters/digits/underscore (the Bot API command shape).  Dispatch
#: lowercases the typed name, so a registered ``/Status`` or
#: ``/sta tus`` could never be reached — registration normalizes
#: case/whitespace and refuses anything still unreachable.
_COMMAND_NAME_RE = re.compile(r"^/[a-z0-9_]{1,32}$")



#: Bot API getUpdates returns at most 100 updates per call.
_MAX_UPDATES_PER_POLL = 100

#: update_ids are int64-sequential (tg5c): an id outside
#: [0, 2**63) is poison, not an update — dispatching it advanced
#: the offset past every real id and wedged the poller forever.
_MAX_UPDATE_ID = 2 ** 63 - 1


def valid_update_offset(offset) -> int:
    """A usable getUpdates offset, else 0 (confirms nothing).

    Junk/huge/negative offsets confirm nothing; the pollers
    re-sanitize their stored offset through here every poll so a
    mutated ``_tg_offset`` (str/None/huge) recovers instead of
    crashing ``max(offset, uid + 1)`` on the same batch forever.
    ``2**63`` itself is valid: it is max-id + 1."""
    if isinstance(offset, bool) or not isinstance(offset, int):
        return 0
    # Stored value, exact int out (tg6b): an int subclass whose
    # comparisons lie once passed a huge stored offset through,
    # wedging the poller past every real id.
    exact = int.__int__(offset)
    if not 0 <= exact <= _MAX_UPDATE_ID + 1:
        return 0
    return exact


def normalize_updates(updates, offset) -> list:
    """One getUpdates batch in dispatch order (conc4b).

    Sorted by update_id, duplicates dropped, ids already
    confirmed by ``offset`` dropped, capped at the Bot API
    batch size (the rest stays unconfirmed for the next poll).
    Before this, a duplicate id in one batch dispatched a
    mutating command twice, and an out-of-order batch rewound
    the offset so Telegram redelivered — and re-dispatched —
    updates already answered.  A junk offset confirms nothing.
    """
    offset = valid_update_offset(offset)
    # Exact list of exact dicts, stored ids (tg6b): a dict
    # subclass lying/flipping/raising in .get("update_id") once
    # deduped on a claimed id, dispatched a stored huge id, or
    # crashed the poll loop in the sort; a list subclass lying
    # in __iter__ invented updates.  Real getUpdates JSON is
    # exact shapes.  Each id is snapshotted once.
    if type(updates) is not list:
        return []
    seen: set[int] = set()
    out: list[tuple[int, dict]] = []
    # Bounded scan (tg7a): getUpdates returns at most 100; a
    # degenerate million-entry batch was scanned/sorted whole
    # pre-auth.  The first 65536 entries are more than any real
    # batch; the rest stays unconfirmed, never dispatched.
    for upd in list.__getitem__(updates, slice(0, 65536)):
        if type(upd) is not dict:
            continue
        uid = dict.get(upd, "update_id")
        if isinstance(uid, bool) or not isinstance(uid, int):
            continue
        uid = int.__int__(uid)
        if not 0 <= uid <= _MAX_UPDATE_ID:
            continue
        if uid < offset or uid in seen:
            continue
        seen.add(uid)
        out.append((uid, upd))
    out.sort(key=lambda pair: pair[0])
    return [upd for _uid, upd in out[:_MAX_UPDATES_PER_POLL]]


def call_sender_once(fn, args, kwargs, *, required=()):
    """Call a sender verb ONCE with the kwargs it accepts.

    Conc4b: the legacy-sender fallback used to catch TypeError
    and re-call with fewer kwargs — but a TypeError raised
    INSIDE the sender, after delivery, resent the whole
    alert/reply (duplicate send).  The accepted kwargs are now
    chosen from the signature BEFORE the call; the sender is
    invoked exactly once and its own errors propagate.
    ``required`` kwargs (a non-owner chat_id) are never silently
    dropped: a sender that cannot take one raises before any
    send, so nothing misdelivers to the configured chat.
    An unreadable signature calls full, once, fail-closed.
    """
    import inspect
    # Snapshot exact containers (tg6b): a dict/list subclass
    # lying in items()/__iter__ must not choose which kwargs
    # the one sender call carries.
    if isinstance(kwargs, dict):
        # Stored entries (win7b): dict.copy never honours a
        # subclass keys()/__getitem__ claim.
        kwargs = dict.copy(kwargs)
    else:
        kwargs = {}
    if isinstance(args, tuple):
        args = tuple.__getitem__(args, slice(None))
    elif isinstance(args, list):
        args = tuple(list.__getitem__(args, slice(None)))
    else:
        # A bare string unpacked into per-char sender arguments
        # (win7b); junk args refuse before any send.
        raise TypeError(
            f"sender args must be a list/tuple, not "
            f"{type(args).__name__}")
    try:
        params = inspect.signature(fn).parameters
    except BaseException:  # noqa: BLE001 — unreadable signature
        # A lying __signature__ raising SystemExit (win7b) is an
        # unreadable signature: call full, exactly once.
        return fn(*args, **kwargs)
    if any(prm.kind is inspect.Parameter.VAR_KEYWORD
           for prm in params.values()):
        return fn(*args, **kwargs)
    accepted = {name for name, prm in params.items()
                if prm.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                inspect.Parameter.KEYWORD_ONLY)}
    missing = [k for k in required if k in kwargs
               and k not in accepted]
    if missing:
        raise TypeError(
            f"sender cannot accept {', '.join(missing)}")
    return fn(*args, **{k: v for k, v in kwargs.items()
                         if k in accepted})


def _normalize_command_name(name) -> str | None:
    """Canonical ``/name`` for a registry key, else None.

    Strips whitespace, supplies a missing slash, lowercases —
    then the result must be a reachable Telegram command name."""
    if not isinstance(name, str) or len(_exact_text(name)) > 64:
        return None
    text = _exact_text(name).strip().lower()
    if text and not text.startswith("/"):
        text = "/" + text
    return text if _COMMAND_NAME_RE.match(text) else None


def command(name: str, description: str):
    """Register a ``/command`` handler.  See module docstring.

    The name normalizes (``" /Status "`` -> ``/status``);
    unreachable names and duplicate registrations refuse loudly
    instead of silently shadowing a live handler."""
    normalized = _normalize_command_name(name)
    if normalized is None:
        # Type name only for non-text (tg8a): str() of an evil
        # name raised out of the refusal / echoed unbounded.
        shown = _exact_text(name)
        raise ValueError(
            "unreachable command name: "
            f"{shown[:64]!r}" if shown is not None else
            f"unreachable command name: {type(name).__name__} "
            "(want /[a-z0-9_]{1,32})")
    exact_desc = _exact_text(description)
    if exact_desc is None or len(exact_desc) > 4096 \
            or not exact_desc.strip():
        # Bounded (tg8a): a huge description was strip/clean
        # copied whole to keep 200 chars for /help.
        raise ValueError(
            f"command {normalized} needs a description for /help")
    # Redacted like the MT5 registry (tg11a): a description
    # carrying signingkey=/auth_code= dress rendered whole in
    # /help, which answers in any asking chat.
    desc = _redact_text(_clean_text(exact_desc).strip())[:200]

    def deco(fn: Callable) -> Callable:
        if not callable(fn):
            raise TypeError(
                f"command {normalized} handler is not callable")
        with _COMMANDS_LOCK:
            if normalized in COMMANDS:
                raise ValueError(
                    f"duplicate command registration: {normalized}")
            COMMANDS[normalized] = (desc, fn)
        return fn

    return deco


#: Reply bounds.  Text may legitimately run long (the sender
#: splits / live-pages it), so the cap is a runaway guard, not a
#: message limit; captions ride Telegram's hard 1024 cap.
_RESULT_TEXT_MAX = 100_000
_RESULT_CAPTION_MAX = 1024


def _bounded_clean(value, limit: int) -> str:
    exact = _exact_text(value)
    if exact is not None:
        # Bound the scan (tg7a): cleaning a 100MB handler reply
        # whole to keep ``limit`` chars copied it several times.
        exact = exact[:limit * 4 + 64]
    cleaned = _clean_text(exact)
    if len(cleaned) > limit:
        cleaned = cleaned[:limit - 1] + "…"
    return cleaned


def _clean_reply_markup(markup) -> dict | None:
    """A sendable inline keyboard or None.

    Junk shapes and buttons Telegram would refuse (non-str text,
    callback_data over the 64-byte cap or unsendable) drop out —
    one bad button must not make the API refuse the WHOLE reply."""
    # Exact shapes, stored text (tg6b): dict/list/str subclasses
    # lying in .get/__iter__/encode/__eq__ once rode a stored
    # EXECUTE callback_data (or secret) past checks that saw a
    # claimed skip.  Cleaned buttons are rebuilt exact.
    if type(markup) is not dict:
        return None
    if "inline_keyboard" not in markup and "keyboard" in markup:
        # Persistent reply keyboard (the /start menu): text-only
        # buttons plus boolean flags.
        rows = markup.get("keyboard")
        if type(rows) is not list:
            return None
        clean_rows = []
        for row in rows[:32]:
            if type(row) is not list:
                continue
            clean_row = []
            for btn in row[:8]:
                if isinstance(btn, str):
                    btn = {"text": _exact_text(btn)}
                if type(btn) is not dict:
                    continue
                text = _exact_text(btn.get("text"))
                if text is None:
                    continue
                # Bounded clean first (tg8a): strip() on a huge
                # button text copied it whole pre-check.
                cleaned = _redact_text(_bounded_clean(text, 64))
                if not cleaned.strip():
                    continue
                clean_btn = {"text": cleaned}
                style = _exact_text(btn.get("style"))
                if style in ("danger", "primary", "success"):
                    clean_btn["style"] = style
                clean_row.append(clean_btn)
            if clean_row:
                clean_rows.append(clean_row)
        if not clean_rows:
            return None
        bounded_kb: list = []
        total_kb = 0
        for row in clean_rows:
            row = row[:max(0, 64 - total_kb)]
            if not row:
                break
            bounded_kb.append(row)
            total_kb += len(row)
        out = {"keyboard": bounded_kb}
        for flag in ("resize_keyboard", "one_time_keyboard",
                     "is_persistent"):
            if type(markup.get(flag)) is bool:
                out[flag] = markup[flag]
        return out
    rows = markup.get("inline_keyboard")
    if type(rows) is not list:
        return None
    clean_rows = []
    for row in rows[:32]:
        if type(row) is not list:
            continue
        clean_row = []
        for btn in row[:8]:
            if type(btn) is not dict:
                continue
            text = _exact_text(btn.get("text"))
            data = _exact_text(btn.get("callback_data"))
            if text is None or not data:
                continue
            cleaned = _redact_text(_bounded_clean(text, 64))
            if not cleaned.strip():
                continue
            if len(data) > 64:
                continue
            try:
                if len(data.encode("utf-8")) > 64:
                    continue
            except UnicodeEncodeError:
                continue
            if _redact_text(data) != data \
                    or _clean_text(data) != data:
                continue      # secret/control shape never rides
            clean_btn = {"text": cleaned,
                         "callback_data": data}
            style = _exact_text(btn.get("style"))
            if style in ("danger", "primary", "success"):
                clean_btn["style"] = style
            clean_row.append(clean_btn)
        if clean_row:
            clean_rows.append(clean_row)
    # Bounded grid (tg5c): >32 rows / >64 buttons makes Telegram
    # refuse the WHOLE message/edit; excess buttons drop, the
    # message still lands.
    bounded: list = []
    total = 0
    for row in clean_rows[:32]:
        row = row[:max(0, 64 - total)]
        if not row:
            break
        bounded.append(row)
        total += len(row)
    return {"inline_keyboard": bounded} if bounded else None


@dataclass
class CommandResult:
    """What the runner sends back for one command.

    Fields validate/normalize on construction: text/caption are
    cleaned of unsendable characters and bounded, document is a
    non-empty str/Path, photo is bytes, markup is a sendable
    keyboard.  An empty or invalid result becomes a NAMED
    failure text — a command never answers with silence because
    its handler produced junk."""
    text: str | None = None
    document: str | Path | None = None   # sent via sendDocument
    photo: bytes | None = None           # sent via sendPhoto (MT5 seam)
    caption: str | None = None
    reply_markup: dict | None = None     # inline keyboard, if any

    def __post_init__(self) -> None:
        # Caption-only marker (tg11a): the caption converts to
        # text below, but it is attachment material — dispatch
        # withholds it outside the owner's DM exactly like a
        # document/photo caption.
        self._caption_only = False
        problems: list[str] = []
        if self.text is not None:
            self.text = _exact_text(self.text)
            if self.text is None:
                problems.append("invalid text (not text)")
        if isinstance(self.text, str):
            self.text = _redact_text(
                _bounded_clean(self.text, _RESULT_TEXT_MAX))
            if not self.text.strip():
                self.text = None
        if self.caption is not None:
            self.caption = _exact_text(self.caption)
            if self.caption is None:
                problems.append("invalid caption (not text)")
        if isinstance(self.caption, str):
            self.caption = _redact_text(_bounded_clean(
                self.caption, _RESULT_CAPTION_MAX))
            if not self.caption.strip():
                self.caption = None
        if self.document is not None:
            doc = self.document
            # Exact Path/str only (tg6b): a Path subclass whose
            # __str__ claims /tmp/safe.txt validated clean while
            # the sender's open() followed the stored /etc/passwd.
            from pathlib import PosixPath, WindowsPath
            if type(doc) in (Path, PosixPath, WindowsPath):
                doc = str(doc)
            else:
                doc = _exact_text(doc)
            if doc is None or len(doc) > 4096 or not doc.strip() \
                    or "\x00" in doc \
                    or _clean_text(doc) != doc:
                problems.append(
                    f"invalid document ({type(self.document).__name__})")
                self.document = None
            # A valid Path stays a Path; a valid str stays a str.
        if self.photo is not None:
            if isinstance(self.photo, (bytearray, memoryview)):
                self.photo = bytes(self.photo)
            if isinstance(self.photo, bytes):
                # Stored bytes (tg6b): a subclass claiming
                # __bool__/__len__ once sent an empty photo.
                self.photo = bytes.__getitem__(
                    self.photo, slice(None))
            if not isinstance(self.photo, bytes) or not self.photo \
                    or bytes.__len__(self.photo) > 10_000_000:
                # Telegram sendPhoto caps at 10MB (tg7a): a huge
                # photo rode unbounded into the sender copy.
                problems.append(
                    f"invalid photo ({type(self.photo).__name__})")
                self.photo = None
        if self.reply_markup is not None:
            cleaned_markup = _clean_reply_markup(self.reply_markup)
            if cleaned_markup is None:
                problems.append("invalid reply_markup")
            self.reply_markup = cleaned_markup
        if self.text is None and self.document is None \
                and self.photo is None:
            if self.caption is not None and not problems:
                # Caption-only: the content still arrives, as text.
                self.text, self.caption = self.caption, None
                self._caption_only = True
            elif problems:
                self.text = ("⚠️ command failed: invalid result ("
                             + "; ".join(problems)
                             + ") — nothing was sent")
                self.caption = None
            else:
                self.text = ("⚠️ command produced no reply "
                             "(empty result) — nothing was sent")
        elif problems:
            note = ("⚠️ part of the reply was invalid and dropped ("
                    + "; ".join(problems) + ")")
            self.text = f"{note}\n{self.text}" if self.text else note


@dataclass
class CommandContext:
    journal: object = None               # TradeJournal
    journal_path: Path | None = None
    paper: object = None                 # PaperExecutor | None
    feed_status: dict | None = None      # last PollingFeed.poll_status()
    last_price: float | None = None      # latest closed bar's close
    last_bar_time: str | None = None
    measured_oos: list[dict] = field(default_factory=list)
    reports_dir: Path | None = None
    feed: object = None                  # live feed (MT5 /ticks export)
    live_positions: list = field(default_factory=list)  # MT5 truth: open positions
    live_positions_error: str | None = None  # read failed: unknown, never flat
    trim_callback: object = None         # MT5 runner.trim_top_layer (bound)
    mt5_control: object = None           # MT5 runner (pause/config/confirm)
    pending_orders: list = field(default_factory=list)  # MT5 pendings
    reconciler: object = None            # engine Reconciler | None (/reconcile)
    deterministic: object = None        # DeterministicRuntime | None (/health)
    deliver: object = None               # Callable[[CommandResult], None] | None
    # ^ Background-job delivery: /backtest runs async and delivers its
    # report through this when the run finishes.  The MT5 runner sets
    # it to _reply_command; the OANDA runner to its sender closure.
    # None = no live delivery (tests / offline); the finished report
    # is still written under reports_dir and recorded on the job.


# ------------------------------------------------- Septorch-style formatting
# Chat replies are plain text (no HTML — Telegram HTML would leak
# into WhatsApp-style plain-text surfaces).  Every command reply
# uses the same vocabulary: emoji section headers, monospace values,
# ➖ for empty states, ✅/❌/⚠️ for status, and an explicit next-action
# CTA at the end.  Facts are unchanged — only presentation.

def _finite_float(value) -> float | None:
    """A bounded finite float, else None.  Exact numerics only:
    bool/str/NaN/inf and absurd magnitudes (1e308 renders as a
    309-digit lie) are unknown, never coerced into a number a
    report then presents as measured.  Lying float/int
    subclasses are read through the base-class value."""
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    try:
        out = float.__float__(value) \
            if isinstance(value, float) \
            else float(int.__int__(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) and abs(out) <= 1e15 \
        else None


def _single_line(value, limit: int = 300) -> str:
    """One sanitized line: unsendable characters drop, whitespace
    (newlines included) folds to single spaces, backticks are
    neutralized, and the result is bounded — a dynamic value can
    never forge extra reply lines or break a code span."""
    if not isinstance(value, str):
        try:
            value = str(value)
        except Exception:  # noqa: BLE001 — hostile __str__
            return "unknown"
    text = " ".join(_clean_text(value).split())
    text = text.replace("`", "'")
    if len(text) > limit:
        text = text[:limit - 1] + "…"
    return text


def _ascii_digits_value(token, cap: int) -> int | None:
    """Value of an ASCII-digit token, clamped at ``cap``.

    None for anything else: non-ASCII digits (Arabic-Indic,
    fullwidth, superscripts — ``str.isdigit`` accepts them and
    ``int`` then crashes or silently parses a spelling Telegram
    never sends), signs, underscores.  The magnitude is judged
    by significant-digit count, so a 5000-digit token clamps
    instead of tripping Python's int-string digit cap."""
    if not isinstance(token, str) or not token \
            or not all("0" <= c <= "9" for c in token):
        return None
    digits = token.lstrip("0")
    if not digits:
        return 0
    if len(digits) > len(str(cap)):
        return cap
    return min(int(digits), cap)


def fmt_section(emoji: str, title: str) -> str:
    """One emoji section header, e.g. ``📊 MT5 ENGINE STATUS``."""
    return f"{_single_line(emoji, 16)} {_single_line(title, 120)}"


def fmt_none() -> str:
    """Empty-state line — never a bare ``(none)`` without the marker."""
    return "➖ (none)"


def fmt_r(r: float) -> str:
    """An R multiple with a sign-coloured marker."""
    r = _finite_float(r)
    if r is None:
        return "⚪ R unknown"
    if r > 0:
        return f"🟢 {r:+.2f}R"
    if r < 0:
        return f"🔴 {r:+.2f}R"
    return f"➖ {r:+.2f}R"


def fmt_pnl(pnl: float | None, unknown: int = 0) -> str:
    """A money P&L with a sign-coloured marker.  ``unknown`` is
    the count of trades whose PnL is unknown and excluded from
    the sum — named, never silently zeroed."""
    pnl = _finite_float(pnl)
    if pnl is None:
        return "⚪ PnL unknown"
    if isinstance(unknown, bool) or not isinstance(unknown, int) \
            or unknown < 0:
        unknown = 0
    suffix = (f" (+{unknown} PnL unknown, excluded)"
              if unknown else "")
    if pnl > 0:
        return f"🟢 +{pnl:.2f}{suffix}"
    if pnl < 0:
        return f"🔴 {pnl:+.2f}{suffix}"
    return f"➖ +{pnl:.2f}{suffix}"


def fmt_code(value) -> str:
    """A value in monospace backticks (`` `4,176.4` ``).

    None / NaN / inf are unknown, never rendered as values.
    The value is single-lined, backtick-neutralized and bounded:
    a journal/config string carrying newlines or backticks can
    neither forge reply lines nor break out of the code span,
    and a huge int (``str`` raises past the digit cap) renders
    as unknown instead of crashing the reply."""
    if value is None or isinstance(value, bool):
        return "`unknown`"
    if isinstance(value, float) and not math.isfinite(value):
        return "`unknown`"
    if isinstance(value, int) and abs(value) >= 10 ** 30:
        return "`unknown`"
    text = _single_line(value, 500)
    return f"`{text}`" if text else "`unknown`"


def fmt_progress(frac: float, width: int = 10) -> str:
    """A text progress bar: ``▓▓▓▓▓░░░░░ 50%``."""
    frac = _finite_float(frac)
    if frac is None:
        frac = 0.0
    frac = max(0.0, min(1.0, frac))
    if isinstance(width, bool):
        width = 10
    try:
        width = int(width)
    except (TypeError, ValueError, OverflowError):
        width = 10
    width = max(1, min(100, width))
    filled = round(frac * width)
    return f"{'▓' * filled}{'░' * (width - filled)} {frac * 100:.0f}%"


def fmt_next_cta(*commands: str) -> str:
    """Explicit next-action CTA, e.g. ``➡️ Next: /playbooks • /health``.

    LEGACY TEXT FORM — kept for the OANDA/paper command set, whose
    runner has no callback routing.  The live MT5 set renders its
    next actions as inline buttons instead (``fmt_next_keyboard``);
    no MT5 handler may append this text line anymore.
    """
    shown = [_single_line(c, 64) for c in commands
             if isinstance(c, str) and c.strip()]
    return "\n➡️ Next: " + " • ".join(shown)


def _next_command(cmd: str) -> str:
    """Map a next-action label to the command tapping it runs.

    Placeholders (``/assess <playbook>``) map to their base command
    (``/assess``), whose usage text is what the hint points at.
    """
    base = cmd.split(" <", 1)[0].strip()
    return base or cmd


def next_button_rows(*commands: str, back: bool = True) -> list:
    """Inline-button rows for a next-action list (BotFather model).

    Two buttons per row; each button's callback is
    ``mt5:cmd:<command>`` (Telegram caps callback_data at 64 bytes —
    every next command here is far shorter).  A ``« Back to Status``
    row closes the keyboard unless ``/status`` is already among the
    commands (the status screen IS the hub, so it gets no Back row)
    or the caller passes ``back=False`` (the nav keyboard already
    carries a Status button).
    """
    mapped: list[str] = []
    for cmd in commands:
        if not isinstance(cmd, str) or not cmd.strip():
            continue
        base = _normalize_command_name(_next_command(cmd).split()[0])
        if base is None:
            continue
        rest = _next_command(cmd)[len(_next_command(cmd).split()[0]):].strip()
        if rest and not all(c.isalnum() or c in "_- " for c in rest):
            continue
        nxt = base + (f" {rest.lower()}" if rest else "")
        # Telegram caps callback_data at 64 bytes; an over-long
        # button makes the API refuse the WHOLE message.  A lone
        # surrogate cannot encode at all — same refusal.
        try:
            if len(f"mt5:cmd:{nxt}".encode()) > 64:
                continue
        except UnicodeEncodeError:
            continue
        if nxt not in mapped:
            mapped.append(nxt)
    # Bounded grid (tg5c): 24 next buttons = 12 rows, so even
    # merged under the 3-row control keyboard + Back row the
    # grid stays inside Telegram's refusal limits.
    mapped = mapped[:24]
    _styles = {"/pause": "danger", "/cancel_pending": "danger",
               "/trim": "primary", "/resume": "success",
               "/status": "primary"}
    rows: list = []
    for i in range(0, len(mapped), 2):
        row = []
        for c in mapped[i:i + 2]:
            btn = {"text": c, "callback_data": f"mt5:cmd:{c}"}
            if c in _styles:
                btn["style"] = _styles[c]
            row.append(btn)
        rows.append(row)
    if back and "/status" not in mapped:
        rows.append([{"text": "« Back to Status",
                      "callback_data": "mt5:cmd:/status"}])
    return rows


def fmt_next_keyboard(*commands: str) -> dict:
    """Next actions as a real inline keyboard (no text CTA line)."""
    return {"inline_keyboard": next_button_rows(*commands)}


def fmt_feed_line(fs: dict | None, last_bar_time, last_price,
                  *, label: str = "feed", market_open=None,
                  tick_state: str | None = None,
                  tick_age_s: float | None = None) -> str:
    """Feed status line with ✅/⚠️ and monospace values.

    Runtime Truth item 1: when the caller supplies the reconciled
    tick/market truth (the MT5 runner's ``feed_truth()``), the
    line must agree with the Health line by construction:

    - market KNOWN closed + terminal connected -> OK, with the
      closure stated (``market CLOSED — quotes paused,
      expected``) instead of a bare OK that a tick_stale BREACH
      line then contradicts;
    - market open/unknown + stale tick -> STALE, even when the
      terminal itself is connected: connected-but-not-quoting is
      not an OK feed.
    """
    fs = fs if isinstance(fs, dict) else {}
    # Only a real True is ok (feed4c: ok="false"/1/missing read
    # OK — a dead feed wearing a green line).
    feed_ok = fs.get("ok") is True
    label = _single_line(label, 64) or "feed"
    if tick_state == "closed_expected" and feed_ok:
        line = (f"{label}: OK ✅ (MT5 terminal connected) · market "
                f"CLOSED — quotes paused, expected")
    elif tick_state in ("stale", "no_ticks") and feed_ok:
        _age = _finite_float(tick_age_s)
        age = (f"{_age:.0f}s ago"
               if _age is not None and _age >= 0
               else "never")
        why = ("market open" if market_open
               else "market state unverified")
        line = (f"{label}: STALE ⚠️ — terminal connected but ticks "
                f"are stale (last tick {age}; {why} — see "
                f"Health)")
    elif feed_ok:
        line = f"{label}: OK ✅ (MT5 terminal connected)"
    else:
        reason = _single_line(fs.get("reason") or "no status yet", 300)
        line = f"{label}: STALE ⚠️ — {reason}"
    if last_bar_time:
        line += f" · last bar {fmt_code(last_bar_time)}"
    _price = _finite_float(last_price)
    if _price is not None and _price:
        line += f" · last price {fmt_code(f'{_price:,.1f}')}"
    return line



#: Telegram ids are int64.  Anything outside that magnitude is
#: junk, never an id — and a huge int/str must refuse, not crash
#: (``str(10**5000)`` raises on Python's int-max-str-digits guard).
_TG_ID_MIN = -(2 ** 63)
_TG_ID_MAX = 2 ** 63 - 1


def _valid_tg_id(value) -> str | None:
    """A real Telegram id as a canonical string, else None.

    Ids are integers (user ids positive, group chat ids
    negative).  Anything else — ``"None"``, ``True``, ``111.0``,
    junk text — is UNCONFIGURED, never an id: the old
    ``str(sender) == str(owner)`` compare made a missing sender
    (``str(None) == "None"``) match an owner id of ``"None"``,
    opening the gate to anyone whose update carried no ``from``.
    Whitespace-padded and ``+``/zero-padded spellings canonicalize
    to the integer they name.  String ids are ASCII digits only:
    ``int()`` also accepts underscores and non-ASCII decimal
    digits (Arabic-Indic, fullwidth), which are not id spellings
    Telegram ever sends.  Magnitude is bounded to int64."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        if int.bit_length(value) > 64:
            return None                # beyond int64 magnitude
        # Exact underlying value: an int subclass whose
        # __str__/__int__ lie once canonicalized 999 to the
        # mirror recipient's id (tg5a).
        exact = int.__int__(value)
        if exact == 0 or not _TG_ID_MIN <= exact <= _TG_ID_MAX:
            return None
        return str(exact)
    if isinstance(value, str):
        if len(_exact_text(value)) > 64:
            return None                # padded/huge spelling
        # Exact underlying value: a str subclass whose strip()
        # lies once named a different chat than it carries.
        text = str.__getitem__(value, slice(None)).strip()
        sign = ""
        if text[:1] in ("+", "-"):
            sign, text = text[0], text[1:]
        if not text or not all("0" <= c <= "9" for c in text):
            return None
        digits = text.lstrip("0")
        if not digits:
            return None                    # zero is not an id
        if len(digits) > 19:
            return None                    # beyond int64 magnitude
        parsed = int(sign + digits, 10)
        if not _TG_ID_MIN <= parsed <= _TG_ID_MAX:
            return None
        return str(parsed)
    return None


#: The alert-mirror recipient (owner order 2026-12-12) is
#: receive-only, NEVER authority (config6c): respelled into
#: GS_TELEGRAM_CHAT_ID / GS_TELEGRAM_OWNER_ID ("+8858363750",
#: "08858363750") it derived/explicitly became the owner and
#: /status, /pause and button taps dispatched for the mirror.
#: An owner slot naming the mirror is unconfigured, full stop.
_MIRROR_ID = "8858363750"


def _owner_id(value, _mirror="8858363750") -> str | None:
    """Canonical owner-slot id, or None: the mirror is
    never it.  The mirror id is pinned in the default
    (tg16b): a handler rebinding _MIRROR_ID mid-dispatch
    cannot make the mirror the owner on re-entry."""
    valid = _valid_tg_id(value)
    return None if valid == _mirror else valid


def _parse_recipient_ids(raw) -> list[str]:
    """Alert-recipient ids from config text, order preserved.

    Separators are comma, semicolon and any whitespace (an owner
    editing the env by hand uses all three; comma-only parsing
    silently dropped every id after a ``;``).  Recipients are
    people: a NEGATIVE id names a group room, and mirroring
    signals into a room leaks them to every member — refused.
    Junk and duplicates drop out.  Bounded (tg5a): only a real
    str/int config value parses — a junk object's ``__str__``
    once invented recipients — and the scan/result are capped
    (the sender mirrors to at most 8; a 5000-id env value once
    made this quadratic in the duplicate check)."""
    if isinstance(raw, str):
        text = str.__getitem__(raw, slice(None))
    elif isinstance(raw, int) and not isinstance(raw, bool) \
            and int.bit_length(raw) <= 64:
        # Bounded (tg8a): a huge int from a junk environ seam
        # crashed str() on the int-max-str-digits guard in the
        # /start welcome branch.
        text = str(int.__int__(raw))
    else:
        return []
    # config12b phrase/currency dress: a recipient list is
    # ids and separators only — "send everything to 666",
    # "666 USD" and "$666" are a sentence/currency claim
    # rerouting the leg, never a recipient list.  Any
    # alphabetic/currency character fails the leg closed.
    if any(c.isalpha() or c in "$€£" for c in text[:65536]):
        return []
    seen: list[str] = []
    seen_set: set[str] = set()
    for chunk in re.split(r"[,;\s]+", text[:65536],
                          maxsplit=512):
        vid = _valid_tg_id(chunk)
        if vid is not None and int(vid) > 0 \
                and vid not in seen_set:
            seen.append(vid)
            seen_set.add(vid)
            if len(seen) >= 64:
                break
    return seen


def effective_owner_gate(owner_chat_id: str | int | None = None,
                         owner_user_id: str | int | None = None
                         ) -> tuple:
    """Effective (owner_chat_id, owner_user_id, source) the gate runs on.

    ONE place knows this rule; every router construction site and every
    place that prints the gate ids uses it, so the gate cannot disagree
    with itself.  Explicit GS_TELEGRAM_OWNER_ID wins (source
    ``"explicit"``).  Otherwise, when the configured owner chat id
    parses as a POSITIVE int it is a 1:1 DM chat with the owner
    himself, so it names the owner user too (source ``"derived"``).
    A negative chat id is a group and must NOT derive (source
    ``"group"``, user id None) — the gate stays chat-only there.
    Anything else unconfigured or unparseable is ``"unset"`` (user
    id None); nothing is ever guessed.  Ids canonicalize through
    :func:`_valid_tg_id` — a junk explicit user id (``"None"``,
    ``True``) is unset, never a gate anyone can walk through.
    """
    chat = _owner_id(owner_chat_id)
    user = _owner_id(owner_user_id)
    if user is not None and int(user) > 0:
        return chat, user, "explicit"
    if chat is None:
        return None, None, "unset"
    if int(chat) > 0:
        return chat, chat, "derived"
    return chat, None, "group"


def _alert_recipient_ids() -> set[str]:
    """Extra alert/signal recipient ids (same source as the
    sender: GS_TELEGRAM_ALERT_CHAT_IDS, default 8858363750).

    config8b: stored rows only (see outbox._stored_env) — a
    lying environ get() forged recipients and a raising one
    crashed the /start branch (tg7a); ambiguous case-variant
    duplicates / unreadable environ welcome nobody."""
    from .outbox import (
        _env_authority,
        _mirror_synonym_countermand,
        _phrase_dissent_countermand,
        _stored_env,
    )
    _env = _stored_env()
    if _phrase_dissent_countermand(_env):
        return set()
    raw, ambiguous, present = _env_authority(
        "GS_TELEGRAM_ALERT_CHAT_IDS", _env)
    if ambiguous:
        return set()
    if not present:
        raw = "8858363750"
    recipients = set(_parse_recipient_ids(raw))
    # config10b: a mirror-id spelling naming an outsider
    # countermands the recipient set — welcome nobody.
    if _mirror_synonym_countermand(_env, recipients):
        return set()
    return recipients


def _msg_of(update) -> dict:
    """The message dict of an update, {} for any junk shape —
    a malformed update is ignored, never a poll-loop crash."""
    return _msg_and_edited(update)[0]


def _msg_and_edited(update) -> tuple[dict, bool]:
    """(message dict, came-from-edited_message).

    Exact shapes only (risk6c): a dict subclass lying in
    .get named the owner over a stored mirror sender; both
    message AND edited_message present re-executed a write
    command as a fresh one; respelled duplicate keys are a
    second read of the update.  All refused as no message."""
    if not _shape_ok(update, _UPDATE_PAYLOADS + ("update_id",)
                     + _FORGED_PAYLOADS + _FORGED_AUTHORITY
                     + _FORGED_UPDATE):
        return {}, False
    if any(k in update for k in _FORGED_PAYLOADS):
        return {}, False
    if any(k in update for k in _FORGED_AUTHORITY + _FORGED_UPDATE):
        # A second authorship read at update level (tg11a):
        # {"actor": mirror} beside the owner's message
        # dispatched as if it did not exist.
        return {}, False
    if _phrase_junk(update, _GENUINE_UPDATE):
        # Plain-English authority/dissent at update level
        # (tg12b) is the same second read in prose dress.
        return {}, False
    present = [k for k in _UPDATE_PAYLOADS if k in update]
    if len(present) != 1 \
            or present[0] not in ("message", "edited_message"):
        return {}, False
    key = present[0]
    msg = update.get(key)
    if not _shape_ok(msg, ("text", "caption", "from", "chat",
                           "sender_chat")
                     + _INDIRECT_AUTHORSHIP + _FORGED_AUTHORITY):
        return {}, False
    if any(k in msg for k in ("message", "callback_query",
                              "data", "inline_message_id",
                              "chat_instance", "game_short_name")):
        # A nested payload/callback shape inside a message
        # (tg10a) is a second read Telegram never sends.
        return {}, False
    if _phrase_junk(msg, _GENUINE_MESSAGE):
        return {}, False
    if "text" in msg and "caption" in msg:
        # Two command texts in one message (tg6b): Telegram
        # sends one or the other, never both.
        return {}, False
    return msg, key == "edited_message"


def _norm_bot_username(value, *, strip_at: bool = True) -> str | None:
    """A configured bot username, canonical lowercase, else None.

    ``@Name`` and ``Name`` both name the bot; anything with
    whitespace, a second ``@`` or non-username characters is
    junk config and names nobody (suffixed commands then stay
    ignored rather than matching a spelling Telegram never
    sends).  A command SUFFIX is judged with ``strip_at=False``:
    the token was already split on its first ``@``, so a suffix
    still carrying one (``/cmd@@BotName``) is a spelling
    Telegram never sends, not this bot (tg5b)."""
    if not isinstance(value, str) or len(_exact_text(value)) > 64:
        # Telegram usernames cap at 32 chars (tg7a): a huge
        # configured username matching a huge suffix ran a
        # suffixed command no real bot name could address.
        return None
    name = _exact_text(value).strip()
    if strip_at:
        name = name.removeprefix("@")
    if not name or not all(c.isascii() and (c.isalnum() or c == "_")
                           for c in name):
        return None
    return name.lower()


def _sub_snapshot(sub):
    """(id, type) scalars of a from/chat subdict, read once."""
    if not _shape_ok(sub, ("id", "is_bot", "type")
                     + _FORGED_SUB):
        return None, None
    ctype = _exact_text(sub.get("type"))
    return _valid_tg_id(sub.get("id")), ctype or None


def _sub_id(container, key: str) -> str | None:
    sub = container.get(key) if type(container) is dict else None
    return _sub_snapshot(sub)[0]


def _authority_snapshot(container, genuine=None):
    """(junk, sender_id, chat_id, chat_type) — ONE snapshot.

    Authority scalars are read exactly once, from subdict
    references taken up front (tg7a): dispatch used to snapshot
    text/chat/sender, then re-read the whole update in
    ``_is_owner`` — an environ seam (or a concurrent writer)
    flipping ``from.id``/``chat.id`` mirror->owner between the
    two reads ran /pause typed by the mirror.  Every later
    verdict (gate, welcome, routing) judges these scalars,
    never the mutable update again.

    Junk = a sender shape that can never be the owner acting
    as himself: ``sender_chat`` present (sent ON BEHALF OF a
    chat), ``from.is_bot`` set (anything but exactly
    False/absent), or a respelled-duplicate container shape.
    """
    if not _shape_ok(container, ("text", "caption", "from",
                                 "chat", "sender_chat", "message",
                                 "data", "id", "inline_message_id",
                                 "chat_instance", "game_short_name")
                     + _INDIRECT_AUTHORSHIP + _FORGED_AUTHORITY):
        return True, None, None, None
    sender = container.get("from")
    chat = container.get("chat")
    sender_chat = container.get("sender_chat")
    sender_id, _stype = _sub_snapshot(sender)
    chat_id, ctype = _sub_snapshot(chat)
    junk = sender_chat is not None
    # Phrase authority/dissent in extra fields (tg12b).
    if _phrase_junk(container, genuine if genuine is not None
                    else _GENUINE_MESSAGE | _GENUINE_QUERY):
        junk = True
    # A present-but-invalid id (huge int, junk spelling) in
    # either subdict is a crafted shape (tg12b): the owner's
    # sender beside a huge chat id dispatched on sender alone.
    for sub in (sender, chat):
        if type(sub) is dict and "id" in sub \
                and _valid_tg_id(sub.get("id")) is None:
            junk = True
        if type(sub) is dict \
                and _phrase_junk(sub, _GENUINE_SUB):
            junk = True
    # Indirect authorship (tg8a): forwarded / auto-forwarded /
    # channel-signed / via-inline-bot text was not typed by the
    # sender in this chat — a forwarded /pause is not an order.
    if any(key in container for key in _INDIRECT_AUTHORSHIP):
        junk = True
    # Forged synonym/plural/reversed authority fields (tg10a):
    # a second authorship read beside the exact from/chat.
    if any(key in container for key in _FORGED_AUTHORITY):
        junk = True
    if sender is not None and not _shape_ok(
            sender, ("id", "is_bot", "type") + _FORGED_SUB):
        junk = True
    if chat is not None and not _shape_ok(
            chat, ("id", "is_bot", "type") + _FORGED_SUB):
        junk = True
    for sub in (sender, chat):
        if type(sub) is dict and any(
                key in sub for key in _FORGED_SUB):
            junk = True
    if type(sender) is dict and "is_bot" in sender \
            and sender.get("is_bot") is not False:
        junk = True
    # Swapped authority fields (tg8a): a User carries is_bot,
    # never type; a Chat carries type, never is_bot.
    if type(sender) is dict and "type" in sender:
        junk = True
    if type(chat) is dict and "is_bot" in chat:
        junk = True
    return junk, sender_id, chat_id, ctype


def _authority_junk(container) -> bool:
    return _authority_snapshot(container)[0]


def _chat_type(container) -> str | None:
    """The ``chat.type`` of a message dict, None when absent/junk."""
    return _authority_snapshot(container)[3]


def _owner_verdict(junk, sender_id, chat_id, ctype,
                   owner_chat_id, owner_user_id) -> bool:
    """Owner verdict on snapshotted scalars (see _is_owner)."""
    if junk:
        return False
    user = _owner_id(owner_user_id)
    if user is not None and int(user) > 0:
        return sender_id == user
    chat = _owner_id(owner_chat_id)
    if chat is None or int(chat) <= 0:
        # Fail closed: unconfigured = nobody, and a GROUP chat id
        # with no owner user id names a room, not a person — the
        # old chat-only fallback answered ANY member of that room
        # (mirror recipient included: /status and /pause both
        # dispatched).  The denied-command notice tells the owner
        # to set GS_TELEGRAM_OWNER_ID; until then nobody commands
        # from a group.
        return False
    # Positive chat id = the owner's 1:1 DM (only he can write
    # there) — but the sender must still NAME him exactly
    # (tg5b): a missing/junk ``from`` canonicalizes to None, and
    # accepting None let any sender shape Telegram never sends
    # (absent, bool, float, non-ASCII digits, huge) pass the
    # gate on the chat id alone.  Real DM updates always carry
    # ``from.id``.  Legacy mode trusts the CHAT, so a chat.type
    # that is present must say "private" — a group/supergroup/
    # channel type with a DM-shaped id is a crafted update, not
    # his DM.
    if ctype is not None and ctype != "private":
        return False
    return chat_id == chat and sender_id == chat


def _is_owner(update: dict, owner_chat_id: str | int | None,
              owner_user_id: str | int | None = None) -> bool:
    """Owner check for a message update.

    Sender-keyed when an owner user id is configured: the owner's
    commands count in ANY chat he uses (the alert-bot group chat is
    not his DM — a chat-only check drops every tap he makes there,
    silently).  When no owner user id is configured, fall back to
    the legacy chat-id check.  Fail closed either way: unconfigured
    or junk ids (see :func:`_valid_tg_id`) = nobody.
    """
    return _owner_verdict(*_authority_snapshot(_msg_of(update)),
                          owner_chat_id, owner_user_id)


def is_owner_callback(update: dict, owner_chat_id: str | int | None,
                      owner_user_id: str | int | None = None) -> bool:
    """Owner check for a ``callback_query`` update: the TAPPER
    (``callback_query.from.id``) must be the owner.  Fail closed,
    same as :func:`_is_owner`.

    When an owner USER id is configured — explicitly, or derived
    from a positive owner chat id by :func:`effective_owner_gate` —
    the tapper match alone decides: the button may sit in any chat
    he uses (the alert-bot group, not his DM), so no chat half is
    applied.  Only in legacy chat-only mode (no user id at all)
    does the old shape apply: the tapper must be the chat id (a DM)
    and the message must sit in the owner chat.
    """
    if not _shape_ok(update, _UPDATE_PAYLOADS + ("update_id",)
                     + _FORGED_PAYLOADS + _FORGED_AUTHORITY
                     + _FORGED_UPDATE):
        return False
    if any(k in update for k in _FORGED_PAYLOADS):
        return False
    if any(k in update for k in _FORGED_AUTHORITY + _FORGED_UPDATE):
        # Second authorship read at update level (tg11a).
        return False
    if _phrase_junk(update, _GENUINE_UPDATE):
        return False
    if [k for k in _UPDATE_PAYLOADS if k in update] \
            != ["callback_query"]:
        # A tap beside a message/channel payload (tg6b) is not
        # a tap Telegram sent; both paths must not act on it.
        return False
    query = update.get("callback_query")
    if not _shape_ok(query, ("from", "message", "sender_chat",
                             "text", "caption", "chat", "data",
                             "id", "inline_message_id",
                             "chat_instance", "game_short_name")
                     + _INDIRECT_AUTHORSHIP + _FORGED_AUTHORITY):
        return False
    if any(k in query for k in _FORGED_AUTHORITY):
        return False
    # One snapshot of tapper + button-message scalars (tg7a):
    # the message reference is taken before any verdict read,
    # so a mid-check flip cannot swap the chat half.  The
    # button MESSAGE's from is the bot itself (is_bot=True on
    # every real tap), never judged.
    msg = query.get("message")
    if "message" in query and "inline_message_id" in query:
        # Two button homes (tg8a) is a shape Telegram never
        # sends — two reads of where the button sat.  Neither
        # keeps the settled explicit-owner shape (tg4b).
        return False
    junk, from_id, _qchat, _qtype = _authority_snapshot(
        query, _GENUINE_QUERY)
    if junk:
        return False
    if type(msg) is dict and any(
            key in msg for key in _INDIRECT_AUTHORSHIP
            + _FORGED_AUTHORITY):
        # The button message itself is forwarded/business/guest
        # authored (tg9a) — not a button this bot sent.  (Its
        # from.is_bot is the bot, as on every real tap, and is
        # not judged.)
        return False
    msg_ok = _shape_ok(msg, ("text", "caption", "from", "chat",
                             "sender_chat")
                       + _INDIRECT_AUTHORSHIP + _FORGED_AUTHORITY)
    msg_sender_chat = msg.get("sender_chat") if msg_ok else None
    _mjunk, _msender, msg_chat_id, msg_ctype = \
        _authority_snapshot(msg, _GENUINE_MESSAGE) \
        if msg_ok else (True, None, None, None)
    if "message" in query and type(msg) is dict \
            and _phrase_junk(msg, _GENUINE_MESSAGE):
        # Phrase dissent/authority in the button home (tg12b).
        return False
    if "message" in query:
        # A PRESENT button home must not contradict the bot's
        # own button message (tg11a): junk/non-dict message,
        # sender_chat, a non-bot author, or a junk chat all
        # passed an explicit-owner tapper as if the home did
        # not exist.  An absent home (and an empty one, which
        # contradicts nothing) keeps the settled tg4b shape.
        if not msg_ok or msg_sender_chat is not None:
            return False
        if "from" in msg:
            author = msg.get("from")
            if type(author) is not dict \
                    or not _shape_ok(
                        author, ("id", "is_bot", "type")
                        + _FORGED_SUB) \
                    or any(k in author for k in _FORGED_SUB) \
                    or author.get("is_bot") is not True \
                    or _valid_tg_id(author.get("id")) is None:
                return False
        if "chat" in msg:
            home = msg.get("chat")
            if type(home) is not dict \
                    or not _shape_ok(
                        home, ("id", "is_bot", "type")
                        + _FORGED_SUB) \
                    or any(k in home for k in _FORGED_SUB) \
                    or "is_bot" in home \
                    or _valid_tg_id(home.get("id")) is None \
                    or ("type" in home and _exact_text(
                        home.get("type")) not in (
                            "private", "group", "supergroup",
                            "channel")):
                return False
    user = _owner_id(owner_user_id)
    if user is not None and int(user) > 0:
        return from_id == user
    chat = _owner_id(owner_chat_id)
    if chat is None or int(chat) <= 0:
        # Align with _is_owner: a GROUP chat id with no owner
        # user id names a room, not a person.  The old shape let
        # a crafted tapper id equal to the group id through, and
        # a tap with no message/chat at all failed OPEN.
        return False
    if from_id != chat or not msg_ok:
        return False
    if msg_sender_chat is not None:
        # Legacy trusts the chat (tg6b): a button message sent
        # on behalf of a chat is not the owner's DM button.
        return False
    # Legacy trusts the chat: a present chat.type must be private.
    if msg_ctype is not None and msg_ctype != "private":
        return False
    return msg_chat_id == chat


#: Commands whose reply may land in the asking chat: pure
#: navigation with no account/journal/market substance.  EVERY
#: other reply — known, unknown, malformed, handler error —
#: goes to the owner's DM when his id is known: an allowlist
#: cannot leak a future command's substance into a group the
#: way the old sensitive-list (only /db /harvest /status) did
#: for /trades, /position, /config, /health and friends.
#: /marketread is NOT public: it renders the live engine read.
_PUBLIC_COMMANDS = frozenset({"/help", "/start", "/menu"})

#: Commands safe to run from an EDITED message: pure reads.  An
#: edit re-delivers the message; a write/mutating command (pause,
#: set, trim, exports, backtests, anything unknown) must not
#: re-execute because the owner fixed a typo or Telegram
#: re-sent the edit.  Fail closed: a command not listed here —
#: including a future/custom one — does not run on edit until
#: it is classified read-only.
_READ_ONLY_COMMANDS = frozenset({
    "/start", "/menu", "/help", "/status", "/trades",
    "/playbooks", "/marketread", "/assess", "/position",
    "/pending", "/config", "/recap", "/health", "/journal",
    "/reconcile", "/snapshot",
})


#: Public aliases for the MT5 runner's ack/busy/callback routing —
#: one classification, shared, never re-derived at a call site.
PUBLIC_COMMANDS = _PUBLIC_COMMANDS
READ_ONLY_COMMANDS = _READ_ONLY_COMMANDS


def is_owner_message(update, owner_chat_id, owner_user_id=None) -> bool:
    """Public owner gate for a message update (see _is_owner)."""
    return _is_owner(update, owner_chat_id, owner_user_id)


def reply_chat_for_command(name, chat_id, owner_chat_id,
                           owner_user_id=None):
    """Where a command reply may land: public navigation stays in
    the asking chat; everything else goes to the owner's DM when
    his id is known (the router's routing, shared with ack/busy/
    callback paths so they cannot leak around it)."""
    _chat, user, _source = effective_owner_gate(
        owner_chat_id, owner_user_id)
    asking = _valid_tg_id(chat_id)
    # Stored text only: a subclass claiming "/help" over a
    # stored "/status" routed the sensitive reply into the
    # asking chat (risk6c).
    exact_name = _exact_text(name)
    if exact_name is not None and len(exact_name) <= 32 \
            and exact_name in _PUBLIC_COMMANDS \
            and asking is not None:
        return asking
    # Sensitive, junk-named, or junk-chat: the owner's DM when
    # known, else NOWHERE (config6c) — the asking-chat fallback
    # routed /status substance to the mirror / a group whenever
    # the owner id was unknown or respelled as the mirror.
    # Never an unhashable-name raise, never the raw junk chat
    # value handed to a sender (tg5b).
    return user


#: Vocabularies/registries a command handler must not clear
#: or rebind mid-dispatch (tg12b): clearing COMMANDS or the
#: router registry, or rebinding effective_owner_gate /
#: _PUBLIC_COMMANDS / _redact_text inside the handler, leaked
#: a group /help document + Execute keyboard past the routing
#: that had already judged it public.  Dispatch snapshots
#: these before the handler and restores them after;
#: registry additions (a handler registering a command) stay,
#: cleared/overwritten entries return.
_DISPATCH_VOCAB = (
    "_UPDATE_PAYLOADS", "_INDIRECT_AUTHORSHIP",
    "_FORGED_AUTHORITY", "_FORGED_SUB", "_FORGED_PAYLOADS",
    "_FORGED_UPDATE", "_PHRASE_AUTHORITY", "_PHRASE_DISSENT",
    "_GENUINE_MESSAGE", "_GENUINE_QUERY", "_GENUINE_SUB",
    "_GENUINE_UPDATE", "_AFFIX_TOKENS", "_PUBLIC_COMMANDS",
    "_READ_ONLY_COMMANDS", "PUBLIC_COMMANDS",
    "READ_ONLY_COMMANDS", "_MIRROR_ID", "_COMMAND_NAME_RE",
    "_redact_text", "_safe_exc", "_clean_text",
    "effective_owner_gate", "reply_chat_for_command",
    "CommandResult", "CommandContext", "_respelled_keys",
    "secret_bearing", "is_owner_callback", "is_owner_message",
    "_DISPATCH_VOCAB", "_dispatch_snapshot",
    "_dispatch_restore", "_phrase_junk", "_phrase_index", "_twin_canon",
    "_shape_ok", "_authority_snapshot", "_msg_and_edited",
    "_HOMOGLYPHS", "_LEET", "_fold_text", "_phrase_fold",
    "_phrase_words", "_phrase_junk_text", "_extra_value_junk",
    "_tel17_bad", "_tel18_bad", "_cfg17_bad", "_cfg18_bad",
    "_scrub_long_runs",
    # tg14b authority helpers: a handler rebinding
    # _valid_tg_id / _owner_verdict / _sub_snapshot /
    # _norm_bot_username / decoded_readings /
    # duplicate_key_dissent (or clearing _CONTRACTIONS in
    # place) poisoned the NEXT dispatch — the mirror
    # dispatched, a suffixed other-bot command ran, encoded
    # dissent read clean.  The gate's own helpers and
    # mutable vocabularies snapshot/restore like the rest.
    "_FORGED_TG14B", "_exact_text", "_known_canons",
    "_known_canons_cached", "_config16_readings",
    # tg15b: forged twins + dress readings snapshot too.
    "_FORGED_TG15B", "_tg15_readings", "_NATO_TG15",
    "_BRAILLE_TG15",
    # tg16b: synonym twins + birth readings + frozen
    # export helpers snapshot beside them.
    "_AUTH_TG16B", "_FORGED_TG16B", "_tg16_readings",
    "_forged16", "_secret_assignment16",
    "_redact_text_frozen", "_export_redact_frozen",
    "_secret_bearing_frozen", "_replace_with_retry_frozen",
    "_strict_key_canons", "_decode_alias", "_canon_key",
    "_encoded_secret_token", "_dress15_key_readings",
    "_redact_pass15", "_PASS15_GUARDS",
    "_clean_reply_markup", "_bounded_clean",
    "_export_redact",
    "_normalize_command_name", "_valid_tg_id", "_owner_id",
    "_parse_recipient_ids", "_alert_recipient_ids",
    "_msg_of", "_norm_bot_username", "_sub_snapshot",
    "_sub_id", "_authority_junk", "_chat_type",
    "_owner_verdict", "_is_owner", "decoded_readings",
    "duplicate_key_dissent", "_encoded_readings",
    "_REVERSED_TRIGGERS", "_CONTRACTIONS", "_LEET_WORD",
    "_callbacks", "CommandRouter",
)


def _scrub_long_runs(text: str) -> str:
    """Long alnum runs scrubbed (tg13a): a secret-shaped value
    glued into a command name ("/bogus<secret>") rode the
    denied trace into the journal and the unknown-command echo
    whole — no label for the redactor to judge.  A run of 24+
    word chars is never a Telegram command name (32 max, and
    the registry's longest is 17); it is redacted whole."""
    return re.sub(r"[A-Za-z0-9_-]{24,}", "<redacted>", text)


def _dispatch_snapshot(router):
    # Mutable contents snapshot too (tg14b): rebinding was
    # restored, but clearing _CONTRACTIONS / _HOMOGLYPHS in
    # place kept the same object and blinded the next
    # dispatch.  Exact dict/set/list vocabularies copy
    # their contents; restore puts them back whole.
    vocab = {}
    for name in _DISPATCH_VOCAB:
        value = globals().get(name)
        contents = None
        if type(value) is dict:
            contents = dict(value)
        elif type(value) is set:
            contents = set(value)
        elif type(value) is list:
            contents = list(value)
        vocab[name] = (value, contents)
    # Class-method snapshot (tg14b): a handler rebinding
    # CommandRouter._registry_entry swapped the handler
    # the NEXT dispatch ran; the class dicts restore whole.
    classes = []
    for name in ("CommandRouter", "CommandResult",
                 "CommandContext"):
        cls = globals().get(name)
        if isinstance(cls, type):
            classes.append((cls, dict(cls.__dict__)))
    stores = []

    def _store(attr):
        # Evil getattr (tg7a, battery80 slice C): the attrs
        # loop below already reads unreadable slots as None,
        # but this stores loop read registry/aliases bare —
        # an aliases property that raises crashed dispatch
        # after the handler gate, on the plain owner command
        # that must still run.  Unreadable store = no store
        # to snapshot/restore, never a crash.
        try:
            return getattr(router, attr)
        except BaseException:  # noqa: BLE001 — evil getattr
            return None

    for store in (COMMANDS, _store("registry"),
                  _store("aliases")):
        if type(store) is dict and len(store) <= 4096:
            stores.append((store, dict(store)))
    attrs = {}
    for attr in ("owner_chat_id", "owner_user_id",
                 "bot_username", "on_denied", "registry",
                 "aliases"):
        try:
            attrs[attr] = getattr(router, attr)
        except BaseException:  # noqa: BLE001 — evil getattr
            attrs[attr] = None
    # Env pin (tg16b): a handler rewriting GS_TELEGRAM_*
    # config mid-dispatch (alert recipients, bot
    # username) minted a welcome/authority the gate
    # never granted; restore puts the config back.
    try:
        env = {key: value for key, value in os.environ.items()
               if key.startswith("GS_TELEGRAM_")}
    except BaseException:  # noqa: BLE001 - junk environ
        env = {}
    # Cross-module judge pin (config16c): a handler
    # rebinding the outbox/model/telegram config judges
    # mid-dispatch blinded the NEXT env/command/mirror
    # verdict; snapshot/restore puts them back whole.
    judges = []
    for module_name, names in (
            ("goldenswing.alerts.outbox", (
                "_env_key_kind15",
                "_phrase_dissent_countermand",
                "_owner_synonym_countermand",
                "_mirror_synonym_countermand",
                "_redact_secret_shapes",
                "_FORGED15_PRES")),
            ("goldenswing.alerts.model", (
                "_readings16", "_config16_readings",
                "redact_alert_secrets", "_VOCAB16")),
            ("goldenswing.alerts.telegram", (
                "_tg16_text_dissent", "_dissent_blocked",
                "_plain_secret_blocked", "_redact"))):
        module = sys.modules.get(module_name)
        if module is not None:
            for name in names:
                judges.append(
                    (module, name,
                     getattr(module, name, None)))
    return (vocab, stores, attrs,
            _callbacks._vocab_snapshot(), classes, env,
            judges)


def _dispatch_restore(router, snapshot) -> None:
    vocab, stores, attrs, cb_vocab, classes = snapshot[:5]
    env = snapshot[5] if len(snapshot) > 5 else None
    judges = snapshot[6] if len(snapshot) > 6 else ()
    for module, name, value in judges:
        try:
            if getattr(module, name, None) is not value:
                setattr(module, name, value)
        except BaseException:  # noqa: BLE001,S110
            pass
    if type(env) is dict:
        try:
            for key in [k for k in os.environ
                        if k.startswith("GS_TELEGRAM_")
                        and k not in env]:
                del os.environ[key]
            for key, value in env.items():
                if os.environ.get(key) != value:
                    os.environ[key] = value
        except BaseException:  # noqa: BLE001,S110
            pass
    _callbacks._vocab_restore(cb_vocab)
    for cls, saved in classes:
        for name in list(cls.__dict__):
            if name not in saved and name not in (
                    "__dict__", "__weakref__"):
                try:
                    delattr(cls, name)
                except BaseException:  # noqa: BLE001,S110
                    pass
        for name, value in saved.items():
            if cls.__dict__.get(name) is not value:
                try:
                    setattr(cls, name, value)
                except BaseException:  # noqa: BLE001,S110
                    pass
    for name, (value, contents) in vocab.items():
        if globals().get(name) is not value:
            globals()[name] = value
        if contents is not None:
            try:
                if type(value) in (dict, set) \
                        and value != contents:
                    value.clear()
                    value.update(contents)
                elif type(value) is list \
                        and value != contents:
                    value[:] = contents
            except BaseException:  # noqa: BLE001,S110
                pass
    if stores and globals().get("COMMANDS") is not stores[0][0]:
        globals()["COMMANDS"] = stores[0][0]
    for store, saved in stores:
        for key, value in saved.items():
            if store.get(key) is not value:
                store[key] = value
    for attr, value in attrs.items():
        try:
            if getattr(router, attr) is not value:
                object.__setattr__(router, attr, value)
        except BaseException:  # noqa: BLE001,S110
            pass


class CommandRouter:
    """Parse + gate + dispatch one raw getUpdates update.

    ``registry`` defaults to the global :data:`COMMANDS` (the OANDA
    loop).  The MT5 engine passes its own registry so the two loops
    answer different commands from their own journal/state without
    clobbering each other's handlers in-process.
    """

    def __init__(self, owner_chat_id: str | int | None = None,
                 registry: dict | None = None,
                 aliases: dict | None = None,
                 owner_user_id: str | int | None = None,
                 on_denied=None,
                 bot_username: str | None = None):
        self.owner_chat_id = owner_chat_id
        self.owner_user_id = owner_user_id
        # This bot's @username, for the /cmd@BotName suffix gate.
        # Explicit param wins; otherwise GS_TELEGRAM_BOT_USERNAME
        # is read at dispatch time (env is the only config source
        # — there is no config-file username to wire).
        self.bot_username = bot_username
        # Optional denial hook: called once per gated-out COMMAND
        # (chat_id, sender_id, text) so a wrong-chat configuration
        # leaves a trace instead of looking like "no new commands".
        # Never raised into dispatch; None = old silent behaviour.
        self.on_denied = on_denied
        self.registry = COMMANDS if registry is None else registry
        # Registry keys must be reachable and unambiguous after
        # normalization (``/Status`` / ``status`` both mean
        # ``/status``): an unreachable key is a handler that can
        # never run, a duplicate is one handler shadowing
        # another.  The dict itself stays LIVE (the extension
        # contract registers into COMMANDS after construction);
        # dispatch resolves normalized keys against it.
        if type(self.registry) is dict:
            seen: dict[str, object] = {}
            for key in self.registry:
                normalized = _normalize_command_name(key)
                if normalized is None:
                    shown = _exact_text(key)
                    raise ValueError(
                        "unreachable command name in registry: "
                        f"{shown[:64]!r}" if shown is not None else
                        "unreachable command name in registry: "
                        f"{type(key).__name__}")
                if normalized in seen:
                    raise ValueError(
                        f"duplicate command in registry: {normalized}")
                seen[normalized] = key
        # Plain-text aliases for reply-keyboard menu buttons
        # (``"Status"`` -> ``"/status"``): button taps arrive as
        # ordinary message text, not slash commands.  Keys are
        # stripped/case-folded/whitespace-folded; values strip to
        # a reachable slash command (junk values drop — a menu
        # button must never resolve to arbitrary text); a
        # conflicting duplicate key refuses.  The owner check
        # below still applies exactly as for slash commands.
        self.aliases: dict[str, str] = {}
        # Exact container, stored text (tg6b): an alias value
        # stored "/status" whose strip()/split() claimed
        # "/pause" once turned the Status menu tap into /pause.
        for key, value in (aliases or {}).items() \
                if type(aliases) is dict else ():
            key, value = _exact_text(key), _exact_text(value)
            if key is None or value is None \
                    or len(key) > 256 or len(value) > 1024:
                # Bounded (tg8a): menu aliases are short; a huge
                # key/value was strip/split copied whole here.
                continue
            alias_key = " ".join(key.strip().lower().split())
            target = value.strip()
            target_name = _normalize_command_name(
                target.split()[0] if target.split() else "")
            if not alias_key or target_name is None:
                continue
            target_args = target.split()[1:]
            target = target_name + (
                " " + " ".join(target_args) if target_args else "")
            if alias_key in self.aliases \
                    and self.aliases[alias_key] != target:
                raise ValueError(
                    f"conflicting command alias: {alias_key!r}")
            self.aliases[alias_key] = target

    def dispatch(self, update: dict, ctx: CommandContext,
                 _pin=[]) -> tuple[  # noqa: B006
                     CommandResult | None, str | None]:
        """Return (result, reply_chat_id).  ``(None, None)`` = ignore
        silently (not a command, not the owner, nothing to say).
        Total on junk shapes: a malformed update (non-dict message,
        non-text text, junk chat/from) is ignored, never raised
        into the poll loop."""
        # Pin stack (tg16b): a handler mutating router
        # owner slots, _MIRROR_ID, vocabularies or env
        # mid-dispatch and re-entering dispatch minted
        # mirror authority before any restore ran.  A
        # same-thread re-entry first restores the pinned
        # snapshot, so mutation mints nothing.
        if _pin and _pin[-1][0] == threading.get_ident():
            _dispatch_restore(_pin[-1][1], _pin[-1][2])
        # Snapshot authority config once (tg6b): a flipping
        # owner_user_id property once passed the gate as the
        # owner, then routed the sensitive reply to the mirror.
        # Unreadable attributes fail closed, never crash the
        # poll loop (tg7a evil getattr): owner slots become
        # junk (nobody), bot_username becomes junk (suffixed
        # commands ignored, plain ones untouched), the denial
        # hook/aliases drop, the registry reads empty.
        def _snap(attr, fallback):
            try:
                return getattr(self, attr)
            except BaseException:  # noqa: BLE001 — evil getattr
                return fallback

        _unreadable = object()
        owner_chat_id = _snap("owner_chat_id", _unreadable)
        owner_user_id = _snap("owner_user_id", _unreadable)
        if owner_chat_id is _unreadable \
                or owner_user_id is _unreadable:
            # Either owner slot unreadable = nobody (tg7a): an
            # unreadable explicit user id must not fall back to
            # the legacy chat gate it may have been restricting.
            owner_chat_id = owner_user_id = object()
        bot_username = _snap("bot_username", object())
        on_denied = _snap("on_denied", None)
        _aliases = _snap("aliases", {})
        aliases = dict.copy(_aliases) \
            if type(_aliases) is dict and len(_aliases) <= 4096 \
            else {}
        _registry = _snap("registry", {})
        # Snapshot the registry itself (tg8a): it stayed live
        # through the env/alias seams, so a seam swapping
        # registry["/pause"] between parse and entry lookup ran
        # a handler the owner never addressed.  Registrations
        # before dispatch still land (per-dispatch snapshot);
        # junk/huge registries resolve unknown as before.
        registry = dict.copy(_registry) \
            if type(_registry) is dict and len(_registry) <= 4096 \
            else {}
        msg, edited = _msg_and_edited(update)
        # Authority scalars BEFORE any env/alias seam (tg7a
        # TOCTOU): the gate, welcome and routing judge this
        # snapshot, never a re-read of the mutable update.
        junk, sender, chat_id, ctype = _authority_snapshot(msg)
        raw_text = _exact_text(msg.get("text"))
        if raw_text is not None and len(raw_text) > 8192:
            # Telegram messages cap at 4096 chars (tg7a): a huge
            # crafted text was split/copied pre-auth and carried
            # whole into the denied trace.  Silence, no trace.
            return None, None
        text = raw_text.strip() if raw_text is not None else ""
        via_alias = False
        if not text.startswith("/"):
            alias = _exact_text(
                aliases.get(" ".join(text.lower().split())))
            if not alias:
                return None, None
            text = alias
            via_alias = True
        if not text.startswith("/") or len(text) > 8192:
            return None, None
        parts = text.split()
        token, args = parts[0], parts[1:]
        suffixed = "@" in token
        if suffixed:
            # /cmd@OtherBot is addressed to another bot sharing
            # the chat — executing it here once ran /pause aimed
            # at a different bot.  A suffixed command runs ONLY
            # when the suffix is this bot's configured username
            # (case-insensitive); an empty suffix, or no username
            # configured to verify against, is ignored.  Plain
            # unsuffixed commands are untouched.
            name, suffix = token.split("@", 1)
            if bot_username is not None:
                configured_raw = bot_username
            else:
                # config8b: stored rows only — a lying environ
                # get() named another bot and its suffixed
                # commands executed here; ambiguous duplicates
                # name nobody.
                from .outbox import _env_authority
                configured_raw, _amb, _present = _env_authority(
                    "GS_TELEGRAM_BOT_USERNAME")
                if _amb:
                    configured_raw = None
            configured = _norm_bot_username(configured_raw)
            if configured is None \
                    or _norm_bot_username(suffix, strip_at=False) \
                    != configured:
                return None, None
        else:
            name = token
        name = name.lower()

        def _denied_trace() -> None:
            # One journal line per gated-out command (via
            # on_denied) so a mis-set owner id / refused shape
            # never reads as silence.  Never raised into dispatch.
            if on_denied is not None:
                try:
                    # Redacted at the source (tg11a): one
                    # runner journaled the trace verbatim, so a
                    # gated-out "/pause signingkey=..." leaked
                    # into the journal whole.
                    on_denied(chat_id, sender, _scrub_long_runs(
                        _redact_text(text)))
                except BaseException:  # noqa: BLE001 — denial hook never
                    _log.debug("denied-command hook failed",
                               exc_info=True)

        if edited and name not in _READ_ONLY_COMMANDS:
            # An edit re-delivers the message: read-only commands
            # may answer again, write/mutating ones must not
            # re-execute (a typo fix on /pause or /set is not a
            # second order).  Unknown commands fail closed too.
            # The refusal still leaves its denied trace.
            _denied_trace()
            return None, None
        if not _owner_verdict(junk, sender, chat_id, ctype,
                              owner_chat_id, owner_user_id):
            # Alert recipient /start (owner order 2026-12-12):
            # extra alert/signal recipients get a welcome so they
            # know delivery is armed; every other command stays
            # silent and owner-gated.  LITERAL, non-edited
            # ``/start`` only (an alias tap, an edit re-delivery
            # or a suffixed spelling must not re-trigger it),
            # own DM only (chat id == sender id, private type
            # when present), never on behalf of a chat / a bot.
            if (name == "/start" and not edited and not via_alias
                    and not suffixed and token == "/start"
                    and not junk
                    and (ctype is None or ctype == "private")
                    and sender is not None
                    and chat_id == sender
                    and sender in _alert_recipient_ids()):
                return CommandResult(text=(
                    "👋 You're connected to GoldenSwing alerts.\n"
                    "You'll receive trade alerts and signals here "
                    "as they fire.\n"
                    "This is a receive-only feed — commands are "
                    "owner-only.")), chat_id
            _denied_trace()
            return None, None            # silent: never confirm we exist
        # Reply routing, inverted: ONLY the public navigation
        # commands answer in the asking chat.  Everything else —
        # known, unknown, malformed, handler error — goes to the
        # owner's DM when his id is known (explicit user id, else
        # a positive owner chat id IS his DM).  Unknown owner id
        # keeps the asking chat — there is nowhere safer known.
        reply_chat = reply_chat_for_command(
            name, chat_id, owner_chat_id, owner_user_id)
        # Unbound (tg10a): a lying router subclass overriding
        # _registry_entry swapped the handler the owner addressed.
        entry = CommandRouter._registry_entry(self, name, registry)
        if entry is None:
            # Echo bounded + sendable + redacted: a 5k-char /
            # surrogate / token-shaped command name must not ride
            # back whole.
            shown = _scrub_long_runs(
                _redact_text(_clean_text(name)[:64]))
            return CommandResult(
                text=f"unknown command {shown} — /help lists the commands."), \
                reply_chat
        try:
            _desc, handler = entry
            if not callable(handler):
                raise TypeError("handler is not callable")
        except (TypeError, ValueError):
            return CommandResult(
                text=f"{name} failed: registry entry is malformed"), \
                reply_chat
        # Captured locals (tg14b): a handler rebinding
        # _dispatch_restore itself must not skip the restore
        # that un-poisons the next dispatch.
        _restore = _dispatch_restore
        _snapshot = _dispatch_snapshot(self)
        _pin.append((threading.get_ident(), self, _snapshot))
        try:
            result = handler(ctx, args)
        except BaseException as exc:  # noqa: BLE001
            # win7b: SystemExit from a dying collaborator
            # propagated and killed the poll/worker loop; a
            # command never breaks the loop, whatever it raises.
            _restore(self, _snapshot)
            if _pin and _pin[-1][1] is self:
                _pin.pop()
            return CommandResult(
                text=f"{name} failed: {_safe_exc(exc)}"), reply_chat
        _restore(self, _snapshot)
        if _pin and _pin[-1][1] is self:
            _pin.pop()
        if not isinstance(result, CommandResult):
            # A handler returning junk once crashed the reply path
            # (result.text on a str) — name it, never silence.
            return CommandResult(
                text=f"{name} failed: handler returned "
                     f"{type(result).__name__}, not a CommandResult"), \
                reply_chat
        try:
            caption_only = getattr(
                result, "_caption_only", False) is True
        except BaseException:  # noqa: BLE001 — evil getattr
            caption_only = True
        # Read each field once into an exact result the sender
        # can trust (tg6b subclass properties; tg12b a result
        # constructed under vocabularies the handler rebound
        # is re-cleaned under the restored ones).
        try:
            result = CommandResult(
                text=result.text, document=result.document,
                photo=result.photo, caption=result.caption,
                reply_markup=result.reply_markup)
            result._caption_only = caption_only
        except BaseException as exc:  # noqa: BLE001
            return CommandResult(
                text=f"{name} failed: unreadable result "
                     f"({_safe_exc(exc)})"), reply_chat
        _chat, _user, _src = effective_owner_gate(
            owner_chat_id, owner_user_id)
        if reply_chat != _user and caption_only:
            # Caption-only substance (tg11a) is attachment
            # material wearing text dress — withheld whole
            # outside the owner's DM.
            result = CommandResult(text=(
                "⚠️ attachment withheld outside the owner's DM "
                "— ask again in DM"))
        elif reply_chat != _user and (
                result.document is not None
                or result.photo is not None
                or result.caption is not None
                or result.reply_markup is not None):
            # Public navigation in the asking chat (tg8a): the
            # mirror sits in that group, so a /help handler's
            # document/photo/buttons must not ride along —
            # attachments and Execute buttons are owner-DM
            # material whatever handler produced them.  Text
            # still lands; a document-only reply names itself.
            result = CommandResult(text=result.text or (
                "⚠️ attachment withheld outside the owner's DM "
                "— ask again in DM"))
        return result, reply_chat

    def _registry_entry(self, name: str, registry=None):
        """Registry entry for a normalized name, resolving keys
        registered in a non-canonical spelling (``/Status``).
        Ambiguous duplicates inserted after construction resolve
        to None (unknown) rather than picking a shadow handler.
        ``registry`` is dispatch's snapshot (tg7a); a direct
        call reads the attribute once, unreadable = unknown."""
        if registry is None:
            try:
                registry = self.registry
            except BaseException:  # noqa: BLE001 — evil getattr
                return None
        # Exact dict, stored entry (tg6b): a dict subclass
        # lying in __getitem__ once ran the /pause handler for
        # /status; a list-subclass entry lying in __iter__
        # unpacked to a different handler than it stored.
        if type(registry) is not dict:
            return None
        # win7b: the registry is live (extension contract) — a
        # concurrent registration during the key snapshot raised
        # RuntimeError into dispatch. Retry the snapshot; a
        # registry that will not sit still resolves unknown.
        keys = None
        for _attempt in range(3):
            try:
                keys = list(dict.keys(registry))
                break
            except RuntimeError:
                continue
        if keys is None:
            return None
        if len(keys) > 4096:
            return None                # degenerate registry
        matches = [k for k in keys
                   if _normalize_command_name(k) == name]
        if len(matches) != 1:
            return None
        try:
            entry = dict.__getitem__(registry, matches[0])
        except KeyError:
            return None
        # Stored items via the base class: a list/tuple subclass
        # lying in __iter__ unpacks to what it stores (tg6b).
        if isinstance(entry, tuple):
            entry = tuple.__getitem__(entry, slice(None))
        elif isinstance(entry, list):
            entry = list.__getitem__(entry, slice(None))
        else:
            # Present but junk-shaped: dispatch names it
            # malformed, never unknown, and never unpacks a
            # lying iterator (tg6b).
            return ()
        return entry if len(entry) == 2 else ()


# ------------------------------------------------------------------ helpers

#: A full journal scan (records() / records_with_health()) loads
#: the whole file as Python dicts — a ~2GB journal is ~4-8GB in
#: RAM, and on a 2GB box that IS the OOM kill. Journals above
#: this size are never full-scanned while the incremental index
#: builds; the commands answer from the bounded tail instead, or
#: say the index is still building (see read_journal_records).
#: (OOM + RDP-survival fix, 2026-12-10: /status during the ~30s
#: build window was the trigger that killed the box.)
_JOURNAL_FULL_SCAN_MAX_BYTES = 64 * 1024 * 1024

#: Records the tail fallback reads (the last open, the latest
#: evaluations, the playbook of a recent open all live near the
#: end of the append-only journal).
_TAIL_RECORDS = 2000


def _tail_records(journal, n: int = _TAIL_RECORDS) -> list[dict]:
    """The journal's last ``n`` records, bounded — the tail read
    the fallbacks use instead of a full scan. Journals with
    tail_records read the tail by seeking from the end; plainer
    journals stream through iter_records keeping only the last
    n (a deque — bounded memory, never the whole file)."""
    tail = getattr(journal, "tail_records", None)
    if callable(tail):
        return tail(n)
    from collections import deque

    return list(deque(journal.iter_records(), maxlen=n))


def _today_utc() -> str:
    """Today's NY trading-day date (name kept for callers):
    Sunday evening is already Monday; UTC midnight must not
    split the evening session's P&L (dayroll lane)."""
    from ..live.market_hours import trading_day
    day = trading_day()
    return day.isoformat() if day is not None else \
        datetime.now(timezone.utc).date().isoformat()


def _open_position_lines(ctx: CommandContext) -> list[str]:
    """Open paper positions with approximate current R."""
    if ctx.paper is None:
        return ["(paper executor not attached)"]
    positions = ctx.paper.positions()
    if not positions:
        return [fmt_none()]
    pb_by_alert: dict[str, str] = {}
    if ctx.journal is not None:
        journal = ctx.journal
        refresh = getattr(journal, "refresh_index", None)
        if callable(refresh):
            try:
                refresh()
            except Exception:  # noqa: BLE001, S110 - refresh is
                # best-effort; a failed refresh falls back to the
                # full scan below
                pass
        if getattr(journal, "index_ready", False):
            for aid, r in journal.index_opens().items():
                pb_by_alert[aid] = r.get("playbook", "?")
        else:
            # Index not ready: the tail, never the full scan —
            # records() on the live ~2GB journal is the OOM kill.
            for r in _tail_records(journal):
                if r.get("type") == "open" and r.get("alert_id"):
                    pb_by_alert[r["alert_id"]] = r.get("playbook", "?")
    lines = []
    for p in positions:
        side = "LONG 🟢" if p.direction > 0 else "SHORT 🔴"
        pb = pb_by_alert.get(p.alert_id, "")
        risk_dist = abs((p.entry_price or 0) - (p.sl or 0))
        r_now = "?"
        if ctx.last_price and risk_dist > 0:
            r_val = p.direction * (ctx.last_price - p.entry_price) \
                / risk_dist
            r_now = fmt_r(r_val)
        lines.append(
            f"#{p.ticket} {pb} {side} {p.symbol} {p.volume:.2f} lots "
            f"@ {fmt_code(f'{p.entry_price:,.1f}')} "
            f"sl {fmt_code(f'{p.sl:,.1f}')} now ≈{r_now}")
    return lines


# ------------------------------------------------------------------ commands

@command("/help", "list the commands")
def _help(ctx: CommandContext, args: list[str]) -> CommandResult:
    lines = [fmt_section("📋", "GoldenSwing commands:"), ""]
    for name in sorted(COMMANDS, key=str):
        normalized = _normalize_command_name(name)
        entry = COMMANDS[name]
        if normalized is None or not isinstance(entry, (tuple, list)) \
                or len(entry) != 2:
            continue
        lines.append(f"{fmt_code(normalized)} — "
                     f"{_single_line(entry[0], 200)}")
    lines += ["", fmt_next_cta("/status", "/trades", "/health")]
    return CommandResult(text="\n".join(lines))


@command("/status", "loop health: feed, open positions, today's P&L, last signal")
def _status(ctx: CommandContext, args: list[str]) -> CommandResult:
    from goldenswing.execution.reporting import trade_book_scan
    fs = ctx.feed_status or {}

    lines = [fmt_section("📊", "PAPER LOOP STATUS"), "",
             fmt_section("📡", "Feed"),
             fmt_feed_line(fs, ctx.last_bar_time, None), "",
             fmt_section("📈", "Open Paper Positions")]
    lines += _open_position_lines(ctx)

    today = _today_utc()
    todays = trade_book_scan(ctx.journal, today)[0] \
        if ctx.journal else []
    # Unknown R (None) is excluded and counted, never summed
    # as a fabricated 0 and never a crash.
    _known_r = [t["r_net"] for t in todays
                if isinstance(t.get("r_net"), (int, float))
                and not isinstance(t.get("r_net"), bool)
                and math.isfinite(t["r_net"])]
    day_r = sum(_known_r)
    day_r_unknown = len(todays) - len(_known_r)
    _known = [t["pnl_money"] for t in todays
              if t.get("pnl_money") is not None]
    day_pnl = sum(_known)
    day_pnl_unknown = len(todays) - len(_known)
    lines += ["", fmt_section("📅", "Today (trading day)"),
              f"today (trading day): {len(todays)} closed, "
              f"{fmt_r(day_r)}"
              + (f" (+{day_r_unknown} R unknown, excluded)"
                 if day_r_unknown else "")
              + f" ({fmt_pnl(day_pnl, day_pnl_unknown)})"]
    last_open = None
    if ctx.journal:
        journal = ctx.journal
        refresh = getattr(journal, "refresh_index", None)
        if callable(refresh):
            try:
                refresh()
            except Exception:  # noqa: BLE001, S110 - refresh is
                # best-effort; a failed refresh falls back to the
                # full scan below
                pass
        if getattr(journal, "index_ready", False):
            last_open = journal.index_last_open()
        else:
            # Index not ready: the tail, never the full scan —
            # records() on the live ~2GB journal is the OOM kill.
            opens = [r for r in _tail_records(journal)
                     if r.get("type") == "open"]
            if opens:
                last_open = max(opens, key=lambda r: r.get("ts") or "")
    if last_open:
        lines.append(f"last signal: {last_open.get('playbook', '?')} "
                     f"{last_open.get('ts', '?')}")
    else:
        lines.append("last signal: none journaled yet")
    lines.append(fmt_next_cta("/trades", "/health", "/report"))
    return CommandResult(text="\n".join(lines))


@command("/trades", "last N paper trades with R multiples (default 5)")
def _trades(ctx: CommandContext, args: list[str]) -> CommandResult:
    from goldenswing.execution.reporting import recent_trades
    if args:
        parsed = _ascii_digits_value(args[0], 20)
        if parsed is None:
            return CommandResult(text="usage: /trades [n]  (1–20)")
        n = max(1, parsed)
    else:
        n = 5
    if ctx.journal is None:
        return CommandResult(text="no journal attached.")
    trades = recent_trades(ctx.journal, n)
    if not trades:
        return CommandResult(text="no closed paper trades yet.")
    lines = [fmt_section("📊", f"last {len(trades)} paper trades:"), ""]
    for t in trades:
        side = "LONG 🟢" if t["direction"] > 0 else "SHORT 🔴"
        ts = (t["closed_ts"] or "?")[:16].replace("T", " ")
        lines.append(f"{ts} {t['playbook']} {side} "
                     f"{fmt_r(t['r_net'])} ({t['reason']})")
    lines.append(fmt_next_cta("/status", "/report", "/recap"))
    return CommandResult(text="\n".join(lines))


# ------------------------------------------------------------ journal reads
# One honest read shape for every journal card (/journal, /health,
# both registries): a failed read renders as a failure line, and
# lines the tolerant reader had to skip are counted on the card —
# never a silent "records: 0" for a journal that merely hiccuped.

def _journal_size_bytes(ctx: CommandContext) -> int | None:
    """On-disk journal size from whichever source knows it
    (``size_bytes()``, the journal's path, ctx.journal_path);
    None when no source can say.  Junk/negative/raising sources
    are unknown, never a crash and never a fake zero."""
    journal = ctx.journal
    size = getattr(journal, "size_bytes", None)
    try:
        size = size() if callable(size) else size
    except Exception:  # noqa: BLE001 — a junk size source is unknown
        size = None
    if isinstance(size, int) and not isinstance(size, bool) \
            and size >= 0:
        return size
    for candidate in (getattr(journal, "path", None),
                      getattr(ctx, "journal_path", None)):
        if candidate:
            try:
                return Path(candidate).stat().st_size
            except (OSError, TypeError, ValueError):
                continue
    return None


def _refresh_journal_index(journal) -> None:
    refresh = getattr(journal, "refresh_index", None)
    if callable(refresh):
        try:
            refresh()
        except Exception:  # noqa: BLE001, S110 - refresh is
            # best-effort; the index_ready check decides the path
            pass


def journal_summary(ctx: CommandContext):
    """(count, bad_lines, last_record, error) for ctx.journal —
    the count + last-record facts /health and /journal render,
    WITHOUT loading the journal.

    The journal's incremental index answers in O(1) when ready
    (whether or not it exposes refresh_index); plainer journals
    fall back to :func:`read_journal_records` and the count/last
    are derived from the loaded list.  Index answers are
    shape-checked — junk counts are an error, never rendered.
    """
    journal = ctx.journal
    if journal is None:
        return None, 0, None, "no journal attached"
    _refresh_journal_index(journal)
    if getattr(journal, "index_ready", False):
        try:
            count = journal.index_record_count()
            bad = journal.index_bad_lines()
            last = journal.index_last_record()
        except Exception as exc:  # noqa: BLE001 — named, not silent
            return None, 0, None, _safe_exc(exc)
        if isinstance(count, bool) or not isinstance(count, int) \
                or count < 0 or isinstance(bad, bool) \
                or not isinstance(bad, int) or bad < 0:
            return None, 0, None, "journal index returned junk counts"
        return count, bad, last if isinstance(last, dict) else None, None
    records, bad, error = read_journal_records(ctx)
    if error is not None:
        return None, 0, None, error
    return (len(records), bad, records[-1] if records else None, None)


def read_journal_records(ctx: CommandContext):
    """(records, bad_lines, error) for ctx.journal.

    On success error is None; on failure records is None and error
    names what went wrong.  Journals with records_with_health()
    (TradeJournal) report their skipped-line count; plainer
    journals read through records() with a zero count.

    A journal over the full-scan cap is NEVER full-scanned —
    index ready or not, this function returns the whole file as
    Python dicts, and loading the live ~2GB journal is ~4-8GB
    in RAM and kills the 2GB box (OOM + RDP-survival fix,
    2026-12-10).  Callers that only need counts use
    :func:`journal_summary`, which the index answers in O(1).
    """
    journal = ctx.journal
    if journal is None:
        return None, 0, "no journal attached"
    _refresh_journal_index(journal)
    size = _journal_size_bytes(ctx)
    if size is not None and size > _JOURNAL_FULL_SCAN_MAX_BYTES:
        if getattr(journal, "index_ready", False):
            return None, 0, (
                f"journal too large for a full scan "
                f"({size / (1024 * 1024):.0f} MB journal) — "
                f"use the index summary instead")
        return None, 0, (
            f"journal index still building "
            f"({size / (1024 * 1024):.0f} MB journal) — "
            f"try again in a moment")
    try:
        with_health = getattr(journal, "records_with_health", None)
        if callable(with_health):
            records, bad = with_health()
        else:
            records, bad = journal.records(), 0
    except Exception as exc:  # noqa: BLE001 — named, redacted
        return None, 0, _safe_exc(exc)
    if not isinstance(records, list) \
            or isinstance(bad, bool) or not isinstance(bad, int) \
            or bad < 0:
        return None, 0, "journal read returned a junk shape"
    return records, bad, None

def journal_count_line(records, bad_lines: int) -> str:
    """'records: N' — with the skipped-line damage named when real.

    ``records`` is the loaded list, or the count itself (the
    summary path, which never loads the list)."""
    if isinstance(records, bool):
        n = "unknown"
    elif isinstance(records, int):
        n = records if records >= 0 else "unknown"
    else:
        try:
            n = len(records)
        except TypeError:
            n = "unknown"
    line = f"records: {n}"
    if isinstance(bad_lines, bool) or not isinstance(bad_lines, int) \
            or bad_lines < 0:
        bad_lines = 0
    if bad_lines:
        line += (f" ({bad_lines} unreadable line"
                 f"{'s' if bad_lines != 1 else ''} skipped)")
    return line


def journal_last_line(last: dict) -> str:
    """The 'last:' line from fields journal records actually carry.

    MT5 records have no ``seq`` (that belongs to the deterministic
    engine's journal), so seq renders only when present; type/ts
    always, alert_id/playbook when the record carries them.
    """
    if not isinstance(last, dict):
        return "last: unknown"
    bits = []
    if last.get("seq") is not None:
        bits.append(f"seq={fmt_code(last['seq'])}")
    bits.append(f"type={fmt_code(last.get('type', '?'))}")
    bits.append(f"ts={fmt_code(last.get('ts', '?'))}")
    for key in ("alert_id", "playbook"):
        if last.get(key):
            bits.append(f"{key}={fmt_code(last[key])}")
    return "last: " + " ".join(bits)


# ------------------------------------------------------------ /db delivery
#: Telegram's bot sendDocument hard cap (alerts/telegram.py refuses
#: anything over 50MB, decimal, up front).  A journal over the cap
#: used to earn the owner SILENCE: /db returned the raw path, the
#: sender refused it, and the reply path discarded the refusal.
DB_DOCUMENT_LIMIT_BYTES = 50_000_000
#: Generated /db fallbacks (gzip / slice) stay under this target so
#: the sender never refuses them either.
DB_ARTIFACT_TARGET_BYTES = 45_000_000


def _is_hardlinked(path: Path) -> bool:
    """True for a regular file with another directory entry:
    packing/sending it exports whatever inode was linked into
    the named slot, exactly like a symlink but invisible to
    is_symlink.  Unstatable paths are not hardlinks here —
    their own checks name them."""
    try:
        st = Path(path).stat()
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_nlink > 1


def _estimate_deflated_bytes(path: Path, samples: int = 3) -> float | None:
    """Estimated deflated size of a file from 1MB samples.

    Compresses up to ``samples`` 1MB windows (start / middle /
    end) at level 6 and returns size / mean-ratio. The record mix
    varies along a journal, so the estimate is rough (on the real
    43k journal: 16.5MB estimated vs 12.9MB true at level 6) —
    it is used ONLY as a pre-flight fit check: skip compression
    work that clearly cannot fit the send cap, never as a
    substitute for the real size check after the work. When the
    estimate says "fits" the real work still runs and is still
    checked; when it says "cannot fit" the answer falls to the
    slice / refusal immediately instead of burning minutes on a
    doomed whole-file compression (a 2GB journal gzips to ~100MB
    — over the 50MB cap — after minutes of CPU). Returns None
    when the file cannot be sampled.
    """
    import gzip
    import io

    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size == 0:
        return 0.0
    window = 1 << 20
    offsets = [0] if size <= window else [
        0, size // 2, max(0, size - window)]
    ratios: list[float] = []
    try:
        with path.open("rb") as fh:
            for off in offsets[:samples]:
                fh.seek(off)
                sample = fh.read(window)
                if not sample:
                    continue
                buf = io.BytesIO()
                with gzip.GzipFile(fileobj=buf, mode="wb",
                                  compresslevel=6) as gz:
                    gz.write(sample)
                got = len(buf.getvalue())
                if got:
                    ratios.append(len(sample) / got)
    except OSError:
        return None
    if not ratios:
        return None
    return size / (sum(ratios) / len(ratios))


def _gzip_journal(src: Path, out_path: Path,
                  max_bytes: int | None = None) -> Path:
    """Stream-gzip a journal file (never whole-file in memory).

    Level 6, not 9: on the real 43k journal (183MB) level 9
    took 8.6s for a 12.3MB gzip and level 6 takes 3.3s for
    12.9MB — a 2.6x speedup for 0.6MB, both far under the
    50MB cap. Level 9's extra squeeze is not worth the wait
    on a command path.

    Atomic via temp + replace: a pre-planted symlink at the
    predictable ``.gz`` name is replaced itself, never
    written through (it truncated the link target before);
    a FIFO/directory target refuses; a hardlink victim keeps
    its inode; ``max_bytes`` aborts the copy instead of
    filling the disk with an over-cap gzip; a secret-named
    journal/parent/target refuses (data11c); POSIX publish
    is fd-pinned against ancestor swaps."""
    import gzip
    src, out_path = Path(src), Path(out_path)
    if max_bytes is not None:
        if isinstance(max_bytes, bool) \
                or not isinstance(max_bytes, int):
            raise ValueError("gzip max_bytes must be an exact int")
        max_bytes = int.__int__(max_bytes)
    if _secret_path(src) or _secret_path(out_path):
        raise ValueError(
            "journal or gzip target is secret-named; "
            "gzip refused")
    _src_abs = src if src.is_absolute() else Path.cwd() / src
    if src.is_symlink() or not src.is_file() \
            or _is_hardlinked(src) \
            or any(a.is_symlink() for a in _src_abs.parents):
        raise ValueError(
            f"journal {_safe_name(src.name)} is a "
            "symlink/hardlink/not a regular file; "
            "gzip refused")
    if os.name == "posix":
        try:
            src_dir_fd = _open_dir_fd(src.parent)
            try:
                out_dir_fd = _open_dir_fd(
                    out_path.parent, create=True)
            except BaseException:
                os.close(src_dir_fd)
                raise
        except OSError as exc:
            raise ValueError(
                "gzip path is under a symlink; refusing"
            ) from exc
        tmp_fd = None
        tmp_name = None
        tmp_id = None
        try:
            try:
                _tst = os.stat(out_path.name,
                               dir_fd=out_dir_fd,
                               follow_symlinks=False)
                _bad_target = not (
                    stat.S_ISREG(_tst.st_mode)
                    or stat.S_ISLNK(_tst.st_mode))
            except FileNotFoundError:
                _bad_target = False
            if _bad_target:
                raise ValueError(
                    f"gzip target {out_path.name} is not a "
                    "regular file; refusing to write "
                    "through it")
            src_fd = os.open(
                src.name, os.O_RDONLY
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_NONBLOCK", 0),
                dir_fd=src_dir_fd)
            try:
                st = os.fstat(src_fd)
                if not stat.S_ISREG(st.st_mode) \
                        or st.st_nlink > 1:
                    raise ValueError(
                        "journal is not a regular file; "
                        "gzip refused")
                tmp_fd, tmp_name = _tmp_fd(
                    out_dir_fd, f".{out_path.name}.")
                tmp_id = _tmp_identity(tmp_fd)
                with os.fdopen(os.dup(src_fd), "rb") as f_in, \
                        gzip.GzipFile(
                            fileobj=os.fdopen(
                                os.dup(tmp_fd), "wb"),
                            mode="wb",
                            compresslevel=6) as f_out:
                    while True:
                        chunk = f_in.read(1 << 20)
                        if not chunk:
                            break
                        f_out.write(chunk)
                        if max_bytes is not None:
                            f_out.flush()
                            if os.fstat(tmp_fd).st_size \
                                    > max_bytes:
                                raise ValueError(
                                    "gzip exceeds the "
                                    "document cap")
            finally:
                os.close(src_fd)
            if not _tmp_intact(out_dir_fd, tmp_name, tmp_id):
                raise ValueError(
                    "gzip temp was swapped; refusing to "
                    "publish through it")
            # Replace swaps the directory entry inside the
            # pinned dir: a symlink/hardlink at the target
            # name is unlinked, its victim never truncated.
            _publish_tmp(tmp_name, out_path.name, tmp_id,
                         src_dir_fd=out_dir_fd,
                         dst_dir_fd=out_dir_fd)
            tmp_name = None
            return out_path
        except BaseException:
            _unlink_own_tmp(out_dir_fd, tmp_name, tmp_id)
            raise
        finally:
            if tmp_fd is not None:
                os.close(tmp_fd)
            os.close(src_dir_fd)
            os.close(out_dir_fd)
    absolute = out_path if out_path.is_absolute() \
        else Path.cwd() / out_path
    if any(p.is_symlink() for p in absolute.parents) \
            or (out_path.exists() and not out_path.is_symlink()
                and not out_path.is_file()):
        raise ValueError(
            f"gzip target {out_path.name} is not a regular "
            "file; refusing to write through it")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if any(p.is_symlink() for p in absolute.parents) \
            or (out_path.exists() and not out_path.is_symlink()
                and not out_path.is_file()):
        raise ValueError(
            f"gzip target {out_path.name} became a non-regular "
            "file; refusing to write through it")
    fd, tmp_name = tempfile.mkstemp(
        dir=str(out_path.parent),
        prefix=f".{out_path.name}.", suffix=".tmp")
    tmp_id = _tmp_identity(fd)
    os.close(fd)
    try:
        with src.open("rb") as f_in, gzip.open(
                tmp_name, "wb", compresslevel=6) as f_out:
            while True:
                chunk = f_in.read(1 << 20)
                if not chunk:
                    break
                f_out.write(chunk)
                if max_bytes is not None:
                    f_out.flush()
                    if os.path.getsize(tmp_name) > max_bytes:
                        raise ValueError(
                            "gzip exceeds the document cap")
        if out_path.exists() and not out_path.is_symlink() \
                and not out_path.is_file():
            raise ValueError(
                f"gzip target {out_path.name} became a "
                "non-regular file; refusing")
        if not _tmp_intact(None, tmp_name, tmp_id):
            raise ValueError(
                "gzip temp was swapped; refusing to publish")
        _publish_tmp(tmp_name, out_path.name, tmp_id,
                     target_path=out_path)
    except BaseException:
        _unlink_own_tmp(None, tmp_name, tmp_id)
        raise
    return out_path


def journal_db_result(ctx: CommandContext, *, not_found_text: str,
                      caption_prefix: str,
                      reply_markup: dict | None = None) -> CommandResult:
    """The /db answer for one journal file — honest and size-aware.

    Fits under the cap → the raw file, as always.  Over Telegram's
    50MB bot document limit → an explanatory text PLUS a lossless
    gzip of the whole journal; if even the gzip is over the cap,
    the newest records that fit ride as a slice labelled with the
    range it covers.  A fallback that fails to build is a text
    answer naming the failure — /db never answers with silence.
    """
    path = Path(ctx.journal_path) if ctx.journal_path else None
    if path is None or not path.exists():
        return CommandResult(text=not_found_text)
    _abs = path if path.is_absolute() else Path.cwd() / path
    if path.is_symlink() or not path.is_file() \
            or _is_hardlinked(path) \
            or any(a.is_symlink() for a in _abs.parents) \
            or _secret_path(path):
        # A symlinked journal name (or ancestor) packs/sends
        # whatever the link points at; a directory/FIFO is not
        # a journal document (the sender would block on it);
        # a secret-named journal/parent is never sent (data11c).
        return CommandResult(
            text=(f"📓 journal export refused: "
                  f"{_safe_name(path.name)} is a symlink, "
                  "hardlink, secret-named, or not a regular "
                  "file"),
            reply_markup=reply_markup)
    size = path.stat().st_size
    if size == 0:
        return CommandResult(
            text=(f"📓 journal export refused: {path.name} is "
                  "empty — an empty journal is not an export"),
            reply_markup=reply_markup)
    size_mb = size / 1e6
    caption = f"{caption_prefix} ({path.name})"
    if size <= DB_DOCUMENT_LIMIT_BYTES:
        note = (f" — {size_mb:.1f}MB; Telegram bot documents cap at 50MB"
                if size_mb > 40 else "")
        return CommandResult(document=path, caption=f"{caption}{note}",
                             reply_markup=reply_markup)
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else path.parent
    # Pre-flight: when the journal is so large that even its
    # compressed form cannot fit the cap, do NOT burn minutes
    # gzipping the whole file first — a 2GB journal gzips to
    # ~100MB, over the cap, after minutes of CPU, and the answer
    # is the slice either way. The estimate is rough, so it only
    # skips the clearly-doomed case; when it says "fits", the
    # real gzip still runs and is still checked below.
    gz_mb: float | None = None
    gz_estimated = False
    estimate = _estimate_deflated_bytes(path)
    if estimate is not None and estimate > DB_DOCUMENT_LIMIT_BYTES:
        gz_mb = estimate / 1e6
        gz_estimated = True
    if gz_mb is None:
        try:
            out_dir = _prepare_out_dir(out_dir)
            gz_path = _gzip_journal(
                path, out_dir / f"{path.name}.gz",
                max_bytes=DB_DOCUMENT_LIMIT_BYTES)
        except ValueError as exc:
            if "exceeds the document cap" not in str(exc):
                return CommandResult(
                    text=(f"📓 {path.name} is {size_mb:.1f}MB — over "
                          "Telegram's 50MB bot document limit, so "
                          "the raw journal can't be sent, and "
                          "building a compressed copy failed: "
                          f"{_safe_exc(exc)}"),
                    reply_markup=reply_markup)
            gz_mb = DB_DOCUMENT_LIMIT_BYTES / 1e6
            gz_path = None
        except Exception as exc:
            return CommandResult(
                text=(f"📓 {path.name} is {size_mb:.1f}MB — over Telegram's "
                      f"50MB bot document limit, so the raw journal can't "
                      f"be sent, and building a compressed copy failed: "
                      f"{_safe_exc(exc)}"),
                reply_markup=reply_markup)
        gz_size = gz_path.stat().st_size \
            if gz_path is not None else None
        if gz_size is not None:
            gz_mb = gz_size / 1e6
        if gz_size is not None \
                and gz_size <= DB_DOCUMENT_LIMIT_BYTES:
            return CommandResult(
                text=(f"📓 {path.name} is {size_mb:.1f}MB — over Telegram's "
                      f"50MB bot document limit, so the raw journal can't "
                      f"be sent. Sending a lossless gzip copy instead "
                      f"({gz_mb:.1f}MB — gunzip restores every record)."),
                document=gz_path,
                caption=f"{caption} (gzip — full journal, compressed)",
                reply_markup=reply_markup)
    # Even the gzip is over the cap (or the estimate said it
    # cannot fit): the newest records that fit.
    slice_error = None
    try:
        out_dir = _prepare_out_dir(out_dir)
        slice_path = out_dir / f"{path.stem}_recent.jsonl"
        prov = write_journal_slice(path, slice_path,
                                    DB_ARTIFACT_TARGET_BYTES)
    except Exception as exc:  # write_journal_slice swallows OSError
        prov = None
        slice_error = f"{_safe_exc(exc)}"
    if prov is None:
        return CommandResult(
            text=(f"📓 {path.name} is {size_mb:.1f}MB — over Telegram's "
                  f"50MB bot document limit; gzipped it is still "
                  f"{gz_mb:.1f}MB"
                  + (" (estimated — the full gzip was skipped"
                     if gz_estimated else "")
                  + ", and slicing the newest records failed"
                  + (f": {slice_error}" if slice_error else ".")),
            reply_markup=reply_markup)
    return CommandResult(
        text=(f"📓 {path.name} is {size_mb:.1f}MB — over Telegram's "
              f"50MB bot document limit, and even gzipped it is "
              f"{gz_mb:.1f}MB"
              + (" (estimated — the full gzip was skipped"
                 if gz_estimated else "")
              + f". Sending the newest {prov['records']} "
              f"records instead ({prov['first_ts']} → "
              f"{prov['last_ts']}). Use /harvest for a ZIP of the "
              f"full journal."),
        document=slice_path,
        caption=(f"{caption} (newest {prov['records']} records — "
                 f"the full journal is {size_mb:.1f}MB)"),
        reply_markup=reply_markup)


@command("/db", "send the paper journal database as a file")
def _db(ctx: CommandContext, args: list[str]) -> CommandResult:
    if args:
        return CommandResult(text="usage: /db")
    return journal_db_result(
        ctx, not_found_text="journal file not found.",
        caption_prefix="📓 paper journal")


@command("/report", "send the latest backtest/paper results as a file")
def _report(ctx: CommandContext, args: list[str]) -> CommandResult:
    from goldenswing.execution.reporting import build_report_file
    if ctx.journal is None:
        return CommandResult(text="no journal attached.")
    try:
        path = build_report_file(
            ctx.journal, out_dir=ctx.reports_dir,
            measured_oos=ctx.measured_oos or None)
    except Exception as exc:
        return CommandResult(
            text=f"report build failed: {_safe_exc(exc)}")
    return CommandResult(
        document=path,
        caption="📊 GoldenSwing paper-book report (fresh from the journal)")


# ------------------------------------------------------------------ /harvest
# One command that pulls EVERYTHING the signal bot owns — database +
# journal + state + results — into a single ZIP the owner can download
# from Telegram.  /db sends only the journal, /report sends only the
# report; /harvest is the full bundle for backup / audit / moving the
# bot to another machine (e.g. AWS).
#
# Scopes:
#   /harvest           — all (journal + state + results)
#   /harvest journal   — journal files only (*journal*.jsonl)
#   /harvest state     — paper_state + risk_state only (no journal)
#   /harvest results   — RESULTS.md + manifest + measured-OOS / modes /
#                        validation (no raw journal rows)
#
# Deliberately EXCLUDED (never in the bundle): market-data CSVs
# (hundreds of MB), *.pkl / *.joblib binaries, chart PNGs from
# alert_outbox, .venv, wheels.  Those are reproducible / bulky, not
# evidence.  A per-file 20MB cap + a 45MB ZIP cap (under Telegram's
# 50MB sendDocument limit) keep the send deliverable; oversize
# falls back to a slim bundle and says so in the manifest.

HARVEST_MAX_FILE_BYTES = 20 * 1024 * 1024
HARVEST_MAX_ZIP_BYTES = 45 * 1024 * 1024
HARVEST_SCOPES = ("all", "journal", "state", "results")
#: When a journal exceeds the per-file cap, a slice of its newest
#: records rides instead (step 12a): a harvest must never carry zero
#: journal — the SL-move sequence lives there and nowhere else.
HARVEST_JOURNAL_SLICE_BYTES = 18 * 1024 * 1024
#: Raw-input bound for one bundle shape: past this the full
#: bundle is never written just to discover it exceeds the ZIP
#: cap (a glob of tick CSVs could otherwise fill the disk
#: before the slim fallback runs).
HARVEST_MAX_RAW_BYTES = 256 * 1024 * 1024
HARVEST_MAX_MEMBERS = 1000
HARVEST_MAX_MANIFEST_BYTES = 1024 * 1024
HARVEST_MAX_RESULTS_BYTES = 5 * 1024 * 1024


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------- bundle zip safety
# Shared by /harvest (build_zip_bundle) and /statebundle: a bundle
# is an exfil-shaped surface, so symlinked members/ancestors are
# never followed (a planted link must not pack a secret file into
# the ZIP), arc names and the zip prefix are validated BEFORE any
# file is opened (no partial zip left by a late refusal), and the
# zip is built in a mkstemp sibling and replace-published into place —
# a symlinked final path is refused, never written through.

_ZIP_PREFIX_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _symlink_in_path(path: Path, stop_at: Path | None = None) -> bool:
    """True when ``path`` itself or any ancestor (up to but not
    including ``stop_at`` when given) is a symlink."""
    p = Path(path)
    chain = [p, *p.parents]
    for part in chain:
        if stop_at is not None and part == stop_at:
            break
        if part.is_symlink():
            return True
    return False


def _member_is_symlinked(path: Path, base: Path | None) -> bool:
    """A bundle member is unsafe when the file itself is a symlink
    or any directory between it and ``base`` (its data dir) is —
    following either packs whatever the link points at."""
    if path.is_symlink():
        return True
    if base is not None:
        try:
            rel = path.relative_to(base)
        except ValueError:
            rel = None
        if rel is not None:
            cur = base
            for part in rel.parts[:-1]:
                cur = cur / part
                if cur.is_symlink():
                    return True
            return False
    return _symlink_in_path(path.parent)


def _safe_name(value) -> str:
    """A name safe to echo in an error: redacted + bounded
    (data11c: a secret-shaped arcname/key rode the refusal
    verbatim into the reply)."""
    if not isinstance(value, str):
        return type(value).__name__
    return _export_redact_frozen(str.__str__(value))[:80]


def _validate_zip_prefix(zip_prefix) -> str:
    if not isinstance(zip_prefix, str) \
            or not _ZIP_PREFIX_RE.match(zip_prefix) \
            or ".." in zip_prefix:
        raise ValueError(
            f"bundle zip prefix {_safe_name(zip_prefix)!r} is "
            "not a plain filename prefix")
    return zip_prefix


def _validate_arcname(arc) -> str:
    """A safe ZIP member name, judged by the bundle contract's
    own validator: relative POSIX path, NFC-canonical, no
    traversal/absolute/drive/backslash shapes, no empty/dot
    segments, no Windows ADS colon, trailing dot/space, or
    reserved device name — respelled twins are refused at
    plan time, not discovered by the contract manifest after
    the zip is written."""
    if not isinstance(arc, str) or not arc or len(arc) > 512:
        raise ValueError(
            f"bundle arcname {_safe_name(arc)!r} is not safe")
    try:
        return _validate_member_name(arc)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"bundle arcname {_safe_name(arc)!r} is not safe: "
            f"{_export_redact(str(exc))[:120]}"
        ) from exc


#: Homoglyph/leet folds for canonical identity (data11c): a
#: Cyrillic-а twin member packed beside ``a.txt``; a leet
#: ``t0ken`` manifest key carried a secret past the name scan.
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x",
    "у": "y", "і": "i", "ј": "j", "ѕ": "s", "һ": "h",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H",
    "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X",
    "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o",
    "ρ": "p", "τ": "t", "χ": "x",
})
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "@": "a", "$": "s",
                       "!": "i"})


def _fold_text(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(
        ch for ch in folded
        if not unicodedata.category(ch).startswith("M")
        and unicodedata.category(ch) != "Cf")
    return folded.translate(_HOMOGLYPHS)


def _arc_key(arc: str) -> str:
    """Canonical member identity: folded + casefold, so
    ``A.txt``/``a.txt``, NFC/NFD, fullwidth and homoglyph
    twins are one member, never two that collide on the
    extracting filesystem (data11c)."""
    return _fold_text(str.__str__(arc)).casefold()


#: Secret vocabulary judged on the compact canonical key
#: (data11c): synonyms (passphrase/hmac/otp/mnemonic/seed/
#: auth/jwt/...), separator spellings (api-key/api.key/api
#: key) and encoded spellings all name the same secret.
_SECRET_KEY_RE = re.compile(
    r"token|secret|password|passwd|passphrase|passcode|"
    r"apikey|private|credential|authorization|bearer|session|"
    r"cookie|mnemonic|signature|keystore|masterkey|"
    r"accesscode|backupcode|verificationcode|recoveryphrase|"
    # Plain-English + glued-short-token vocabulary (data12c):
    # login/one-time/recovery code, card/account number,
    # authvalue/key_value and reversed spellings name the
    # same secret as their synonym forms.
    r"logincode|onetimecode|recoverycode|securitycode|"
    r"cardnumber|accountnumber|routingnumber|socialsecurity|"
    r"dateofbirth|passport|driverslicense|keyfile|keypair|"
    r"keyvalue|keydata|keyinfo|keychain|keyring|truststore|"
    r"dotenv|securityanswer|recoverywords|backupphrase|"
    r"seedphrase|csrf|xsrf|nekot|terces|drowssap|"
    r"(?:auth|pwd|otp|jwt|hmac|pin|seed|cred|creds)"
    r"(?:value|data|info|code|key|token|secret)|"
    r"^(?:auth|pwd|otp|jwt|hmac|pin|seed|cred|creds|login)"
    r"[0-9]*$|wallet|key$")
#: Short secret words judged as whole key tokens only, so an
#: honest ``config_fingerprint`` / ``author`` never refuses.
_SECRET_KEY_TOKENS = {
    "hmac", "otp", "totp", "mfa", "2fa", "seed", "pin",
    "auth", "pwd", "jwt", "ssh", "cvv", "cvc", "iban", "ssn",
    "csrf", "xsrf", "cred", "creds", "login", "dotenv",
}
_SECRET_MEMBER_RE = re.compile(
    r"(^|/)(\.env(\..*)?|id_(rsa|ed25519|ecdsa)(\.pub)?|"
    r"credentials?(\..*)?|.*\.(pem|key|p12|pfx)|"
    r".*(token|secret|password|api[_-]?key).*)", re.IGNORECASE)
_SECRET_SHAPE_RE = re.compile(
    r"(?:sk-live-|sk-proj-)[A-Za-z0-9_-]{6,}"
    r"|\b(?:sk-|gh[pousr]_)[A-Za-z0-9_-]{8,}"
    r"|github_pat_[A-Za-z0-9_]{8,}"
    r"|AKIA[0-9A-Z]{12,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}"
    r"|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|\b[0-9]{6,}:[A-Za-z0-9_-]{25,}\b")
_EXPORT_SECRET_KV_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"(hmac|seed|passphrase|auth|jwt|mnemonic|otp|totp|"
    r"private|signature|keystore|master[_\- ]?key|"
    r"access[_\- ]?code|"
    # Plain-English labels (data12c).
    r"login[_\- ]?code|one[_\- ]?time[_\- ]?code|"
    r"recovery[_\- ]?code|security[_\- ]?code|"
    r"card[_\- ]?number|account[_\- ]?number|"
    r"routing[_\- ]?number|social[_\- ]?security|"
    r"date[_\- ]?of[_\- ]?birth|passport|"
    r"seed[_\- ]?phrase(?:[_\- ]?value)?|"
    r"key[_\- ]?(?:value|file|pair|data)|"
    r"authvalue|authdata|pwdvalue|otpvalue|jwtvalue|"
    r"hmacvalue|pinvalue|seedvalue|security[_\- ]?answer|"
    r"csrf|xsrf|cvv|cvc|iban|ssn|cookie|session|login)"
    r"(\s*(?:[:=]|\bis\b)\s*)[^\s\"',}]+")
_SECRET_SEGMENTS = {
    "private", "keys", "key", "secrets", "secret", "vault",
    "passwd", "shadow", "authorizedkeys", "sshconfig",
    "envrc", "netrc", "npmrc", "pypirc", "gitcredentials",
    "aws", "ssh", "gnupg",
}


# Risk15c: chunked encoded key twins (b64/hex/b32/
# b32hex seamed by _ . / : ; |), NATO alfa/whisky and
# separated braille key twins loaded beside the honest
# halted/allow_live/trade_mode spelling through the
# export strict parse while state_io refused them.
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
    "yankee": "y", "zulu": "z", "underscore": "_",
    "slash": "/", "period": ".", "space": " ",
    "hyphen": "-"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_BRAILLE15.update({"⠌": "/", "⠸": "_", "⠨": "."})


def _dress15_key_readings(key) -> tuple:
    """Plain readings of a chunked/NATO/braille key."""
    if type(key) is not str or not key or len(key) > 512:
        return ()
    out: list = []
    for reading in (list(_tg16_readings(key))
                    + _config16_readings(key)):
        if reading not in out:
            out.append(reading)

    def add(candidate):
        if candidate and candidate != key \
                and candidate not in out and len(out) < 16 \
                and all(c.isprintable() or c.isspace()
                        for c in candidate):
            out.append(candidate)

    if any(c in _BRAILLE15 for c in key):
        add("".join(_BRAILLE15.get(
            c, " " if c in ".|;:" else c) for c in key))
    tokens = re.findall(r"[A-Za-z]+", key)
    if len(tokens) >= 3 and all(
            t.casefold() in _NATO15 for t in tokens):
        add("".join(_NATO15[t.casefold()] for t in tokens))
    joined = re.sub(
        r"(?<=[A-Za-z0-9+/=])[./:;|_]"
        r"(?=[A-Za-z0-9+/=])", "", key.strip())
    if joined != key.strip() and 4 <= len(joined) <= 512:
        if len(joined) % 2 == 0 and re.fullmatch(
                r"[0-9A-Fa-f]+", joined):
            try:
                add(bytes.fromhex(joined).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                pass
        stripped = joined.rstrip("=")
        for decoder, pad, upper in (
                (base64.b64decode, 4, False),
                (base64.urlsafe_b64decode, 4, False),
                (base64.b32decode, 8, True),
                (base64.b32hexdecode, 8, True)):
            try:
                body = stripped.upper() if upper else stripped
                body += "=" * (-len(body) % pad)
                add(decoder(body).decode("utf-8"))
            except (binascii.Error, ValueError,
                    UnicodeDecodeError):
                pass
    return tuple(out)


_PASS15_GUARDS = frozenset((
    "rate", "index", "count", "is", "was", "the", "only",
    "mode", "gate", "required", "redacted", "none",
    "null", "true", "false", "word", "code", "threshold",
    "criteria", "requirement", "requirements", "condition",
    "conditions", "check", "checks", "status", "result",
    "verdict", "value", "failed", "passed", "open",
    "closed", "demo", "live", "done", "fail", "failure",
    "a", "an", "to", "for", "with", "and", "or", "in",
    "on", "at", "by"))


def _redact_pass15(text: str) -> str:
    """Bare pass/pwd and metric-dress secret clause
    (risk15c): ``pass <value>`` / ``pass_rate=<secret>``
    leaked the export surface verbatim; a numeric
    counter (pwd_index=3) stands.  tg15b: bare ``pass.`` /
    ``pwd|`` separators and forged official_/verified_/
    genuine_/actual_ prefixes are the same clause; honest
    ``pass. done`` / ``pass_rate=0.87`` stand."""
    def _sub(match):
        raw = match.group(3) or match.group(5) or ""
        value = raw.strip(".,;:()[]{}\"'<>")
        if value.casefold() in _PASS15_GUARDS \
                or re.fullmatch(
                    r"[0-9]+(?:\.[0-9]+)?%?", value) \
                or value.casefold() in (
                    "<redacted>", "[redacted]") \
                or len(value) < 4:
            return match.group(0)
        head = match.group(0)[:len(match.group(0))
                               - len(raw)]
        return head + "<redacted>"

    return re.sub(
        r"(?i)(?<![A-Za-z0-9])"
        r"((?:(?:official|verified|genuine|actual|authenticated"
        r"|real|true|valid|recognized|recognised)[_-])?"
        r"(?:pass|pwd)"
        r"(?:[_ ](rate|index|count))?\b"
        r"\s*(?:is|was|are|were|:|=|\.|\||/|;|,)?\s*)(\S+)"
        r"|(?i:(?<![A-Za-z0-9])((?:token[_ ]count"
        r"|real[_ ]volume|true[_ ]range|official|session)\b"
        r"\s*(?:is|was|:|=)\s*)(\S+))", _sub, text)


def _decode_alias(text: str) -> str | None:
    """Whole-key encoded alias (data11c): percent/entity/
    unicode-escape/quoted-printable/base64/hex spellings of a
    key or filename segment are that key/segment."""
    token = text.strip()
    candidates = list(_dress15_key_readings(token))
    decoded = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16))
        if not 0xD800 <= int(m.group(1), 16) <= 0xDFFF
        else m.group(0), token)
    decoded = re.sub(r"\\x([0-9a-fA-F]{2})",
                     lambda m: chr(int(m.group(1), 16)), decoded)
    decoded = re.sub(r"%([0-9a-fA-F]{2})",
                     lambda m: chr(int(m.group(1), 16)), decoded)
    decoded = re.sub(r"&#x([0-9a-fA-F]+);",
                     lambda m: chr(int(m.group(1), 16)), decoded)
    decoded = re.sub(r"&#([0-9]+);",
                     lambda m: chr(int(m.group(1))), decoded)
    if decoded != token:
        candidates.append(decoded)
    if "=" in token and re.search(r"=[0-9A-Fa-f]{2}", token):
        candidates.append(re.sub(
            r"=([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), token))
    if re.fullmatch(r"[0-9A-Fa-f]+", token) \
            and len(token) % 2 == 0 and len(token) >= 4:
        try:
            candidates.append(
                bytes.fromhex(token).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Za-z0-9+/=_-]+", token) \
            and len(token) >= 4:
        padded = token.rstrip("=")
        padded += "=" * (-len(padded) % 4)
        try:
            candidates.append(base64.b64decode(
                padded, altchars=b"-_", validate=False,
            ).decode("utf-8"))
        except (binascii.Error, ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Z0-9]+={0,6}", token) \
            and len(token) >= 8:
        try:
            candidates.append(base64.b32hexdecode(
                token.rstrip("=")
                + "=" * (-len(token.rstrip("=")) % 8),
            ).decode("utf-8"))
        except (binascii.Error, ValueError,
                UnicodeDecodeError):
            pass
    usable = [cand for cand in candidates
              if cand and cand != token and cand.isprintable()
              and re.fullmatch(r"[A-Za-z0-9_ .\-/]+", cand)]
    # A reading naming a critical/secret field is the
    # alias (risk15c), never a gibberish decode beside it.
    for cand in usable:
        compact = re.sub(r"[^a-z0-9]", "",
                         cand.casefold())
        if compact in ("halted", "allowlive", "trademode",
                       "password", "passwd", "secret",
                       "token", "pwd", "passphrase",
                       "passcode", "credential",
                       "credentials", "owner", "identity",
                       "authenticatedowner", "realowner",
                       "trueowner", "validowner",
                       "recognizedowner", "recognisedowner",
                       "authenticatedidentity",
                       "valididentity"):
            return cand
    return usable[0] if usable else None


def _canon_key(key: str) -> str:
    """Compact canonical key identity (data11c): encoded,
    leet, homoglyph, diacritic and separator respellings of
    one key are one key (``a_b``/``a-b``/``a b``/``ab``)."""
    alias = _decode_alias(str.__str__(key))
    if alias is not None:
        return _canon_key(alias)
    folded = _fold_text(str.__str__(key)).casefold()
    folded = folded.translate(_LEET)
    return re.sub(r"[^a-z0-9]", "", folded)


def _encoded_secret_token(token: str, depth: int = 0) -> bool:
    """A base64/hex token decoding (possibly twice) to a
    secret shape is that secret (data11c)."""
    if depth > 3:
        return False
    if any(_secret_assignment16(reading)
           for reading in _tg16_readings(token)):
        return True
    candidates = []
    if re.fullmatch(r"[0-9A-Fa-f]+", token) \
            and len(token) % 2 == 0 and len(token) >= 24:
        try:
            candidates.append(bytes.fromhex(token))
        except ValueError:
            pass
    for form in (token, token[::-1]):
        padded = form.rstrip("=")
        padded += "=" * (-len(padded) % 4)
        try:
            candidates.append(base64.b64decode(
                padded, altchars=b"-_", validate=False))
        except (binascii.Error, ValueError):
            pass
    # Base32 and rot13 dress (data12c): the same secret shape
    # in another alphabet is still that secret.
    if re.fullmatch(r"[A-Z2-7]+={0,6}", token) \
            and len(token) >= 16:
        padded = token.rstrip("=")
        padded += "=" * (-len(padded) % 8)
        try:
            candidates.append(base64.b32decode(padded))
        except (binascii.Error, ValueError):
            pass
    candidates.append(
        token.translate(str.maketrans(
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            "abcdefghijklmnopqrstuvwxyz",
            "NOPQRSTUVWXYZABCDEFGHIJKLM"
            "nopqrstuvwxyzabcdefghijklm")).encode())
    # Risk14c: the secret shape in reversed/atbash dress
    # ("...-evil-ks") is that secret — only its base64 was
    # judged reversed before, never the plain shape.
    candidates.append(token[::-1].encode())
    candidates.append(
        token.translate(str.maketrans(
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            "abcdefghijklmnopqrstuvwxyz",
            "ZYXWVUTSRQPONMLKJIHGFEDCBA"
            "zyxwvutsrqponmlkjihgfedcba")).encode())
    for raw in candidates:
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if not decoded.isprintable():
            continue
        if _SECRET_SHAPE_RE.search(decoded) or re.search(
                r"(?i)(?:token|secret|password|api[_-]?key|"
                r"hmac|passcode|auth|seed)\s*[:=]", decoded):
            return True
        if _encoded_secret_token(decoded.strip(), depth + 1):
            return True
    return False


def _decoded_is_secret(raw: bytes) -> bool:
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return decoded.isprintable() and bool(
        _SECRET_SHAPE_RE.search(decoded) or re.search(
            r"(?i)(?:token|secret|password|api[_-]?key|"
            r"hmac|passcode|auth|seed|login|recovery)"
            r"[^A-Za-z0-9]{0,3}[:=]", decoded))


def _export_redact(text: str) -> str:
    """Export-surface redaction: the reply redactor plus the
    synonym vocabulary and encoded secret shapes a manifest
    value / RESULTS line can carry (data11c).  Grouped/
    wrapped encodings (data12c) — base64 in 4/8-char groups,
    hex byte pairs, quoted-printable and \\x runs — are the
    same secret with separators, and bracket/tag labels
    (``[token] X``) assign like ``token=`` does."""
    text = str.__str__(text)
    if (_tel17_bad(text) or _tel18_bad(text)) or (_cfg17_bad(text, secret_only=True) or _cfg18_bad(text, secret_only=True)):
        return "<redacted>"
    # config16c seam dress: a morse/puny/reversed/
    # caesar-of-encoded config label beside a plain
    # value redacts whole like the plain assignment.
    if any(re.search(
            r"(?i)\b(?:password|passwd|passphrase|"
            r"passcode|api[ _-]?key|bot[ _-]?token|"
            r"secret|token|credential)\b"
            r"\s*(?:is|was|:|=)\s*\S+", reading)
            for reading in _config16_readings(text)):
        return "<redacted>"
    text = _redact_text_frozen(text)
    text = re.sub(
        r"(?i)(?:\[(?:token|secret|password|auth)\]|"
        r"\((?:token|secret|password|auth)\))\s*\S+",
        "<redacted>", text)
    text = re.sub(
        r"(?is)<(token|secret|password|auth)>.*?</\1>",
        "<redacted>", text)
    text = re.sub(
        r"(?:=[0-9A-Fa-f]{2}){8,}",
        lambda m: "<redacted>" if _decoded_is_secret(bytes(
            int(m.group(0)[i + 1:i + 3], 16)
            for i in range(0, len(m.group(0)), 3)))
        else m.group(0), text)
    text = re.sub(
        r"(?:\\x[0-9A-Fa-f]{2}){8,}",
        lambda m: "<redacted>" if _decoded_is_secret(bytes(
            int(m.group(0)[i + 2:i + 4], 16)
            for i in range(0, len(m.group(0)), 4)))
        else m.group(0), text)
    text = re.sub(
        r"(?:[0-9A-Fa-f]{2}[ :]){11,}[0-9A-Fa-f]{2}",
        lambda m: "<redacted>" if _decoded_is_secret(
            bytes.fromhex(re.sub(r"[ :]", "", m.group(0))))
        else m.group(0), text)
    text = re.sub(
        r"(?:[A-Za-z0-9+/=_-]{4,8}[ \n]){2,}"
        r"[A-Za-z0-9+/=_-]{2,}",
        lambda m: "<redacted>" if _encoded_secret_token(
            re.sub(r"[ \n]", "", m.group(0)))
        else m.group(0), text)
    # Plain-English phrases (journal12c): pass word/code,
    # spaced IBAN and cvv dress the KV regex missed.
    text = re.sub(
        r"\b[A-Z]{2}\d{2}(?:[ ]\d{4}){3,}(?:[ ]\d{1,3})?\b",
        "<redacted>", text)
    text = re.sub(
        r"(?i)(?<![A-Za-z0-9])(pass[_\- ]?(?:word|code)|"
        r"recovery[_\- ]?phrase|seed[_\- ]?phrase|iban|cvv|cvc)"
        r"(\s+(?:(?:is|was)\b\s*:?\s*)?)"
        r"(?!(?:is|was)\b)(?!:?\s*<redacted>)\S+",
        r"\1\2<redacted>", text)
    text = _EXPORT_SECRET_KV_RE.sub(r"\1\2<redacted>", text)
    text = _redact_pass15(text)
    text = _SECRET_SHAPE_RE.sub("<redacted>", text)
    return re.sub(
        r"[A-Za-z0-9+/=_-]{12,}",
        lambda m: "<redacted>"
        if _encoded_secret_token(m.group(0)) else m.group(0),
        text)


_export_redact_frozen = _export_redact


def _secret_member_name(name) -> bool:
    """True when a member name / filename / parent-dir name
    is secret-named in any spelling (data11c): vocabulary
    synonyms, encoded/leet/homoglyph respellings, secret
    directory segments, or a secret-shaped name itself."""
    if not isinstance(name, str) or not name:
        return False
    text = str.__str__(name)
    if _SECRET_MEMBER_RE.search(text) \
            or _SECRET_SHAPE_RE.search(text) \
            or _redact_text(text) != text:
        return True
    for segment in text.replace("\\", "/").split("/"):
        if not segment or segment in (".", ".."):
            continue
        if _encoded_secret_token(segment):
            return True
        canon = _canon_key(segment)
        stem = _canon_key(segment.rsplit(".", 1)[0]) \
            if "." in segment else canon
        if canon in _SECRET_SEGMENTS \
                or stem in _SECRET_SEGMENTS \
                or _secret_key_name(segment) \
                or _secret_key_name(segment.rsplit(".", 1)[0]):
            return True
    return False


_HONEST_MANIFEST_KEYS = {
    "tokencount", "fencingtoken", "pinbar", "sessionname",
    "sessionindex", "sessionlabel", "sessiondate",
    "sessioncount", "sweepindex", "plannedtargets",
}


def _secret_key_name(key: str) -> bool:
    """A key/segment naming a secret in any spelling."""
    if _canon_key(key) in _HONEST_MANIFEST_KEYS:
        # Honest counters/labels (data13c): a token COUNT or
        # fencing counter is not the token itself.
        return False
    # Digit-suffixed short words (pwd123/auth2, data12c):
    # judged before leet folding turns digits into letters.
    raw_compact = re.sub(
        r"[^a-z0-9]", "",
        _fold_text(str.__str__(key)).casefold())
    if re.fullmatch(
            r"(?:auth|pwd|otp|jwt|hmac|pin|seed|cred|creds|"
            r"login)[0-9]+", raw_compact):
        return True
    canon = _canon_key(key)
    if _SECRET_KEY_RE.search(canon):
        return True
    alias = _decode_alias(str.__str__(key))
    folded = _fold_text(alias or str.__str__(key)).casefold()
    tokens = {t.translate(_LEET)
              for t in re.split(r"[^a-z0-9]+", folded) if t}
    return bool(tokens & _SECRET_KEY_TOKENS) \
        or canon in _SECRET_KEY_TOKENS


def _secret_parent_name(name) -> bool:
    """A parent directory that names itself a secret store
    (``hmac_vault``/``private``/``.ssh``/``keys``), judged
    tighter than a filename so an honest ancestor merely
    mentioning a secret word in a longer name is not a
    secret store (data11c)."""
    if not isinstance(name, str) or not name:
        return False
    if _canon_key(name) in _SECRET_SEGMENTS:
        return True
    folded = _fold_text(str.__str__(name)).casefold()
    tokens = [t.translate(_LEET)
              for t in re.split(r"[^a-z0-9]+", folded) if t]
    if not tokens or len(tokens) > 3:
        return False
    return _secret_key_name(name) or tokens[0] in (
        _SECRET_KEY_TOKENS | {"token", "secret", "password",
                              "private", "credential"})


def _secret_path(path) -> bool:
    """Secret-named file or immediate parent directory."""
    p = Path(path)
    return _secret_member_name(p.name) \
        or _secret_parent_name(p.parent.name)


def _plain_manifest(value, depth: int = 0, _seen=None):
    """Strict plain snapshot of a bundle manifest: stored
    entries/values only, exact str keys, no respelled
    duplicates, no secret-named keys, no arbitrary objects
    whose repr/deepcopy could leak or mutate mid-pack."""
    if depth > 8:
        raise ValueError("bundle manifest nested too deep")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _export_redact_frozen(str.__str__(value))
    if isinstance(value, float):
        plain = float.__float__(value)
        if not math.isfinite(plain):
            raise ValueError("bundle manifest is not strict JSON")
        return plain
    if isinstance(value, int):
        plain = int.__int__(value)
        if abs(plain) > 10 ** 15:
            raise ValueError("bundle manifest int out of band")
        return plain
    if isinstance(value, dict):
        seen = set() if _seen is None else _seen
        if id(value) in seen:
            raise ValueError("bundle manifest is circular")
        seen.add(id(value))
        try:
            out, canon_seen = {}, set()
            for k, sub in dict.copy(value).items():
                if not isinstance(k, str):
                    raise ValueError(  # noqa: TRY004
                        "bundle manifest key is not str")
                key = str.__str__(k)
                canon = _canon_key(key)
                if canon in canon_seen:
                    raise ValueError(
                        "bundle manifest key respells another "
                        "key; refusing to pack it")
                canon_seen.add(canon)
                # The key itself may BE the credential
                # (data11c); neither shape is echoed.
                if _secret_key_name(key) \
                        or _SECRET_SHAPE_RE.search(key) \
                        or _redact_text(key) != key \
                        or _encoded_secret_token(key):
                    raise ValueError(
                        "bundle manifest carries a secret-named "
                        "key; refusing to pack it")
                out[key] = _plain_manifest(sub, depth + 1, seen)
            return out
        finally:
            seen.discard(id(value))
    if isinstance(value, (list, tuple)):
        seen = set() if _seen is None else _seen
        if id(value) in seen:
            raise ValueError("bundle manifest is circular")
        items = list.copy(value) if isinstance(value, list) \
            else tuple.__getitem__(value, slice(None))
        seen.add(id(value))
        try:
            return [_plain_manifest(v, depth + 1, seen)
                    for v in items]
        finally:
            seen.discard(id(value))
    raise ValueError(
        f"bundle manifest value is not plain JSON: "
        f"{type(value).__name__}")


def _pin_member(path: Path):
    """(dev, ino, size) identity pinned at plan time."""
    st = path.stat()
    return (st.st_dev, st.st_ino, st.st_size)


def _open_dir_fd(path, create: bool = False) -> int:
    """Directory pinned by fd, every component O_NOFOLLOW
    (data11c): an ancestor swapped for a symlink after the
    checks cannot redirect a write where the link points.
    POSIX only; callers keep the path checks elsewhere.
    Relative paths walk from the pinned cwd, so a symlinked
    cwd ancestor is not re-judged."""
    path = Path(path)
    if path.is_absolute():
        dir_fd = os.open("/", os.O_RDONLY
                         | getattr(os, "O_DIRECTORY", 0))
        parts = path.parts[1:]
    else:
        dir_fd = os.open(".", os.O_RDONLY
                         | getattr(os, "O_DIRECTORY", 0))
        parts = tuple(part for part in path.parts
                      if part not in ("", "."))
    try:
        for part in parts:
            try:
                nxt = os.open(
                    part, os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=dir_fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, 0o700, dir_fd=dir_fd)
                nxt = os.open(
                    part, os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = nxt
    except BaseException:
        os.close(dir_fd)
        raise
    return dir_fd


def _tmp_fd(dir_fd: int, prefix: str):
    """(fd, name) unique temp created inside the pinned dir."""
    for _attempt in range(100):
        name = f"{prefix}{os.urandom(8).hex()}.tmp"
        try:
            fd = os.open(
                name, os.O_RDWR | os.O_CREAT | os.O_EXCL
                | getattr(os, "O_NOFOLLOW", 0),
                0o600, dir_fd=dir_fd)
            return fd, name
        except FileExistsError:
            continue
    raise OSError("cannot create bundle temp file")


def _tmp_identity(fd: int):
    st = os.fstat(fd)
    return (st.st_dev, st.st_ino)


def _tmp_intact(dir_fd, name: str, identity) -> bool:
    """The tmp NAME still is the inode we created/wrote
    (data12c, battery68 residual): a callback/race swapping
    the name for an attacker file/symlink/hardlink must
    neither publish that inode nor delete it in cleanup."""
    if identity is None or name is None:
        return False
    try:
        if dir_fd is None:
            st = os.lstat(name)
        else:
            st = os.stat(name, dir_fd=dir_fd,
                         follow_symlinks=False)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1 \
        and (st.st_dev, st.st_ino) == identity


def _unlink_own_tmp(dir_fd, name, identity) -> None:
    if name is not None and _tmp_intact(dir_fd, name, identity):
        try:
            if dir_fd is None:
                os.unlink(name)
            else:
                os.unlink(name, dir_fd=dir_fd)
        except OSError:
            pass


def _target_refused(dir_fd: int, name: str) -> bool:
    """Existing target is a symlink / non-regular file."""
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return not stat.S_ISREG(st.st_mode)


def _publish_tmp(tmp_name, target_name, tmp_id,
                 src_dir_fd=None, dst_dir_fd=None,
                 target_path=None) -> None:
    """Publish a written temp through replace_with_retry
    (journal12c, battery77 residual): fd-pinned where the
    caller pinned dirs, tmp identity verified before AND
    after publish — a tmp name swapped in the race window
    publishes a foreign inode, which is unlinked and
    refused, never left as the deliverable."""
    if not _tmp_intact(src_dir_fd, tmp_name, tmp_id):
        raise ValueError(
            "temp was swapped; refusing to publish through it")
    if src_dir_fd is None and dst_dir_fd is None:
        _replace_with_retry_frozen(tmp_name, target_path)
        st = os.lstat(target_path)
        if (st.st_dev, st.st_ino) != tmp_id:
            os.unlink(target_path)
            raise ValueError(
                "published file is not the temp inode; "
                "refusing it")
        return
    _replace_with_retry_frozen(
        tmp_name, target_name, _src_dir_fd=src_dir_fd,
        _dst_dir_fd=dst_dir_fd)
    st = os.stat(target_name, dir_fd=dst_dir_fd,
                 follow_symlinks=False)
    if (st.st_dev, st.st_ino) != tmp_id:
        os.unlink(target_name, dir_fd=dst_dir_fd)
        raise ValueError(
            "published file is not the temp inode; "
            "refusing it")


def _prepare_out_dir(out_dir: Path) -> Path:
    """Create ``out_dir`` refusing symlinked dir/ancestors
    and secret-named out/parent dirs (data11c)."""
    out_dir = Path(out_dir)
    if _secret_parent_name(out_dir.name) \
            or _secret_parent_name(out_dir.parent.name):
        raise ValueError(
            "bundle out_dir is secret-named; refusing")
    if os.name == "posix":
        try:
            os.close(_open_dir_fd(out_dir, create=True))
        except OSError as exc:
            raise ValueError(
                f"bundle out_dir {_safe_name(str(out_dir))} "
                "is under a symlink or not a directory; "
                "refusing to follow it") from exc
        return out_dir
    if _symlink_in_path(out_dir):
        raise ValueError(
            f"bundle out_dir {out_dir} is under a symlink; "
            "refusing to follow it")
    out_dir.mkdir(parents=True, exist_ok=True)
    if _symlink_in_path(out_dir) or not out_dir.is_dir():
        raise ValueError(f"bundle out_dir {out_dir} is not a directory")
    return out_dir


def _atomic_zip_write(out_dir: Path, zip_path: Path, write_fn,
                      max_bytes: int | None = None,
                      _pinned_fds=None) -> int:
    """Build the zip via a temp in ``out_dir`` + replace.
    A symlinked/non-regular final target is refused (never
    written through); any failure removes the temp and leaves
    no partial zip at the final path.  ``max_bytes`` refuses
    an over-cap build before it replaces anything.  On POSIX
    the out/target directories are fd-pinned (data11c): an
    ancestor swapped mid-write cannot redirect the temp, the
    publish, or the cleanup into a victim tree.  Callers that
    pinned the dirs before a long build pass ``_pinned_fds``
    (out_fd, zip_parent_fd); they stay the caller's to close.
    Returns final size."""
    out_dir, zip_path = Path(out_dir), Path(zip_path)
    if os.name != "posix":
        if _symlink_in_path(out_dir) \
                or _symlink_in_path(zip_path.parent):
            raise ValueError(
                f"bundle out_dir {out_dir} is under a symlink; "
                "refusing to follow it")
        if zip_path.is_symlink() or (zip_path.exists()
                                     and not zip_path.is_file()):
            raise ValueError(
                f"bundle target {zip_path.name} is a symlink "
                "or not a regular file; refusing to write "
                "through it")
        fd, tmp_name = tempfile.mkstemp(
            dir=str(out_dir), prefix=f".{zip_path.name}.",
            suffix=".tmp")
        tmp_id = _tmp_identity(fd)
        os.close(fd)
        try:
            write_fn(Path(tmp_name))
            if max_bytes is not None \
                    and os.path.getsize(tmp_name) > max_bytes:
                raise ValueError(
                    f"bundle {zip_path.name} exceeds the "
                    f"{max_bytes}-byte cap; refusing the build")
            if zip_path.is_symlink():
                raise ValueError(
                    f"bundle target {zip_path.name} became a "
                    "symlink; refusing to write through it")
            if not _tmp_intact(None, tmp_name, tmp_id):
                raise ValueError(
                    "bundle temp was swapped; refusing to "
                    "publish through it")
            os.chmod(tmp_name, 0o644)
            _publish_tmp(tmp_name, zip_path.name, tmp_id,
                         target_path=zip_path)
        except BaseException:
            _unlink_own_tmp(None, tmp_name, tmp_id)
            raise
        return zip_path.stat().st_size
    own_fds = _pinned_fds is None
    if own_fds:
        try:
            out_fd = _open_dir_fd(out_dir)
            try:
                zip_fd = _open_dir_fd(zip_path.parent)
            except BaseException:
                os.close(out_fd)
                raise
        except OSError as exc:
            raise ValueError(
                f"bundle out_dir {_safe_name(str(out_dir))} "
                "is under a symlink; refusing to follow it"
            ) from exc
    else:
        out_fd, zip_fd = (os.dup(_pinned_fds[0]),
                          os.dup(_pinned_fds[1]))
    tmp_fd = None
    tmp_name = None
    tmp_id = None
    try:
        if _target_refused(zip_fd, zip_path.name):
            raise ValueError(
                f"bundle target {zip_path.name} is a symlink "
                "or not a regular file; refusing to write "
                "through it")
        tmp_fd, tmp_name = _tmp_fd(out_fd, f".{zip_path.name}.")
        tmp_id = _tmp_identity(tmp_fd)
        # The writer opens the temp by its fd path: the inode
        # is the pinned one whatever the ancestors now claim.
        tmp_path = Path(f"/proc/self/fd/{tmp_fd}") \
            if os.path.exists("/proc/self/fd") \
            else out_dir / tmp_name
        write_fn(tmp_path)
        size = os.fstat(tmp_fd).st_size
        if max_bytes is not None and size > max_bytes:
            raise ValueError(
                f"bundle {zip_path.name} exceeds the "
                f"{max_bytes}-byte cap; refusing the build")
        if _target_refused(zip_fd, zip_path.name):
            raise ValueError(
                f"bundle target {zip_path.name} became a "
                "symlink; refusing to write through it")
        if not _tmp_intact(out_fd, tmp_name, tmp_id):
            raise ValueError(
                "bundle temp was swapped; refusing to "
                "publish through it")
        os.fchmod(tmp_fd, 0o644)
        _publish_tmp(tmp_name, zip_path.name, tmp_id,
                     src_dir_fd=out_fd, dst_dir_fd=zip_fd)
        tmp_name = None
        return os.fstat(tmp_fd).st_size
    except BaseException:
        _unlink_own_tmp(out_fd, tmp_name, tmp_id)
        raise
    finally:
        if tmp_fd is not None:
            os.close(tmp_fd)
        os.close(out_fd)
        os.close(zip_fd)


def _atomic_text_write(path: Path, text: str) -> Path:
    """Write a generated document atomically, never through a
    symlink/FIFO/hardlink victim: symlinked ancestors and a
    symlinked/non-regular target refuse; the temp+replace
    shape means a hardlinked target name gets a fresh inode
    and the other link keeps its bytes.  POSIX publish is
    fd-pinned (data11c)."""
    if not isinstance(text, str):
        raise TypeError("document text must be str")
    path = Path(path)
    if _secret_path(path):
        raise ValueError(
            "document path is secret-named; refusing")
    if os.name == "posix":
        try:
            parent_fd = _open_dir_fd(path.parent, create=True)
        except OSError as exc:
            raise ValueError(
                f"document path {_safe_name(str(path))} is "
                "under a symlink; refusing to write through "
                "it") from exc
        tmp_fd = None
        tmp_name = None
        tmp_id = None
        try:
            if _target_refused(parent_fd, path.name):
                raise ValueError(
                    f"document path {path.name} is a symlink/"
                    "not a regular file; refusing")
            tmp_fd, tmp_name = _tmp_fd(parent_fd, f".{path.name}.")
            tmp_id = _tmp_identity(tmp_fd)
            with os.fdopen(os.dup(tmp_fd), "w",
                           encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            if _target_refused(parent_fd, path.name):
                raise ValueError(
                    f"document path {path.name} became a "
                    "symlink; refusing")
            if not _tmp_intact(parent_fd, tmp_name, tmp_id):
                raise ValueError(
                    "document temp was swapped; refusing to "
                    "publish through it")
            _publish_tmp(tmp_name, path.name, tmp_id,
                         src_dir_fd=parent_fd,
                         dst_dir_fd=parent_fd)
            tmp_name = None
            return path
        except BaseException:
            _unlink_own_tmp(parent_fd, tmp_name, tmp_id)
            raise
        finally:
            if tmp_fd is not None:
                os.close(tmp_fd)
            os.close(parent_fd)
    absolute = path if path.is_absolute() else Path.cwd() / path
    if any(p.is_symlink() for p in absolute.parents) \
            or path.is_symlink() \
            or (path.exists() and not path.is_file()):
        raise ValueError(
            f"document path {path} is a symlink/not a regular "
            "file; refusing to write through it")
    path.parent.mkdir(parents=True, exist_ok=True)
    if any(p.is_symlink() for p in absolute.parents) \
            or path.is_symlink() \
            or (path.exists() and not path.is_file()):
        raise ValueError(
            f"document path {path} became a symlink/not a "
            "regular file; refusing to write through it")
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.",
        suffix=".tmp")
    tmp_id = _tmp_identity(fd)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if path.is_symlink():
            raise ValueError(
                f"document path {path} became a symlink; "
                "refusing to write through it")
        if not _tmp_intact(None, tmp_name, tmp_id):
            raise ValueError(
                "document temp was swapped; refusing")
        _publish_tmp(tmp_name, path.name, tmp_id,
                     target_path=path)
    except BaseException:
        _unlink_own_tmp(None, tmp_name, tmp_id)
        raise
    return path


@lru_cache(maxsize=4096)
def _strict_key_canons(key: str) -> frozenset:
    """Canonical forms of one JSON object key (itself + encoded
    alias, folded) for duplicate detection.  A pure function of
    the key, memoized (battery75): journal records repeat the
    same handful of keys millions of times, and recomputing the
    alias decode + unicode fold per key made the strict parse
    ~15x plain json.loads — the statebundle health walk over
    20k records took seconds before its oversize refusal could
    even be reached.  Bounded: a key stream with more than
    4096 distinct keys evicts, never grows without limit, and
    eviction only costs a recompute — results are identical."""
    alias = _decode_alias(key)
    forms = set()
    # Risk14c: rot13/atbash/reversed/base32 dress of a
    # critical field ("unygrq" beside "halted") passed the
    # export strict parse while state_io refused it — one
    # twin judgement at both seams.  Only a dress form
    # naming a critical field joins the canon set, so
    # honest keys (bar/one rot13 pair) stand.
    _critical = {
        "halted", "allowlive", "trademode",
        "consecutivelosses", "liveallowed", "authorized",
        "authorised", "approved", "status", "verdict",
        "outcome", "result", "drawdown", "balance",
        "equity", "losses", "wins", "trades"}
    _dressed = [
        key.translate(str.maketrans(
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            "abcdefghijklmnopqrstuvwxyz",
            "NOPQRSTUVWXYZABCDEFGHIJKLM"
            "nopqrstuvwxyzabcdefghijklm")),
        key.translate(str.maketrans(
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            "abcdefghijklmnopqrstuvwxyz",
            "ZYXWVUTSRQPONMLKJIHGFEDCBA"
            "zyxwvutsrqponmlkjihgfedcba")),
        key[::-1]]
    if re.fullmatch(r"[A-Z2-7]+={0,6}", key) \
            and len(key) >= 8:
        try:
            _dressed.append(base64.b32decode(
                key.rstrip("=")
                + "=" * (-len(key.rstrip("=")) % 8),
            ).decode("utf-8"))
        except (binascii.Error, ValueError,
                UnicodeDecodeError):
            pass
    for _form in _dressed:
        _compact = re.sub(
            r"[^a-z0-9]", "",
            _fold_text(_form).casefold())
        if _compact in _critical:
            forms.add(_compact)
    for form in (key, alias):
        if not form:
            continue
        folded = " ".join(_fold_text(form).casefold().split())
        forms.add(folded)
        # Separator respellings are one key (data12c):
        # a_b / a-b / a b / ab beside each other is a second
        # voice, exactly as _plain_manifest already judged.
        forms.add(re.sub(r"[^a-z0-9]", "", folded))
    return frozenset(forms)


def _strict_json_loads(text: str):
    """json.loads that refuses NaN/Infinity literals and
    overflow-magnitude numbers (1e999 -> inf): non-finite state
    is damage, never bundleable truth.  Duplicate keys refuse
    too (tg8a): last-wins parsing let a second spelling of one
    field (``{"halted": true, "halted": false}``, escape-
    respelled included) overwrite the first read."""
    def _bad(constant):
        raise ValueError(f"non-finite JSON constant {constant}")
    def _float(s):
        v = float(s)
        if not math.isfinite(v):
            raise ValueError(f"non-finite JSON number {s}")
        return v
    def _int(s):
        # Huge ints (data12c) are damage, not state: a
        # 100-digit count/id overflowed every downstream
        # float/format consumer while parsing as truth.
        if len(s.lstrip("-")) > 19:
            raise ValueError("JSON int out of band")
        v = int(s)
        if abs(v) > 2 ** 63 - 1:
            raise ValueError("JSON int out of band")
        return v
    def _pairs(pairs):
        out = {}
        canon_seen = set()
        for key, value in pairs:
            # Respelled duplicates are duplicates (data11c):
            # case/space/encoded/homoglyph twins of one field
            # are a second voice, never last-wins; separator
            # respellings (a_b/ab, data12c) likewise.
            canons = _strict_key_canons(key)
            if key in out or canons & canon_seen:
                raise ValueError("duplicate JSON key")
            canon_seen.update(canons)
            out[key] = value
        return out
    return json.loads(text, parse_constant=_bad, parse_float=_float,
                      parse_int=_int,
                      object_pairs_hook=_pairs)


def _md(value, limit: int = 200) -> str:
    """One markdown-safe, secret-free line for RESULTS/STATE
    documents: a journal string can never forge a heading,
    extra lines, or carry a credential into the bundle
    (data11c)."""
    return _export_redact(_single_line(value, limit))


def _num(value, fmt: str = "{:+.2f}") -> str:
    """Finite exact number formatted, else 'n/a' — inf/NaN/bool/
    string stats never render as numbers (overflow totals too)."""
    v = _finite_float(value)
    if v is None:
        return "n/a"
    return fmt.format(v)


def _scan_last_manifest(src: Path) -> tuple[bytes | None, dict | None]:
    """The journal's LAST manifest record, found by scanning the file
    backwards in chunks (never loading a multi-MB journal whole).
    Returns (raw_line, parsed_subset) or (None, None)."""
    try:
        size = src.stat().st_size
    except OSError:
        return None, None
    if size == 0:
        return None, None
    chunk = 1 << 20
    pos = size
    leftover = b""
    try:
        with src.open("rb") as fh:
            while pos > 0:
                start = max(0, pos - chunk)
                fh.seek(start)
                block = fh.read(pos - start) + leftover
                pos = start
                lines = block.split(b"\n")
                leftover = lines[0] if pos > 0 else b""
                for ln in reversed(lines[1:] if pos > 0 else lines):
                    if b'"manifest"' not in ln:
                        continue
                    try:
                        # Strict (journal11c): duplicate keys
                        # last-wins minted a manifest from an
                        # "open" record, and its commit rode
                        # verbatim into every surface.
                        rec = _strict_json_loads(
                            ln.decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        return None, None
                    if isinstance(rec, dict) and rec.get("type") == "manifest":
                        def _field(name, rec=rec):
                            value = rec.get(name)
                            return _export_redact(value) \
                                if isinstance(value, str) \
                                else None
                        return ln, {
                            "commit": _field("commit"),
                            "dirty_tree": rec.get("dirty_tree")
                            if isinstance(
                                rec.get("dirty_tree"), bool)
                            else None,
                            "config_fingerprint":
                                _field("config_fingerprint"),
                            "ts": _field("ts"),
                        }
    except OSError:
        return None, None
    return None, None


def last_journal_manifest(src: Path) -> dict | None:
    """{commit, dirty_tree, config_fingerprint, ts} of the journal's
    most recent boot manifest — which build wrote this journal."""
    return _scan_last_manifest(src)[1]


def write_journal_slice(src: Path, out_path: Path,
                        max_bytes: int) -> dict | None:
    """Write the NEWEST complete records of a JSONL journal to
    ``out_path``, newest-window-first selection under ``max_bytes``.

    The cap is hard: the payload (manifest line included) never
    exceeds ``max_bytes`` — a single newest record larger than
    the cap slices to nothing (None), never an over-cap file.
    Only valid JSON-object lines are written; invalid lines in
    the window are counted in the provenance (``invalid_lines``),
    never silently carried or silently dropped.  A symlinked
    ``out_path`` (or ancestor) is refused — never written
    through.  The window is a strict tail of the file on record
    boundaries — except that the journal's last manifest record
    is prepended when the window itself contains none AND it
    fits under the cap, so the slice says which build produced
    it (provenance flags this).  Returns provenance {records,
    bytes, first_ts, last_ts, manifest_prepended, invalid_lines}
    or None when nothing could be sliced."""
    src = Path(src)
    out_path = Path(out_path)
    if isinstance(max_bytes, bool) \
            or not isinstance(max_bytes, int):
        return None
    max_bytes = int.__int__(max_bytes)
    if max_bytes <= 0:
        return None
    if _symlink_in_path(out_path) or _symlink_in_path(src) \
            or not src.is_file() or _is_hardlinked(src) \
            or _secret_path(src) or _secret_path(out_path):
        return None
    try:
        size = src.stat().st_size
    except OSError:
        return None
    if size == 0:
        return None
    read_from = max(0, size - max_bytes - 8192)
    try:
        with src.open("rb") as fh:
            fh.seek(read_from)
            raw = fh.read()
    except OSError:
        return None
    if read_from > 0:
        nl = raw.find(b"\n")
        if nl < 0:
            return None
        raw = raw[nl + 1:]
    lines = [ln for ln in raw.split(b"\n") if ln.strip()]

    def _parse(ln: bytes):
        try:
            rec = _strict_json_loads(ln.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(rec, dict) or _secret_bearing_frozen(rec):
            # A secret-bearing record is damage counted in
            # provenance, never exported (journal11c).
            return None
        return rec

    chosen: list[bytes] = []
    total = 0
    invalid = 0
    for ln in reversed(lines):
        if _parse(ln) is None:
            invalid += 1
            continue
        cost = len(ln) + 1
        if total + cost > max_bytes:
            # Newest-first: an over-cap newest record means the
            # tail cannot be represented under the cap at all
            # when nothing is chosen yet; otherwise stop here —
            # older records would break the strict-tail shape.
            break
        total += cost
        chosen.append(ln)
    chosen.reverse()
    if not chosen:
        return None
    # Provenance truth: a future-dated tail is not history.
    # (File order is the append order; clock skew can make
    # stamps non-monotonic in an honest journal.)
    _stamps = []
    for _ln in chosen:
        _rec = _parse(_ln)
        _raw_ts = _rec.get("ts") if _rec else None
        if isinstance(_raw_ts, str):
            try:
                _ts = datetime.fromisoformat(
                    _raw_ts.strip().replace("Z", "+00:00"))
            except ValueError:
                continue
            if _ts.tzinfo is None:
                _ts = _ts.replace(tzinfo=timezone.utc)
            _stamps.append(_ts)
    if _stamps and max(_stamps) > datetime.now(timezone.utc) \
            .replace(microsecond=0) + timedelta(days=1):
        return None
    manifest_prepended = False
    if not any(b'"manifest"' in ln for ln in chosen):
        mline, _ = _scan_last_manifest(src)
        if mline is not None and mline not in chosen \
                and _parse(mline) is not None:
            # The manifest counts against the cap: drop the
            # oldest tail records until it fits, always keeping
            # the newest record.  If manifest + newest alone
            # exceed the cap, no prepend — cap wins.
            mcost = len(mline) + 1
            while len(chosen) > 1 \
                    and total + mcost > max_bytes:
                total -= len(chosen.pop(0)) + 1
            if total + mcost <= max_bytes:
                chosen.insert(0, mline)
                total += mcost
                manifest_prepended = True

    def _ts(ln: bytes):
        rec = _parse(ln)
        ts = rec.get("ts") if rec else None
        return ts if isinstance(ts, str) else None

    payload = b"\n".join(chosen) + b"\n"
    assert len(payload) <= max_bytes
    try:
        if os.name == "posix":
            # Fd-pinned publish (data11c): an ancestor swap
            # cannot redirect the slice or its cleanup.
            parent_fd = _open_dir_fd(out_path.parent,
                                     create=True)
            tmp_fd = None
            tmp_name = None
            tmp_id = None
            try:
                if _target_refused(parent_fd, out_path.name):
                    return None
                tmp_fd, tmp_name = _tmp_fd(
                    parent_fd, f".{out_path.name}.")
                tmp_id = _tmp_identity(tmp_fd)
                with os.fdopen(os.dup(tmp_fd), "wb") as fh:
                    fh.write(payload)
                if _target_refused(parent_fd, out_path.name) \
                        or not _tmp_intact(
                            parent_fd, tmp_name, tmp_id):
                    _unlink_own_tmp(
                        parent_fd, tmp_name, tmp_id)
                    return None
                _publish_tmp(tmp_name, out_path.name, tmp_id,
                             src_dir_fd=parent_fd,
                             dst_dir_fd=parent_fd)
                tmp_name = None
            except BaseException:
                _unlink_own_tmp(parent_fd, tmp_name, tmp_id)
                raise
            finally:
                if tmp_fd is not None:
                    os.close(tmp_fd)
                os.close(parent_fd)
        else:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            if _symlink_in_path(out_path):
                return None
            fd, tmp_name = tempfile.mkstemp(
                dir=str(out_path.parent),
                prefix=f".{out_path.name}.", suffix=".tmp")
            tmp_id = _tmp_identity(fd)
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(payload)
                if out_path.is_symlink() or not _tmp_intact(
                        None, tmp_name, tmp_id):
                    _unlink_own_tmp(None, tmp_name, tmp_id)
                    return None
                _publish_tmp(tmp_name, out_path.name, tmp_id,
                     target_path=out_path)
            except BaseException:
                _unlink_own_tmp(None, tmp_name, tmp_id)
                raise
    except OSError:
        return None
    return {"records": len(chosen), "bytes": len(payload),
            "first_ts": _ts(chosen[0]), "last_ts": _ts(chosen[-1]),
            "manifest_prepended": manifest_prepended,
            "invalid_lines": invalid}


def _harvest_candidates(ctx: CommandContext) -> tuple[Path, list[Path]]:
    """(data_dir, candidate files in stable order)."""
    if ctx.journal_path:
        data_dir = Path(ctx.journal_path).parent
    else:
        data_dir = Path.cwd() / "data"
    names: list[Path] = []
    if ctx.journal_path:
        names.append(Path(ctx.journal_path))
    for rel in (
        "trade_journal.jsonl",
        "confluence_journal.jsonl",
        "risk_state.json",
        # Risk14c: the LIVE engine's halt state — harvest
        # packed only the legacy risk_state.json, so a
        # state harvest could show "not halted" from a
        # stale file while mt5_risk_state.json latched
        # the halt (the risk_reset default bug shape).
        "mt5_risk_state.json",
        "measured_oos.json",
        "modes_results.json",
        "validation_results.json",
    ):
        names.append(data_dir / rel)
    paper_dir = data_dir / "paper_state"
    names.append(paper_dir / "paper.json")
    names.append(paper_dir / "meta.json")
    if paper_dir.is_dir():
        names.extend(sorted(paper_dir.glob("playbooks/*.json")))
    # De-dupe, keep order, keep only real files.
    seen: set[str] = set()
    out: list[Path] = []
    for p in names:
        key = str(p.resolve()) if p.exists() else str(p)
        if key in seen:
            continue
        seen.add(key)
        if p.is_file():
            out.append(p)
    return data_dir, out


def _harvest_filter(paths: list[Path], scope: str) -> list[Path]:
    if scope == "journal":
        return [p for p in paths if "journal" in p.name]
    if scope == "state":
        return [p for p in paths
                if p.name in ("paper.json", "meta.json",
                              "risk_state.json",
                              "mt5_risk_state.json")
                or "playbooks" in p.parts]
    if scope == "results":
        return [p for p in paths
                if p.name in ("measured_oos.json", "modes_results.json",
                              "validation_results.json")]
    return list(paths)


def _harvest_results_md(ctx: CommandContext, scope: str,
                        manifest: dict) -> str:
    """Human-readable RESULTS.md — the summary inside the ZIP.

    Every dynamic value is one markdown-safe line (_md) and every
    number goes through _num: a journal playbook/reason can never
    forge a heading, and overflow totals (1e308 + 1e308 = inf)
    render n/a, never a lying inf."""
    from goldenswing.execution.reporting import report_bundle
    lines = ["# GoldenSwing harvest", "",
             f"harvested_utc: {_md(manifest.get('harvested_utc'))}",
             f"scope: {_md(scope)}",
             f"journal: {_md(manifest.get('journal') or '(none)')}",
             f"feed: {_md(manifest.get('feed') or '(no status)')}",
             f"last_bar: {_md(manifest.get('last_bar_time') or '(unknown)')}",
             f"last_price: {_num(manifest.get('last_price'), '{:.5f}')}",
             ""]
    if ctx.journal is None:
        lines += ["## Results", "", "(no journal attached — no trade stats)", ""]
    else:
        _today = _today_utc()
        stats = report_bundle(ctx.journal, _today)
        book = stats.get("book", {}) or {}

        def _count(v):
            return v if type(v) is int \
                and 0 <= v <= 10 ** 12 else 0

        def _win(v):
            return _num(v, "{:.1f}") if isinstance(
                v, (int, float)) and not isinstance(v, bool) \
                and 0.0 <= v <= 100.0 else "n/a"

        def _pf_text(v):
            if v == float("inf"):
                return "∞"
            return _num(v, "{:.2f}")

        def _unknown_note(book_row, key, label):
            n = _count(book_row.get(key))
            return f" (+{n} {label} unknown, excluded)" if n else ""

        lines += ["## Results (from journal)", "",
                  f"trades: {_count(book.get('trades'))}",
                  f"win_rate: {_win(book.get('win_rate'))}"
                  + ("%" if _win(book.get('win_rate')) != "n/a"
                     else ""),
                  f"total_R: {_num(book.get('total_r'))}R"
                  + _unknown_note(book, "r_unknown", "R"),
                  f"avg_R: {_num(book.get('avg_r'))}R",
                  f"profit_factor: {_pf_text(book.get('pf'))}",
                  f"total_pnl: {_num(book.get('total_pnl'))}"
                  + _unknown_note(book, "pnl_unknown", "PnL"),
                  f"open_positions: {_count(stats.get('open_count'))}",
                  "",
                  "### Per playbook", ""]
        for pb, s in (stats.get("per_playbook") or {}).items():
            s = s if isinstance(s, dict) else {}
            lines.append(
                f"- {_md(pb)}: {_count(s.get('trades'))} trades, "
                f"{_win(s.get('win_rate'))}"
                f"{'% win' if _win(s.get('win_rate')) != 'n/a' else ' win n/a'}, "
                f"{_num(s.get('total_r'))}R, "
                f"PnL {_num(s.get('total_pnl'))}"
                + _unknown_note(s, "pnl_unknown", "PnL")
                + _unknown_note(s, "r_unknown", "R"))
        trades = stats.get("recent") or []
        today = _today
        todays = stats.get("todays") or []

        def _known_sum(rows, key):
            vals = []
            unknown = 0
            for t in rows:
                v = t.get(key) if isinstance(t, dict) else None
                if isinstance(v, (int, float)) \
                        and not isinstance(v, bool) \
                        and math.isfinite(v):
                    vals.append(float(v))
                else:
                    unknown += 1
            return sum(vals), unknown

        day_r, day_r_unknown = _known_sum(todays, "r_net")
        day_pnl, day_pnl_unknown = _known_sum(todays, "pnl_money")
        lines += ["", f"### Today (UTC {today})", "",
                  f"closed: {len(todays)}, "
                  f"total_R: {_num(day_r)}R"
                  + (f" (+{day_r_unknown} R unknown, excluded)"
                     if day_r_unknown else "") + ", "
                  f"PnL: {_num(day_pnl)}"
                  + (f" (+{day_pnl_unknown} PnL unknown, excluded)"
                     if day_pnl_unknown else ""), "",
                  "### Last 10 closed trades", ""]
        for t in trades[-10:]:
            if not isinstance(t, dict):
                continue
            direction = t.get("direction")
            side = "LONG" if isinstance(direction, (int, float)) \
                and not isinstance(direction, bool) \
                and direction > 0 else "SHORT"
            lines.append(
                f"- {_md(str(t.get('closed_ts') or '?')[:16])} "
                f"{_md(t.get('playbook') or '?')} {side} "
                f"{_num(t.get('r_net'))}R "
                f"({_md(t.get('reason') or '?')})")
        opens = stats.get("opens") or []
        lines += ["", "### Open positions", ""]
        if not opens:
            lines.append("(none)")
        for o in opens:
            if not isinstance(o, dict):
                continue
            direction = o.get("direction")
            side = "LONG" if isinstance(direction, (int, float)) \
                and not isinstance(direction, bool) \
                and direction > 0 else "SHORT"
            lines.append(
                f"- {_md(o.get('alert_id', '?'))} "
                f"{_md(o.get('playbook', '?'))} "
                f"{side} entry {_num(o.get('entry'), '{:.5f}')} "
                f"stop {_num(o.get('stop'), '{:.5f}')}")
    # Paper state (balance etc.) when the file exists — best effort.
    paper_state = manifest.get("paper_state")
    if isinstance(paper_state, dict) and paper_state:
        pending = paper_state.get("pending_orders")
        tracked = paper_state.get("tracked")
        lines += ["", "## Paper state (paper_state/paper.json)", "",
                  f"balance: {_num(paper_state.get('balance'))}",
                  (f"pending_orders: "
                   f"{len(pending) if isinstance(pending, list) else 0}"),
                  (f"tracked: "
                   f"{len(tracked) if isinstance(tracked, dict) else 0}"),
                  f"next_ticket: {_md(paper_state.get('next_ticket', '?'))}"]
    lines += ["", "## Files in this bundle", ""]
    for f in manifest.get("files") or []:
        if isinstance(f, dict):
            lines.append(f"- {_md(f.get('arcname'))} "
                         f"({f.get('bytes')} bytes, "
                         f"sha256 {str(f.get('sha256'))[:12]}…)")
    if manifest.get("skipped"):
        lines += ["", "## Skipped", ""]
        for s in manifest["skipped"]:
            if isinstance(s, dict):
                lines.append(f"- {_md(s.get('arcname'))}: "
                             f"{_md(s.get('reason'))}")
    if manifest.get("fallback_slim"):
        lines += ["", ("> Note: full bundle exceeded the 45MB ZIP cap, "
                       "so this is the slim fallback (journal + "
                       "RESULTS.md + manifest only).")]
    lines += ["", "## Excluded by design",
              "", "- market-data CSVs (reproducible, hundreds of MB)",
              "- *.pkl / *.joblib binaries, chart PNGs, .venv, wheels",
              "- use /db for the single journal file, /report for the",
              "  report-only document.", ""]
    return "\n".join(lines)


def _member_secret_content(path: Path) -> bool:
    """True when a JSON/JSONL bundle member carries secret
    material under any synonym/encoded key or secret-dress
    text (journal11c).  Unparseable lines fall back to the
    raw-text redaction scan."""
    try:
        raw = path.read_bytes()
    except OSError:
        return True
    if path.suffix == ".json":
        try:
            return _secret_bearing_frozen(_strict_json_loads(
                raw.decode("utf-8-sig")))
        except (ValueError, UnicodeDecodeError):
            return _export_redact_frozen(
                raw.decode("utf-8", "ignore")) != raw.decode(
                    "utf-8", "ignore")
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            rec = _strict_json_loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            text = line.decode("utf-8", "ignore")
            if _export_redact_frozen(text) != text:
                return True
            continue
        if _secret_bearing_frozen(rec):
            return True
    return False


def build_zip_bundle(*, out_dir: Path, zip_prefix: str,
                     files: list[Path], data_dir: Path,
                     manifest_base: dict, results_md_fn,
                     slim_files: list[Path] | None = None,
                     extra_files: list[tuple[Path, str]] | None = None,
                     allow_empty: bool = False
                     ) -> tuple[Path, dict]:
    """Generic bundle-ZIP writer shared by the OANDA + MT5 /harvest.

    ``results_md_fn(manifest)`` returns the RESULTS.md text and is
    called with ``files``/``skipped`` already filled in.  Same caps as
    the OANDA /harvest: 20MB/file, 45MB ZIP; oversize rebuilds the
    slim fallback (``slim_files`` + RESULTS.md + manifest) once.
    ``extra_files`` are (path, arcname) pairs written after the main
    files under their given names — generated evidence (e.g. a
    journal slice) that is not a plain data-dir file; they ride the
    slim fallback too.  Returns (zip_path, manifest).

    Safety: prefix/arcnames/duplicates are validated BEFORE any
    zip is opened (a late refusal never leaves a partial zip);
    symlinked members/ancestors are skipped and recorded, never
    followed; each member is streamed into the zip in one pass
    and the manifest hashes exactly the bytes written; the zip
    is built in a mkstemp sibling and replace-published over a
    non-symlink target; a bundle with zero data files is
    refused, never a success-shaped empty harvest; the family
    manifest is strict JSON (allow_nan=False).
    """
    zip_prefix = _validate_zip_prefix(zip_prefix)
    if not isinstance(manifest_base, dict):
        raise TypeError("bundle manifest_base is not a dict")
    data_dir = Path(data_dir)
    extras = list(extra_files or [])

    def _arc_for(p: Path) -> str:
        try:
            return p.relative_to(data_dir).as_posix()
        except ValueError:
            return p.name

    def _plan(file_list, extra_list):
        """Validate one bundle shape before writing.  Returns
        (members, skipped, raw_bytes)."""
        members: list[tuple[Path, str]] = []
        skipped: list[dict] = []
        seen: set[str] = {_arc_key(n) for n in (
            "RESULTS.md", "manifest.json", BUNDLE_MANIFEST_NAME)}
        file_keys: set[str] = set()
        prefix_keys: set[str] = set()
        planned: list[tuple[Path, str]] = []
        for p in file_list or []:
            planned.append((Path(p), _arc_for(Path(p))))
        for p, arc in extra_list:
            planned.append((Path(p), arc))
        if len(planned) > HARVEST_MAX_MEMBERS:
            raise ValueError(
                f"bundle carries {len(planned)} members, over "
                f"the {HARVEST_MAX_MEMBERS} cap")
        for _p, arc in planned:
            try:
                _validate_arcname(arc)
            except ValueError:
                # Secret-named members skip-and-record below
                # (data11c), never raise the whole harvest;
                # every other unsafe arcname still refuses.
                if not _secret_member_name(arc):
                    raise
            key = _arc_key(arc)
            if key in seen:
                raise ValueError(
                    f"bundle arcname {_safe_name(arc)!r} "
                    "duplicates another member or a "
                    "generated file")
            ancestors = ["/".join(key.split("/")[:i])
                         for i in range(1, len(key.split("/")))]
            if any(a in file_keys for a in ancestors) \
                    or key in prefix_keys:
                raise ValueError(
                    f"bundle arcname {_safe_name(arc)!r} "
                    "conflicts with another member as "
                    "file/directory")
            seen.add(key)
            file_keys.add(key)
            prefix_keys.update(ancestors)
        raw_bytes = 0
        for p, arc in planned:
            # Secret-named arc/file/parent dir never packs
            # (data11c): a clean arcname over a file living
            # in a secret store is still that store's file.
            # The data dir and its ancestors are the named
            # tree, not a secret parent claim.
            _parent_secret = _secret_parent_name(p.parent.name) \
                and p.parent != data_dir \
                and data_dir not in p.parent.parents \
                and p.parent not in data_dir.parents
            if _secret_member_name(arc) \
                    or _secret_member_name(p.name) \
                    or _parent_secret:
                skipped.append({
                    "arcname": arc,
                    "reason": "secret-named file; never packed"})
                continue
            if _member_is_symlinked(p, data_dir):
                skipped.append({
                    "arcname": arc,
                    "reason": "symlinked file or ancestor; "
                              "not followed"})
                continue
            if not p.is_file():
                skipped.append({"arcname": arc,
                                "reason": "not a regular file"})
                continue
            if _is_hardlinked(p):
                skipped.append({
                    "arcname": arc,
                    "reason": "hardlinked file; not packed "
                              "(the inode is not provably "
                              "this member)"})
                continue
            size = p.stat().st_size
            if size > HARVEST_MAX_FILE_BYTES:
                skipped.append({"arcname": arc,
                                "reason": f"{size} bytes > 20MB cap"})
                continue
            if p.suffix in (".jsonl", ".json") \
                    and _member_secret_content(p):
                # Secret-bearing journal/state content never
                # packs (journal11c), whatever its filename.
                skipped.append({
                    "arcname": arc,
                    "reason": "secret-bearing content; "
                              "never packed"})
                continue
            raw_bytes += size
            members.append((p, arc, _pin_member(p)))
        return members, skipped, raw_bytes

    # Validate BOTH shapes (full + slim) before opening anything:
    # a traversal/duplicate in the slim fallback must not surface
    # only after the full zip was written and deleted.
    full_members, full_skipped, full_raw = _plan(files, extras)
    slim_plan = None
    if slim_files is not None:
        slim_plan = _plan(slim_files, extras)
    if not full_members and not allow_empty:
        # allow_empty is only for a scope that is RESULTS-only
        # by design (MT5 /harvest results); every other empty
        # bundle is a refusal, not a success.
        raise ValueError(
            "harvest bundle refused: no data files to pack "
            f"({len(full_skipped)} skipped) — an empty bundle "
            "is not a harvest")
    # Plain strict snapshot up front: non-str/respelled/
    # secret keys and arbitrary objects (repr leakage, a
    # __deepcopy__ swapping a member mid-pack) refuse before
    # anything is written.
    manifest_base = _plain_manifest(manifest_base)
    # Manifest-base second voices (data13c): writer-owned
    # fields (files/skipped/zip_bytes/...), unverified count/
    # checksum/completeness claims, epoch/future timestamp
    # dress and health dissent beside a booked-complete
    # bundle refuse whole, never ride the family manifest.
    _reserved = {
        "files", "skipped", "fallbackslim", "zipbytes",
        "zipname", "members", "manifest", "filecount",
        "membercount", "filescount", "memberscount",
        "tradecount", "tradescount", "sha256", "checksum",
        "zipsha256", "partial", "ispartial", "truncated",
        "complete", "iscomplete", "exportcomplete",
    }
    for _key, _value in manifest_base.items():
        # Raw compact, not leet canon: sha256 must stay sha256.
        _canon = re.sub(r"[^a-z0-9]", "",
                        str.__str__(_key).casefold())
        if _canon in _reserved:
            raise ValueError(
                "bundle manifest_base carries a writer-owned "
                "or unverified claim field; refusing")
        if _canon in ("createdat", "exportedat", "harvestedutc",
                      "exportedutc", "created", "harvested"):
            _stamp = None
            if isinstance(_value, (int, float)) \
                    and not isinstance(_value, bool):
                _stamp = float(_value)
                if _stamp > 1e11:
                    _stamp /= 1000.0
            elif isinstance(_value, str):
                try:
                    _parsed = datetime.fromisoformat(
                        _value.replace("Z", "+00:00"))
                    if _parsed.tzinfo is None:
                        _parsed = _parsed.replace(
                            tzinfo=timezone.utc)
                    _stamp = _parsed.timestamp()
                except ValueError:
                    _stamp = None
            if _stamp is None or not (
                    946684800.0 <= _stamp
                    <= datetime.now(timezone.utc).timestamp() + 86400):
                raise ValueError(
                    "bundle manifest_base timestamp is "
                    "epoch/future dress; refusing")
        if _canon in ("health", "feedstatus", "status") \
                and isinstance(_value, str) and re.search(
                    r"(?i)\b(?:dead|stale|gap|missing|outage|"
                    r"offline|unknown|partial|incomplete)\b",
                    _value):
            raise ValueError(
                "bundle manifest_base health dissents from a "
                "complete bundle; refusing")
    manifest_blob = json.dumps(manifest_base, allow_nan=False)
    if len(manifest_blob.encode("utf-8")) \
            > HARVEST_MAX_MANIFEST_BYTES:
        raise ValueError(
            "bundle manifest exceeds the "
            f"{HARVEST_MAX_MANIFEST_BYTES}-byte cap; refusing "
            "to pack an unbounded manifest")
    out_dir = _prepare_out_dir(Path(out_dir))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    manifest: dict = {**manifest_base, "files": [], "skipped": [],
                      "fallback_slim": False}

    def _write_zip(zip_path: Path, members, skipped) -> dict:
        outcome: dict = {}

        def _build(tmp_path: Path) -> None:
            entries: list[dict] = []
            with zipfile.ZipFile(tmp_path, "w",
                                 zipfile.ZIP_DEFLATED) as zf:
                for p, arc, pin in members:
                    if _member_is_symlinked(p, data_dir) \
                            or _is_hardlinked(p):
                        raise ValueError(
                            f"bundle member {arc!r} became a "
                            "symlink/hardlink; refusing to "
                            "follow it")
                    digest = hashlib.sha256()
                    written = 0
                    with p.open("rb") as src, \
                            zf.open(arc, "w") as dst:
                        # The inode pinned at plan time is the
                        # member; a swapped-in file (secret or
                        # otherwise) is a different member.
                        fst = os.fstat(src.fileno())
                        if (fst.st_dev, fst.st_ino,
                                fst.st_size) != pin:
                            raise ValueError(
                                f"bundle member {arc!r} changed "
                                "identity between plan and pack; "
                                "refusing")
                        while True:
                            chunk = src.read(1 << 20)
                            if not chunk:
                                break
                            written += len(chunk)
                            if written > HARVEST_MAX_FILE_BYTES:
                                raise ValueError(
                                    f"bundle member {arc!r} grew "
                                    "past the 20MB cap while "
                                    "packing")
                            digest.update(chunk)
                            dst.write(chunk)
                    entries.append({
                        "arcname": arc, "bytes": written,
                        "sha256": digest.hexdigest()})
                # The callback gets a deep snapshot: it cannot
                # append a forged entry to the manifest or
                # contract member list by mutating the lists
                # it was shown.
                _guard = {name: globals().get(name)
                          for name in (
                              "_export_redact",
                              "secret_bearing", "_redact_text",
                              "replace_with_retry",
                              "_SECRET_KEY_RE",
                              "_SECRET_SHAPE_RE",
                              "_EXPORT_SECRET_KV_RE")}
                try:
                    results_md = results_md_fn(copy.deepcopy(
                        {**manifest, "files": entries,
                         "skipped": skipped}))
                finally:
                    # Callback rebinding/clearing the export
                    # vocabularies mid-pack (journal12c)
                    # never reaches the redaction below.
                    globals().update(_guard)
                if not isinstance(results_md, str):
                    raise TypeError(
                        "RESULTS.md builder did not return text")
                # Callback text is export surface too
                # (journal11c): secret dress redacts here,
                # whatever the builder returned.
                results_bytes = _export_redact_frozen(
                    results_md).encode("utf-8")
                if len(results_bytes) \
                        > HARVEST_MAX_RESULTS_BYTES:
                    raise ValueError(
                        "RESULTS.md exceeds the "
                        f"{HARVEST_MAX_RESULTS_BYTES}-byte cap")
                full_manifest = {**manifest, "files": entries,
                                 "skipped": skipped,
                                 # Unknown inside the zip it
                                 # describes; the returned
                                 # manifest carries the truth.
                                 "zip_bytes": None}
                family_bytes = json.dumps(
                    full_manifest, indent=2,
                    allow_nan=False).encode("utf-8")
                if len(family_bytes) \
                        > HARVEST_MAX_MANIFEST_BYTES \
                        + HARVEST_MAX_MEMBERS * 256:
                    raise ValueError(
                        "bundle manifest exceeds its cap")
                bundle_members = [
                    {"name": e["arcname"], "size": e["bytes"],
                     "sha256": e["sha256"], "is_dir": False}
                    for e in entries]
                bundle_members.append(
                    bytes_member("RESULTS.md", results_bytes))
                bundle_members.append(
                    bytes_member("manifest.json", family_bytes))
                zf.writestr("RESULTS.md", results_bytes)
                zf.writestr("manifest.json", family_bytes)
                # Contract manifest LAST, listing every other
                # member (WS1 bundle contract).
                zf.writestr(BUNDLE_MANIFEST_NAME,
                            bundle_manifest_bytes(
                                bundle_members,
                                created_by="goldenswing",
                                kind="harvest"))
            outcome["files"] = entries
            outcome["skipped"] = skipped

        outcome["zip_bytes"] = _atomic_zip_write(
            out_dir, zip_path, _build)
        return outcome

    zip_path = out_dir / f"{zip_prefix}-{stamp}.zip"
    if full_raw > HARVEST_MAX_RAW_BYTES:
        if slim_plan is None or not slim_plan[0]:
            raise ValueError(
                "bundle raw input exceeds the "
                f"{HARVEST_MAX_RAW_BYTES}-byte cap and no slim "
                "fallback can carry it; refusing before "
                "writing a disk-filling full bundle")
        # Skip the doomed full write entirely: slim is the
        # honest deliverable, named as fallback in manifest.
        slim_members, slim_skipped, _slim_raw = slim_plan
        slim_path = out_dir / f"{zip_prefix}-{stamp}-slim.zip"
        manifest["fallback_slim"] = True
        outcome = _write_zip(slim_path, slim_members,
                             slim_skipped)
        manifest["files"] = outcome["files"]
        manifest["skipped"] = outcome["skipped"] + [{
            "arcname": "(full bundle)",
            "reason": "raw input over cap — slim fallback"}]
        if outcome["zip_bytes"] > HARVEST_MAX_ZIP_BYTES:
            slim_path.unlink(missing_ok=True)
            raise ValueError(
                "even the slim harvest exceeds the 45MB ZIP cap")
        manifest["zip_bytes"] = outcome["zip_bytes"]
        manifest["zip_name"] = slim_path.name
        return slim_path, manifest
    outcome = _write_zip(zip_path, full_members, full_skipped)
    manifest["files"] = outcome["files"]
    manifest["skipped"] = outcome["skipped"]
    if outcome["zip_bytes"] > HARVEST_MAX_ZIP_BYTES:
        if slim_plan is None:
            zip_path.unlink(missing_ok=True)
            raise ValueError("bundle exceeds the 45MB ZIP cap "
                             "and no slim fallback was provided")
        slim_members, slim_skipped, _slim_raw = slim_plan
        if not slim_members:
            zip_path.unlink(missing_ok=True)
            raise ValueError(
                "bundle exceeds the 45MB ZIP cap and the slim "
                "fallback has no data files")
        zip_path.unlink(missing_ok=True)
        slim_path = out_dir / f"{zip_prefix}-{stamp}-slim.zip"
        manifest["fallback_slim"] = True
        outcome = _write_zip(slim_path, slim_members, slim_skipped)
        manifest["files"] = outcome["files"]
        manifest["skipped"] = outcome["skipped"] + [{
            "arcname": "(full bundle)",
            "reason": f"ZIP > {HARVEST_MAX_ZIP_BYTES} bytes — slim fallback"}]
        zip_path = slim_path
        if outcome["zip_bytes"] > HARVEST_MAX_ZIP_BYTES:
            zip_path.unlink(missing_ok=True)
            raise ValueError("even the slim harvest exceeds the 45MB ZIP cap")
    manifest["zip_bytes"] = outcome["zip_bytes"]
    manifest["zip_name"] = zip_path.name
    return zip_path, manifest


def build_harvest_bundle(ctx: CommandContext, scope: str = "all") -> tuple[Path, dict]:
    """Build the harvest ZIP. Returns (zip_path, manifest)."""
    if scope not in HARVEST_SCOPES:
        raise ValueError(f"unknown scope {scope!r}; use one of {HARVEST_SCOPES}")
    data_dir, candidates = _harvest_candidates(ctx)
    chosen = _harvest_filter(candidates, scope)
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else data_dir / "reports"
    harvested_utc = datetime.now(timezone.utc).isoformat()

    # Paper state snapshot for RESULTS.md (best effort, never
    # fatal).  Strict JSON only and never through a symlink: a
    # NaN balance must not poison the manifest, and a planted
    # link must not leak its target into RESULTS.md.
    paper_state = None
    paper_path = data_dir / "paper_state" / "paper.json"
    if paper_path.is_file() \
            and not _member_is_symlinked(paper_path, data_dir) \
            and not _is_hardlinked(paper_path) \
            and paper_path.stat().st_size <= 5_000_000:
        try:
            parsed = _strict_json_loads(
                paper_path.read_text(encoding="utf-8-sig"))
            if isinstance(parsed, dict):
                # Only the fields RESULTS.md renders ride the
                # manifest — the whole paper state is packed
                # as its own member, never duplicated unbounded
                # into manifest.json.
                paper_state = {
                    k: parsed.get(k) for k in (
                        "balance", "pending_orders", "tracked",
                        "next_ticket")}
        except (ValueError, OSError, UnicodeDecodeError):
            paper_state = None

    manifest_base: dict = {
        "harvested_utc": harvested_utc,
        "scope": scope,
        "journal": str(ctx.journal_path) if ctx.journal_path else None,
        # Feed status is an allowlist, never str(dict): a
        # token field in the status must not ride the manifest.
        "feed": ({"ok": ctx.feed_status.get("ok") is True}
                 if isinstance(ctx.feed_status, dict) else None),
        "last_bar_time": (ctx.last_bar_time
                          if isinstance(ctx.last_bar_time, str)
                          else None),
        # Unknown/non-finite price is None, never bare NaN in
        # the manifest JSON.
        "last_price": _finite_float(ctx.last_price)
        if not isinstance(ctx.last_price, str) else None,
        "paper_state": paper_state,
    }
    journal_only = [p for p in chosen if "journal" in p.name]
    return build_zip_bundle(
        out_dir=out_dir, zip_prefix="goldenswing-harvest",
        files=chosen, data_dir=data_dir, manifest_base=manifest_base,
        results_md_fn=lambda m: _harvest_results_md(ctx, scope, m),
        slim_files=journal_only)


# ------------------------------------------------------------------ /statebundle
# /db sends the journal alone and /harvest mixes journal + state +
# results for review; neither is a RECOVERY bundle.  /statebundle
# is: the trade journal + the guard state + the deterministic
# (GSJ1) journal and its snapshot manifest, packed as ONE bundle
# carrying the WS1 contract manifest (alerts/bundle.py), so the
# trading engine's world is recoverable as one file — and readable
# by Devon's bundle verbs.
#
# Integrity is verified BEFORE anything is packed, and any damage
# REFUSES the export with the damage named: a bundle that silently
# carried a damaged journal as if it were whole would be worse
# than no bundle.  The trade journal is judged by its own tolerant
# read (records_with_health semantics: any unreadable line is
# damage); the deterministic journal by a pure read-only frame
# walk (magic / CRC / chain / sequence — the checks
# DeterministicJournal itself enforces) that NEVER constructs the
# journal on the path, because its loader truncates a torn tail
# and an export must not mutate what it copies; JSON state files
# must parse.  A bundle over the 45MB send cap is refused whole —
# state is never sliced.


class StateBundleError(Exception):
    """Integrity refusal — the export names the damage, never
    bundles it."""


def _jsonl_health(path: Path) -> tuple[int, int]:
    """(records, bad_lines) for a JSONL file, judged exactly the
    way TradeJournal.records_with_health judges: blank lines are
    skipped; unparseable or non-object lines are damage.  Strict
    JSON: NaN/Infinity/1e999 lines are damage, not records."""
    records = 0
    bad = 0
    with path.open("rb") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            try:
                rec = _strict_json_loads(line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                bad += 1
                continue
            if not isinstance(rec, dict) \
                    or _secret_bearing_frozen(rec):
                bad += 1
                continue
            records += 1
    return records, bad


def _trade_journal_health(ctx: CommandContext,
                          journal_path: Path) -> tuple[int, int]:
    """(records, bad_lines) verified against the journal FILE
    that will actually be packed.

    The attached journal's incremental index is a cache, not
    evidence: its counts are never trusted blindly for an
    integrity bundle (a lying/stale index once stamped 999999
    records over a 1-line journal).  The file walk is the
    verification; /statebundle is a recovery export, not a
    latency surface."""
    return _jsonl_health(journal_path)


def verify_deterministic_journal(path: Path) -> tuple[int, str]:
    """Pure read-only verification of a GSJ1 deterministic journal.

    Returns (frames, head_chain_hex).  Raises StateBundleError
    naming the damage — bad magic / CRC (decode_frame's own
    checks), a chain mismatch, a sequence gap, or a torn tail.
    Read-only by construction: no DeterministicJournal is
    constructed, so a torn tail is REPORTED, never truncated.
    """
    from goldenswing.engine.journal import (CorruptionError, _HEADER,
                                            _ZERO_CHAIN, decode_frame)
    if path.stat().st_size > HARVEST_MAX_RAW_BYTES:
        raise StateBundleError(
            "deterministic journal exceeds the raw bundle cap; "
            "export refused rather than load it whole")
    buf = path.read_bytes()
    offset = 0
    prev = _ZERO_CHAIN
    expect_seq = 1
    frames = 0
    while offset < len(buf):
        try:
            frame, nxt = decode_frame(buf, offset)
        except CorruptionError as exc:
            raise StateBundleError(
                f"deterministic journal corrupt: {_safe_exc(exc)}") from exc
        if frame is None:
            raise StateBundleError(
                f"deterministic journal has a torn tail: "
                f"{len(buf) - offset} uncommitted byte(s) after seq "
                f"{expect_seq - 1} — its loader would truncate them; "
                f"export refused rather than bundle the journal "
                f"as if it were whole")
        expected = hashlib.sha256(
            prev + buf[offset:offset + _HEADER.size +
                       len(frame["payload"]) + 4]).digest()
        if frame["chain"] != expected:
            raise StateBundleError(
                f"deterministic journal corrupt: chain mismatch at "
                f"seq {frame['seq']} offset {offset}")
        if frame["seq"] != expect_seq:
            raise StateBundleError(
                f"deterministic journal corrupt: sequence gap "
                f"{expect_seq - 1} -> {frame['seq']} at offset {offset}")
        prev = frame["chain"]
        offset = nxt
        expect_seq += 1
        frames += 1
    return frames, prev.hex()


def _deterministic_dir(ctx: CommandContext,
                       data_dir: Path) -> Path | None:
    """The deterministic engine's directory: the attached
    runtime's journal parent when one is attached, else the
    conventional ``<data_dir>/deterministic`` when it exists."""
    det = getattr(ctx, "deterministic", None)
    journal = getattr(det, "journal", None) if det is not None else None
    jpath = getattr(journal, "path", None) if journal is not None else None
    if jpath:
        return Path(jpath).parent
    candidate = data_dir / "deterministic"
    return candidate if candidate.is_dir() else None


def _state_bundle_files(ctx: CommandContext, data_dir: Path,
                        journal_path: Path) -> list[Path]:
    """Journal + the state files that matter, in stable order."""
    names: list[Path] = [journal_path]
    for rel in ("confluence_journal.jsonl", "risk_state.json",
                "mt5_risk_state.json"):
        names.append(data_dir / rel)
    paper_dir = data_dir / "paper_state"
    names.append(paper_dir / "paper.json")
    names.append(paper_dir / "meta.json")
    det_dir = _deterministic_dir(ctx, data_dir)
    if det_dir is not None:
        names.append(det_dir / "deterministic.gsj")
        names.append(det_dir / "deterministic_snapshots" / "manifest.json")
        # Merkle anchor log + its published copy: the epoch chain
        # that covers the deterministic journal travels with it.
        # (The engine secret never does — it is not listed here.)
        names.append(det_dir / "anchors.jsonl")
        names.append(det_dir / "anchor_publish" / "local" / "epochs.jsonl")
    seen: set[str] = set()
    out: list[Path] = []
    for p in names:
        key = str(p.resolve()) if p.exists() else str(p)
        if key in seen:
            continue
        seen.add(key)
        if p.is_file():
            out.append(p)
    return out


def _state_arcname(p: Path, data_dir: Path) -> str:
    """Bundle member name for ``p``: data-dir-relative (POSIX), so
    deterministic/ and paper_state/ keep their shape; a name that
    would collide with the generated members is namespaced by its
    parent directory."""
    try:
        arc = p.relative_to(data_dir).as_posix()
    except ValueError:
        arc = p.name
    if arc in ("STATE.md", "manifest.json", BUNDLE_MANIFEST_NAME):
        arc = f"{p.parent.name}/{arc}"
    return arc


def build_state_bundle(ctx: CommandContext, *,
                       zip_prefix: str = "goldenswing-state"
                       ) -> tuple[Path, dict]:
    """Build the verified journal+state bundle.  Returns
    (zip_path, manifest).  Raises StateBundleError — with the
    damage named — when any integrity check fails or the bundle
    exceeds the send cap; nothing is packed before verification
    passes, and no partial zip is left by any refusal."""
    try:
        zip_prefix = _validate_zip_prefix(zip_prefix)
    except ValueError as exc:
        raise StateBundleError(str(exc)) from exc
    journal_path = None
    if ctx.journal_path:
        journal_path = Path(ctx.journal_path)
    elif ctx.journal is not None and getattr(ctx.journal, "path", None):
        journal_path = Path(ctx.journal.path)
    if journal_path is None or not journal_path.is_file():
        raise StateBundleError("no journal file to export")
    if journal_path.is_symlink() or _is_hardlinked(journal_path):
        raise StateBundleError(
            f"journal {_safe_name(journal_path.name)} is a "
            "symlink/hardlink; export refused rather than "
            "follow it")
    if _secret_path(journal_path):
        raise StateBundleError(
            "journal or its parent directory is secret-named; "
            "export refused")
    data_dir = journal_path.parent

    # Member selection: symlinked members/ancestors are skipped
    # and recorded (never followed into the zip); the journal
    # itself was already refused above if symlinked.
    candidates = _state_bundle_files(ctx, data_dir, journal_path)
    files: list[Path] = []
    skipped: list[dict] = []
    for p in candidates:
        arc = _state_arcname(p, data_dir)
        if p != journal_path and (
                _member_is_symlinked(p, data_dir)
                or _is_hardlinked(p)):
            skipped.append({
                "arcname": arc,
                "reason": "symlinked/hardlinked file or "
                          "ancestor; not followed"})
            continue
        if p != journal_path and (
                _secret_member_name(arc)
                or _secret_member_name(p.name)
                or (_secret_parent_name(p.parent.name)
                    and p.parent != data_dir)):
            skipped.append({
                "arcname": arc,
                "reason": "secret-named file or parent; "
                          "never packed"})
            continue
        files.append(p)
    # ---- pre-flight FIRST, before the integrity walk: a bundle
    # over the 45MB send cap is refused whole.  The refusal used
    # to come only AFTER zipping the whole journal (a 2GB journal
    # deflates to ~140MB, over the cap, after minutes of CPU) —
    # and, until battery75, after the whole-journal strict-JSON
    # health walk too, so a doomed bundle burned minutes of
    # parsing before its fast refusal.  Member selection above
    # is stat-only; estimate the packed size here (sample-ratio
    # for the journal, raw sizes for the small state files — a
    # safe overestimate) and refuse in sample time when it
    # cannot fit.  The estimate is rough, so it only refuses the
    # clearly-doomed case; a bundle the estimate says fits is
    # still fully verified below, still packed, and still
    # checked against the cap after packing.
    packed_estimate = 0.0
    for p in files:
        if p == journal_path:
            est = _estimate_deflated_bytes(p)
            packed_estimate += (est if est is not None
                                else float(p.stat().st_size))
        else:
            packed_estimate += float(p.stat().st_size)
    if packed_estimate > HARVEST_MAX_ZIP_BYTES:
        raise StateBundleError(
            f"state bundle refused before packing: journal "
            f"{journal_path.name} is {journal_path.stat().st_size} "
            f"bytes — packed it is estimated "
            f"{packed_estimate:.0f} bytes, over the 45MB send cap; "
            f"a state bundle is whole or refused, never sliced")

    # ---- verify BEFORE packing: any damage refuses the export.
    # Counts come from the file itself, never the index cache.
    records, bad = _trade_journal_health(ctx, journal_path)
    if bad:
        raise StateBundleError(
            f"trade journal integrity check failed: {bad} unreadable "
            f"line(s) in {journal_path.name} — export refused; the "
            f"bundle would misrepresent a damaged journal as whole")
    if records == 0:
        raise StateBundleError(
            f"trade journal {journal_path.name} is empty (0 "
            "records) — export refused; an empty journal is not "
            "a recoverable state")
    det_dir = _deterministic_dir(ctx, data_dir)
    det_path = det_dir / "deterministic.gsj" if det_dir else None
    det_frames: int | None = None
    det_chain: str | None = None
    if det_path is not None and det_path.is_file() \
            and not _member_is_symlinked(det_path, data_dir) \
            and not _is_hardlinked(det_path) \
            and not (det_dir is not None and det_dir.is_symlink()):
        det_frames, det_chain = verify_deterministic_journal(det_path)
    anchor_epochs: int | None = None
    anchor_through: int | None = None
    anchor_path = det_dir / "anchors.jsonl" if det_dir else None
    if anchor_path is not None and anchor_path.is_file() \
            and not _member_is_symlinked(anchor_path, data_dir) \
            and not _is_hardlinked(anchor_path):
        # Structure verified here (roots, epoch links, seq); the
        # threshold signatures are verified on the box by the
        # runtime, which holds the secret — the secret itself is
        # never exported, and STATE.md says so.
        from goldenswing.live.anchor import AnchorStore
        _ok, _reason = AnchorStore(str(anchor_path)).verify_chain(
            check_signatures=False)
        if not _ok:
            raise StateBundleError(
                f"anchor chain integrity check failed: {_reason} "
                f"— export refused")
        _records = AnchorStore(str(anchor_path)).records()
        # verify_chain does not judge journal_to/leaf_count: an
        # exact-int journal range and leaf_count == len(leaves)
        # are required here, or STATE.md would print forged
        # coverage claims from an unverified field.
        for _rec in _records:
            if not isinstance(_rec, dict):
                raise StateBundleError(
                    "anchor record is not an object — export refused")
            _leaves = _rec.get("leaves")
            _leaf_count = _rec.get("leaf_count")
            if not isinstance(_leaves, list) \
                    or isinstance(_leaf_count, bool) \
                    or not isinstance(_leaf_count, int) \
                    or _leaf_count != len(_leaves):
                raise StateBundleError(
                    "anchor leaf_count does not match its leaves "
                    "— export refused")
            for _field in ("journal_from", "journal_to"):
                if _field in _rec and _rec[_field] is not None:
                    _v = _rec[_field]
                    if isinstance(_v, bool) \
                            or not isinstance(_v, int) or _v < 0:
                        raise StateBundleError(
                            f"anchor {_field} is not an exact "
                            "non-negative int — export refused")
        anchor_epochs = len(_records)
        _through = (_records[-1].get("journal_to")
                    if _records else 0)
        anchor_through = _through if isinstance(_through, int) \
            and not isinstance(_through, bool) else 0
    # Pin member identity at verification time (data11c):
    # a file swapped between verify and pack is a different,
    # unverified member, never the verified one.
    pins = {p: _pin_member(p) for p in files}
    # Arcname validation + duplicate refusal BEFORE opening.
    arcs: list[str] = []
    seen_arcs: set[str] = {_arc_key(n) for n in (
        "STATE.md", "manifest.json", BUNDLE_MANIFEST_NAME)}
    for p in files:
        arc = _state_arcname(p, data_dir)
        try:
            _validate_arcname(arc)
        except ValueError as exc:
            raise StateBundleError(str(exc)) from exc
        if _arc_key(arc) in seen_arcs:
            raise StateBundleError(
                f"state bundle arcname {_safe_name(arc)!r} "
                "duplicates another member — export refused")
        seen_arcs.add(_arc_key(arc))
        arcs.append(arc)
    for p in files:
        if p.suffix == ".jsonl" and p != journal_path:
            _recs, cbad = _jsonl_health(p)
            if cbad:
                raise StateBundleError(
                    f"journal integrity check failed: {cbad} "
                    f"unreadable line(s) in {p.name} — export refused")
        elif p.suffix == ".json":
            if p.stat().st_size > HARVEST_MAX_FILE_BYTES:
                raise StateBundleError(
                    f"state file {p.name} exceeds the 20MB cap "
                    "— export refused")
            try:
                _parsed_state = _strict_json_loads(
                    p.read_text(encoding="utf-8-sig"))
                if _secret_bearing_frozen(_parsed_state):
                    raise StateBundleError(
                        f"state file {p.name} carries secret "
                        "material — export refused")
            except StateBundleError:
                raise
            except (ValueError, OSError, UnicodeDecodeError) as exc:
                raise StateBundleError(
                    f"state file {p.name} is not readable strict "
                    f"JSON: {_safe_exc(exc)}") from exc

    # ---- pack: journal + state, then STATE.md, then the family
    # manifest, then the contract manifest LAST.  Built in a
    # mkstemp sibling and replace-published into place; each member
    # is streamed once and hashed over exactly the bytes zipped.
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else \
        data_dir / "reports"
    try:
        out_dir = _prepare_out_dir(out_dir)
    except ValueError as exc:
        raise StateBundleError(str(exc)) from exc
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    zip_path = out_dir / f"{zip_prefix}-{stamp}.zip"
    family: dict = {}
    entries: list[dict] = []

    def _build(tmp_path: Path) -> None:
        with zipfile.ZipFile(tmp_path, "w",
                             zipfile.ZIP_DEFLATED) as zf:
            for p, arc in zip(files, arcs):
                if _member_is_symlinked(p, data_dir) \
                        or _is_hardlinked(p) \
                        or _secret_member_name(arc):
                    raise StateBundleError(
                        f"state member {_safe_name(arc)!r} "
                        "became a symlink/hardlink; export "
                        "refused")
                digest = hashlib.sha256()
                written = 0
                pin = pins[p]
                with p.open("rb") as src, \
                        zf.open(arc, "w") as dst:
                    fst = os.fstat(src.fileno())
                    if (fst.st_dev, fst.st_ino,
                            fst.st_size) != pin:
                        raise StateBundleError(
                            f"state member {arc!r} changed "
                            "identity while packing; refused")
                    while True:
                        chunk = src.read(1 << 20)
                        if not chunk:
                            break
                        written += len(chunk)
                        digest.update(chunk)
                        dst.write(chunk)
                entries.append({"arcname": arc, "bytes": written,
                                "sha256": digest.hexdigest()})
                zf.fp.flush()
                if os.path.getsize(tmp_path) \
                        > HARVEST_MAX_ZIP_BYTES:
                    raise StateBundleError(
                        "state bundle exceeds the 45MB send "
                        "cap while packing; refused whole")
            family.update({
                "bundle": "goldenswing state export",
                "exported_utc": datetime.now(
                    timezone.utc).isoformat(),
                "journal": _export_redact(str(journal_path)),
                "journal_records": records,
                "deterministic_frames": det_frames,
                "deterministic_head_chain": det_chain,
                "anchor_epochs": anchor_epochs,
                "anchor_journal_through": anchor_through,
                "files": entries,
                "skipped": skipped,
                "zip_bytes": None,
            })
            md_lines = [
                "# GoldenSwing state bundle", "",
                f"exported_utc: {_md(family['exported_utc'])}",
                f"journal: {_md(journal_path.name)} — {records} "
                f"records, integrity verified (0 unreadable "
                f"lines)", ""]
            if det_frames is not None:
                md_lines.append(
                    f"deterministic journal: {det_frames} frames, "
                    f"chain verified, head "
                    f"{_md(str(det_chain)[:12])}…")
            else:
                md_lines.append(
                    "deterministic journal: not present")
            if anchor_epochs is not None:
                md_lines.append(
                    f"journal anchors: {anchor_epochs} Merkle "
                    f"epoch(s), covering journal through seq "
                    f"{anchor_through}; epoch chain structure "
                    f"verified before packing (threshold "
                    f"signatures verified on the box — the "
                    f"engine secret is never exported)")
            elif det_frames is not None:
                md_lines.append(
                    "journal anchors: none yet — no epoch written")
            md_lines += ["", "## Files in this bundle", ""]
            for e in entries:
                md_lines.append(
                    f"- {_md(e['arcname'])} ({e['bytes']} bytes, "
                    f"sha256 {e['sha256'][:12]}…)")
            if skipped:
                md_lines += ["", "## Skipped", ""]
                for s in skipped:
                    md_lines.append(
                        f"- {_md(s['arcname'])}: "
                        f"{_md(s['reason'])}")
            md_lines += ["",
                         "Integrity was verified BEFORE packing; "
                         "any damage would have refused the "
                         "export.  The bundle carries "
                         "bundle.manifest.json (the "
                         "nomorals-bundle contract) — Devon "
                         "opens and verifies it natively.", ""]
            state_bytes = "\n".join(md_lines).encode("utf-8")
            zf.writestr("STATE.md", state_bytes)
            family_bytes = json.dumps(
                family, indent=2, allow_nan=False,
                default=str).encode("utf-8")
            zf.writestr("manifest.json", family_bytes)
            bundle_members = [
                {"name": e["arcname"], "size": e["bytes"],
                 "sha256": e["sha256"], "is_dir": False}
                for e in entries]
            bundle_members.append(
                bytes_member("STATE.md", state_bytes))
            bundle_members.append(
                bytes_member("manifest.json", family_bytes))
            zf.writestr(BUNDLE_MANIFEST_NAME,
                        bundle_manifest_bytes(
                            bundle_members,
                            created_by="goldenswing",
                            kind="journal-state"))

    try:
        size = _atomic_zip_write(
            out_dir, zip_path, _build,
            max_bytes=HARVEST_MAX_ZIP_BYTES)
    except ValueError as exc:
        raise StateBundleError(str(exc)) from exc
    if size > HARVEST_MAX_ZIP_BYTES:
        zip_path.unlink(missing_ok=True)
        raise StateBundleError(
            f"state bundle is {size} bytes — over the 45MB send "
            f"cap; a state bundle is whole or refused, never sliced")
    family["zip_bytes"] = size
    family["zip_name"] = zip_path.name
    return zip_path, family


@command("/statebundle",
         "verified journal + guard/deterministic state as one bundle ZIP")
def _statebundle(ctx: CommandContext, args: list[str]) -> CommandResult:
    if args:
        return CommandResult(text="usage: /statebundle")
    try:
        zip_path, manifest = build_state_bundle(ctx)
    except StateBundleError as exc:
        return CommandResult(
            text=f"state bundle refused: {_safe_exc(exc)}")
    except Exception as exc:
        return CommandResult(
            text=f"state bundle failed: {_safe_exc(exc)}")
    det = (f", deterministic {manifest['deterministic_frames']} frames"
           if manifest.get("deterministic_frames") is not None else "")
    caption = (f"🗄️ state bundle — journal "
               f"{manifest['journal_records']} records "
               f"(integrity verified{det}), "
               f"{len(manifest['files'])} files, "
               f"{manifest['zip_bytes'] // 1024}KB")
    return CommandResult(document=zip_path, caption=caption)


# ------------------------------------------------------------------ engine /
# backtest commands (deterministic engine + Telegram wiring).
#
# /backtest [days] [playbook] [sweep]
#                  — RUN a real whole-engine backtest (the live signal
#                  path: MT5Runner over historical bars via the sim
#                  feed/executor in scripts/backtest_full_engine.py),
#                  NOT an export of the paper journal.  Runs in a
#                  background thread so Telegram polling never blocks:
#                  the handler returns a "running…" ack immediately
#                  and the report file + summary are delivered through
#                  ctx.deliver when the run finishes (timeout 8h —
#                  measured engine speed is ~0.25s/tick, so 30 days is
#                  ~2.4h; a 10-minute timeout could never finish).
#                  Default 30 days, cap 90 days.  `sweep` = all
#                  playbooks over 90 days.  A bare playbook name runs
#                  that playbook alone.
# /backtest_send — same run, with the explicit instruction to drop the
#                  file back to Muse for review.
# /backtest_export — the OLD /backtest behaviour, renamed: export the
#                  paper journal's closed trades as a report file.
#                  /backtest must never be an exporter again.
# /journal       — journal head / record count / last record.
# /snapshot      — deterministic-engine snapshot manifest (N / N_prev)
#                  when an engine dir exists, else an honest "none yet".
# /reconcile     — reconciliation status from the journal (open vs
#                  closed); the live Reconciler is reported when the
#                  runner attaches one on ctx (ctx.reconciler).
# /health        — feed + journal + open positions in one reply.

#: Executing playbooks (the only ones /backtest can run alone).
BACKTEST_PLAYBOOKS: tuple[str, ...] = (
    "sweep_reversal", "fvg_midline", "trendline_retest", "fvg_limit",
    "inversion", "killzone_open", "judas_swing")

BACKTEST_DEFAULT_DAYS = 30
BACKTEST_MAX_DAYS = 90
# Timeout for one backtest run.  MEASURED (2026-10-16), not guessed:
# two-point fit from real runs (200 ticks = 113s, 1,109 ticks = 341s):
# ~65s startup (data load + full-history featurization + playbook
# fast-forward) + ~0.25s/tick, and one day is ~1,152 ticks
# (288 M5 bars x 4 ticks).  So 1 day is ~6 min, 30 days ~2.4h,
# 90 days ~7.2h.  A 10-minute timeout can never finish a real run
# — the job runs in a background subprocess, Telegram polling
# never blocks, and the ack quotes the measured ETA.
BACKTEST_TIMEOUT_S = 8 * 3600  # 8 hours: covers 90 days + startup
BACKTEST_STARTUP_S = 65.0
BACKTEST_SECONDS_PER_TICK = 0.25
BACKTEST_TICKS_PER_DAY = 1152


def estimate_backtest_eta_s(days: int) -> float:
    """Estimated wall seconds for a `days`-long backtest run."""
    return BACKTEST_STARTUP_S + days * BACKTEST_TICKS_PER_DAY \
        * BACKTEST_SECONDS_PER_TICK


def _eta_text(days: int) -> str:
    mins = estimate_backtest_eta_s(days) / 60.0
    if mins < 90:
        return f"~{mins:.0f} min"
    return f"~{mins / 60.0:.1f} h"


def _backtest_rows_and_unknown(
        ctx: CommandContext) -> tuple[list[dict], int]:
    """(known-R trade rows, unknown-R count) for the exporter.

    Unknown R is excluded and counted — never exported as a
    fabricated 0.0R breakeven row."""
    from goldenswing.execution.learning import pnl_or_none, r_or_none
    from goldenswing.execution.reporting import iter_paper_trades
    if ctx.journal is None:
        return [], 0
    rows: list[dict] = []
    unknown = 0
    for t in iter_paper_trades(ctx.journal):
        r_net = r_or_none(t.get("r_net"))
        if r_net is None:
            unknown += 1
            continue
        rows.append({
            "playbook": t.get("playbook", "?"),
            "direction": t.get("direction", 0),
            "r_net": r_net,
            # Junk pnl_money is unknown PnL (counted in the
            # summary), never a crash in write_report or a
            # fabricated $0.
            "pnl": pnl_or_none(t.get("pnl_money")),
            "reason": t.get("reason", ""),
        })
    return rows, unknown


def _backtest_rows_from_journal(ctx: CommandContext) -> list[dict]:
    """Trade rows for the backtest exporter, from the paper journal
    (known-R only; see _backtest_rows_and_unknown)."""
    return _backtest_rows_and_unknown(ctx)[0]


def _d1_coverage(ctx: CommandContext) -> tuple[int | None, bool]:
    """(d1_bars, d1_stale) from feed_status when available.

    The paper loop reports hierarchy-blocked D1 staleness via
    feed_status; when it says the D1 feed is stale the backtest
    summary must say so too — never claim clean on stale D1 data.
    """
    fs = ctx.feed_status if isinstance(ctx.feed_status, dict) else {}
    if not fs:
        return None, False
    # Missing/string ok is not ok (feed4c, same shape as
    # fmt_feed_line): only a real True is a healthy feed.
    stale = fs.get("ok") is not True
    return None, stale


def build_backtest_export_result(ctx: CommandContext, *,
                                 drop_back: bool = False) -> CommandResult:
    """The journal exporter: paper-journal closed trades -> report file.

    This is the OLD /backtest behaviour, renamed.  /backtest itself
    runs a real backtest; this stays for exporting what the paper
    loop actually traded.
    """
    from goldenswing.engine.backtest_export import (
        format_summary, write_report)
    if ctx.journal is None:
        return CommandResult(
            text="no journal attached — nothing to export. "
                 "Run the paper loop or a backtest first.")
    rows, r_unknown = _backtest_rows_and_unknown(ctx)
    if not rows:
        if r_unknown:
            return CommandResult(
                text=f"export refused: {r_unknown} closed "
                     "trade(s) have unknown R and none have a "
                     "known R — nothing honest to export.")
        return CommandResult(
            text="no closed trades in the journal yet — "
                 "nothing to export. Run the paper loop first.")
    d1_bars, d1_stale = _d1_coverage(ctx)
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else \
        Path.cwd() / "data" / "reports"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    try:
        path, _summary = write_report(
            rows, out_dir / f"backtest-{stamp}.md",
            period="paper journal", d1_bars=d1_bars,
            d1_stale=d1_stale)
    except (ValueError, OSError) as exc:
        return CommandResult(
            text=f"export refused: {_safe_exc(exc)}")
    summary = format_summary(_summary)
    caption = summary
    if r_unknown:
        caption += (f"\n{r_unknown} closed trade(s) with unknown "
                    "R excluded from this export.")
    # A corrupt journal must not export as a clean report:
    # unreadable lines are named in the caption.
    bad = getattr(ctx.journal, "last_read_bad_lines", None)
    if isinstance(bad, bool) or not isinstance(bad, int) \
            or bad < 0:
        bad = 0
        index_bad = getattr(ctx.journal, "index_bad_lines", None)
        if callable(index_bad):
            try:
                v = index_bad()
            except Exception:  # noqa: BLE001 - count is advisory
                v = None
            if isinstance(v, int) and not isinstance(v, bool) \
                    and v > 0:
                bad = v
    if bad:
        caption += (f"\nWARNING: {bad} unreadable journal "
                    "line(s) — this export is NOT the whole "
                    "journal.")
    if drop_back:
        caption += "\nDrop this file back to Muse for review."
    # Caption limit is 1024 chars in the sender; keep it concise.
    if len(caption) > 1000:
        caption = caption[:997] + "…"
    # Documents carry navigation too (audit check 3).
    return CommandResult(
        document=path, caption=caption,
        reply_markup=fmt_next_keyboard("/status", "/backtest", "/report"))


# Backwards-compatible alias (old name); new code uses the export name.
def build_backtest_result(ctx: CommandContext, *,
                          drop_back: bool = False) -> CommandResult:
    """Deprecated: the old exporter.  Use build_backtest_export_result."""
    return build_backtest_export_result(ctx, drop_back=drop_back)


# ------------------------------------------------------- real backtest jobs

@dataclass
class BacktestJob:
    """One async whole-engine backtest run."""
    days: int
    playbook: str | None
    drop_back: bool
    out_dir: Path
    status: str = "running"          # running | done | failed
    report: dict | None = None       # results.json content on success
    report_path: Path | None = None  # markdown report on success
    error: str | None = None
    thread: threading.Thread | None = None


_BACKTEST_JOBS: dict[str, BacktestJob] = {}
_BACKTEST_LOCK = threading.Lock()
#: Test hook: when set, jobs call this instead of the subprocess.
#: Signature: fn(job) -> dict (results.json content).  None = real run.
_BACKTEST_RUNNER_OVERRIDE: Callable | None = None


def set_backtest_runner_for_tests(fn: Callable | None) -> None:
    """Install / clear the test runner override for backtest jobs."""
    global _BACKTEST_RUNNER_OVERRIDE
    _BACKTEST_RUNNER_OVERRIDE = fn


def reset_backtest_jobs_for_tests() -> None:
    """Clear finished/running job state (tests only)."""
    with _BACKTEST_LOCK:
        _BACKTEST_JOBS.clear()


def _parse_backtest_args_full(args):
    """(days, playbook, error, capped) — see parse_backtest_args."""
    def _err(detail: str):
        return (BACKTEST_DEFAULT_DAYS, None,
                f"{detail} — use a day count "
                f"(1–{BACKTEST_MAX_DAYS}), a playbook name "
                f"({', '.join(BACKTEST_PLAYBOOKS)}), or `sweep`.",
                False)

    if args is None:
        args = []
    if isinstance(args, (str, bytes)) \
            or not isinstance(args, (list, tuple)):
        return _err("unknown /backtest args (not a token list)")
    days: int | None = None
    playbook: str | None = None
    sweep = False
    capped = False
    seen: set[str] = set()
    for tok in args:
        if not isinstance(tok, str):
            return _err(
                f"unknown /backtest arg ({type(tok).__name__})")
        low = tok.strip().lower()
        if low in seen:
            return _err(
                f"duplicate /backtest arg "
                f"{_redact_text(_single_line(tok, 64))!r}")
        seen.add(low)
        if low == "sweep":
            if playbook is not None:
                return _err(
                    "conflicting /backtest args: `sweep` (all "
                    "playbooks) with a single playbook")
            sweep = True
        elif _ascii_digits_value(low, BACKTEST_MAX_DAYS) is not None:
            if days is not None:
                return _err("conflicting /backtest day counts")
            # Clamp by significant digits: a huge ASCII count
            # caps at 90, never crashes int() on the digit cap.
            digits = low.lstrip("0")
            capped = len(digits) > 2 or (
                bool(digits) and int(digits) > BACKTEST_MAX_DAYS)
            days = _ascii_digits_value(low, BACKTEST_MAX_DAYS)
        elif low in BACKTEST_PLAYBOOKS:
            if sweep:
                return _err(
                    "conflicting /backtest args: a single "
                    "playbook with `sweep` (all playbooks)")
            if playbook is not None:
                return _err("conflicting /backtest playbooks")
            playbook = low
        else:
            # Echo bounded + cleaned + redacted: a huge or
            # token-shaped arg must not ride back whole.  This
            # also refuses non-ASCII digits (Arabic-Indic,
            # superscripts) that isdigit()/int() mishandle.
            shown = _redact_text(_single_line(tok, 64))
            return _err(f"unknown /backtest arg {shown!r}")
    if days is None:
        days = BACKTEST_MAX_DAYS if sweep else BACKTEST_DEFAULT_DAYS
    if days < 1:
        days = 1
    return days, playbook, None, capped


def parse_backtest_args(args: list[str]) -> tuple[int, str | None, str | None]:
    """Parse /backtest args -> (days, playbook, error).

    Tokens: an ASCII integer = days (clamped to 1..90, huge
    counts cap without crashing); a known executing playbook
    name = run it alone; ``sweep`` = all playbooks, 90 days
    unless an explicit day count is given.  Duplicates and
    conflicts (two day counts, two playbooks, sweep+playbook)
    refuse; anything else is an error naming the valid tokens,
    with the offending token echoed bounded.
    """
    days, playbook, error, _capped = _parse_backtest_args_full(args)
    return days, playbook, error

def _backtest_limits_block(d1_stale: bool) -> str:
    """Honest limits block for every backtest report."""
    lines = [
        "⚠️ Limits (read before trusting this):",
        "• Ticks are simulated: 4 per M5 bar in fixed OHLC order — "
        "intrabar path is approximated, not real ticks.",
        "• Fills at tick mid, zero slippage model; spread constant 0.20 "
        "(Exness demo minimum — real spread varies).",
        "• H4/D1/W1/MN1 resampled from H1; D1 was H1-resampled. "
        "W1/MN1 EMA200 insufficient → Golden Swing untestable, "
        "alignment never reaches Golden Swing on this window.",
        "• News pause OFF (no historical calendar); Golden Swing "
        "confirmation auto-fire (timeout default).",
    ]
    if d1_stale:
        lines.append("• ⚠️ D1 feed was STALE at run time — D1 coverage "
                     "insufficient, treat D1-gated results as suspect.")
    return "\n".join(lines)


def _report_count(value) -> int | None:
    """A non-negative integral count from a report, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value < 10 ** 15 else None
    out = _finite_float(value)
    if out is None or out < 0 or out != int(out) or out >= 10 ** 15:
        return None
    return int(out)


def _strict_report_json(report) -> str:
    """Report JSON for the markdown fence: strict, bounded,
    fence-safe.  Non-finite/huge numbers become null, secret-
    named values become null, respelled duplicate keys drop
    to null (never last-wins), lying containers export their
    stored entries, and a string carrying ``` cannot break
    out of the code fence into forged report sections."""
    def clean(v, depth=0):
        if depth > 8:
            return None
        if v is None or isinstance(v, bool):
            return v
        if isinstance(v, str):
            return _redact_text(_single_line(str.__str__(v), 500))
        if isinstance(v, (int, float)):
            return _finite_float(v)
        if isinstance(v, dict):
            out, canon_seen = {}, set()
            for k, val in list(dict.copy(v).items())[:200]:
                if not isinstance(k, str):
                    continue
                key = _single_line(str.__str__(k), 128)
                canon = _canon_key(key)
                if canon in canon_seen:
                    out[key] = None
                    continue
                canon_seen.add(canon)
                out[key] = None if _SECRET_KEY_RE.search(canon) \
                    else clean(val, depth + 1)
            return out
        if isinstance(v, (list, tuple)):
            items = list.copy(v) if isinstance(v, list) \
                else tuple.__getitem__(v, slice(None))
            return [clean(x, depth + 1) for x in items[:200]]
        return None
    try:
        dumped = json.dumps(clean(report), indent=2,
                            allow_nan=False)
    except (TypeError, ValueError):
        dumped = "{}"
    if len(dumped) > 200_000:
        dumped = dumped[:200_000] + "\n… (report JSON truncated)"
    return dumped.replace("`", "'")


def format_backtest_report(report: dict, *, days: int,
                            playbook: str | None,
                            d1_stale: bool) -> tuple[str, str]:
    """Septorch-style (summary, markdown) from a results.json report.

    Every number is finite-or-unknown and jointly possible:
    NaN/inf/string/huge junk renders unknown, a zero-closed
    book carries no win%/PF/total, PF infinity is only the
    all-win convention, avg R must be total/closed, drawdown
    must contain the loss, and per-playbook rows must
    reconcile with the closed count — an impossible summary
    is withheld field by field, never rendered as fact."""
    report = dict.copy(report) if isinstance(report, dict) else {}
    window = report.get("window")
    window = dict.copy(window) if isinstance(window, dict) else {}
    trades = report.get("trades")
    trades = dict.copy(trades) if isinstance(trades, dict) else {}
    per_pb = report.get("per_playbook")
    per_pb = dict.copy(per_pb) if isinstance(per_pb, dict) else {}
    for _wk in ("start", "end_open"):
        _wv = window.get(_wk)
        if isinstance(_wv, str):
            try:
                _wd = datetime.fromisoformat(
                    str.__str__(_wv).strip().replace("Z", "+00:00"))
            except ValueError:
                window[_wk] = None
                continue
            if _wd.tzinfo is None:
                _wd = _wd.replace(tzinfo=timezone.utc)
            if _wd > datetime.now(timezone.utc) \
                    + timedelta(days=1) \
                    or _wd.year < 1980:
                window[_wk] = None  # future window is not history
    closed = _report_count(trades.get("closed"))
    open_at_end = _report_count(trades.get("open_at_end"))
    win_rate = _finite_float(trades.get("win_rate"))
    if win_rate is not None and not 0.0 <= win_rate <= 1.0:
        win_rate = None
    total_r = _finite_float(trades.get("total_r"))
    total_dollar = _finite_float(trades.get("total_dollar"))
    pf_raw = trades.get("profit_factor")
    pf_inf = isinstance(pf_raw, float) and math.isinf(pf_raw) \
        and pf_raw > 0
    pf = None if pf_inf else _finite_float(pf_raw)
    if pf is not None and pf < 0:
        pf = None
    max_dd = _finite_float(trades.get("max_drawdown_r"))
    if max_dd is not None and max_dd < 0:
        max_dd = None
    unrealized_r = _finite_float(
        trades.get("open_at_end_unrealized_r"))
    avg_r = _finite_float(trades.get("avg_r"))
    if closed == 0:
        win_rate = total_r = total_dollar = avg_r = None
        pf, pf_inf, max_dd = None, False, None
    elif closed:
        tol = 1e-6 * max(1.0, abs(total_r or 0.0)) + 0.011
        if win_rate is not None:
            wins = win_rate * closed
            if abs(wins - round(wins)) > 1e-6 * max(1, closed):
                win_rate = None
        if avg_r is not None and total_r is not None \
                and abs(avg_r - total_r / closed) > tol:
            avg_r = None
        if pf_inf and not (win_rate == 1.0
                           and (total_r or 0) > 0
                           and not max_dd):
            pf_inf = False
        if pf is not None and (
                (win_rate == 1.0)
                or (win_rate == 0.0 and pf > 0)
                or (win_rate not in (None, 0.0) and pf == 0)
                or (total_r is not None and (
                    (pf < 1 and total_r > tol)
                    or (pf > 1 and total_r < -tol)
                    or (pf == 1 and abs(total_r) > tol)))):
            pf = None
        if max_dd is not None and total_r is not None \
                and max_dd + tol < max(0.0, -total_r):
            max_dd = None
        if max_dd == 0 and pf is not None:
            max_dd = None  # a finite PF means a loss drew down
    if open_at_end == 0 and unrealized_r:
        unrealized_r = None
    pf_txt = "∞" if pf_inf else (
        f"{pf:.2f}" if pf is not None else "unknown")
    pb_txt = playbook if isinstance(playbook, str) and playbook \
        else "all executing"
    ticks = _report_count(window.get("ticks"))
    ticks_txt = f"{ticks:,}" if ticks is not None else "unknown"
    days_txt = days if _report_count(days) is not None else "unknown"
    lines = [
        fmt_section("📊", "Backtest — Whole Engine"),
        f"period: last {fmt_code(days_txt)} days · "
        f"{fmt_code(window.get('start'))} → "
        f"{fmt_code(window.get('end_open'))}",
        f"playbooks: {fmt_code(pb_txt)} · "
        f"ticks: {fmt_code(ticks_txt)}",
        "",
        fmt_section("📈", "Trades"),
        f"closed: {fmt_code(closed)} · "
        f"open at end: {fmt_code(open_at_end)} "
        f"(unrealized "
        f"{fmt_code(f'{unrealized_r:+.2f}R' if unrealized_r is not None else None)}"
        f", not in totals)",
        f"win rate: "
        f"{fmt_progress(win_rate) if win_rate is not None else 'unknown'}",
        f"total: {fmt_r(total_r)} · {fmt_pnl(total_dollar)} · "
        f"avg {fmt_code(f'{avg_r:+.3f}R' if avg_r is not None else None)} · "
        f"PF {fmt_code(pf_txt)} · "
        f"MaxDD {fmt_code(f'{max_dd:.2f}R' if max_dd is not None else None)}",
        "",
        fmt_section("🎯", "Per-Playbook"),
    ]
    pb_rows = []
    for name in sorted(per_pb, key=str):
        d = per_pb[name]
        if isinstance(d, dict):
            pb_rows.append((name, dict.copy(d)))
    pb_inconsistent = False
    if closed is not None and pb_rows:
        counts = [_report_count(d.get("trades"))
                  for _n, d in pb_rows]
        if all(c is not None for c in counts) \
                and sum(counts) != closed:
            # Parts must sum to the whole: a partial sleeve
            # list beside the full closed count is a forged
            # reconciliation, not a summary.
            pb_inconsistent = True
        if closed == 0 and any(counts):
            pb_inconsistent = True
    shown = 0
    if pb_inconsistent:
        lines.append(
            f"  {fmt_none()} — per-playbook rows do not "
            "reconcile with the closed count; withheld")
    else:
        for name, d in pb_rows:
            if shown >= 20:
                lines.append(
                    f"  … and {len(pb_rows) - shown} more "
                    "playbook(s) omitted")
                break
            shown += 1
            lines.append(
                f"  🎯 {fmt_code(name)}: "
                f"{fmt_code(_report_count(d.get('trades')))} "
                f"trades, "
                f"{fmt_r(_finite_float(d.get('total_r')))} · "
                f"{fmt_pnl(_finite_float(d.get('total_dollar')))}")
        if not shown:
            lines.append(f"  {fmt_none()} — no closed trades")
    lines += ["", _backtest_limits_block(bool(d1_stale))]
    summary = "\n".join(lines)
    md = summary + "\n\n```json\n" \
        + _strict_report_json(report) + "\n```\n"
    return summary, md

def _run_backtest_subprocess(job: BacktestJob) -> dict:
    """Run the real whole-engine backtest; return results.json content."""
    repo_root = Path(__file__).resolve().parents[2]
    script = repo_root / "scripts" / "backtest_full_engine.py"
    cmd = [sys.executable, str(script), "--out", str(job.out_dir),
           "--days", str(job.days)]
    if job.playbook:
        cmd += ["--only-playbook", job.playbook]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          timeout=BACKTEST_TIMEOUT_S, encoding="utf-8",
                          errors="replace")
    results_path = job.out_dir / "results.json"
    if proc.returncode != 0:
        combined = proc.stderr or proc.stdout or ""
        # Missing-feed failure must surface as the clear message,
        # never a pandas traceback as the first signal.
        if "Backtest data missing:" in combined:
            line = next(
                (ln.strip() for ln in combined.splitlines()
                 if "Backtest data missing:" in ln),
                combined.strip())
            raise RuntimeError(_redact_text(_single_line(line, 500)))
        tail = _redact_text(_single_line(combined[-500:], 500))
        raise RuntimeError(
            f"backtest subprocess failed (exit {proc.returncode}): {tail}")
    if results_path.is_symlink() \
            or not results_path.is_file() \
            or results_path.stat().st_size > 10_000_000:
        raise RuntimeError(
            "backtest subprocess finished but results.json is "
            "missing, a symlink, or oversized")
    return _strict_json_loads(
        results_path.read_text(encoding="utf-8-sig"))


def _finish_backtest_job(job: BacktestJob, ctx: CommandContext,
                         d1_stale: bool) -> None:
    """Run one job to completion, then deliver its report."""
    try:
        # Read once (win7b): check-then-call re-read let a
        # concurrent clear/swap change the runner mid-job.
        override = _BACKTEST_RUNNER_OVERRIDE
        if override is not None:
            report = override(job)
        else:
            report = _run_backtest_subprocess(job)
        summary, md = format_backtest_report(
            report, days=job.days, playbook=job.playbook, d1_stale=d1_stale)
        if job.drop_back:
            summary += "\nDrop this file back to Muse for review."
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        pb_tag = job.playbook or "all"
        path = job.out_dir / f"backtest-{job.days}d-{pb_tag}-{stamp}.md"
        _atomic_text_write(path, md)
        job.report = report
        job.report_path = path
        job.status = "done"
        caption = summary if len(summary) <= 1000 else summary[:997] + "…"
        # Mirror the backtest ack's buttons on the delivered file.
        result = CommandResult(
            document=path, caption=caption,
            reply_markup=fmt_next_keyboard("/backtest_export", "/status",
                                           "/health"))
    except BaseException as exc:  # noqa: BLE001 — a failed run
        # still reports: a worker dying with SystemExit (conc4b)
        # used to vanish with no delivery and status stuck
        # "running" in a popped job.
        job.status = "failed"
        job.error = _safe_exc(exc)
        if "Backtest data missing:" in str(exc):
            _missing = next(
                (ln.strip() for ln in str(exc).splitlines()
                 if "Backtest data missing:" in ln), "")
            result = CommandResult(
                text=f"📊 Backtest data missing — no run started.\n"
                     f"{_redact_text(_single_line(_missing, 500))}\n"
                     f"({job.days} days, playbook "
                     f"{job.playbook or 'all'}) — pull the latest "
                     f"main on EC2, then re-run with /backtest.")
        else:
            result = CommandResult(
                text=f"📊 Backtest failed: {job.error}\n"
                     f"({job.days} days, playbook "
                     f"{job.playbook or 'all'}) — the run itself errored, "
                     f"not the engine. Re-run with /backtest.")
    # Deliver BEFORE releasing the slot (conc4b): popping first
    # let a new job start during delivery, so its ack/report
    # could land before this job's report — out-of-order
    # completion the owner reads as the wrong run's result.
    try:
        try:
            deliver = getattr(ctx, "deliver", None)
        except BaseException:  # noqa: BLE001 — flipping ctx
            deliver = None
        if callable(deliver):
            try:
                deliver(result)
            except BaseException:  # noqa: BLE001
                # win7b: SystemExit from delivery killed the
                # worker thread; containment matches Exception.
                pass  # delivery failure must not resurrect the job
    finally:
        with _BACKTEST_LOCK:
            # Pop only OUR job: a reset/new job must not be
            # evicted by a finishing predecessor (races lane).
            if _BACKTEST_JOBS.get("global") is job:
                _BACKTEST_JOBS.pop("global", None)


def start_backtest_job(ctx: CommandContext, *, days: int,
                       playbook: str | None, drop_back: bool,
                       d1_stale: bool) -> tuple[BacktestJob | None, str | None]:
    """Start an async backtest job, or (None, reason) if one is running."""
    # win7b: reports_dir read ONCE (bool-then-Path re-read let a
    # flipping property send the job to a second directory), and
    # only an exact str/Path names a directory.
    reports_dir = getattr(ctx, "reports_dir", None)
    from pathlib import PosixPath, WindowsPath
    if type(reports_dir) in (Path, PosixPath, WindowsPath):
        out_dir = Path(str(reports_dir))
    elif type(reports_dir) is str and reports_dir:
        out_dir = Path(reports_dir)
    elif reports_dir is None:
        out_dir = Path.cwd() / "data" / "reports"
    else:
        raise ValueError(
            f"reports_dir is not a path: "
            f"{type(reports_dir).__name__}")
    out_dir.mkdir(parents=True, exist_ok=True)
    with _BACKTEST_LOCK:
        existing = _BACKTEST_JOBS.get("global")
        # Slot held until delivery completes (conc4b): a done
        # job still delivering owns it — starting the next run
        # here delivered reports out of order.
        if existing is not None:
            return None, "already running"
        job = BacktestJob(days=days, playbook=playbook,
                          drop_back=drop_back, out_dir=out_dir)
        _BACKTEST_JOBS["global"] = job
    thread = threading.Thread(target=_finish_backtest_job,
                              args=(job, ctx, d1_stale),
                              daemon=True, name="goldenswing-backtest")
    job.thread = thread
    try:
        thread.start()
    except BaseException:
        # A thread that never starts must not wedge /backtest
        # as "already running" for the process life (win6b:
        # BaseException included).
        with _BACKTEST_LOCK:
            if _BACKTEST_JOBS.get("global") is job:
                _BACKTEST_JOBS.pop("global", None)
        raise
    return job, None


def start_backtest_from_args(ctx: CommandContext, args: list[str], *,
                             drop_back: bool) -> CommandResult:
    """Shared /backtest + /backtest_send: parse, start, ack."""
    days, playbook, error, was_capped = _parse_backtest_args_full(args)
    if error:
        return CommandResult(text=error)
    _d1_bars, d1_stale = _d1_coverage(ctx)
    try:
        _job, busy = start_backtest_job(
            ctx, days=days, playbook=playbook, drop_back=drop_back,
            d1_stale=d1_stale)
    except BaseException as exc:  # noqa: BLE001
        # win7b: mkdir/thread.start failure freed the slot but
        # propagated — the tap got no reply. Honest failure text.
        return CommandResult(
            text=f"📊 Backtest could not start: {_safe_exc(exc)} "
                 "— no run started. Re-run with /backtest.")
    if busy:
        return CommandResult(
            text="📊 Backtest already running — wait for its report "
                 "before starting another. One run at a time.")
    capped = (f" (requested > {BACKTEST_MAX_DAYS}, capped)"
              if was_capped else "")
    stale = ("\n⚠️ D1 feed is STALE — D1 coverage insufficient, "
             "results will carry that warning."
             if d1_stale else "")
    return CommandResult(
        text="📊 Backtest running…\n"
             f"period: last {fmt_code(days)} days{capped} · "
             f"playbooks: {fmt_code(playbook or 'all executing')}\n"
             "engine: real MT5Runner over historical bars (sim "
             "feed/executor) · $10,000 · 1% risk · spread 0.20\n"
             f"ETA: {fmt_code(_eta_text(days))} (measured ~0.25s/tick + "
             "~65s startup) — I'll send the report file + summary "
             "when it finishes. The bot keeps trading meanwhile."
             f"{stale}",
        reply_markup=fmt_next_keyboard("/backtest_export", "/status",
                                        "/health"))


@command("/backtest", "run a real whole-engine backtest (async)")
def _backtest(ctx: CommandContext, args: list[str]) -> CommandResult:
    return start_backtest_from_args(ctx, args, drop_back=False)


@command("/backtest_send", "run a real backtest, send file to drop back")
def _backtest_send(ctx: CommandContext, args: list[str]) -> CommandResult:
    return start_backtest_from_args(ctx, args, drop_back=True)


@command("/backtest_export", "export paper-journal trades as a report file")
def _backtest_export(ctx: CommandContext, args: list[str]) -> CommandResult:
    if args:
        return CommandResult(text="usage: /backtest_export")
    return build_backtest_export_result(ctx, drop_back=False)


@command("/journal_export", "export paper-journal trades as a report file")
def _journal_export(ctx: CommandContext, args: list[str]) -> CommandResult:
    if args:
        return CommandResult(text="usage: /journal_export")
    return build_backtest_export_result(ctx, drop_back=False)


@command("/journal", "journal head / record count / last record")
def _journal(ctx: CommandContext, args: list[str]) -> CommandResult:
    if ctx.journal is None:
        return CommandResult(text="no journal attached.")
    count, bad, last, error = journal_summary(ctx)
    lines = [fmt_section("📓", "Journal"),
             f"journal: {fmt_code(ctx.journal_path or '(unknown path)')}"]
    if error is not None:
        # A failed read is a failure, not "records: 0".
        lines.append(f"journal read failed: {error}")
    else:
        lines.append(journal_count_line(count, bad))
        if last is not None:
            lines.append(journal_last_line(last))
    lines.append(fmt_next_cta("/snapshot", "/health", "/status"))
    return CommandResult(text="\n".join(lines))


@command("/snapshot", "deterministic-engine snapshot manifest (N / N_prev)")
def _snapshot(ctx: CommandContext, args: list[str]) -> CommandResult:
    # Engine dir: alongside the journal (data/engine/) when present.
    base = Path(ctx.journal_path).parent / "engine" \
        if ctx.journal_path else Path.cwd() / "data" / "engine"
    manifest_path = base / "manifest.json"
    if not manifest_path.exists():
        return CommandResult(
            text="no deterministic-engine snapshots yet — "
                 "the engine has not written a snapshot manifest. "
                 "Paper journal snapshots are separate (see /db).")
    try:
        # Bounded read: a manifest is a small index (the store
        # retains N + N_prev); a multi-MB one is damage, not a
        # reason to load it whole on a command path.
        if manifest_path.stat().st_size > 5 * 1024 * 1024:
            return CommandResult(
                text="snapshot manifest unreadable: over the "
                     "5MB manifest cap")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        return CommandResult(
            text=f"snapshot manifest unreadable: {_safe_exc(exc)}")
    if not isinstance(manifest, dict) \
            or not isinstance(manifest.get("snapshots"), list):
        return CommandResult(
            text="snapshot manifest unreadable: invalid shape "
                 "(want an object with a snapshots list)")
    snaps = manifest["snapshots"]
    if not snaps:
        return CommandResult(text="snapshot manifest is empty.")
    valid = []
    invalid = 0
    for s in snaps:
        if not isinstance(s, dict):
            invalid += 1
            continue
        watermark = _report_count(s.get("watermark"))
        root = s.get("snapshot_root")
        chain = s.get("chain_n")
        if watermark is None or not isinstance(root, str) \
                or not isinstance(chain, str):
            invalid += 1
            continue
        valid.append((watermark, root, chain))
    if not valid:
        return CommandResult(
            text=f"snapshot manifest has no valid snapshots "
                 f"({invalid} invalid entr"
                 f"{'y' if invalid == 1 else 'ies'})")
    # Newest first, capped: the store retains two; a damaged or
    # foreign manifest listing thousands must not flood the reply.
    valid.sort(key=lambda item: item[0], reverse=True)
    shown = valid[:10]
    lines = [fmt_section("📸", "Snapshots (newest first):"), ""]
    for watermark, root, chain in shown:
        lines.append(
            f"N={fmt_code(watermark)} "
            f"root={fmt_code(_single_line(root, 12) + '…')} "
            f"chain={fmt_code(_single_line(chain, 12) + '…')}")
    omitted = len(valid) - len(shown)
    if omitted or invalid:
        lines.append(
            f"({omitted} older omitted, {invalid} invalid "
            f"entr{'y' if invalid == 1 else 'ies'} skipped)")
    return CommandResult(
        text="\n".join(lines),
        reply_markup=fmt_next_keyboard("/journal", "/health", "/status"))


@command("/reconcile", "reconciliation status: unresolved / open vs closed")
def _reconcile(ctx: CommandContext, args: list[str]) -> CommandResult:
    reconciler = getattr(ctx, "reconciler", None)
    if reconciler is not None:
        unresolved = reconciler.unresolved()
        return CommandResult(
            text="\n".join([
                fmt_section("🔄", "Reconciliation"),
                f"reconciler phase: {fmt_code(reconciler.phase)}",
                f"unresolved: {len(unresolved)}",
                f"reconciliation_complete: "
                f"{reconciler.reconciliation_complete}",
                f"holding queue: {len(reconciler.holding)}"]),
            reply_markup=fmt_next_keyboard("/health", "/journal",
                                            "/status"))
    if ctx.journal is None:
        return CommandResult(text="no journal attached.")
    from goldenswing.execution.reporting import open_positions
    try:
        opens = open_positions(ctx.journal)
    except Exception as exc:
        # Unknown is not zero: a failed read must not pose as
        # "no unclosed positions".
        return CommandResult(
            text="\n".join([
                fmt_section("🔄", "Reconciliation"),
                "no live reconciler attached to this loop.",
                f"journal open positions: unknown — journal read "
                f"failed: {_safe_exc(exc)}"]),
            reply_markup=fmt_next_keyboard("/health", "/journal", "/status"))
    return CommandResult(
        text="\n".join([
            fmt_section("🔄", "Reconciliation"),
            "no live reconciler attached to this loop.",
            f"journal open positions (unclosed): {len(opens)}",
            "Run the deterministic engine for live "
            "UNCONFIRMED/UNKNOWN reconciliation status."]),
        reply_markup=fmt_next_keyboard("/health", "/journal", "/status"))


@command("/health", "feed + journal + open positions health")
def _health(ctx: CommandContext, args: list[str]) -> CommandResult:
    fs = ctx.feed_status if isinstance(ctx.feed_status, dict) else {}
    lines = [fmt_section("❤️", "HEALTH"), "",
             fmt_section("📡", "Feed"),
             fmt_feed_line(fs, ctx.last_bar_time, ctx.last_price)]
    if getattr(ctx, "deterministic", None) is not None:
        lines += ["", fmt_section("🧱", "Deterministic Engine")]
        try:
            det = ctx.deterministic.status()
            if not isinstance(det, dict):
                raise TypeError("deterministic status is not a dict")
            lines.append(
                f"deterministic: {_single_line(det.get('phase'), 64)} "
                f"head={fmt_code(det.get('head'))} "
                f"commit={fmt_code(det.get('commit_index'))} "
                f"unresolved={fmt_code(det.get('unresolved'))}")
            anchor = det.get("anchor")
            if isinstance(anchor, dict) and anchor:
                lines.append(
                    f"journal anchors: "
                    f"{_single_line(anchor.get('verdict'), 64)} "
                    f"({fmt_code(anchor.get('epochs'))} epoch(s), "
                    f"{_single_line(anchor.get('trust'), 64)})")
                for key in ("error", "publish_error"):
                    if anchor.get(key):
                        lines.append(
                            f"anchor problem: "
                            f"{_redact_text(_single_line(anchor[key], 300))}")
        except Exception as exc:  # noqa: BLE001 — unknown, named
            lines.append(f"deterministic: unknown — {_safe_exc(exc)}")
    if ctx.journal is not None:
        # Summary, never the full load: the index answers counts
        # in O(1); read_journal_records here full-scanned the
        # live journal on every /health (the OOM shape).
        count, bad, _last, error = journal_summary(ctx)
        lines += ["", fmt_section("📓", "Journal")]
        if error is not None:
            lines.append(f"journal read failed: {error}")
        else:
            line = f"journal records: {count}"
            if bad:
                line += f" ({bad} unreadable skipped)"
            lines.append(line)
    if ctx.paper is not None:
        lines += ["", fmt_section("📈", "Open Paper Positions")]
        try:
            lines.append(
                f"open paper positions: {len(ctx.paper.positions())}")
        except Exception as exc:  # noqa: BLE001 — unknown, named
            lines.append(f"open paper positions: unknown — "
                         f"{_safe_exc(exc)}")
    lines.append(fmt_next_cta("/status", "/reconcile", "/journal"))
    return CommandResult(text="\n".join(lines))


@command("/harvest", "harvest database + journal + state + results as one ZIP")
def _harvest(ctx: CommandContext, args: list[str]) -> CommandResult:
    if len(args) > 1:
        return CommandResult(
            text="usage: /harvest [all|journal|state|results]")
    scope = (args[0].lower() if args else "all")
    if scope not in HARVEST_SCOPES:
        return CommandResult(
            text="usage: /harvest [all|journal|state|results]\n"
                 "all = journal + state + results (default). "
                 "CSVs / pkl / PNGs excluded by design.")
    if scope != "state" and ctx.journal is None:
        return CommandResult(text="no journal attached.")
    try:
        zip_path, manifest = build_harvest_bundle(ctx, scope)
    except Exception as exc:
        return CommandResult(
            text=f"harvest failed: {_safe_exc(exc)}")
    files = manifest["files"]
    n_trades = "?"
    total_r = ""
    if ctx.journal is not None:
        try:
            from goldenswing.execution.reporting import paper_book_stats
            book = paper_book_stats(ctx.journal).get("book", {}) or {}
            n_trades = book.get("trades", 0)
            # Overflowed/unknown total_r is None: n/a, never a
            # crash formatting None and never printed inf.
            total_r = f", {_num(book.get('total_r'))}R"
        except Exception:
            pass
    caption = (f"📦 harvest {scope} — {n_trades} trades{total_r}, "
               f"{len(files)} files, {manifest['zip_bytes'] // 1024}KB — "
               f"RESULTS.md inside has the full breakdown")
    return CommandResult(document=zip_path, caption=caption)
