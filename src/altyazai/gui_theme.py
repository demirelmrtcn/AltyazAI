"""GUI teması: renk belirteçleri, stylesheet, yazı tipleri, logo ve simgeler."""
import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QFontDatabase, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

ASSETS = Path(__file__).parent / "assets"

LIGHT = dict(
    bg="#f6f7f9", text="#15181c", muted="#4b5563", seg_bg="#e7e9ee", seg_sel="#ffffff", surface="#ffffff",
    border="#d9dde3", primary="#15181c", primary_text="#ffffff", link="#0f766e", link_hover="#115e59",
    track="#e2e5ea", bar="#0d9488", placeholder="#6b7280", icon_link="#6b7280", error="#b91c1c",
    shadow=(15, 23, 42, 15), hover="#e7e9ee", shine=115, focus="#0d9488", chevron="chevron-down-light.svg",
)
DARK = dict(
    bg="#12151a", text="#e8eaee", muted="#a3abb5", seg_bg="#1b1f26", seg_sel="#2b313a", surface="#1b1f26",
    border="#2b313a", primary="#2dd4bf", primary_text="#062420", link="#5eead4", link_hover="#99f6e4",
    track="#232a32", bar="#2dd4bf", placeholder="#7d8692", icon_link="#a3abb5", error="#fca5a5",
    shadow=(0, 0, 0, 89), hover="#232a32", shine=140, focus="#2dd4bf", chevron="chevron-down-dark.svg",
)

# Simgeler: HTML tasarımındaki SVG gövdeleri (24x24, stroke=currentColor)
ICONS = {
    "link": '<path d="M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1"/>',
    "moon": '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "gear": '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>',
    "chevron-left": '<path d="M15 6l-6 6 6 6"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "library": '<rect x="3" y="4" width="18" height="6" rx="3"/><rect x="3" y="14" width="18" height="6" rx="3"/>',
    "chevron-right": '<path d="M9 6l6 6-6 6"/>',
    "play": '<path d="M8 5l11 7-11 7z"/>',
    "pause": '<path d="M8 5v14M16 5v14"/>',
    "back10": '<path d="M3 12a9 9 0 1 0 2.6-6.4L3 8M3 3v5h5"/><g stroke-width="1.6"><path d="M8.5 10l1.5-1v6"/><rect x="12.5" y="9" width="3.5" height="6" rx="1.7"/></g>',
    "fwd10": '<path d="M21 12a9 9 0 1 1-2.6-6.4L21 8M21 3v5h-5"/><g stroke-width="1.6"><path d="M8 10l1.5-1v6"/><rect x="12" y="9" width="3.5" height="6" rx="1.7"/></g>',
    "expand": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    "shrink": '<path d="M9 4v5H4M20 9h-5V4M15 20v-5h5M4 15h5v5"/>',
    "volume": '<path d="M4 9h4l5-4v14l-5-4H4zM17 8.5a5 5 0 0 1 0 7"/>',
}
CUR = {"t": LIGHT}  # çizim widget'ları (zaman çizgisi, bölüm listesi) bu belirteçleri okur; MainWindow tema değişince günceller


def load_fonts() -> None:
    for f in sorted((ASSETS / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))


def system_is_dark() -> bool:
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def tokens(theme: str) -> dict:
    """theme: "light" | "dark" | "system" -> renk sözlüğü."""
    dark = system_is_dark() if theme not in ("light", "dark") else theme == "dark"
    return DARK if dark else LIGHT


def _dpr() -> float:
    return QGuiApplication.primaryScreen().devicePixelRatio()


def _render(path_or_bytes, w: float, h: float) -> QPixmap:
    r = QSvgRenderer(path_or_bytes)
    d = _dpr()
    pm = QPixmap(round(w * d), round(h * d))
    pm.setDevicePixelRatio(d)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r.render(p, QRectF(0, 0, w, h))
    p.end()
    return pm


def icon(name: str, color: str, size: int = 20) -> QIcon:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
           f'stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>')
    return QIcon(_render(svg.encode(), size, size))


def logo_pixmap(t: dict, height: int = 24) -> QPixmap:
    f = ASSETS / ("altyazai-horizontal-dark.svg" if t is DARK else "altyazai-horizontal-color.svg")
    return _render(str(f), height * 1014 / 256, height)  # viewBox 1014x256


