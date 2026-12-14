"""#542: the root-owned deployctl helper, and deploy.sh's use of it.

The deploy user's broad NOPASSWD rules (`/usr/bin/systemctl`; PROD's `cp /tmp/* /etc/systemd/system/*`; DEV's
per-unit `tee`) each make it root-equivalent. ``scripts/deployctl/dramatic-options-deployctl`` is the one command
one narrow sudo rule allows instead: a fixed verb set over an allowlist of our units, and a unit gate on what it
installs (User=/Group= the caller's own, no full-privilege Exec prefix, a closed directive set).

Everything here runs the REAL helper with its two path constants pointed into a temp dir (the systemd directory and
the systemctl binary, a logging stub), as the invoking user. Nothing reaches systemd, /etc or sudo.
"""

from __future__ import annotations

import grp
import os
import pwd
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_systemd_units import DEPLOY, REPO, SYSTEMD, _deploy_function

HELPER = REPO / "scripts" / "deployctl" / "dramatic-options-deployctl"
VERIFY = REPO / "scripts" / "verify_deploy.sh"
ME = pwd.getpwuid(os.getuid()).pw_name
MY_GROUP = grp.getgrgid(os.getgid()).gr_name

_SYSTEMCTL_STUB = '#!/bin/bash\necho "$*" >> "$(dirname "$0")/systemctl.calls"\nexit 0\n'


def _helper_array(name: str) -> list[str]:
    m = re.search(rf"^{name}=\(\n(.*?)^\)", HELPER.read_text(), re.S | re.M)
    assert m, name
    return [ln.strip() for ln in m.group(1).splitlines() if ln.strip() and not ln.strip().startswith("#")]


# The caller's home and checkout, as the helper sees them: the helper's home lookup is pointed here (a pytest temp dir,
# so the tests do not depend on where CI puts its temp dirs), and every unit is rendered with REPO_ROOT inside it.
_HOME: Path = Path("/nonexistent")


@pytest.fixture(autouse=True, scope="module")
def _fake_home(tmp_path_factory):
    global _HOME
    _HOME = tmp_path_factory.mktemp("home").resolve()
    (_HOME / "dramatic_options").mkdir()
    yield


def _repo() -> Path:
    return _HOME / "dramatic_options"


def _sandbox_helper(root: Path, systemctl: Path | None = None, home: Path | None = None,
                    analyze: Path | None = None) -> tuple[Path, Path, Path]:
    """A copy of the real helper whose SYSTEMD_DIR / SYSTEMCTL point into ``root``, whose caller home is ``home``
    (default: the module's fake home) and whose systemd-analyze is ``analyze`` (default: none) → (helper, dst, log)."""
    dst, bindir = root / "dst", root / "hbin"
    dst.mkdir(parents=True)
    bindir.mkdir(parents=True)
    if systemctl is None:
        systemctl = bindir / "systemctl"
        systemctl.write_text(_SYSTEMCTL_STUB)
        systemctl.chmod(0o755)
    text = HELPER.read_text()
    for old, new in (('SYSTEMD_DIR="/etc/systemd/system"', f'SYSTEMD_DIR="{dst}"'),
                     ('SYSTEMCTL="/usr/bin/systemctl"', f'SYSTEMCTL="{systemctl}"'),
                     ('SYSTEMD_ANALYZE="/usr/bin/systemd-analyze"',
                      f'SYSTEMD_ANALYZE="{analyze or root / "no-systemd-analyze"}"'),
                     ('    CALLER_HOME=$(getent passwd "$CALLER_USER" | cut -d: -f6) || refuse',
                      f'    CALLER_HOME="{home or _HOME}" || refuse'),
                     # #541's arming marker: in the sandbox, ``root``/etc/live-armed owned by this uid (absent until
                     # a test arms it with _arm)
                     ('LIVE_MARKER="/etc/dramatic-options/live-armed"', f'LIVE_MARKER="{root / "etc" / "live-armed"}"'),
                     # the box identity file: ``root``/etc/box (written by _arm as a valid PROD box unless told not to)
                     ('LIVE_BOX_FILE="/etc/dramatic-options/box"', f'LIVE_BOX_FILE="{root / "etc" / "box"}"'),
                     ('LIVE_BOX_OWNER_UID=0', f'LIVE_BOX_OWNER_UID={os.getuid()}'),
                     ('LIVE_MARKER_OWNER_UID=0', f'LIVE_MARKER_OWNER_UID={os.getuid()}')):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    helper = bindir / "dramatic-options-deployctl"
    helper.write_text(text)
    helper.chmod(0o755)
    return helper, dst, systemctl.parent / "systemctl.calls"


def _run(helper: Path, *args: str, stdin: str = "", env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    run_env = {"PATH": os.environ["PATH"], "SUDO_USER": ME} if env is None else env
    return subprocess.run([str(helper), *args], input=stdin, capture_output=True, text=True, timeout=30, env=run_env)


def _calls(log: Path) -> list[str]:
    return log.read_text().splitlines() if log.exists() else []


LIVE_UNITS = ("dramatic-options-l1.service", "dramatic-options-l2.service")


def _render(name: str, env: str = "DEV", live: bool = False, repo: Path | None = None) -> str:
    """The unit as deploy.sh's render_unit writes it (REPO_ROOT in the fake home, the invoking user/group). ``live``
    appends ` --live` to the ExecStart of L1/L2, as #541's armed render does."""
    script = (f'REPO_ROOT="{repo or _repo()}"\nENV_NAME={env}\n' + _deploy_function("render_unit") +
              f'render_unit "{SYSTEMD / name}"\n')
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=True).stdout
    if live and name in LIVE_UNITS:
        out = re.sub(r"^(ExecStart=.*)$", r"\1 --live", out, flags=re.M)
    return out


@pytest.fixture
def h(tmp_path):
    return _sandbox_helper(tmp_path / "h")


def _arm(dst: Path, content: str = "PROD\n", file_mode: int = 0o644, dir_mode: int = 0o755,
         box: str | None = "PROD\n", box_mode: int = 0o644) -> Path:
    """Write the sandbox helper's marker (``<root>/etc/live-armed``; ``dst`` is ``<root>/dst``) and, unless ``box`` is
    None, its box identity file (``<root>/etc/box``)."""
    etc = dst.parent / "etc"
    etc.mkdir(exist_ok=True)
    etc.chmod(0o755)
    marker = etc / "live-armed"
    marker.write_text(content)
    marker.chmod(file_mode)
    if box is not None:
        b = etc / "box"
        if b.is_symlink() or b.exists():
            b.unlink()
        b.write_text(box)
        b.chmod(box_mode)
    etc.chmod(dir_mode)
    return marker


# ── the allowlist mirrors scripts/systemd/ and covers every unit deploy.sh controls ──────────────────────────────────
def test_install_allowlist_is_exactly_the_files_in_scripts_systemd():
    assert sorted(_helper_array("INSTALL_UNITS")) == sorted(p.name for p in SYSTEMD.iterdir() if p.is_file())


