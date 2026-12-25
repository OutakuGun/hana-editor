#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hana Editor —— 类似サクラエディタ的轻量文本编辑器，带文件对比功能。

用法:
    python main.py [文件 ...]
    python main.py --diff [左侧文件 [右侧文件]]
"""
import bisect
import contextlib
import datetime
import json
import os
import re
import subprocess
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        # 让任务栏图标与开始菜单快捷方式归为同一个程序
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HanaEditor.TextEditor")
    except Exception:
        pass

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter import font as tkfont

import dnd
import textio
from common import (LONG_LINE, LineIndex, detect_wide, expand_tabs, pick_font_family,
                    split_long_lines, tk_len)
from diffview import DiffWindow, Source
from relimit import RegexTimeout, run_limited
from ui import FlatButton, GradientLine, Logo, TabBar, Theme, dark_entry

APP_NAME = "Hana Editor"
VERSION = "1.1"
RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
ICON_PATH = os.path.join(RESOURCE_DIR, "hana.ico")


def _settings_path():
    """源码运行时放在程序旁边；安装后（exe 或目录不可写）放到 %APPDATA%\\HanaEditor。"""
    if not getattr(sys, "frozen", False) and os.access(APP_DIR, os.W_OK):
        return os.path.join(APP_DIR, "settings.json")
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "HanaEditor", "settings.json")


SETTINGS_PATH = _settings_path()
MAX_RECENT = 12
LARGE_FILE = 30 * 1024 * 1024
LIVE_SEARCH_LIMIT = 5 * 1024 * 1024
LIVE_SEARCH_SECONDS = 0.8     # 即时查找的时限
SEARCH_SECONDS = 8            # 查找 / 替换的时限
MARK_MARGIN = 50              # 可见范围上下多标记的行数，滚动时不会闪烁

DEFAULT_SETTINGS = {
    "geometry": "1180x740",
    "zoomed": False,
    "theme": "dark",
    "font_family": "",
    "font_size": 11,
    "wrap": False,
    "show_line_numbers": True,
    "highlight_line": True,
    "show_zenkaku": True,
    "tab_width": 4,
    "default_encoding": "utf-8",
    "default_eol": "\r\n",
    "recent": [],
}

FILETYPES = [
    ("所有文件", "*.*"),
    ("文本文件", "*.txt"),
    ("日志文件", "*.log"),
    ("CSV / TSV", "*.csv *.tsv"),
    ("Markdown", "*.md"),
    ("设置文件", "*.ini *.cfg *.conf *.json *.yaml *.yml *.xml *.toml"),
    ("源代码", "*.py *.js *.ts *.c *.cpp *.h *.cs *.java *.go *.rs *.sh *.bat *.ps1 *.sql *.html *.css"),
]

# 包装 Text 的 Tcl 命令：内容或光标变化时发出虚拟事件（出错时原样把错误交给 Tk）
PROXY_TCL = r"""
proc ::hana_text_proxy {orig w args} {
    set result [$orig {*}$args]
    set op [lindex $args 0]
    if {$op eq "insert" || $op eq "delete" || $op eq "replace"} {
        catch {event generate $w <<TextChanged>> -when tail}
    } elseif {$op eq "edit" && [lindex $args 1] in {undo redo}} {
        catch {event generate $w <<TextChanged>> -when tail}
    } elseif {$op eq "mark" && [lindex $args 1] eq "set" && [lindex $args 2] eq "insert"} {
        catch {event generate $w <<CursorMoved>> -when tail}
    }
    return $result
}
"""

SHORTCUTS = [
    ("文件", [("Ctrl+N", "新建"), ("Ctrl+O", "打开"), ("Ctrl+S", "保存"), ("Ctrl+Shift+S", "另存为"),
              ("Ctrl+W", "关闭标签"), ("Ctrl+Tab", "下一个标签")]),
    ("编辑", [("Ctrl+Z / Ctrl+Y", "撤销 / 重做"), ("Ctrl+A", "全选"), ("Insert", "插入 / 覆盖模式")]),
    ("查找", [("Ctrl+F", "查找（输入时即时高亮）"), ("Enter / Shift+Enter", "下一个 / 上一个"),
              ("F3 / Shift+F3", "下一个 / 上一个"), ("Ctrl+R 或 Ctrl+H", "替换"),
              ("Ctrl+G 或 Ctrl+J", "跳转到行"), ("Esc", "关闭查找栏，清除标记")]),
    ("视图", [("Ctrl+滚轮 / Ctrl+加号 / Ctrl+减号", "放大 / 缩小"), ("Ctrl+0", "恢复字体大小")]),
    ("对比", [("Ctrl+Shift+D", "文件对比"), ("F5", "重新比较"), ("F8 / Shift+F8", "下一处 / 上一处差异"),
              ("Alt+↓ / Alt+↑", "下一处 / 上一处差异")]),
]


def _clean_settings(data):
    """只接受类型和范围正确的项，其余沿用默认值（设置文件可能被改坏）。"""
    s = dict(DEFAULT_SETTINGS)
    if not isinstance(data, dict):
        return s

    def is_int(v, lo, hi):
        return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi

    checks = {
        "geometry": lambda v: isinstance(v, str) and re.fullmatch(r"\d{2,5}x\d{2,5}([+-]-?\d{1,5}){0,2}", v),
        "theme": lambda v: v in ("dark", "light"),
        "font_family": lambda v: isinstance(v, str),
        "font_size": lambda v: is_int(v, 6, 72),
        "tab_width": lambda v: is_int(v, 1, 32),
        "default_encoding": lambda v: isinstance(v, str) and v in textio.ENCODINGS,
        "default_eol": lambda v: isinstance(v, str) and v in textio.EOL_NAMES,
        "recent": lambda v: isinstance(v, list),
    }
    for key, default in DEFAULT_SETTINGS.items():
        if key in data and checks.get(key, lambda v: isinstance(v, bool))(data[key]):
            s[key] = data[key]
    s["recent"] = [p for p in s["recent"] if isinstance(p, str)][:MAX_RECENT]
    return s


def load_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        data = None
    return _clean_settings(data)


def save_settings(s):
    try:
        os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
        textio.write_bytes(SETTINGS_PATH, json.dumps(s, ensure_ascii=False, indent=2).encode("utf-8", "replace"))
    except OSError:
        pass


def visible_geometry(root, geometry):
    """上次所在的显示器可能已经断开：标题栏不在任何屏幕范围内时，只保留窗口大小。"""
    m = re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", geometry)
    if not m:
        return geometry
    w, h, x, y = map(int, m.groups())
    vx, vy = root.winfo_vrootx(), root.winfo_vrooty()
    vw, vh = root.winfo_vrootwidth(), root.winfo_vrootheight()
    if x + w < vx + 80 or x > vx + vw - 80 or y < vy - 20 or y > vy + vh - 60:
        return f"{w}x{h}"
    return geometry


def build_regex(pattern, regex=False, case=False, word=False):
    p = pattern if regex else re.escape(pattern)
    if word:
        p = r"(?<!\w)(?:" + p + r")(?!\w)"
    flags = re.MULTILINE | (0 if case else re.IGNORECASE)
    return re.compile(p, flags)


def sub_range(rx, fn, content, lo, hi):
    """替换 content[lo:hi] 中的匹配，返回 (这一段的新内容, 次数)。

    匹配时能看到范围之外的文字，因此全字匹配、^、(?<=a) 等在范围边缘的结果与查找时相同。
    """
    if lo == 0 and hi == len(content):
        return rx.subn(fn, content)
    out, pos, n = [], lo, 0
    for m in rx.finditer(content, lo):
        if m.end() > hi and m.start() < hi:  # 超出范围的匹配，截到范围末尾再试一次
            m = rx.match(content, m.start(), hi)
            if not m:
                break
        if m.start() > hi or m.end() > hi or m.start() == hi > lo and content[hi - 1] == "\n":
            break  # 范围以换行结束时，不包括下一行的开头
        out += content[pos:m.start()], fn(m)
        pos = m.end()
        n += 1
    out.append(content[pos:hi])
    return "".join(out), n


# ----------------------------------------------------------------------------
# 编辑器标签页
# ----------------------------------------------------------------------------
class EditorTab(tk.Frame):
    counter = 0

    def __init__(self, app):
        super().__init__(app.container, bd=0)
        self.app = app
        th = app.theme
        s = app.settings
        self.path = None
        self.encoding = s["default_encoding"]
        self.eol = s["default_eol"]
        self.mtime = None
        self.missing = False         # 磁盘上的文件已被删除
        self.lossy = False           # 打开时有无法解码的字节，保存会改变这些字节
        self.read_encoding = None    # 自动识别不可靠时，重新读取该文件要用的编码
        self._found = None           # 全部匹配 (区间, 起点, LineIndex)；只有可见的部分加上高亮
        self._found_sel = None       # 查找功能选中的范围（区别于用户自己选的）
        self._overwrite_pos = None
        EditorTab.counter += 1
        self.untitled_name = f"无标题 {EditorTab.counter}"
        self._gutter_job = None
        self._marks_job = None

        self.gutter = tk.Canvas(self, width=56, bd=0, highlightthickness=0, takefocus=0, cursor="arrow")
        self.text = tk.Text(
            self, wrap="char" if s["wrap"] else "none", undo=True, maxundo=-1,
            autoseparators=True, font=app.font, bd=0, highlightthickness=0,
            padx=10, pady=6, insertwidth=2, tabstyle="wordprocessor", spacing1=1, spacing3=1,
            blockcursor=app.overwrite,
        )
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.text.yview,
                                 style="Hana.Vertical.TScrollbar")
        self.hsb = ttk.Scrollbar(self, orient="horizontal", command=self.text.xview,
                                 style="Hana.Horizontal.TScrollbar")
        self.text.configure(yscrollcommand=self._on_yscroll, xscrollcommand=self._on_xscroll)
        self.gutter.grid(row=0, column=0, sticky="ns")
        self.text.grid(row=0, column=1, sticky="nsew")
        self.vsb.grid(row=0, column=2, sticky="ns")
        self.hsb.grid(row=1, column=1, sticky="ew")
        if s["wrap"]:
            self.hsb.grid_remove()
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        th.paint(self, bg="editor_bg")
        th.paint(self.gutter, bg="editor_bg")
        th.paint(self.text, bg="editor_bg", fg="editor_fg", insertbackground="caret",
                 selectbackground="select", selectforeground="editor_fg",
                 inactiveselectbackground="select")
        th.on_change(self.restyle)
        self.restyle()
        self.apply_font()

        t = self.text
        w = str(t)
        self.tk.call("rename", w, w + "_orig")
        self.tk.call("interp", "alias", "", w, "", "::hana_text_proxy", w + "_orig", w)

        t.bind("<<TextChanged>>", self._on_text_changed)
        t.bind("<<CursorMoved>>", self._on_cursor_moved)
        t.bind("<<Modified>>", lambda e: app.update_tab_title(self))
        t.bind("<Configure>", lambda e: self.schedule_redraw())
        t.bind("<Return>", self._on_return)
        t.bind("<KP_Enter>", self._on_return)
        t.bind("<Key>", self._on_key)
        t.bind("<Insert>", self._on_insert_key)
        t.bind("<Escape>", lambda e: (app.findbar.close(), self.clear_found()))
        t.bind("<Control-MouseWheel>", self._on_ctrl_wheel)
        t.bind("<Button-3>", self._context_menu)
        t.bind("<FocusIn>", lambda e: app.update_status())
        app.bind_shortcuts(t)

        self.gutter.bind("<Button-1>", self._gutter_click)
        self.gutter.bind("<B1-Motion>", self._gutter_drag)
        self.gutter.bind("<MouseWheel>", lambda e: t.yview_scroll(-(e.delta // 120) * 3, "units"))

    def restyle(self):
        if not self.winfo_exists():
            return False
        p = self.app.theme.p
        t = self.text
        t.tag_configure("curline", background=p["curline"])
        t.tag_configure("zenkaku", background=p["zenkaku"])
        t.tag_configure("found", background=p["found"])
        self.show_scope()
        t.tag_lower("scope")
        t.tag_lower("curline")
        t.tag_raise("sel")
        self.schedule_redraw()

    # ---- 基本信息 -------------------------------------------------------
    def name(self):
        return os.path.basename(self.path) if self.path else self.untitled_name

    def modified(self):
        try:
            return bool(self.text.edit_modified())
        except tk.TclError:
            return False

    def get_content(self):
        return self.text.get("1.0", "end-1c")

    def is_pristine(self):
        return self.path is None and not self.modified() and not self.get_content()

    def as_source(self, force_buffer=False):
        if self.path and not self.modified() and not force_buffer:
            return Source(path=self.path, encoding=self.read_encoding)
        return Source(path=self.path, getter=self.get_content, format=lambda: (self.encoding, self.eol),
                      label=f"{self.name()}（编辑器中的内容）")

    def destroy(self):
        for job in (self._gutter_job, self._marks_job):
            if job is not None:
                self.after_cancel(job)
        self._gutter_job = self._marks_job = None
        super().destroy()

    def set_loaded(self, path, content, encoding, eol, mtime, keep_position=False):
        t = self.text
        pos, top = t.index("insert"), t.yview()[0]
        t.delete("1.0", "end")
        t.insert("1.0", content)
        t.edit_reset()
        t.edit_modified(False)
        self.path = os.path.abspath(path)
        self.encoding, self.eol = encoding, eol
        self.mtime = mtime
        self.missing = False
        self._found_sel = None
        if keep_position:
            self.restore_cursor(pos)
            t.yview_moveto(top)
        else:
            t.mark_set("insert", "1.0")
            t.see("1.0")
        self.app.update_tab_title(self)
        self.schedule_redraw()

    # ---- 外观 -----------------------------------------------------------
    def apply_font(self):
        width = self.app.font.measure(" " * max(1, int(self.app.settings["tab_width"])))
        self.text.configure(tabs=(width,))
        self.schedule_redraw()

    def apply_view_settings(self):
        s = self.app.settings
        self.text.configure(wrap="char" if s["wrap"] else "none")
        if s["wrap"]:
            self.hsb.grid_remove()
        else:
            self.hsb.grid()
        self._update_curline()
        self.schedule_redraw()

    def schedule_redraw(self):
        if self._gutter_job is None:
            self._gutter_job = self.after_idle(self.redraw_gutter)
        if self._marks_job is not None:
            self.after_cancel(self._marks_job)
        self._marks_job = self.after(120, self.update_visible_marks)

    def _on_yscroll(self, first, last):
        self.vsb.set(first, last)
        self.schedule_redraw()

    def _on_xscroll(self, first, last):
        self.hsb.set(first, last)
        self.schedule_redraw()

    def _on_text_changed(self, event=None):
        self._found = None  # 位置已经变化；现有的高亮保留到重新查找为止
        self.schedule_redraw()
        self._update_curline()
        if self.app.current_tab() is self:
            self.app.update_status()
            self.app.findbar.content_changed()

    def _on_cursor_moved(self, event=None):
        self._update_curline()
        if self._gutter_job is None:
            self._gutter_job = self.after_idle(self.redraw_gutter)
        if self.app.current_tab() is self:
            self.app.update_status()

    def _update_curline(self):
        t = self.text
        t.tag_remove("curline", "1.0", "end")
        if self.app.settings["highlight_line"] and not t.tag_ranges("sel"):
            t.tag_add("curline", "insert linestart", "insert lineend +1c")

    def redraw_gutter(self):
        self._gutter_job = None
        c, t = self.gutter, self.text
        if not self.app.settings["show_line_numbers"]:
            c.grid_remove()
            return
        c.grid()
        p = self.app.theme.p
        f = self.app.font
        total = int(t.index("end-1c").split(".")[0])
        width = f.measure("0" * max(3, len(str(total)))) + 28
        if int(c.cget("width")) != width:
            c.configure(width=width)
        c.delete("all")
        height = t.winfo_height()
        ascent = f.metrics("ascent")
        cur = int(t.index("insert").split(".")[0])
        hl = self.app.settings["highlight_line"] and not t.tag_ranges("sel")
        split_long_lines(t)
        ln = int(t.index("@0,0").split(".")[0])
        first = ln
        while ln <= total:
            info = t.dlineinfo(f"{ln}.0")
            if info is None:
                if ln == first:  # 顶部是折行的后半段
                    ln += 1
                    continue
                break
            y = info[1]
            if y > height:
                break
            if ln == cur:
                if hl:
                    c.create_rectangle(0, y, width, y + info[3], fill=p["curline"], width=0)
                c.create_rectangle(0, y, 3, y + info[3], fill=p["accent"], width=0)
            c.create_text(width - 14, y + info[4] - ascent, anchor="ne", text=str(ln), font=f,
                          fill=p["gutter_cur"] if ln == cur else p["gutter_fg"])
            ln += 1

    def _visible_ranges(self):
        """可见范围（上下多算一些），返回 [(行号, 起始列, 结束列), ...]，结束列为 None 表示到行尾。

        很长的行只取屏幕上的一段：Tk 在一行内有大量标记时会非常慢。
        """
        t = self.text
        w, h = t.winfo_width(), t.winfo_height()
        split_long_lines(t)
        top, left = map(int, t.index("@0,0").split("."))
        bottom, right = map(int, t.index(f"@{w},{h}").split("."))
        total = int(t.index("end-1c").split(".")[0])
        wrap = self.app.settings["wrap"]
        out = []
        for ln in range(max(1, top - MARK_MARGIN), min(total, bottom + MARK_MARGIN) + 1):
            if t.compare(f"{ln}.{LONG_LINE}", ">=", f"{ln}.0 lineend"):
                out.append((ln, 0, None))
            elif top <= ln <= bottom:
                if wrap:
                    a, b = left if ln == top else 0, right if ln == bottom else None
                else:
                    info = t.dlineinfo(f"{ln}.0")
                    y = info[1] + 1 if info else 0
                    a, b = (int(t.index(f"@{x},{y}").split(".")[1]) for x in (0, w))
                out.append((ln, max(0, a - 200), None if b is None else b + 200))
        return out

    def update_visible_marks(self):
        """在可见范围内标出查找结果和全角空格（类似サクラエディタ的 □ 显示）。"""
        self._marks_job = None
        t = self.text
        t.tag_remove("zenkaku", "1.0", "end")
        zenkaku = self.app.settings["show_zenkaku"]
        if not zenkaku and not self._found:
            return
        ranges = self._visible_ranges()
        if zenkaku:
            for ln, a, b in ranges:
                chunk = t.get(f"{ln}.{a}", f"{ln}.0 lineend" if b is None else f"{ln}.{b}")
                for m in re.finditer("　+", chunk):
                    start = a + tk_len(chunk[:m.start()])
                    t.tag_add("zenkaku", f"{ln}.{start}", f"{ln}.{start + len(m.group())}")
        if self._found:
            self._mark_found(ranges)

    def _mark_found(self, ranges):
        spans, starts, li = self._found
        t = self.text
        t.tag_remove("found", "1.0", "end")
        indexes, done = [], 0
        for ln, a, b in ranges:
            if ln > len(li.starts):
                break
            start = li.starts[ln - 1]
            end = li.starts[ln] if ln < len(li.starts) else li.size
            lo = min(end, li.position(ln, a)) if a else start
            hi = end if b is None else min(end, li.position(ln, b))
            k = max(done, bisect.bisect_left(starts, lo))
            if k > done and spans[k - 1][1] > lo:  # 从前面延伸过来的匹配
                k -= 1
            while k < len(spans) and spans[k][0] < hi:
                indexes += map(li.index, spans[k])
                k += 1
            done = max(done, k)
        if indexes:
            t.tag_add("found", *indexes)

    def _gutter_click(self, event):
        idx = self.text.index(f"@0,{event.y}")
        self._gutter_anchor = idx
        self.text.tag_remove("sel", "1.0", "end")
        self.text.tag_add("sel", f"{idx} linestart", f"{idx} lineend +1c")
        self.text.mark_set("insert", f"{idx} lineend +1c")
        self.text.focus_set()

    def _gutter_drag(self, event):
        anchor = getattr(self, "_gutter_anchor", None)
        if not anchor:
            return
        idx = self.text.index(f"@0,{event.y}")
        a, b = sorted((anchor, idx), key=lambda i: tuple(map(int, i.split("."))))
        self.text.tag_remove("sel", "1.0", "end")
        self.text.tag_add("sel", f"{a} linestart", f"{b} lineend +1c")
        self.text.mark_set("insert", f"{idx} lineend +1c")

    # ---- 键盘 / 鼠标 ----------------------------------------------------
    @contextlib.contextmanager
    def undo_group(self):
        """其中的所有修改合并为一次撤销。"""
        t = self.text
        t.configure(autoseparators=False)
        try:
            t.edit_separator()
            yield
            t.edit_separator()
        finally:
            t.configure(autoseparators=True)

    def _on_return(self, event):
        t = self.text
        with self.undo_group():
            if t.tag_ranges("sel"):
                t.delete("sel.first", "sel.last")
            line = t.get("insert linestart", "insert")
            indent = re.match(r"[ \t　]*", line).group(0)
            t.insert("insert", "\n" + indent)
        t.see("insert")
        return "break"

    def _on_insert_key(self, event):
        if event.state & 0x5:  # Shift+Insert 粘贴、Ctrl+Insert 复制
            return None
        self.app.toggle_overwrite()
        return "break"

    def _on_key(self, event):
        t = self.text
        if (not self.app.overwrite or not event.char or event.char < " " or event.char == "\x7f"
                or event.state & 0x4 or t.tag_ranges("sel")):
            return None
        t.configure(autoseparators=False)
        try:
            if t.index("insert") != self._overwrite_pos:  # 连续输入的文字合并为一次撤销
                t.edit_separator()
            for ch in event.char:
                if t.compare("insert", "<", "insert lineend"):
                    t.delete("insert")
                t.insert("insert", ch)
        finally:
            t.configure(autoseparators=True)
        self._overwrite_pos = t.index("insert")
        t.see("insert")
        return "break"

    def _on_ctrl_wheel(self, event):
        self.app.zoom(1 if event.delta > 0 else -1)
        return "break"

    def _context_menu(self, event):
        t = self.text
        if not t.tag_ranges("sel"):
            t.mark_set("insert", f"@{event.x},{event.y}")
        m = tk.Menu(self, tearoff=0)
        m.add_command(label="撤销", accelerator="Ctrl+Z", command=self.undo)
        m.add_command(label="重做", accelerator="Ctrl+Y", command=self.redo)
        m.add_separator()
        m.add_command(label="剪切", accelerator="Ctrl+X", command=lambda: t.event_generate("<<Cut>>"))
        m.add_command(label="复制", accelerator="Ctrl+C", command=lambda: t.event_generate("<<Copy>>"))
        m.add_command(label="粘贴", accelerator="Ctrl+V", command=lambda: t.event_generate("<<Paste>>"))
        m.add_separator()
        m.add_command(label="全选", accelerator="Ctrl+A", command=self.select_all)
        self.app.theme.style_menu(m)
        m.tk_popup(event.x_root, event.y_root)
        return "break"

    # ---- 编辑操作 -------------------------------------------------------
    def undo(self):
        try:
            self.text.edit_undo()
        except tk.TclError:
            self.bell()

    def redo(self):
        try:
            self.text.edit_redo()
        except tk.TclError:
            self.bell()

    def select_all(self):
        self.text.tag_add("sel", "1.0", "end-1c")
        self.text.mark_set("insert", "end-1c")

    def goto_line(self, line, col=0):
        t = self.text
        t.mark_set("insert", f"{line}.{col}")
        t.tag_remove("sel", "1.0", "end")
        t.see("insert")
        t.focus_set()

    def restore_cursor(self, index):
        """内容变化后放回光标。Tk 8.6 中表情符号占 2 列，停在中间时输入文字会把它拆成两半。"""
        t = self.text
        t.mark_set("insert", index)
        if "\udc00" <= t.get("insert") <= "\udfff":
            ln, col = t.index("insert").split(".")
            t.mark_set("insert", f"{ln}.{max(0, int(col) - 1)}")

    def replace_range(self, a, b, new, select=False):
        """把 a..b 替换为 new，作为一次撤销单位。"""
        t = self.text
        a = t.index(a)
        b = t.index(b)
        pos, top = t.index("insert"), t.yview()[0]
        with self.undo_group():
            t.delete(a, b)
            t.insert(a, new)
        if select:
            t.tag_remove("sel", "1.0", "end")
            t.tag_add("sel", a, f"{a}+{len(new)}c")
        self.restore_cursor(pos)
        t.yview_moveto(top)

    def transform_selection(self, fn):
        t = self.text
        if not t.tag_ranges("sel"):
            return False
        old = t.get("sel.first", "sel.last")
        new = fn(old)
        if new != old:
            self.replace_range("sel.first", "sel.last", new, select=True)
        return True

    def tabs_to_spaces(self, width):
        t = self.text
        prefix = t.get("sel.first linestart", "sel.first") if t.tag_ranges("sel") else ""
        return self.transform_selection(lambda s: expand_tabs(s, width, prefix))

    # ---- 查找 / 替换 ----------------------------------------------------
    def remember_scope(self):
        """记住用户自己选择的范围，供「仅在选区内替换」使用（查找会移动选区）。"""
        t = self.text
        if t.tag_ranges("sel"):
            r = (t.index("sel.first"), t.index("sel.last"))
            if r != self._found_sel:
                self.set_scope(*r)

    def set_scope(self, a, b):
        self.clear_scope()
        self.text.tag_add("scope", a, b)

    def clear_scope(self):
        self.text.tag_remove("scope", "1.0", "end")

    def scope(self):
        r = self.text.tag_ranges("scope")
        return (self.text.index(r[0]), self.text.index(r[-1])) if r else None

    def show_scope(self):
        on = self.app.find_opts["insel"]
        self.text.tag_configure("scope", background=self.app.theme.p["zenkaku"] if on else "")

    def selection_in_scope(self):
        t, r = self.text, self.scope()
        return bool(r and t.tag_ranges("sel")
                    and t.compare("sel.first", ">=", r[0]) and t.compare("sel.last", "<=", r[1]))

    def mark_selection_found(self):
        t = self.text
        self._found_sel = (t.index("sel.first"), t.index("sel.last")) if t.tag_ranges("sel") else None

    def find(self, rx, backwards=False, start=None, seconds=None):
        """查找并选中。返回 None=未找到，否则 (是否绕回, 匹配起点偏移)。"""
        t = self.text
        self.remember_scope()
        content = self.get_content()
        li = LineIndex(content)
        if start is not None:
            a = b = start
        elif t.tag_ranges("sel"):
            a, b = li.offset(t, "sel.first"), li.offset(t, "sel.last")
        else:
            a = b = li.offset(t, "insert")

        def forward():
            m = rx.search(content, b)
            if m and start is None and m.start() == m.end() == b:
                m = rx.search(content, b + 1) if b < len(content) else None
            return (m, False) if m else (rx.search(content), True)

        def backward():
            m = last = None
            for last in rx.finditer(content):
                if last.end() <= a and not last.start() == last.end() == a:
                    m = last
                elif last.start() >= a and m:
                    break
            return (m, False) if m else (last, True)

        m, wrapped = run_limited(backward if backwards else forward, seconds or SEARCH_SECONDS)
        if m is None:
            return None
        i1, i2 = li.index(m.start()), li.index(m.end())
        t.tag_remove("sel", "1.0", "end")
        t.tag_add("sel", i1, i2)
        self.mark_selection_found()
        t.mark_set("insert", i1 if backwards else i2)
        t.see(i1)
        t.see("insert")
        self._update_curline()
        return wrapped, m.start()

    def mark_all(self, rx, seconds=None):
        """标记全部匹配，返回各匹配起点（偏移）的列表。"""
        self.clear_found()
        content = self.get_content()
        spans = run_limited(lambda: [m.span() for m in rx.finditer(content) if m.start() != m.end()],
                            seconds or SEARCH_SECONDS)
        starts = [s for s, _ in spans]
        self._found = (spans, starts, LineIndex(content))
        self._mark_found(self._visible_ranges())
        return starts

    def clear_found(self):
        self._found = None
        self.text.tag_remove("found", "1.0", "end")

    def cursor_offset(self):
        content = self.text.get("1.0", "insert")
        return len(content)

    def replace_current(self, rx, repl, regex):
        t = self.text
        if not t.tag_ranges("sel"):
            return False
        # 在全文中匹配，这样 (?<=a)b 之类依赖前后文字的表达式也能替换
        content = self.get_content()
        li = LineIndex(content)
        a, b = li.offset(t, "sel.first"), li.offset(t, "sel.last")
        m = run_limited(lambda: rx.match(content, a), SEARCH_SECONDS)
        if not m or m.end() != b:
            return False
        new = m.expand(repl) if regex else repl
        start = t.index("sel.first")
        in_scope = self.selection_in_scope()
        with self.undo_group():
            t.delete("sel.first", "sel.last")
            t.insert(start, new)
        end = t.index(f"{start}+{len(new)}c")
        if in_scope:
            t.tag_add("scope", start, end)
        t.mark_set("insert", end)
        return True

    def replace_all(self, rx, repl, regex, in_selection):
        t = self.text
        content = self.get_content()
        a, b = self.scope() if in_selection else ("1.0", "end-1c")
        lo, hi = map(LineIndex(content).offset, (t, t), (a, b)) if in_selection else (0, len(content))
        fn = (lambda m: m.expand(repl)) if regex else (lambda m: repl)
        new, n = run_limited(lambda: sub_range(rx, fn, content, lo, hi), SEARCH_SECONDS)
        if n:
            self.replace_range(a, b, new, select=in_selection)
            if in_selection:
                self.set_scope(a, f"{a}+{len(new)}c")
                self.mark_selection_found()
        return n


# ----------------------------------------------------------------------------
# 浮动查找栏（类似 VS Code）
# ----------------------------------------------------------------------------
class FindBar(tk.Frame):
    def __init__(self, app):
        super().__init__(app.container, bd=0, highlightthickness=1)
        self.app = app
        th = app.theme
        self.visible = False
        self._live_job = None
        self._live_move = False
        self._origin = 0
        self._hist_pos = -1
        self.starts = []
        self._slow = None     # 上次即时查找超时的条件，内容变化时不再自动重试
        th.paint(self, bg="panel", highlightbackground="border", highlightcolor="border")

        self.expand = FlatButton(self, th, th.icon("right"), self.toggle_replace, tooltip="显示 / 隐藏替换",
                                 size=9, bg="panel", padx=6, pady=4)
        self.expand.grid(row=0, column=0, rowspan=2, sticky="ns", padx=(4, 2), pady=6)
        self.find_var = tk.StringVar()
        self.repl_var = tk.StringVar()
        self.entry = dark_entry(th, self, textvariable=self.find_var, width=30)
        self.entry.grid(row=0, column=1, sticky="ew", padx=4, pady=(8, 4), ipady=4)
        o = app.find_opts
        self.case_btn = FlatButton(self, th, "Aa", self._toggled, tooltip="区分大小写", icon=False,
                                   bg="panel", toggle=True, padx=6, pady=3)
        self.word_btn = FlatButton(self, th, "ab", self._toggled, tooltip="全字匹配", icon=False,
                                   bg="panel", toggle=True, padx=6, pady=3)
        self.regex_btn = FlatButton(self, th, ".*", self._toggled, tooltip="正则表达式", icon=False,
                                    bg="panel", toggle=True, padx=6, pady=3)
        for i, (b, key) in enumerate(((self.case_btn, "case"), (self.word_btn, "word"), (self.regex_btn, "regex"))):
            b.set_on(o[key])
            b.grid(row=0, column=2 + i, padx=1, pady=(8, 4))
        self.count = tk.Label(self, width=11, anchor="w", font=th.ui_small)
        th.paint(self.count, bg="panel", fg="dim")
        self.count.grid(row=0, column=5, padx=(8, 2))
        for i, (icon, cmd, tip) in enumerate((("up", lambda: app.find_next(backwards=True), "上一个 (Shift+Enter)"),
                                              ("down", lambda: app.find_next(), "下一个 (Enter)"),
                                              ("close", self.close, "关闭 (Esc)"))):
            FlatButton(self, th, th.icon(icon), cmd, tooltip=tip, size=9, bg="panel",
                       padx=7, pady=4).grid(row=0, column=6 + i, padx=1, pady=(8, 4))
        self.repl_row = tk.Frame(self, bd=0)
        th.paint(self.repl_row, bg="panel")
        self.repl_entry = dark_entry(th, self, textvariable=self.repl_var, width=30)
        self.insel_btn = FlatButton(self, th, "选区", self._toggled, tooltip="仅在选区内替换", icon=False,
                                    bg="panel", toggle=True, padx=6, pady=3)
        self.insel_btn.set_on(o["insel"])
        self.repl_btn = FlatButton(self, th, "替换", lambda: app.replace_one(), icon=False, bg="panel",
                                   tooltip="替换当前匹配并查找下一个", padx=8, pady=3)
        self.repl_all_btn = FlatButton(self, th, "全部替换", lambda: app.replace_all(), icon=False,
                                       bg="panel", padx=8, pady=3)
        self.columnconfigure(1, weight=1)

        for e in (self.entry, self.repl_entry):
            e.bind("<Return>", lambda ev: (app.find_next(), "break")[1])
            e.bind("<Shift-Return>", lambda ev: (app.find_next(backwards=True), "break")[1])
            e.bind("<Escape>", lambda ev: self.close())
            e.bind("<F3>", lambda ev: app.find_next())
            e.bind("<Shift-F3>", lambda ev: app.find_next(backwards=True))
            app.bind_shortcuts(e, skip=("<Control-a>", "<Control-A>", "<Control-h>", "<Control-H>"))
        self.entry.bind("<Up>", lambda ev: self._history(1))
        self.entry.bind("<Down>", lambda ev: self._history(-1))
        self.repl_entry.bind("<Return>", lambda ev: (app.replace_one(), "break")[1])
        self.find_var.trace_add("write", lambda *a: self._schedule_live())
        self.replace_shown = False

    def _toggled(self):
        o = self.app.find_opts
        insel = o["insel"]
        o.update(case=self.case_btn.on, word=self.word_btn.on, regex=self.regex_btn.on, insel=self.insel_btn.on)
        if o["insel"] != insel:
            for tab in self.app.tabs():
                tab.remember_scope()
                tab.show_scope()
            return
        self._schedule_live(0)

    def toggle_replace(self, show=None):
        self.replace_shown = (not self.replace_shown) if show is None else show
        th = self.app.theme
        self.expand.configure(text=th.icon("down") if self.replace_shown else th.icon("right"))
        if self.replace_shown:
            self.repl_entry.grid(row=1, column=1, sticky="ew", padx=4, pady=(0, 8), ipady=4)
            self.insel_btn.grid(row=1, column=2, columnspan=2, sticky="w", padx=1, pady=(0, 8))
            self.repl_btn.grid(row=1, column=4, columnspan=2, sticky="w", padx=(4, 1), pady=(0, 8))
            self.repl_all_btn.grid(row=1, column=6, columnspan=3, sticky="w", padx=1, pady=(0, 8))
        else:
            for w in (self.repl_entry, self.insel_btn, self.repl_btn, self.repl_all_btn):
                w.grid_remove()

    def open(self, replace=False, initial=None):
        tab = self.app.current_tab()
        if initial:
            self.find_var.set(initial)
            if tab:  # 选中的文字用作查找内容，不算「选区」
                tab.mark_selection_found()
        elif tab:
            tab.remember_scope()
        if not self.visible:
            self.place(relx=1.0, x=-26, y=8, anchor="ne")
            self.visible = True
        self.lift()
        self.toggle_replace(True if replace else self.replace_shown)
        self._origin = tab.cursor_offset() if tab else 0
        target = self.repl_entry if replace and self.find_var.get() and not initial else self.entry
        target.focus_set()
        target.select_range(0, "end")
        self._schedule_live(0)

    def close(self):
        if self.visible:
            self.place_forget()
            self.visible = False
        tab = self.app.current_tab()
        if tab:
            tab.clear_found()
            tab.text.focus_set()
        for tab in self.app.tabs():
            tab.clear_scope()

    def content_changed(self):
        if self.visible and self.find_var.get() and not (self._live_job and self._live_move):
            self._schedule_live(400, move=False)

    def _schedule_live(self, delay=150, move=True):
        if self._live_job:
            self.after_cancel(self._live_job)
        self._live_move = move
        self._live_job = self.after(delay, lambda: self._live(move))

    def _live(self, move=True):
        """输入时即时高亮所有匹配，并选中光标之后的第一个。"""
        self._live_job = None
        app = self.app
        self.sync_opts()
        self.starts = []
        tab = app.current_tab()
        if not tab or not self.visible:
            return
        if not app.find_opts["pattern"]:
            tab.clear_found()
            self.set_count("", ok=True)
            return
        if len(tab.get_content()) > LIVE_SEARCH_LIMIT:
            self.set_count("按 Enter 查找", ok=True)
            return
        rx = app.regex(quiet=True)
        if rx is None:
            tab.clear_found()
            self.set_count("正则有误", ok=False)
            return
        if not move and rx == self._slow:
            self.set_count("匹配超时", ok=False)
            return
        self._slow = None
        try:
            self.starts = tab.mark_all(rx, LIVE_SEARCH_SECONDS)
            r = tab.find(rx, start=self._origin, seconds=LIVE_SEARCH_SECONDS) if move else None
        except RegexTimeout:
            self._slow = rx
            self.set_count("匹配超时", ok=False)
            return
        if not self.starts:
            # ^、$ 之类只匹配位置、没有文字可以高亮
            zero = r or rx.search(tab.get_content())
            self.set_count("匹配空位置" if zero else "无结果", ok=bool(zero))
            return
        if move:
            if r:
                self.update_position(r[1])
        else:
            self.set_count(f"{len(self.starts)} 处", ok=True)

    def sync_opts(self):
        self.app.find_opts["pattern"] = self.find_var.get()
        self.app.find_opts["replace"] = self.repl_var.get()

    def update_position(self, start):
        starts = self.starts
        i = bisect.bisect_left(starts, start)
        if i < len(starts) and starts[i] == start:
            self.set_count(f"{i + 1} / {len(starts)}", ok=True)
        else:  # 只匹配位置，或内容刚变化、即将重新统计
            self.set_count("")

    def set_count(self, text, ok=True):
        p = self.app.theme.p
        self.count.configure(text=text, fg=p["dim"] if ok else p["accent_hi"])

    def _history(self, step):
        hist = self.app.find_history
        if not hist:
            return "break"
        self._hist_pos = max(-1, min(len(hist) - 1, self._hist_pos + step))
        self.find_var.set(hist[self._hist_pos] if self._hist_pos >= 0 else "")
        self.entry.icursor("end")
        return "break"


class GotoBar(tk.Frame):
    """浮动的「跳转到行」输入栏。"""

    def __init__(self, app):
        super().__init__(app.container, bd=0, highlightthickness=1)
        self.app = app
        th = app.theme
        th.paint(self, bg="panel", highlightbackground="border", highlightcolor="border")
        self.label = tk.Label(self, text="跳转到行", font=th.ui_font, padx=10)
        th.paint(self.label, bg="panel", fg="text")
        self.label.pack(side="left")
        self.var = tk.StringVar()
        self.entry = dark_entry(th, self, textvariable=self.var, width=10)
        self.entry.pack(side="left", padx=4, pady=8, ipady=4)
        self.hint = tk.Label(self, font=th.ui_small, padx=10)
        th.paint(self.hint, bg="panel", fg="dim")
        self.hint.pack(side="left")
        self.entry.bind("<Return>", self._go)
        self.entry.bind("<Escape>", lambda e: self.close())
        self.entry.bind("<FocusOut>", lambda e: self.after(100, self.close))

    def open(self):
        tab = self.app.current_tab()
        if not tab:
            return
        total = int(tab.text.index("end-1c").split(".")[0])
        cur = int(tab.text.index("insert").split(".")[0])
        self.hint.configure(text=f"当前第 {cur} 行，共 {total} 行")
        self.var.set(str(cur))
        self.place(relx=0.5, y=8, anchor="n")
        self.lift()
        self.entry.focus_set()
        self.entry.select_range(0, "end")

    def close(self):
        self.place_forget()

    def _go(self, event=None):
        tab = self.app.current_tab()
        try:
            n = int(self.var.get().strip())
        except ValueError:
            self.bell()
            return "break"
        self.close()
        if tab:
            total = int(tab.text.index("end-1c").split(".")[0])
            tab.goto_line(max(1, min(total, n)))
        return "break"


# ----------------------------------------------------------------------------
# 字体对话框
# ----------------------------------------------------------------------------
class FontDialog(tk.Toplevel):
    SAMPLE = "Hana Editor 0123456789 abcABC\nあいうえお アイウエオ 漢字 中文 简体 繁體"

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        th = app.theme
        self.title("字体设置")
        self.transient(app.root)
        self.resizable(False, False)
        th.paint(self, bg="panel")
        self.families = sorted({f for f in tkfont.families(self) if not f.startswith("@")})
        self.fam = app.font.cget("family")
        self.size_var = tk.StringVar(value=str(app.font.cget("size")))
        self.filter_var = tk.StringVar()
        self.preview_font = tkfont.Font(self, family=self.fam, size=app.font.cget("size"))

        frm = tk.Frame(self, padx=16, pady=14)
        th.paint(frm, bg="panel")
        frm.pack(fill="both", expand=True)

        def label(text, **grid):
            w = tk.Label(frm, text=text, font=th.ui_font)
            th.paint(w, bg="panel", fg="dim")
            w.grid(sticky="w", **grid)

        label("字体（输入可筛选）", row=0, column=0)
        fe = dark_entry(th, frm, textvariable=self.filter_var)
        fe.grid(row=1, column=0, sticky="ew", ipady=4)
        lf = tk.Frame(frm)
        lf.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
        self.listbox = tk.Listbox(lf, height=12, width=34, exportselection=False, relief="flat",
                                  highlightthickness=1, activestyle="none", font=th.ui_font)
        th.paint(self.listbox, bg="entry_bg", fg="editor_fg", selectbackground="accent",
                 selectforeground="on_accent", highlightbackground="entry_border", highlightcolor="accent")
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.listbox.yview, style="Hana.Vertical.TScrollbar")
        self.listbox.configure(yscrollcommand=sb.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        label("大小", row=0, column=1, padx=(14, 0))
        se = dark_entry(th, frm, textvariable=self.size_var, width=6)
        se.grid(row=1, column=1, sticky="nw", padx=(14, 0), ipady=4)
        label("预览", row=3, column=0, pady=(12, 4))
        self.preview = tk.Label(frm, text=self.SAMPLE, font=self.preview_font, anchor="w",
                                justify="left", padx=12, pady=10)
        th.paint(self.preview, bg="editor_bg", fg="editor_fg")
        self.preview.grid(row=4, column=0, columnspan=2, sticky="ew")
        bf = tk.Frame(frm)
        th.paint(bf, bg="panel")
        bf.grid(row=5, column=0, columnspan=2, sticky="e", pady=(14, 0))
        ok = FlatButton(bf, th, "确定", self.ok, icon=False, bg="accent", fg="on_accent", padx=18)
        ok.pack(side="left", padx=4)
        FlatButton(bf, th, "取消", self.destroy, icon=False, bg="hover", padx=18).pack(side="left")

        self.filter_var.trace_add("write", lambda *a: self._fill())
        self.size_var.trace_add("write", lambda *a: self._update_preview())
        self.listbox.bind("<<ListboxSelect>>", self._on_select)
        self.bind("<Return>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self._fill()
        th.titlebar(self)
        self.grab_set()
        fe.focus_set()

    def _fill(self):
        q = self.filter_var.get().lower()
        self.listbox.delete(0, "end")
        self.shown = [f for f in self.families if q in f.lower()]
        for f in self.shown:
            self.listbox.insert("end", f)
        if self.fam in self.shown:
            i = self.shown.index(self.fam)
            self.listbox.selection_set(i)
            self.listbox.see(i)

    def _size(self):
        try:
            return max(6, min(72, int(self.size_var.get())))
        except ValueError:
            return None

    def _on_select(self, event=None):
        sel = self.listbox.curselection()
        if sel:
            self.fam = self.shown[sel[0]]
            self._update_preview()

    def _update_preview(self):
        size = self._size()
        if size:
            self.preview_font.configure(family=self.fam, size=size)

    def ok(self):
        self.app.set_font(self.fam, self._size() or self.app.font.cget("size"))
        self.destroy()


# ----------------------------------------------------------------------------
# 主程序
# ----------------------------------------------------------------------------
class App:
    def __init__(self, root, files=(), diff=None):
        self.root = root
        detect_wide(root)
        self.settings = load_settings()
        self.overwrite = False
        self.find_opts = {"pattern": "", "replace": "", "case": False, "regex": False,
                          "word": False, "insel": False}
        self.find_history = []
        self.diff_windows = []
        self._tabs = []
        self._current = None
        self._ext_job = None
        self._asking = False
        self._flash_job = None

        root.title(APP_NAME)
        if os.path.isfile(ICON_PATH):
            try:
                root.iconbitmap(default=ICON_PATH)  # 也会用于所有子窗口
            except tk.TclError:
                pass
        root.geometry(visible_geometry(root, self.settings["geometry"]))
        root.minsize(640, 360)
        self.theme = Theme(root, self.settings["theme"])
        th = self.theme
        th.paint(root, bg="chrome")
        family = self.settings["font_family"] or pick_font_family(root)
        self.font = tkfont.Font(root, family=family, size=int(self.settings["font_size"]))
        self.default_font_size = 11
        root.tk.eval(PROXY_TCL)

        self.shortcuts = self._shortcut_table()
        self._build_menus()
        self._build_header()
        self._build_statusbar()
        self.tabbar = TabBar(root, th, self.select_tab, self.close_tab, self._tab_menu, self.new_tab)
        self.tabbar.pack(side="top", fill="x")
        self.container = tk.Frame(root, bd=0)
        th.paint(self.container, bg="editor_bg")
        self.container.pack(side="top", fill="both", expand=True)
        self.findbar = FindBar(self)
        self.gotobar = GotoBar(self)

        self.bind_shortcuts(root)
        root.protocol("WM_DELETE_WINDOW", self.exit)
        root.bind("<FocusIn>", self._on_focus_in, add="+")
        th.on_change(self._on_theme_changed)
        self.drop = dnd.DropTarget(root, self._on_drop)

        for f in files:
            self.open_path(f)
        if not self._tabs:
            self.new_tab()
        if self.settings["zoomed"]:
            try:
                root.state("zoomed")
            except tk.TclError:
                pass
        th.titlebar(root)
        if diff:
            sides = [Source(path=p) if p else None for p in diff]
            root.after(100, lambda: DiffWindow(self, *sides))

    # ---- UI 构建 --------------------------------------------------------
    def _shortcut_table(self):
        def shift(e):
            return bool(e.state & 0x1)
        return [
            (("<Control-n>", "<Control-N>"), lambda e: self.new_tab()),
            (("<Control-o>", "<Control-O>"), lambda e: self.open_dialog()),
            (("<Control-s>", "<Control-S>"), lambda e: self.save_as() if shift(e) else self.save()),
            (("<Control-w>", "<Control-W>"), lambda e: self.close_tab()),
            (("<Control-f>", "<Control-F>"), lambda e: self.show_find()),
            (("<Control-r>", "<Control-R>", "<Control-h>", "<Control-H>"),
             lambda e: self.show_find(replace=True)),
            (("<Control-g>", "<Control-G>", "<Control-j>", "<Control-J>"), lambda e: self.goto_line()),
            (("<Control-a>", "<Control-A>"), lambda e: self._tab_call("select_all")),
            (("<F3>",), lambda e: self.find_next()),
            (("<Shift-F3>",), lambda e: self.find_next(backwards=True)),
            (("<Control-Tab>",), lambda e: self.cycle_tab(-1 if shift(e) else 1)),
            (("<Control-plus>", "<Control-equal>", "<Control-semicolon>", "<Control-KP_Add>"),
             lambda e: self.zoom(1)),
            (("<Control-minus>", "<Control-KP_Subtract>"), lambda e: self.zoom(-1)),
            (("<Control-0>", "<Control-KP_0>"), lambda e: self.zoom(0)),
            (("<Control-d>", "<Control-D>"), lambda e: self.diff_dialog() if shift(e) else None),
            # 屏蔽 Tk 自带的 Emacs 风格快捷键，避免误操作
            (("<Control-k>", "<Control-t>", "<Control-b>", "<Control-e>", "<Control-p>"), lambda e: None),
        ]

    def bind_shortcuts(self, widget, skip=()):
        for seqs, fn in self.shortcuts:
            for seq in seqs:
                if seq not in skip:
                    widget.bind(seq, lambda e, f=fn: (f(e), "break")[1])

    def _build_menus(self):
        self.enc_var = tk.StringVar()
        self.eol_var = tk.StringVar()
        self.theme_var = tk.StringVar(value=self.theme.name)
        self.view_vars = {k: tk.BooleanVar(value=self.settings[k]) for k in
                          ("wrap", "show_line_numbers", "highlight_line", "show_zenkaku")}
        menus = {}

        fm = tk.Menu(self.root, tearoff=0)
        fm.add_command(label="新建", accelerator="Ctrl+N", command=self.new_tab)
        fm.add_command(label="打开...", accelerator="Ctrl+O", command=self.open_dialog)
        self.recent_menu = tk.Menu(fm, tearoff=0, postcommand=self._fill_recent)
        fm.add_cascade(label="最近打开的文件", menu=self.recent_menu)
        reopen = tk.Menu(fm, tearoff=0)
        for key in textio.ENCODING_ORDER:
            reopen.add_command(label=textio.enc_name(key), command=lambda k=key: self.reopen_with(k))
        fm.add_cascade(label="用指定编码重新打开", menu=reopen)
        fm.add_separator()
        fm.add_command(label="保存", accelerator="Ctrl+S", command=self.save)
        fm.add_command(label="另存为...", accelerator="Ctrl+Shift+S", command=self.save_as)
        fm.add_command(label="全部保存", command=self.save_all)
        fm.add_separator()
        self.enc_menu = tk.Menu(fm, tearoff=0)
        for key in textio.ENCODING_ORDER:
            self.enc_menu.add_radiobutton(label=textio.enc_name(key), value=key, variable=self.enc_var,
                                          command=lambda k=key: self.set_encoding(k))
        fm.add_cascade(label="保存时的编码", menu=self.enc_menu)
        self.eol_menu = tk.Menu(fm, tearoff=0)
        for eol, label in (("\r\n", "CRLF (Windows)"), ("\n", "LF (Unix / macOS)"), ("\r", "CR (旧 Mac)")):
            self.eol_menu.add_radiobutton(label=label, value=eol, variable=self.eol_var,
                                          command=lambda v=eol: self.set_eol(v))
        fm.add_cascade(label="换行符", menu=self.eol_menu)
        fm.add_separator()
        fm.add_command(label="关闭标签", accelerator="Ctrl+W", command=self.close_tab)
        fm.add_command(label="退出", command=self.exit)
        menus["文件"] = fm

        em = tk.Menu(self.root, tearoff=0)
        em.add_command(label="撤销", accelerator="Ctrl+Z", command=lambda: self._tab_call("undo"))
        em.add_command(label="重做", accelerator="Ctrl+Y", command=lambda: self._tab_call("redo"))
        em.add_separator()
        em.add_command(label="剪切", accelerator="Ctrl+X", command=lambda: self._text_event("<<Cut>>"))
        em.add_command(label="复制", accelerator="Ctrl+C", command=lambda: self._text_event("<<Copy>>"))
        em.add_command(label="粘贴", accelerator="Ctrl+V", command=lambda: self._text_event("<<Paste>>"))
        em.add_command(label="全选", accelerator="Ctrl+A", command=lambda: self._tab_call("select_all"))
        em.add_separator()
        em.add_command(label="插入日期", command=lambda: self.insert_text(datetime.date.today().isoformat()))
        em.add_command(label="插入时间", command=lambda: self.insert_text(datetime.datetime.now().strftime("%H:%M:%S")))
        conv = tk.Menu(em, tearoff=0)
        conv.add_command(label="转为大写", command=lambda: self.transform(str.upper))
        conv.add_command(label="转为小写", command=lambda: self.transform(str.lower))
        conv.add_command(label="全角英数 → 半角", command=lambda: self.transform(to_hankaku))
        conv.add_command(label="半角英数 → 全角", command=lambda: self.transform(to_zenkaku))
        conv.add_command(label="制表符 → 空格", command=self.tabs_to_spaces)
        em.add_cascade(label="转换选中文字", menu=conv)
        em.add_command(label="删除行尾空白", command=self.trim_trailing)
        em.add_separator()
        em.add_command(label="切换插入 / 覆盖模式", accelerator="Insert", command=self.toggle_overwrite)
        menus["编辑"] = em

        sm = tk.Menu(self.root, tearoff=0)
        sm.add_command(label="查找...", accelerator="Ctrl+F", command=self.show_find)
        sm.add_command(label="查找下一个", accelerator="F3", command=lambda: self.find_next())
        sm.add_command(label="查找上一个", accelerator="Shift+F3", command=lambda: self.find_next(backwards=True))
        sm.add_command(label="替换...", accelerator="Ctrl+R", command=lambda: self.show_find(replace=True))
        sm.add_separator()
        sm.add_command(label="跳转到行...", accelerator="Ctrl+G", command=self.goto_line)
        menus["查找"] = sm

        vm = tk.Menu(self.root, tearoff=0)
        tm_ = tk.Menu(vm, tearoff=0)
        tm_.add_radiobutton(label="深色", value="dark", variable=self.theme_var, command=lambda: self.set_theme("dark"))
        tm_.add_radiobutton(label="浅色", value="light", variable=self.theme_var, command=lambda: self.set_theme("light"))
        vm.add_cascade(label="主题", menu=tm_)
        vm.add_separator()
        for key, label in (("wrap", "自动换行"), ("show_line_numbers", "显示行号"),
                           ("highlight_line", "高亮当前行"), ("show_zenkaku", "标出全角空格")):
            vm.add_checkbutton(label=label, variable=self.view_vars[key], command=lambda k=key: self.toggle_view(k))
        vm.add_separator()
        vm.add_command(label="字体...", command=lambda: FontDialog(self))
        vm.add_command(label="放大", accelerator="Ctrl++", command=lambda: self.zoom(1))
        vm.add_command(label="缩小", accelerator="Ctrl+-", command=lambda: self.zoom(-1))
        vm.add_command(label="恢复默认大小", accelerator="Ctrl+0", command=lambda: self.zoom(0))
        self.tabw_menu = tk.Menu(vm, tearoff=0)
        self.tabw_var = tk.IntVar(value=int(self.settings["tab_width"]))
        for n in (2, 4, 8):
            self.tabw_menu.add_radiobutton(label=f"{n} 个字符", value=n, variable=self.tabw_var,
                                           command=lambda n=n: self.set_tab_width(n))
        vm.add_cascade(label="制表符宽度", menu=self.tabw_menu)
        menus["视图"] = vm

        tlm = tk.Menu(self.root, tearoff=0)
        tlm.add_command(label="文件对比...", accelerator="Ctrl+Shift+D", command=self.diff_dialog)
        tlm.add_command(label="与磁盘上保存的版本对比", command=self.diff_with_saved)
        self.diff_tabs_menu = tk.Menu(tlm, tearoff=0, postcommand=self._fill_diff_tabs)
        tlm.add_cascade(label="与其他标签对比", menu=self.diff_tabs_menu)
        menus["工具"] = tlm

        hm = tk.Menu(self.root, tearoff=0)
        hm.add_command(label="快捷键一览", command=self.show_shortcuts)
        hm.add_command(label="关于 Hana Editor", command=self.show_about)
        menus["帮助"] = hm
        self.menus = menus
        for m in menus.values():
            self.theme.style_menu(m)

    def _build_header(self):
        th = self.theme
        GradientLine(self.root).pack(side="top", fill="x")
        hdr = tk.Frame(self.root, bd=0)
        th.paint(hdr, bg="chrome")
        hdr.pack(side="top", fill="x")
        Logo(hdr, th).pack(side="left", padx=(12, 8), pady=8)
        name = tk.Label(hdr, text="Hana", font=th.ui_bold)
        th.paint(name, bg="chrome", fg="editor_fg")
        name.pack(side="left", padx=(0, 10))
        for title, menu in self.menus.items():
            b = FlatButton(hdr, th, title, None, icon=False, padx=10, pady=4)
            b.command = lambda b=b, m=menu: m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
            b.pack(side="left", pady=6)
        right = tk.Frame(hdr, bd=0)
        th.paint(right, bg="chrome")
        right.pack(side="right", padx=8)
        tools = [("new", self.new_tab, "新建 (Ctrl+N)"), ("open", self.open_dialog, "打开 (Ctrl+O)"),
                 ("save", self.save, "保存 (Ctrl+S)"), None,
                 ("undo", lambda: self._tab_call("undo"), "撤销 (Ctrl+Z)"),
                 ("redo", lambda: self._tab_call("redo"), "重做 (Ctrl+Y)"), None,
                 ("find", self.show_find, "查找 (Ctrl+F)"),
                 ("replace", lambda: self.show_find(replace=True), "替换 (Ctrl+R)"),
                 ("goto", self.goto_line, "跳转到行 (Ctrl+G)"), None,
                 ("diff", self.diff_dialog, "文件对比 (Ctrl+Shift+D)"),
                 ("theme", self.toggle_theme, "切换深色 / 浅色主题")]
        for item in tools:
            if item is None:
                sep = tk.Frame(right, width=1, height=18)
                th.paint(sep, bg="border")
                sep.pack(side="left", padx=6)
            else:
                FlatButton(right, th, th.icon(item[0]), item[1], tooltip=item[2], size=11).pack(side="left", padx=1)

    def _build_statusbar(self):
        th = self.theme
        sb = tk.Frame(self.root, bd=0)
        th.paint(sb, bg="status_bg")
        sb.pack(side="bottom", fill="x")
        line = tk.Frame(self.root, height=1, bd=0)
        th.paint(line, bg="border")
        line.pack(side="bottom", fill="x")
        self.status_mode = FlatButton(sb, th, "插入", self.toggle_overwrite, icon=False, bg="accent",
                                      fg="on_accent", padx=12, pady=3, tooltip="插入 / 覆盖模式 (Insert)",
                                      font=th.ui_small)
        self.status_mode.pack(side="left")
        self.status_msg = tk.Label(sb, anchor="w", font=th.ui_small, padx=10)
        th.paint(self.status_msg, bg="status_bg", fg="dim")
        self.status_msg.pack(side="left", fill="x", expand=True)

        def item(tip=None, cmd=None):
            b = FlatButton(sb, th, "", cmd, icon=False, bg="status_bg", fg="dim", padx=10, pady=3,
                           tooltip=tip, font=th.ui_small)
            if cmd is None:
                b.configure(cursor="")
            b.pack(side="right")
            return b

        self.status_eol = item("换行符（点击切换）", lambda: self._popup(self.eol_menu, self.status_eol))
        self.status_enc = item("编码（点击切换）", lambda: self._popup(self.enc_menu, self.status_enc))
        self.status_zoom = item("字体大小（Ctrl+滚轮）")
        self.status_code = item("光标处的字符")
        self.status_sel = item()
        self.status_pos = item("跳转到行 (Ctrl+G)", self.goto_line)

    def _popup(self, menu, widget):
        self.theme.style_menu(menu)
        menu.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() - 4)

    # ---- 主题 -----------------------------------------------------------
    def set_theme(self, name):
        if name != self.theme.name:
            self.theme.switch(name)
            self.settings["theme"] = name
            save_settings(self.settings)
        self.theme_var.set(name)

    def toggle_theme(self):
        self.set_theme("light" if self.theme.name == "dark" else "dark")

    def _on_theme_changed(self):
        for m in self.menus.values():
            self.theme.style_menu(m)
        self.theme.titlebar(self.root)
        for w in self.root.winfo_children():
            if isinstance(w, tk.Toplevel):
                self.theme.titlebar(w)
        self.update_status()

    # ---- 标签管理 -------------------------------------------------------
    def tabs(self):
        return list(self._tabs)

    def current_tab(self):
        return self._current

    def _tab_call(self, method, *args):
        tab = self.current_tab()
        if tab:
            return getattr(tab, method)(*args)

    def _text_event(self, ev):
        tab = self.current_tab()
        if tab:
            tab.text.event_generate(ev)

    def new_tab(self):
        tab = EditorTab(self)
        self._tabs.append(tab)
        self.tabbar.add(tab)
        self.select_tab(tab)
        return tab

    def select_tab(self, tab):
        if tab not in self._tabs:
            return
        if self._current is not tab:
            if self._current is not None and self._current.winfo_exists():
                self._current.pack_forget()
            self._current = tab
            tab.pack(fill="both", expand=True)
            self.findbar.lift()
            self.gotobar.lift()
        self.tabbar.set_active(tab)
        self.update_window_title()
        self.update_status()
        tab.text.focus_set()
        tab.schedule_redraw()
        if self.findbar.visible:
            self.findbar._schedule_live(50, move=False)
        self._schedule_external_check()

    def _forget_tab(self, tab):
        """销毁标签，并清理它在主题管理和 Tcl 中的登记。"""
        w = str(tab.text)
        tab.destroy()
        try:
            self.root.tk.call("interp", "alias", "", w, "")
        except tk.TclError:
            pass
        self.theme.prune()

    def find_tab(self, path):
        norm = os.path.normcase(os.path.abspath(path))
        for tab in self._tabs:
            if tab.path and os.path.normcase(tab.path) == norm:
                return tab
        return None

    def cycle_tab(self, step):
        if len(self._tabs) > 1 and self._current in self._tabs:
            self.select_tab(self._tabs[(self._tabs.index(self._current) + step) % len(self._tabs)])

    def update_tab_title(self, tab):
        self.tabbar.refresh(tab)
        if tab is self._current:
            self.update_window_title()

    def update_window_title(self):
        tab = self._current
        if not tab:
            self.root.title(APP_NAME)
            return
        mark = " ●" if tab.modified() else ""
        self.root.title(f"{tab.name()}{mark} — {APP_NAME}")

    def _tab_menu(self, tab, event):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="关闭", command=lambda: self.close_tab(tab))
        m.add_command(label="关闭其他标签", command=lambda: self.close_others(tab))
        m.add_separator()
        state = "normal" if tab.path else "disabled"
        m.add_command(label="复制完整路径", state=state, command=lambda: self._copy(tab.path))
        m.add_command(label="在资源管理器中显示", state=state, command=lambda: reveal_in_explorer(tab.path))
        m.add_separator()
        m.add_command(label="与磁盘上保存的版本对比", state=state,
                      command=lambda: (self.select_tab(tab), self.diff_with_saved()))
        self.theme.style_menu(m)
        m.tk_popup(event.x_root, event.y_root)

    def _copy(self, s):
        self.root.clipboard_clear()
        self.root.clipboard_append(s)
        self.flash("已复制到剪贴板")

    # ---- 文件操作 -------------------------------------------------------
    def open_dialog(self):
        tab = self.current_tab()
        initial = os.path.dirname(tab.path) if tab and tab.path else None
        paths = filedialog.askopenfilenames(parent=self.root, title="打开文件",
                                            filetypes=FILETYPES, initialdir=initial)
        for p in paths:
            self.open_path(p)

    def open_path(self, path, encoding=None, line=None):
        path = os.path.abspath(path)
        existing = self.find_tab(path)
        if existing and encoding is None:
            self.select_tab(existing)
            if line:
                existing.goto_line(line)
            return existing
        if not os.path.isfile(path):
            messagebox.showerror(APP_NAME, f"找不到文件:\n{path}", parent=self.root)
            return None
        try:
            size = os.path.getsize(path)
            if size > LARGE_FILE and not messagebox.askyesno(
                    APP_NAME, f"文件较大（{size / 1024 / 1024:.0f} MB），打开可能比较慢。是否继续？",
                    parent=self.root):
                return None
            content, enc, eol, info = textio.read_file(path, encoding, self.settings["default_eol"])
        except OSError as e:
            messagebox.showerror(APP_NAME, f"无法打开文件:\n{path}\n\n{e}", parent=self.root)
            return None
        if info["binary"] and not messagebox.askyesno(
                APP_NAME, f"{os.path.basename(path)} 看起来是二进制文件。仍然以文本方式打开吗？",
                parent=self.root):
            return None
        if existing:
            tab = existing
        else:
            cur = self.current_tab()
            tab = cur if cur and cur.is_pristine() else self.new_tab()
        tab.set_loaded(path, content, enc, eol, info["mtime"], keep_position=existing is not None)
        tab.lossy = info["errors"]
        tab.read_encoding = enc if encoding else None
        self.select_tab(tab)
        if line:
            tab.goto_line(line)
        self.add_recent(path)
        notes = []
        if info["errors"]:
            notes.append(f"部分字节无法按 {textio.enc_name(enc)} 解码（显示为 �），可在「文件 → 用指定编码重新打开」中更换编码")
        if info["mixed_eol"]:
            notes.append(f"文件混用了多种换行符，保存时将统一为 {textio.EOL_NAMES[eol]}")
        self.flash("；".join(notes) if notes else f"已打开 {path}", 10000 if notes else 4000)
        return tab

    def reopen_with(self, key):
        tab = self.current_tab()
        if not tab or not tab.path:
            self.flash("当前标签还没有对应的文件")
            return
        if tab.modified() and not messagebox.askyesno(
                APP_NAME, "重新打开会丢失未保存的修改。是否继续？", parent=self.root):
            return
        self.open_path(tab.path, encoding=key)

    def reload_tab(self, tab):
        try:
            content, enc, eol, info = textio.read_file(tab.path, tab.read_encoding, self.settings["default_eol"])
            if info["errors"] and tab.read_encoding:
                content, enc, eol, info = textio.read_file(tab.path, None, self.settings["default_eol"])
                tab.read_encoding = None
        except OSError as e:
            messagebox.showerror(APP_NAME, f"无法重新加载:\n{e}", parent=self.root)
            return False
        tab.set_loaded(tab.path, content, enc, eol, info["mtime"], keep_position=True)
        tab.lossy = info["errors"]
        self.update_status()
        return True

    def save(self, tab=None):
        tab = tab or self.current_tab()
        if not tab:
            return False
        if not tab.path:
            return self.save_as(tab)
        return self._write(tab, tab.path)

    def save_as(self, tab=None):
        tab = tab or self.current_tab()
        if not tab:
            return False
        path = filedialog.asksaveasfilename(
            parent=self.root, title="另存为", filetypes=FILETYPES,
            initialdir=os.path.dirname(tab.path) if tab.path else None,
            initialfile=tab.name() if tab.path else tab.untitled_name.replace(" ", "") + ".txt")
        if not path:
            return False
        return self._write(tab, path)

    def save_all(self):
        for tab in self._tabs:
            if tab.modified():
                self.select_tab(tab)
                if not self.save(tab):
                    return

    def _confirm_overwrite(self, tab, path):
        """写回原文件之前，确认不会悄悄丢掉别人的修改或无法解码的字节。"""
        if not tab.path or os.path.normcase(os.path.abspath(path)) != os.path.normcase(tab.path):
            return True
        try:
            changed = tab.mtime is not None and os.path.getmtime(tab.path) != tab.mtime
        except OSError:
            changed = False  # 文件已被删除，直接重新创建
        if changed and not messagebox.askyesno(
                APP_NAME, f"{tab.path}\n\n文件在打开之后已被其他程序修改。\n"
                          "用当前内容覆盖吗？（其他程序所做的修改将会丢失）",
                default="no", icon="warning", parent=self.root):
            return False
        return not tab.lossy or messagebox.askyesno(
            APP_NAME, f"「{tab.name()}」中有无法按 {textio.enc_name(tab.encoding)} 解码的字节（显示为 �）。\n"
                      "保存后，这些字节将被替换，无法恢复。\n\n"
                      "如果编码识别有误，请选「否」，再用「文件 → 用指定编码重新打开」。仍然保存吗？",
            default="no", icon="warning", parent=self.root)

    def _write(self, tab, path):
        if not self._confirm_overwrite(tab, path):
            return False
        content = tab.get_content()
        enc = tab.encoding
        while True:
            try:
                data = textio.encode(content, enc, tab.eol)
                textio.write_bytes(path, data)
                break
            except UnicodeEncodeError as e:
                half = re.search("[\ud800-\udfff]", content)
                if half:  # 不成对的 UTF-16 单元，任何编码都无法保存
                    if not messagebox.askyesno(
                            APP_NAME, f"第 {content.count(chr(10), 0, half.start()) + 1} 行有不完整的字符"
                                      "（例如表情符号的一半），用任何编码都无法保存。\n换成「�」后保存吗？",
                            parent=self.root):
                        return False
                    content = re.sub("[\ud800-\udfff]", "\ufffd", content)
                    tab.replace_range("1.0", "end-1c", content)
                    continue
                bad = e.object[e.start:e.end][:10]
                if not messagebox.askyesno(
                        APP_NAME, f"编码 {textio.enc_name(enc)} 无法保存字符「{bad}」。\n"
                                  f"改用 UTF-8 保存吗？", parent=self.root):
                    return False
                enc = "utf-8"
            except OSError as e:
                messagebox.showerror(APP_NAME, f"保存失败:\n{path}\n\n{e}", parent=self.root)
                return False
        tab.path = os.path.abspath(path)
        tab.encoding = enc
        tab.missing = tab.lossy = False
        # 内容太短等原因导致自动识别不出刚保存的编码时，重新加载和对比时要指定编码
        tab.read_encoding = None if textio.detect_encoding(data) == enc else enc
        try:
            tab.mtime = os.path.getmtime(tab.path)
        except OSError:
            tab.mtime = None
        tab.text.edit_modified(False)
        self.update_tab_title(tab)
        self.add_recent(tab.path)
        self.update_status()
        self.flash(f"已保存 {tab.path}（{textio.enc_name(tab.encoding)} / {textio.EOL_NAMES[tab.eol]}）")
        return True

    def confirm_close(self, tab):
        if not tab.modified():
            return True
        self.select_tab(tab)
        ans = messagebox.askyesnocancel(APP_NAME, f"是否保存对「{tab.name()}」的修改？", parent=self.root)
        if ans is None:
            return False
        if ans:
            return self.save(tab)
        return True

    def close_tab(self, tab=None, confirm=True):
        tab = tab or self.current_tab()
        if tab not in self._tabs or confirm and not self.confirm_close(tab):
            return
        idx = self._tabs.index(tab)
        self._tabs.remove(tab)
        self.tabbar.remove(tab)
        if self._current is tab:
            self._current = None
        self._forget_tab(tab)
        if not self._tabs:
            self.new_tab()
        elif self._current is None:
            self.select_tab(self._tabs[min(idx, len(self._tabs) - 1)])

    def close_others(self, keep):
        for tab in list(self._tabs):
            if tab is not keep:
                if not self.confirm_close(tab):
                    return
                self.close_tab(tab, confirm=False)

    def exit(self):
        for tab in list(self._tabs):
            if not self.confirm_close(tab):
                return
        zoomed = self.root.state() == "zoomed"
        self.settings["zoomed"] = zoomed
        if not zoomed:
            self.settings["geometry"] = self.root.geometry()
        self.settings["font_family"] = self.font.cget("family")
        self.settings["font_size"] = self.font.cget("size")
        save_settings(self.settings)
        for job in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.tk.call("after", "cancel", job)  # 窗口销毁后不能再触发
        self.root.destroy()

    def add_recent(self, path):
        r = [p for p in self.settings["recent"] if os.path.normcase(p) != os.path.normcase(path)]
        self.settings["recent"] = [path] + r[:MAX_RECENT - 1]
        save_settings(self.settings)

    def _fill_recent(self):
        m = self.recent_menu
        m.delete(0, "end")
        recent = self.settings["recent"]
        if not recent:
            m.add_command(label="（无）", state="disabled")
            return
        for i, p in enumerate(recent):
            m.add_command(label=f"{i + 1}  {p}", underline=0 if i < 9 else -1,
                          command=lambda p=p: self.open_path(p))
        m.add_separator()
        m.add_command(label="清除列表", command=lambda: (self.settings.update(recent=[]),
                                                       save_settings(self.settings)))

    def set_encoding(self, key):
        tab = self.current_tab()
        if tab and tab.encoding != key:
            tab.encoding = key
            tab.text.edit_modified(True)
            self.update_status()
            self.flash(f"保存时将使用 {textio.enc_name(key)} 编码")

    def set_eol(self, eol):
        tab = self.current_tab()
        if tab and tab.eol != eol:
            tab.eol = eol
            tab.text.edit_modified(True)
            self.update_status()
            self.flash(f"保存时换行符将统一为 {textio.EOL_NAMES[eol]}")

    def _on_drop(self, files, point):
        for f in files:
            if os.path.isfile(f):
                self.open_path(f)
        self.root.lift()

    def _on_focus_in(self, event=None):
        self._schedule_external_check()

    def _schedule_external_check(self):
        if self._ext_job is None:
            self._ext_job = self.root.after(250, self.check_external)

    def check_external(self):
        self._ext_job = None
        tab = self.current_tab()
        if self._asking or not tab or not tab.path or tab.mtime is None:
            return
        try:
            mt = os.path.getmtime(tab.path)
        except FileNotFoundError:
            if not tab.missing:
                tab.missing = True
                tab.text.edit_modified(True)  # 只剩编辑器里这一份，关闭前要提示保存
                self.flash(f"{tab.path} 已被删除或移动，内容仍保留在编辑器中", 10000)
            return
        except OSError:
            return
        tab.missing = False
        if mt == tab.mtime:
            return
        old, tab.mtime = tab.mtime, mt
        self._asking = True
        try:
            msg = f"{tab.path}\n\n文件已被其他程序修改。是否重新加载？"
            if tab.modified():
                msg += "\n（当前未保存的修改将会丢失）"
            if messagebox.askyesno(APP_NAME, msg, parent=self.root):
                if not self.reload_tab(tab):
                    tab.mtime = old  # 没有读到新内容：之后再问，保存时也不能悄悄覆盖
            else:
                tab.text.edit_modified(True)  # 与磁盘上的内容已经不同
        finally:
            self._asking = False

    # ---- 编辑功能 -------------------------------------------------------
    def insert_text(self, s):
        tab = self.current_tab()
        if tab:
            t = tab.text
            with tab.undo_group():
                if t.tag_ranges("sel"):
                    t.delete("sel.first", "sel.last")
                t.insert("insert", s)
            t.see("insert")

    def transform(self, fn):
        tab = self.current_tab()
        if tab and not tab.transform_selection(fn):
            self._need_selection()

    def tabs_to_spaces(self):
        tab = self.current_tab()
        if tab and not tab.tabs_to_spaces(int(self.settings["tab_width"])):
            self._need_selection()

    def _need_selection(self):
        self.flash("请先选中要转换的文字")
        self.root.bell()

    def trim_trailing(self):
        tab = self.current_tab()
        if not tab:
            return
        old = tab.get_content().split("\n")
        new = [line.rstrip(" \t　") for line in old]
        n = sum(1 for a, b in zip(old, new) if a != b)
        if n:
            tab.replace_range("1.0", "end-1c", "\n".join(new))
        self.flash(f"已删除 {n} 行的行尾空白")

    def toggle_overwrite(self):
        self.overwrite = not self.overwrite
        for tab in self._tabs:
            tab.text.configure(blockcursor=self.overwrite)
        self.update_status()

    def goto_line(self):
        self.gotobar.open()

    # ---- 查找 -----------------------------------------------------------
    def show_find(self, replace=False):
        initial = None
        tab = self.current_tab()
        if tab and tab.text.tag_ranges("sel"):
            s = tab.text.get("sel.first", "sel.last")
            if s and "\n" not in s and len(s) < 200:
                initial = re.escape(s) if self.find_opts["regex"] else s
        self.findbar.open(replace=replace, initial=initial)

    def remember_search(self):
        v = self.find_opts["pattern"]
        if v:
            if v in self.find_history:
                self.find_history.remove(v)
            self.find_history.insert(0, v)
            del self.find_history[30:]

    def regex(self, quiet=False):
        o = self.find_opts
        if not o["pattern"]:
            return None
        try:
            return build_regex(o["pattern"], o["regex"], o["case"], o["word"])
        except re.error as e:
            if not quiet:
                self.flash(f"正则表达式有误: {e}")
            return None

    def find_next(self, backwards=False):
        tab = self.current_tab()
        if not tab:
            return
        if self.findbar.visible:
            self.findbar.sync_opts()
        if not self.find_opts["pattern"]:
            self.show_find()
            return
        rx = self.regex()
        if rx is None:
            return
        self.remember_search()
        try:
            r = tab.find(rx, backwards)
        except RegexTimeout:
            self._search_timeout()
            return
        if r is None:
            self.flash(f"未找到「{self.find_opts['pattern']}」")
            self.findbar.set_count("无结果", ok=False)
            self.root.bell()
            return
        wrapped, start = r
        self.flash(("已到达文件开头，从末尾继续" if backwards else "已到达文件末尾，从开头继续") if wrapped else "")
        if self.findbar.visible:
            self.findbar.update_position(start)

    def _search_timeout(self):
        self.flash("匹配耗时过长，已中止。请简化正则表达式，避免 (a+)+ 之类的嵌套重复", 8000)
        self.findbar.set_count("匹配超时", ok=False)
        self.root.bell()

    def _replace_target(self):
        """替换前的准备。返回 (标签, 正则)；条件不足时返回 (None, None)。"""
        tab = self.current_tab()
        self.findbar.sync_opts()
        rx = self.regex()
        if not tab or rx is None:
            return None, None
        if self.find_opts["insel"]:
            tab.remember_scope()
            if not tab.scope():
                self.flash("「选区」已打开，请先选中要替换的范围")
                self.root.bell()
                return None, None
        return tab, rx

    def replace_one(self):
        tab, rx = self._replace_target()
        if not tab:
            return
        insel = self.find_opts["insel"]
        if insel and not tab.selection_in_scope():
            a, b = tab.scope()
            if tab.text.compare("insert", "<", a) or tab.text.compare("insert", ">", b):
                tab.text.tag_remove("sel", "1.0", "end")
                tab.text.mark_set("insert", a)
        done = False
        try:
            if not insel or tab.selection_in_scope():
                done = tab.replace_current(rx, self.find_opts["replace"], self.find_opts["regex"])
        except (re.error, IndexError) as e:
            self.flash(f"替换文字有误: {e}")
            return
        except RegexTimeout:
            self._search_timeout()
            return
        self.find_next()
        if insel and tab.text.tag_ranges("sel") and not tab.selection_in_scope():
            self.flash("已替换 1 处，选区内没有更多匹配" if done else "选区内没有更多匹配")
        elif done:
            self.flash("已替换 1 处")

    def replace_all(self):
        tab, rx = self._replace_target()
        if not tab:
            return
        try:
            n = tab.replace_all(rx, self.find_opts["replace"], self.find_opts["regex"], self.find_opts["insel"])
        except (re.error, IndexError) as e:
            self.flash(f"替换文字有误: {e}")
            return
        except RegexTimeout:
            self._search_timeout()
            return
        self.flash(f"已替换 {n} 处" if n else f"未找到「{self.find_opts['pattern']}」")
        self.findbar.set_count(f"已替换 {n} 处" if n else "无结果", ok=bool(n))

    # ---- 视图 -----------------------------------------------------------
    def toggle_view(self, key):
        self.settings[key] = bool(self.view_vars[key].get())
        for tab in self._tabs:
            tab.apply_view_settings()
        save_settings(self.settings)

    def set_font(self, family, size):
        self.font.configure(family=family, size=size)
        self.settings["font_family"], self.settings["font_size"] = family, size
        for tab in self._tabs:
            tab.apply_font()
        self.update_status()
        save_settings(self.settings)

    def zoom(self, step):
        size = self.font.cget("size")
        new = self.default_font_size if step == 0 else max(6, min(72, size + step))
        self.font.configure(size=new)
        for tab in self._tabs:
            tab.apply_font()
        self.update_status()

    def set_tab_width(self, n):
        self.settings["tab_width"] = n
        for tab in self._tabs:
            tab.apply_font()
        save_settings(self.settings)

    # ---- 状态栏 ---------------------------------------------------------
    def update_status(self):
        tab = self.current_tab()
        if not tab or not tab.winfo_exists():
            return
        t = tab.text
        line, col = t.index("insert").split(".")
        self.status_pos.configure(text=f"行 {line}，列 {int(col) + 1}")
        if t.compare("insert", ">=", "end-1c"):
            code = "EOF"
        else:
            ch = t.get("insert")
            code = "换行" if ch == "\n" else f"U+{ord(ch):04X}"
        self.status_code.configure(text=code)
        if t.tag_ranges("sel"):
            sel = t.get("sel.first", "sel.last")
            self.status_sel.configure(text=f"已选 {len(sel)} 字 · {sel.count(chr(10)) + 1} 行")
        else:
            self.status_sel.configure(text="")
        self.status_enc.configure(text=textio.enc_name(tab.encoding))
        self.status_eol.configure(text=textio.EOL_NAMES[tab.eol])
        self.status_zoom.configure(text=f"{round(self.font.cget('size') / self.default_font_size * 100)}%")
        self.status_mode.configure(text="覆盖" if self.overwrite else "插入")
        self.enc_var.set(tab.encoding)
        self.eol_var.set(tab.eol)

    def flash(self, msg, ms=4000):
        self.status_msg.configure(text=msg)
        if self._flash_job:
            self.root.after_cancel(self._flash_job)
        self._flash_job = self.root.after(ms, lambda: self.status_msg.configure(text="")) if msg else None

    # ---- 文件对比 -------------------------------------------------------
    def diff_dialog(self):
        tab = self.current_tab()
        left = tab.as_source() if tab and (tab.path or tab.get_content()) else None
        return DiffWindow(self, left=left)

    def diff_with_saved(self):
        tab = self.current_tab()
        if not tab or not tab.path:
            messagebox.showinfo(APP_NAME, "当前标签还没有保存到文件。", parent=self.root)
            return None
        return DiffWindow(self, Source(path=tab.path, label=f"{tab.path}（磁盘上的版本）", encoding=tab.read_encoding),
                          tab.as_source(force_buffer=True))

    def _fill_diff_tabs(self):
        m = self.diff_tabs_menu
        m.delete(0, "end")
        cur = self.current_tab()
        others = [t for t in self._tabs if t is not cur]
        if not others:
            m.add_command(label="（没有其他标签）", state="disabled")
        for t in others:
            m.add_command(label=t.path or t.name(),
                          command=lambda t=t: DiffWindow(self, cur.as_source(), t.as_source()))

    # ---- 帮助 -----------------------------------------------------------
    def show_shortcuts(self):
        th = self.theme
        win = tk.Toplevel(self.root)
        win.title("快捷键一览")
        win.transient(self.root)
        win.resizable(False, False)
        th.paint(win, bg="panel")
        frm = tk.Frame(win, padx=24, pady=18)
        th.paint(frm, bg="panel")
        frm.pack(fill="both", expand=True)
        row = 0
        for group, items in SHORTCUTS:
            g = tk.Label(frm, text=group, font=th.ui_bold)
            th.paint(g, bg="panel", fg="accent_hi")
            g.grid(row=row, column=0, columnspan=2, sticky="w", pady=(10 if row else 0, 4))
            row += 1
            for key, desc in items:
                k = tk.Label(frm, text=key, font=th.ui_small, padx=8, pady=2)
                th.paint(k, bg="hover", fg="editor_fg")
                k.grid(row=row, column=0, sticky="w", pady=2, padx=(0, 16))
                d = tk.Label(frm, text=desc, font=th.ui_font)
                th.paint(d, bg="panel", fg="text")
                d.grid(row=row, column=1, sticky="w")
                row += 1
        win.bind("<Escape>", lambda e: win.destroy())
        th.titlebar(win)

    def show_about(self):
        messagebox.showinfo(
            "关于", f"{APP_NAME} {VERSION}\n\n轻量文本编辑器（类似サクラエディタ）\n"
                    "· 自动识别 UTF-8 / Shift_JIS / EUC-JP / GB18030 等编码\n"
                    "· 多标签、即时查找替换（支持正则）、行号、全角空格标记\n"
                    "· 左右并排的文件对比，行内差异高亮\n"
                    "· 深色 / 浅色主题\n\n"
                    f"Python {sys.version.split()[0]} / Tk {self.root.tk.call('info', 'patchlevel')}",
            parent=self.root)


# ----------------------------------------------------------------------------
def to_hankaku(s):
    out = []
    for ch in s:
        o = ord(ch)
        if 0xFF01 <= o <= 0xFF5E:
            out.append(chr(o - 0xFEE0))
        elif o == 0x3000:
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def to_zenkaku(s):
    out = []
    for ch in s:
        o = ord(ch)
        if 0x21 <= o <= 0x7E:
            out.append(chr(o + 0xFEE0))
        elif ch == " ":
            out.append("　")
        else:
            out.append(ch)
    return "".join(out)


def reveal_in_explorer(path):
    if sys.platform == "win32":
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    diff = None
    if argv and argv[0] in ("--diff", "-d"):
        diff, argv = (argv[1:3] + [None, None])[:2], argv[3:]
    root = tk.Tk()
    root.app = App(root, files=argv, diff=diff)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
