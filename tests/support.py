# -*- coding: utf-8 -*-
"""测试共用：隐藏窗口运行真正的界面，设置与文件都放在临时目录，对话框改为自动应答。"""
import os
import shutil
import sys
import tempfile
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import main  # noqa: E402
import textio  # noqa: E402


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="hana-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def path(self, name):
        return os.path.join(self.dir, name)

    def write(self, name, data):
        with open(self.path(name), "wb") as f:
            f.write(data)
        return self.path(name)

    def read(self, name):
        with open(self.path(name), "rb") as f:
            return f.read()


class _HiddenToplevel:
    """让新建的子窗口一开始就是隐藏的，不打扰正在使用电脑的人。"""

    def __init__(self):
        original = tk.Toplevel.__init__

        def init(win, *args, **kw):
            original(win, *args, **kw)
            win.withdraw()
        self.patch = mock.patch.object(tk.Toplevel, "__init__", init)


class AppCase(TempDirCase):
    settings = None      # 设置文件的内容（bytes）

    def setUp(self):
        super().setUp()
        self.settings_path = self.path("settings.json")
        if self.settings is not None:
            self.write("settings.json", self.settings)
        self.dialogs, self.answers = [], []
        patches = [mock.patch.object(main, "SETTINGS_PATH", self.settings_path), _HiddenToplevel().patch]
        for name in ("askyesno", "askyesnocancel", "showerror", "showinfo"):
            patches.append(mock.patch.object(main.messagebox, name, self._dialog(name)))
        for name in ("asksaveasfilename", "askopenfilenames", "askopenfilename"):
            patches.append(mock.patch.object(main.filedialog, name, self._dialog(name)))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.root = tk.Tk()
        self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda *a: self.errors.append(a)
        self.root.bell = lambda *a, **k: None
        self.app = self.root.app = self.make_app()
        self.root.withdraw()
        self.pump()

    def make_app(self):
        return main.App(self.root)

    def tearDown(self):
        try:
            self.pump()
            for job in self.root.tk.splitlist(self.root.tk.call("after", "info")):
                self.root.tk.call("after", "cancel", job)
            self.root.destroy()
        except tk.TclError:
            pass
        self.assertEqual([str(e[1]) for e in self.errors], [], "Tk 回调中出现异常")
        self.assertEqual(self.answers, [], "有预设的回答没有用到")

    def _dialog(self, kind):
        def fn(*args, **kw):
            text = args[1] if len(args) > 1 else kw.get("title", "")
            self.dialogs.append((kind, text))
            if kind.startswith("show"):
                return "ok"
            if not self.answers:
                raise AssertionError(f"没有预料到的对话框: {kind} {text}")
            return self.answers.pop(0)
        return fn

    def pump(self, seconds=0.0):
        end = time.monotonic() + seconds
        while True:
            self.root.update()
            if time.monotonic() >= end:
                return
            time.sleep(0.01)

    # ---- 编辑器 ----
    @property
    def tab(self):
        return self.app.current_tab()

    @property
    def text(self):
        return self.tab.text

    @property
    def content(self):
        return self.tab.get_content()

    def set_text(self, s, cursor="1.0", sel=None):
        t = self.text
        t.delete("1.0", "end")
        t.insert("1.0", s)
        t.edit_reset()
        t.edit_modified(False)
        self.tab._found_sel = None
        t.mark_set("insert", cursor)
        if sel:
            self.select(*sel)

    def select(self, a, b):
        self.text.tag_remove("sel", "1.0", "end")
        self.text.tag_add("sel", a, b)
        self.text.mark_set("insert", b)

    def selected(self):
        t = self.text
        return t.get("sel.first", "sel.last") if t.tag_ranges("sel") else None

    def type(self, s):
        """隐藏的窗口收不到键盘事件，因此直接按 Tk 的顺序调用：先是本程序的处理，再是 Text 的默认处理。"""
        for ch in s:
            if self.tab._on_key(SimpleNamespace(char=ch, state=0)) != "break":
                self.root.tk.call("tk::TextInsert", str(self.text), ch)

    def undo_count(self, target):
        """撤销几次才能回到 target。"""
        n = 0
        while self.content != target:
            self.text.edit_undo()
            n += 1
        return n

    def find_bar(self, pattern, repl="", replace=True, **opts):
        bar = self.app.findbar
        for key in ("case", "word", "regex", "insel"):
            getattr(bar, key + "_btn").set_on(opts.get(key, False))
            self.app.find_opts[key] = opts.get(key, False)
        self.tab.show_scope()
        self.app.show_find(replace=replace)   # 可能把选中的文字填进查找框，因此先打开再设置
        bar.find_var.set(pattern)
        bar.repl_var.set(repl)
        bar._schedule_live(0)
        self.pump(0.03)
        return bar
