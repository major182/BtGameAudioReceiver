"""画面の色と文字の決まり。色はここに集め、部品からは名前で使う。"""

from __future__ import annotations

from btgamereceiver.core.model import DeviceStatus, OverallStatus

FONT_FAMILY = "Segoe UI Variable Text, Yu Gothic UI, Meiryo UI, sans-serif"

BG = "#0F1115"  # 背景
SURFACE = "#171A21"  # カード
SURFACE_HI = "#1E222B"  # カードの上の部品
BORDER = "#262B36"
TEXT = "#E8EAF0"
TEXT_SUB = "#9097A6"
TEXT_MUTED = "#5E6573"
ACCENT = "#7C8CFF"  # 操作できるもの

# 状態の色：待ち＝琥珀、準備＝青、受信中＝緑、失敗＝赤
STATUS_COLOR: dict[OverallStatus, str] = {
    OverallStatus.STOPPED: TEXT_MUTED,
    OverallStatus.WAITING: "#F5B942",
    OverallStatus.READY: "#5AA9FF",
    OverallStatus.STREAMING: "#3DDC97",
}

DEVICE_COLOR: dict[DeviceStatus, str] = {
    DeviceStatus.DETECTED: TEXT_SUB,
    DeviceStatus.ENABLING: "#F5B942",
    DeviceStatus.READY: "#5AA9FF",
    DeviceStatus.STREAMING: "#3DDC97",
    DeviceStatus.FAILED: "#FF6B6B",
    DeviceStatus.GONE: TEXT_MUTED,
}

STYLE_SHEET = f"""
QWidget {{
    background: {BG};
    color: {TEXT};
    font-family: {FONT_FAMILY};
    font-size: 13px;
}}
QFrame#card {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 16px;
}}
QFrame#deviceCard {{
    background: {SURFACE_HI};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QFrame#card QLabel, QFrame#deviceCard QLabel {{ background: transparent; }}
QLabel#appTitle {{ font-size: 15px; font-weight: 600; }}
QLabel#appSub {{ color: {TEXT_MUTED}; font-size: 12px; }}
QLabel#heroTitle {{ font-size: 26px; font-weight: 700; }}
QLabel#heroSub {{ color: {TEXT_SUB}; font-size: 13px; }}
QLabel#section {{ color: {TEXT_SUB}; font-size: 12px; font-weight: 600; letter-spacing: 1px; }}
QLabel#deviceName {{ font-size: 14px; font-weight: 600; }}
QLabel#deviceMsg {{ color: {TEXT_SUB}; font-size: 12px; }}
QLabel#empty {{ color: {TEXT_MUTED}; font-size: 12px; padding: 18px; }}
QPushButton#primary {{
    background: {ACCENT};
    color: #0B0D12;
    border: none;
    border-radius: 19px;
    min-height: 38px;
    max-height: 38px;
    padding: 0 28px;
    font-size: 14px;
    font-weight: 700;
}}
QPushButton#primary:hover {{ background: #95A2FF; }}
QPushButton#primary[running="true"] {{
    background: transparent;
    color: {TEXT};
    border: 1px solid {BORDER};
}}
QPushButton#primary[running="true"]:hover {{ border-color: {TEXT_SUB}; }}
QPushButton#ghost {{
    background: transparent;
    color: {TEXT_SUB};
    border: none;
    font-size: 12px;
    padding: 4px 8px;
}}
QPushButton#ghost:hover {{ color: {TEXT}; }}
QPlainTextEdit#log {{
    background: {SURFACE};
    color: {TEXT_SUB};
    border: 1px solid {BORDER};
    border-radius: 12px;
    padding: 8px;
    font-family: Cascadia Mono, Consolas, monospace;
    font-size: 11px;
}}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 4px; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
"""
