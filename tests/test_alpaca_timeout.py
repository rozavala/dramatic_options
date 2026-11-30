"""#554 — every Alpaca REST request carries a (connect, read) timeout; the L1's opening equity read retries once.

alpaca-py 0.43.4 sends ``self._session.request(...)`` with no ``timeout``, so one stalled read hung DEV's L1 for
17 min on 2026-11-30 (``read timeout=None``). No real network here: a fake transport stands in for the socket. It
fails the test if a request arrives with no timeout (on a real socket that request would hang), and otherwise
raises ``ReadTimeout`` the way urllib3 does when the read deadline passes.
"""
from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pytest
import requests
from requests.adapters import HTTPAdapter

import data.alpaca_client as ac
import orchestrator
from broker import AlpacaLiveBroker, AlpacaPaperBroker

ROOT = Path(__file__).resolve().parents[1]
URL = "https://paper-api.alpaca.markets"
DEFAULT = (ac.DEFAULT_CONNECT_TIMEOUT_S, ac.DEFAULT_READ_TIMEOUT_S)


class _Seen(list):
    def __init__(self):
        super().__init__()
        self.methods = []


@pytest.fixture
def stalled_transport(monkeypatch):
    """Every HTTP send reaches this instead of a socket. Returns the list of timeouts it was sent with
    (``.methods``: the HTTP method of each)."""
    seen = _Seen()

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):  # noqa: ANN001
        seen.append(timeout)
        seen.methods.append(request.method)
        if timeout is None:
            pytest.fail(f"{request.method} {request.url} sent with no timeout: a stalled read would hang (#554)")
        raise requests.exceptions.ReadTimeout(f"Read timed out. (read timeout={timeout[1]})", request=request)

    monkeypatch.setattr(HTTPAdapter, "send", send)
    return seen


def _adapter_timeout(rest_client):
    adapter = rest_client._session.get_adapter(URL)
    assert adapter.max_retries.total == 0          # the transport never re-sends (a submit may have landed)
    return getattr(adapter, "default_timeout", None)


# ── the helper ──────────────────────────────────────────────────────────────────────────────────────────────

def test_every_inner_client_of_the_wrapper_is_bounded():
    c = ac.AlpacaClient("k", "s", paper=True)
    for inner in (c._trading, c._data, c._news, c._options):
        assert _adapter_timeout(inner) == DEFAULT, type(inner).__name__


def test_both_brokers_are_bounded_with_the_config_timeout():
    cfg = {"safety": {}, "alpaca_http": {"connect_timeout_s": 4, "read_timeout_s": 45}}
    paper = orchestrator._select_broker(cfg, is_live=False, api_key="k", secret_key="s", dry_run=True, equity=1.0)
    live = orchestrator._select_broker(cfg, is_live=True, api_key="k", secret_key="s", dry_run=True, equity=1.0)
    assert isinstance(paper, AlpacaPaperBroker) and isinstance(live, AlpacaLiveBroker)
    assert _adapter_timeout(paper._trading) == _adapter_timeout(live._trading) == (4.0, 45.0)


def test_a_stalled_read_raises_instead_of_hanging(stalled_transport):
    c = ac.AlpacaClient("k", "s", paper=True)
    with pytest.raises(requests.exceptions.ReadTimeout):
        c.get_equity()
    assert stalled_transport == [DEFAULT]          # sent once, bounded; alpaca-py does not retry a timeout


def test_a_timed_out_submit_is_never_resent(stalled_transport, monkeypatch):
    import notify

    monkeypatch.setattr(notify, "send", lambda *a, **k: None)
    b = AlpacaPaperBroker("k", "s", dry_run=False, equity=100_000.0)
    coid = "do-open-AG270716P00009000-2026-11-30"
    fill = b.submit_paper(contract_symbol="AG270716P00009000", qty=1, side="buy", limit_price=0.9,
                          client_order_id=coid)
    # the lookup by client_order_id stalls too → OUTCOME UNKNOWN, journalled pending under the coid (#554 review)
    assert fill.unknown and fill.pending and fill.order_id == coid and "timed out" in fill.note.lower()
    assert stalled_transport == [DEFAULT, DEFAULT] and stalled_transport.methods == ["POST", "GET"]   # one POST