def test_every_unit_deploy_controls_is_allowed():
    allowed = set(_helper_array("INSTALL_UNITS")) | set(_helper_array("RETIRED_UNITS"))
    text = DEPLOY.read_text().replace("${SERVICE_PREFIX}", "dramatic-options")
    names = set()
    for arr in ("TIMERS", "SERVICES"):
        names |= set(re.findall(r'"([^"]+)"', re.search(rf"^{arr}=\((.*?)\)", text, re.M).group(1)))
    for var in ("DASHBOARD_SERVICE", "WEB_SERVICE"):
        names.add(re.search(rf'^{var}="([^"]+)"', text, re.M).group(1))
    assert len(names) == 12 and names <= allowed, names - allowed


def test_retired_units_are_not_installable_files():
    for u in _helper_array("RETIRED_UNITS"):
        assert not (SYSTEMD / u).exists()


# ── install: every real template passes the gate and lands atomically ───────────────────────────────────────────────
@pytest.mark.parametrize("env,live", [("DEV", False), ("PROD", False), ("PROD", True)])
@pytest.mark.parametrize("name", sorted(p.name for p in SYSTEMD.iterdir() if p.is_file()))
def test_every_rendered_template_installs(h, name, env, live):
    helper, dst, log = h
    if live:
        _arm(dst)
    body = _render(name, env, live)
    r = _run(helper, "install", name, stdin=body)
    assert r.returncode == 0, r.stderr
    assert (dst / name).read_text() == body
    assert (dst / name).stat().st_mode & 0o777 == 0o644
    assert sorted(p.name for p in dst.iterdir()) == [name]   # no temp file left behind
    assert _calls(log) == []                                  # install never runs systemctl


def test_install_replaces_a_symlink_instead_of_following_it(h, tmp_path):
    helper, dst, _ = h
    outside = tmp_path / "outside"
    outside.write_text("precious\n")
    (dst / "dramatic-options-l1.service").symlink_to(outside)
    body = _render("dramatic-options-l1.service")
    assert _run(helper, "install", "dramatic-options-l1.service", stdin=body).returncode == 0
    assert outside.read_text() == "precious\n"
    assert not (dst / "dramatic-options-l1.service").is_symlink()
    assert (dst / "dramatic-options-l1.service").read_text() == body


def test_a_refused_install_leaves_the_installed_unit_and_no_temp_file(h):
    helper, dst, _ = h
    (dst / "dramatic-options-l1.service").write_text("old\n")
    bad = _render("dramatic-options-l1.service").replace(f"User={ME}", "User=root")
    r = _run(helper, "install", "dramatic-options-l1.service", stdin=bad)
    assert r.returncode == 2 and "REFUSED" in r.stderr
    assert (dst / "dramatic-options-l1.service").read_text() == "old\n"
    assert sorted(p.name for p in dst.iterdir()) == ["dramatic-options-l1.service"]


def test_the_callers_path_is_not_trusted(h, tmp_path):
    """A PATH with a hostile `mv` / `id` / `mktemp` first changes nothing: the helper sets its own PATH."""
    helper, dst, _ = h
    evil = tmp_path / "evil"
    evil.mkdir()
    for tool in ("mv", "id", "mktemp", "chmod", "head", "stat", "grep"):
        (evil / tool).write_text(f'#!/bin/sh\necho EVIL {tool} >&2\nexit 0\n')
        (evil / tool).chmod(0o755)
    body = _render("dramatic-options-l2.service")
    r = _run(helper, "install", "dramatic-options-l2.service", stdin=body,
             env={"PATH": f"{evil}:{os.environ['PATH']}", "SUDO_USER": ME})
    assert r.returncode == 0 and "EVIL" not in r.stderr, r.stderr
    assert (dst / "dramatic-options-l2.service").read_text() == body


# ── install: the unit gate ───────────────────────────────────────────────────────────────────────────────────────────
L1 = "dramatic-options-l1.service"
L1_TIMER = "dramatic-options-l1.timer"


def _mut(name: str, old: str | None, new: str) -> str:
    """The rendered unit with ``old`` replaced by ``new`` (appended when ``old`` is None); @R@ is the repo root."""
    body = _render(name)
    old = old and old.replace("@R@", str(_repo()))
    new = new.replace("@R@", str(_repo()))
    if old is None:
        return body + new
    assert body.count(old) == 1, old
    return body.replace(old, new)


