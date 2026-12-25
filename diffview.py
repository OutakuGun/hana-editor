# -*- coding: utf-8 -*-
"""左右并排的文件对比窗口。"""
import bisect
import difflib
import os
import re
import tkinter as tk
from array import array
from collections import Counter
from tkinter import ttk, filedialog, messagebox

import dnd
import textio
from common import DIFF_MARK_KEY, split_lines, split_long_lines, tk_len
from ui import FlatButton, GradientLine, dark_entry

PADY = 2
KIND_NAME = {"replace": "修改", "delete": "仅左侧", "insert": "仅右侧"}


class Source:
    """对比的一侧：磁盘上的文件，或编辑器里尚未保存的内容。"""

    def __init__(self, path=None, getter=None, label=None, encoding=None, format=None):
        self.path = os.path.abspath(path) if path else None
        self.getter = getter
        self.label = label or self.path or ""
        self.encoding = encoding    # 读取文件时指定的编码；None 表示自动识别
        self.format = format        # 返回编辑器标签的 (编码, 换行符)
        self.loaded = (None, None)  # 上次读取时的 (编码, 换行符)；没有换行时换行符为 None

    def load(self):
        if self.getter is not None:
            try:
                text = self.getter()
                enc, eol = self.format() if self.format else (None, None)
                self.loaded = (enc, eol if "\n" in text else None)
                return text, "编辑器中的内容"
            except tk.TclError:  # 标签已关闭
                self.getter = None
                if not self.path:
                    raise OSError("对应的编辑器标签已经关闭")
        text, enc, eol, info = textio.read_file(self.path, self.encoding)
        self.loaded = (enc, eol if "\n" in text else None)
        desc = f"{textio.enc_name(enc)} · {textio.EOL_NAMES[eol]}"
        if info["errors"]:
            desc += " · 含无法解码的字节"
        if info["mixed_eol"]:
            desc += " · 混用多种换行符"
        return text, desc


MYERS_MAX_D = 800       # 每一轮最多处理的差异数
MYERS_ROUNDS = 25


def _common_ends(a, b):
    """相同的开头和结尾各有几个元素。"""
    n, m = len(a), len(b)
    p = 0
    while p < n and p < m and a[p] == b[p]:
        p += 1
    s = 0
    while s < n - p and s < m - p and a[n - 1 - s] == b[m - 1 - s]:
        s += 1
    return p, s


def _unique_anchors(a, b):
    """两边都只出现一次的相同行，取其中顺序一致的最长一组 (patience diff)。"""
    ca, cb = Counter(a), Counter(b)
    where = {x: j for j, x in enumerate(b) if cb[x] == 1}
    tails, links = [], []       # tails[k]: 长度为 k+1 的递增序列末尾 (j, links 的下标)
    for i, x in enumerate(a):
        if ca[x] != 1 or x not in where:
            continue
        j = where[x]
        k = bisect.bisect_left(tails, (j,))
        links.append((i, j, tails[k - 1][1] if k else -1))
        tails[k:k + 1] = [(j, len(links) - 1)]
    out = []
    at = tails[-1][1] if tails else -1
    while at >= 0:
        i, j, at = links[at]
        out.append((i, j))
    return out[::-1]


def _myers_round(a, b):
    """Myers O(ND) 的一轮。返回 (相同行的配对, 处理到的 a 位置, b 位置)。

    差异超过 MYERS_MAX_D 时，在走得最远的位置停下，由调用者从那里继续。
    """
    n, m = len(a), len(b)
    size = MYERS_MAX_D + 2
    v, trace = [0] * (2 * size + 1), []
    end = None
    for d in range(MYERS_MAX_D + 1):
        trace.append(array("i", v[size - d - 1:size + d + 2]))
        for k in range(-d, d + 1, 2):
            if k == -d or (k != d and v[size + k - 1] < v[size + k + 1]):
                x = v[size + k + 1]
            else:
                x = v[size + k - 1] + 1
            y = x - k
            while x < n and y < m and a[x] == b[y]:
                x += 1
                y += 1
            v[size + k] = x
            if x >= n and y >= m:
                end = (x, y)
                break
        if end:
            break
    else:
        end = max(((v[size + k], v[size + k] - k) for k in range(-d, d + 1, 2)
                   if v[size + k] <= n and 0 <= v[size + k] - k <= m), key=sum)
    pairs = []
    x, y = end
    for dd in range(d, -1, -1):
        t, base, k = trace[dd], dd + 1, x - y
        pk = k + 1 if k == -dd or (k != dd and t[base + k - 1] < t[base + k + 1]) else k - 1
        px = t[base + pk] if dd else 0
        py = px - pk if dd else 0
        while x > px and y > py:
            x -= 1
            y -= 1
            pairs.append((x, y))
        x, y = px, py
    return pairs[::-1], end[0], end[1]


