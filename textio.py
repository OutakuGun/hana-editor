# -*- coding: utf-8 -*-
"""文本文件读写：自动识别编码（含 BOM / Shift_JIS / EUC-JP / GB18030 等）和换行符。"""
import codecs
import os
import re
import sys
import tempfile

# key -> (显示名称, Python codec, 保存时写入的 BOM)
ENCODINGS = {
    "utf-8": ("UTF-8", "utf-8", b""),
    "utf-8-sig": ("UTF-8 (BOM)", "utf-8", codecs.BOM_UTF8),
    "cp932": ("Shift_JIS", "cp932", b""),
    "euc_jp": ("EUC-JP", "euc_jp", b""),
    "iso2022_jp": ("JIS (ISO-2022-JP)", "iso2022_jp", b""),
    "utf-16-le": ("UTF-16 LE", "utf-16-le", codecs.BOM_UTF16_LE),
    "utf-16-be": ("UTF-16 BE", "utf-16-be", codecs.BOM_UTF16_BE),
    "utf-16-le-nobom": ("UTF-16 LE (无 BOM)", "utf-16-le", b""),
    "utf-16-be-nobom": ("UTF-16 BE (无 BOM)", "utf-16-be", b""),
    "gb18030": ("GB18030 (简体中文)", "gb18030", b""),
    "big5": ("Big5 (繁體中文)", "cp950", b""),   # Windows 的 Big5，含「裏」「€」等扩展字
    "latin-1": ("Latin-1", "latin-1", b""),
}
ENCODING_ORDER = list(ENCODINGS)

# 同一编码的"有 BOM / 无 BOM"两种形式，按文件实际内容归类，保存时原样写回
_WITH_BOM = {"utf-8": "utf-8-sig", "utf-16-le-nobom": "utf-16-le", "utf-16-be-nobom": "utf-16-be"}
_WITHOUT_BOM = {v: k for k, v in _WITH_BOM.items()}

EOL_NAMES = {"\r\n": "CRLF", "\n": "LF", "\r": "CR"}

# 编码识别时依次尝试的候选（同分时靠前者优先）
_CANDIDATES = ("utf-8", "cp932", "gb18030", "euc_jp", "big5", "latin-1")
_SAMPLE_SIZE = 64 * 1024

_RE_KANA = re.compile("[\u3041-\u30ff]")
_RE_CJK = re.compile("[\u4e00-\u9fff]")
_RE_PUNCT = re.compile("[\u3000-\u303f\uff01-\uff5e\u2460-\u2473\u3231\u2015\u2025\u2026]")
_RE_HALF_KANA = re.compile("[\uff61-\uff9f]")
_RE_RARE = re.compile("[\u0080-\u024f\u3400-\u4dbf\uac00-\ud7af]")
_RE_BAD = re.compile("[\ufffd\ue000-\uf8ff]")
_RE_HIGH_RUN = re.compile("[\u0080-\u00ff]+")
_RE_LATIN = re.compile("[\u00a0\u00a1\u00a3\u00a7\u00a9\u00ab\u00ae\u00b0-\u00b7\u00ba\u00bb\u00bf-\u00ff]{1,2}")


def enc_name(key):
    return ENCODINGS.get(key, (key,))[0]


# ---- 日文 EUC-JP / JIS 的机种依存文字（①㈱ 等 NEC 特殊字符）-------------------
# Python 的 euc_jp / iso2022_jp 不支持第 13 区，这里借用 cp932 的对应关系。
_JP_ALIASES = {"～": "〜", "∥": "‖", "－": "−", "￠": "¢", "￡": "£", "￢": "¬", "—": "―"}


def _jis_to_sjis(b1, b2):
    b1, b2 = b1 - 0x80, b2 - 0x80
    lead = (b1 - 0x21 >> 1) + (0x81 if b1 < 0x5F else 0xC1)
    if b1 & 1:
        trail = b2 + (0x1F if b2 < 0x60 else 0x20)
    else:
        trail = b2 + 0x7E
    return bytes((lead, trail))


def _sjis_to_euc(lead, trail):
    row = (lead - (0x81 if lead < 0xA0 else 0xC1)) * 2 + 0x21
    if trail >= 0x9F:
        return bytes((row + 1 + 0x80, trail - 0x7E + 0x80))
    return bytes((row + 0x80, trail - (0x1F if trail < 0x80 else 0x20) + 0x80))


