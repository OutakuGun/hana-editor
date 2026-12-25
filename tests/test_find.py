# -*- coding: utf-8 -*-
"""main.py：查找与替换。"""
import re
import time
import unittest
from unittest import mock

from support import AppCase, main
from relimit import RegexTimeout, run_limited


class FindReplace(AppCase):
    def find_all(self, pattern, backwards=False, limit=20, **opts):
        self.find_bar(pattern, replace=False, **opts)
        self.text.mark_set("insert", "end-1c" if backwards else "1.0")
        self.text.tag_remove("sel", "1.0", "end")
        out = []
        for _ in range(limit):
            self.app.find_next(backwards)
            pos = self.text.index("insert") if self.selected() is None else self.text.index("sel.first")
            if pos in out:
                break
            out.append(pos)
        return out

    def test_find_options(self):
        self.set_text("foo Foo food foo")
        self.assertEqual(self.find_all("foo"), ["1.0", "1.4", "1.8", "1.13"])
        self.assertEqual(self.find_all("foo", case=True), ["1.0", "1.8", "1.13"])
        self.assertEqual(self.find_all("foo", case=True, word=True), ["1.0", "1.13"])
        self.assertEqual(self.find_all("fo+d", regex=True), ["1.8"])
        self.assertEqual(self.find_all("foo", backwards=True), ["1.13", "1.8", "1.4", "1.0"])

    def test_literal_special_characters(self):
        self.set_text("a.b*c [x] \\n $1 (a+)+")
        for s in ("a.b*c", "[x]", "\\n", "$1", "(a+)+"):
            self.find_all(s)
            self.assertEqual(self.selected(), s)

    def test_live_count(self):
        self.set_text("ab ab\nab")
        bar = self.find_bar("ab")
        self.assertEqual((bar.count.cget("text"), len(self.text.tag_ranges("found")) // 2), ("1 / 3", 3))
        self.app.find_next()
        self.assertEqual(bar.count.cget("text"), "2 / 3")
        self.assertEqual(self.find_bar("zz").count.cget("text"), "无结果")
        self.assertEqual(self.find_bar("^", regex=True).count.cget("text"), "匹配空位置")

    def test_zero_width(self):
        self.set_text("ab\n\ncd")
        self.assertEqual(self.find_all("^", regex=True)[:3], ["2.0", "3.0", "1.0"])
        self.assertEqual(self.find_all("$", regex=True), ["1.2", "2.0", "3.2"])
        self.find_bar("^", "> ", regex=True)
        self.app.replace_all()
        self.assertEqual((self.content, self.undo_count("ab\n\ncd")), ("> ab\n> \n> cd", 1))

    def test_backwards_word_boundary(self):
        """光标在 foo|bar 中间时，不能把前半截 foo 当成完整的单词。"""
        self.set_text("foobar foo")
        rx = main.build_regex("foo", word=True)
        self.text.mark_set("insert", "1.3")
        self.assertEqual(self.tab.find(rx, backwards=True), (True, 7))

    def test_invalid_regex(self):
        self.set_text("abc")
        for p in ("(", "[", "*a", "(?P<x", "a{2,1}"):
            bar = self.find_bar(p, "x", regex=True)
            self.assertEqual(bar.count.cget("text"), "正则有误")
            self.app.find_next()
            self.app.replace_one()
            self.app.replace_all()
        self.assertEqual(self.content, "abc")

    def test_groups(self):
        self.set_text("a=1\nbb=22")
        self.find_bar(r"(\w+)=(\d+)", r"\2:\1\t|\g<2>", regex=True)
        self.app.replace_all()
        self.assertEqual(self.content, "1:a\t|1\n22:bb\t|22")
        self.set_text("ab")
        self.find_bar("(a)|(b)", r"[\1\2]", regex=True)
        self.app.replace_all()
        self.assertEqual(self.content, "[a][b]")

    def test_bad_replacement(self):
        self.set_text("aaa")
        for repl in ("\\9", "\\", "\\g<x>"):
            self.find_bar("a", repl, regex=True)
            self.app.replace_one()
            self.app.replace_all()
            self.assertEqual(self.content, "aaa")
            self.assertIn("替换文字有误", self.app.status_msg.cget("text"))
        self.find_bar("a", "\\9$1")   # 非正则时原样替换
        self.app.replace_all()
        self.assertEqual(self.content, "\\9$1" * 3)

    def test_replace_one_by_one(self):
        self.set_text("foo bar foo")
        self.find_bar("foo", "foofoo")
        self.app.replace_one()
        self.assertEqual((self.content, self.text.index("sel.first")), ("foofoo bar foo", "1.11"))
        self.app.replace_one()
        self.assertEqual(self.content, "foofoo bar foofoo")
        self.assertEqual(self.undo_count("foo bar foo"), 2)

    def test_replace_with_context(self):
        for pattern, before, after in ((r"(?<=a)b", "b ab", "b aX"), (r"b(?=c)", "b bc", "b Xc"),
                                       (r"b$", "b b\nx", "b X\nx"), (r"\bb", "ab b", "ab X")):
            self.set_text(before)
            self.find_bar(pattern, "X", regex=True)
            self.app.replace_one()
            self.assertEqual(self.content, after)

    def test_replace_uses_latest_input(self):
        self.set_text("one two")
        self.find_bar("one", "1")
        self.app.findbar.find_var.set("two")   # 不等即时查找的延时，直接点「全部替换」
        self.app.replace_all()
        self.assertEqual(self.content, "one 1")

    def test_replace_all_in_selection(self):
        s = "a1\na2\na3\na4"
        self.set_text(s, sel=("2.0", "3.2"))
        self.find_bar("a", "XX", insel=True)
        self.app.replace_all()
        self.assertEqual((self.content, self.selected()), ("a1\nXX2\nXX3\na4", "XX2\nXX3"))
        self.app.findbar.find_var.set("X")     # 接着在同一范围内继续替换
        self.app.findbar.repl_var.set("Y")
        self.app.replace_all()
        self.assertEqual((self.content, self.undo_count(s)), ("a1\nYY2\nYY3\na4", 2))

    def test_replace_all_in_selection_uses_context(self):
        """选区边缘的匹配也要看选区之外的文字，与查找时的高亮、逐个替换的结果一致。"""
        for text, sel, pattern, repl, opts, expected in (
                ("concat cat cat", ("1.3", "1.10"), "cat", "X", {"word": True}, "concat X cat"),
                ("cats cat", ("1.0", "1.3"), "cat", "X", {"word": True}, "cats cat"),
                ("ab ab", ("1.1", "1.5"), "^b", "X", {"regex": True}, "ab ab"),
                ("ab ab", ("1.1", "1.5"), "(?<=a)b", "X", {"regex": True}, "aX aX"),
                ("a\nb\nc", ("1.0", "3.0"), "^", "> ", {"regex": True}, "> a\n> b\nc"),
                ("a \nb \n\n\nc", ("1.0", "3.0"), r"\s+$", "", {"regex": True}, "a\nb\n\nc"),
                ("😀x😀x x", ("1.0", "1.end -2c"), "x", "😀y", {}, "😀😀y😀😀y x")):
            with self.subTest(text=text, pattern=pattern):
                self.set_text(text)
                self.find_bar(pattern, repl, insel=True, **opts)
                self.select(*sel)
                self.app.replace_all()
                self.assertEqual(self.content, expected)

    def test_cursor_stays_on_whole_characters(self):
        """替换后恢复光标位置时，不能停在表情符号中间，否则输入文字会把它拆成两半，之后无法保存。"""
        for cursor in ("1.1", "1.2", "1.3"):
            self.set_text("abcd", cursor=cursor)
            self.find_bar("[a-d]", "😀", regex=True)
            self.text.tag_remove("sel", "1.0", "end")
            self.text.mark_set("insert", cursor)
            self.app.replace_all()
            self.type("Z")
            self.assertEqual(self.content.replace("Z", ""), "😀" * 4)

    def test_selection_turned_on_after_searching(self):
        """查找会移动选区；打开「选区」时，应使用用户最初选择的范围。"""
        self.set_text("a1\na2\na3\na4", sel=("2.0", "3.2"))
        bar = self.find_bar("a", "X")
        self.app.find_next()
        bar.insel_btn.set_on(True)
        bar._toggled()
        self.app.replace_all()
        self.assertEqual(self.content, "a1\nX2\nX3\na4")

    def test_new_selection_replaces_old(self):
        self.set_text("a1\na2\na3\na4", sel=("2.0", "3.2"))
        self.find_bar("a", "X", insel=True)
        self.select("4.0", "4.2")
        self.app.replace_all()
        self.assertEqual(self.content, "a1\na2\na3\nX4")

    def test_replace_one_in_selection(self):
        self.set_text("a1\na2\na3\na4", sel=("2.0", "3.2"))
        self.find_bar("a", "X", insel=True)
        for _ in range(5):
            self.app.replace_one()
        self.assertEqual(self.content, "a1\nX2\nX3\na4")

    def test_selection_required(self):
        self.set_text("aaa")
        self.find_bar("a", "X", insel=True)
        self.app.replace_all()
        self.app.replace_one()
        self.assertEqual(self.content, "aaa")
        self.assertIn("请先选中", self.app.status_msg.cget("text"))

    def test_catastrophic_pattern(self):
        s = "a" * 60 + "b"
        self.set_text(s)
        with mock.patch.object(main, "LIVE_SEARCH_SECONDS", 0.2), mock.patch.object(main, "SEARCH_SECONDS", 0.3):
            start = time.monotonic()
            bar = self.find_bar(r"(a+)+$", "x", regex=True)
            self.assertEqual(bar.count.cget("text"), "匹配超时")
            self.assertTrue(self.app.find_next() is None and self.selected() is None)
            with self.assertRaises(RegexTimeout):
                self.tab.find(main.build_regex(r"(a+)+$", True), seconds=0.2)
            self.app.replace_all()
            self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(self.content, s)
        bar.find_var.set("b")
        self.app.find_next()
        self.assertEqual(self.selected(), "b")

    def test_time_limit_helper(self):
        self.assertEqual(run_limited(lambda: 5, 1), 5)
        for _ in range(3):
            with self.assertRaises(RegexTimeout):
                run_limited(lambda: re.search(r"(a|aa)+$", "a" * 60 + "b"), 0.1)
        with self.assertRaises(ZeroDivisionError):
            run_limited(lambda: 1 / 0, 1)

    def test_emoji_positions(self):
        """Tk 8.6 把表情符号算作两个字符。"""
        self.set_text("😀😀abc 𠮷abc\n😀abc")
        self.assertEqual(len(self.find_all("abc")), 3)
        self.assertEqual(self.selected(), "abc")
        self.find_bar("😀", "é")
        self.app.replace_all()
        self.assertEqual(self.content, "ééabc 𠮷abc\néabc")
        self.set_text("a😀b", sel=("1.0", "end-1c"))
        self.app.transform(str.upper)
        self.assertEqual((self.content, self.selected()), ("A😀B", "A😀B"))
        self.find_bar("B", "😀😀")
        self.app.replace_one()
        self.app.insert_text("|")
        self.assertEqual(self.content, "A😀😀😀|")

    def test_huge_number_of_matches(self):
        for s in ("ab " * 200000, "ab \n" * 200000):
            self.set_text(s)
            start = time.monotonic()
            self.assertEqual(self.find_bar("a").count.cget("text"), "1 / 200000")
            self.app.find_next(backwards=True)
            self.pump(0.3)
            self.assertLess(time.monotonic() - start, 10)
            self.assertIn("found", self.text.tag_names("sel.first"))  # 跳到末尾后，那里也有高亮

    def test_history(self):
        for p in ("one", "two"):
            self.find_bar(p)
            self.app.find_next()
        bar = self.app.findbar
        bar.find_var.set("")
        bar._history(1)
        self.assertEqual(bar.find_var.get(), "two")
        bar._history(1)
        self.assertEqual(bar.find_var.get(), "one")


if __name__ == "__main__":
    unittest.main()
