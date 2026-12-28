"""Sidecar anchor-record authentication: sealed pre/post
(MAC bound to artifact), downgrade/legacy alarms, context
trace companion, reader lock atomicity."""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import publish_journal as journal  # noqa: E402
from test_journal_surfacing import (  # noqa: E402
    _bundle, _ctx_doc, _ctx_ns, _extract, _gate_ns,
    _verdict)

KEY = b"k" * 40
BIND = journal.anchor_bind("artifact", "a.json", "0" * 64)
REC = {"anchor_mode": "in_dir_anchored+external_anchored",
       "alarms": [], "blocked": None}


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in ("GS_PUBLISH_JOURNAL_KEY",
                 "GS_TERMINAL_IDENTITY_KEY",
                 "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED",
                 "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND",
                 "GS_PUBLISH_JOURNAL_ALLOW_STALE",
                 "GS_PUBLISH_JOURNAL_ALLOW_ROLLBACK",
                 "GS_PUBLISH_JOURNAL_ANCHOR_PATH"):
        monkeypatch.delenv(name, raising=False)


def test_seal_verify_keyed_clean():
    sealed = journal.seal_anchor_record(
        dict(REC), "gate-pre", BIND, key=KEY)
    assert sealed["anchor_auth"]["auth"] == "hmac-sha256"
    assert journal.verify_anchor_record(
        sealed, "gate-pre", BIND, key=KEY) == []


def test_forged_plausible_mode_refuses():
    sealed = journal.seal_anchor_record(
        {**REC, "anchor_mode":
         "x_migration_unverified",
         "alarms": ["migration_unverified"]},
        "gate-pre", BIND, key=KEY)
    sealed["anchor_mode"] = REC["anchor_mode"]
    sealed["alarms"] = []
    with pytest.raises(journal.PublishRefused,
                       match="MAC mismatch"):
        journal.verify_anchor_record(
            sealed, "gate-pre", BIND, key=KEY)


def test_transplant_kind_and_bind_refuse():
    sealed = journal.seal_anchor_record(
        dict(REC), "gate-pre", BIND, key=KEY)
    other = journal.anchor_bind("artifact", "b.json",
                                "0" * 64)
    for kind, bind in (("gate-post", BIND),
                       ("gate-pre", other)):
        with pytest.raises(journal.PublishRefused):
            journal.verify_anchor_record(
                sealed, kind, bind, key=KEY)


def test_unauthenticated_named_never_clean():
    sealed = journal.seal_anchor_record(
        dict(REC), "gate-pre", BIND)
    assert sealed["anchor_auth"] == {
        "auth": "unauthenticated_no_key"}
    assert journal.verify_anchor_record(
        sealed, "gate-pre", BIND) == [
            "anchor_unauthenticated_no_key"]


def test_downgrade_refuses_when_key_available():
    sealed = journal.seal_anchor_record(
        dict(REC), "gate-pre", BIND)
    with pytest.raises(journal.PublishRefused,
                       match="downgrade"):
        journal.verify_anchor_record(
            sealed, "gate-pre", BIND, key=KEY)
    with pytest.raises(journal.PublishRefused,
                       match="downgrade"):
        journal.verify_anchor_record(
            dict(REC), "gate-pre", BIND, key=KEY)


def test_legacy_alarms_without_key():
    assert journal.verify_anchor_record(
        dict(REC), "gate-pre", BIND) == [
            "anchor_auth_missing"]


def test_authenticated_without_key_refuses():
    sealed = journal.seal_anchor_record(
        dict(REC), "gate-pre", BIND, key=KEY)
    with pytest.raises(journal.PublishRefused,
                       match="no key"):
        journal.verify_anchor_record(
            sealed, "gate-pre", BIND)


def test_wrong_key_and_junk_auth_refuse():
    sealed = journal.seal_anchor_record(
        dict(REC), "gate-pre", BIND, key=KEY)
    with pytest.raises(journal.PublishRefused):
        journal.verify_anchor_record(
            sealed, "gate-pre", BIND, key=b"z" * 40)
    for junk in ("hmac", {"auth": "hmac-sha256"},
                 {"auth": "none"}, {"auth": "hmac-sha256",
                                     "key_id": "x",
                                     "mac": "zz"}):
        bad = {**REC, "anchor_auth": junk}
        with pytest.raises(journal.PublishRefused):
            journal.verify_anchor_record(
                bad, "gate-pre", BIND, key=KEY)


def test_seal_junk_and_reseal_refuse():
    with pytest.raises(journal.PublishRefused):
        journal.seal_anchor_record(
            dict(REC), "gate-pre", "nothex", key=KEY)
    sealed = journal.seal_anchor_record(
        dict(REC), "gate-pre", BIND, key=KEY)
    with pytest.raises(journal.PublishRefused):
        journal.seal_anchor_record(
            sealed, "gate-pre", BIND, key=KEY)


def test_gate_keyed_forgery_refuses(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, _verdict())
    doc = json.loads(sidecar.read_text())
    assert doc["publish_anchor_pre"]["anchor_auth"][
        "auth"] == "hmac-sha256"
    assert ns["validate_gate_basis_sidecar"](out)
    # Forge clean pre (alarms recompute, MAC does not).
    doc["publish_anchor_pre"]["anchor_mode"] = (
        "in_dir_anchored+external_anchored")
    doc["publish_anchor_pre"]["alarms"] = []
    sidecar.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="auth refused"):
        ns["validate_gate_basis_sidecar"](out)


