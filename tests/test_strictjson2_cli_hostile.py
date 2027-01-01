"""Strict-JSON tail: replay + publish receipt doors.

replay_hot_scalp append-basis check read duplicate keys
last-wins: a row stating row_basis_applies true then
false skipped the basis check, authorising append onto
legacy/mixed-basis JSONL.  replay_checkpoint manifest
and journal last-line parse trusted duplicate keys /
NaN.  publish_journal append-receipt predecessor and
current loads were plain json.loads (dup dir hash /
writes last-wins), and its dup-guarded loaders still
accepted NaN/Infinity constants.  Strict sibling law:
duplicate keys at any level and non-finite constants
are malformed, refused by name.
"""
import ast
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
STUB_ROOTS = ("goldenswing", "numpy", "pandas")


def load(name):
    saved = {k: v for k, v in sys.modules.items()
             if k.split(".")[0] in STUB_ROOTS}
    tree = ast.parse(
        (ROOT / "scripts" / (name + ".py")).read_text())
    for node in ast.walk(tree):
        mods = []
        if isinstance(node, ast.ImportFrom) and node.module:
            mods = [(node.module,
                     [a.name for a in node.names])]
        elif isinstance(node, ast.Import):
            mods = [(a.name, []) for a in node.names]
        for mod, names in mods:
            if mod.split(".")[0] not in STUB_ROOTS:
                continue
            parts = mod.split(".")
            for i in range(1, len(parts) + 1):
                n = ".".join(parts[:i])
                if n not in sys.modules:
                    m = types.ModuleType(n)
                    m.__path__ = []
                    sys.modules[n] = m
            for a in names:
                if not hasattr(sys.modules[mod], a):
                    setattr(sys.modules[mod], a,
                            () if a.isupper() else
                            type(a, (), {}) if a[:1].isupper()
                            else lambda *x, **k: {})
    spec = importlib.util.spec_from_file_location(
        name + "_strict2", ROOT / "scripts" / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    finally:
        for k in [k for k in sys.modules
                  if k.split(".")[0] in STUB_ROOTS]:
            if k in saved:
                sys.modules[k] = saved[k]
            else:
                del sys.modules[k]
    return mod


class StrictJsonTail(unittest.TestCase):
    def test_hot_scalp_append_refuses_dup_and_nan(self):
        mod = load("replay_hot_scalp")
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "rows.jsonl"
            for text in (
                    '{"row_basis_applies":true,'
                    '"row_basis_applies":false}\n',
                    '{"row_basis_applies":false,'
                    '"x":NaN}\n',
                    '{"row_basis_applies":false,'
                    '"row_basis_applies":false}\n'):
                p.write_text(text)
                with self.assertRaises(ValueError, msg=text):
                    mod._refuse_legacy_append(p)
            p.write_text('{"row_basis_applies":false}\n')
            mod._refuse_legacy_append(p)

    def test_checkpoint_refuses_dup_and_nan(self):
        mod = load("replay_checkpoint")
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td)
            journal = td / "journal.jsonl"
            for text in ('{"a":1,"a":2}\n',
                         '{"a":NaN}\n',
                         '{"a":Infinity}\n'):
                journal.write_text(text)
                self.assertFalse(
                    mod._journal_last_line_parses(journal, 1),
                    text)
            journal.write_text('{"a":1}\n')
            self.assertTrue(
                mod._journal_last_line_parses(journal, 1))
            (td / mod.MANIFEST_NAME).write_text(
                '{"format":999,"format":%d,"params":{}}'
                % mod.FORMAT)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertIsNone(mod.read_checkpoint(td, {}))
            self.assertIn("manifest unreadable",
                          out.getvalue())

    def test_publish_receipt_refuses_dup_and_nan(self):
        mod = load("publish_journal")
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td)
            directory = td / "a" / "pub"
            directory.mkdir(parents=True)
            (td / "b").mkdir()
            log = td / "b" / "append.log"
            log.write_text("")
            receipt = td / "b" / "receipt.json"
            state = {"dir_id": "dir-1", "seq": 0,
                     "head": mod._genesis_head("dir-1")}
            good = {
                "schema": mod._RECEIPT_SCHEMA,
                "dir_id_hash": mod._append_dir_hash("dir-1"),
                "dir_loc_hash":
                    mod._append_dir_loc_hash(directory),
                "writes": 3,
                "auth": "unauthenticated_no_key",
            }
            dup = ('{"dir_id_hash":"foreign",'
                   '"dir_id_hash":%s,'
                   '"dir_loc_hash":%s,"writes":3,'
                   '"auth":"unauthenticated_no_key"}'
                   % (json.dumps(good["dir_id_hash"]),
                      json.dumps(good["dir_loc_hash"])))
            nan = json.dumps(good).replace(
                '"writes": 3', '"writes": NaN')
            env = mod._APPEND_RECEIPT_ENV
            old = os.environ.get(env)
            os.environ[env] = str(receipt)
            try:
                for text in (dup, nan):
                    receipt.write_text(text)
                    with self.assertRaises(
                            mod.PublishRefused, msg=text):
                        mod._write_append_receipt(
                            directory, dict(state), None, log)
                receipt.write_text(json.dumps(good))
                mod._write_append_receipt(
                    directory, dict(state), None, log)
                written = json.loads(receipt.read_text())
                self.assertEqual(written["writes"], 4)
            finally:
                if old is None:
                    os.environ.pop(env, None)
                else:
                    os.environ[env] = old


if __name__ == "__main__":
    unittest.main()