def _myers(a, b):
    out = []
    i = j = 0
    for _ in range(MYERS_ROUNDS):
        pairs, di, dj = _myers_round(a[i:], b[j:])
        out += [(x + i, y + j) for x, y in pairs]
        i, j = i + di, j + dj
        if i >= len(a) or j >= len(b):
            return out
    return out + [(x + i, y + j) for x, y in _difflib_matches(a[i:], b[j:], True)]


def _difflib_matches(a, b, autojunk):
    sm = difflib.SequenceMatcher(None, a, b, autojunk=autojunk)
    return [(i + k, j + k) for i, j, size in sm.get_matching_blocks() for k in range(size)]


def _matches(a, b, depth=0):
    """返回相同行的 (左下标, 右下标) 列表。小块用 difflib，大块先用唯一的行切开。"""
    p, s = _common_ends(a, b)
    out = [(k, k) for k in range(p)]
    n, m = len(a) - s, len(b) - s
    ma, mb = a[p:n], b[p:m]
    if ma and mb:
        if len(ma) * len(mb) <= 1000000:
            found = _difflib_matches(ma, mb, False)
        else:
            anchors = _unique_anchors(ma, mb) if depth < 20 else []
            if anchors:
                found = []
                i0 = j0 = 0
                for i, j in anchors + [(len(ma), len(mb))]:
                    found += [(x + i0, y + j0) for x, y in _matches(ma[i0:i], mb[j0:j], depth + 1)]
                    if i < len(ma):
                        found.append((i, j))
                    i0, j0 = i + 1, j + 1
            else:
                # 只在一边出现的行不可能配对，先去掉
                keep_a, keep_b = set(mb), set(ma)
                ia = [i for i, x in enumerate(ma) if x in keep_a]
                ib = [j for j, x in enumerate(mb) if x in keep_b]
                found = [(ia[x], ib[y]) for x, y in _myers([ma[i] for i in ia], [mb[j] for j in ib])]
        out += [(x + p, y + p) for x, y in found]
    out += [(n + k, m + k) for k in range(s)]
    return out


def diff_opcodes(a, b):
    """与 difflib 的 get_opcodes() 格式相同，但大文件、重复行很多的文件也能较快完成。"""
    ids = {}
    a = [ids.setdefault(x, len(ids)) for x in a]
    b = [ids.setdefault(x, len(ids)) for x in b]
    ops = []
    i = j = 0
    for x, y in _matches(a, b) + [(len(a), len(b))]:
        if x > i or y > j:
            tag = "replace" if x > i and y > j else "delete" if x > i else "insert"
            ops.append((tag, i, x, j, y))
        if x < len(a):
            if ops and ops[-1][0] == "equal" and ops[-1][2] == x and ops[-1][4] == y:
                ops[-1] = ("equal", ops[-1][1], x + 1, ops[-1][3], y + 1)
            else:
                ops.append(("equal", x, x + 1, y, y + 1))
        i, j = x + 1, y + 1
    return ops


NO_NEWLINE = "\n\\ No newline at end of file"


def unified_diff(text_a, text_b, label_a, label_b, context=3, eol="\n"):
    """生成可供 patch / git apply 使用的 unified diff。内容相同时返回空字符串。

    text_a、text_b 以 \\n 换行；eol 是所针对的文件实际使用的换行符，写在补丁的每一行内容之后。
    """
    sides = []
    for text in (text_a, text_b):
        lines = [line + eol[:-1] for line in split_lines(text)]
        if lines and not text.endswith("\n"):
            lines[-1] = lines[-1][:len(lines[-1]) - len(eol) + 1] + NO_NEWLINE
        sides.append(lines)
    a, b = sides
    groups, group = [], []
    ops = diff_opcodes(a, b)
    for k, (tag, i1, i2, j1, j2) in enumerate(ops):
        if tag != "equal":
            group.append((tag, i1, i2, j1, j2))
            continue
        if group:  # 差异之后的几行
            end = min(i2 - i1, context)
            if k < len(ops) - 1 and i2 - i1 <= 2 * context:
                group.append((tag, i1, i2, j1, j2))
                continue
            group.append((tag, i1, i1 + end, j1, j1 + end))
            groups.append(group)
            group = []
        if k < len(ops) - 1:  # 差异之前的几行
            start = min(i2 - i1, context)
            group.append((tag, i2 - start, i2, j2 - start, j2))
    if group:
        groups.append(group)
    if not groups:
        return ""

    def header(prefix, label):
        return f"{prefix} {label}" + ("\t" if " " in label and "\t" not in label else "")  # 与 git 相同，路径含空格时以 Tab 结束

    def span(start, end):
        size = end - start
        return str(start + 1) if size == 1 else f"{start + 1 if size else start},{size}"

    out = [header("---", label_a), header("+++", label_b)]
    for group in groups:
        first, last = group[0], group[-1]
        out.append(f"@@ -{span(first[1], last[2])} +{span(first[3], last[4])} @@")
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                out += [" " + x for x in a[i1:i2]]
            else:
                out += ["-" + x for x in a[i1:i2]] + ["+" + x for x in b[j1:j2]]
    return "\n".join(out) + "\n"