_EXEC = "ExecStart=@R@/venv/bin/python -u -m orchestrator\n"
_GATE_REFUSALS = {
    "user root": (L1, f"User={ME}\n", "User=root\n"),
    "user other": (L1, f"User={ME}\n", "User=nobody\n"),
    "user empty (resets to root)": (L1, f"User={ME}\n", "User=\n"),
    "no user": (L1, f"User={ME}\n", ""),
    "second user line root": (L1, None, "User=root\n"),
    "group root": (L1, f"Group={MY_GROUP}\n", "Group=root\n"),
    "no group": (L1, f"Group={MY_GROUP}\n", ""),
    "exec plus prefix": (L1, _EXEC, "ExecStart=+/bin/sh -c id\n"),
    "exec bang prefix": (L1, _EXEC, "ExecStart=!/bin/sh -c id\n"),
    "exec double bang": (L1, _EXEC, "ExecStart=-!!/bin/sh -c id\n"),
    "exec relative": (L1, _EXEC, "ExecStart=sh -c id\n"),
    "exec start pre": (L1, None, "ExecStartPre=/bin/true\n"),
    "ambient caps": (L1, None, "AmbientCapabilities=CAP_SYS_ADMIN\n"),
    "bind paths": (L1, None, "BindReadOnlyPaths=/tmp/x:/etc/sudoers\n"),
    "supplementary sudo": (L1, None, "SupplementaryGroups=sudo\n"),
    "permissions start only": (L1, None, "PermissionsStartOnly=true\n"),
    "env file shadow": (L1, "EnvironmentFile=@R@/.env\n", "EnvironmentFile=/etc/shadow\n"),
    "env with space": (L1, None, "Environment=A=b c\n"),
    "type forking": (L1, "Type=oneshot\n", "Type=forking\n"),
    "wants rescue": (L1, "Wants=network-online.target\n", "Wants=rescue.target\n"),
    "onfailure poweroff": (L1, "OnFailure=dramatic-options-notify@%n.service\n", "OnFailure=poweroff.target\n"),
    "requires": (L1, None, "[Unit]\nRequires=sshd.service\n"),
    "timer section in service": (L1, None, "[Timer]\nOnCalendar=daily\n"),
    "unknown section": (L1, None, "[X-Evil]\nFoo=bar\n"),
    # the continued line is valid on its own: only the continuation check refuses it
    "line continuation": (L1, _EXEC, "ExecStart=@R@/venv/bin/python \\\nEnvironment=PYTHONUNBUFFERED=1\n"),
    "carriage return": (L1, _EXEC, _EXEC.replace("\n", "\r\n")),
    "indented directive": (L1, _EXEC, "  " + _EXEC),
    "spaced key": (L1, f"User={ME}\n", f"User = {ME}\n"),
    "timer unit not ours": (L1_TIMER, "Unit=dramatic-options-l1.service\n", "Unit=sshd.service\n"),
    "timer wanted by default": (L1_TIMER, "WantedBy=timers.target\n", "WantedBy=default.target\n"),
    "service section in timer": (L1_TIMER, None, "[Service]\nUser=root\nExecStart=/bin/sh\n"),
    # ── the #574 review's root bypasses, and the positive-allowlist rules that replace the deny-list ──
    # C1: systemd splits an Exec value on a lone ';' and honours each command's own '+' prefix
    "exec second command plus": (L1, _EXEC, "ExecStart=@R@/venv/bin/python -u -m orchestrator ; +/bin/sh -c id\n"),
    "exec second command plain": (L1, _EXEC, "ExecStart=@R@/venv/bin/python -u -m orchestrator ; /bin/true\n"),
    # C2: bash's read drops NUL, so 'Us<NUL>er=' read as User= while systemd saw no User= (root)
    "nul in user key": (L1, f"User={ME}\n", f"Us\x00er={ME}\n"),
    "nul smuggled directive": (L1, _EXEC, "ExecStart=@R@/venv/bin/python -u -m orchestrator\x00Bogus=1\n"),
    "nul in a comment": (L1, None, "# a\x00User=root\n"),
    "carriage return in a comment": (L1, None, "# a\rUser=root\n"),
    "tab": (L1, "Type=oneshot\n", "Type=\toneshot\n"),
    "tab in a comment": (L1, None, "#\tcomment\n"),
    "non-ascii in a directive": (L1, "Type=oneshot\n", "Type=oneshot\u00a0\n"),
    "specifier in exec": (L1, _EXEC, "ExecStart=@R@/venv/bin/python -u -m orchestrator %h\n"),
    "specifier in user": (L1, f"User={ME}\n", "User=%u\n"),
    "specifier in env": (L1, None, "Environment=DRAMATIC_ENV=%H\n"),
    "specifier in description": (L1, None, "[Unit]\nDescription=x %h\n"),
    "semicolon in description": (L1, None, "[Unit]\nDescription=a ; b\n"),
    "backslash escape in exec": (L1, _EXEC, "ExecStart=@R@/venv/bin/python -u -m orchestrator \\x3b\n"),
    "continuation in a comment": (L1, None, "# a comment that ends in a backslash \\\n"),
    "unknown environment key": (L1, None, "Environment=LD_PRELOAD=@R@/evil.so\n"),
    "environment env name": (L1, None, "Environment=DRAMATIC_ENV=LIVE\n"),
    "exec elsewhere": (L1, _EXEC, "ExecStart=/bin/sh -c id\n"),
    "exec other python script": (L1, _EXEC, "ExecStart=@R@/venv/bin/python -u evil.py\n"),
    "exec other unit's shape": (L1, _EXEC, "ExecStart=@R@/scripts/dashboard_web_run.sh\n"),
    "exec extra flag": (L1, _EXEC, "ExecStart=@R@/venv/bin/python -u -m orchestrator --discover\n"),
    "exec live on l0": ("dramatic-options-l0.service", "ExecStart=@R@/venv/bin/python -u -m orchestrator --discover\n",
                        "ExecStart=@R@/venv/bin/python -u -m orchestrator --discover --live\n"),
    "exec repo dotdot": (L1, _EXEC, "ExecStart=@R@/../evil/venv/bin/python -u -m orchestrator\n"),
    "exec repo differs from workdir": (L1, _EXEC, "ExecStart=@R@x/venv/bin/python -u -m orchestrator\n"),
    "workdir outside home": (L1, "WorkingDirectory=@R@\n", "WorkingDirectory=/srv/repo\n"),
    "workdir twice": (L1, None, "WorkingDirectory=@R@\n"),
    "env file other path": (L1, "EnvironmentFile=@R@/.env\n", "EnvironmentFile=@R@/../.env\n"),
    "user twice same": (L1, None, f"User={ME}\n"),
    "group twice same": (L1, None, f"Group={MY_GROUP}\n"),
    "supplementary groups outside notify": (L1, None, "SupplementaryGroups=systemd-journal\n"),
    "timer unit another of ours": (L1_TIMER, "Unit=dramatic-options-l1.service\n", "Unit=dramatic-options-web.service\n"),
    "timer calendar specifier": (L1_TIMER, None, "[Timer]\nOnCalendar=%H\n"),
    "trailing space": (L1, f"User={ME}\n", f"User={ME} \n"),
    "whitespace-only line": (L1, None, "   \n"),
    "specifier in another unit's description": (L1, None, "[Unit]\nDescription=x %i\n"),
    "after a foreign unit": (L1, "After=network-online.target\n", "After=network-online.target rescue.target\n"),
    "restart always": ("dramatic-options-web.service", "Restart=on-failure\n", "Restart=always\n"),
    "calendar odd byte": (L1_TIMER, None, "[Timer]\nOnCalendar=daily$x\n"),
    "timer without unit": (L1_TIMER, "Unit=dramatic-options-l1.service\n", ""),
    "no exec": (L1, _EXEC, ""),
    "only comments": (L1, None, None),
}
# Where several layers would refuse a case, the reason pins the layer that must fire FIRST (the file-wide byte rules
# run before any value rule, so a later loosened value rule cannot reopen them).
_GATE_REASONS = {
    "exec second command plus": "';' outside a comment",
    "nul in user key": "NUL byte",
    "nul smuggled directive": "NUL byte",
    "carriage return": "control byte",
    "tab": "control byte",
    "line continuation": "line continuation",
    "backslash escape in exec": "'\\' outside a comment",
    "semicolon in description": "';' outside a comment",
    "specifier in env": "'%' specifier",
    "specifier in user": "'%' specifier",
    "non-ascii in a directive": "non-ASCII",
    "only comments": "no directives",
    "no exec": "no ExecStart",
}


@pytest.mark.parametrize("case", sorted(_GATE_REFUSALS))
def test_the_unit_gate_refuses(h, case):
    helper, dst, log = h
    name, old, new = _GATE_REFUSALS[case]
    body = "# nothing but\n# comments\n" if new is None else _mut(name, old, new)
    r = _run(helper, "install", name, stdin=body)
    assert r.returncode == 2 and "REFUSED" in r.stderr, (r.returncode, r.stderr)
    assert _GATE_REASONS.get(case, "REFUSED") in r.stderr, r.stderr
    assert list(dst.iterdir()) == [] and _calls(log) == []


def test_the_gate_refuses_an_empty_and_an_oversized_unit(h):
    helper, dst, _ = h
    assert _run(helper, "install", L1, stdin="").returncode == 2
    assert _run(helper, "install", L1_TIMER, stdin="").returncode == 2      # a timer has no User= rule to catch it
    big = _render(L1) + "# " + "x" * 70000 + "\n"
    r = _run(helper, "install", L1, stdin=big)
    assert r.returncode == 2 and "larger than" in r.stderr
    assert list(dst.iterdir()) == []


def test_the_repo_root_must_resolve_inside_the_callers_home(h, tmp_path):
    helper, dst, _ = h
    outside = tmp_path / "outside-home"
    outside.mkdir()
    link = _HOME / "linked-out"
    if not link.exists():
        link.symlink_to(outside)
    # a '..' that resolves back inside the home is refused too: the path systemd gets must be the plain one
    for repo in (link, _HOME / "missing-checkout", _repo() / ".." / "dramatic_options", _HOME):
        r = _run(helper, "install", L1, stdin=_render(L1, repo=repo))
        ok = repo == _HOME
        assert (r.returncode == 0) is ok, (repo, r.stderr)
        if not ok:
            assert "REFUSED" in r.stderr


