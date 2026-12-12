# -*- coding: utf-8 -*-
"""主题配色、字体选择等共用设置和小工具。"""
import tkinter as tk
from tkinter import font as tkfont

BRAND_GRADIENT = ("#e11a27", "#F2501A", "#EDAB36")

THEMES = {
    "dark": {
        "dark": True,
        "chrome": "#141414", "panel": "#252525", "menu_bg": "#202020",
        "editor_bg": "#1e1e1e", "editor_fg": "#e6e4e1",
        "gutter_fg": "#5a5a5a", "gutter_cur": "#ff5c66",
        "curline": "#262626", "select": "#5e1f26", "found": "#6b4d10", "zenkaku": "#3a3a3a",
        "caret": "#ff5c66",
        "text": "#d4d4d4", "dim": "#8c8c8c", "hover": "#2a2a2a", "press": "#363636",
        "border": "#2c2c2c", "accent": "#e11a27", "accent_hi": "#ff5c66", "on_accent": "#ffffff",
        "status_bg": "#141414", "entry_bg": "#1a1a1a", "entry_border": "#3c3c3c",
        "thumb": "#3a3a3a", "thumb_hover": "#555555",
        "tab_active": "#1e1e1e", "tab_hover": "#1b1b1b", "toggle_bg": "#4a1a1f",
        "tooltip_bg": "#2d2d2d", "tooltip_fg": "#e6e6e6",
        "chg": "#38301f", "chgchar": "#7d5d12", "del": "#4b1e23", "ins": "#2e3a1c", "fill": "#242424",
        "mark_replace": "#EDAB36", "mark_delete": "#ff5c66", "mark_insert": "#AAA532",
    },
    "light": {
        "dark": False,
        "chrome": "#f3f3f3", "panel": "#ffffff", "menu_bg": "#ffffff",
        "editor_bg": "#ffffff", "editor_fg": "#1b1b1b",
        "gutter_fg": "#a6a6a6", "gutter_cur": "#e11a27",
        "curline": "#f9f4ec", "select": "#f6c1c4", "found": "#f8d98f", "zenkaku": "#e4e4e4",
        "caret": "#e11a27",
        "text": "#333333", "dim": "#808080", "hover": "#e4e4e4", "press": "#d6d6d6",
        "border": "#e0e0e0", "accent": "#e11a27", "accent_hi": "#e11a27", "on_accent": "#ffffff",
        "status_bg": "#f3f3f3", "entry_bg": "#ffffff", "entry_border": "#cccccc",
        "thumb": "#cdcdcd", "thumb_hover": "#a8a8a8",
        "tab_active": "#ffffff", "tab_hover": "#e9e9e9", "toggle_bg": "#f9d1d3",
        "tooltip_bg": "#333333", "tooltip_fg": "#ffffff",
        "chg": "#fbeed7", "chgchar": "#f2c46b", "del": "#f9d1d3", "ins": "#e3edc6", "fill": "#efefef",
        "mark_replace": "#EDAB36", "mark_delete": "#e11a27", "mark_insert": "#AAA532",
    },
}

DIFF_MARK_KEY = {"replace": "mark_replace", "delete": "mark_delete", "insert": "mark_insert"}

PREFERRED_FONTS = (
    "BIZ UDゴシック", "BIZ UDGothic", "ＭＳ ゴシック", "MS Gothic",
    "NSimSun", "Cascadia Mono", "Consolas", "Courier New",
)
UI_FONTS = ("Microsoft YaHei UI", "Yu Gothic UI", "Segoe UI")
ICON_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")


def _first_family(root, names, default):
    families = set(tkfont.families(root))
    return next((n for n in names if n in families), default)


def pick_font_family(root):
    return _first_family(root, PREFERRED_FONTS, "TkFixedFont")


def pick_ui_family(root):
    return _first_family(root, UI_FONTS, "TkDefaultFont")


def pick_icon_family(root):
    return _first_family(root, ICON_FONTS, None)


def blend(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def ypixels(text, index1, index2):
    """Text 中两个位置之间的像素高度（强制更新行高缓存）。"""
    try:
        r = text.tk.call(text._w, "count", "-update", "-ypixels", index1, index2)
    except tk.TclError:
        return 0
    try:
        return int(r)
    except (TypeError, ValueError):
        try:
            return int(text.tk.splitlist(r)[-1])
        except Exception:
            return 0


def split_lines(text):
    if not text:
        return []
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines
