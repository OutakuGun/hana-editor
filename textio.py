# -*- coding: utf-8 -*-
"""文本文件读写：自动识别编码（含 BOM / Shift_JIS / EUC-JP / GB18030 等）和换行符。"""
import codecs
import re

# key -> (显示名称, Python codec, 保存时写入的 BOM)
ENCODINGS = {
    "utf-8": ("UTF-8", "utf-8", b""),
    "utf-8-sig": ("UTF-8 (BOM)", "utf-8", codecs.BOM_UTF8),
    "cp932": ("Shift_JIS", "cp932", b""),
    "euc_jp": ("EUC-JP", "euc_jp", b""),
    "iso2022_jp": ("JIS (ISO-2022-JP)", "iso2022_jp", b""),
    "utf-16-le": ("UTF-16 LE", "utf-16-le", codecs.BOM_UTF16_LE),
    "utf-16-be": ("UTF-16 BE", "utf-16-be", codecs.BOM_UTF16_BE),
    "gb18030": ("GB18030 (简体中文)", "gb18030", b""),
    "big5": ("Big5 (繁體中文)", "big5", b""),
    "latin-1": ("Latin-1", "latin-1", b""),
}
ENCODING_ORDER = list(ENCODINGS)

EOL_NAMES = {"\r\n": "CRLF", "\n": "LF", "\r": "CR"}

# 编码识别时依次尝试的候选（同分时靠前者优先）
_CANDIDATES = ("utf-8", "cp932", "gb18030", "euc_jp", "big5")
_SAMPLE_SIZE = 256 * 1024

_RE_KANA = re.compile("[ぁ-ヿ]")
_RE_CJK = re.compile("[一-鿿]")
_RE_CJK_PUNCT = re.compile("[　-〿！-～]")
_RE_HALF_KANA = re.compile("[｡-ﾟ]")
_RE_RARE = re.compile("[\u0080-ɏ㐀-䶿가-힯]")
_RE_BAD = re.compile("[�-]")


def enc_name(key):
    return ENCODINGS.get(key, (key,))[0]


def _score(s):
    """越像正常的日文/中文/英文文本，分数越高。"""
    return (
        2 * len(_RE_KANA.findall(s))
        + len(_RE_CJK.findall(s))
        + len(_RE_CJK_PUNCT.findall(s))
        - len(_RE_HALF_KANA.findall(s))
        - len(_RE_RARE.findall(s))
        - 10 * len(_RE_BAD.findall(s))
    )


def _bom_encoding(data):
    if data.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if data.startswith(codecs.BOM_UTF16_LE):
        return "utf-16-le"
    if data.startswith(codecs.BOM_UTF16_BE):
        return "utf-16-be"
    return None


def _looks_utf16(data):
    sample = data[:8192]
    half = len(sample) // 2
    if half < 4:
        return None
    zero_odd = sample[1::2].count(0) / half
    zero_even = sample[0::2].count(0) / half
    if zero_odd > 0.3 and zero_even < 0.05:
        return "utf-16-le"
    if zero_even > 0.3 and zero_odd < 0.05:
        return "utf-16-be"
    return None


def is_binary(data):
    return b"\x00" in data[:8192]


def detect_encoding(data):
    bom = _bom_encoding(data)
    if bom:
        return bom
    if not data:
        return "utf-8"
    u16 = _looks_utf16(data)
    if u16:
        return u16
    sample = data[:_SAMPLE_SIZE]
    try:
        sample.decode("ascii")
        if b"\x1b$B" in data or b"\x1b$@" in data:
            return "iso2022_jp"
        return "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        data.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass

    results = []
    for order, key in enumerate(_CANDIDATES):
        s = sample.decode(ENCODINGS[key][1], errors="replace")
        results.append((_score(s), -order, key, s))
    results.sort(reverse=True)
    best_score, _, best, text = results[0]

    # GB2312 与 EUC-JP 的字节范围几乎完全重叠，靠假名比例区分
    if best == "gb18030":
        for score, _, key, _ in results:
            if key == "euc_jp" and score == best_score:
                non_ascii = sum(1 for ch in text if ord(ch) > 0x7F) or 1
                if len(_RE_KANA.findall(text)) / non_ascii > 0.05:
                    return "euc_jp"
    return best


def decode(data, key):
    """返回 (文本, 实际编码 key, 是否有无法解码的字节)。"""
    _, codec, bom = ENCODINGS[key]
    if bom and data.startswith(bom):
        data = data[len(bom):]
    try:
        text, errors = data.decode(codec), False
    except UnicodeDecodeError:
        text, errors = data.decode(codec, errors="replace"), True
    if key == "utf-8" and text.startswith("﻿"):
        text, key = text[1:], "utf-8-sig"
    return text, key, errors


def detect_eol(text):
    crlf = text.count("\r\n")
    cr = text.count("\r") - crlf
    lf = text.count("\n") - crlf
    counts = {"\r\n": crlf, "\n": lf, "\r": cr}
    mixed = sum(1 for v in counts.values() if v) > 1
    if not any(counts.values()):
        return None, False
    return max(counts, key=lambda k: counts[k]), mixed


def normalize_eol(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_file(path, encoding=None, default_eol="\r\n"):
    """读取文件。返回 (以 \\n 换行的文本, 编码 key, 换行符, 信息 dict)。"""
    with open(path, "rb") as f:
        data = f.read()
    key = encoding or detect_encoding(data)
    info = {
        "size": len(data),
        "binary": encoding is None and not key.startswith("utf-16") and is_binary(data),
        "errors": False,
        "mixed_eol": False,
    }
    text, key, info["errors"] = decode(data, key)
    eol, info["mixed_eol"] = detect_eol(text)
    return normalize_eol(text), key, eol or default_eol, info


def encode(text, key, eol):
    _, codec, bom = ENCODINGS[key]
    if eol != "\n":
        text = text.replace("\n", eol)
    return bom + text.encode(codec)


def write_file(path, text, key, eol):
    """先完成编码再写盘，编码失败（UnicodeEncodeError）时不会破坏原文件。"""
    data = encode(text, key, eol)
    with open(path, "wb") as f:
        f.write(data)