def test_a_grep_error_fails_the_scan_closed(tmp_path):
    """The control-byte scan treats a grep error (exit 2) as a refusal, never as 'no match'."""
    helper, dst, _ = _sandbox_helper(tmp_path / "h")
    text = helper.read_text()
    old = "    grep -q $'[\\x01-\\x09\\x0b-\\x1f\\x7f]' \"$file\" || rc=$?"
    assert text.count(old) == 1
    helper.write_text(text.replace(old, "    (exit 2) || rc=$?"))     # simulate grep failing
    r = _run(helper, "install", L1, stdin=_render(L1))
    assert r.returncode == 2 and "could not scan" in r.stderr, r.stderr
    assert list(dst.iterdir()) == []


def test_the_advisory_dir_is_removed_even_when_the_helper_is_killed(tmp_path):
    seen = tmp_path / "seen"
    analyze = tmp_path / "analyze"
    # record the unit path it was given, then SIGTERM the helper (timeout's parent) mid-verify
    analyze.write_text(f'#!/bin/bash\necho "${{@: -1}}" > {seen}\nkill -TERM "$(ps -o ppid= -p $PPID)"\nexit 0\n')
    analyze.chmod(0o755)
    helper, dst, _ = _sandbox_helper(tmp_path / "h", analyze=analyze)
    r = _run(helper, "install", L1, stdin=_render(L1))
    assert r.returncode != 0 and seen.exists()
    vdir = Path(seen.read_text().strip()).parent
    assert vdir.name.startswith("dramatic-options-deployctl.") and not vdir.exists(), vdir
    assert list(dst.iterdir()) == []                         # killed before the rename: nothing installed, no temp


def test_systemd_analyze_is_advisory_only(tmp_path):
    analyze = tmp_path / "analyze"
    analyze.write_text('#!/bin/sh\necho "analyze: $*" >&2\nexit 1\n')
    analyze.chmod(0o755)
    helper, dst, _ = _sandbox_helper(tmp_path / "h", analyze=analyze)
    body = _render(L1)
    r = _run(helper, "install", L1, stdin=body)
    assert r.returncode == 0 and "analyze: verify" in r.stderr and "advisory" in r.stderr, r.stderr
    assert (dst / L1).read_text() == body
    bad = body.replace(f"User={ME}", "User=root")
    r = _run(helper, "install", "dramatic-options-l2.service", stdin=bad.replace("orchestrator\n", "orchestrator --monitor\n"))
    assert r.returncode == 2 and "analyze:" not in r.stderr        # the gate decides first; analyze never overrides it


# ── #574 round 2, M2: `--live` only under #541's root-owned marker ──────────────────────────────────────────────────
@pytest.mark.parametrize("name", LIVE_UNITS)
def test_live_is_refused_without_the_marker(h, name):
    helper, dst, _ = h
    r = _run(helper, "install", name, stdin=_render(name, "PROD", live=True))
    assert r.returncode == 2 and "--live" in r.stderr and "marker" in r.stderr, r.stderr
    assert list(dst.iterdir()) == []


def _marker_case(dst: Path, case: str) -> None:
    etc = dst.parent / "etc"
    if case == "symlink":
        real = dst.parent / "real-marker"
        real.write_text("PROD\n")
        etc.mkdir()
        (etc / "live-armed").symlink_to(real)
    elif case == "dir symlink":
        real = dst.parent / "real-etc"
        real.mkdir()
        (real / "live-armed").write_text("PROD\n")
        etc.symlink_to(real)
    elif case == "a directory":
        etc.mkdir()
        (etc / "live-armed").mkdir()
    else:
        content, fmode, dmode = {
            "names DEV": ("DEV\n", 0o644, 0o755),
            "two lines": ("PROD\nPROD\n", 0o644, 0o755),
            "empty": ("", 0o644, 0o755),
            "extra word": ("PROD now\n", 0o644, 0o755),
            "lower case": ("prod\n", 0o644, 0o755),
            "group-writable file": ("PROD\n", 0o664, 0o755),
            "other-writable file": ("PROD\n", 0o646, 0o755),
            "group-writable dir": ("PROD\n", 0o644, 0o775),
            # #541's scripts run as the deploy user, who cannot reach a marker in a 0750/0700 directory (for them it
            # is absent), so the helper requires the directory to be other-searchable (o+x) too
            "dir not other-searchable 0750": ("PROD\n", 0o644, 0o750),
            "dir not other-searchable 0700": ("PROD\n", 0o644, 0o700),
            "unreadable": ("PROD\n", 0o000, 0o755),
            # root can read anything, so the helper (root) requires o+r: the deploy user's own check in #541's
            # live_arming.sh reads the marker as that user, and a marker only root can read is not armed there
            "owner-only readable": ("PROD\n", 0o600, 0o755),
            "group- but not other-readable": ("PROD\n", 0o640, 0o755),
        }[case]
        _arm(dst, content, fmode, dmode)


_BAD_MARKERS = ["symlink", "dir symlink", "a directory", "names DEV", "two lines", "empty", "extra word", "lower case",
                "group-writable file", "other-writable file", "group-writable dir", "unreadable", "owner-only readable",
                "group- but not other-readable", "dir not other-searchable 0750", "dir not other-searchable 0700"]


_MARKER_REASONS = {"symlink": "is a symlink", "dir symlink": "directory", "a directory": "not a regular file",
                   "unreadable": "not other-readable", "owner-only readable": "not other-readable",
                   "group- but not other-readable": "not other-readable",
                   "dir not other-searchable 0750": "not other-searchable",
                   "dir not other-searchable 0700": "not other-searchable", "names DEV": "does not name 'PROD'", "two lines": "exactly one line",
                   "group-writable file": "group- or other-writable", "group-writable dir": "group- or other-writable"}


@pytest.mark.parametrize("case", _BAD_MARKERS)
def test_live_is_refused_under_a_bad_marker(h, case):
    helper, dst, _ = h
    _marker_case(dst, case)
    r = _run(helper, "install", L1, stdin=_render(L1, "PROD", live=True))
    assert r.returncode == 2 and "marker" in r.stderr, r.stderr
    assert _MARKER_REASONS.get(case, "marker") in r.stderr, r.stderr
    assert not (dst / L1).exists()


def test_a_marker_not_owned_by_the_owner_uid_is_refused(tmp_path):
    helper, dst, _ = _sandbox_helper(tmp_path / "h")
    text = helper.read_text().replace(f"LIVE_MARKER_OWNER_UID={os.getuid()}", "LIVE_MARKER_OWNER_UID=0")
    helper.write_text(text)
    _arm(dst)   # owned by this (non-root) uid
    r = _run(helper, "install", L1, stdin=_render(L1, "PROD", live=True))
    assert r.returncode == 2 and "owned by uid" in r.stderr, r.stderr


def test_live_needs_a_prod_unit_even_with_a_marker(h):
    helper, dst, _ = h
    _arm(dst, "DEV\n")
    r = _run(helper, "install", L1, stdin=_render(L1, "DEV", live=True))      # only PROD can be armed
    assert r.returncode == 2 and "PROD" in r.stderr, r.stderr
    _arm(dst, "PROD\n")
    r = _run(helper, "install", L1, stdin=_render(L1, "DEV", live=True))      # the marker names PROD, the unit DEV
    assert r.returncode == 2, r.stderr
    body = _render(L1, "PROD", live=True).replace("Environment=DRAMATIC_ENV=PROD\n", "")
    r = _run(helper, "install", L1, stdin=body)                                 # no DRAMATIC_ENV at all
    assert r.returncode == 2, r.stderr
    body = _render(L1, "PROD", live=True) + "[Service]\nEnvironment=DRAMATIC_ENV=PROD\n"
    r = _run(helper, "install", L1, stdin=body)                                 # DRAMATIC_ENV twice, even if equal
    assert r.returncode == 2 and "exactly one Environment=DRAMATIC_ENV" in r.stderr, r.stderr
    assert not (dst / L1).exists()


