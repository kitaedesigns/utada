"""One undo history for the wall (plan 2.10, 2.11): removing tiles, clearing the
wall and (later) moving files are each one step. Ctrl+Z undoes the newest step
of any kind; Ctrl+Shift+Z redoes it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

LIMIT = 50  # the plan asks for at least 20


@dataclass
class Step:
    label: str  # "Removed clip.mp4", shown in the menu and the notices
    undo: Callable[[], object]
    redo: Callable[[], object]


class UndoStack:
    def __init__(self, limit: int = LIMIT):
        self.limit = limit
        self._done: list[Step] = []
        self._undone: list[Step] = []

    def push(self, step: Step) -> None:
        """A new action: it can be undone, and nothing undone before can be redone."""
        self._done.append(step)
        del self._done[:-self.limit]
        self._undone.clear()

    def undo(self) -> Step | None:
        if not self._done:
            return None
        step = self._done.pop()
        step.undo()
        self._undone.append(step)
        return step

    def redo(self) -> Step | None:
        if not self._undone:
            return None
        step = self._undone.pop()
        step.redo()
        self._done.append(step)
        return step

    def last(self) -> Step | None:
        """The step Undo would undo now."""
        return self._done[-1] if self._done else None

    def can_undo(self) -> bool:
        return bool(self._done)

    def can_redo(self) -> bool:
        return bool(self._undone)

    def undo_label(self) -> str:
        return self._done[-1].label if self._done else ""

    def redo_label(self) -> str:
        return self._undone[-1].label if self._undone else ""

    def clear(self) -> None:
        self._done.clear()
        self._undone.clear()
