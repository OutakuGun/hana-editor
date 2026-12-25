# -*- coding: utf-8 -*-
"""textio：编码识别、原样读写、安全写盘。"""
import os
import random
import stat
import sys
import unittest
from unittest import mock

from support import TempDirCase, textio

JA = "設定ファイルの読み込みに失敗しました。\n在庫：１２個　エラー\nABC 123\n"
ZH = "这是一个简体中文的文本文件。\n用于测试编码识别功能，包括标点。\nABC 123\n"
TW = "這是一個繁體中文的文字檔案。\n用來測試編碼識別功能，包括標點。\nABC 123\n"
FR = "Le garçon a mangé à l'hôtel, où il était déjà allé.\nCrème brûlée naïve\n"
UNICODE = ("utf-8", "utf-8-sig", "utf-16-le", "utf-16-be", "utf-16-le-nobom", "utf-16-be-nobom")
CASES = [(JA, UNICODE + ("cp932", "euc_jp", "iso2022_jp")), (ZH, UNICODE + ("gb18030",)),
         (TW, UNICODE + ("big5",)), (FR, UNICODE + ("latin-1",)),
         ("emoji 😀 𠮷 e\u0301 中文 text\n", UNICODE + ("gb18030",))]


class RoundTrip(TempDirCase):
    def reopen(self, data, encoding=None):
        """打开后原样保存，返回 (文本, 编码, 换行符, 信息, 保存后的字节)。"""
        p = self.write("f.txt", data)
        text, key, eol, info = textio.read_file(p, encoding)
        textio.write_file(p, text, key, eol)
        return text, key, eol, info, self.read("f.txt")

    def test_detect_and_exact_round_trip(self):
        for text, keys in CASES:
            for key in keys:
                for eol in ("\r\n", "\n", "\r"):
                    for tail in (text, text.rstrip("\n")):
                        with self.subTest(key=key, eol=eol, text=tail[:8]):
                            data = textio.encode(tail, key, eol)
                            got, k, e, info, saved = self.reopen(data)
                            self.assertEqual((got, k, e), (tail, key, eol if "\n" in tail else "\r\n"))
                            self.assertFalse(info["errors"] or info["mixed_eol"] or info["binary"])
                            self.assertEqual(saved, data)

    def test_empty_and_very_short(self):
        for data, text, key in ((b"", "", "utf-8"), (b"a", "a", "utf-8"), (b"\n", "\n", "utf-8"),
                                (b"\xef\xbb\xbf", "", "utf-8-sig"), (b"\xff\xfe", "", "utf-16-le"),
                                (b"\xfe\xff", "", "utf-16-be"), (b"\xff\xfeB0", "\u3042", "utf-16-le"),
                                ("é".encode(), "é", "utf-8"), (b"\xe9", "é", "latin-1")):
            with self.subTest(data=data):
                got, k, _, info, saved = self.reopen(data)
                self.assertEqual((got, k, info["errors"], saved), (text, key, False, data))

    def test_no_eol_uses_default(self):
        p = self.write("f", b"abc")
        self.assertEqual(textio.read_file(p, default_eol="\n")[2], "\n")

    def test_second_bom_is_kept(self):
        data = b"\xef\xbb\xbf\xef\xbb\xbfx"
        self.assertEqual(self.reopen(data)[4], data)

    def test_mixed_eol_reported(self):
        for data, eol in ((b"a\r\nb\r\nc\nd", "\r\n"), (b"a\nb\nc\r\n", "\n"), (b"a\rb\rc\n", "\r")):
            text, _, e, info, _ = self.reopen(data)
            self.assertEqual((e, info["mixed_eol"], "\r" in text), (eol, True, False))

    def test_other_separators_untouched(self):
        s = "a\x0bb\x0cc\x85d\u2028e\u2029f\n"
        text, _, _, info, saved = self.reopen(s.encode())
        self.assertEqual((text, info["mixed_eol"], saved), (s, False, s.encode()))

    def test_japanese_after_long_ascii(self):
        """前 256 KB 全是英文的日志，后面的日文也要能识别。"""
        for key in ("cp932", "euc_jp"):
            data = b"0123456789 INFO ok\r\n" * 20000 + textio.encode(JA, key, "\r\n")
            text, k, _, info, saved = self.reopen(data)
            self.assertEqual((k, info["errors"], saved == data), (key, False, True))

    def test_gb18030_after_long_ascii(self):
        data = b"x" * 400000 + ZH.encode("gb18030")   # 没有换行的超长行
        self.assertEqual(textio.detect_encoding(data), "gb18030")

    def test_sample_cut_inside_character(self):
        for pad in range(4):
            data = b"a" * pad + ("日本語テキスト" * 40000).encode("cp932")
            self.assertEqual(textio.detect_encoding(data), "cp932")

    def test_ten_megabytes(self):
        for key in ("cp932", "utf-8", "iso2022_jp", "utf-16-le"):
            data = textio.encode((JA * 200 + "x" * 5000 + "\n") * 600, key, "\r\n")
            self.assertGreater(len(data), 10 ** 7)
            _, k, _, info, saved = self.reopen(data)
            self.assertEqual((k, info["errors"], saved == data), (key, False, True))

    def test_utf16_without_bom_short_japanese(self):
        for key in ("utf-16-le-nobom", "utf-16-be-nobom"):
            data = textio.encode("これは日本語です\nテスト\n", key, "\r\n")
            _, k, _, info, saved = self.reopen(data)
            self.assertEqual((k, info["binary"], saved), (key, False, data))

    def test_explicit_encoding_follows_real_bom(self):
        """指定「UTF-16 LE」重新打开没有 BOM 的文件时，保存不应多出 BOM；反之也不应丢失。"""
        for data, asked, got in ((b"a\0b\0", "utf-16-le", "utf-16-le-nobom"), (b"\xff\xfea\0", "utf-16-le-nobom", "utf-16-le"),
                                 (b"abc", "utf-8-sig", "utf-8"), (b"\xef\xbb\xbfabc", "utf-8", "utf-8-sig")):
            _, k, _, _, saved = self.reopen(data, asked)
            self.assertEqual((k, saved), (got, data))

    def test_invalid_bytes_reported(self):
        long_utf8 = JA.encode() * 5
        text, k, _, info, _ = self.reopen(long_utf8 + b"\xff" + long_utf8)
        self.assertEqual((k, info["errors"], text.count("\ufffd")), ("utf-8", True, 1))
        for key in ("euc_jp", "iso2022_jp", "cp932", "utf-16-le"):
            bad = textio.encode("あ", key, "\n") + {"cp932": b"\x81", "utf-16-le": b"\x41"}.get(key, b"\xff")
            text, _, errors = textio.decode(bad, key)
            self.assertTrue(errors and text.startswith("あ") and "\ufffd" in text, (key, text))

    def test_binary(self):
        self.assertTrue(textio.read_file(self.write("b", b"MZ\x90\0\x03\0\0\0\x04" * 50))[3]["binary"])
        rnd = random.Random(5)
        self.assertTrue(textio.read_file(self.write("b", bytes(rnd.randrange(256) for _ in range(9000))))[3]["binary"])
        self.assertEqual(self.reopen(b"a\0b\r\nc")[4], b"a\0b\r\nc")

    def test_any_bytes_as_latin1(self):
        data = bytes(range(256)).replace(b"\r", b"").replace(b"\n", b"")
        text, k, _, info, saved = self.reopen(data, "latin-1")
        self.assertEqual((info["errors"], saved), (False, data))


