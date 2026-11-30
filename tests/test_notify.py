"""notify.send: no-op without keys, posts with keys, NEVER raises. CLI smoke (hermetic)."""

import pytest

import notify


def test_send_noop_without_keys(monkeypatch):
    monkeypatch.delenv("PUSHOVER_API_TOKEN", raising=False)
    monkeypatch.delenv("PUSHOVER_USER_KEY", raising=False)
    # No network call should be attempted at all → False, no exception.
    assert notify.send("title", "msg") is False


def test_send_posts_with_keys(monkeypatch):
    monkeypatch.setenv("PUSHOVER_API_TOKEN", "tok")
    monkeypatch.setenv("PUSHOVER_USER_KEY", "usr")
    captured = {}

    class _Resp:
        status_code = 200
        text = "ok"

    def _fake_post(url, data=None, timeout=None):
        captured["url"] = url
        captured["data"] = data
        return _Resp()

    import requests

    monkeypatch.setattr(requests, "post", _fake_post)
    assert notify.send("Kill rule", "halted", priority=1) is True
    assert captured["url"] == notify.PUSHOVER_URL
    assert captured["data"]["token"] == "tok"
    assert captured["data"]["user"] == "usr"
    assert captured["data"]["priority"] == 1
    assert "Kill rule" in captured["data"]["title"]


def test_send_never_raises_on_transport_error(monkeypatch):
    monkeypatch.setenv("PUSHOVER_API_TOKEN", "tok")
    monkeypatch.setenv("PUSHOVER_USER_KEY", "usr")
    import requests

    def _boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(requests, "post", _boom)
    # The whole point: a paging failure must never propagate into a trade cycle.
    assert notify.send("t", "m") is False


def test_send_non_2xx_returns_false(monkeypatch):
    monkeypatch.setenv("PUSHOVER_API_TOKEN", "tok")
    monkeypatch.setenv("PUSHOVER_USER_KEY", "usr")

    class _Resp:
        status_code = 500
        text = "err"

    import requests

    monkeypatch.setattr(requests, "post", lambda *a, **k: _Resp())
    assert notify.send("t", "m") is False


def test_cli_systemd_failure_smoke(monkeypatch):
    """`notify.py --systemd-failure UNIT` exits 0 and never raises, even with no keys/journal."""
    # Hermetic: don't load the developer's real .env (which carries PUSHOVER_* here).
    monkeypatch.setattr(notify, "_load_env", lambda: None)
    monkeypatch.delenv("PUSHOVER_API_TOKEN", raising=False)
    monkeypatch.delenv("PUSHOVER_USER_KEY", raising=False)
    assert notify.main(["--systemd-failure", "dramatic-options-l1.service"]) == 0


def test_cli_requires_a_title(monkeypatch):
    monkeypatch.setattr(notify, "_load_env", lambda: None)
    with pytest.raises(SystemExit):
        notify.main([])


def test_a_sent_page_logs_its_title_and_never_the_body_or_keys(monkeypatch, caplog):
    # #430: a successful push left no journal line, so a debounced page (LHX coverage-feasibility, 11-05)
    # could not be confirmed from journald.
    monkeypatch.setenv("PUSHOVER_API_TOKEN", "tok-secret")
    monkeypatch.setenv("PUSHOVER_USER_KEY", "usr-secret")

    class _Resp:
        status_code = 200
        text = "ok"

    import requests

    monkeypatch.setattr(requests, "post", lambda *a, **k: _Resp())
    with caplog.at_level("INFO", logger="notify"):
        assert notify.send("OPRA dual-read: coverage-feasibility", "LHX: body text", priority=0) is True
    lines = [r.getMessage() for r in caplog.records if r.name == "notify"]
    assert lines == ["notify: sent 'OPRA dual-read: coverage-feasibility'"]
    assert not any(s in m for m in lines for s in ("LHX: body text", "tok-secret", "usr-secret"))


