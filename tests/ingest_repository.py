"""A small repository for the ingest tests to be about, and Git run as a person would."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ENVIRONMENT = {
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "PATH": os.environ["PATH"],
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.test",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.test",
}  # fmt: skip


def run(root: Path, *asked: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *asked],
        env=ENVIRONMENT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def make_repository(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    (root / "billing" / "tests").mkdir(parents=True)
    (root / "web").mkdir()
    (root / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.2\n")
    (root / "billing" / "tests" / "test_vat.py").write_text("def test_vat():\n    pass\n")
    (root / "web" / "app.ts").write_text("export const app = 1;\n")
    (root / "pyproject.toml").write_text("[project]\nname = 'shop'\n")
    (root / "README.md").write_text("# Shop\n")
    (root / "logo.png").write_bytes(b"\x89PNG\x00\x00binary")
    (root / "run").write_text("#!/usr/bin/env python\nprint('hi')\n")
    (root / ".gitignore").write_text(".env\nbuild/\n")
    os.symlink("/etc/passwd", root / "escape")
    run(tmp_path, "init", "-q", "-b", "main", str(root))
    run(root, "add", "-A")
    run(root, "commit", "-q", "-m", "first")
    return root
