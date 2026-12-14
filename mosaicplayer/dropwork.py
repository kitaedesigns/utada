"""What a drop sets off runs after Windows' drag-and-drop has finished.

Windows delivers a drop from inside its own drag loop (``DoDragDrop`` in
ole32). Closing a video player, moving files or relisting the library in
there crashed the app in ole32.dll (seen 2026-12-14 when dropping files on a
folder). So a drop only records what to do: ``later`` runs it once the app's
own drag (``dragging``) has returned, or straight after the drop for a drag
from another program (Explorer's loop runs in Explorer's process).
"""

from __future__ import annotations

from contextlib import contextmanager

from PySide6.QtCore import QTimer

_active = 0
_pending: list = []


def later(work) -> None:
    """Run ``work()`` after the drag that is delivering this drop is over."""
    if _active:
        _pending.append(work)
    else:
        QTimer.singleShot(0, work)


@contextmanager
def dragging():
    """Around the app's own ``QDrag.exec``: drops it delivers wait until it returns."""
    global _active
    _active += 1
    try:
        yield
    finally:
        _active -= 1
        if not _active:
            work, _pending[:] = list(_pending), []
            for w in work:
                QTimer.singleShot(0, w)
