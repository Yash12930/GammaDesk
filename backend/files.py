"""The app's small state files (JSON). A save is written beside the file and swapped in, so a crash can't leave half a
file; one that can't be read is kept as <name>.corrupt-<n>, never written over."""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("files")


def read_json(path: Path, kind: type) -> Any:
    """The file's content, None if there is none (or it was unreadable: it is then set aside). kind: list or dict.
    OSError if the file is there but can't be opened or set aside: what is in it must not be taken for empty."""
    if not path.exists():
        return None
    raw = _retry(path.read_bytes)
    try:
        out = json.loads(raw.decode("utf-8"))
        if not isinstance(out, kind):
            raise ValueError(f"not a {kind.__name__}")
        return out
    except ValueError as e:
        n = 1
        while (aside := path.with_name(f"{path.name}.corrupt-{n}")).exists():
            n += 1
        _retry(lambda: os.replace(path, aside))
        log.error("%s was unreadable (%s); kept as %s", path, e, aside.name)
        return None


def write_json(path: Path, data: Any, indent: int | None = 1) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=indent), encoding="utf-8")
    _retry(lambda: os.replace(tmp, path))


def _retry(fn):
    """Windows refuses while another program (a backup, a virus scanner) has the file open."""
    for n in range(5):
        try:
            return fn()
        except PermissionError:
            if n == 4:
                raise
            time.sleep(0.05)
