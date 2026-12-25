# -*- coding: utf-8 -*-
"""diffview：对比算法、unified diff 导出、对比窗口。"""
import difflib
import os
import random
import re
import shutil
import subprocess
import time
import unittest
from unittest import mock

from support import AppCase, TempDirCase, textio
import diffview
from diffview import DiffWindow, Source, align_block, char_spans, diff_opcodes, unified_diff


def random_pair(rnd, size, symbols):
    a = [rnd.choice(symbols) for _ in range(rnd.randrange(size))]
    b = list(a)
    for _ in range(rnd.randrange(10)):
        if b and rnd.random() < 0.5:
            del b[rnd.randrange(len(b))]
        else:
            b.insert(rnd.randrange(len(b) + 1), rnd.choice(symbols))
    return a, b


class Algorithm(unittest.TestCase):
    def check(self, a, b):
        ops = diff_opcodes(a, b)
        i = j = 0
        previous = None
        for tag, i1, i2, j1, j2 in ops:
            self.assertEqual((i1, j1), (i, j))
            i, j = i2, j2
            self.assertEqual(tag, "equal" if tag == "equal" else
                             "replace" if i2 > i1 and j2 > j1 else "delete" if i2 > i1 else "insert")
            if tag == "equal":
                self.assertEqual(a[i1:i2], b[j1:j2])
                self.assertNotEqual(previous, "equal")
            previous = tag
        self.assertEqual((i, j), (len(a), len(b)))
        return ops

    def test_random(self):
        rnd = random.Random(1)
        for _ in range(500):
            self.check(*random_pair(rnd, 30, ["", "a", "b", "c", "dd"]))

    def test_every_strategy(self):
        """把上限调小，让小数据也走到 Myers、分段继续和 difflib 兜底的分支。"""
        rnd = random.Random(2)
        for depth, rounds in ((1, 1), (2, 3), (800, 25)):
            with mock.patch.object(diffview, "MYERS_MAX_D", depth), mock.patch.object(diffview, "MYERS_ROUNDS", rounds):
                for _ in range(300):
                    a, b = random_pair(rnd, 30, "abcde")
                    pairs = diffview._myers(a, b)
                    self.assertTrue(all(a[x] == b[y] for x, y in pairs))
                    self.assertTrue(all(p[0] < q[0] and p[1] < q[1] for p, q in zip(pairs, pairs[1:])))

    def test_edges(self):
        self.assertEqual(diff_opcodes([], []), [])
        self.assertEqual(diff_opcodes(["a"], []), [("delete", 0, 1, 0, 0)])
        self.assertEqual(diff_opcodes([], ["a"]), [("insert", 0, 0, 0, 1)])
        self.assertEqual(diff_opcodes(["a", "b"], ["a", "b"]), [("equal", 0, 2, 0, 2)])

    def test_large_files(self):
        rnd = random.Random(3)
        unique = [f"line {i} {rnd.random()}" for i in range(60000)]
        log = [f"INFO worker {i % 50} ok" for i in range(20000)]
        blank = ["" if i % 2 else x for i, x in enumerate(unique[:20000])]
        for name, a, share in (("unique", unique, 0.01), ("log", log, 0.05), ("blank", blank, 0.1),
                               ("rewritten", unique, 1.0)):
            with self.subTest(name):
                b = [x + "!" if rnd.random() < share else x for x in a]
                same = sum(x == y for x, y in zip(a, b))
                start = time.monotonic()
                ops = self.check(a, b)
                self.assertLess(time.monotonic() - start, 8)
                self.assertGreaterEqual(sum(o[2] - o[1] for o in ops if o[0] == "equal"), same * 0.98)

    def test_align_similar_lines(self):
        self.assertEqual(align_block(["name = 1", "x"], ["new line!", "name = 2", "zzzz"]),
                         [(None, 0), (0, 1), (1, 2)])
        self.assertEqual(align_block(["a", "b"], ["c"]), [(0, 0), (1, None)])

    def test_align_covers_every_line_once(self):
        rnd = random.Random(4)
        for _ in range(100):
            a = ["".join(rnd.choice("abc ") for _ in range(rnd.randrange(12))) for _ in range(rnd.randrange(1, 9))]
            b = ["".join(rnd.choice("abc ") for _ in range(rnd.randrange(12))) for _ in range(rnd.randrange(1, 9))]
            pairs = align_block(a, b)
            self.assertEqual([x for x, _ in pairs if x is not None], list(range(len(a))))
            self.assertEqual([y for _, y in pairs if y is not None], list(range(len(b))))

    def test_inline_spans(self):
        self.assertEqual(char_spans("value = 10;", "value = 25;"), ([(8, 10)], [(8, 10)]))
        self.assertEqual(char_spans("abc", "abXc"), ([], [(2, 3)]))
        self.assertIsNone(char_spans("abcdef", "uvwxyz"))
        rnd = random.Random(5)
        for _ in range(300):
            a, b = ("".join(x) for x in random_pair(rnd, 25, "abc"))
            spans = char_spans(a, b)
            if spans:
                rest = ["".join(ch for i, ch in enumerate(s) if not any(p <= i < q for p, q in sp))
                        for s, sp in zip((a, b), spans)]
                self.assertEqual(rest[0], rest[1])  # 去掉标记的部分后，两边应当相同

    def test_very_long_lines(self):
        rnd = random.Random(6)
        a = ["".join(rnd.choice("abcdef,") for _ in range(20000)) for _ in range(3)]
        b = [x[:9000] + "ZZ" + x[9000:] for x in a]
        start = time.monotonic()
        self.assertEqual(align_block(a, b), [(0, 0), (1, 1), (2, 2)])
        self.assertEqual(char_spans(a[0], b[0]), ([], [(9000, 9002)]))
        char_spans(a[0], a[1])
        self.assertLess(time.monotonic() - start, 5)