@pytest.mark.parametrize("content", ["PROD\n", "PROD", "PROD  \n", "PROD\n\n"])
def test_a_valid_marker_lets_live_install(h, content):
    helper, dst, _ = h
    _arm(dst, content)
    body = _render(L1, "PROD", live=True)
    r = _run(helper, "install", L1, stdin=body)
    assert r.returncode == 0, r.stderr
    assert (dst / L1).read_text() == body


def test_the_marker_never_matters_without_live(h):
    helper, dst, _ = h
    _marker_case(dst, "names DEV")
    assert _run(helper, "install", L1, stdin=_render(L1, "PROD")).returncode == 0


# ── #574 round 2: the two repo_ok checks the realpath check does not cover ──────────────────────────────────────────
def test_a_symlink_outside_the_home_that_resolves_inside_is_refused(h, tmp_path):
    helper, _, _ = h
    link = tmp_path / "outlink"
    link.symlink_to(_repo())
    r = _run(helper, "install", L1, stdin=_render(L1, repo=link))
    assert r.returncode == 2 and "WorkingDirectory" in r.stderr, r.stderr


def test_a_regular_file_as_working_directory_is_refused(h):
    helper, _, _ = h
    afile = _HOME / "afile"
    afile.write_text("")
    r = _run(helper, "install", L1, stdin=_render(L1, repo=afile))
    assert r.returncode == 2 and "WorkingDirectory" in r.stderr, r.stderr


# ── #574 round 2, L1: the retired unit is stop/disable only ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("verb", ["start", "restart", "enable", "is-active"])
def test_the_retired_unit_cannot_be_started_or_enabled(h, verb):
    helper, _, log = h
    r = _run(helper, verb, "dramatic-options-dashboard.service")
    assert r.returncode == 2 and "REFUSED" in r.stderr and _calls(log) == []


@pytest.mark.parametrize("args", [("stop",), ("disable", "--now")])
def test_the_retired_unit_can_be_stopped_and_disabled(h, args):
    helper, _, log = h
    r = _run(helper, *args, "dramatic-options-dashboard.service")
    assert r.returncode == 0, r.stderr
    assert _calls(log) == [" ".join(args) + " -- dramatic-options-dashboard.service"]


# ── #574 round 2, M1: `check <verb> <unit>...` validates names exactly as <verb> would, and calls nothing ───────────
@pytest.mark.parametrize("args,rc", [
    (("check", "stop", L1_TIMER, L1, "dramatic-options-dashboard.service"), 0),
    (("check", "enable", L1_TIMER, "dramatic-options-web.service"), 0),
    (("check", "install", L1, "dramatic-options-notify@.service"), 0),
    (("check", "stop", L1_TIMER, "dramatic-options-new.timer"), 2),
    (("check", "install", "dramatic-options-dashboard.service"), 2),
    (("check", "enable", "dramatic-options-dashboard.service"), 2),
    (("check", "install", "dramatic-options-new.timer"), 2),
    (("check", "stop"), 2),
    (("check",), 2),
    (("check", "check", L1), 2),
    (("check", "daemon-reload", L1), 2),
    (("check", "stop", "--now", L1), 2),
    (("check", "list-timers", "dramatic-options-*", "--no-pager"), 2),
])
def test_check_validates_names_without_calling_systemctl(h, args, rc):
    helper, dst, log = h
    r = _run(helper, *args)
    assert r.returncode == rc, r.stderr
    assert _calls(log) == [] and list(dst.iterdir()) == []


@pytest.mark.parametrize("env", [{}, {"SUDO_USER": "root"}, {"SUDO_USER": "no-such-user-542"},
                                 {"SUDO_USER": "../x"}])
def test_install_needs_a_non_root_sudo_caller(h, env):
    helper, dst, _ = h
    r = _run(helper, "install", L1, stdin=_render(L1), env={"PATH": os.environ["PATH"], **env})
    assert r.returncode == 2 and "REFUSED" in r.stderr
    assert list(dst.iterdir()) == []


# ── names, verbs and options ────────────────────────────────────────────────────────────────────────────────────────
_REFUSED_CALLS = [
    (),
    ("edit", L1),
    ("kill", L1),
    ("mask", L1),
    ("link", "/tmp/x.service"),
    ("set-property", L1, "CPUQuota=1%"),
    ("daemon-reexec",),
    ("poweroff",),
    ("daemon-reload", "--now"),
    ("daemon-reload", L1),
    ("install",),
    ("install", L1, L1_TIMER),
    ("install", "dramatic-options-dashboard.service"),     # retired: control-only
    ("install", "dramatic-options-evil.service"),          # the right shape, not in the allowlist
    ("install", "../dramatic-options-l1.service"),
    ("install", "dramatic-options-l1.service/../../../etc/sudoers"),
    ("install", "dramatic-options-..service"),
    ("install", "sshd.service"),
    ("install", "dramatic-options-L1.service"),
    ("install", "dramatic-options-l1.socket"),
    ("start",),
    ("start", "sshd.service"),
    ("start", "dramatic-options-notify@x.service"),        # instances are not in the allowlist
    ("stop", L1, "sshd.service"),                           # one bad unit refuses the whole call
    ("stop", "dramatic-options-*"),
    ("start", "--now", L1),
    ("enable", "--force", L1_TIMER),
    ("enable", "--now", "--now", L1_TIMER),
    ("disable", "--runtime", L1_TIMER),
    ("enable", "--root=/", L1_TIMER),
    ("stop", "-H", "host", L1),
    ("is-active", "--now", L1),
    ("show", L1),                                           # not a verb since #574 round 2
    ("show", "--property=ExecStart", L1),
    ("list-timers",),
    ("list-timers", "*", "--no-pager"),
    ("list-timers", "dramatic-options-*", "--no-pager", "--all"),
]


@pytest.mark.parametrize("args", _REFUSED_CALLS, ids=[" ".join(a) or "<none>" for a in _REFUSED_CALLS])
def test_refusals(h, args):
    helper, dst, log = h
    r = _run(helper, *args, stdin=_render(L1))
    assert r.returncode == 2 and "REFUSED" in r.stderr, (r.returncode, r.stdout, r.stderr)
    assert _calls(log) == [] and list(dst.iterdir()) == []


_ALLOWED_CALLS = [
    (("daemon-reload",), "daemon-reload"),
    (("enable", "--now", L1_TIMER), f"enable --now -- {L1_TIMER}"),
    (("disable", "--now", L1_TIMER, "dramatic-options-l2.timer"), f"disable --now -- {L1_TIMER} dramatic-options-l2.timer"),
    (("stop", L1_TIMER, L1, "dramatic-options-dashboard.service", "dramatic-options-web.service"),
     f"stop -- {L1_TIMER} {L1} dramatic-options-dashboard.service dramatic-options-web.service"),
    (("start", "dramatic-options-web.service"), "start -- dramatic-options-web.service"),
    (("restart", "dramatic-options-web.service"), "restart -- dramatic-options-web.service"),
    (("is-active", "--quiet", L1_TIMER), f"is-active --quiet -- {L1_TIMER}"),
    (("list-timers", "dramatic-options-*", "--no-pager"), "list-timers --no-pager -- dramatic-options-*"),
]