def _eucjp_errors(e):
    if isinstance(e, UnicodeDecodeError):
        pair = e.object[e.start:e.start + 2]
        if len(pair) == 2 and pair[0] == 0xAD and 0xA1 <= pair[1] <= 0xFE:
            try:
                return _jis_to_sjis(*pair).decode("cp932"), e.start + 2
            except UnicodeDecodeError:
                pass
    elif isinstance(e, UnicodeEncodeError):
        ch = e.object[e.start]
        if ch in _JP_ALIASES:
            return _JP_ALIASES[ch].encode("euc_jp"), e.start + 1
        try:
            b = ch.encode("cp932")
        except UnicodeEncodeError:
            b = b""
        if len(b) == 2 and b[0] == 0x87:
            return _sjis_to_euc(*b), e.start + 1
    raise e


def _eucjp_errors_replace(e):
    try:
        return _eucjp_errors(e)
    except UnicodeDecodeError:
        return "\ufffd", e.start + 1


codecs.register_error("hana_eucjp", _eucjp_errors)
codecs.register_error("hana_eucjp_replace", _eucjp_errors_replace)

_RE_JIS_ESC = re.compile(rb"\x1b(\$[@B]|\([BJI])")
_SET_HIGH = bytes(c | 0x80 if 0x21 <= c <= 0x7E else c for c in range(256))
_CLEAR_HIGH = bytes(c & 0x7F for c in range(256))
_RE_EUC_KANA = re.compile(rb"(?:\x8e[\xa1-\xdf])+")
_RE_EUC_PAIRS = re.compile(rb"(?:[\xa1-\xfe][\xa1-\xfe])+")


def _jis_to_euc(data):
    """把 ISO-2022-JP 转成 EUC-JP（① 等字符和半角片假名也能解码）。"""
    out, mode = [], b"(B"
    parts = _RE_JIS_ESC.split(data)
    for i, part in enumerate(parts):
        if i % 2:
            mode = part
        elif mode in (b"$@", b"$B"):
            out.append(part.translate(_SET_HIGH))
        elif mode == b"(I":
            out.append(b"".join(bytes((0x8E, c | 0x80)) if 0x21 <= c <= 0x5F else bytes((c,)) for c in part))
        else:
            out.append(part)
    return b"".join(out)


def _decode_raw(data, key, errors="strict"):
    codec = ENCODINGS[key][1]
    if key in ("euc_jp", "iso2022_jp"):
        if key == "iso2022_jp":
            if errors == "strict" and not data.isascii():
                raise UnicodeDecodeError(codec, data, 0, 1, "8-bit byte")
            data = _jis_to_euc(data)
        return data.decode("euc_jp", "hana_eucjp" if errors == "strict" else "hana_eucjp_replace")
    return data.decode(codec, errors)


def _check_yen(text):
    """Python 的 euc_jp 会把 ¥ ‾ 悄悄写成 \\ ~，再次打开时文字就变了，因此当作无法编码。"""
    m = re.search("[¥‾]", text)
    if m:
        raise UnicodeEncodeError("euc_jp", text, m.start(), m.end(), "would become a backslash / tilde")


def _encode_raw(text, key):
    if key in ("euc_jp", "iso2022_jp"):
        _check_yen(text)
        # 「№」在补充汉字区和 NEC 特殊字符区都有，Windows 的软件只认识后者
        data = b"\xad\xe2".join(part.encode("euc_jp", "hana_eucjp") for part in text.split("№"))
        if key == "euc_jp":
            return data
        if b"\x8f" in data:  # JIS X 0212 补充汉字不属于 ISO-2022-JP
            i = next(i for i, ch in enumerate(text)
                     if ch != "№" and ch.encode("euc_jp", "hana_eucjp")[0] == 0x8F)
            raise UnicodeEncodeError("iso2022_jp", text, i, i + 1, "not in ISO-2022-JP")
        data = _RE_EUC_KANA.sub(lambda m: b"\x1b(I" + m.group()[1::2].translate(_CLEAR_HIGH) + b"\x1b(B", data)
        return _RE_EUC_PAIRS.sub(lambda m: b"\x1b$B" + m.group().translate(_CLEAR_HIGH) + b"\x1b(B", data)
    return text.encode(ENCODINGS[key][1])


