# -*- coding: utf-8 -*-
"""Windows 下的文件拖放支持（WM_DROPFILES），不依赖第三方库。

窗口过程里只把文件名放进队列，由 Tk 的 after 轮询取出后再处理，
避免在 Windows 消息回调中重入 Tcl。
"""
import sys
import tkinter as tk

WM_DROPFILES = 0x0233
WM_NCDESTROY = 0x0082
GWLP_WNDPROC = -4


class DropTarget:
    def __init__(self, widget, on_drop, interval=150):
        self.widget = widget
        self.on_drop = on_drop
        self.interval = interval
        self.queue = []
        self.ok = False
        self._job = None
        if sys.platform != "win32":
            return
        try:
            self._install()
            self.ok = True
        except Exception:
            return
        widget.bind("<Destroy>", self._on_destroy, add="+")
        self._poll()

    def _on_destroy(self, event):
        if event.widget is self.widget and self._job is not None:
            self.widget.after_cancel(self._job)
            self._job = None

    def _install(self):
        import ctypes
        from ctypes import wintypes

        self._ct = ctypes
        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                                     wintypes.WPARAM, wintypes.LPARAM)
        set_long = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        set_long.restype = ctypes.c_void_p
        call_proc = user32.CallWindowProcW
        call_proc.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                              wintypes.WPARAM, wintypes.LPARAM]
        call_proc.restype = LRESULT
        query_file = shell32.DragQueryFileW
        query_file.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_wchar_p, wintypes.UINT]
        query_file.restype = wintypes.UINT
        query_point = shell32.DragQueryPoint
        query_point.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.POINT)]
        finish = shell32.DragFinish
        finish.argtypes = [ctypes.c_void_p]
        accept = shell32.DragAcceptFiles
        accept.argtypes = [wintypes.HWND, wintypes.BOOL]

        self.widget.update_idletasks()
        hwnd = self.widget.winfo_id()

        def wndproc(h, msg, wp, lp):
            if msg == WM_DROPFILES:
                try:
                    n = query_file(wp, 0xFFFFFFFF, None, 0)
                    files = []
                    for i in range(n):
                        length = query_file(wp, i, None, 0)
                        buf = ctypes.create_unicode_buffer(length + 1)
                        query_file(wp, i, buf, length + 1)
                        files.append(buf.value)
                    pt = wintypes.POINT()
                    query_point(wp, ctypes.byref(pt))
                    self.queue.append((files, (pt.x, pt.y)))
                finally:
                    finish(wp)
                return 0
            if msg == WM_NCDESTROY:
                set_long(h, GWLP_WNDPROC, self._old)
            return call_proc(self._old, h, msg, wp, lp)

        self._proc = WNDPROC(wndproc)  # 必须保持引用
        self._old = set_long(hwnd, GWLP_WNDPROC, ctypes.cast(self._proc, ctypes.c_void_p))
        accept(hwnd, True)

    def _poll(self):
        self._job = None
        while self.queue:
            files, pt = self.queue.pop(0)
            try:
                self.on_drop(files, pt)
            except Exception:
                import traceback
                traceback.print_exc()
        try:
            if self.widget.winfo_exists():  # 处理拖放时窗口可能已被关闭
                self._job = self.widget.after(self.interval, self._poll)
        except tk.TclError:
            pass
