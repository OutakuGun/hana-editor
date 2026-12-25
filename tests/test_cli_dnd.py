# -*- coding: utf-8 -*-
"""命令行参数（在子进程中运行程序的临时副本）、拖放文件、安装脚本。"""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

from support import ROOT, AppCase, TempDirCase, main
import dnd

# 隐藏窗口，运行一小段时间后输出状态并退出
DRIVER = r"""
import json, sys, tkinter as tk
import main
from tkinter import messagebox
errors = []
messagebox.showerror = lambda title, text, **k: errors.append(text)
top = tk.Toplevel.__init__
def hidden(self, *a, **k):
    top(self, *a, **k)
    self.withdraw()
tk.Toplevel.__init__ = hidden
class Root(tk.Tk):
    def __init__(self):
        super().__init__()
        self.withdraw()
        self.wait()
    def wait(self):  # 启动完成之后再等一会儿，让对比有时间完成
        self.after(*(600, self.report) if hasattr(self, "app") else (50, self.wait))
    def report(self):
        app = self.app
        print(json.dumps({
            "tabs": [[t.path, t.get_content()] for t in app.tabs()],
            "diff": [[v.get() for v in w.path_vars] + [len(w.blocks)] for w in app.diff_windows],
            "errors": errors, "settings": main.SETTINGS_PATH}))
        sys.stdout.flush()
        app.exit()
tk.Tk = Root
main.main(sys.argv[1:])
"""


class CommandLine(TempDirCase):
    def run_app(self, *args):
        app = self.path("app")
        if not os.path.isdir(app):
            os.mkdir(app)
            for name in os.listdir(ROOT):
                if name.endswith((".py", ".ico")):
                    shutil.copy(os.path.join(ROOT, name), app)
        r = subprocess.run([sys.executable, "-B", "-c", DRIVER, *args], cwd=self.dir, capture_output=True, timeout=60,
                           env={**os.environ, "PYTHONPATH": app, "PYTHONUTF8": "1", "APPDATA": self.dir})
        self.assertEqual((r.returncode, r.stderr.decode("utf-8", "replace")), (0, ""))
        state = json.loads(r.stdout)
        self.assertEqual(os.path.dirname(state["settings"]), app)
        self.assertTrue(os.path.isfile(state["settings"]))
        return state

    def test_files(self):
        self.assertEqual(self.run_app()["tabs"], [[None, ""]])
        a, b = self.write("a b & 日本.txt", b"A"), self.write("b.txt", b"B")
        state = self.run_app("a b & 日本.txt", b, self.path("none.txt"))
        self.assertEqual((state["tabs"], len(state["errors"])), ([[a, "A"], [b, "B"]], 1))

    def test_diff(self):
        a, b, c = self.write("a.txt", b"1\n2\n"), self.write("b.txt", b"1\n3\n"), self.write("c.txt", b"C")
        self.assertEqual(self.run_app("--diff", a, b)["diff"], [[a, b, 1]])
        state = self.run_app("-d", "a.txt", b, c)
        self.assertEqual((state["diff"], state["tabs"]), ([[a, b, 1]], [[c, "C"]]))
        self.assertEqual(self.run_app("--diff", a)["diff"], [[a, "", 0]])
        self.assertEqual(self.run_app("--diff")["diff"], [["", "", 0]])


@unittest.skipUnless(sys.platform == "win32", "Windows 专用")
class DragAndDrop(AppCase):
    def send_drop(self, hwnd, files, point=(3, 4)):
        """构造真正的 WM_DROPFILES 消息，发给本进程自己的窗口。"""
        import ctypes
        import struct
        from ctypes import wintypes
        k32, u32 = ctypes.WinDLL("kernel32"), ctypes.WinDLL("user32")
        k32.GlobalAlloc.restype = k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        k32.GlobalLock.argtypes = k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p]
        data = struct.pack("<IiiII", 20, *point, 0, 1) + ("\0".join(files) + "\0\0").encode("utf-16-le")
        handle = k32.GlobalAlloc(0x42, len(data))
        ctypes.memmove(k32.GlobalLock(handle), data, len(data))
        k32.GlobalUnlock(handle)
        u32.SendMessageW(hwnd, dnd.WM_DROPFILES, handle, None)

    def test_drop_on_editor(self):
        self.assertTrue(self.app.drop.ok)
        files = [self.write("a b.txt", b"A"), self.write("日本.txt", b"B")]
        self.send_drop(self.root.winfo_id(), files + [self.dir])
        self.pump(0.4)
        self.assertEqual([t.path for t in self.app.tabs()], files)

    def test_drop_on_diff_window_then_close(self):
        win = main.DiffWindow(self.app)
        a, b = self.write("a.txt", b"A"), self.write("b.txt", b"B")
        self.send_drop(win.winfo_id(), [a, b])
        self.pump(0.4)
        self.assertEqual((len(win.blocks), [v.get() for v in win.path_vars]), (1, [a, b]))
        win.close()
        self.pump(0.3)

    def test_error_in_handler_does_not_stop_polling(self):
        got = []
        target = dnd.DropTarget(self.root, lambda files, pt: got.append(pt) or 1 / 0, interval=20)
        with open(os.devnull, "w") as null:
            stderr, sys.stderr = sys.stderr, null
            try:
                for _ in range(2):
                    self.send_drop(self.root.winfo_id(), [self.dir])
                    self.pump(0.1)
            finally:
                sys.stderr = stderr
        self.assertTrue(target.ok)
        self.assertEqual(got, [(3, 4)] * 2)


class Packaging(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(ROOT, name), encoding="utf-8-sig") as f:
            return f.read()

    def test_versions_agree(self):
        self.assertIn(f'#define AppVersion "{main.VERSION}"', self.read("installer/HanaEditor.iss"))

    def test_installer_languages_complete(self):
        iss = self.read("installer/HanaEditor.iss")
        messages = {}
        for lang, key in re.findall(r"(?m)^(\w+)\.(\w+)=", iss.split("[CustomMessages]")[1].split("[Tasks]")[0]):
            messages.setdefault(lang, set()).add(key)
        self.assertEqual(set(messages), {"chinesesimp", "japanese", "english"})
        self.assertEqual(messages["chinesesimp"], messages["japanese"])
        self.assertEqual(messages["chinesesimp"], messages["english"])
        used = set(re.findall(r"\{cm:(\w+)", iss)) - {"CreateDesktopIcon", "AdditionalIcons", "LaunchProgram"}
        self.assertLessEqual(used, messages["english"])

    def test_icon_generator(self):
        import importlib.util
        import struct
        spec = importlib.util.spec_from_file_location("make_icon", os.path.join(ROOT, "installer", "make_icon.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        images = [(16, mod.render(16, 1)), (24, mod.render(24, 1))]
        data = mod.ico(images)
        self.assertEqual(struct.unpack("<HHH", data[:6]), (0, 1, 2))
        for k, (size, png) in enumerate(images):
            w, h, _, _, _, bpp, length, offset = struct.unpack("<BBBBHHII", data[6 + 16 * k:22 + 16 * k])
            self.assertEqual((w, h, bpp, data[offset:offset + length]), (size, size, 32, png))


if __name__ == "__main__":
    unittest.main()
