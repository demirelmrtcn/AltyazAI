"""Ekranın altında saydam, her zaman üstte, tıklamayı geçiren altyazı şeridi."""
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QGraphicsDropShadowEffect, QLabel, QVBoxLayout, QWidget

HIDE_MS = 6000
FONT_PX = 30


class Overlay(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
            | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.label = QLabel(alignment=Qt.AlignCenter, wordWrap=True)
        self.label.setFont(QFont("Segoe UI", -1, QFont.DemiBold))
        self.label.setStyleSheet(
            f"background: rgba(0,0,0,170); color: white; border-radius: 12px; padding: 8px 18px; font-size: {FONT_PX}px;"
        )
        shadow = QGraphicsDropShadowEffect(blurRadius=12, xOffset=0, yOffset=2)
        self.label.setGraphicsEffect(shadow)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.label)
        self.label.setMaximumHeight(int(FONT_PX * 1.5) * 2 + 24)  # en fazla 2 satır
        self._styled = False
        self._timer = QTimer(self, singleShot=True, interval=HIDE_MS, timeout=self.clear)

    def _place(self):
        g = QApplication.primaryScreen().geometry()
        w = int(g.width() * 0.8)
        self.label.setFixedWidth(w)
        self.adjustSize()
        self.move(g.x() + (g.width() - w) // 2, g.y() + g.height() - self.height() - 80)

    def show_text(self, text: str):
        self.label.setText(text)
        self._place()
        self.show()
        self._click_through()
        self._timer.start()

    def _click_through(self):
        """Windows: tıklamayı geçir ve odağı alma (Qt bayrakları tek başına yetmiyor)."""
        if sys.platform != "win32" or self._styled:
            return
        self._styled = True
        import ctypes
        u = ctypes.windll.user32
        u.GetWindowLongW.restype, u.SetWindowLongW.restype = ctypes.c_long, ctypes.c_long
        hwnd = ctypes.c_void_p(int(self.winId()))
        GWL_EXSTYLE, LAYERED, TRANSPARENT, NOACTIVATE = -20, 0x80000, 0x20, 0x08000000
        u.SetWindowLongW(hwnd, GWL_EXSTYLE, u.GetWindowLongW(hwnd, GWL_EXSTYLE) | LAYERED | TRANSPARENT | NOACTIVATE)

    def clear(self):
        self.hide()
