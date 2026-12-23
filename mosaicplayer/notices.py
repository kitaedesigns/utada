"""Notifications: every notice the app shows (``MainWindow.toast``) also goes
into a list that the footer's bell opens. A notice stays there until you close
it (its ✕, or Clear all); its button (Undo, Cancel…) works from the list too.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QScrollArea, QToolButton, QVBoxLayout, QWidget)

from . import theme

KEEP = 50  # notices kept in the list


@dataclass
class Notice:
    text: str
    action: tuple[str, object] | None = None  # (button text, callback)
    at: float = field(default_factory=time.time)
    valid: object = None  # () -> bool: whether the button still does what it says
    fraction: float | None = None  # work in progress (a clip being cut): its bar

    def can_act(self) -> bool:
        return self.action is not None and (self.valid is None or bool(self.valid()))

    def when(self) -> str:
        return time.strftime("%H:%M", time.localtime(self.at))


class NoticePanel(QFrame):
    """The bell's list: newest first, each with its button and a ✕."""

    closed_one = Signal(object)  # the Notice
    clear_all = Signal()
    acted = Signal(object)  # the Notice whose button was pressed

    def __init__(self, notices: list[Notice], parent=None):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("noticepanel")
        self.setStyleSheet(
            f"#noticepanel {{ background: {theme.RAISED}; border: 1px solid {theme.BORDER}; "
            "border-radius: 10px; }"
            "#noticepanel QLabel { background: transparent; }"
            f"#noticepanel QLabel#noticewhen {{ color: {theme.MUTED}; }}"
            f"#noticepanel QWidget#noticerow {{ border-bottom: 1px solid {theme.BORDER}; }}"
            "#noticepanel QProgressBar { background: rgba(255,255,255,0.12); border: none; "
            "border-radius: 2px; max-height: 4px; }"
            f"#noticepanel QProgressBar::chunk {{ background: {theme.ACCENT}; "
            "border-radius: 2px; }")
        self.setFixedWidth(360)
        col = QVBoxLayout(self)
        col.setContentsMargins(12, 10, 8, 10)
        col.setSpacing(6)
        head = QHBoxLayout()
        title = QLabel("Notifications")
        bold = title.font()
        bold.setBold(True)
        title.setFont(bold)
        head.addWidget(title, 1)
        self.clear_button = QPushButton("Clear all")
        self.clear_button.setEnabled(bool(notices))
        self.clear_button.clicked.connect(self._clear)
        head.addWidget(self.clear_button)
        col.addLayout(head)
        body = QWidget()
        self.rows = QVBoxLayout(body)
        self.rows.setContentsMargins(0, 0, 4, 0)
        self.rows.setSpacing(2)
        self.row_widgets: dict[int, QWidget] = {}
        self._live: dict[int, tuple] = {}  # id(notice): (its text, its bar, its button)
        for n in notices:
            self._add_row(n)
        if not notices:
            empty = QLabel("Nothing new")
            empty.setObjectName("noticewhen")
            self.rows.addWidget(empty)
        self.rows.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setMaximumHeight(380)
        scroll.setMinimumHeight(min(380, 30 + 54 * len(notices)))
        col.addWidget(scroll)

    def _add_row(self, n: Notice, at: int | None = None):
        row = QWidget(objectName="noticerow")
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 4, 0, 6)
        line.setSpacing(6)
        text = QLabel(n.text)
        text.setTextFormat(Qt.PlainText)  # file names may hold "<" or "&"
        text.setWordWrap(True)
        when = QLabel(n.when(), objectName="noticewhen")
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(text)
        bar = QProgressBar()
        bar.setRange(0, 1000)
        bar.setTextVisible(False)
        bar.setVisible(n.fraction is not None)
        bar.setValue(round((n.fraction or 0) * 1000))
        words.addWidget(bar)
        words.addWidget(when)
        line.addLayout(words, 1)
        act = None
        if n.can_act():  # (an old Undo whose step isn't the last one any more: no button)
            act = QPushButton(n.action[0])
            act.clicked.connect(lambda _=False, n=n: (self.acted.emit(n), self._close(n)))
            line.addWidget(act, 0, Qt.AlignTop)
        self._live[id(n)] = (text, bar, act)
        close = QToolButton()
        close.setIcon(theme.icon("x", theme.MUTED))
        close.setAutoRaise(True)
        close.setToolTip("Close")
        close.clicked.connect(lambda _=False, n=n: self._close(n))
        line.addWidget(close, 0, Qt.AlignTop)
        if at is None:
            self.rows.addWidget(row)
        else:
            self.rows.insertWidget(at, row)
        self.row_widgets[id(n)] = row

    def add(self, n: Notice):
        """A new notice while the list is open: at the top."""
        if id(n) not in self.row_widgets:
            self._add_row(n, 0)
            self.clear_button.setEnabled(True)

    def refresh(self, n: Notice):
        """A notice changed while the list is open (its progress, its text)."""
        live = self._live.get(id(n))
        if live is None:
            return
        text, bar, act = live
        text.setText(n.text)
        bar.setVisible(n.fraction is not None)
        bar.setValue(round((n.fraction or 0) * 1000))
        if act is not None:
            act.setVisible(n.can_act())

    def drop(self, n: Notice):
        """A notice the app took back (a finished clip's progress): its row goes."""
        row = self.row_widgets.pop(id(n), None)
        self._live.pop(id(n), None)
        if row is not None:
            row.hide()
            row.deleteLater()
        self.clear_button.setEnabled(bool(self.row_widgets))

    def _close(self, n: Notice):
        self._live.pop(id(n), None)
        row = self.row_widgets.pop(id(n), None)
        if row is not None:
            row.hide()
            row.deleteLater()
        self.closed_one.emit(n)
        self.clear_button.setEnabled(bool(self.row_widgets))

    def _clear(self):
        self.clear_all.emit()
        self.close()