def test_the_onfailure_cli_logs_the_sent_line_too():
    # #432 review: `python notify.py --systemd-failure <unit>` (the OnFailure unit) runs without the orchestrator's
    # root handler, so the INFO "sent" line was dropped by logging.lastResort. Run it as its own process.
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(notify.__file__).resolve().parent
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]); import requests, notify\n"
        "class R: status_code = 200; text = 'ok'\n"
        "requests.post = lambda *a, **k: R()\n"
        "notify._load_env = lambda: None\n"
        "notify._journal_tail = lambda unit, lines=20: ''\n"
        "sys.exit(notify.main(['--systemd-failure', 'x.service']))\n"
    )
    env = {**os.environ, "PUSHOVER_API_TOKEN": "tok-secret", "PUSHOVER_USER_KEY": "usr-secret"}
    out = subprocess.run([sys.executable, "-I", "-c", script, str(root)], capture_output=True, text=True,
                         env=env, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "INFO notify: notify: sent 'UNIT FAILED: x.service'" in out.stderr
    assert "tok-secret" not in out.stderr and "usr-secret" not in out.stderr


def _capture_title(monkeypatch):
    monkeypatch.setenv("PUSHOVER_API_TOKEN", "tok")
    monkeypatch.setenv("PUSHOVER_USER_KEY", "usr")
    captured = {}

    class _Resp:
        status_code = 200
        text = "ok"

    def _fake_post(url, data=None, timeout=None):
        captured["data"] = data
        return _Resp()

    import requests

    monkeypatch.setattr(requests, "post", _fake_post)
    return captured


@pytest.mark.parametrize(("env", "expected"), [
    ("PROD", "Dramatic Options [PROD] — Kill rule"),
    ("prod", "Dramatic Options [PROD] — Kill rule"),
    (" dev ", "Dramatic Options [DEV] — Kill rule"),
    ("", "Dramatic Options — Kill rule"),
    (None, "Dramatic Options — Kill rule"),
    ("staging", "Dramatic Options — Kill rule"),   # never invents an environment
])
def test_the_page_title_names_the_box_that_sent_it(monkeypatch, env, expected):
    captured = _capture_title(monkeypatch)
    if env is None:
        monkeypatch.delenv("DRAMATIC_ENV", raising=False)
    else:
        monkeypatch.setenv("DRAMATIC_ENV", env)
    assert notify.send("Kill rule", "halted") is True
    assert captured["data"]["title"] == expected


def test_every_unit_that_can_page_carries_the_env_name():
    """Every unit that runs code which can page gets DRAMATIC_ENV from the deploy's ENV_NAME (#page-env-title)."""
    import pathlib
    units = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "systemd"
    paging = [p for p in sorted(units.glob("dramatic-options-*.service"))
              if "ExecStart=__REPO_ROOT__/" in p.read_text()]
    assert {p.name for p in paging} >= {f"dramatic-options-{n}.service"
                                         for n in ("l0", "l1", "l2", "post-l1", "reach", "notify@", "web")}
    for p in paging:   # a future unit that runs repo code is covered without editing this test
        assert "Environment=DRAMATIC_ENV=__ENV_NAME__" in p.read_text(), p.name


def test_a_rendered_unit_carries_the_deploys_env_name(tmp_path):
    """Render through deploy.sh's own render_unit: the placeholder becomes ENV_NAME (#544 review)."""
    import pathlib
    import subprocess
    root = pathlib.Path(__file__).resolve().parents[1]
    fn = subprocess.run(["bash", "-c", f"sed -n '/^render_unit()/,/^}}/p' {root}/deploy.sh"],
                        capture_output=True, text=True, check=True).stdout
    assert fn.startswith("render_unit()")
    out = subprocess.run(["bash", "-c", fn + "\nREPO_ROOT=/r USER_NAME=u GROUP_NAME=g ENV_NAME=PROD "
                          f"render_unit {root}/scripts/systemd/dramatic-options-l2.service"],
                         capture_output=True, text=True, check=True).stdout
    assert "Environment=DRAMATIC_ENV=PROD" in out and "__ENV_NAME__" not in out


# --- #555: the unit-failure page keeps the failing run's newest lines -----------------------------------------


class _Proc:
    def __init__(self, stdout="", returncode=0):
        self.stdout = stdout
        self.returncode = returncode


def _fake_systemd(monkeypatch, *, inv="abc123", scoped="", plain="", scoped_fails=False, journal_boom=False):
    """Stub subprocess.run (no real systemctl/journalctl): returns the commands it saw."""
    calls = []

    def _run(cmd, **kw):
        calls.append(list(cmd))
        if cmd[0] == "systemctl":
            return _Proc(inv + "\n" if inv is not None else "", 0 if inv is not None else 1)
        if journal_boom:
            raise OSError("journalctl missing")
        if any(a.startswith("_SYSTEMD_INVOCATION_ID=") for a in cmd):
            return _Proc("", 1) if scoped_fails else _Proc(scoped)
        return _Proc(plain)

    monkeypatch.setattr(notify.subprocess, "run", _run)
    return calls


def test_journal_tail_reads_only_the_failing_invocation(monkeypatch):
    calls = _fake_systemd(monkeypatch, inv="deadbeef", scoped="run line 1\nCould not reach Alpaca\n",
                          plain="OLD RUN LINE")
    assert notify._journal_tail("l1.service") == "run line 1\nCould not reach Alpaca"
    # Exact argv: the app's lines (_SYSTEMD_INVOCATION_ID) OR'd with PID 1's own lines about the run
    # (INVOCATION_ID: "Main process exited", "Failed with result", "Consumed ..."), which are the cause of a timeout.
    assert calls == [
        ["systemctl", "show", "-p", "InvocationID", "--value", "l1.service"],
        ["journalctl", "_SYSTEMD_INVOCATION_ID=deadbeef", "+", "INVOCATION_ID=deadbeef",
         "-n", "40", "--no-pager", "-o", "cat"],
    ]


@pytest.mark.parametrize("inv", ["", None])
def test_journal_tail_falls_back_to_last_20_lines_without_an_invocation_id(monkeypatch, inv):
    calls = _fake_systemd(monkeypatch, inv=inv, plain="fallback line")
    assert notify._journal_tail("l1.service") == "fallback line"
    assert calls[-1] == ["journalctl", "-u", "l1.service", "-n", "20", "--no-pager", "-o", "cat"]
    assert [c for c in calls if c[0] == "journalctl"] == [calls[-1]]


def test_journal_tail_falls_back_when_the_scoped_call_fails(monkeypatch):
    calls = _fake_systemd(monkeypatch, inv="deadbeef", scoped_fails=True, plain="fallback line")
    assert notify._journal_tail("l1.service") == "fallback line"
    assert len([c for c in calls if c[0] == "journalctl"]) == 2
    assert calls[-1] == ["journalctl", "-u", "l1.service", "-n", "20", "--no-pager", "-o", "cat"]


def test_journal_tail_falls_back_when_the_scoped_call_is_empty(monkeypatch):
    # rc 0 but no lines (journal rotated, id unknown to the journal): the -n 20 tail beats a page with no excerpt.
    calls = _fake_systemd(monkeypatch, inv="deadbeef", scoped="", plain="fallback line")
    assert notify._journal_tail("l1.service") == "fallback line"
    assert calls[-1] == ["journalctl", "-u", "l1.service", "-n", "20", "--no-pager", "-o", "cat"]


def test_journal_tail_never_raises_when_the_tools_fail(monkeypatch):
    _fake_systemd(monkeypatch, journal_boom=True)
    assert notify._journal_tail("l1.service") == ""

    def _boom(*a, **k):
        raise FileNotFoundError("no systemctl")

    monkeypatch.setattr(notify.subprocess, "run", _boom)
    assert notify._journal_tail("l1.service") == ""


def test_an_over_limit_excerpt_keeps_its_last_line_and_the_header():
    tail = "\n".join(f"line {i:03d} " + "x" * 60 for i in range(40)) + "\nCould not reach Alpaca: Read timed out"
    assert len(tail) > 1024
    msg = notify._failure_message("l1.service", tail)
    assert len(msg) <= 1024
    assert msg.startswith("l1.service entered a failed state")
    assert "recent log:\n…\n" in msg
    assert msg.endswith("Could not reach Alpaca: Read timed out")
    assert "line 000" not in msg
    # the first kept excerpt line is whole, not a cut-through fragment
    first = msg.split("recent log:\n…\n", 1)[1].split("\n", 1)[0]
    assert first.startswith("line ")


def test_a_short_excerpt_is_sent_whole_with_no_marker():
    msg = notify._failure_message("l1.service", "a\nb")
    assert msg.endswith("recent log:\na\nb")
    assert "…" not in msg


def test_a_single_overlong_line_keeps_its_end():
    msg = notify._failure_message("l1.service", "y" * 3000 + "THE-END")
    assert len(msg) <= 1024 and msg.endswith("THE-END") and "…" in msg


def test_the_failure_page_posts_the_last_line_when_the_log_overflows(monkeypatch):
    captured = _capture_title(monkeypatch)
    noisy = "\n".join(f"old {i} " + "z" * 50 for i in range(60)) + "\nFATAL: Could not reach Alpaca"
    _fake_systemd(monkeypatch, inv="abc", scoped=noisy)
    monkeypatch.setattr(notify, "_load_env", lambda: None)
    assert notify.main(["--systemd-failure", "l1.service"]) == 0
    body = captured["data"]["message"]
    assert len(body) <= 1024
    assert body.endswith("FATAL: Could not reach Alpaca")
    assert body.startswith("l1.service entered a failed state")
    assert captured["data"]["priority"] == 1


def test_the_page_still_sends_when_journalctl_fails(monkeypatch):
    captured = _capture_title(monkeypatch)
    _fake_systemd(monkeypatch, journal_boom=True)
    monkeypatch.setattr(notify, "_load_env", lambda: None)
    assert notify.main(["--systemd-failure", "l1.service"]) == 0
    assert captured["data"]["title"].endswith("UNIT FAILED: l1.service")
    assert captured["data"]["message"] == "l1.service entered a failed state on the forward loop host."