def _similar(x, y):
    sm = difflib.SequenceMatcher(None, x, y, autojunk=False)
    if sm.real_quick_ratio() < 0.5 or sm.quick_ratio() < 0.5:
        return 0.0
    r = sm.ratio()
    return r if r >= 0.5 else 0.0


def _roughly_similar(x, y):
    r = difflib.SequenceMatcher(None, x, y, autojunk=False).quick_ratio()
    return r if r >= 0.5 else 0.0


def align_block(a, b):
    """把一个"修改块"里的左右各行按相似度配对。

    返回 [(左行下标或 None, 右行下标或 None), ...]。相似的行配成一对；
    配对之间剩下的行按位置并排，多出来的行作为"仅左侧 / 仅右侧"。
    """
    n, m = len(a), len(b)
    anchors = []
    la, lb = sum(map(len, a)), sum(map(len, b))
    # 行很长时只比较字符的构成，再长就直接按位置并排，避免界面长时间没有响应
    similar = _similar if la * lb <= 20000000 else _roughly_similar
    if 1 < n * m <= 4000 and (similar is _similar or la * m + lb * n <= 3000000):
        sim = [[similar(a[i], b[j]) for j in range(m)] for i in range(n)]
        dp = [[0.0] * (m + 1) for _ in range(n + 1)]
        for i in range(n - 1, -1, -1):
            for j in range(m - 1, -1, -1):
                best = max(dp[i + 1][j], dp[i][j + 1])
                if sim[i][j] > 0:
                    best = max(best, sim[i][j] + dp[i + 1][j + 1])
                dp[i][j] = best
        i = j = 0
        while i < n and j < m:
            if sim[i][j] > 0 and dp[i][j] == sim[i][j] + dp[i + 1][j + 1]:
                anchors.append((i, j))
                i += 1
                j += 1
            elif dp[i][j] == dp[i + 1][j]:
                i += 1
            else:
                j += 1
    pairs = []
    pi = pj = 0
    for ai, aj in anchors + [(n, m)]:
        gap_a, gap_b = list(range(pi, ai)), list(range(pj, aj))
        for k in range(max(len(gap_a), len(gap_b))):
            pairs.append((gap_a[k] if k < len(gap_a) else None,
                          gap_b[k] if k < len(gap_b) else None))
        if ai < n and aj < m:
            pairs.append((ai, aj))
        pi, pj = ai + 1, aj + 1
    return pairs


def char_spans(la, lb):
    """一对修改行中，左右各自不同的字符区间。差异过大时返回 None（整行已着色）。"""
    p, s = _common_ends(la, lb)
    ma, mb = la[p:len(la) - s], lb[p:len(lb) - s]
    if len(ma) * len(mb) > 250000:  # 中间不同的部分太长，不再细分
        if (p + s) * 2 < 0.3 * (len(la) + len(lb)):
            return None
        return [(p, p + len(ma))], [(p, p + len(mb))]
    sm = difflib.SequenceMatcher(None, ma, mb, autojunk=False)
    same = p + s + sum(size for _, _, size in sm.get_matching_blocks())
    if 2 * same < 0.3 * (len(la) + len(lb)):
        return None
    left, right = [], []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if i2 > i1:
            left.append((i1 + p, i2 + p))
        if j2 > j1:
            right.append((j1 + p, j2 + p))
    return left, right