class Japanese(unittest.TestCase):
    def test_same_as_python_codecs(self):
        """JIS / EUC-JP 是自己处理的，对标准字符要与 Python 自带的编码结果一致。"""
        chars = [bytes((a, b)).decode("euc_jp") for a in (*range(0xA1, 0xA9), *range(0xB0, 0xF5))
                 for b in range(0xA1, 0xFF) if bytes((a, b)).decode("euc_jp", "ignore")]
        s = "abc" + "".join(chars) + "xyz\n漢\n"
        for key in ("euc_jp", "iso2022_jp"):
            data = textio.encode(s, key, "\n")
            if key == "euc_jp":
                self.assertEqual(data, s.encode(key))
            self.assertEqual(data.decode(key), s)
            self.assertEqual(textio.decode(data, key), (s, key, False))
            self.assertEqual(textio.decode(s.encode(key), key), (s, key, False))

    def test_nec_special_characters(self):
        s = "①②⑳ⅠⅩ㍉㈱№℡㍻"
        self.assertEqual(textio.encode("①", "euc_jp", "\n"), b"\xad\xa1")
        self.assertEqual(textio.encode("①", "iso2022_jp", "\n"), b"\x1b$B-!\x1b(B")
        self.assertEqual(textio.encode("№", "euc_jp", "\n"), b"\xad\xe2")
        for key in ("cp932", "euc_jp", "iso2022_jp"):
            self.assertEqual(textio.decode(textio.encode(s, key, "\n"), key), (s, key, False))

    def test_half_width_katakana(self):
        for key in ("cp932", "euc_jp", "iso2022_jp"):
            data = textio.encode("ｱｲｳ漢ﾞ a", key, "\n")
            self.assertEqual(textio.decode(data, key), ("ｱｲｳ漢ﾞ a", key, False))
        self.assertEqual(textio.detect_encoding(b"\x1b(I123\x1b(B"), "iso2022_jp")

    def test_windows_variants_can_be_saved(self):
        """Windows 输入法输入的 ～ － 与 EUC-JP 中的 〜 − 是同一个符号。"""
        self.assertEqual(textio.encode("～－∥", "euc_jp", "\n"), b"\xa1\xc1\xa1\xdd\xa1\xc2")

    def test_unencodable_is_an_error(self):
        for key, ch in (("cp932", "é"), ("cp932", "😀"), ("cp932", "¥"), ("euc_jp", "¥"), ("euc_jp", "‾"),
                        ("euc_jp", "😀"), ("iso2022_jp", "¥"), ("iso2022_jp", "丂"), ("big5", "这"), ("latin-1", "€")):
            with self.subTest(key=key, ch=ch), self.assertRaises(UnicodeEncodeError) as cm:
                textio.encode("ab" + ch + "c", key, "\n")
            e = cm.exception
            self.assertEqual(e.object[e.start:e.end], ch)