def test_the_mleg_submit_twin(stalled_transport, monkeypatch):
    import notify

    monkeypatch.setattr(notify, "send", lambda *a, **k: None)
    b = AlpacaPaperBroker("k", "s", dry_run=False, equity=100_000.0)
    fill = b.submit_spread(long_symbol="UUUU270716C00030000", short_symbol="UUUU270716C00050000", qty=1,
                           action="open", limit_price=1.0, client_order_id="do-open-UUUU270716C00030000-2026-11-30")
    assert fill.unknown and fill.pending and "timed out" in fill.note.lower()
    assert stalled_transport == [DEFAULT, DEFAULT] and stalled_transport.methods == ["POST", "GET"]


def test_a_timed_out_cancel_leaves_the_outcome_unknown(stalled_transport):
    b = AlpacaPaperBroker("k", "s", dry_run=False, equity=100_000.0)
    oid = "11111111-1111-1111-1111-111111111111"   # a real venue id: "o1" fails alpaca-py's UUID check unsent
    b.cancel_order(oid)                            # swallowed + logged, as before
    assert b.order_status(oid) is None             # unknown → reconcile leaves the row pending
    assert stalled_transport == [DEFAULT, DEFAULT] and stalled_transport.methods == ["DELETE", "GET"]


def test_config_timeout_and_validation():
    assert ac.alpaca_timeout({}) == DEFAULT
    assert ac.alpaca_timeout({"alpaca_http": {"read_timeout_s": 60}}) == (DEFAULT[0], 60.0)
    shipped = json.loads((ROOT / "config.json").read_text())
    assert ac.alpaca_timeout(shipped) == (10.0, 30.0)
    assert ac.alpaca_timeout({"alpaca_http": {"_comment": "x", "connect_timeout_s": 5}}) == (5.0, DEFAULT[1])
    for bad in (0, -1, float("nan"), float("inf"), 121, True, "30", None, [30]):
        with pytest.raises(ValueError):
            ac.alpaca_timeout({"alpaca_http": {"read_timeout_s": bad}})
    for block in ({"read_timeout": 30}, {"read_timeout_s": 30, "retries": 2}, [10, 30], "30"):
        with pytest.raises(ValueError):                 # a misspelt or unknown key is refused, never ignored
            ac.alpaca_timeout({"alpaca_http": block})


def test_a_bad_alpaca_http_block_stops_the_unit_before_anything_runs(monkeypatch):
    monkeypatch.setattr(orchestrator, "kill_switch_active", lambda: False)
    monkeypatch.setattr(orchestrator, "load_config", lambda: {"alpaca_http": {"read_timeout_s": 0}})
    monkeypatch.setattr(orchestrator, "get_db", lambda c: pytest.fail("must stop before the DB is opened"))
    with pytest.raises(ValueError):
        orchestrator.run_once()


def test_the_kill_cancel_still_runs_on_a_bad_alpaca_http_block_and_pages(convexity_db, monkeypatch,
                                                                           stalled_transport):
    import notify
    import state

    path = convexity_db.execute("PRAGMA database_list").fetchone()[2]
    pages = []
    monkeypatch.setattr(notify, "send", lambda *a, **k: pages.append((a[0], k)))
    monkeypatch.setattr(orchestrator, "kill_switch_active", lambda: True)
    monkeypatch.setattr(orchestrator, "load_config",
                        lambda: {"safety": {"dry_run": False}, "alpaca_http": {"read_timeout_s": 0}})
    monkeypatch.setattr(orchestrator, "get_db", lambda cfg: state.connect(path))
    monkeypatch.setattr(orchestrator, "require_alpaca_credentials", lambda cfg: ("k", "s"))
    state.record_convexity_position(
        convexity_db, run_id=None, opened_at="2026-10-30T19:48:00+00:00", theme="t", symbol="AG", direction="bullish",
        structure_kind="C", contract_symbol="AG270617C00020000", expiry="2027-06-17", strike=20.0, dte=230,
        moneyness=0.2, contracts=3, entry_premium_per_contract=148.0, total_premium=444.0, status="pending",
        order_id="11111111-1111-1111-1111-111111111111", rationale={})
    assert orchestrator.run_once() == 0                 # the KILL halt holds
    assert stalled_transport.methods[:1] == ["DELETE"] and stalled_transport[0] == DEFAULT   # the cancel was sent
    assert ("KILL: invalid alpaca_http config", {"priority": 1}) in pages