def app_icon() -> QIcon:
    return QIcon(str(ASSETS / ("altyazai.ico" if sys.platform == "win32" else "icon-1024.png")))


def stylesheet(t: dict) -> str:
    chev = (ASSETS / t["chevron"]).as_posix()
    return f"""
* {{ font-family: 'Inter'; font-size: 14px; font-weight: 400; }}
QMainWindow, #root {{ background: {t['bg']}; color: {t['text']}; }}
QLabel {{ color: {t['text']}; background: transparent; }}
#muted, #meta, #detail, #stepLbl, #field {{ color: {t['muted']}; }}
#meta, #detail {{ font-size: 13px; }}
#field {{ font-size: 13px; }}
#hint {{ color: {t['muted']}; font-size: 12px; }}
#stepLbl {{ font-size: 12px; font-weight: 600; }}
#stepTitle {{ font-size: 18px; font-weight: 600; }}
#pct {{ font-family: 'JetBrains Mono'; font-size: 28px; font-weight: 500; }}
/* Space Grotesk yalnız SemiBold (600) çıkarılmış tek yüzdür; Qt 400 isterse onu sentetik kalınlaştırmadan alır */
#h1, #h1s {{ font-family: 'Space Grotesk'; font-weight: 400; }}
#h1 {{ font-size: 30px; }}
#h1s {{ font-size: 22px; }}
#h2 {{ font-size: 15px; font-weight: 600; }}
#meta[error="true"] {{ color: {t['error']}; }}
QPushButton {{ border: 2px solid transparent; }}
QPushButton:focus {{ border: 2px solid {t['focus']}; }}
#iconBtn {{ border-radius: 12px; background: transparent; }}
#iconBtn:hover {{ background: {t['hover']}; }}
#iconBtn:focus {{ border: 2px solid {t['focus']}; }}
#seg {{ background: {t['seg_bg']}; border-radius: 12px; }}
#segS {{ background: {t['seg_bg']}; border-radius: 10px; }}
#seg QPushButton, #segS QPushButton {{ background: transparent; color: {t['muted']}; font-weight: 500; }}
#seg QPushButton {{ padding: 0 18px; border-radius: 9px; }}
#segS QPushButton {{ border-radius: 7px; font-weight: 400; }}
#seg QPushButton:checked, #segS QPushButton:checked {{ background: {t['seg_sel']}; color: {t['text']}; font-weight: 600; }}
#seg QPushButton:focus:!checked, #segS QPushButton:focus:!checked {{ border: 2px solid {t['focus']}; }}
#card {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 16px; }}
#card[focused="true"] {{ border: 1px solid {t['focus']}; }}
#urlInput {{ border: 0; padding: 0; background: transparent; color: {t['text']}; font-size: 15px; selection-background-color: {t['bar']}; selection-color: {t['primary_text']}; }}
#primary {{ background: {t['primary']}; color: {t['primary_text']}; font-weight: 600; border-radius: 11px; padding: 0 18px; }}
#primary[wide="true"] {{ padding: 0 20px; }}
#primary:disabled {{ background: {t['seg_sel']}; color: {t['muted']}; }}
#ghost {{ background: transparent; color: {t['text']}; font-weight: 500; border-radius: 11px; padding: 0 16px; }}
#ghost:hover {{ background: {t['hover']}; }}
QLineEdit, QComboBox, #pick {{ padding: 0 12px; border-radius: 10px; border: 1px solid {t['border']};
    background: {t['surface']}; color: {t['text']}; selection-background-color: {t['bar']}; selection-color: {t['primary_text']}; }}
QLineEdit {{ placeholder-text-color: {t['placeholder']}; }}
QLineEdit:focus, QComboBox:focus {{ border: 1px solid {t['focus']}; }}
#pick {{ padding: 0 14px; }}
#pick:hover {{ background: {t['hover']}; }}
#pick:focus {{ border: 1px solid {t['focus']}; }}
QComboBox {{ padding: 0 10px; }}
/* kuyruk listesi */
QScrollArea#queue, #queueBody {{ background: transparent; border: 0; }}
QScrollBar:vertical {{ width: 8px; background: transparent; margin: 0; }}
QScrollBar::handle:vertical {{ background: {t['border']}; border-radius: 4px; min-height: 24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
#queueRow {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 10px; }}
#rowTitle {{ font-size: 13px; }}
#rowErr {{ font-size: 12px; color: {t['error']}; }}
#rowState {{ font-size: 12px; color: {t['muted']}; }}
#rowState[state="run"] {{ color: {t['text']}; font-weight: 600; }}
#rowState[state="done"] {{ color: {t['link']}; }}
#rowState[state="fail"] {{ color: {t['error']}; }}
#rowBtn {{ background: transparent; color: {t['link']}; font-size: 13px; font-weight: 500; border-radius: 8px; padding: 0 8px; }}
#rowBtn:hover {{ background: {t['hover']}; color: {t['link_hover']}; }}
#rowBtn:disabled {{ color: {t['muted']}; background: transparent; }}
/* özet ve videolarım */
#mono {{ font-family: 'JetBrains Mono'; font-size: 12px; color: {t['muted']}; }}
#ptText {{ font-size: 14px; }}
#askQ {{ font-size: 14px; font-weight: 600; }}
#qaLine {{ background: {t['border']}; border: 0; }}
#libTitle {{ font-size: 14px; font-weight: 500; }}
#libMeta {{ font-size: 12px; color: {t['muted']}; }}
#libErr {{ font-size: 12px; color: {t['error']}; }}
#rowBtnMute {{ background: transparent; color: {t['muted']}; font-size: 13px; font-weight: 500; border-radius: 8px; padding: 0 8px; }}
#rowBtnMute:hover {{ background: {t['hover']}; color: {t['text']}; }}
#rowBtnMute:disabled {{ color: {t['border']}; background: transparent; }}
#rowBtnDanger {{ background: transparent; color: {t['error']}; font-size: 13px; font-weight: 600; border-radius: 8px; padding: 0 8px; }}
#rowBtnDanger:hover {{ background: {t['hover']}; }}
#ghost:disabled {{ color: {t['muted']}; background: transparent; }}
QListWidget#chapters {{ background: transparent; border: 0; outline: 0; }}
QScrollArea#pane {{ background: transparent; border: 0; }}
#paneBody {{ background: transparent; }}
/* zaman damgası ve oynatıcı */
#stamp {{ font-family: 'JetBrains Mono'; font-size: 12px; background: transparent; color: {t['link']}; border-radius: 6px; padding: 0; }}
#stamp:hover {{ background: {t['hover']}; color: {t['link_hover']}; }}
#playBtn {{ background: {t['primary']}; border-radius: 22px; }}
#playBtn:focus {{ border: 2px solid {t['focus']}; }}
#notice {{ background: #000000; color: #d1d5db; padding: 0 32px; }}
#subPanel {{ background: #000000; border: 0; }}
#subTr {{ color: #ffffff; font-size: 18px; }}
#subEn {{ color: #9ca3af; font-size: 14px; }}
#subTr[full="true"] {{ font-size: 30px; }}
#subEn[full="true"] {{ font-size: 21px; }}
QSlider::groove:horizontal {{ height: 4px; background: {t['track']}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {t['bar']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 10px; height: 10px; margin: -5px 0; border-radius: 7px; background: {t['bar']}; border: 2px solid {t['bar']}; }}
QSlider::handle:horizontal:focus {{ border: 2px solid {t['text']}; }}
QPlainTextEdit {{ border-radius: 10px; border: 1px solid {t['border']}; padding: 4px; background: {t['surface']}; color: {t['text']};
    selection-background-color: {t['bar']}; selection-color: {t['primary_text']}; }}
QPlainTextEdit:focus {{ border: 1px solid {t['focus']}; }}
#cardTitle {{ font-weight: 600; }}
#errorText {{ color: {t['error']}; font-size: 13px; }}
#glossEdit {{ font-family: 'JetBrains Mono'; font-size: 13px; }}
#edSource {{ background: {t['bg']}; color: {t['muted']}; }}
QComboBox::drop-down {{ border: 0; width: 24px; }}
QComboBox::down-arrow {{ image: url({chev}); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border']};
    selection-background-color: {t['seg_bg']}; selection-color: {t['text']}; outline: 0; padding: 4px; }}
"""
