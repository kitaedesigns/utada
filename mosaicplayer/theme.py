"""The app's one dark look (plan 2.14): palette, style sheet, menus, title bars, icons.

``apply(app)`` runs once, before or after the first window exists. It sets the
Fusion style with a dark palette and one style sheet for every standard widget,
so menus, buttons, fields and scroll bars match the hand-drawn wall and footer
instead of the stock Windows look. Colours follow a neutral "zinc" scale with
the plan's single blue accent; red is only for destructive things.

Every top-level window also gets a dark Windows title bar (DWM), and menus get
rounded, borderless popups.
"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QGuiApplication, QIcon, QImage, QPainter, QPainterPath,
                           QPalette, QPen, QPixmap)
from PySide6.QtWidgets import QApplication, QComboBox, QMenu, QWidget

# --- colours (the plan's dark theme) --------------------------------------------

BG = "#0c0c0e"  # behind everything
PANEL = "#141417"  # side panels, footer
RAISED = "#1b1b1f"  # menus, popups, dialogs' fields
FIELD = "#202025"  # soft fill for inputs and buttons
FIELD_HOVER = "#2a2a30"
BORDER = "#2a2a2f"  # hairlines
TEXT = "#f4f4f5"
MUTED = "#a1a1aa"
FAINT = "#71717a"
ACCENT = "#4c8dff"
ACCENT_SOFT = "rgba(76,141,255,0.22)"
DANGER = "#ff453a"

STYLE = f"""
* {{ outline: 0; }}
QWidget {{ color: {TEXT}; font-size: 13px; }}
QMainWindow, QDialog {{ background: {BG}; }}
QToolTip {{ background: rgba(32, 32, 37, 0.80); color: rgba(245, 245, 247, 0.92);
    border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 8px; padding: 3px 8px;
    font-size: 12px; }}

QMenuBar {{ background: {PANEL}; color: {MUTED}; border-bottom: 1px solid {BORDER};
    padding: 2px 4px; }}
QMenuBar::item {{ background: transparent; padding: 4px 10px; border-radius: 6px; }}
QMenuBar::item:selected, QMenuBar::item:pressed {{ background: {FIELD_HOVER}; color: {TEXT}; }}

QMenu {{ background: {RAISED}; border: 1px solid {BORDER}; border-radius: 10px;
    padding: 5px; }}
QMenu::item {{ background: transparent; color: {TEXT}; padding: 6px 28px 6px 12px;
    border-radius: 6px; margin: 0; }}
