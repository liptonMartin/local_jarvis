"""Non-blocking Escape detection for the focused Windows terminal."""

from __future__ import annotations

import os
import sys
from typing import Callable


class EscapeKey:
    def __init__(self, poll: Callable[[], bool] | None = None):
        self._poll = poll

    def pressed(self) -> bool:
        if self._poll is not None:
            return bool(self._poll())
        if os.name != "nt" or not sys.stdin.isatty():
            return False
        try:
            import msvcrt
        except ImportError:
            return False
        try:
            while msvcrt.kbhit():
                if msvcrt.getwch() == "\x1b":
                    return True
        except OSError:
            return False
        return False