def test_a_real_client_without_a_session_is_refused():
    from alpaca.trading.client import TradingClient

    tc = TradingClient("k", "s", paper=True)
    tc._session = None                              # alpaca-py internals moved: never hand back an unbounded client
    with pytest.raises(TypeError):
        ac.with_request_timeout(tc)


def test_a_test_double_passes_through_unchanged():
    fake = object()
    assert ac.with_request_timeout(fake) is fake


# ── every construction site goes through the helper ─────────────────────────────────────────────────────────

def _alpaca_rest_client_names() -> set[str]:
    import alpaca.data.historical  # noqa: F401 — registers the data clients
    import alpaca.data.historical.news  # noqa: F401
    import alpaca.data.historical.option  # noqa: F401
    import alpaca.trading.client  # noqa: F401
    from alpaca.common.rest import RESTClient

    names, todo = set(), [RESTClient]
    while todo:
        for sub in todo.pop().__subclasses__():
            names.add(sub.__name__)
            todo.append(sub)
    return names


def _callee(call: ast.Call) -> str | None:
    f = call.func
    return f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)


def _tracked_py_files() -> list[str]:
    """The repo's tracked Python files (``git ls-files``), so nested worktrees, venvs and scratch copies never
    count. Fails, never skips, if git can't list them."""
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "*.py"], capture_output=True, text=True, check=True)
    return [p for p in out.stdout.splitlines() if p and not p.startswith("tests/")]


def scan_unbounded_constructions(sources: dict[str, str], names: set[str]) -> tuple[list[str], int]:
    """(raw sites, wrapped count) over ``{path: source}``. A construction is any call of an alpaca REST client
    class, by its own name or an alias it was imported as (``from … import TradingClient as TC``); it is bounded
    only as the first argument of ``with_request_timeout(...)`` (or an alias of it)."""
    raw, wrapped = [], 0
    for rel, src in sources.items():
        tree = ast.parse(src, filename=rel)
        local, helpers = set(names), {"with_request_timeout"}
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                for a in n.names:
                    if a.asname and a.name in names:
                        local.add(a.asname)
                    if a.asname and a.name == "with_request_timeout":
                        helpers.add(a.asname)
        bounded = {id(n.args[0]) for n in ast.walk(tree)
                   if isinstance(n, ast.Call) and _callee(n) in helpers and n.args}
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and _callee(n) in local:
                if id(n) in bounded:
                    wrapped += 1
                else:
                    raw.append(f"{rel}:{n.lineno} {_callee(n)}(")
    return raw, wrapped


def test_every_alpaca_rest_client_construction_is_bounded():
    """A new ``TradingClient(`` / ``*HistoricalDataClient(`` / ``NewsClient(`` in any tracked file outside tests must
    be the first argument of ``with_request_timeout(...)``. (``AlpacaClient`` and the brokers apply it themselves.)"""
    names = _alpaca_rest_client_names()
    assert {"TradingClient", "StockHistoricalDataClient", "OptionHistoricalDataClient", "NewsClient"} <= names
    files = _tracked_py_files()
    assert "broker.py" in files and "data/alpaca_client.py" in files
    raw, wrapped = scan_unbounded_constructions({p: (ROOT / p).read_text() for p in files}, names)
    assert not raw, "Alpaca client built without with_request_timeout (#554): " + ", ".join(raw)
    assert wrapped >= 8      # the scan sees the known sites (wrapper ×4, broker, 3 scripts) — never vacuous


