"""Helpers for reading and updating the `.env` file behind runtime settings."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

_MASK_PREFIX = 3
_MASK_SUFFIX = 4


def mask_secret(value: str | None) -> str | None:
    """Return a display-only hint such as ``sk-••••3f9a`` without leaking the secret."""

    if not value:
        return None
    text = value.strip()
    if len(text) <= _MASK_PREFIX + _MASK_SUFFIX:
        return "••••"
    return f"{text[:_MASK_PREFIX]}••••{text[-_MASK_SUFFIX:]}"


def read_env_values(path: Path) -> dict[str, str]:
    """Parse the file into an upper-cased key map, ignoring comments and blanks."""

    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        values[key.strip().upper()] = value.strip().strip('"').strip("'")
    return values


def update_env_file(path: Path, updates: dict[str, str | None]) -> None:
    """Rewrite only the given keys so comments, ordering and other entries survive.

    ``None`` means "keep whatever is already there"; the file is replaced atomically
    so a crash never leaves a half-written config behind.
    """

    pending = {key.upper(): value for key, value in updates.items() if value is not None}
    if not pending:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    written: set[str] = set()
    result: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            result.append(raw)
            continue
        key = stripped.partition("=")[0].strip().upper()
        if key in pending:
            result.append(f"{key}={pending[key]}")
            written.add(key)
        else:
            result.append(raw)
    for key, value in pending.items():
        if key not in written:
            result.append(f"{key}={value}")

    descriptor, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=".env-", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(result) + "\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


__all__ = ["mask_secret", "read_env_values", "update_env_file"]
