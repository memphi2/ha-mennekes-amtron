"""One release-version policy for the integration and Supervisor app."""

from __future__ import annotations

import re

CATALOG_BRANCH = "apps"
DEFAULT_REPOSITORY = "memphi2/ha-mennekes-amtron"
VERSION_PATTERN = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"


def validate_version(value: str) -> str:
    """Allow canonical stable versions only."""
    if not re.fullmatch(VERSION_PATTERN, value):
        raise ValueError("expected X.Y.Z")
    return value


def validate_tag(tag: str) -> None:
    """Require a stable release tag."""
    if not tag.startswith("v"):
        raise ValueError("release tag must start with v")
    validate_version(tag[1:])
