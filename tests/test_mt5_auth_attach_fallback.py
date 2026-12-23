"""Auth -6 must fall back to the terminal's logged-in session.

Live 2026-12-22: creds off, terminal logged in to
Exness-MT5Trial10 with live XAUUSDm quotes, engine FAILED on
-6 instead of attaching.  Attach-first when the terminal is
already on the configured login+server; credential login
next; on rejection, attach fallback with plain warning if
the account differs; only fail when attach also fails.
"""
from types import SimpleNamespace

from goldenswing.feed import mt5 as mt5mod
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from mt5_fakes import BlockingFakeMT5

SECRET = "attach-secret-789"


class AuthFakeMT5(BlockingFakeMT5):
    def __init__(self, *, acct_login=999999,
                 acct_server="Exness-MT5Trial10",
                 auth_reject=True, attach_fail=False,
                 path_accounts=None, **kw):
        super().__init__(symbols=["XAUUSDm"], digits=3,
                         point=0.001, base_price=4000.0, **kw)
        self.acct_login = acct_login
        self.acct_server = acct_server
        self.auth_reject = auth_reject
        self.attach_fail = attach_fail
        self.path_accounts = path_accounts or {}
        self.init_kwargs = []
        self._cur_path = None

    def initialize(self, **kw):
        self.initialize_calls += 1
        self.init_kwargs.append(dict(kw))
        self._cur_path = kw.get("path")
        if "login" in kw and self.auth_reject:
            self._last_error = (-6, "Terminal Authorization failed")
            return False
        if "login" not in kw and self.attach_fail:
            self._last_error = (-6, "Terminal Authorization failed")
            return False
        return True

    def _acct(self):
        return self.path_accounts.get(
            self._cur_path, (self.acct_login, self.acct_server))

    def account_info(self):
        login, server = self._acct()
        info = super().account_info()
        info.login = login
        info.server = server
        return info

    def terminal_info(self):
        _login, server = self._acct()
        return SimpleNamespace(connected=True, build=3815,
                               server=server)


def _cfg(**kw):
    base = dict(symbol="XAUUSD", symbol_explicit=False,
                server="Exness-MT5Trial10", login=123456,
                password=SECRET, max_connect_attempts=5)
    base.update(kw)
    return MT5FeedConfig(**base)


def test_creds_rejected_attaches_to_logged_in_terminal():
    fake = AuthFakeMT5(acct_login=999999)
    ok, msg = MT5Feed(_cfg(), mt5_module=fake).connect()
    assert ok, msg
    assert "attached to the terminal's logged-in account" in msg
    assert "WARNING differs" in msg and "999999" in msg
    assert SECRET not in msg
    # probe (no login) -> credential login (-6) -> fallback
    assert ["login" in kw for kw in fake.init_kwargs] == \
        [False, True, False]


def test_attach_first_same_login_server_skips_credentials():
    fake = AuthFakeMT5(acct_login=123456)
    ok, msg = MT5Feed(_cfg(), mt5_module=fake).connect()
    assert ok, msg
    assert fake.initialize_calls == 1
    assert "login" not in fake.init_kwargs[0]
    assert "credential login skipped" in msg
    assert SECRET not in msg


def test_both_fail_named_with_resolved_diag_symbol():
    fake = AuthFakeMT5(attach_fail=True)
    ok, msg = MT5Feed(_cfg(), mt5_module=fake).connect()
    assert not ok
    assert "authorization failed" in msg
    assert "attach fallback also failed" in msg
    assert "XAUUSDm" in msg
    assert "symbol_info(XAUUSD)=" not in msg
    assert SECRET not in msg


def test_server_mismatch_warns_plainly():
    fake = AuthFakeMT5(acct_login=999999,
                       acct_server="OtherBroker-Live")
    ok, msg = MT5Feed(_cfg(), mt5_module=fake).connect()
    assert ok, msg
    assert "WARNING differs" in msg
    assert "OtherBroker-Live" in msg


def test_multiple_terminals_walked_to_matching_instance(
        monkeypatch):
    paths = ["/tmp/a/terminal64.exe", "/tmp/b/terminal64.exe"]
    monkeypatch.setattr(mt5mod, "_terminal_candidates",
                        lambda: list(paths))
    fake = AuthFakeMT5(path_accounts={
        None: (111111, "OtherBroker-Live"),
        paths[0]: (222222, "OtherBroker-Live"),
        paths[1]: (123456, "Exness-MT5Trial10"),
    })
    ok, msg = MT5Feed(_cfg(), mt5_module=fake).connect()
    assert ok, msg
    assert [kw.get("path") for kw in fake.init_kwargs] == \
        [None, paths[0], paths[1]]
    assert all("login" not in kw for kw in fake.init_kwargs)