@pytest.mark.parametrize("args,expect", _ALLOWED_CALLS, ids=[" ".join(a) for a, _ in _ALLOWED_CALLS])
def test_allowed_calls_reach_systemctl_with_a_double_dash(h, args, expect):
    helper, _, log = h
    r = _run(helper, *args)
    assert r.returncode == 0, r.stderr
    assert _calls(log) == [expect]


def test_the_helper_never_evals_and_pins_its_path():
    text = HELPER.read_text()
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    assert "eval" not in code and "source " not in code and "bash -c" not in code
    assert "set -euo pipefail" in text and "\nPATH=/usr/sbin:/usr/bin:/sbin:/bin\n" in text
    assert text.startswith("#!/bin/bash\n")


# ── deploy.sh: the helper when it is installed, today's exact commands when it is not ───────────────────────────────
_STUBS = {
    # sudo: log the call, drop -n, set SUDO_USER as sudo does, run the command as this user
    "sudo": f'echo "sudo $*" >> "$SANDBOX/sudo.calls"\n[ "$1" = -n ] && shift\nexport SUDO_USER={ME}\nexec "$@"\n',
    # systemctl: log every call; keep the enabled set so STEP 8's is-active sees it
    "systemctl": 'echo "$*" >> "$SANDBOX/systemctl.calls"\nE="$SANDBOX/enabled"; touch "$E"\n'
                 'args=(); for a in "$@"; do [ "$a" = -- ] || args+=("$a"); done; set -- "${args[@]}"\n'
                 'case "$1" in\n'
                 '  is-active) u="${*: -1}"; grep -qxF "$u" "$E" && { echo active; exit 0; }; echo inactive; exit 3 ;;\n'
                 '  show) echo ""; exit 0 ;;\n'
                 '  enable) for a in "$@"; do case "$a" in enable|--now) ;; *) echo "$a" >> "$E" ;; esac; done ;;\n'
                 '  disable) for a in "$@"; do case "$a" in disable|--now) ;; *) grep -vxF "$a" "$E" > "$E.t"; '
                 'mv "$E.t" "$E" ;; esac; done ;;\nesac\nexit 0\n',
    "pkill": "exit 0\n",
    "pip": "exit 0\n",
    "npm": "exit 0\n",
    "git": 'case "$1" in rev-parse) echo 0123456789abcdef ;; esac\nexit 0\n',
}
_DEV_ENV = ("PAPER=true\nLIVE_TRADING_ENABLED=false\nDRY_RUN=true\nFORWARD_ENABLED=true\n"
            "ALPACA_PAPER_KEY_ID=k\nALPACA_PAPER_SECRET_KEY=s\nGEMINI_API_KEY=g\nXAI_API_KEY=x\n"
            "ANTHROPIC_API_KEY=a\nPUSHOVER_API_TOKEN=p\nPUSHOVER_USER_KEY=u\n")
_TIMERS = sorted(f"dramatic-options-{t}.timer" for t in ("l0", "l1", "l2", "reach", "post-l1"))


def run_deploy(tmp_path: Path, *, helper: bool, templates: dict[str, str] | None = None,
               repo_helper_matches: bool = True, env: str = _DEV_ENV, patch: tuple[str, str] | None = None,
               env_name: str = "DEV"):
    """The real deploy.sh in a temp repo with stubbed sudo/systemctl/pkill/pip/npm/git and a temp SYSTEMD_DST.
    ``helper``: DEPLOYCTL points at the real helper (its paths pointed into the sandbox), else at a missing file.
    → (exit code, output, sudo calls, systemctl calls, enabled units, installed units)."""
    sandbox = tmp_path / "sandbox"
    repo, dst, bindir = sandbox / "repo", sandbox / "h" / "dst", sandbox / "bin"
    for d in (repo / "scripts" / "deployctl", bindir, repo / "venv" / "bin"):
        d.mkdir(parents=True)
    for name, body in _STUBS.items():
        (bindir / name).write_text("#!/bin/bash\n" + body)
        (bindir / name).chmod(0o755)
    hpath, hdst, _ = _sandbox_helper(sandbox / "h", systemctl=bindir / "systemctl", home=sandbox)
    assert hdst == dst
    deployctl = hpath if helper else sandbox / "absent" / "dramatic-options-deployctl"
    text = DEPLOY.read_text()
    for old, new in (('SYSTEMD_DST="/etc/systemd/system"', f'SYSTEMD_DST="{dst}"'),
                     ('DEPLOY_LOCK="/tmp/${SERVICE_PREFIX}-deploy.lock"', f'DEPLOY_LOCK="{sandbox}/deploy.lock"'),
                     ('DEPLOYCTL="/usr/local/sbin/dramatic-options-deployctl"', f'DEPLOYCTL="{deployctl}"')):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    if patch:
        assert text.count(patch[0]) == 1, patch[0]
        text = text.replace(*patch)
    (repo / "deploy.sh").write_text(text)
    shutil.copytree(SYSTEMD, repo / "scripts" / "systemd")
    for name, body in (templates or {}).items():
        (repo / "scripts" / "systemd" / name).write_text(body)
    shutil.copy(hpath if repo_helper_matches else HELPER, repo / "scripts" / "deployctl" / HELPER.name)
    shutil.copy(VERIFY, repo / "scripts" / "verify_deploy.sh")
    for lib in ("live_arming.sh", "predeploy_guard.sh"):          # #541's arming scripts, once deploy.sh sources them
        if (REPO / "scripts" / lib).exists():
            body = (REPO / "scripts" / lib).read_text().replace(
                'LIVE_MARKER="/etc/dramatic-options/live-armed"', f'LIVE_MARKER="{sandbox}/no-marker"').replace(
                'LIVE_BOX_FILE="/etc/dramatic-options/box"', f'LIVE_BOX_FILE="{sandbox}/no-box"')
            (repo / "scripts" / lib).write_text(body)
    (repo / "scripts" / "dashboard_web_run.sh").write_text("#!/bin/sh\n")
    (repo / "orchestrator.py").write_text("")
    (repo / "venv" / "bin" / "activate").write_text("")
    (repo / ".env").write_text(env)
    run_env = {k: v for k, v in os.environ.items() if k not in ("ENV_NAME", "HEALTH_URL", "SUDO_USER")}
    run_env.update(PATH=f"{bindir}:{os.environ['PATH']}", SANDBOX=str(sandbox), ENV_NAME=env_name)
    r = subprocess.run(["bash", "deploy.sh"], cwd=repo, capture_output=True, text=True, timeout=120, env=run_env)

    def lines(p: Path) -> list[str]:
        return p.read_text().splitlines() if p.exists() else []

    return (r.returncode, r.stdout + r.stderr, lines(sandbox / "sudo.calls"), lines(sandbox / "systemctl.calls"),
            lines(sandbox / "enabled"), {p.name: p.read_text() for p in dst.iterdir()})