# ---- 编码识别 ----------------------------------------------------------------
_common_cache = {}


def _common_kanji(key):
    """该编码的一级汉字（常用字）。用错误的编码解读时，得到的多是不常用的字。"""
    codec, first, last = {
        "gb18030": ("gb18030", 0xB0A1, 0xD7F9),
        "big5": ("cp950", 0xA440, 0xC67E),
    }.get(key, ("euc_jp", 0xB0A1, 0xCFD3))
    if codec not in _common_cache:
        trails = range(0x40 if codec == "cp950" else 0xA1, 0xFF)
        raw = b"".join(bytes((hi, lo)) for hi in range(first >> 8, (last >> 8) + 1) for lo in trails
                       if first <= hi << 8 | lo <= last and not 0x7F <= lo <= 0xA0)
        _common_cache[codec] = frozenset(raw.decode(codec, "ignore"))
    return _common_cache[codec]


def _score(s, key):
    """越像正常的日文/中文/英文文本，分数越高。"""
    if key == "latin-1":
        # 西文的重音字母通常单独出现在 ASCII 字母之间，不会连成一长串
        return sum(-0.25 * len(r) if _RE_LATIN.fullmatch(r) else -3 * len(r) for r in _RE_HIGH_RUN.findall(s))
    cjk = _RE_CJK.findall(s)
    if key == "utf-8":
        common = len(cjk)
    else:
        table = _common_kanji(key)
        common = sum(1 for ch in cjk if ch in table)
    return (
        2 * len(_RE_KANA.findall(s))
        + common - (len(cjk) - common)
        + len(_RE_PUNCT.findall(s))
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
    """没有 BOM 的 UTF-16。英文文本看 0 字节的分布，日文 / 中文文本则试着解码。"""
    sample = data[:8192]
    half = len(sample) // 2
    if half < 4 or b"\x00" not in sample:
        return None
    zero_odd = sample[1::2].count(0) / half
    zero_even = sample[0::2].count(0) / half
    if zero_odd > 0.3 and zero_even < 0.05:
        return "utf-16-le-nobom"
    if zero_even > 0.3 and zero_odd < 0.05:
        return "utf-16-be-nobom"
    if len(data) % 2 == 0:
        for key in ("utf-16-le-nobom", "utf-16-be-nobom"):
            s = codecs.getincrementaldecoder(ENCODINGS[key][1])("replace").decode(sample)
            if re.search("[\x00-\x08\x0e-\x1f\ufffd\ue000-\uf8ff]", s):
                continue
            if len(_RE_KANA.findall(s)) + len(_RE_CJK.findall(s)) + len(_RE_PUNCT.findall(s)) > len(s) * 0.5:
                return key
    return None


def is_binary(data):
    return b"\x00" in data[:8192]


def _sample(data):
    """取第一个非 ASCII 字节所在行开始的一段（大文件的开头可能全是英文）。"""
    pos = next((i for i in range(0, len(data), _SAMPLE_SIZE) if not data[i:i + _SAMPLE_SIZE].isascii()), 0)
    first = re.compile(rb"[\x80-\xff]").search(data, pos)
    start = data.rfind(b"\n", 0, first.start()) + 1 if first else 0
    if first and first.start() - start > _SAMPLE_SIZE // 2:
        start = first.start()
    return data[start:start + _SAMPLE_SIZE], start + _SAMPLE_SIZE >= len(data)


def detect_encoding(data):
    bom = _bom_encoding(data)
    if bom:
        return bom
    if not data:
        return "utf-8"
    u16 = _looks_utf16(data)
    if u16:
        return u16
    if data.isascii():
        if b"\x1b$B" in data or b"\x1b$@" in data or b"\x1b(I" in data:
            return "iso2022_jp"
        return "utf-8"
    try:
        data.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass

    sample, whole = _sample(data)
    if not whole:  # 去掉末尾可能被截断的半个字符
        cut = max(sample.rfind(b"\n") + 1, sample.rfind(b" ") + 1)
        sample = sample[:cut] if cut > len(sample) // 2 else sample
    results = []
    for order, key in enumerate(_CANDIDATES):
        try:
            s = _decode_raw(sample, key)
        except UnicodeDecodeError:
            s = sample.decode(ENCODINGS[key][1], "replace")
        results.append((_score(s, key), -order, key, s))
    results.sort(reverse=True)
    best_score, _, best, text = results[0]

    # GB2312 与 EUC-JP 的字节范围几乎完全重叠，靠假名比例区分
    if best == "gb18030":
        for score, _, key, s in results:
            if key == "euc_jp" and "\ufffd" not in s:
                non_ascii = sum(1 for ch in s if ord(ch) > 0x7F) or 1
                if len(_RE_KANA.findall(s)) / non_ascii > 0.05:
                    return "euc_jp"
    return best


def decode(data, key):
    """返回 (文本, 实际编码 key, 是否有无法解码的字节)。"""
    _, codec, bom = ENCODINGS[key]
    if bom:
        if data.startswith(bom):
            data = data[len(bom):]
        else:
            key = _WITHOUT_BOM[key]
    elif key in _WITH_BOM and data.startswith(ENCODINGS[_WITH_BOM[key]][2]):
        key = _WITH_BOM[key]
        data = data[len(ENCODINGS[key][2]):]
    try:
        text, errors = _decode_raw(data, key), False
    except UnicodeDecodeError:
        text, errors = _decode_raw(data, key, "replace"), True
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
    mtime = os.path.getmtime(path)  # 在读取之前取得，这样读取期间和之后的改动都能发现
    with open(path, "rb") as f:
        data = f.read()
    key = encoding or detect_encoding(data)
    info = {
        "size": len(data),
        "mtime": mtime,
        "binary": encoding is None and not key.startswith("utf-16") and is_binary(data),
        "errors": False,
        "mixed_eol": False,
    }
    text, key, info["errors"] = decode(data, key)
    eol, info["mixed_eol"] = detect_eol(text)
    return normalize_eol(text), key, eol or default_eol, info


def encode(text, key, eol):
    if eol != "\n":
        text = text.replace("\n", eol)
    return ENCODINGS[key][2] + _encode_raw(text, key)


def write_file(path, text, key, eol):
    """先完成编码再写盘，编码失败（UnicodeEncodeError）时不会破坏原文件。"""
    write_bytes(path, encode(text, key, eol))


# ---- 安全写盘 ----------------------------------------------------------------
def write_bytes(path, data):
    """先写到同目录的临时文件，成功后再替换。中途失败（磁盘已满等）时原文件保持不变。"""
    path = os.path.realpath(path)
    exists = os.path.exists(path)
    if exists:
        with open(path, "r+b"):  # 只读、无权限、是目录等情况在这里报错
            pass
    try:
        fd, tmp = tempfile.mkstemp(prefix=".hana-", suffix=".tmp", dir=os.path.dirname(path))
    except OSError:
        if not exists:
            raise
        return _overwrite(path, data)  # 目录不可写，但文件本身可写
    try:
        with os.fdopen(fd, "wb") as f:
            _write_all(f, data)
        if not exists:
            if sys.platform != "win32":
                umask = os.umask(0)
                os.umask(umask)
                os.chmod(tmp, 0o666 & ~umask)
            os.replace(tmp, path)
        elif not _replace_existing(path, tmp):
            _overwrite(path, data)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _write_all(f, data):
    f.write(data)
    f.flush()
    os.fsync(f.fileno())


def _replace_existing(path, tmp):
    """用 tmp 替换 path，保留原文件的属性和权限。对方正被其他程序占用等原因失败时返回 False。"""
    if os.stat(path).st_nlink > 1:
        return False  # 硬链接：替换会断开与其他名字的联系
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        fn = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
        fn.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                       ctypes.c_void_p, ctypes.c_void_p]
        fn.restype = wintypes.BOOL
        if fn(path, tmp, None, 0, None, None):
            return True
        if not os.path.exists(path):  # 极少见：原文件已被移走而新文件没有就位
            os.replace(tmp, path)
            return True
        return False
    import shutil
    shutil.copymode(path, tmp)
    try:
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def _overwrite(path, data):
    """直接改写原文件；写到一半失败时把原来的内容写回去。"""
    with open(path, "r+b") as f:
        old = f.read()
        try:
            f.seek(0)
            _write_all(f, data)
            f.truncate()
        except BaseException:
            f.seek(0)
            _write_all(f, old)
            f.truncate()
            raise
