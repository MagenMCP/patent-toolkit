"""NEW (adapted from the old contests-not-tracked test): private directories are git-ignored and nothing in them is
tracked, so downloaded mirrors, databases and real documents are never committed."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PRIVATE = ["data", "contests", "incoming", "build", "mirrors"]

pytestmark = pytest.mark.skipif(shutil.which("git") is None or not (REPO_ROOT / ".git").exists(),
                                reason="not a git checkout")


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False)


@pytest.mark.parametrize("name", PRIVATE)
def test_nothing_under_a_private_directory_is_tracked(name):
    result = _git("ls-files", "--", name)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == [], f"{name}/ must not be tracked"


@pytest.mark.parametrize("name", PRIVATE)
def test_a_private_directory_is_gitignored(name):
    assert _git("check-ignore", "-q", f"{name}/some/file.txt").returncode == 0, f"{name}/ must be in .gitignore"
