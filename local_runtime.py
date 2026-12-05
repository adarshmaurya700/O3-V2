"""Constrain configurable application state to this checkout's private directory."""

import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent


def runtime_root() -> Path:
    root = PROJECT_ROOT / ".runtime"
    if root.resolve() != root:
        raise ValueError("The O3 V2 runtime directory must be local to this checkout")
    root.mkdir(exist_ok=True)
    return root


def runtime_path(setting: str, default: str) -> Path:
    root = runtime_root()
    path = (root / (os.getenv(setting) or default)).resolve()
    if root not in path.parents:
        raise ValueError(f"{setting} must point inside the O3 V2 .runtime directory")
    return path


def database_path(filename: str) -> Path:
    path = runtime_path("O3V2_DB", filename)
    for suffix in ("", "-journal", "-wal", "-shm"):
        item = Path(str(path) + suffix)
        if item.resolve() != item or (item.exists() and (not item.is_file() or item.stat().st_nlink != 1)):
            raise ValueError("O3 V2 requires private SQLite files")
    return path