def apply_patch(text, patch):
    """严格按 unified diff 的定义应用补丁，行号或内容对不上就报错。"""
    source = re.findall(r"[^\n]*\n|[^\n]+$", text)
    out, pos = [], 0
    lines = patch.split("\n")
    assert lines[0].startswith("--- ") and lines[1].startswith("+++ ") and lines[-1] == ""
    k = 2
    while k < len(lines) - 1:
        m = re.fullmatch(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", lines[k])
        assert m, lines[k]
        k += 1
        start, n_old, new_start, n_new = (int(g) if g else 1 for g in m.groups())
        at = start - 1 if n_old else start
        out += source[pos:at]
        pos = at
        assert len(out) == (new_start - 1 if n_new else new_start)
        while n_old or n_new:
            kind, line = lines[k][:1], lines[k][1:] + "\n"
            k += 1
            if lines[k].startswith("\\"):
                line = line[:-1]
                k += 1
            if kind in " -":
                assert source[pos] == line, (source[pos], line)
                pos += 1
                n_old -= 1
            if kind in " +":
                out.append(line)
                n_new -= 1
    return "".join(out + source[pos:])


class UnifiedDiff(TempDirCase):
    CASES = [("", "a\n"), ("a\n", ""), ("a", "a\n"), ("a\n", "a"), ("a", "b"), ("a\nb", "a\nb\nc"), ("", "x"),
             ("\n", ""), ("-- x\n++ y\n", "-- z\n++ y\n"), ("日本\n語\n", "日本\n話\n"),
             ("".join(f"{i}\n" for i in range(60)), "".join(f"{i}\n" for i in range(60) if i not in (3, 11, 40)))]

    def test_applies(self):
        rnd = random.Random(7)
        cases = list(self.CASES)
        for _ in range(500):
            a, b = random_pair(rnd, 40, ["a", "b", "", "-x", "+y", "\\ z"])
            cases.append(("\n".join(a) + rnd.choice(["", "\n"]), "\n".join(b) + rnd.choice(["", "\n"])))
        for a, b in cases:
            out = unified_diff(a, b, "a", "b")
            if a == b:
                self.assertEqual(out, "")
            else:
                self.assertEqual(apply_patch(a, out), b, (a, b, out))

    def test_same_as_difflib(self):
        a, b = self.CASES[-1]
        expected = "".join(difflib.unified_diff(a.splitlines(True), b.splitlines(True), "l", "r"))
        self.assertEqual(unified_diff(a, b, "l", "r"), expected)

    @unittest.skipUnless(shutil.which("git"), "没有安装 git")
    def test_git_accepts(self):
        for a, b in self.CASES:
            if not a or not b:
                continue  # git 把空文件视为新建 / 删除，需要 /dev/null 作为文件名
            self.write("my file.txt", a.encode())
            self.write("p.diff", unified_diff(a, b, "a/my file.txt", "b/my file.txt").encode())
            r = subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "--unsafe-paths", "p.diff"], cwd=self.dir,
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               env={**os.environ, "GIT_CEILING_DIRECTORIES": os.path.dirname(self.dir)})
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            self.assertEqual(self.read("my file.txt").decode(), b)


