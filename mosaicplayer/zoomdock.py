"""The zoom dock: while a video is zoomed in, a small bar at the top centre of
the wall or Browse's preview with a zoom slider (−, the slider, +, the zoom
in percent) and Reset. It drives the canvas's last zoomed tile."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QToolButton

from . import theme
from . import zoom as zoommath

SCALE = 100  # slider steps per log2 unit of zoom
MARGIN = 10  # px from the top of the viewport


def percent(zoom: float) -> str:
    return f"{round(2.0 ** zoom * 100)} %"


class ZoomDock(QFrame):
    zoom_set = Signal(float)  # the zoom asked for (log2: 0 = fit)
    reset = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("zoomdock")
        self.setCursor(Qt.ArrowCursor)
        self.setStyleSheet(
            "QFrame#zoomdock { background: rgba(24,24,26,0.88);"
            f" border: 1px solid {theme.BORDER}; border-radius: 10px; }}"
            f"QFrame#zoomdock QLabel {{ color: {theme.TEXT}; font-size: 12px; }}"
            "QFrame#zoomdock QToolButton { border: none; padding: 0 4px; font-size: 15px; }"
            "QFrame#zoomdock QPushButton { padding: 2px 10px; min-height: 16px; }")
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 4, 6, 4)
        row.setSpacing(6)
        self.out_button = QToolButton(text="−", toolTip="Zoom out")
        self.in_button = QToolButton(text="+", toolTip="Zoom in")
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, int(zoommath.ZOOM_MAX * SCALE))
        self.slider.setFixedWidth(160)
        self.slider.setToolTip("Zoom")
        self.label = QLabel(percent(0.0))
        self.label.setFixedWidth(self.label.fontMetrics().horizontalAdvance("800 %") + 6)
        self.label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.reset_button = QPushButton("Reset", toolTip="Back to the whole picture (0)")
        for w in (self.out_button, self.slider, self.in_button, self.label, self.reset_button):
            w.setFocusPolicy(Qt.NoFocus)  # the keys stay with the window
            row.addWidget(w)
        self.slider.valueChanged.connect(lambda v: self.zoom_set.emit(v / SCALE))
        self.out_button.clicked.connect(
            lambda: self.zoom_set.emit(max(0.0, self.zoom() - zoommath.KEY_STEP)))
        self.in_button.clicked.connect(
            lambda: self.zoom_set.emit(min(zoommath.ZOOM_MAX, self.zoom() + zoommath.KEY_STEP)))
        self.reset_button.clicked.connect(self.reset.emit)
        self.adjustSize()
        self.hide()

    def zoom(self) -> float:
        return self.slider.value() / SCALE

    def set_zoom(self, zoom: float):
        """Show ``zoom`` (from the tile) without asking for it again."""
        self.slider.blockSignals(True)
        self.slider.setValue(round(zoom * SCALE))
        self.slider.blockSignals(False)
        self.label.setText(percent(zoom))

    def place(self, width: int):
        """At the top centre of a viewport ``width`` wide."""
        self.adjustSize()
        self.move(max(0, (width - self.width()) // 2), MARGIN)
