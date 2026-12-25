# -*- coding: utf-8 -*-
"""main.py：标签、打开、保存、编码、外部修改。"""
import json
import os
import stat
import time
import tkinter as tk
import unittest
from unittest import mock

from support import AppCase, main, textio


class Tabs(AppCase):
    def test_new_select_cycle_close(self):
        first = self.tab
        second, third = self.app.new_tab(), self.app.new_tab()
        self.assertEqual(self.app.tabs(), [first, second, third])
        self.app.cycle_tab(1)
        self.assertIs(self.tab, first)
        self.app.cycle_tab(-1)
        self.assertIs(self.tab, third)
        self.app.close_tab(third)
        self.assertIs(self.tab, second)
        self.app.close_tab(third)  # 重复关闭同一个标签没有影响
        self.app.close_tab(first)
        self.app.close_tab(second)
        self.assertEqual(len(self.app.tabs()), 1)  # 总会留下一个空标签
        self.pump(0.2)

    def test_closed_tab_is_released(self):
        """关闭的标签不应一直留在主题管理的登记里。"""
        n = len(self.app.theme._painted), len(self.app.theme._hooks)
        for _ in range(5):
            self.app.close_tab(self.app.new_tab())
        self.assertEqual((len(self.app.theme._painted), len(self.app.theme._hooks)), n)
        self.app.toggle_theme()

    def test_open_reuses_blank_tab_and_existing_tab(self):
        a, b = self.write("a.txt", b"A\r\n"), self.write("b.txt", b"B")
        blank = self.tab
        self.assertIs(self.app.open_path(a), blank)
        tb = self.app.open_path(b, line=1)
        self.assertEqual(len(self.app.tabs()), 2)
        self.assertIs(self.app.open_path(a.upper() if os.name == "nt" else a), blank)
        self.assertEqual(len(self.app.tabs()), 2)
        self.assertEqual(self.app.settings["recent"][:2], [tb.path, blank.path])

    def test_close_unsaved(self):
        p = self.write("a.txt", b"one")
        for answer, closed, disk in ((None, False, b"one"), (True, True, b"one!"), (False, True, b"one!")):
            tab = self.app.open_path(p)
            if not tab.modified():
                tab.text.insert("end-1c", "!")
            self.answers.append(answer)
            self.app.close_tab(tab)
            self.assertEqual((tab not in self.app.tabs(), self.read("a.txt")), (closed, disk))

    def test_close_others_asks_once(self):
        keep, other = self.tab, self.app.new_tab()
        other.text.insert("1.0", "x")
        self.answers.append(False)
        self.app.close_others(keep)
        self.assertEqual((self.app.tabs(), len(self.dialogs)), ([keep], 1))

    def test_close_others_stops_on_cancel(self):
        keep, other = self.tab, self.app.new_tab()
        other.text.insert("1.0", "x")
        self.answers.append(None)
        self.app.close_others(keep)
        self.assertEqual(self.app.tabs(), [keep, other])

    def test_exit(self):
        self.text.insert("1.0", "x")
        self.answers.append(None)
        self.app.exit()
        self.assertTrue(self.root.winfo_exists())
        self.answers.append(False)
        self.app.exit()
        with self.assertRaises(tk.TclError):
            self.root.winfo_exists()
        self.assertEqual(json.loads(self.read("settings.json"))["font_size"], 11)

    def test_exit_leaves_no_timers(self):
        """销毁窗口后残留的定时器会报 invalid command name。"""
        self.app.open_path(self.write("a.txt", b"x"))
        main.DiffWindow(self.app)
        self.app.gotobar.open()
        self.app._schedule_external_check()
        tk_ = self.root.tk
        self.assertTrue(tk_.splitlist(tk_.call("after", "info")))
        self.app.exit()
        self.assertEqual(tk_.splitlist(tk_.call("after", "info")), ())