QMenu::item:selected {{ background: {ACCENT}; color: #ffffff; }}
QMenu::item:disabled {{ color: {FAINT}; background: transparent; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 6px; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 8px; }}
QMenu::item:checked, QMenu::item:unchecked {{ padding-left: 30px; }}
QMenu::right-arrow {{ width: 10px; height: 10px; right: 8px; }}
QMenu::icon {{ left: 10px; }}

QPushButton {{ background: {FIELD}; color: {TEXT}; border: none; border-radius: 8px;
    padding: 6px 14px; min-height: 18px; }}
QPushButton:hover {{ background: {FIELD_HOVER}; }}
QPushButton:pressed {{ background: #33333a; }}
QPushButton:checked {{ background: {ACCENT_SOFT}; color: #ffffff; }}
QPushButton:default {{ background: {ACCENT}; color: #ffffff; }}
QPushButton:default:hover {{ background: #6a9fff; }}
QPushButton:disabled {{ color: {FAINT}; background: #18181c; }}
QPushButton:focus {{ border: 1px solid {ACCENT}; }}
QToolButton {{ background: transparent; color: {TEXT}; border: none; border-radius: 7px;
    padding: 4px 8px; }}
QToolButton:hover {{ background: rgba(255,255,255,0.07); }}
QToolButton:pressed {{ background: rgba(255,255,255,0.11); }}
QToolButton:checked {{ background: {ACCENT_SOFT}; color: #ffffff; }}
QToolButton:disabled {{ color: {FAINT}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {{ background: {FIELD};
    color: {TEXT}; border: 1px solid transparent; border-radius: 8px; padding: 5px 9px;
    selection-background-color: {ACCENT}; selection-color: #ffffff; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus,
QTextEdit:focus {{ border: 1px solid {ACCENT}; background: #1c1c21; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {FAINT}; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button,
QDoubleSpinBox::down-button {{ width: 16px; border: none; background: transparent; }}

QComboBox {{ background: {FIELD}; color: {TEXT}; border: 1px solid transparent;
    border-radius: 8px; padding: 5px 9px; min-height: 18px; }}
QComboBox:hover {{ background: {FIELD_HOVER}; }}
QComboBox:focus {{ border: 1px solid {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {RAISED}; color: {TEXT};
    border: 1px solid {BORDER}; border-radius: 8px; padding: 4px;
    selection-background-color: {ACCENT}; selection-color: #ffffff; }}

QCheckBox, QRadioButton {{ color: {TEXT}; spacing: 8px; background: transparent; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; }}
QCheckBox::indicator {{ border-radius: 5px; border: 1px solid #3f3f46;
    background: {FIELD}; }}
QCheckBox::indicator:hover {{ border-color: {MUTED}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QRadioButton::indicator {{ border-radius: 8px; border: 1px solid #3f3f46;
    background: {FIELD}; }}
QRadioButton::indicator:checked {{ background: {ACCENT}; border: 4px solid {FIELD}; }}

QSlider::groove:horizontal {{ height: 4px; background: rgba(255,255,255,0.16);
    border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: #ffffff; width: 12px; height: 12px;
    margin: -4px 0; border-radius: 6px; }}

QGroupBox {{ border: none; border-top: 1px solid {BORDER}; margin-top: 18px;
    padding-top: 10px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 0; padding: 0 0 4px 0; color: {MUTED}; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {BORDER}; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 6px 12px;
    border-radius: 7px; margin: 2px; }}
QTabBar::tab:selected {{ background: {FIELD}; color: {TEXT}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}

QAbstractItemView {{ background: {PANEL}; color: {TEXT}; border: none;
    selection-background-color: {ACCENT_SOFT}; selection-color: #ffffff;
    alternate-background-color: #17171a; }}
QAbstractItemView::item {{ border-radius: 6px; }}
QAbstractItemView::item:hover {{ background: rgba(255,255,255,0.05); }}
QAbstractItemView::item:selected {{ background: {ACCENT_SOFT}; color: #ffffff; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{ background: transparent; color: {FAINT}; border: none;
    border-bottom: 1px solid {BORDER}; padding: 4px 8px; font-size: 12px; }}
QHeaderView::section:hover {{ color: {TEXT}; }}
QTableView {{ gridline-color: transparent; }}
QTableCornerButton::section {{ background: transparent; border: none; }}

QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px 1px; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 1px 2px; }}
QScrollBar::handle:vertical {{ background: rgba(255,255,255,0.14); border-radius: 3px;
    min-height: 32px; margin: 0 1px; }}
QScrollBar::handle:horizontal {{ background: rgba(255,255,255,0.14); border-radius: 3px;
    min-width: 32px; margin: 1px 0; }}
QScrollBar::handle:hover {{ background: rgba(255,255,255,0.30); }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: none;
    background: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QSplitter::handle {{ background: {BORDER}; }}
QSplitter::handle:hover {{ background: {ACCENT}; }}
QProgressBar {{ background: {FIELD}; border: none; border-radius: 4px; height: 6px;
    text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QDialogButtonBox QPushButton {{ min-width: 72px; }}
QMessageBox QLabel {{ color: {TEXT}; }}
QLabel {{ background: transparent; }}
"""


# --- small images the style sheet points at ---------------------------------------
# Styling a check box, combo box, spin box, menu or tree branch replaces Qt's own
# drawing, which removes its tick marks and arrows; these put them back.

_UI_IMAGES = {  # name: (icon, colour, size in px)
    "check": ("check", "#ffffff", 14), "menu-check": ("check", TEXT, 14),
    "arrow-down": ("chevron-down", MUTED, 12), "arrow-up": ("chevron-up", MUTED, 12),
    "arrow-right": ("chevron-right", MUTED, 12),
    "arrow-down-faint": ("chevron-down", FAINT, 12),
    "branch-closed": ("chevron-right", FAINT, 12), "branch-open": ("chevron-down", FAINT, 12),
}
_ui_dir: list = []


def ui_url(name: str) -> str:
    """A style sheet ``url(...)`` for one of the small images above (drawn once into
    a temporary folder, at 1x and 2x)."""
    if not _ui_dir:
        import tempfile
        folder = os.path.join(tempfile.gettempdir(), "diva-ui-1")  # bump when they change
        os.makedirs(folder, exist_ok=True)
        for key, (glyph, color, size) in _UI_IMAGES.items():
            for ratio, suffix in ((1, ""), (2, "@2x")):
                path = os.path.join(folder, f"{key}{suffix}.png")
                if os.path.exists(path):
                    continue
                img = QImage(size * ratio, size * ratio, QImage.Format_ARGB32_Premultiplied)
                img.fill(Qt.transparent)
                p = QPainter(img)
                p.setRenderHint(QPainter.Antialiasing)
                p.scale(ratio, ratio)
                draw_icon(p, glyph, QRectF(0, 0, size, size), QColor(color))
                p.end()
                img.save(path)
        _ui_dir.append(folder.replace("\\", "/"))
    return f"url({_ui_dir[0]}/{name}.png)"


def _images_style() -> str:
    u = ui_url
    return f"""
QCheckBox::indicator:checked {{ image: {u('check')}; }}
QComboBox::down-arrow {{ image: {u('arrow-down')}; width: 12px; height: 12px; }}
QComboBox::down-arrow:disabled {{ image: {u('arrow-down-faint')}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: {u('arrow-up')}; width: 10px;
    height: 10px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: {u('arrow-down')}; width: 10px;
    height: 10px; }}
QMenu::indicator:checked {{ image: {u('menu-check')}; }}
QMenu::right-arrow {{ image: {u('arrow-right')}; }}
QHeaderView::down-arrow {{ image: {u('arrow-down')}; width: 10px; height: 10px; }}
QHeaderView::up-arrow {{ image: {u('arrow-up')}; width: 10px; height: 10px; }}
{branch_style()}"""


def branch_style(prefix: str = "") -> str:
    """Expand arrows for a styled tree (``prefix`` scopes it, as the library does)."""
    u = ui_url
    sel = f"{prefix}QTreeView::branch"
    return f"""
{sel}:has-children:closed {{ image: {u('branch-closed')}; }}
{sel}:has-children:open {{ image: {u('branch-open')}; }}
"""


def palette() -> QPalette:
    pal = QPalette()
    roles = {
        QPalette.Window: BG, QPalette.WindowText: TEXT, QPalette.Base: FIELD,
        QPalette.AlternateBase: PANEL, QPalette.Text: TEXT, QPalette.Button: FIELD,
        QPalette.ButtonText: TEXT, QPalette.ToolTipBase: RAISED, QPalette.ToolTipText: TEXT,
        QPalette.Highlight: ACCENT, QPalette.HighlightedText: "#ffffff",
        QPalette.PlaceholderText: FAINT, QPalette.Link: ACCENT, QPalette.BrightText: "#ffffff",
        QPalette.Light: "#3a3a40", QPalette.Midlight: "#2c2c32", QPalette.Mid: "#232328",
        QPalette.Dark: "#0a0a0c", QPalette.Shadow: "#000000",
    }
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(FAINT))
    return pal


# --- window chrome ----------------------------------------------------------------


def dark_title_bar(widget: QWidget) -> bool:
    """Ask Windows (10 1809+ / 11) for a dark title bar on this top-level window."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        hwnd = int(widget.winId())
        on = ctypes.c_int(1)
        dwm = ctypes.windll.dwmapi
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (19 before Windows 10 20H1)
            if dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(on),
                                         ctypes.sizeof(on)) == 0:
                return True
    except (OSError, AttributeError):
        pass
    return False


class _Chrome(QObject):
    """Rounded menu popups and tooltips (see-through, so the round corners and
    the glassy tooltip background show), and dark title bars on every new window."""

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Polish and isinstance(obj, QMenu):
            if not obj.property("_diva_round"):
                obj.setProperty("_diva_round", True)
                obj.setWindowFlags(obj.windowFlags() | Qt.FramelessWindowHint
                                   | Qt.NoDropShadowWindowHint)
                obj.setAttribute(Qt.WA_TranslucentBackground)
        elif kind == QEvent.Polish and obj.inherits("QTipLabel"):
            if not obj.property("_diva_round"):
                obj.setProperty("_diva_round", True)
                obj.setWindowFlags(obj.windowFlags() | Qt.FramelessWindowHint
                                   | Qt.NoDropShadowWindowHint)
                obj.setAttribute(Qt.WA_TranslucentBackground)
        elif (kind == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow()
              and not obj.property("_diva_dark")
              and obj.windowType() in (Qt.Window, Qt.Dialog)):
            obj.setProperty("_diva_dark", True)
            dark_title_bar(obj)
        return False


_installed: list = []


def apply(app: QApplication | None = None) -> None:
    """Use the dark look everywhere (idempotent)."""
    app = app or QApplication.instance()
    if app is None or _installed:
        return
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    except AttributeError:
        pass  # Qt before 6.8
    app.setStyle("Fusion")
    app.setPalette(palette())
    app.setStyleSheet(STYLE + _images_style())
    chrome = _Chrome(app)
    app.installEventFilter(chrome)
    _installed.append(chrome)
    for widget in app.topLevelWidgets():  # windows that already exist
        if widget.isVisible() and widget.isWindow() and not isinstance(widget, (QMenu,
                                                                                 QComboBox)):
            widget.setProperty("_diva_dark", True)
            dark_title_bar(widget)


# --- line icons (1.5 px, plan 2.14) --------------------------------------------------

_icons: dict = {}


def icon(name: str, color: str = MUTED, size: int = 16) -> QIcon:
    """A thin line icon drawn in code: folder, drive, star, star-filled, clock,
    playlist, smart, tag, plus, grid, list."""
    key = (name, color, size)
    if key not in _icons:
        ratio = 2.0
        if QGuiApplication.instance() is not None:
            screen = QGuiApplication.primaryScreen()
            ratio = max(ratio, screen.devicePixelRatio() if screen else 1.0)
        pix = QPixmap(int(size * ratio), int(size * ratio))
        pix.setDevicePixelRatio(ratio)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing)
        draw_icon(p, name, QRectF(0, 0, size, size), QColor(color))
        p.end()
        _icons[key] = QIcon(pix)
    return _icons[key]


def draw_icon(p: QPainter, name: str, box: QRectF, color: QColor) -> None:
    """Draw ``name`` in a 16-unit design grid scaled to ``box``."""
    p.save()
    p.translate(box.topLeft())
    s = min(box.width(), box.height()) / 16.0
    p.scale(s, s)
    pen = QPen(color, 1.5 / max(s, 0.01))  # 1.5 px on screen at any size
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    path = QPainterPath()
    if name == "folder":
        path.moveTo(1.75, 4.5)
        path.lineTo(1.75, 12.5)
        path.quadTo(1.75, 13.5, 2.75, 13.5)
        path.lineTo(13.25, 13.5)
        path.quadTo(14.25, 13.5, 14.25, 12.5)
        path.lineTo(14.25, 6.0)
        path.quadTo(14.25, 5.0, 13.25, 5.0)
        path.lineTo(8.0, 5.0)
        path.lineTo(6.5, 3.0)
        path.lineTo(2.75, 3.0)
        path.quadTo(1.75, 3.0, 1.75, 4.5)
        p.drawPath(path)
    elif name == "drive":
        p.drawRoundedRect(QRectF(1.75, 4.5, 12.5, 7), 1.6, 1.6)
        p.drawLine(QPointF(1.75, 8.6), QPointF(14.25, 8.6))
        p.drawPoint(QPointF(11.5, 10.1))
    elif name in ("star", "star-filled"):
        import math
        pts = []
        for i in range(10):
            r = 6.4 if i % 2 == 0 else 2.7
            a = -math.pi / 2 + i * math.pi / 5
            pts.append(QPointF(8 + r * math.cos(a), 8.4 + r * math.sin(a)))
        path.moveTo(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        path.closeSubpath()
        if name == "star-filled":
            p.setBrush(color)
        p.drawPath(path)
    elif name == "clock":
        p.drawEllipse(QPointF(8, 8), 6.25, 6.25)
        p.drawPolyline([QPointF(8, 4.6), QPointF(8, 8), QPointF(10.4, 9.6)])
    elif name == "playlist":
        for y in (4.0, 8.0, 12.0):
            p.drawLine(QPointF(2, y), QPointF(9 if y == 12.0 else 14, y))
        tri = QPainterPath()
        tri.moveTo(11.2, 10.3)
        tri.lineTo(14.6, 12.2)
        tri.lineTo(11.2, 14.1)
        tri.closeSubpath()
        p.setBrush(color)
        p.drawPath(tri)
    elif name == "smart":
        path.moveTo(9.0, 1.75)
        path.lineTo(3.25, 9.25)
        path.lineTo(7.75, 9.25)
        path.lineTo(7.0, 14.25)
        path.lineTo(12.75, 6.75)
        path.lineTo(8.25, 6.75)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "bookmark":  # lucide bookmark
        path.moveTo(12.67, 14.0)
        path.lineTo(8.0, 11.33)
        path.lineTo(3.33, 14.0)
        path.lineTo(3.33, 3.33)
        path.quadTo(3.33, 2.0, 4.67, 2.0)
        path.lineTo(11.33, 2.0)
        path.quadTo(12.67, 2.0, 12.67, 3.33)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "tag":
        path.moveTo(2, 2.75)
        path.lineTo(7.5, 2.75)
        path.lineTo(13.75, 9.0)
        path.lineTo(9.0, 13.75)
        path.lineTo(2.75, 7.5)
        path.lineTo(2.75, 2.75)
        p.drawPath(path)
        p.drawPoint(QPointF(5.4, 5.4))
    elif name == "plus":
        p.drawLine(QPointF(8, 3), QPointF(8, 13))
        p.drawLine(QPointF(3, 8), QPointF(13, 8))
    elif name == "repeat":  # lucide repeat, from its 24-unit grid
        k = 16 / 24

        def q(x, y):
            return QPointF(x * k, y * k)
        p.drawPolyline([q(17, 2), q(21, 6), q(17, 10)])
        p.drawPolyline([q(7, 22), q(3, 18), q(7, 14)])
        path.moveTo(q(3, 11))
        path.lineTo(q(3, 10))
        path.quadTo(q(3, 6), q(7, 6))
        path.lineTo(q(21, 6))
        path.moveTo(q(21, 13))
        path.lineTo(q(21, 14))
        path.quadTo(q(21, 18), q(17, 18))
        path.lineTo(q(3, 18))
        p.drawPath(path)
    elif name == "split":  # two panes side by side
        p.drawRoundedRect(QRectF(1.75, 2.25, 12.5, 11.5), 1.6, 1.6)
        p.drawLine(QPointF(8.0, 2.25), QPointF(8.0, 13.75))
    elif name == "grid":
        for x in (2.25, 9.0):
            for y in (2.25, 9.0):
                p.drawRoundedRect(QRectF(x, y, 4.75, 4.75), 1.2, 1.2)
    elif name == "list":
        for y in (4.0, 8.0, 12.0):
            p.drawPoint(QPointF(2.5, y))
            p.drawLine(QPointF(5.5, y), QPointF(14, y))
    elif name == "layers":  # lucide layers: subfolders included
        p.drawPolygon([QPointF(8, 1.75), QPointF(14.25, 5), QPointF(8, 8.25), QPointF(1.75, 5)])
        p.drawPolyline([QPointF(1.75, 8.25), QPointF(8, 11.5), QPointF(14.25, 8.25)])
        p.drawPolyline([QPointF(1.75, 11.25), QPointF(8, 14.5), QPointF(14.25, 11.25)])
    elif name == "sort-up":
        p.drawLine(QPointF(8, 13), QPointF(8, 3))
        p.drawPolyline([QPointF(4.5, 6.5), QPointF(8, 3), QPointF(11.5, 6.5)])
    elif name == "sort-down":
        p.drawLine(QPointF(8, 3), QPointF(8, 13))
        p.drawPolyline([QPointF(4.5, 9.5), QPointF(8, 13), QPointF(11.5, 9.5)])
    elif name == "film":
        p.drawRoundedRect(QRectF(2, 2, 12, 12), 2, 2)
        p.drawLine(QPointF(5.5, 2), QPointF(5.5, 14))
        p.drawLine(QPointF(10.5, 2), QPointF(10.5, 14))
        p.drawLine(QPointF(2, 8), QPointF(14, 8))
        for y in (5.0, 11.0):
            p.drawLine(QPointF(2, y), QPointF(5.5, y))
            p.drawLine(QPointF(10.5, y), QPointF(14, y))
    elif name == "image":
        p.drawRoundedRect(QRectF(2, 2, 12, 12), 2, 2)
        p.drawEllipse(QPointF(6, 6), 1.3, 1.3)
        p.drawPolyline([QPointF(14, 10.5), QPointF(10.5, 7), QPointF(3, 14)])
    elif name == "gif":
        p.drawRoundedRect(QRectF(2, 2, 12, 12), 2, 2)
        tri = QPainterPath()
        tri.moveTo(6.5, 5.5)
        tri.lineTo(10.5, 8)
        tri.lineTo(6.5, 10.5)
        tri.closeSubpath()
        p.drawPath(tri)
    elif name == "file":
        path.moveTo(9.5, 1.75)
        path.lineTo(4, 1.75)
        path.quadTo(3, 1.75, 3, 2.75)
        path.lineTo(3, 13.25)
        path.quadTo(3, 14.25, 4, 14.25)
        path.lineTo(12, 14.25)
        path.quadTo(13, 14.25, 13, 13.25)
        path.lineTo(13, 5.25)
        path.closeSubpath()
        p.drawPath(path)
        p.drawPolyline([QPointF(9.5, 1.75), QPointF(9.5, 5.25), QPointF(13, 5.25)])
    elif name == "command":
        # Lucide's "command": the looped ⌘ shape.
        for cx, cy in ((4.5, 4.5), (11.5, 4.5), (4.5, 11.5), (11.5, 11.5)):
            p.drawEllipse(QPointF(cx, cy), 2.2, 2.2)
        p.drawRect(QRectF(6.5, 6.5, 3, 3))
    elif name == "search":
        p.drawEllipse(QPointF(7, 7), 4.5, 4.5)
        p.drawLine(QPointF(10.4, 10.4), QPointF(14, 14))
    elif name == "rotate":  # lucide rotate-cw
        path.arcMoveTo(QRectF(2.5, 2.5, 11, 11), 120)
        path.arcTo(QRectF(2.5, 2.5, 11, 11), 120, -300)
        p.drawPath(path)
        p.drawPolyline([QPointF(13.6, 1.8), QPointF(13.2, 5.4), QPointF(9.6, 5.0)])
    elif name == "flip":  # lucide flip-horizontal
        p.drawLine(QPointF(8, 1.5), QPointF(8, 3.5))
        p.drawLine(QPointF(8, 6.5), QPointF(8, 9.5))
        p.drawLine(QPointF(8, 12.5), QPointF(8, 14.5))
        p.drawPolygon([QPointF(5.5, 3.5), QPointF(1.5, 12.5), QPointF(5.5, 12.5)])
        p.drawPolygon([QPointF(10.5, 3.5), QPointF(14.5, 12.5), QPointF(10.5, 12.5)])
    elif name == "scissors":
        p.drawEllipse(QPointF(4, 4.5), 2.2, 2.2)
        p.drawEllipse(QPointF(4, 11.5), 2.2, 2.2)
        p.drawLine(QPointF(5.8, 5.8), QPointF(14, 12.5))
        p.drawLine(QPointF(5.8, 10.2), QPointF(14, 3.5))
    elif name == "external":  # open in another program: a box with an arrow out
        path.moveTo(7.0, 3.0)
        path.lineTo(3.5, 3.0)
        path.quadTo(2.5, 3.0, 2.5, 4.0)
        path.lineTo(2.5, 12.5)
        path.quadTo(2.5, 13.5, 3.5, 13.5)
        path.lineTo(12.0, 13.5)
        path.quadTo(13.0, 13.5, 13.0, 12.5)
        path.lineTo(13.0, 9.0)
        p.drawPath(path)
        p.drawLine(QPointF(7.5, 8.5), QPointF(13.5, 2.5))
        p.drawPolyline([QPointF(9.5, 2.5), QPointF(13.5, 2.5), QPointF(13.5, 6.5)])
    elif name == "x":
        p.drawLine(QPointF(4, 4), QPointF(12, 12))
        p.drawLine(QPointF(12, 4), QPointF(4, 12))
    elif name == "move":  # folder with an arrow in
        path.moveTo(1.75, 7.0)
        path.lineTo(1.75, 4.5)
        path.quadTo(1.75, 3.0, 2.75, 3.0)
        path.lineTo(6.5, 3.0)
        path.lineTo(8.0, 5.0)
        path.lineTo(13.25, 5.0)
        path.quadTo(14.25, 5.0, 14.25, 6.0)
        path.lineTo(14.25, 12.5)
        path.quadTo(14.25, 13.5, 13.25, 13.5)
        path.lineTo(6.5, 13.5)
        p.drawPath(path)
        p.drawLine(QPointF(1.5, 10.2), QPointF(9.5, 10.2))
        p.drawPolyline([QPointF(7.2, 7.9), QPointF(9.5, 10.2), QPointF(7.2, 12.5)])
    elif name == "focus":  # lucide maximize
        for x, y, dx, dy in ((2, 2, 1, 1), (14, 2, -1, 1), (2, 14, 1, -1), (14, 14, -1, -1)):
            p.drawPolyline([QPointF(x, y + 3.5 * dy), QPointF(x, y), QPointF(x + 3.5 * dx, y)])
    elif name == "trash":
        p.drawLine(QPointF(2.5, 4.0), QPointF(13.5, 4.0))
        p.drawLine(QPointF(6.0, 4.0), QPointF(6.5, 2.25))
        p.drawLine(QPointF(6.5, 2.25), QPointF(9.5, 2.25))
        p.drawLine(QPointF(9.5, 2.25), QPointF(10.0, 4.0))
        path.moveTo(3.75, 4.0)
        path.lineTo(4.5, 13.0)
        path.quadTo(4.6, 13.75, 5.4, 13.75)
        path.lineTo(10.6, 13.75)
        path.quadTo(11.4, 13.75, 11.5, 13.0)
        path.lineTo(12.25, 4.0)
        p.drawPath(path)
        p.drawLine(QPointF(6.75, 6.5), QPointF(6.75, 11.25))
        p.drawLine(QPointF(9.25, 6.5), QPointF(9.25, 11.25))
    elif name in ("chevron-left", "chevron-right"):
        d = -1 if name == "chevron-left" else 1
        p.drawPolyline([QPointF(8 - 2.5 * d, 3.5), QPointF(8 + 2.5 * d, 8),
                        QPointF(8 - 2.5 * d, 12.5)])
    elif name == "check":
        p.drawPolyline([QPointF(3.5, 8.4), QPointF(6.6, 11.4), QPointF(12.5, 4.8)])
    elif name in ("chevron-up", "chevron-down"):
        d = -1 if name == "chevron-up" else 1
        p.drawPolyline([QPointF(3.5, 8 - 2.5 * d), QPointF(8, 8 + 2.5 * d),
                        QPointF(12.5, 8 - 2.5 * d)])
    elif name == "dice":  # a die showing four (lucky: random videos)
        p.drawRoundedRect(QRectF(2, 2, 12, 12), 2.5, 2.5)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        for x in (5.4, 10.6):
            for y in (5.4, 10.6):
                p.drawEllipse(QPointF(x, y), 1.1, 1.1)
    elif name == "dots":
        p.setBrush(color)
        for x in (3.5, 8, 12.5):
            p.drawEllipse(QPointF(x, 8), 0.9, 0.9)
    p.restore()