def test_the_guard_sees_an_aliased_import():
    names = _alpaca_rest_client_names()
    src = ("from alpaca.trading.client import TradingClient as TC\n"
           "from data.alpaca_client import with_request_timeout as bound\n"
           "a = TC('k', 's')\n"
           "b = bound(TC('k', 's'))\n")
    raw, wrapped = scan_unbounded_constructions({"x.py": src}, names)
    assert raw == ["x.py:3 TC("] and wrapped == 1


# ── the L1's opening equity read ────────────────────────────────────────────────────────────────────────────

class _Stop(Exception):
    pass


@pytest.fixture
def l1(tmp_path, monkeypatch):
    path = tmp_path / "l1.db"                       # run_once migrates it from empty
    cfg = json.loads((ROOT / "config.json").read_text())
    cfg["safety"] = {"dry_run": True, "paper": True}
    cfg["alpaca"] = {"paper": True}
    monkeypatch.setattr(orchestrator, "kill_switch_active", lambda: False)
    monkeypatch.setattr(orchestrator, "load_config", lambda: cfg)
    monkeypatch.setattr(orchestrator, "get_db", lambda c: orchestrator.state.connect(path))
    monkeypatch.setattr(orchestrator, "require_alpaca_credentials", lambda c: ("k", "s"))
    reached = {}

    def select_broker(config, **kw):
        reached.update(kw)
        raise _Stop                                 # the equity read is all under test; stop the cycle here

    monkeypatch.setattr(orchestrator, "_select_broker", select_broker)

    def install(outcomes):
        calls = []

        class FakeClient:
            def __init__(self, *a, **k):
                pass

            def get_equity(self):
                calls.append(1)
                o = outcomes[len(calls) - 1]
                if isinstance(o, BaseException):
                    raise o
                return o

        monkeypatch.setattr(ac, "AlpacaClient", FakeClient)
        return calls

    return install, reached, path


def test_l1_equity_read_retries_once_after_a_timeout(l1):
    install, reached, _ = l1
    calls = install([requests.exceptions.ReadTimeout("Read timed out."), 98765.0])
    with pytest.raises(_Stop):
        orchestrator.run_once()
    assert len(calls) == 2 and reached["equity"] == 98765.0


def test_l1_equity_read_fails_closed_after_two_transport_failures(l1):
    install, reached, path = l1
    calls = install([requests.exceptions.ReadTimeout("Read timed out."),
                     requests.exceptions.ConnectionError("Connection aborted.")])
    assert orchestrator.run_once() == 1             # the same exit as before #554
    assert len(calls) == 2 and not reached
    assert orchestrator.state.connect(path).execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_l1_equity_read_does_not_retry_a_non_transport_error(l1):
    install, reached, _ = l1
    calls = install([RuntimeError("forbidden"), 1.0])
    assert orchestrator.run_once() == 1
    assert len(calls) == 1 and not reached


def test_order_capable_constructions_take_the_config_timeout():
    """Every Alpaca broker build, and the smoke/drill market clients, pass ``timeout=`` from config (an operator
    edit of ``alpaca_http`` must reach every path that can place an order)."""
    missing = []
    for rel in _tracked_py_files():
        tree = ast.parse((ROOT / rel).read_text(), filename=rel)
        watched = {"AlpacaPaperBroker", "AlpacaLiveBroker"} | (
            {"AlpacaClient"} if rel in ("scripts/smoke_order_roundtrip.py", "scripts/drill_exit_paths.py") else set())
        missing += [f"{rel}:{n.lineno} {_callee(n)}(" for n in ast.walk(tree)
                    if isinstance(n, ast.Call) and _callee(n) in watched
                    and not any(k.arg == "timeout" for k in n.keywords)]
    assert not missing, "built without the config timeout: " + ", ".join(missing)
