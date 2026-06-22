from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any


RETRYABLE_WINERRORS = {5, 32, 33}


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """Write text with best-effort atomic replace and NAS-friendly retries."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding=encoding)
    last_error: OSError | None = None

    for attempt in range(6):
        try:
            os.replace(tmp, path)
            return
        except OSError as exc:
            winerror = getattr(exc, "winerror", None)
            if not isinstance(exc, PermissionError) and winerror not in RETRYABLE_WINERRORS:
                raise
            last_error = exc
            if attempt < 5:
                time.sleep(0.2 * (2**attempt))

    try:
        path.write_text(text, encoding=encoding)
        tmp.unlink(missing_ok=True)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        if last_error is not None:
            raise last_error
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def read_text_utf8(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def read_json(path: Path) -> Any:
    return json.loads(read_text_utf8(path))
