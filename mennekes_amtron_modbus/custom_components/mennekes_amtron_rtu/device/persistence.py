"""Bounded file reads, atomic writes and cancellation-safe storage operations."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from collections.abc import Awaitable
from pathlib import Path
from typing import Any


class StorageCommitUncertainError(OSError):
    """The new file is visible, but its directory sync was not confirmed."""


class StorageStateUnknownError(OSError):
    """A failed save could not be read back to determine the visible state."""


async def finish_storage_operation(save: Awaitable[None]) -> None:
    """Shield lock acquisition and storage, including repeated cancellation."""
    task = asyncio.ensure_future(save)
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
        task.result()
        raise


def read_json_file(path: Path, limit: int, what: str) -> tuple[bytes, dict[str, Any]]:
    """Read one bounded object, retaining its exact bytes for unchanged-save checks."""
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"saved {what} exceeds size limit")
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as err:
        raise ValueError(f"invalid {what} JSON") from err
    if not isinstance(payload, dict):
        raise ValueError(f"invalid saved {what} format")
    return raw, payload


def replace_file(path: Path, payload: bytes, *, prefix: str) -> None:
    """Replace a private file atomically through a same-directory temporary.

    Raises StorageCommitUncertainError when the new file is visible but the
    directory sync that makes it durable failed.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=prefix, dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
        try:
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError as err:
            raise StorageCommitUncertainError(f"{path.name} replaced but directory sync failed") from err
    finally:
        temporary.unlink(missing_ok=True)
