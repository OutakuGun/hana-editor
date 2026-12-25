# -*- coding: utf-8 -*-
"""main.py：编辑操作、撤销、转换、设置文件。"""
import json
import os
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from support import AppCase, main, textio
import common


class Editing(AppCase):
    def test_enter_indents_and_undoes_separately(self):
        self.set_text("  　\tab", "1.end")
        self.tab._on_return(None)
        self.type("cd")
        self.assertEqual(self.content, "  　\tab\n  　\tcd")
        self.assertEqual(self.undo_count("  　\tab"), 2)

    def test_enter_replaces_selection_in_one_undo(self):
        self.set_text("abcdef", sel=("1.2", "1.4"))
        self.tab._on_return(None)
        self.assertEqual((self.content, self.undo_count("abcdef")), ("ab\nef", 1))

    def test_overwrite_mode(self):
        self.set_text("abc\nZ")
        self.app.toggle_overwrite()
        self.type("日xyz")
        self.assertEqual(self.content, "日xyz\nZ")  # 不会吃掉换行
        self.assertEqual(self.undo_count("abc\nZ"), 1)

    def test_overwrite_cursor_in_every_tab(self):
        self.app.toggle_overwrite()
        self.app.new_tab()
        self.assertEqual([bool(t.text.cget("blockcursor")) for t in self.app.tabs()], [True, True])
        self.app.toggle_overwrite()
        self.assertEqual([bool(t.text.cget("blockcursor")) for t in self.app.tabs()], [False, False])

    def test_overwrite_ignores_delete_key_and_shortcuts(self):
        self.app.toggle_overwrite()
        self.set_text("abc")
        for char, state in (("\x7f", 0), ("", 0), ("\x08", 0), ("a", 0x4)):
            self.assertIsNone(self.tab._on_key(SimpleNamespace(char=char, state=state)))
        self.assertEqual(self.content, "abc")

    def test_insert_key(self):
        for state, handled in ((0, True), (1, False), (4, False)):   # Shift+Insert 粘贴、Ctrl+Insert 复制
            before = self.app.overwrite
            result = self.tab._on_insert_key(SimpleNamespace(state=state))
            self.assertEqual((result == "break", self.app.overwrite != before), (handled, handled))

    def test_undo_redo(self):
        self.set_text("one")
        self.app.insert_text("X")
        self.app.insert_text("Y")
        self.tab.undo()
        self.assertEqual(self.content, "Xone")
        self.tab.undo()
        self.assertEqual((self.content, self.tab.modified()), ("one", False))
        self.tab.undo()  # 没有可撤销的内容
        self.tab.redo()
        self.tab.redo()
        self.assertEqual(self.content, "XYone")

    def test_insert_over_selection(self):
        self.set_text("abcdef", sel=("1.1", "1.3"))
        self.app.insert_text("ZZ")
        self.assertEqual((self.content, self.undo_count("abcdef")), ("aZZdef", 1))

    def test_goto_line(self):
        self.set_text("a\nb\nc")
        for value, line in (("2", "2"), ("99", "3"), ("0", "1"), ("-5", "1"), (" 3 ", "3"), ("abc", "3")):
            self.app.goto_line()
            self.app.gotobar.var.set(value)
            self.app.gotobar._go()
            self.assertEqual(self.text.index("insert"), line + ".0")

    def test_convert_selection(self):
        for fn, before, after in ((str.upper, "aé ａ", "AÉ Ａ"), (str.lower, "AÉ", "aé"),
                                  (main.to_hankaku, "ＡＢ１！　漢", "AB1! 漢"),
                                  (main.to_zenkaku, "AB1! 漢~", "ＡＢ１！　漢～")):
            self.set_text("[" + before + "]", sel=("1.1", "1.end -1c"))
            self.app.transform(fn)
            self.assertEqual((self.content, self.selected()), ("[" + after + "]", after))
            self.assertEqual(self.undo_count("[" + before + "]"), 1)

    def test_convert_needs_selection(self):
        self.set_text("abc")
        self.app.transform(str.upper)
        self.app.tabs_to_spaces()
        self.assertEqual(self.content, "abc")

    def test_width_conversion_round_trip(self):
        s = "".join(map(chr, range(0x20, 0x7F)))
        self.assertEqual(main.to_hankaku(main.to_zenkaku(s)), s)

    def test_tabs_to_spaces(self):
        self.app.settings["tab_width"] = 4
        self.set_text("a\tb\n日\tc\n\t\td", sel=("1.0", "end-1c"))
        self.app.tabs_to_spaces()
        self.assertEqual(self.content, "a   b\n日  c\n        d")
        self.set_text("ab\tc", sel=("1.2", "1.end"))   # 从行的中间开始选择
        self.app.tabs_to_spaces()
        self.assertEqual(self.content, "ab  c")

    def test_trim_trailing(self):
        s = "a \t\n　\nb\n  c　 \n" + " " * 50000 + "x"
        self.set_text(s)
        start = time.monotonic()
        self.app.trim_trailing()
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(self.content, "a\n\nb\n  c\n" + " " * 50000 + "x")
        self.assertEqual(self.undo_count(s), 1)

    def test_status_bar(self):
        self.set_text("a😀\nb", sel=("1.0", "2.1"))
        self.app.update_status()
        self.assertIn("2 行", self.app.status_sel.cget("text"))
        self.assertEqual(self.app.status_code.cget("text"), "EOF")