def test_gate_unkeyed_alarms_auth(tmp_path, capsys):
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    ns["_write_verdict_with_basis"](out, _verdict())
    capsys.readouterr()
    assert ns["validate_gate_basis_sidecar"](out)
    assert "anchor_unauthenticated_no_key" in \
        capsys.readouterr().err


def test_context_trace_roundtrip_and_tamper(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _src, dims = _ctx_ns()
    path = tmp_path / "context_maps.json"
    ns["publish_context_maps"](path, _ctx_doc(dims))
    trace = tmp_path / "context_maps.json.anchor.json"
    assert trace.is_file()
    doc = json.loads(trace.read_text())
    assert doc["publish_anchor_post"]["anchor_auth"][
        "auth"] == "hmac-sha256"
    assert ns["load_context_maps"](path)
    doc["publish_anchor_pre"]["anchor_mode"] = (
        "in_dir_anchored+external_anchored")
    doc["publish_anchor_pre"]["alarms"] = []
    trace.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="auth refused"):
        ns["load_context_maps"](path)


def test_context_trace_missing_legacy_alarms(
        tmp_path, capsys):
    ns, _src, dims = _ctx_ns()
    path = tmp_path / "context_maps.json"
    ns["publish_context_maps"](path, _ctx_doc(dims))
    (tmp_path / "context_maps.json.anchor.json").unlink()
    capsys.readouterr()
    assert ns["load_context_maps"](path)
    assert "anchor_trace_missing_legacy" in \
        capsys.readouterr().err


def test_context_trace_map_swap_refuses(tmp_path):
    ns, _src, dims = _ctx_ns()
    path = tmp_path / "context_maps.json"
    ns["publish_context_maps"](path, _ctx_doc(dims))
    other = tmp_path / "other.json"
    ns["publish_context_maps"](other, _ctx_doc(dims))
    # Transplant trace onto a different map name.
    (tmp_path / "other.json.anchor.json").write_bytes(
        (tmp_path / "context_maps.json.anchor.json")
        .read_bytes())
    with pytest.raises(ValueError, match="trace"):
        ns["load_context_maps"](other)


def test_vertical_keyed_forgery_refuses(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _ = _extract("vertical_slice.py", {
        "_stamp_bundle", "_validate_stamped_bundle"})
    _bundle(tmp_path)
    assert ns["_stamp_bundle"](tmp_path) is None
    assert ns["_validate_stamped_bundle"](tmp_path) is None
    sidecar = json.loads(
        (tmp_path / "row_basis.json").read_text())
    sidecar["publish_anchor_post"]["publish_anchor_mode"] \
        = "in_dir_anchored+external_anchored"
    # alarms kept superset: only the MAC can catch this
    (tmp_path / "row_basis.json").write_text(
        json.dumps(sidecar))
    refusal = ns["_validate_stamped_bundle"](tmp_path)
    assert refusal and "auth refused" in refusal


def test_reader_lock_excludes_publisher(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        assert held
        with pytest.raises(journal.PublishRefused,
                           match="lock held"):
            journal.publish_files(d, [("a.json", b"v2")])
    # Released: publish works again.
    journal.publish_files(d, [("a.json", b"v2")])
    assert (d / "a.json").read_bytes() == b"v2"


def test_reader_lock_creates_nothing(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    with journal.reader_lock(d):
        pass
    # Only the legacy lock file (publisher price).
    assert [p.name for p in d.iterdir()] == [
        ".publish-journal.lock"]
    with journal.reader_lock(tmp_path / "missing") as held:
        assert held is False


def test_surface_auth_alarms_enospc():
    class Full:
        def write(self, _s):
            raise OSError("ENOSPC")

        def flush(self):
            raise OSError("ENOSPC")
    assert journal.surface_auth_alarms(
        ["anchor_auth_missing"], stream=Full()) == [
            "anchor_auth_missing"]
    assert os.environ.get("GS_PUBLISH_JOURNAL_KEY") is None


def test_reader_lock_legacy_only_creation(tmp_path):
    d = tmp_path / "pub2"
    d.mkdir()
    with journal.reader_lock(d) as held:
        assert held
    assert [p.name for p in d.iterdir()] == [
        ".publish-journal.lock"]


def test_gate_deletion_keyed_refuses(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, _verdict())
    doc = json.loads(sidecar.read_text())
    del doc["publish_anchor_pre"]
    del doc["publish_anchor_post"]
    sidecar.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="deletion"):
        ns["validate_gate_basis_sidecar"](out)


def test_gate_transplant_dir_refuses(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _ = _gate_ns()
    a = tmp_path / "a"
    a.mkdir()
    out = a / "verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, _verdict())
    ns["_write_verdict_with_basis"](out, _verdict())
    assert ns["validate_gate_basis_sidecar"](out)
    b = tmp_path / "b"
    b.mkdir()
    (b / "verdict.json").write_bytes(out.read_bytes())
    (b / sidecar.name).write_bytes(sidecar.read_bytes())
    with pytest.raises(ValueError, match="auth refused"):
        ns["validate_gate_basis_sidecar"](
            b / "verdict.json")


def test_context_trace_deletion_keyed_refuses(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _src, dims = _ctx_ns()
    path = tmp_path / "context_maps.json"
    ns["publish_context_maps"](path, _ctx_doc(dims))
    (tmp_path / "context_maps.json.anchor.json").unlink()
    with pytest.raises(ValueError, match="deletion"):
        ns["load_context_maps"](path)


def test_junk_alarm_elements_refuse(tmp_path):
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, _verdict())
    doc = json.loads(sidecar.read_text())
    doc["publish_anchor_post"]["alarms"] = [["x"]]
    sidecar.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="junk"):
        ns["validate_gate_basis_sidecar"](out)
