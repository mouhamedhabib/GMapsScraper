"""Process-scoped serialization for guarded registry release wrappers."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from typing import Iterator


class ProductionReleaseLockError(RuntimeError):
    """The registry's guarded release lock is already held or unsafe."""


@dataclass(frozen=True)
class ProductionReleaseLock:
    registry: Path
    path: Path
    owner: str


def production_release_lock_path(registry_path: str | Path) -> Path:
    """Derive one stable adjacent lock path from the resolved registry path."""
    registry = Path(registry_path).expanduser().resolve()
    digest = sha256(str(registry).encode("utf-8")).hexdigest()[:16]
    return registry.parent / f".{registry.name}.{digest}.production-release.lock"


@contextmanager
def production_release_lock(
    registry_path: str | Path,
    *,
    owner: str,
) -> Iterator[ProductionReleaseLock]:
    """Acquire a non-blocking kernel lock; process death releases ownership."""
    if not owner.strip():
        raise ValueError("production release lock owner must not be empty")
    registry = Path(registry_path).expanduser().resolve()
    lock_path = production_release_lock_path(registry)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_RDWR | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(lock_path, flags, 0o600)
    except OSError as error:
        raise ProductionReleaseLockError(
            f"Cannot open production release lock {lock_path}: {error}"
        ) from error
    acquired = False
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ProductionReleaseLockError(
                f"Production release lock is not a regular file: {lock_path}"
            )
        os.fchmod(descriptor, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ProductionReleaseLockError(
                f"Another guarded release owns the registry lock: {registry}"
            ) from error
        acquired = True
        record = {
            "format": "production-release-lock-v1",
            "owner": owner,
            "pid": os.getpid(),
            "registry": str(registry),
            "acquired_at": datetime.now(timezone.utc).isoformat(),
        }
        payload = (json.dumps(record, sort_keys=True) + "\n").encode("utf-8")
        os.ftruncate(descriptor, 0)
        os.lseek(descriptor, 0, os.SEEK_SET)
        os.write(descriptor, payload)
        os.fsync(descriptor)
        yield ProductionReleaseLock(registry, lock_path, owner)
    finally:
        if acquired:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)