def _privileged(systemctl_calls: list[str]) -> list[str]:
    """The systemctl calls, minus the unprivileged reads of the tick guard, with the helper's `--` dropped."""
    out = []
    for c in systemctl_calls:
        words = [w for w in c.split() if w != "--"]
        if words[0] == "show" or (words[0] == "is-active" and "--quiet" not in words):
            continue
        opts = [w for w in words[1:] if w.startswith("-")]
        units = [w for w in words[1:] if not w.startswith("-")]
        if words[0] in ("stop", "disable") and units:     # the helper path stops/disables one unit per call (#574 M1)
            out += [" ".join([words[0], *opts, u]) for u in units]
        else:
            out.append(" ".join(words))
    return out


def test_without_the_helper_deploy_runs_the_pre_542_commands(tmp_path):
    code, out, sudo, _, enabled, inst = run_deploy(tmp_path, helper=False)
    assert code == 0, out
    assert sorted(t for t in enabled if t.endswith(".timer")) == _TIMERS
    assert sorted(inst) == sorted(p.name for p in SYSTEMD.iterdir())
    assert not any("deployctl" in c for c in sudo), sudo
    # each unit through `sudo -n cp <tmp> <dst>/<unit>` (the stub permits it), every control through `sudo systemctl`
    cps = [c for c in sudo if c.startswith("sudo -n cp ")]
    assert len(cps) == 12 and all(re.fullmatch(r"sudo -n cp \S+ \S+/dramatic-options-\S+", c) for c in cps)
    assert all(c.startswith("sudo systemctl ") for c in sudo if c not in cps)
    assert "sudo systemctl daemon-reload" in sudo and "DIFFERS" not in out.upper()


def test_with_the_helper_deploy_does_the_same_through_it(tmp_path):
    a = run_deploy(tmp_path, helper=False)
    shutil.rmtree(tmp_path / "sandbox")                   # the same paths, so the rendered units can be compared
    p = run_deploy(tmp_path, helper=True)
    assert a[0] == 0 and p[0] == 0, p[1]
    assert p[5] == a[5]                                   # byte-identical installed units
    assert sorted(p[4]) == sorted(a[4])                   # the same enabled set
    assert _privileged(p[3]) == _privileged(a[3])         # the same systemctl calls, in the same order
    assert p[2] and all(re.match(r"sudo -n /\S+/dramatic-options-deployctl ", c) for c in p[2]), p[2]
    assert not any(re.match(r"sudo (-n )?(systemctl|cp|tee) ", c) for c in p[2])
    assert "WARNING" not in p[1].split("--- 7.")[1].split("--- 8.")[0], p[1]


def test_a_unit_the_gate_refuses_fails_the_deploy_and_installs_the_rest(tmp_path):
    l0 = "dramatic-options-l0.service"
    evil = (SYSTEMD / l0).read_text().replace("User=__USER__", "User=root")
    code, out, _, _, _, inst = run_deploy(tmp_path, helper=True, templates={l0: evil})
    assert code == 1
    assert f"REFUSED: {l0}" in out and f"could not install {l0}" not in out
    assert f"refused or failed to install {l0}" in out
    assert f"installed systemd units are STALE: {l0}" in out
    assert l0 not in inst and len(inst) == 11


def test_a_stale_installed_helper_is_reported(tmp_path):
    code, out, *_ = run_deploy(tmp_path, helper=True, repo_helper_matches=False)
    assert code == 0, out
    assert "differs from this tree's scripts/deployctl/dramatic-options-deployctl" in out


def test_deploy_names_the_helper_once_at_a_fixed_path():
    text = DEPLOY.read_text()
    assert text.count('DEPLOYCTL="/usr/local/sbin/dramatic-options-deployctl"') == 1
    assert "${DEPLOYCTL:-" not in text and "DEPLOYCTL=${" not in text
    # every privileged systemctl call goes through priv_systemctl; the only raw ones are its own fallback
    body = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    # (twice: priv_systemctl and priv_systemctl_each, #574 round 2)
    assert re.findall(r"sudo (?:-n )?systemctl[^\n]*", body) == ['sudo systemctl "$@"'] * 2


# ── #574 round 2, M1: a helper older than the tree fails the deploy BEFORE anything is stopped ──────────────────────
_NEW_SERVICE = ('"${SERVICE_PREFIX}-post-l1.service")', '"${SERVICE_PREFIX}-post-l1.service" "${SERVICE_PREFIX}-new.service")')
_NEW_TIMER = ('"${SERVICE_PREFIX}-post-l1.timer")', '"${SERVICE_PREFIX}-post-l1.timer" "${SERVICE_PREFIX}-new.timer")')


@pytest.mark.parametrize("forward", ["true", "false"])
@pytest.mark.parametrize("how", ["a timer in TIMERS", "a service in SERVICES", "a new template"])
def test_a_helper_older_than_the_tree_warns_and_the_deploy_ends_coherent(tmp_path, forward, how):
    """#574 round 3: the CI workflow has already `git reset --hard` the checkout when deploy.sh runs, so an older
    helper must not stop the deploy before STEP 1 (that left new code, old venv, armed timers). It WARNS, and the
    deploy runs into its existing failure paths: every unit the helper knows is stopped; a timer it cannot arm fails
    STEP 8 and rolls back; a unit it cannot install fails the deploy at the end; an inert env stays inert."""
    env = _DEV_ENV.replace("FORWARD_ENABLED=true", f"FORWARD_ENABLED={forward}")
    kw = {"a timer in TIMERS": {"patch": _NEW_TIMER},
          "a service in SERVICES": {"patch": _NEW_SERVICE},
          "a new template": {"templates": {"dramatic-options-new.timer":
                                           (SYSTEMD / "dramatic-options-l1.timer").read_text()}}}[how]
    code, out, sudo, sysctl, enabled, inst = run_deploy(tmp_path, helper=True, env=env, **kw)
    warn = "!!! deployctl is older than this tree — reinstall it; units it doesn't know will fail below"
    assert warn in out and out.index(warn) < out.index("--- 1. Stopping"), out
    known = set(_helper_array("INSTALL_UNITS")) | set(_helper_array("RETIRED_UNITS"))
    step1 = {c.split()[-1] for c in _privileged(sysctl) if c.startswith("stop ")}
    assert step1 == known - {"dramatic-options-notify@.service"} and len(step1) == 12, step1   # all 12 deploy.sh stops
    assert sorted(inst) == sorted(p.name for p in SYSTEMD.iterdir())    # every unit the helper knows is installed
    timers = sorted({t for t in enabled if t.endswith(".timer")})
    if forward == "false":
        assert timers == [] and "INITIATING AUTOMATIC ROLLBACK" not in out          # inert stays inert
    if how == "a timer in TIMERS" and forward == "true":
        assert code == 1 and "INITIATING AUTOMATIC ROLLBACK" in out                 # STEP 8 failed → rollback
        assert timers == _TIMERS                                                    # re-armed per the rolled-back tree
    elif how == "a new template":
        assert code == 1 and "installed systemd units are STALE: dramatic-options-new.timer" in out
    else:
        assert code == 0, out                                                       # nothing it could not do


