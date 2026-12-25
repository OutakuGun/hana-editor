# -*- coding: utf-8 -*-
"""给正则匹配加时间限制，避免 (a+)+$ 之类的表达式让界面失去响应。

re 在匹配期间不释放 GIL，其他 Python 线程没有机会运行；但它会定期检查信号。
因此用系统定时器触发一个信号，再在信号处理函数里抛出异常来中断匹配。
只能在主线程中使用。
"""
import signal
import sys


class RegexTimeout(Exception):
    pass


_active = False
_timer = None     # (启动函数, 取消函数)；False 表示当前环境不支持


def _on_signal(signum, frame):
    if _active:
        raise RegexTimeout()


def _setup_windows():
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create, delete = k32.CreateTimerQueueTimer, k32.DeleteTimerQueueTimer
    create.argtypes = [ctypes.POINTER(wintypes.HANDLE), wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.ULONG]
    create.restype = wintypes.BOOL
    delete.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE]
    # 定时器线程直接调用 C 运行库的 raise(SIGBREAK)，不需要 GIL
    c_raise = ctypes.cast(getattr(ctypes.CDLL("ucrtbase"), "raise"), ctypes.c_void_p)
    signal.signal(signal.SIGBREAK, _on_signal)

    def start(seconds):
        h = wintypes.HANDLE()
        if not create(ctypes.byref(h), None, c_raise, int(signal.SIGBREAK), int(seconds * 1000), 0, 0x8):
            return None
        return h

    def cancel(h):
        if h:
            delete(None, h, wintypes.HANDLE(-1))  # 等待回调结束后再返回
    return start, cancel


def _setup_posix():
    signal.signal(signal.SIGALRM, _on_signal)
    return (lambda s: signal.setitimer(signal.ITIMER_REAL, s),
            lambda h: signal.setitimer(signal.ITIMER_REAL, 0))


def run_limited(fn, seconds):
    """执行 fn()，超过 seconds 秒时抛出 RegexTimeout。fn 中只应做匹配，不要修改界面。"""
    global _active, _timer
    if _timer is None:
        try:
            _timer = _setup_windows() if sys.platform == "win32" else _setup_posix()
        except Exception:
            _timer = False
    if not _timer or _active:
        return fn()
    start, cancel = _timer
    handle = None
    _active = True
    try:
        try:
            handle = start(seconds)
            return fn()
        finally:
            _active = False
    finally:  # 信号只触发一次，即使恰好打断了上面的 finally，这里也一定能执行完
        _active = False
        cancel(handle)
