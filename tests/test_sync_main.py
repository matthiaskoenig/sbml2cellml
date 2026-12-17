"""Exercise the release workflow against a local Git remote."""

import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform == "win32", reason="The release job runs in Bash")
@pytest.mark.parametrize("diverged", [False, True])
def test_sync_main(tmp_path: Path, diverged: bool) -> None:
    """Preserve linear history, ignore retries and reject unexpected files."""
    script = Path(__file__).resolve().parents[1] / "scripts" / "sync_main.sh"

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-b", "develop")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.org")
    git("init", "--bare", "remote.git")
    git("remote", "add", "origin", str(tmp_path / "remote.git"))
    version = tmp_path / "version"
    version.write_text("1")
    git("add", "version")
    git("commit", "-m", "First release")
    git("tag", "1.0.0")
    git("switch", "-c", "main")
    if diverged:
        git("commit", "--allow-empty", "-m", "Separate main history")
    git("push", "origin", "main")
    git("switch", "develop")
    version.write_text("2")
    git("commit", "-am", "Second release")
    git("tag", "2.0.0")
    git("switch", "--detach", "2.0.0")

    subprocess.run(["bash", script], cwd=tmp_path, check=True)
    git("fetch", "origin")
    synced = git("rev-parse", "origin/main")
    assert git("rev-parse", "origin/main^") == git("rev-parse", "main")
    assert git("rev-parse", "origin/main^{tree}") == git("rev-parse", "HEAD^{tree}")
    assert (synced == git("rev-parse", "HEAD")) is not diverged
    subprocess.run(["bash", script], cwd=tmp_path, check=True)
    assert git("ls-remote", "origin", "refs/heads/main").split()[0] == synced

    git("switch", "-c", "unexpected", "origin/main")
    version.write_text("unexpected")
    git("commit", "-am", "Independent change")
    git("push", "origin", "HEAD:main")
    git("switch", "--detach", "2.0.0")
    assert subprocess.run(["bash", script], cwd=tmp_path).returncode == 1
    assert git("ls-remote", "origin", "refs/heads/main").split()[0] == git(
        "rev-parse", "unexpected"
    )