class Window(AppCase):
    def open(self, a, b, **options):
        """a、b 为 bytes（写入文件）或 Source。"""
        sides = [x if isinstance(x, Source) else Source(path=self.write(n, x)) for n, x in (("a.txt", a), ("b.txt", b))]
        win = DiffWindow(self.app, *sides)
        for key, var in (("ignore_ws", win.ignore_ws), ("ignore_case", win.ignore_case)):
            var.set(options.get(key, False))
        self.pump(0.1)
        return win

    def rows(self, win):
        return list(zip(win.nums[0], win.nums[1], [win.blocks[b][2] if b >= 0 else "" for b in win.row_block]))

    def test_alignment(self):
        win = self.open(b"same\nold\nvalue = 1\nend\n", b"same\nvalue = 2\nend\nextra\n")
        self.assertEqual(self.rows(win), [(1, 1, ""), (2, None, "delete"), (3, 2, "replace"), (4, 3, ""),
                                          (None, 4, "insert")])
        left, right = (t.get("1.0", "end-1c").split("\n") for t in win.texts)
        self.assertEqual((left, right), (["same", "old", "value = 1", "end", ""],
                                         ["same", "", "value = 2", "end", "extra"]))
        self.assertEqual([str(i) for i in win.texts[1].tag_ranges("chgchar")], ["3.8", "3.9"])
        self.assertTrue(win.summary.get().startswith("共 3 处差异（修改 1，仅左侧 1，仅右侧 1）"))

    def test_ignore_options(self):
        a, b = b"a b\nFoo\n", b"a   b\t\nfoo\n"
        win = self.open(a, b)
        self.assertEqual(win.summary.get()[:5], "共 1 处")
        win.ws_btn.set_on(True)
        win._toggle_opts()
        self.assertEqual([k for *_, k in self.rows(win)], ["", "replace"])
        win.case_btn.set_on(True)
        win._toggle_opts()
        self.assertEqual((win.blocks, win.summary.get()), ([], "在忽略空白 / 大小写的条件下内容相同。"))

    def test_empty(self):
        win = self.open(b"", b"a\nb\n")
        self.assertEqual(self.rows(win), [(None, 1, "insert"), (None, 2, "insert")])
        win.swap()
        self.assertEqual(self.rows(win), [(1, None, "delete"), (2, None, "delete")])
        win = self.open(b"", b"")
        self.assertEqual((self.rows(win), win.summary.get()), ([], "两个文件内容相同。"))
        win.ws_btn.set_on(True)
        win._toggle_opts()

    def test_invisible_differences(self):
        for a, b, note in ((b"a\nb\n", b"a\nb", "仅左侧以换行结尾"), (b"a\r\nb\r\n", b"a\nb\n", "换行符不同 (CRLF / LF)"),
                           ("日本語です".encode(), "日本語です".encode("cp932"), "编码不同 (UTF-8 / Shift_JIS)")):
            win = self.open(a, b)
            self.assertEqual((win.blocks, note in win.summary.get(), "两个文件内容相同" in win.summary.get()),
                             ([], True, False), win.summary.get())
        win = self.open(b"x\nb\n", b"y\nb")
        self.assertIn("仅左侧以换行结尾", win.summary.get())

    def test_navigation(self):
        lines = [f"line {i}" for i in range(300)]
        changed = [x + "!" if i in (5, 150, 299) else x for i, x in enumerate(lines)]
        win = self.open("\n".join(lines).encode(), "\n".join(changed).encode())
        self.assertEqual((len(win.blocks), win.cur), (3, 0))
        for step, cur in ((win.next_diff, 1), (win.next_diff, 2), (win.next_diff, 2), (win.prev_diff, 1),
                          (win.prev_diff, 0), (win.prev_diff, 0)):
            step()
            self.pump()
            self.assertEqual(win.cur, cur)
            top, bottom = win._visible_rows()
            self.assertTrue(top <= win.blocks[cur][0] <= bottom)
        win.texts[0].yview_moveto(0.6)      # 手动滚动之后，从当前画面继续找
        self.pump()
        win.next_diff()
        self.pump()
        self.assertEqual(win.cur, 2)
        self.assertEqual(win.texts[0].index("@0,0").split(".")[0], win.texts[1].index("@0,0").split(".")[0])

    def test_no_differences_navigation(self):
        win = self.open(b"a\n", b"a\n")
        win.next_diff()
        win.prev_diff()
        self.assertIsNone(win.cur)

    def test_unsaved_buffer_and_closed_tab(self):
        tab = self.app.open_path(self.write("t.txt", b"disk\n"))
        tab.text.insert("1.0", "new\n")
        win = self.app.diff_with_saved()
        self.pump(0.1)
        self.assertEqual(self.rows(win), [(None, 1, "insert"), (1, 2, "")])
        self.answers.append(False)
        self.app.close_tab(tab)
        win.compare()  # 标签已关闭，改为读取磁盘
        self.assertEqual(win.blocks, [])
        win.close()

    def test_untitled_closed_tab(self):
        self.set_text("x")
        source = self.tab.as_source()
        self.app.close_tab()
        win = self.open(source, b"y")
        self.assertEqual(self.dialogs[-1][0], "showerror")
        self.assertEqual(win.blocks, [])

    def test_missing_file(self):
        win = self.open(Source(path=self.path("none.txt")), b"x")
        self.assertEqual(self.dialogs, [("showerror", self.dialogs[0][1])])
        win.path_vars[0].set('"' + self.write("c.txt", b"x") + '"')   # 粘贴带引号的路径
        win.compare()
        self.assertEqual(win.blocks, [])

    def test_export(self):
        win = self.open("a\n日本\n".encode("cp932"), "a\r\n中\r\n".encode())
        self.answers.append(self.path("out.diff"))
        win.ws_btn.set_on(True)
        win._toggle_opts()
        win.export()
        self.assertEqual(apply_patch("a\n日本\n", self.read("out.diff").decode()), "a\n中\n")

    @unittest.skipUnless(shutil.which("git"), "没有安装 git")
    def test_exported_file_works_with_git(self):
        """两侧文件名不同、路径含空格时，导出的文件也能直接交给 git apply。"""
        os.mkdir(self.path("my dir"))
        left, right = self.write(os.path.join("my dir", "旧 a.txt"), b"1\n2\n3\n"), self.write("b.txt", b"1\nX\n3\n4\n")
        win = self.open(Source(path=left), Source(path=right))
        self.answers.append(self.path("my dir/out.diff"))
        win.export()
        self.assertIn(left, self.read("my dir/out.diff").decode())
        r = subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "out.diff"], cwd=self.path("my dir"),
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env={**os.environ, "GIT_CEILING_DIRECTORIES": os.path.dirname(self.dir)})
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(self.read("my dir/旧 a.txt"), b"1\nX\n3\n4\n")

    @unittest.skipUnless(shutil.which("git"), "没有安装 git")
    def test_exported_file_works_with_git_for_every_format(self):
        """补丁针对左侧的文件：换行符是 CRLF、开头有 BOM 时也要能应用，且保持左侧的格式。"""
        cases = [("1\n2\n3\n", "1\nX\n3\n4\n"), ("1\n2", "0\n2"), ("1\n2\n", "1\n2"), ("1", "1\n2\n"), ("", "1\n2\n")]
        for enc, eol, other, autocrlf in (("utf-8", "\r\n", "\r\n", "false"), ("utf-8", "\r\n", "\n", "true"),
                                          ("utf-8-sig", "\r\n", "\r\n", "true"), ("utf-8-sig", "\n", "\r\n", "false")):
            for a, b in cases:
                if "\n" not in a and eol != other:
                    continue     # 左侧没有换行，采用右侧的换行符
                with self.subTest(enc=enc, eol=eol, other=other, a=a, b=b, autocrlf=autocrlf):
                    win = self.open(textio.encode(a, enc, eol), textio.encode(b, "utf-8", other))
                    self.answers.append(self.path("out.diff"))
                    win.export()
                    win.close()
                    r = subprocess.run(["git", "-c", f"core.autocrlf={autocrlf}", "apply", "out.diff"], cwd=self.dir,
                                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                                       env={**os.environ, "GIT_CEILING_DIRECTORIES": os.path.dirname(self.dir)})
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(self.read("a.txt"), textio.encode(b, enc, eol))

    def test_export_only_final_newline(self):
        win = self.open(b"a\nb\n", b"a\nb")
        self.answers.append(self.path("out.diff"))
        win.export()
        self.assertEqual(self.read("out.diff").decode().split("\n", 2)[2],
                         "@@ -1,2 +1,2 @@\n a\n-b\n+b\n\\ No newline at end of file\n")

    def test_export_nothing(self):
        win = self.open(b"a\n", b"a\n")
        win.export()
        self.assertEqual(self.dialogs[-1][0], "showinfo")
        self.assertEqual(sorted(os.listdir(self.dir)), ["a.txt", "b.txt"])

    def test_drop(self):
        win = DiffWindow(self.app)
        a, b = self.write("a.txt", b"1"), self.write("b.txt", b"2")
        win._on_drop([self.dir], (0, 0))
        win._on_drop([a], (0, 0))
        win._on_drop([b], (win.winfo_width(), 0))
        self.assertEqual([v.get() for v in win.path_vars], [a, b])
        self.assertEqual(len(win.blocks), 1)
        win._on_drop([b, a], (0, 0))
        self.assertEqual([v.get() for v in win.path_vars], [b, a])
        win.close()

    def test_close_before_start_and_theme(self):
        win = DiffWindow(self.app, Source(path=self.write("a", b"1")), Source(path=self.write("b", b"2")))
        win.close()
        self.pump(0.1)
        self.assertEqual(self.app.diff_windows, [])
        win = self.open(b"1", b"2")
        self.app.toggle_theme()
        self.pump()

    def test_emoji_inline(self):
        win = self.open("😀😀 value 1".encode(), "😀😀 value 2".encode())
        t = win.texts[0]
        self.assertEqual(t.get(*t.tag_ranges("chgchar")), "1")

    def test_large(self):
        a = "".join(f"line {i} 日本語 some text here\n" for i in range(20000))
        b = re.sub(r"(?m)^(line \d*7 .*)$", r"\1 changed", a)
        start = time.process_time()  # 只计 CPU 时间，不受其他程序占用内存的影响
        win = self.open(a.encode(), b.encode())
        self.assertEqual(len(win.blocks), 2000)
        win.next_diff()
        self.pump()
        self.assertLess(time.process_time() - start, 3)

    def test_scroll_keeps_rows_aligned(self):
        """两侧的行高不同时（字体回退），滚动后最上面仍是同一行；大文件滚动时不能逐行测量全文。"""
        lines = [f"line {i}" for i in range(20000)]
        win = self.open("\n".join(lines).encode(), "\n".join(lines + ["x"]).encode())
        win.texts[0].tag_configure("tall", font=(self.app.font.cget("family"), 24))
        for ln in range(1, 20000, 7):
            win.texts[0].tag_add("tall", f"{ln}.0", f"{ln}.0 lineend")
        self.pump()
        start = time.process_time()
        for side, moves in ((0, (0.3, 0.7, 0.05)), (1, (0.5, 0.9, 0.0))):
            win._set_driver(side)
            for fraction in moves:
                win.texts[side].yview_moveto(fraction)
                win.texts[side].yview_scroll(3, "units")
                self.pump()
                tops = [t.index("@0,0").split(".")[0] for t in win.texts]
                self.assertEqual(tops[0], tops[1], (side, fraction))
                self.assertEqual(len(win.map.find_withtag("view")), 1)
        self.assertLess(time.process_time() - start, 2)

    def test_long_line_scrolled(self):
        win = self.open(b'{"a": 1}, ' * 3000, b'{"a": 1}, ' * 2999 + b'{"a": 2}, ')
        start = time.monotonic()
        win._hscroll(0, "moveto", 1.0)
        self.pump(0.3)
        self.assertGreater(win.texts[1].xview()[0], 0.9)
        self.assertLess(time.monotonic() - start, 5)


if __name__ == "__main__":
    unittest.main()
