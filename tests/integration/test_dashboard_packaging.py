"""Slice 7, step 1: the dashboard is an extra. The wheel carries its pages and script;
Relay installed without the extra starts, and says how to get the dashboard; installed
with it, the application is importable from the wheel alone (D-25)."""

from __future__ import annotations

import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def run(*command: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, check=False, cwd=cwd, capture_output=True, text=True, timeout=600
    )


@pytest.mark.timeout(900)
def test_the_wheel_carries_the_dashboard_and_relay_runs_without_its_extra(tmp_path: Path) -> None:
    built = run("uv", "build", "--wheel", "-o", str(tmp_path / "dist"), cwd=ROOT)
    assert built.returncode == 0, built.stderr
    [wheel] = (tmp_path / "dist").glob("relay-*.whl")
    names = zipfile.ZipFile(wheel).namelist()
    for carried in (
        "relay/dashboard/templates/base.html",
        "relay/dashboard/templates/roadmap.html",
        "relay/dashboard/templates/ledger.html",
        "relay/dashboard/templates/login.html",
        "relay/dashboard/static/ledger.js",
        "relay/dashboard/static/style.css",
    ):
        assert carried in names, carried

    bare, whole = tmp_path / "bare", tmp_path / "whole"
    for environment, wanted in ((bare, str(wheel)), (whole, f"{wheel}[dashboard]")):
        assert run("uv", "venv", "-q", str(environment)).returncode == 0
        installed = run(
            "uv", "pip", "install", "-q", "--python", str(environment / "bin" / "python"), wanted
        )
        assert installed.returncode == 0, installed.stderr

    # Without the extra: Relay starts, and the dashboard says what it needs.
    assert run(str(bare / "bin" / "relay"), "--help").returncode == 0
    missing = run(str(bare / "bin" / "python"), "-c", "import starlette")
    assert missing.returncode != 0
    without = run(str(bare / "bin" / "relay"), "dashboard")
    assert without.returncode == 1 and "relay[dashboard]" in without.stderr

    # With it: the application, its pages and its script load from the installed wheel.
    loaded = run(
        str(whole / "bin" / "python"),
        "-c",
        "from pathlib import Path; import relay.dashboard.app as a; "
        "from relay.dashboard import access; "
        "how = access.settle(bind=None, port=8787, public_origin=None, token=None, "
        "require_token=False); a.create(None, 'p', how); "
        "print((Path(a.__file__).parent / 'static' / 'ledger.js').is_file(), "
        "'site-packages' in a.__file__)",
    )
    assert loaded.stdout.strip() == "True True", loaded.stderr
    refused = run(str(whole / "bin" / "relay"), "dashboard", "--bind", "0.0.0.0")
    assert refused.returncode == 1 and "binds to loopback only" in refused.stderr
