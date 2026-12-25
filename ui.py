# -*- coding: utf-8 -*-
"""自绘界面组件：主题管理、扁平按钮、提示框、标签栏、渐变线等。"""
import sys
import tkinter as tk
from tkinter import ttk, font as tkfont

from common import BRAND_GRADIENT, THEMES, blend, pick_icon_family, pick_ui_family

# Segoe Fluent Icons / MDL2 Assets 中的图标
ICONS = {
    "new": "", "open": "", "save": "", "saveas": "",
    "undo": "", "redo": "", "find": "", "replace": "",
    "goto": "", "diff": "", "close": "", "add": "",
    "up": "", "down": "", "right": "", "swap": "",
    "export": "", "refresh": "", "theme": "", "font": "",
}
# 没有图标字体时的替代字符
FALLBACK = {
    "new": "+", "open": "▤", "save": "▣", "saveas": "▣", "undo": "↶", "redo": "↷",
    "find": "⌕", "replace": "⇄", "goto": "≡", "diff": "◫", "close": "×", "add": "+",
    "up": "▲", "down": "▼", "right": "▶", "swap": "⇄", "export": "⇩", "refresh": "↻",
    "theme": "◐", "font": "A",
}


class Theme:
    """保存当前配色，并在切换主题时重新给所有登记过的控件上色。"""

    def __init__(self, root, name="dark"):
        self.root = root
        self.name = name if name in THEMES else "dark"
        self.p = THEMES[self.name]
        self._painted = []
        self._hooks = []
        fam = pick_ui_family(root)
        self.ui_font = tkfont.Font(root, family=fam, size=10)
        self.ui_small = tkfont.Font(root, family=fam, size=9)
        self.ui_bold = tkfont.Font(root, family=fam, size=10, weight="bold")
        self.icon_family = pick_icon_family(root)
        self._icon_fonts = {}
        self.style = ttk.Style(root)
        self.apply_ttk()

    def icon(self, name):
        return ICONS[name] if self.icon_family else FALLBACK[name]

    def icon_font(self, size=11):
        if not self.icon_family:
            return self.ui_font
        if size not in self._icon_fonts:
            self._icon_fonts[size] = tkfont.Font(self.root, family=self.icon_family, size=size)
        return self._icon_fonts[size]

    def paint(self, widget, **mapping):
        """widget.configure(选项=配色键)，并记住以便切换主题时重新上色。"""
        self._painted.append((widget, mapping))
        self._apply_one(widget, mapping)
        return widget

    def on_change(self, fn):
        self._hooks.append(fn)

    def prune(self):
        """忘掉已经关闭的控件（标签、对比窗口），否则它们的内容会一直占用内存。"""
        self._painted = [(w, m) for w, m in self._painted if w.winfo_exists()]
        self._hooks = [fn for fn in self._hooks
                       if not isinstance(getattr(fn, "__self__", None), tk.Misc) or fn.__self__.winfo_exists()]

    def _apply_one(self, widget, mapping):
        try:
            widget.configure(**{opt: self.p[key] for opt, key in mapping.items()})
            return True
        except tk.TclError:
            return False

    def switch(self, name):
        self.name = name
        self.p = THEMES[name]
        self.apply_ttk()
        self._painted = [(w, m) for w, m in self._painted if self._apply_one(w, m)]
        alive = []
        for fn in self._hooks:
            try:
                if fn() is not False:
                    alive.append(fn)
            except tk.TclError:
                pass
        self._hooks = alive

    def apply_ttk(self):
        p, s = self.p, self.style
        try:
            s.theme_use("clam")
        except tk.TclError:
            pass
        s.configure(".", background=p["chrome"], foreground=p["text"], font=self.ui_font,
                    bordercolor=p["border"], lightcolor=p["chrome"], darkcolor=p["chrome"],
                    troughcolor=p["editor_bg"], focuscolor=p["accent"],
                    selectbackground=p["select"], selectforeground=p["editor_fg"],
                    insertcolor=p["editor_fg"], fieldbackground=p["entry_bg"])
        s.configure("TFrame", background=p["chrome"])
        s.configure("TLabel", background=p["chrome"], foreground=p["text"])
        s.configure("TCheckbutton", background=p["panel"], foreground=p["text"],
                    indicatorbackground=p["entry_bg"], indicatorforeground=p["accent_hi"],
                    upperbordercolor=p["entry_border"], lowerbordercolor=p["entry_border"])
        s.map("TCheckbutton", background=[("active", p["panel"])],
              indicatorbackground=[("selected", p["entry_bg"])])
        for name in ("Hana.Vertical.TScrollbar", "Hana.Horizontal.TScrollbar"):
            orient = "Vertical" if "Vertical" in name else "Horizontal"
            s.layout(name, [(f"{orient}.Scrollbar.trough", {
                "sticky": "ns" if orient == "Vertical" else "ew",
                "children": [(f"{orient}.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
            s.configure(name, troughcolor=p["editor_bg"], background=p["thumb"],
                        bordercolor=p["editor_bg"], lightcolor=p["thumb"], darkcolor=p["thumb"],
                        arrowsize=11, gripcount=0, relief="flat")
            s.map(name, background=[("pressed", p["thumb_hover"]), ("active", p["thumb_hover"])],
                  lightcolor=[("active", p["thumb_hover"])], darkcolor=[("active", p["thumb_hover"])])

    def style_menu(self, menu):
        p = self.p
        menu.configure(bg=p["menu_bg"], fg=p["text"], activebackground=p["accent"],
                       activeforeground=p["on_accent"], selectcolor=p["accent_hi"],
                       disabledforeground=p["dim"], relief="flat", bd=1,
                       activeborderwidth=0, font=self.ui_font)
        last = menu.index("end")
        for i in range(0 if last is None else last + 1):
            if menu.type(i) == "cascade":
                sub = menu.nametowidget(menu.entrycget(i, "menu"))
                self.style_menu(sub)

    def titlebar(self, win):
        """Windows 10/11：深色标题栏，Windows 11 上标题栏颜色与界面融为一体。"""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            win.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
            dwm = ctypes.windll.dwmapi

            def setattr_(attr, value):
                v = ctypes.c_int(value)
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))

            def colorref(hexcolor):
                r, g, b = (int(hexcolor[i:i + 2], 16) for i in (1, 3, 5))
                return r | (g << 8) | (b << 16)

            setattr_(20, 1 if self.p["dark"] else 0)        # DWMWA_USE_IMMERSIVE_DARK_MODE
            setattr_(35, colorref(self.p["chrome"]))         # DWMWA_CAPTION_COLOR
            setattr_(36, colorref(self.p["text"]))           # DWMWA_TEXT_COLOR
            setattr_(34, colorref(self.p["border"]))         # DWMWA_BORDER_COLOR
        except Exception:
            pass


class Tooltip:
    def __init__(self, widget, theme, text):
        self.widget, self.theme, self.text = widget, theme, text
        self.tip = None
        self.job = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def _schedule(self, event=None):
        self.hide()
        self.job = self.widget.after(450, self.show)

    def show(self):
        self.job = None
        if self.tip or not self.text:
            return
        p = self.theme.p
        w = self.widget
        self.tip = tk.Toplevel(w)
        self.tip.wm_overrideredirect(True)
        self.tip.attributes("-topmost", True)
        tk.Label(self.tip, text=self.text, font=self.theme.ui_small, bg=p["tooltip_bg"], fg=p["tooltip_fg"],
                 padx=8, pady=4, highlightthickness=1, highlightbackground=p["border"]).pack()
        self.tip.update_idletasks()
        x = w.winfo_rootx() + w.winfo_width() // 2 - self.tip.winfo_width() // 2
        y = w.winfo_rooty() + w.winfo_height() + 4
        self.tip.geometry(f"+{max(0, x)}+{y}")

    def hide(self, event=None):
        if self.job:
            self.widget.after_cancel(self.job)
            self.job = None
        if self.tip:
            self.tip.destroy()
            self.tip = None


class FlatButton(tk.Label):
    """扁平按钮：图标或文字，悬停高亮，可做成开关。"""

    def __init__(self, master, theme, text, command=None, tooltip=None, icon=True,
                 size=11, bg="chrome", fg="text", padx=9, pady=5, toggle=False, font=None):
        self.theme = theme
        self.bg_key, self.fg_key = bg, fg
        self.command = command
        self.toggle = toggle
        self.on = False
        self.hover = False
        if font is None:
            font = theme.icon_font(size) if icon else theme.ui_font
        super().__init__(master, text=text, font=font, padx=padx, pady=pady, cursor="hand2", bd=0)
        self.bind("<Enter>", lambda e: self._set_hover(True), add="+")
        self.bind("<Leave>", lambda e: self._set_hover(False), add="+")
        self.bind("<ButtonPress-1>", lambda e: self.configure(bg=theme.p["press"]))
        self.bind("<ButtonRelease-1>", self._release)
        if tooltip:
            Tooltip(self, theme, tooltip)
        theme.on_change(self.restyle)
        self.restyle()

    def _set_hover(self, value):
        self.hover = value
        self.restyle()

    def _release(self, event):
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        if inside:
            if self.toggle:
                self.on = not self.on
            if self.command:
                self.command()
        self.restyle()

    def set_on(self, value):
        self.on = bool(value)
        self.restyle()

    def restyle(self):
        if not self.winfo_exists():
            return False
        p = self.theme.p
        if self.on:
            bg, fg = p["toggle_bg"], p["accent_hi"]
        else:
            bg, fg = (p["hover"] if self.hover else p[self.bg_key]), p[self.fg_key]
        self.configure(bg=bg, fg=fg, activebackground=bg)


class GradientLine(tk.Canvas):
    """窗口顶部的品牌渐变线。"""

    def __init__(self, master, height=2):
        super().__init__(master, height=height, highlightthickness=0, bd=0, bg=BRAND_GRADIENT[0])
        self.bind("<Configure>", self._draw)

    def _draw(self, event=None):
        self.delete("all")
        w, h = self.winfo_width(), int(self.cget("height"))
        steps = 48
        for i in range(steps):
            t = i / (steps - 1)
            c = blend(BRAND_GRADIENT[0], BRAND_GRADIENT[1], t * 2) if t < 0.5 else \
                blend(BRAND_GRADIENT[1], BRAND_GRADIENT[2], (t - 0.5) * 2)
            self.create_rectangle(w * i / steps, 0, w * (i + 1) / steps + 1, h, fill=c, width=0)


class Logo(tk.Canvas):
    """左上角的小图标：红色圆角方块 + 白纸 + 黄色标记行。"""

    def __init__(self, master, theme, size=22):
        super().__init__(master, width=size, height=size, highlightthickness=0, bd=0)
        self.theme, self.size = theme, size
        theme.paint(self, bg="chrome")
        self._draw()

    def _draw(self):
        s = self.size
        r = s * 0.22
        for cx, cy in ((r, r), (s - r, r), (r, s - r), (s - r, s - r)):
            self.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#e11a27", outline="")
        self.create_rectangle(r, 0, s - r, s, fill="#e11a27", width=0)
        self.create_rectangle(0, r, s, s - r, fill="#e11a27", width=0)
        x0, y0, x1, y1 = s * 0.26, s * 0.18, s * 0.76, s * 0.82
        f = s * 0.14
        self.create_polygon(x0, y0, x1 - f, y0, x1, y0 + f, x1, y1, x0, y1, fill="white", outline="")
        self.create_rectangle(x0 + s * 0.04, s * 0.45, x1 - s * 0.04, s * 0.58, fill="#EDAB36", width=0)
        for y, x2 in ((0.32, 0.66), (0.50, 0.62), (0.66, 0.56)):
            self.create_line(s * 0.34, s * y, s * x2, s * y, fill="#333333", width=max(1, s // 14))


class TabItem(tk.Frame):
    MAX = 28

    def __init__(self, bar, tab):
        super().__init__(bar.inner, bd=0)
        self.bar, self.tab, self.theme = bar, tab, bar.theme
        self.active = self.hover = False
        self.top = tk.Frame(self, height=2, bd=0)
        self.top.pack(side="top", fill="x")
        self.body = tk.Frame(self, bd=0)
        self.body.pack(side="top", fill="both", expand=True)
        self.label = tk.Label(self.body, font=self.theme.ui_font, bd=0, padx=0)
        self.label.pack(side="left", padx=(14, 8), pady=(6, 8))
        self.close = tk.Label(self.body, bd=0, width=2, cursor="hand2")
        self.close.pack(side="left", padx=(0, 8))
        self.sep = tk.Frame(self, width=1, bd=0)
        self.sep.place(relx=1.0, rely=0.25, relheight=0.5, anchor="ne")
        for w in (self, self.body, self.label):
            w.bind("<Button-1>", lambda e: bar.on_select(tab))
            w.bind("<Button-2>", lambda e: bar.on_close(tab))
            w.bind("<Button-3>", lambda e: bar.on_menu(tab, e))
            w.bind("<Enter>", lambda e: self._hover(True))
            w.bind("<Leave>", lambda e: self._hover(False))
            w.bind("<MouseWheel>", bar._wheel)
        self.close.bind("<Button-1>", lambda e: bar.on_close(tab))
        self.close.bind("<Enter>", lambda e: (self._hover(True), self.close.configure(bg=self.theme.p["press"])))
        self.close.bind("<Leave>", lambda e: self.restyle())
        self.refresh()

    def _hover(self, value):
        self.hover = value
        self.restyle()

    def refresh(self):
        name = self.tab.name()
        if len(name) > self.MAX:
            name = name[:self.MAX - 1] + "…"
        self.label.configure(text=name)
        self.restyle()

    def restyle(self):
        p, t = self.theme.p, self.theme
        bg = p["tab_active"] if self.active else (p["tab_hover"] if self.hover else p["chrome"])
        fg = p["editor_fg"] if self.active else p["dim"]
        for w in (self, self.body):
            w.configure(bg=bg)
        self.label.configure(bg=bg, fg=fg)
        self.top.configure(bg=p["accent"] if self.active else bg)
        self.sep.configure(bg=bg if self.active else p["border"])
        modified = self.tab.modified()
        if self.hover or self.active:
            self.close.configure(text=t.icon("close"), font=t.icon_font(8), bg=bg,
                                 fg=p["accent_hi"] if modified and not self.hover else fg)
            if modified and not self.hover:
                self.close.configure(text="●", font=t.ui_small)
        else:
            self.close.configure(text="●" if modified else " ", font=t.ui_small, bg=bg,
                                 fg=p["accent_hi"] if modified else bg)


class TabBar(tk.Frame):
    """可横向滚动的扁平标签栏。"""

    def __init__(self, master, theme, on_select, on_close, on_menu, on_new):
        super().__init__(master, bd=0)
        self.theme = theme
        self.on_select, self.on_close, self.on_menu, self.on_new = on_select, on_close, on_menu, on_new
        self.canvas = tk.Canvas(self, height=36, highlightthickness=0, bd=0, xscrollincrement=24)
        self.inner = tk.Frame(self.canvas, bd=0)
        self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.pack(side="left", fill="x", expand=True)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Double-Button-1>", lambda e: on_new())
        self.add_btn = FlatButton(self.inner, theme, theme.icon("add"), on_new, tooltip="新建 (Ctrl+N)",
                                  size=10, fg="dim", padx=10, pady=7)
        self.add_btn.pack(side="left", padx=4)
        self.items = {}
        theme.paint(self, bg="chrome")
        theme.paint(self.canvas, bg="chrome")
        theme.paint(self.inner, bg="chrome")
        theme.on_change(self._restyle_all)

    def _wheel(self, event):
        self.canvas.xview_scroll(-(event.delta // 120) * 3, "units")

    def add(self, tab):
        item = TabItem(self, tab)
        self.items[tab] = item
        self.add_btn.pack_forget()
        item.pack(side="left", fill="y")
        self.add_btn.pack(side="left", padx=4)

    def remove(self, tab):
        item = self.items.pop(tab, None)
        if item:
            item.destroy()

    def refresh(self, tab):
        if tab in self.items:
            self.items[tab].refresh()

    def set_active(self, tab):
        for t, item in self.items.items():
            item.active = t is tab
            item.restyle()
        self.after_idle(lambda: self.ensure_visible(tab))

    def ensure_visible(self, tab):
        item = self.items.get(tab)
        if not item or not item.winfo_exists():
            return
        total = self.inner.winfo_width()
        view = self.canvas.winfo_width()
        if total <= view:
            self.canvas.xview_moveto(0)
            return
        x0, x1 = item.winfo_x(), item.winfo_x() + item.winfo_width()
        left = self.canvas.canvasx(0)
        if x0 < left:
            self.canvas.xview_moveto(x0 / total)
        elif x1 > left + view:
            self.canvas.xview_moveto((x1 - view) / total)

    def item_at(self, x_root):
        for tab, item in self.items.items():
            if item.winfo_rootx() <= x_root < item.winfo_rootx() + item.winfo_width():
                return tab
        return None

    def _restyle_all(self):
        for item in self.items.values():
            item.restyle()


def dark_entry(theme, master, **kw):
    """扁平输入框：获得焦点时边框变为强调色。"""
    e = tk.Entry(master, relief="flat", bd=0, highlightthickness=1, font=kw.pop("font", theme.ui_font), **kw)
    theme.paint(e, bg="entry_bg", fg="editor_fg", insertbackground="caret",
                highlightbackground="entry_border", highlightcolor="accent",
                selectbackground="select", selectforeground="editor_fg",
                disabledbackground="entry_bg", readonlybackground="entry_bg")
    return e