class Files(AppCase):
    def test_open_edit_save_keeps_format(self):
        for key in ("cp932", "euc_jp", "iso2022_jp", "utf-8-sig", "utf-16-le", "utf-16-be-nobom"):
            for eol in ("\r\n", "\n", "\r"):
                with self.subTest(key=key, eol=eol):
                    s = "日本語のテキストです\nエラー：在庫\n"
                    tab = self.app.open_path(self.write("a.txt", textio.encode(s, key, eol)))
                    self.assertEqual((tab.encoding, tab.eol, self.content, tab.modified()), (key, eol, s, False))
                    tab.text.insert("1.0", "追加")
                    self.assertTrue(self.app.save() and not tab.modified())
                    self.assertEqual(self.read("a.txt"), textio.encode("追加" + s, key, eol))
                    self.app.close_tab(tab)

    def test_special_content_survives_tk(self):
        s = "NUL\0 esc\x1b bell\x07 emoji 😀 𠮷 e\u0301 \u202e rtl\t{braces} $var [cmd] \\ \"q\"\n\n　\n"
        for tail in (s, s + "no newline"):
            tab = self.app.open_path(self.write("a.txt", tail.encode()), encoding="utf-8")
            self.assertTrue(self.app.save())
            self.assertEqual(self.read("a.txt"), tail.encode())
            self.app.close_tab(tab)

    def test_save_as(self):
        self.set_text("内容")
        self.answers.append("")
        self.assertFalse(self.app.save())
        self.answers.append(self.path("新 文件.txt"))
        self.assertTrue(self.app.save())
        self.assertEqual((self.read("新 文件.txt"), self.tab.name()), ("内容".encode(), "新 文件.txt"))
        self.answers.append(self.path("b.txt"))
        self.app.save_as()
        self.assertEqual(self.tab.path, self.path("b.txt"))

    def test_save_all(self):
        tabs = [self.app.open_path(self.write(n, b"x")) for n in ("a", "b", "c")]
        for t in tabs[:2]:
            t.text.insert("1.0", "1")
        self.app.save_all()
        self.assertEqual([self.read(n) for n in "abc"], [b"1x", b"1x", b"x"])

    def test_unencodable(self):
        tab = self.app.open_path(self.write("a.txt", "日本語のテスト".encode("cp932")))
        tab.text.insert("end-1c", "😀")
        self.answers.append(False)
        self.assertFalse(self.app.save())
        self.assertEqual((self.read("a.txt"), tab.encoding), ("日本語のテスト".encode("cp932"), "cp932"))
        self.answers.append(True)
        self.assertTrue(self.app.save())
        self.assertEqual((self.read("a.txt"), tab.encoding), ("日本語のテスト😀".encode(), "utf-8"))

    def test_half_emoji(self):
        """不完整的字符（表情符号的一半）用任何编码都无法保存，不能一直重复询问。"""
        for enc in ("utf-8", "cp932", "utf-16-le"):
            with self.subTest(enc=enc):
                tab = self.app.open_path(self.write("a.txt", textio.encode("第一行\nab", enc, "\n")), encoding=enc)
                before = self.read("a.txt")
                self.root.tk.call(str(tab.text), "insert", "2.1", "\ud83d")
                self.answers.append(False)
                self.assertFalse(self.app.save())
                self.assertIn("第 2 行", self.dialogs[-1][1])
                self.assertEqual((self.read("a.txt"), tab.modified()), (before, True))
                self.answers += [True] if enc != "cp932" else [True, True]   # Shift_JIS 没有 �，还要改用 UTF-8
                self.assertTrue(self.app.save())
                self.assertEqual(textio.read_file(tab.path)[0], "第一行\na\ufffdb")
                self.assertEqual((self.content, tab.modified()), ("第一行\na\ufffdb", False))
                self.app.close_tab(tab)

    def test_failed_save_changes_nothing(self):
        p = self.write("a.txt", "日本語のテスト".encode("cp932"))
        tab = self.app.open_path(p)
        tab.text.insert("end-1c", "😀")
        os.chmod(p, stat.S_IREAD)
        self.addCleanup(os.chmod, p, stat.S_IWRITE)
        self.answers.append(True)
        self.assertFalse(self.app.save())
        self.assertEqual((self.dialogs[-1][0], tab.modified(), tab.encoding), ("showerror", True, "cp932"))
        self.assertEqual(self.read("a.txt"), "日本語のテスト".encode("cp932"))

    def test_undecodable_bytes_need_confirmation(self):
        data = "正常なテキストです。".encode() * 5 + b"\xff\xfe" + b"end"
        tab = self.app.open_path(self.write("a.txt", data))
        self.assertTrue(tab.lossy)
        self.answers.append(False)
        self.assertFalse(self.app.save())
        self.assertEqual(self.read("a.txt"), data)
        self.answers.append(True)
        self.assertTrue(self.app.save())
        self.assertTrue(self.app.save())   # 已经替换过，不再询问
        self.assertIn("\ufffd".encode(), self.read("a.txt"))

    def test_undecodable_save_as_keeps_original(self):
        data = "正常なテキストです。".encode() * 5 + b"\xff"
        self.app.open_path(self.write("a.txt", data))
        self.answers.append(self.path("copy.txt"))
        self.assertTrue(self.app.save_as())
        self.assertEqual(self.read("a.txt"), data)

    def test_binary_prompt(self):
        p = self.write("a.bin", b"MZ\0\0\0\1" * 50)
        self.answers.append(False)
        self.assertIsNone(self.app.open_path(p))
        self.answers.append(True)
        self.assertIsNotNone(self.app.open_path(p))

    def test_missing_and_directory(self):
        self.assertIsNone(self.app.open_path(self.path("none.txt")))
        self.assertIsNone(self.app.open_path(self.dir))
        self.assertEqual([d[0] for d in self.dialogs], ["showerror"] * 2)

    def test_mixed_eol_is_announced(self):
        self.app.open_path(self.write("a.txt", b"a\r\nb\nc\r\n"))
        self.assertIn("CRLF", self.app.status_msg.cget("text"))

    def test_reopen_with_encoding(self):
        data = "株式会社".encode("euc_jp")   # 太短，自动识别会当作中文
        tab = self.app.open_path(self.write("a.txt", data))
        self.app.reopen_with("euc_jp")
        self.assertEqual((self.content, tab.encoding), ("株式会社", "euc_jp"))
        self.assertTrue(self.app.save())
        self.assertEqual(self.read("a.txt"), data)
        # 外部修改后重新加载，以及文件对比，都继续使用指定的编码
        self.write("a.txt", "有限会社".encode("euc_jp"))
        os.utime(tab.path, (1, 1))
        self.answers.append(True)
        self.app.check_external()
        self.assertEqual(self.content, "有限会社")
        self.assertEqual(tab.as_source().load()[0], "有限会社")

    def test_reopen_asks_when_modified(self):
        tab = self.app.open_path(self.write("a.txt", b"abc"))
        tab.text.insert("1.0", "x")
        self.answers.append(False)
        self.app.reopen_with("cp932")
        self.assertEqual(self.content, "xabc")
        self.answers.append(True)
        self.app.reopen_with("cp932")
        self.assertEqual((self.content, tab.modified()), ("abc", False))

    def test_external_change(self):
        tab = self.app.open_path(self.write("a.txt", b"one"))
        self.write("a.txt", b"two")
        os.utime(tab.path, (1, 1))
        self.answers.append(False)
        self.app.check_external()
        self.app.check_external()  # 同一次修改只问一次
        self.assertEqual((self.content, tab.modified()), ("one", True))  # 与磁盘不同，关闭时要提示
        self.write("a.txt", b"three")
        os.utime(tab.path, (2, 2))
        self.answers.append(True)
        self.app.check_external()
        self.assertEqual((self.content, tab.modified()), ("three", False))

    def test_failed_reload_is_asked_again(self):
        """重新加载失败时，编辑器里仍是旧内容，之后保存不能悄悄覆盖别人的修改。"""
        tab = self.app.open_path(self.write("a.txt", b"one"))
        self.write("a.txt", b"other")
        os.utime(tab.path, (1, 1))
        self.answers.append(True)
        with mock.patch.object(textio, "read_file", side_effect=PermissionError(13, "locked")):
            self.app.check_external()
        self.assertEqual(self.dialogs[-1][0], "showerror")
        tab.text.insert("end-1c", "!")
        self.answers.append(False)
        self.assertFalse(self.app.save())
        self.assertEqual(self.read("a.txt"), b"other")
        self.answers.append(True)
        self.app.check_external()
        self.assertEqual((self.content, tab.modified()), ("other", False))

    def test_save_over_external_change(self):
        """切回窗口后立刻按 Ctrl+S，也不能悄悄覆盖别人的修改。"""
        tab = self.app.open_path(self.write("a.txt", b"one"))
        tab.text.insert("end-1c", "!")
        self.write("a.txt", b"other")
        os.utime(tab.path, (1, 1))
        self.answers.append(False)
        self.assertFalse(self.app.save())
        self.assertEqual(self.read("a.txt"), b"other")
        self.answers.append(True)
        self.assertTrue(self.app.save())
        self.assertEqual(self.read("a.txt"), b"one!")

    def test_reload_keeps_cursor_on_whole_characters(self):
        tab = self.app.open_path(self.write("a.txt", b"abcd"))
        for cursor in ("1.1", "1.3"):
            tab.text.mark_set("insert", cursor)
            self.write("a.txt", "😀😀b".encode())
            tab.mtime = 1
            self.answers.append(True)
            self.app.check_external()
            self.type("Z")
            self.assertEqual(self.content.replace("Z", ""), "😀😀b")
            tab.text.edit_undo()

    def test_change_while_opening(self):
        """读取之后、对话框还开着的时候文件被改动：保存时要能发现。"""
        p = self.write("a.bin", b"old\0")

        def ask(*args, **kw):
            self.write("a.bin", b"new content\0")
            os.utime(p, (5, 5))
            return True
        with mock.patch.object(main.messagebox, "askyesno", ask):
            tab = self.app.open_path(p)
        self.assertEqual(self.content, "old\0")
        self.answers.append(False)
        self.assertFalse(self.app.save(tab))
        self.assertIn("已被其他程序修改", self.dialogs[-1][1])
        self.assertEqual(self.read("a.bin"), b"new content\0")

    def test_deleted_file(self):
        tab = self.app.open_path(self.write("a.txt", b"one"))
        os.remove(tab.path)
        self.app.check_external()
        self.assertTrue(tab.modified())
        self.assertTrue(self.app.save())
        self.assertEqual(self.read("a.txt"), b"one")

    def test_change_encoding_and_eol(self):
        tab = self.app.open_path(self.write("a.txt", "日本語\n".encode()))
        self.app.set_encoding("cp932")
        self.app.set_eol("\r\n")
        self.assertTrue(tab.modified() and self.app.save())
        self.assertEqual(self.read("a.txt"), "日本語\r\n".encode("cp932"))

    def test_ten_megabytes_and_long_line(self):
        data = ("long " * 400000 + "\r\n" + "日本語のテキスト line\r\n" * 280000).encode("cp932")
        self.assertGreater(len(data), 8 * 10 ** 6)
        start = time.monotonic()
        self.app.open_path(self.write("big.txt", data))
        self.assertTrue(self.app.save())
        self.assertLess(time.monotonic() - start, 20)
        self.assertEqual(self.read("big.txt"), data)

    def test_long_line_scrolled_right(self):
        """横向滚动到很长一行的末尾后，每次重绘不能花很多秒。"""
        self.app.open_path(self.write("a.json", b'{"key": "value"}, ' * 3000))
        start = time.monotonic()
        self.pump()
        self.text.see("end-1c")
        for ch in "xyz":
            self.text.insert("end-1c", ch)
            self.pump(0.15)
        self.assertLess(time.monotonic() - start, 5)
        self.assertGreater(self.text.xview()[0], 0.9)


if __name__ == "__main__":
    unittest.main()
