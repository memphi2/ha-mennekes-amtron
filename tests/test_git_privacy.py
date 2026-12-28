"""Exercise the actual Git hook entry points in disposable repositories."""

import shutil
import subprocess
from pathlib import Path

from scripts.check_git_privacy import private_email

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check_git_privacy.py"
PRIVATE = "fixture" + "@" + "mail.test"
ALIAS = "123+tester@users.noreply.github.com"


def test_notice_exception_only_covers_the_reviewed_copyright_line():
    notice = (SCRIPT.parents[1] / "modbus_service/THIRD_PARTY_NOTICES.txt").read_bytes()
    assert not private_email(notice)
    assert not private_email(notice + b"\n")
    assert private_email(notice + PRIVATE.encode())
    assert private_email(notice.replace(b"Copyright", b"Edited"))
    assert private_email(PRIVATE.replace("@", "%40").encode())
    assert private_email(PRIVATE.encode("utf-16"))
    assert not private_email(ALIAS.encode())


def test_git_hooks_block_identity_text_files_and_old_commits(tmp_path, monkeypatch):
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(key, raising=False)

    def run(*args, rejected=False, stdin=None):
        result = subprocess.run(args, cwd=tmp_path, capture_output=True, input=stdin, text=True, check=False)
        if rejected:
            assert result.returncode != 0
            assert "Privacy check failed" in result.stderr
            assert PRIVATE not in result.stderr
        else:
            assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    run("git", "init", "-q")
    hooks = tmp_path / ".git/hooks"
    run("git", "config", "core.hooksPath", str(hooks))
    run("git", "config", "user.name", "Tester")
    run("git", "config", "user.email", ALIAS)
    run("git", "config", "commit.gpgsign", "false")
    for hook in ("pre-commit", "commit-msg", "pre-push"):
        shutil.copyfile(SCRIPT, hooks / hook)
        (hooks / hook).chmod(0o755)
    commit = ("git", "commit", "--allow-empty", "-qm")
    with monkeypatch.context() as context:
        context.setenv("GIT_AUTHOR_EMAIL", PRIVATE)
        run(*commit, "blocked", rejected=True)
    run(*commit, f"Co-authored-by: Tester <{PRIVATE}>", rejected=True)
    source = tmp_path / "example"
    source.write_text(PRIVATE)
    run("git", "add", "example")
    source.write_text("clean")
    run(*commit, "staged data", rejected=True)
    run("git", "add", "example")
    run(*commit, "clean")
    push = str(hooks / "pre-push")
    def update():
        return f"refs/heads/main {run('git', 'rev-parse', 'HEAD')} refs/heads/main {'0' * 40}\n"
    run(push, stdin=update())
    run("git", "-c", "tag.gpgSign=false", "tag", "-a", "sample", "-m", PRIVATE)
    run("python3", str(SCRIPT), "refs/tags/sample", rejected=True)
    run(*commit, PRIVATE, "--no-verify")
    run(*commit, "clean tip")
    run(push, stdin=update(), rejected=True)
    run("python3", str(SCRIPT), "HEAD", rejected=True)
