"""The sign of progress of a slow command."""
from __future__ import annotations

import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager

PROGRESS_DELAY_SECONDS = 3


@contextmanager
def progress(text: str) -> Iterator[None]:
    """Print text to stderr once when the block runs longer than PROGRESS_DELAY_SECONDS."""
    timer = threading.Timer(PROGRESS_DELAY_SECONDS, print, (text,), {"file": sys.stderr, "flush": True})
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