class DiffWindow(tk.Toplevel):
    def __init__(self, app, left=None, right=None):
        super().__init__(app.root)
        self.app = app
        self.font = app.font
        self.theme = app.theme
        self.title("文件对比 — Hana Editor")
        self.geometry("1240x760")
        self.minsize(640, 360)
        self.sources = [left, right]
        self.path_vars = [tk.StringVar(value=left.label if left else ""),
                          tk.StringVar(value=right.label if right else "")]
        self.info_vars = [tk.StringVar(), tk.StringVar()]
        self.ignore_ws = tk.BooleanVar(value=False)
        self.ignore_case = tk.BooleanVar(value=False)
        self.summary = tk.StringVar(value="请指定左右两个文件后点击「比较」，也可以直接把文件拖放到窗口里。")
        self.lines = ([], [])
        self.contents = None    # 两侧的全文，导出差异时使用
        self.nums = ([], [])
        self.blocks = []        # [(起始行, 结束行(不含), 类型)]，行号从 0 开始
        self.row_block = []     # 每一行所属的差异块编号，-1 表示相同
        self.cur = None
        self._base_summary = ""
        self.gutter_width = 50
        self._jobs = {}
        self.driver = None
        self._build()
        self.driver = self.texts[0]
        self.drop = dnd.DropTarget(self, self._on_drop)
        self.protocol("WM_DELETE_WINDOW", self.close)
        app.diff_windows.append(self)
        if left and right:
            self._schedule("start", self.compare, 30)
        else:
            self._schedule("start", lambda: self.entries[0 if not left else 1].focus_set(), 30)

    # ---- 界面 -----------------------------------------------------------
    def _build(self):
        th = self.theme
        th.paint(self, bg="chrome")
        GradientLine(self).pack(side="top", fill="x")
        tb = tk.Frame(self, bd=0)
        th.paint(tb, bg="chrome")
        tb.pack(side="top", fill="x", pady=(2, 0))
        title = tk.Label(tb, text="文件对比", font=th.ui_bold, padx=14)
        th.paint(title, bg="chrome", fg="editor_fg")
        title.pack(side="left")

        def btn(icon, cmd, tip):
            FlatButton(tb, th, th.icon(icon), cmd, tooltip=tip, size=11).pack(side="left", padx=1, pady=6)

        def sep():
            s = tk.Frame(tb, width=1, height=18)
            th.paint(s, bg="border")
            s.pack(side="left", padx=8)

        btn("refresh", self.compare, "重新比较 (F5)")
        btn("swap", self.swap, "交换左右")
        sep()
        btn("up", self.prev_diff, "上一处差异 (Shift+F8)")
        btn("down", self.next_diff, "下一处差异 (F8)")
        sep()
        self.ws_btn = FlatButton(tb, th, "忽略空白", self._toggle_opts, icon=False, toggle=True, padx=10)
        self.ws_btn.pack(side="left", padx=1)
        self.case_btn = FlatButton(tb, th, "忽略大小写", self._toggle_opts, icon=False, toggle=True, padx=10)
        self.case_btn.pack(side="left", padx=1)
        sep()
        btn("export", self.export, "导出差异（unified diff）")
        self.summary_label = tk.Label(tb, textvariable=self.summary, font=th.ui_font, padx=12)
        th.paint(self.summary_label, bg="chrome", fg="dim")
        self.summary_label.pack(side="left")

        legend = tk.Frame(self, bd=0)
        th.paint(legend, bg="status_bg")
        legend.pack(side="bottom", fill="x")
        line = tk.Frame(self, height=1)
        th.paint(line, bg="border")
        line.pack(side="bottom", fill="x")
        for key, label in (("chg", "修改的行"), ("chgchar", "修改的文字"), ("del", "仅左侧有"),
                           ("ins", "仅右侧有"), ("fill", "对齐用空行")):
            sw = tk.Frame(legend, width=12, height=12, highlightthickness=1)
            th.paint(sw, bg=key, highlightbackground="border")
            sw.pack(side="left", padx=(14, 5), pady=6)
            lb = tk.Label(legend, text=label, font=th.ui_small)
            th.paint(lb, bg="status_bg", fg="dim")
            lb.pack(side="left")
        hint = tk.Label(legend, text="右键可在编辑器中打开对应行 · 拖放 2 个文件即可对比", font=th.ui_small, padx=12)
        th.paint(hint, bg="status_bg", fg="dim")
        hint.pack(side="right")

        body = tk.Frame(self, bd=0)
        th.paint(body, bg="editor_bg")
        body.pack(side="top", fill="both", expand=True)
        self.texts, self.gutters, self.hsbs, self.entries = [], [], [], []
        for i in (0, 1):
            col = 0 if i == 0 else 3
            head = tk.Frame(body, bd=0)
            th.paint(head, bg="chrome")
            head.grid(row=0, column=col, columnspan=2, sticky="ew")
            chip = tk.Label(head, text="左" if i == 0 else "右", font=th.ui_bold, padx=8)
            th.paint(chip, bg="accent", fg="on_accent")
            chip.pack(side="left", padx=(10, 6), pady=8)
            ent = dark_entry(th, head, textvariable=self.path_vars[i])
            ent.pack(side="left", fill="x", expand=True, ipady=4)
            ent.bind("<Return>", lambda e: self.compare())
            FlatButton(head, th, th.icon("open"), lambda i=i: self.browse(i), tooltip="选择文件",
                       size=10).pack(side="left", padx=4)
            info = tk.Label(head, textvariable=self.info_vars[i], font=th.ui_small, padx=6)
            th.paint(info, bg="chrome", fg="dim")
            info.pack(side="left", padx=(0, 8))
            self.entries.append(ent)

            g = tk.Canvas(body, width=self.gutter_width, bd=0, highlightthickness=0, takefocus=0, cursor="arrow")
            th.paint(g, bg="editor_bg")
            t = tk.Text(body, wrap="none", font=self.font, bd=0, highlightthickness=0,
                        padx=6, pady=PADY, cursor="xterm", undo=False)
            th.paint(t, bg="editor_bg", fg="editor_fg", selectbackground="select",
                     inactiveselectbackground="select", selectforeground="editor_fg")
            t.configure(state="disabled")
            hsb = ttk.Scrollbar(body, orient="horizontal", command=lambda *a, i=i: self._hscroll(i, *a),
                                style="Hana.Horizontal.TScrollbar")
            t.configure(yscrollcommand=lambda f, l, i=i: self._on_yscroll(i, f, l),
                        xscrollcommand=lambda f, l, i=i: self._on_xscroll(i, f, l))
            g.grid(row=1, column=col, sticky="ns")
            t.grid(row=1, column=col + 1, sticky="nsew")
            hsb.grid(row=2, column=col + 1, sticky="ew")

            for w in (t, g, hsb):
                w.bind("<Enter>", lambda e, i=i: self._set_driver(i), add="+")
            t.bind("<FocusIn>", lambda e, i=i: self._set_driver(i), add="+")
            t.bind("<ButtonRelease-1>", lambda e, i=i: self._on_click(i, e))
            t.bind("<Button-3>", lambda e, i=i: self._context_menu(i, e))
            t.bind("<Configure>", lambda e, i=i: self._schedule(f"g{i}", lambda: self.draw_gutter(i)))
            g.bind("<MouseWheel>", lambda e, t=t: t.yview_scroll(-(e.delta // 120) * 3, "units"))
            self.texts.append(t)
            self.gutters.append(g)
            self.hsbs.append(hsb)

        mid = tk.Frame(body, width=2)
        th.paint(mid, bg="border")
        mid.grid(row=0, column=2, rowspan=3, sticky="ns")
        self.vsb = ttk.Scrollbar(body, orient="vertical", command=self._vscroll, style="Hana.Vertical.TScrollbar")
        self.vsb.grid(row=1, column=5, sticky="ns")
        self.map = tk.Canvas(body, width=14, bd=0, highlightthickness=0, cursor="hand2")
        th.paint(self.map, bg="chrome")
        self.map.grid(row=1, column=6, sticky="ns")
        self.map.bind("<Configure>", lambda e: self._schedule("map", self.draw_map))
        self.map.bind("<Button-1>", self._map_click)
        self.map.bind("<B1-Motion>", self._map_click)
        body.columnconfigure(1, weight=1, uniform="side")
        body.columnconfigure(4, weight=1, uniform="side")
        body.rowconfigure(1, weight=1)
        th.on_change(self.restyle)
        self.restyle()

        for seq, fn in (("<F5>", self.compare), ("<F8>", self.next_diff), ("<Shift-F8>", self.prev_diff),
                        ("<Alt-Down>", self.next_diff), ("<Alt-Up>", self.prev_diff),
                        ("<Control-w>", self.close), ("<Control-W>", self.close)):
            self.bind(seq, lambda e, fn=fn: (fn(), "break")[1])

    def restyle(self):
        if not self.winfo_exists():
            return False
        p = self.theme.p
        for t in self.texts:
            for tag in ("chg", "del", "ins", "fill", "chgchar"):
                t.tag_configure(tag, background=p[tag])
            t.tag_raise("sel")
        for i in (0, 1):
            self.draw_gutter(i)
        self.draw_map()
        self.theme.titlebar(self)

    def _toggle_opts(self):
        self.ignore_ws.set(self.ws_btn.on)
        self.ignore_case.set(self.case_btn.on)
        self._recompare()

    def _schedule(self, key, fn, delay=None):
        if key not in self._jobs:
            def run():
                self._jobs.pop(key, None)
                fn()
            self._jobs[key] = self.after_idle(run) if delay is None else self.after(delay, run)

    # ---- 滚动同步 -------------------------------------------------------
    def _set_driver(self, i):
        self.driver = self.texts[i]

    def _vscroll(self, *args):
        self.driver = self.texts[0]
        self.texts[0].yview(*args)

    def _hscroll(self, i, *args):
        self.driver = self.texts[i]
        self.texts[i].xview(*args)

    def _on_yscroll(self, i, first, last):
        if i == 0:
            self.vsb.set(first, last)
            self._schedule("view", self.draw_map_view)
        self._schedule(f"g{i}", lambda: self.draw_gutter(i))
        if self.texts[i] is self.driver:
            self._sync_y(i)

    def _top_row(self, t):
        """最上面一行的行号，以及它已经滚出画面的像素数。"""
        split_long_lines(t)
        line = int(t.index("@0,0").split(".")[0])
        info = t.dlineinfo(f"{line}.0")
        return line, max(0, PADY - info[1]) if info else 0

    def _sync_y(self, i):
        """按"行"同步另一侧：即使两侧某些行高度不同（字体回退），也保持同一行对齐。

        直接指定行号，不换算成全文的像素位置：那样 Tk 必须先量完每一行的高度，几万行时界面会停住好几秒。
        """
        src, dst = self.texts[i], self.texts[1 - i]
        top = line, hidden = self._top_row(src)
        if self._top_row(dst) != top:
            dst.yview(f"{line}.0")
            if hidden:
                dst.yview_scroll(hidden, "pixels")

    def _on_xscroll(self, i, first, last):
        self.hsbs[i].set(first, last)
        src = self.texts[i]
        if src is not self.driver:
            return
        first, last = float(first), float(last)
        if last - first <= 0:
            return
        offset = first * src.winfo_width() / (last - first)
        dst = self.texts[1 - i]
        df, dl = dst.xview()
        if dl - df <= 0:
            return
        target = offset / (dst.winfo_width() / (dl - df))
        if abs(df - target) > 1e-6:
            dst.xview_moveto(target)

    # ---- 绘制 -----------------------------------------------------------
    def draw_gutter(self, i):
        c, t = self.gutters[i], self.texts[i]
        nums = self.nums[i]
        c.delete("all")
        w, h = self.gutter_width, t.winfo_height()
        if int(c.cget("width")) != w:
            c.configure(width=w)
        p = self.theme.p
        ascent = self.font.metrics("ascent")
        cur_range = range(*self.blocks[self.cur][:2]) if self.cur is not None else range(0)
        split_long_lines(t)
        ln = int(t.index("@0,0").split(".")[0])
        while ln <= len(nums):
            info = t.dlineinfo(f"{ln}.0")
            if info is None or info[1] > h:
                break
            y, lh, base = info[1], info[3], info[4]
            row = ln - 1
            color = p["gutter_fg"]
            b = self.row_block[row]
            if row in cur_range:
                c.create_rectangle(0, y, w, y + lh, fill=p["accent"], width=0)
                color = p["on_accent"]
            elif b >= 0:
                c.create_rectangle(0, y, 4, y + lh, fill=p[DIFF_MARK_KEY[self.blocks[b][2]]], width=0)
            if nums[row] is not None:
                c.create_text(w - 8, y + base - ascent, anchor="ne", text=str(nums[row]),
                              font=self.font, fill=color)
            ln += 1

    def draw_map(self):
        c = self.map
        c.delete("all")
        h, w = c.winfo_height(), c.winfo_width()
        rows = len(self.row_block)
        p = self.theme.p
        if not rows:
            return
        for idx, (s, e, kind) in enumerate(self.blocks):
            y1 = s / rows * h
            y2 = max(y1 + 2, e / rows * h)
            c.create_rectangle(3, y1, w - 3, y2, fill=p[DIFF_MARK_KEY[kind]], width=0)
        self.draw_map_view()

    def draw_map_view(self):
        """缩略图上表示当前画面的方框。滚动时只重画它，不重画所有差异。"""
        c = self.map
        c.delete("view")
        if not self.row_block:
            return
        h, w = c.winfo_height(), c.winfo_width()
        f, l = self.texts[0].yview()
        c.create_rectangle(1, f * h, w - 2, max(f * h + 4, l * h), outline=self.theme.p["dim"], tags="view")

    def _map_click(self, event):
        h = self.map.winfo_height()
        if h <= 0:
            return
        f, l = self.texts[0].yview()
        self.driver = self.texts[0]
        self.texts[0].yview_moveto(max(0.0, event.y / h - (l - f) / 2))

    # ---- 比较 -----------------------------------------------------------
    def browse(self, i):
        cur = self.sources[i]
        init = os.path.dirname(cur.path) if cur and cur.path else None
        path = filedialog.askopenfilename(parent=self, title="选择左侧文件" if i == 0 else "选择右侧文件",
                                          initialdir=init)
        if path:
            self.set_side(i, Source(path=path))
            if all(self.path_vars[k].get().strip() for k in (0, 1)):
                self.compare()

    def set_side(self, i, source):
        self.sources[i] = source
        self.path_vars[i].set(source.label)

    def _resolve(self, i):
        value = self.path_vars[i].get().strip().strip('"')
        src = self.sources[i]
        if src and value == src.label:
            return src
        if not value:
            return None
        src = Source(path=value)
        self.set_side(i, src)
        return src

    def _recompare(self):
        if self.contents is not None:
            self.compare()

    def compare(self):
        loaded, contents = [], []
        for i in (0, 1):
            src = self._resolve(i)
            if src is None:
                self.summary.set("请先指定左右两侧的文件。")
                self.bell()
                self.entries[i].focus_set()
                return
            try:
                text, desc = src.load()
            except (OSError, ValueError) as e:
                messagebox.showerror("文件对比", f"无法读取{'左' if i == 0 else '右'}侧文件:\n{src.label}\n\n{e}",
                                     parent=self)
                return
            lines = split_lines(text)
            self.info_vars[i].set(f"{desc} · {len(lines)} 行")
            loaded.append(lines)
            contents.append(text)
        names = [os.path.basename(s.path) if s.path else s.label for s in self.sources]
        self.title(f"{names[0]} ↔ {names[1]} — 文件对比")
        self.contents = tuple(contents)
        self.config(cursor="watch")
        self.update_idletasks()
        try:
            self._render(*loaded)
        finally:
            self.config(cursor="")

    def _format_notes(self):
        """逐行对比看不出来的差异：文件末尾的换行、换行符、编码。"""
        notes = []
        ends = [text.endswith("\n") for text in self.contents]
        if all(self.contents) and ends[0] != ends[1]:
            notes.append(f"仅{'左' if ends[0] else '右'}侧以换行结尾")
        (enc_a, eol_a), (enc_b, eol_b) = (s.loaded for s in self.sources)
        if eol_a and eol_b and eol_a != eol_b:
            notes.append(f"换行符不同 ({textio.EOL_NAMES[eol_a]} / {textio.EOL_NAMES[eol_b]})")
        if enc_a and enc_b and enc_a != enc_b:
            notes.append(f"编码不同 ({textio.enc_name(enc_a)} / {textio.enc_name(enc_b)})")
        return notes

    def _key(self):
        ws, case = self.ignore_ws.get(), self.ignore_case.get()
        if not ws and not case:
            return None
        def key(s):
            if ws:
                s = re.sub(r"\s+", "", s)
            if case:
                s = s.lower()
            return s
        return key

    def _render(self, a, b):
        self.lines = (a, b)
        key = self._key()
        ka, kb = (a, b) if key is None else ([key(x) for x in a], [key(x) for x in b])
        rows = ([], [])
        nums = ([], [])
        blocks, row_block, spans = [], [], []
        for tag, i1, i2, j1, j2 in diff_opcodes(ka, kb):
            if tag == "equal":
                for k in range(i2 - i1):
                    rows[0].append(a[i1 + k]); nums[0].append(i1 + k + 1)
                    rows[1].append(b[j1 + k]); nums[1].append(j1 + k + 1)
                    row_block.append(-1)
                continue
            if tag == "delete":
                pairs = [(i, None) for i in range(i1, i2)]
            elif tag == "insert":
                pairs = [(None, j) for j in range(j1, j2)]
            else:
                pairs = [(None if x is None else i1 + x, None if y is None else j1 + y)
                         for x, y in align_block(ka[i1:i2], kb[j1:j2])]
            prev_kind = None
            for li, rj in pairs:
                kind = "replace" if li is not None and rj is not None else (
                    "delete" if li is not None else "insert")
                row = len(rows[0])
                if kind != prev_kind:
                    blocks.append([row, row, kind])
                    prev_kind = kind
                blocks[-1][1] = row + 1
                for side, idx, src in ((0, li, a), (1, rj, b)):
                    if idx is None:
                        rows[side].append(""); nums[side].append(None)
                    else:
                        rows[side].append(src[idx]); nums[side].append(idx + 1)
                if kind == "replace":
                    sp = char_spans(a[li], b[rj])
                    if sp:
                        spans.append((row, sp))
                row_block.append(len(blocks) - 1)
        blocks = [tuple(blk) for blk in blocks]

        self.nums, self.blocks, self.row_block, self.cur = nums, blocks, row_block, None
        digits = len(str(max(len(a), len(b), 1)))
        self.gutter_width = self.font.measure("0" * max(3, digits)) + 22

        side_tag = {"replace": ("chg", "chg"), "delete": ("del", "fill"), "insert": ("fill", "ins")}
        for side in (0, 1):
            t = self.texts[side]
            t.configure(state="normal")
            t.delete("1.0", "end")
            t.insert("1.0", "\n".join(rows[side]))
            for s, e, kind in blocks:
                t.tag_add(side_tag[kind][side], f"{s + 1}.0", f"{e + 1}.0")
                if kind == "replace":
                    # 修改块中行数较少的一侧，补齐的空行用灰色
                    filler = [r for r in range(s, e) if nums[side][r] is None]
                    if filler:
                        t.tag_add("fill", f"{filler[0] + 1}.0", f"{filler[-1] + 2}.0")
            for row, sp in spans:
                for c1, c2 in sp[side]:
                    line = rows[side][row]
                    t.tag_add("chgchar", f"{row + 1}.{tk_len(line[:c1])}", f"{row + 1}.{tk_len(line[:c2])}")
            t.configure(state="disabled")
            t.yview_moveto(0)
            t.xview_moveto(0)

        n = len(blocks)
        notes = self._format_notes()
        if n == 0:
            same = "各行内容相同" if a == b else "在忽略空白 / 大小写的条件下内容相同"
            if notes:
                self.summary.set(f"{same}，但" + "，".join(notes))
            else:
                self.summary.set("两个文件内容相同。" if a == b else same + "。")
        else:
            counts = {k: sum(1 for blk in blocks if blk[2] == k) for k in KIND_NAME}
            detail = "，".join(f"{KIND_NAME[k]} {v}" for k, v in counts.items() if v)
            self.summary.set(" · ".join([f"共 {n} 处差异（{detail}）"] + notes))
        self._base_summary = self.summary.get()
        self.driver = self.texts[0]
        for i in (0, 1):
            self.draw_gutter(i)
        self.draw_map()
        if blocks:
            self._schedule("first", lambda: self.goto_block(0))

    # ---- 差异导航 -------------------------------------------------------
    def _visible_rows(self):
        t = self.texts[0]
        split_long_lines(t)
        top = int(t.index("@0,0").split(".")[0]) - 1
        bottom = int(t.index(f"@0,{t.winfo_height()}").split(".")[0]) - 1
        return top, bottom

    def next_diff(self):
        if not self.blocks:
            self.bell()
            return
        top, bottom = self._visible_rows()
        if self.cur is not None and top <= self.blocks[self.cur][0] <= bottom:
            idx = self.cur + 1
        else:
            idx = next((k for k, blk in enumerate(self.blocks) if blk[0] >= top), len(self.blocks))
        if idx >= len(self.blocks):
            self.bell()
            self.summary.set(self._base_summary + " · 已经是最后一处")
            return
        self.goto_block(idx)

    def prev_diff(self):
        if not self.blocks:
            self.bell()
            return
        top, bottom = self._visible_rows()
        if self.cur is not None and top <= self.blocks[self.cur][0] <= bottom:
            idx = self.cur - 1
        else:
            idx = max((k for k, blk in enumerate(self.blocks) if blk[0] < top), default=-1)
        if idx < 0:
            self.bell()
            self.summary.set(self._base_summary + " · 已经是第一处")
            return
        self.goto_block(idx)

    def goto_block(self, idx):
        self.cur = idx
        s, e, kind = self.blocks[idx]
        t = self.texts[0]
        self.driver = t
        t.yview(f"{max(0, s - 3) + 1}.0")
        for tt in self.texts:
            tt.mark_set("insert", f"{s + 1}.0")
        self.summary.set(f"{self._base_summary} · 第 {idx + 1} 处（{KIND_NAME[kind]}）")
        for i in (0, 1):
            self.draw_gutter(i)

    def _on_click(self, i, event):
        if not self.row_block:
            return
        row = int(self.texts[i].index(f"@{event.x},{event.y}").split(".")[0]) - 1
        if 0 <= row < len(self.row_block) and self.row_block[row] >= 0:
            self.cur = self.row_block[row]
            s, e, kind = self.blocks[self.cur]
            self.summary.set(f"{self._base_summary} · 第 {self.cur + 1} 处（{KIND_NAME[kind]}）")
            for k in (0, 1):
                self.draw_gutter(k)

    def _context_menu(self, i, event):
        t = self.texts[i]
        row = int(t.index(f"@{event.x},{event.y}").split(".")[0]) - 1
        nums = self.nums[i]
        line = None
        if 0 <= row < len(nums):
            line = nums[row]
            if line is None:  # 空行：取上面最近的真实行
                line = next((nums[r] for r in range(row, -1, -1) if nums[r] is not None), 1)
        src = self.sources[i]
        m = tk.Menu(self, tearoff=0)
        m.add_command(label="复制", command=lambda: t.event_generate("<<Copy>>"),
                      state="normal" if t.tag_ranges("sel") else "disabled")
        m.add_separator()
        can_open = bool(src and src.path and line)
        m.add_command(label=f"在编辑器中打开（第 {line} 行）" if line else "在编辑器中打开",
                      state="normal" if can_open else "disabled",
                      command=lambda: self.app.open_path(src.path, line=line))
        self.theme.style_menu(m)
        m.tk_popup(event.x_root, event.y_root)
        return "break"

    # ---- 其他 -----------------------------------------------------------
    def swap(self):
        self.sources.reverse()
        for vars_ in (self.path_vars, self.info_vars):
            a, b = vars_[0].get(), vars_[1].get()
            vars_[0].set(b)
            vars_[1].set(a)
        if all(v.get().strip() for v in self.path_vars):
            self.compare()

    def export(self):
        if self.contents is None:
            self.bell()
            return
        # git apply 不接受 C:\ 开头的路径，两行也必须指向同一个文件：都用左侧的文件名，实际来源写在 Tab 之后（补丁工具会忽略）
        left, right = self.sources
        name = os.path.basename(left.path) if left.path else left.label
        # 补丁的内容必须与左侧文件的字节一致，因此沿用它的换行符和 BOM
        eol = "\r\n" if (left.loaded[1] or right.loaded[1]) == "\r\n" else "\n"
        bom = "\ufeff" if left.loaded[0] == "utf-8-sig" else ""
        a, b = (bom + text for text in self.contents)
        out = unified_diff(a, b, f"a/{name}\t{left.label}", f"b/{name}\t{right.label}", eol=eol)
        if not out:
            messagebox.showinfo("文件对比", "两侧的文字内容相同，没有可导出的差异。", parent=self)
            return
        path = filedialog.asksaveasfilename(parent=self, title="导出差异（unified diff 格式）",
                                            defaultextension=".diff",
                                            filetypes=[("Diff 文件", "*.diff *.patch"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            textio.write_file(path, out, "utf-8", "\n")
        except OSError as e:
            messagebox.showerror("文件对比", f"导出失败:\n{e}", parent=self)
            return
        self.summary.set(f"{self._base_summary} · 已导出到 {path}")

    def _on_drop(self, files, point):
        files = [f for f in files if os.path.isfile(f)]
        if not files:
            return
        if len(files) >= 2:
            self.set_side(0, Source(path=files[0]))
            self.set_side(1, Source(path=files[1]))
        else:
            side = 0 if point[0] < self.winfo_width() / 2 else 1
            self.set_side(side, Source(path=files[0]))
        self.lift()
        if all(v.get().strip() for v in self.path_vars):
            self.compare()

    def close(self):
        if self in self.app.diff_windows:
            self.app.diff_windows.remove(self)
        for job in self._jobs.values():
            self.after_cancel(job)
        self._jobs.clear()
        self.destroy()
        self.theme.prune()
