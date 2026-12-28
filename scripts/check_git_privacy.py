#!/usr/bin/env python3
"""Reject private email in staged files, Git identities, messages and outgoing history."""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote_to_bytes

EMAIL = re.compile(rb"[\w.%+!-]{1,128}@(?:[\w-]+\.)+[a-z]{2,}", re.IGNORECASE)
NOREPLY = re.compile(rb"(?:[\w.+-]+@users\.noreply\.github\.com|noreply@github\.com)", re.IGNORECASE)
# The upstream copyright in the reviewed pySerial notice must remain intact.
COPYRIGHT_SHA256 = "ccb32ecaca09db3c39cf98166fb538fc7aaab59e05c8c71056199d039e9f2ef1"


class PrivacyError(Exception):
    """Only fixed messages and Git object identifiers may reach the console."""


def private_email(data: bytes) -> bool:
    """Allow GitHub aliases and reserved fixture addresses only."""
    if b"@" not in data and b"%40" not in data:
        return False
    plain = unquote_to_bytes(data) if b"%40" in data else data
    plain = plain.replace(b"\0", b"")
    for match in EMAIL.finditer(plain):
        address = match[0].lower()
        if NOREPLY.fullmatch(address) or address.endswith((b".invalid", b"@example.com", b"@wallbox.local")):
            continue
        start = plain.rfind(b"\n", 0, match.start()) + 1
        line = plain[start:].partition(b"\n")[0].removesuffix(b"\r")
        if hashlib.sha256(line).hexdigest() != COPYRIGHT_SHA256:
            return True
    return False


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", "--no-replace-objects", *args], stderr=subprocess.DEVNULL).strip()


def check_history(tips: list[str]) -> None:
    """Scan raw objects, including tag annotations, filenames and deleted files."""
    if not tips:
        return
    if git("rev-parse", "--is-shallow-repository") != b"false":
        raise PrivacyError("complete Git history required")
    ids = git("rev-list", "--objects", "--no-object-names", *tips, "--").splitlines()
    with subprocess.Popen(
        ["git", "--no-replace-objects", "cat-file", "--batch"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    ) as proc:
        if not proc.stdin or not proc.stdout:
            raise PrivacyError("Git pipes unavailable")
        for oid in ids:
            proc.stdin.write(oid + b"\n")
            proc.stdin.flush()
            _, kind, size = proc.stdout.readline().split()
            if int(size) > 25 * 1024**2:
                raise PrivacyError("oversized Git object")
            data = proc.stdout.read(int(size))
            if proc.stdout.read(1) != b"\n":
                raise PrivacyError("incomplete Git object")
            if private_email(data):
                raise PrivacyError(f"private email in {kind.decode()} {oid[:12].decode()}")
        proc.stdin.close()
        if proc.wait():
            raise PrivacyError("incomplete Git history")


def main() -> int:
    try:
        mode = Path(sys.argv[0]).name
        if mode in {"commit-msg", "pre-commit", "pre-merge-commit", "applypatch-msg"}:
            for field in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
                identity = git("var", field)
                if private_email(identity) or not NOREPLY.fullmatch(identity.split(b"<")[-1].split(b">")[0]):
                    raise PrivacyError("use a GitHub noreply identity")
            if mode.endswith("-msg"):
                if private_email(Path(sys.argv[1]).read_bytes()):
                    raise PrivacyError("private email in commit message")
            else:
                check_history([git("write-tree").decode()])
        elif mode == "pre-push":
            tips = []
            for line in sys.stdin:
                _, oid, remote, _ = line.split()
                if int(oid, 16):
                    if private_email(remote.encode()):
                        raise PrivacyError("private email in reference name")
                    tips.append(oid)
            check_history(tips)
        else:
            check_history(sys.argv[1:] or ["HEAD"])
    except PrivacyError as err:
        sys.stderr.write(f"Privacy check failed ({err}).\n")
        return 1
    except (IndexError, OSError, ValueError, subprocess.SubprocessError):
        sys.stderr.write("Privacy check failed (could not verify Git objects).\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