class SafeWrite(TempDirCase):
    def test_unencodable_keeps_file(self):
        p = self.write("f.txt", b"old")
        with self.assertRaises(UnicodeEncodeError):
            textio.write_file(p, "中文", "latin-1", "\n")
        self.assertEqual(self.read("f.txt"), b"old")

    def test_failure_midway_keeps_file(self):
        """磁盘已满等情况：原文件内容不变，也不留下临时文件。"""
        p = self.write("f.txt", b"old content")
        for links in (1, 2):
            if links == 2:
                os.link(p, self.path("hard"))
            before = sorted(os.listdir(self.dir))
            with mock.patch.object(textio.os, "fsync", side_effect=OSError(28, "No space left on device")):
                with self.assertRaises(OSError):
                    textio.write_bytes(p, b"new" * 100000)
            self.assertEqual(self.read("f.txt"), b"old content")
            self.assertEqual(sorted(os.listdir(self.dir)), before)

    def test_new_file_failure_leaves_nothing(self):
        with mock.patch.object(textio.os, "fsync", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            textio.write_bytes(self.path("new.txt"), b"x")
        self.assertEqual(os.listdir(self.dir), [])

    def test_read_only_refused(self):
        p = self.write("f.txt", b"old")
        os.chmod(p, stat.S_IREAD)
        self.addCleanup(os.chmod, p, stat.S_IWRITE)
        with self.assertRaises(PermissionError):
            textio.write_bytes(p, b"new")
        self.assertEqual((self.read("f.txt"), os.listdir(self.dir)), (b"old", ["f.txt"]))

    def test_hard_link_and_shorter_content(self):
        p = self.write("f.txt", b"long old content")
        os.link(p, self.path("other"))
        textio.write_bytes(p, b"new")
        self.assertEqual(self.read("other"), b"new")

    def test_open_in_another_program(self):
        p = self.write("f.txt", b"old")
        with open(p, "rb"):
            textio.write_bytes(p, b"new")
        self.assertEqual((self.read("f.txt"), os.listdir(self.dir)), (b"new", ["f.txt"]))

    def test_missing_directory(self):
        with self.assertRaises(OSError):
            textio.write_bytes(self.path("no/such/f.txt"), b"x")

    @unittest.skipUnless(sys.platform == "win32", "Windows 专用")
    def test_windows_attributes_kept(self):
        import ctypes
        k32 = ctypes.windll.kernel32
        p = self.write("f.txt", b"old")
        k32.SetFileAttributesW(p, 2)
        textio.write_bytes(p, b"new")
        self.assertEqual((k32.GetFileAttributesW(p) & 2, self.read("f.txt")), (2, b"new"))


if __name__ == "__main__":
    unittest.main()