class SettingsFile(AppCase):
    def make_app(self):
        return main.App(self.root)

    def test_missing_file(self):
        self.assertFalse(os.path.exists(self.settings_path))
        self.assertEqual(self.app.settings, main.DEFAULT_SETTINGS)

    def test_corrupt_values(self):
        for data in (b"", b"{", b"[]", b"null", b"\xff\xfe\x00", b"[" * 100000,
                     json.dumps({k: [1] for k in main.DEFAULT_SETTINGS}).encode(),
                     json.dumps({k: "bad" for k in main.DEFAULT_SETTINGS if k != "font_family"}).encode(),
                     json.dumps({k: -5 for k in main.DEFAULT_SETTINGS}).encode()):
            with self.subTest(data=data[:30]):
                self.write("settings.json", data)
                self.assertEqual(main.load_settings(), main.DEFAULT_SETTINGS)

    def test_good_values_survive_bad_neighbours(self):
        self.write("settings.json", json.dumps({
            "theme": "light", "tab_width": 8, "font_size": "x", "unknown": 1, "recent": ["a", 5],
            "geometry": "900x600+-1200+10", "default_eol": "\n"}).encode())
        s = main.load_settings()
        self.assertEqual((s["theme"], s["tab_width"], s["font_size"], s["recent"], s["geometry"], s["default_eol"]),
                         ("light", 8, 11, ["a"], "900x600+-1200+10", "\n"))
        self.assertNotIn("unknown", s)

    def test_failed_save_keeps_settings(self):
        self.app.set_tab_width(8)
        with mock.patch.object(textio.os, "fsync", side_effect=OSError(28, "full")):
            self.app.set_tab_width(2)
        self.assertEqual(main.load_settings()["tab_width"], 8)

    def test_window_outside_all_screens(self):
        w = self.root.winfo_vrootx() + self.root.winfo_vrootwidth()
        self.assertEqual(main.visible_geometry(self.root, f"900x600+{w + 500}+50"), "900x600")
        self.assertEqual(main.visible_geometry(self.root, "900x600+50+50"), "900x600+50+50")

    def test_packaged_app_uses_appdata(self):
        with mock.patch.object(main.sys, "frozen", True, create=True), \
                mock.patch.dict(os.environ, APPDATA=self.dir):
            self.assertEqual(main._settings_path(), os.path.join(self.dir, "HanaEditor", "settings.json"))


class CorruptAtStartup(AppCase):
    settings = b'{"geometry": "garbage", "font_size": "abc", "tab_width": null, "default_encoding": [1], "recent": 5}'

    def test_starts(self):
        self.assertEqual(self.app.font.cget("size"), 11)


class ExpandTabs(unittest.TestCase):
    def test_columns(self):
        self.assertEqual(common.expand_tabs("\ta\t", 8), " " * 8 + "a" + " " * 7)
        self.assertEqual(common.expand_tabs("\tx\n\ty", 4, prefix="日a"), " x\n    y")


if __name__ == "__main__":
    unittest.main()