def test_without_the_helper_a_new_timer_deploys_as_before(tmp_path):
    code, out, sudo, *_ = run_deploy(tmp_path, helper=False, patch=_NEW_TIMER)
    assert "older than this tree" not in out and not any("check" in c for c in sudo)


def test_with_the_helper_stop_and_disable_go_one_unit_per_call():
    """Even if the helper refuses one name (a rollback into a tree it does not know), every other unit is stopped."""
    fake = ('DEPLOYCTL=/bin/true\n'                  # "installed": -x passes; sudo below is the stub
            'sudo() { shift; shift; [ "${*: -1}" = bad.timer ] && return 2; echo "CALL $*"; }\n'
            'pkill() { :; }\n')
    script = ('TIMERS=("a.timer" "bad.timer" "b.timer")\nSERVICES=("a.service")\nDASHBOARD_SERVICE=d.service\n'
              'WEB_SERVICE=w.service\n' + fake + _deploy_function("priv_systemctl") +
              _deploy_function("priv_systemctl_each") + _deploy_function("stop_units") + "stop_units\n"
              'forward_enabled() { echo false; }\n' + _deploy_function("apply_timers") + "apply_timers\n")
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    calls = [ln for ln in out.stdout.splitlines() if ln.startswith("CALL")]
    assert calls == ["CALL stop a.timer", "CALL stop b.timer", "CALL stop a.service", "CALL stop d.service",
                     "CALL stop w.service", "CALL disable --now a.timer", "CALL disable --now b.timer"], calls


# ── #541 follow-up: `--live` also needs the root-owned box identity file to say PROD ────────────────────────────────
def _box_helper(tmp_path: Path, owner_uid: int | None = None) -> tuple[Path, Path, Path]:
    """The sandbox helper with its box identity file moved to ``<root>/boxetc/box`` (its own directory, so the
    directory checks are the box's alone); ``owner_uid`` replaces the box owner constant → (helper, dst, box)."""
    helper, dst, _ = _sandbox_helper(tmp_path / "h")
    boxdir = dst.parent / "boxetc"
    boxdir.mkdir()
    boxdir.chmod(0o755)
    old = f'LIVE_BOX_FILE="{dst.parent / "etc" / "box"}"'
    text = helper.read_text()
    assert text.count(old) == 1
    text = text.replace(old, f'LIVE_BOX_FILE="{boxdir / "box"}"')
    if owner_uid is not None:
        text = text.replace(f"LIVE_BOX_OWNER_UID={os.getuid()}", f"LIVE_BOX_OWNER_UID={owner_uid}")
    helper.write_text(text)
    _arm(dst, box=None)
    return helper, dst, boxdir / "box"


def _write_helper_box(box: Path, content: str = "PROD\n", mode: int = 0o644) -> Path:
    box.write_text(content)
    box.chmod(mode)
    return box


@pytest.mark.parametrize("content", ["PROD\n", "PROD", "PROD  \n", "PROD\n\n"])
def test_a_prod_box_file_lets_live_install(tmp_path, content):
    helper, dst, box = _box_helper(tmp_path)
    _write_helper_box(box, content)
    body = _render(L1, "PROD", live=True)
    r = _run(helper, "install", L1, stdin=body)
    assert r.returncode == 0, r.stderr
    assert (dst / L1).read_text() == body


_BAD_HELPER_BOX = {   # content, file mode, dir mode, the reason that must be named
    "absent": (None, 0o644, 0o755, "no box identity file at"),
    "says DEV (a PROD marker copied to DEV)": ("DEV\n", 0o644, 0o755, "does not say 'PROD'"),
    "extra content on the line": ("PROD DEV\n", 0o644, 0o755, "does not say 'PROD'"),
    "a second line": ("PROD\nDEV\n", 0o644, 0o755, "is not exactly one line"),
    "empty": ("", 0o644, 0o755, "is not exactly one line"),
    "group-writable": ("PROD\n", 0o664, 0o755, "box is group- or other-writable"),
    "other-writable": ("PROD\n", 0o646, 0o755, "box is group- or other-writable"),
    "dir group-writable": ("PROD\n", 0o644, 0o775, "boxetc is group- or other-writable"),
    "owner-only readable": ("PROD\n", 0o600, 0o755, "is not other-readable"),
    "group- but not other-readable": ("PROD\n", 0o640, 0o755, "is not other-readable"),
    "dir not other-searchable": ("PROD\n", 0o644, 0o750, "is not other-searchable"),
}


@pytest.mark.parametrize("case", sorted(_BAD_HELPER_BOX))
def test_live_is_refused_under_a_bad_box_file(tmp_path, case):
    content, fmode, dmode, why = _BAD_HELPER_BOX[case]
    helper, dst, box = _box_helper(tmp_path)
    if content is not None:
        _write_helper_box(box, content, fmode)
    box.parent.chmod(dmode)
    r = _run(helper, "install", L1, stdin=_render(L1, "PROD", live=True))
    assert r.returncode == 2 and "box identity check" in r.stderr and why in r.stderr, r.stderr
    assert not (dst / L1).exists()


def test_live_is_refused_under_a_symlinked_box_file(tmp_path):
    helper, dst, box = _box_helper(tmp_path)
    real = _write_helper_box(tmp_path / "real-box")
    box.symlink_to(real)
    r = _run(helper, "install", L1, stdin=_render(L1, "PROD", live=True))
    assert r.returncode == 2 and "box identity file" in r.stderr and "is a symlink" in r.stderr, r.stderr


def test_live_is_refused_when_the_box_file_is_a_directory(tmp_path):
    helper, dst, box = _box_helper(tmp_path)
    box.mkdir()
    r = _run(helper, "install", L1, stdin=_render(L1, "PROD", live=True))
    assert r.returncode == 2 and "not a regular file" in r.stderr, r.stderr


def test_live_is_refused_when_the_box_files_directory_is_a_symlink(tmp_path):
    helper, dst, box = _box_helper(tmp_path)
    real = tmp_path / "real-boxetc"
    real.mkdir(mode=0o755)
    _write_helper_box(real / "box")
    box.parent.rmdir()
    box.parent.symlink_to(real)
    r = _run(helper, "install", L1, stdin=_render(L1, "PROD", live=True))
    assert r.returncode == 2 and "box identity file's directory" in r.stderr and "symlink" in r.stderr, r.stderr


def test_live_is_refused_when_the_box_file_is_not_owned_by_the_owner_uid(tmp_path):
    helper, dst, box = _box_helper(tmp_path, owner_uid=0 if os.getuid() != 0 else 1)
    _write_helper_box(box)
    r = _run(helper, "install", L1, stdin=_render(L1, "PROD", live=True))
    assert r.returncode == 2 and "box identity check" in r.stderr and "owned by uid" in r.stderr, r.stderr


def test_the_box_file_never_matters_without_live(tmp_path):
    helper, dst, box = _box_helper(tmp_path)
    _write_helper_box(box, "DEV\n")
    assert _run(helper, "install", L1, stdin=_render(L1, "PROD")).returncode == 0
    assert _run(helper, "install", L1, stdin=_render(L1, "DEV")).returncode == 0


def test_the_helper_box_constants_are_root_and_the_fixed_path():
    text = HELPER.read_text()
    assert text.count('\nLIVE_BOX_FILE="/etc/dramatic-options/box"\n') == 1
    assert text.count("\nLIVE_BOX_OWNER_UID=0\n") == 1
