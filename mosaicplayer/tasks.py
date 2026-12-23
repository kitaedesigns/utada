"""File tasks (copying, moving) the app runs in the background.

``TaskCard`` shows the running one at the bottom right, above the footer: what
it does, which file, how far along, Cancel, and a button that minimizes it into
the footer's Tasks button. ``Task`` is one entry in the session's list, which
the Tasks button opens (the running task first, then the finished ones).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QToolButton, QVBoxLayout)

from . import theme

RUNNING, DONE, FAILED, CANCELLED = "running", "done", "failed", "cancelled"
KEEP = 10  # finished tasks kept in the list


@dataclass
class Task:
    verb: str  # "Copying", "Moving"
    count: int  # files
    index: int = 0  # the file being worked on
    name: str = ""
    fraction: float = 0.0
    state: str = RUNNING
    summary: str = ""  # when finished: what happened
    started: float = field(default_factory=time.monotonic)
    cancel: object = None  # callable, while running

    def line(self) -> str:
        """One line for the Tasks list."""
        if self.state == RUNNING:
            what = (f"{self.verb} {self.index + 1} of {self.count}" if self.count > 1
                    else f"{self.verb} {self.name}")
            return f"{what} — {int(self.fraction * 100)}%"
        return self.summary or {DONE: "Done", FAILED: "Failed", CANCELLED: "Cancelled"}[self.state]


class TaskCard(QFrame):
    """The running task, at the bottom right (minimize: into the footer)."""

    minimize_clicked = Signal()
    cancel_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("taskcard")
        self.setStyleSheet(
            f"#taskcard {{ background: {theme.RAISED}; border: 1px solid {theme.BORDER}; "
            "border-radius: 10px; }"
            f"#taskcard QLabel {{ background: transparent; color: {theme.TEXT}; }}"
            f"#taskcard QLabel#taskname {{ color: {theme.MUTED}; }}"
            "#taskcard QProgressBar { background: rgba(255,255,255,0.12); border: none; "
            "border-radius: 2px; max-height: 4px; }"
            f"#taskcard QProgressBar::chunk {{ background: {theme.ACCENT}; border-radius: 2px; }}")
        self.setFixedWidth(320)
        col = QVBoxLayout(self)
        col.setContentsMargins(14, 10, 10, 12)
        col.setSpacing(6)
        head = QHBoxLayout()
        self.title = QLabel("")
        bold = self.title.font()
        bold.setBold(True)
        self.title.setFont(bold)
        head.addWidget(self.title, 1)
        self.minimize_button = QToolButton()
        self.minimize_button.setIcon(theme.icon("chevron-down", theme.MUTED))
        self.minimize_button.setToolTip("Minimize into the footer (Tasks)")
        self.minimize_button.setAutoRaise(True)
        self.minimize_button.clicked.connect(self.minimize_clicked)
        head.addWidget(self.minimize_button)
        col.addLayout(head)
        self.name = QLabel("", objectName="taskname")
        self.name.setTextFormat(Qt.PlainText)  # file names may hold "<" or "&"
        col.addWidget(self.name)
        row = QHBoxLayout()
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        row.addWidget(self.bar, 1)
        self.percent = QLabel("0%")
        row.addWidget(self.percent)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel_clicked)
        row.addWidget(self.cancel_button)
        col.addLayout(row)
        self.hide()

    def show_task(self, task: Task, more: int = 0):
        """``more``: other tasks running at the same time (the Tasks list has them)."""
        title = (f"{task.verb} {task.index + 1} of {task.count}" if task.count > 1
                 else task.verb)
        self.title.setText(title + (f"  (+{more} more)" if more else ""))
        width = self.width() - 28
        self.name.setText(self.name.fontMetrics().elidedText(task.name, Qt.ElideMiddle, width))
        self.bar.setValue(round(task.fraction * 1000))
        self.percent.setText(f"{int(task.fraction * 100)}%")
        self.adjustSize()
