# -*- coding: utf-8 -*-
"""主题配色、字体选择等共用设置和小工具。"""
import bisect
import re
import tkinter as tk
import unicodedata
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


LONG_LINE = 3000    # 超过这个长度的行需要特别处理


def _split_long_line(text, ln):
    if text.compare(f"{ln}.{LONG_LINE}", ">=", f"{ln}.0 lineend"):
        return
    size = int(text.index(f"{ln}.0 lineend").split(".")[1])
    last = text.tag_prevrange("split", f"{ln}.0 lineend", f"{ln}.0")
    if last and size - int(last[0].split(".")[1]) < LONG_LINE:
        return
    step = max(300, size // 500)
    cols = [min(size, c) for start in range(0, size, 2 * step) for c in (start, start + step)]
    text.tag_configure("split", underline=False)  # 没有任何显示选项的标记会被 Tk 忽略，不会重新分段
    text.tag_remove("split", f"{ln}.0", f"{ln}.0 lineend")
    text.tag_add("split", *[f"{ln}.{c}" for c in cols])


def split_long_lines(text):
    """给可见的长行交替加上看不出来的标记，使 Tk 把它分成小段。

    Tk 查找"某个坐标是哪个字"（index @x,y）时逐段测量，耗时与段长的平方成正比：
    横向滚动后，一行 15000 字时每次点击或重绘约需 9 秒，分段后约 0.01 秒。
    在使用 @x,y 之前调用。
    """
    if text.xview()[0] == 0:
        top = int(text.index("@0,0").split(".")[0])
    else:  # 已经横向滚动，@0,0 本身就可能很慢，改为从大致的位置向两边找
        total = int(text.index("end-1c").split(".")[0])
        guess = 1 + int(text.yview()[0] * total)
        top = next((ln for k in range(300) for ln in (guess - k, guess + k)
                    if 1 <= ln <= total and text.dlineinfo(f"{ln}.0")), None)
        if top is None:
            return
        while top > 1 and text.dlineinfo(f"{top - 1}.0"):
            top -= 1
    _split_long_line(text, top)
    ln = top + 1
    while text.compare(f"{ln}.0", "<", "end") and text.dlineinfo(f"{ln}.0"):
        _split_long_line(text, ln)
        ln += 1


def split_lines(text):
    if not text:
        return []
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


# ---- 位置换算 ----------------------------------------------------------------
_wide = False   # Tk 8.6 把表情符号等 BMP 以外的字符算作 2 个字符，Tk 9 算作 1 个


def detect_wide(root):
    global _wide
    _wide = int(root.tk.call("string", "length", "\U0001f600")) == 2


def tk_len(s):
    """字符串在 Tk 的索引中占几个字符。"""
    if not _wide or s.isascii():
        return len(s)
    return len(s) + sum(1 for ch in s if ch > "\uffff")


class LineIndex:
    """在 Python 字符偏移与 Tk 的 "行.列" 索引之间转换。"""

    def __init__(self, content):
        self.size = len(content)
        self.starts = [0] + [m.end() for m in re.finditer("\n", content)]
        self.content = content if _wide and any(ch > "\uffff" for ch in content) else None

    def index(self, offset):
        ln = bisect.bisect_right(self.starts, offset) - 1
        start = self.starts[ln]
        col = offset - start if self.content is None else tk_len(self.content[start:offset])
        return f"{ln + 1}.{col}"

    def offset(self, text, index):
        return self.position(*map(int, text.index(index).split(".")))

    def position(self, ln, col):
        pos = self.starts[ln - 1]
        if self.content is None:
            return pos + col
        while col > 0 and pos < self.size:
            col -= 2 if self.content[pos] > "\uffff" else 1
            pos += 1
        return pos


def expand_tabs(s, width, prefix=""):
    """制表符转空格。prefix 是 s 之前、同一行的文字；全角字符按 2 列计算。"""
    def advance(col, ch):
        if ch == "\t":
            return col + width - col % width
        return col + (2 if unicodedata.east_asian_width(ch) in "WF" else 1)

    col = 0
    for ch in prefix:
        col = advance(col, ch)
    out = []
    for ch in s:
        if ch == "\n":
            col = 0
        else:
            new = advance(col, ch)
            if ch == "\t":
                ch = " " * (new - col)
            col = new
        out.append(ch)
    return "".join(out)
