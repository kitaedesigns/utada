"""Notifications: every notice the app shows (``MainWindow.toast``) also goes
into a list that the footer's bell opens. A notice stays there until you close
it (its ✕, or Clear all); its button (Undo, Cancel…) works from the list too.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QToolButton, QVBoxLayout, QWidget)

from . import theme

KEEP = 50  # notices kept in the list


@dataclass
class Notice:
    text: str
    action: tuple[str, object] | None = None  # (button text, callback)
    at: float = field(default_factory=time.time)
    valid: object = None  # () -> bool: whether the button still does what it says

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
            f"#noticepanel QWidget#noticerow {{ border-bottom: 1px solid {theme.BORDER}; }}")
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

    def _add_row(self, n: Notice):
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
        words.addWidget(when)
        line.addLayout(words, 1)
        if n.can_act():  # (an old Undo whose step isn't the last one any more: no button)
            act = QPushButton(n.action[0])
            act.clicked.connect(lambda _=False, n=n: (self.acted.emit(n), self._close(n)))
            line.addWidget(act, 0, Qt.AlignTop)
        close = QToolButton()
        close.setIcon(theme.icon("x", theme.MUTED))
        close.setAutoRaise(True)
        close.setToolTip("Close")
        close.clicked.connect(lambda _=False, n=n: self._close(n))
        line.addWidget(close, 0, Qt.AlignTop)
        self.rows.addWidget(row)
        self.row_widgets[id(n)] = row

    def _close(self, n: Notice):
        row = self.row_widgets.pop(id(n), None)
        if row is not None:
            row.hide()
            row.deleteLater()
        self.closed_one.emit(n)
        self.clear_button.setEnabled(bool(self.row_widgets))

    def _clear(self):
        self.clear_all.emit()
        self.close()
