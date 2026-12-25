// 网页版：编码识别与往返、对比算法、导出。运行：node --test tests/web_logic.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { loadLogic, scriptOf, PAGE } from "./web_logic.mjs";

const L = loadLogic();
const plain = x => JSON.parse(JSON.stringify(x));  // 去掉来自另一个 vm 环境的原型
const bytes = (...parts) => Uint8Array.from(parts.flatMap(p => typeof p === "string" ? [...Buffer.from(p)] : [...p]));
const hex = b => Buffer.from(b).toString("hex");
const random = (seed => () => (seed = seed * 16807 % 2147483647) / 2147483647)(7);
const pick = n => Math.floor(random() * n);

const JA = "日本語のテキストです。ファイルを保存してください。\r\n二行目：カタカナ、漢字、ひらがな。\r\n";
const SAMPLES = {
  "utf-8": JA + "😀 한국어\r\n", "utf-8-bom": JA, "shift_jis": JA + "①㈱№ ｱｲｳ\r\n", "euc-jp": JA + "①㈱№ ｱｲｳ\r\n", "iso-2022-jp": JA + "①㈱№ ｱｲｳ abc\r\n",
  "utf-16le": JA + "😀", "utf-16be": JA + "😀", "utf-16le-nobom": JA, "utf-16be-nobom": JA,
  "gb18030": "这是一个简体中文的文本文件，用来测试编码识别。\r\n第二行。\r\n", "big5": "這是一個繁體中文的文字檔案，用來測試編碼識別。\r\n第二行。\r\n",
  "windows-1252": "Le café est très cher à Noël. Müller, señor, “ok”.\r\n",
};

test("脚本语法正确", () => { new Function(scriptOf(fs.readFileSync(PAGE, "utf8"))); });

for (const [key, text] of Object.entries(SAMPLES)) {
  test(`识别并原样写回：${key}`, () => {
    const b = L.encodeText(text, key), found = L.detectEncoding(b);
    assert.equal(found, key);
    const r = L.decodeBytes(b, found);
    assert.deepEqual([r.text, r.key, r.errors], [text, key, false]);
    assert.equal(hex(L.encodeText(r.text, r.key)), hex(b));
    assert.equal(L.isBinary(b) && !L.detectEncoding(b).startsWith("utf-16"), false);
  });
}

test("开头是很长的英文时也能识别", () => {
  for (const key of ["shift_jis", "euc-jp", "gb18030", "big5"]) {
    const b = bytes("plain ascii line\n".repeat(20000), L.encodeText(SAMPLES[key].repeat(5), key));
    assert.equal(L.detectEncoding(b), key);
  }
});

test("BOM 以文件实际内容为准", () => {
  const b = L.encodeText("abc", "utf-8-bom");
  assert.equal(L.decodeBytes(b, "utf-8").key, "utf-8-bom");
  assert.equal(L.decodeBytes(bytes("abc"), "utf-8-bom").key, "utf-8");
  assert.equal(L.decodeBytes(L.encodeText("abc", "utf-16le"), "utf-16le-nobom").key, "utf-16le");
  assert.equal(L.decodeBytes(L.encodeText("\uFEFFabc", "utf-8-bom"), "utf-8-bom").text, "\uFEFFabc");
});

test("空文件、很短的文件和无效字节", () => {
  assert.equal(L.detectEncoding(bytes("")), "utf-8");
  assert.deepEqual(plain(L.decodeBytes(bytes(""), "utf-8")), { text: "", key: "utf-8", errors: false });
  for (let i = 0; i < 256; i++) L.decodeBytes(new Uint8Array([i]), L.detectEncoding(new Uint8Array([i])));
  const bad = L.decodeBytes(bytes("ok ", [0xFF, 0xFE, 0x41]), "utf-8");
  assert.ok(bad.errors && bad.text.includes("\uFFFD"));
  assert.ok(L.isBinary(new Uint8Array([1, 0, 0, 3])));
});

test("无法编码的字符会报错，不会悄悄换成别的字符", () => {
  for (const [ch, key] of [["¥", "shift_jis"], ["‾", "euc-jp"], ["¥", "iso-2022-jp"], ["😀", "shift_jis"], ["한", "euc-jp"], ["日", "windows-1252"], ["€", "big5"]]) {
    let got = "已编码";
    try { const b = L.encodeText("a" + ch, key); if (L.decodeBytes(b, key).text === "a" + ch) got = "往返一致"; }
    catch (e) { got = e.ch; }
    assert.ok(got === ch || got === "往返一致", `${key} ${ch} ${got}`);
  }
  assert.equal(L.encodeText("\\~", "shift_jis").join(), "92,126");
});

const SAME = { "\u2212": "\uFF0D", "\u301C": "\uFF5E" };  // 在 JIS 中是同一个字
test("所有能写出的双字节字符都能读回", () => {
  for (const key of ["shift_jis", "euc-jp", "iso-2022-jp", "big5", "gb18030"]) {
    let n = 0;
    for (let cp = 0xA0; cp < 0xFFFE; cp++) {
      if (cp >= 0xD800 && cp < 0xF900) continue;
      const ch = String.fromCodePoint(cp);
      let b;
      try { b = L.encodeText(ch, key); } catch (e) { continue; }
      n++;
      assert.equal(L.decodeBytes(b, key).text, SAME[ch] && !/big5|gb/.test(key) ? SAME[ch] : ch, `${key} U+${cp.toString(16)}`);
    }
    assert.ok(n > 6000, `${key} ${n}`);
  }
});

test("换行符识别", () => {
  assert.deepEqual(plain(L.detectEol("a\r\nb\r\nc\n")), { eol: "\r\n", mixed: true });
  assert.deepEqual(plain(L.detectEol("a\nb\n")), { eol: "\n", mixed: false });
  assert.deepEqual(plain(L.detectEol("a\rb\r")), { eol: "\r", mixed: false });
});

function checkOps(a, b) {
  const ops = plain(L.diffOpcodes(a, b));
  let i = 0, j = 0, prev = "";
  for (const [tag, i1, i2, j1, j2] of ops) {
    assert.deepEqual([i1, j1], [i, j]);
    [i, j] = [i2, j2];
    if (tag === "equal") { assert.deepEqual(a.slice(i1, i2), b.slice(j1, j2)); assert.notEqual(prev, "equal"); }
    else assert.equal(tag, i2 > i1 && j2 > j1 ? "replace" : i2 > i1 ? "delete" : "insert");
    prev = tag;
  }
  assert.deepEqual([i, j], [a.length, b.length]);
  return ops;
}
function pair(size, symbols) {
  const a = Array.from({ length: pick(size) }, () => symbols[pick(symbols.length)]), b = [...a];
  for (let k = pick(10); k > 0; k--) if (b.length && random() < 0.5) b.splice(pick(b.length), 1); else b.splice(pick(b.length + 1), 0, symbols[pick(symbols.length)]);
  return [a, b];
}

test("对比结果总是完整且正确", () => {
  for (let k = 0; k < 1000; k++) checkOps(...pair(40, ["", "a", "b", "c"]));
  checkOps([], []); checkOps(["a"], []); checkOps([], ["a"]);
});

test("大文件：相同的行不会丢失，且速度可接受", () => {
  const uniq = Array.from({ length: 60000 }, (_, i) => "line " + i), log = Array.from({ length: 20000 }, (_, i) => "ok " + i % 50);
  for (const [a, share] of [[uniq, 0.01], [uniq, 1], [log, 0.15]]) {
    const b = a.map((x, i) => random() < share ? x + "!" + i : x);
    const same = a.filter((x, i) => x === b[i]).length, t = performance.now();
    const found = checkOps(a, b).filter(o => o[0] === "equal").reduce((n, o) => n + o[2] - o[1], 0);
    assert.ok(found >= same * 0.98, `${found} / ${same}`);
    assert.ok(performance.now() - t < 10000);
  }
});

test("行内差异", () => {
  assert.deepEqual(plain(L.charSpans("value = 10;", "value = 25;")), [[[8, 10]], [[8, 10]]]);
  assert.deepEqual(plain(L.charSpans("a😀b", "a😁b")), [[[1, 3]], [[1, 3]]]);
  assert.equal(L.charSpans("abcdef", "uvwxyz"), null);
  const long = Array.from({ length: 60 }, (_, i) => ("x" + i).repeat(6000)), t = performance.now();
  assert.equal(L.alignBlock(long, long.map(x => x + "z")).length, 60);
  assert.ok(performance.now() - t < 2000);
});

// 严格按 unified diff 的定义应用补丁
function applyPatch(text, patch) {
  const src = text.match(/[^\n]*\n|[^\n]+$/g) || [], lines = patch.split("\n"), out = [];
  assert.ok(lines[0].startsWith("--- ") && lines[1].startsWith("+++ ") && lines.at(-1) === "");
  let pos = 0;
  for (let k = 2; k < lines.length - 1;) {
    const m = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@$/.exec(lines[k++]);
    assert.ok(m, lines[k - 1]);
    let old = +(m[2] ?? 1), nw = +(m[4] ?? 1);
    const at = old ? m[1] - 1 : +m[1];
    out.push(...src.slice(pos, at)); pos = at;
    while (old || nw) {
      const kind = lines[k][0];
      let line = lines[k++].slice(1) + "\n";
      if (lines[k].startsWith("\\")) { line = line.slice(0, -1); k++; }
      if (kind !== "+") { assert.equal(src[pos++], line); old--; }
      if (kind !== "-") { out.push(line); nw--; }
    }
  }
  return out.concat(src.slice(pos)).join("");
}

test("导出的 unified diff 可以准确应用", () => {
  const cases = [["", "a\n"], ["a\n", ""], ["a", "a\n"], ["a\n", "a"], ["a", "b"], ["\n", ""], ["日本\n", "日本\n語"]];
  for (let k = 0; k < 500; k++) cases.push(pair(40, ["a", "b", "", "-x", "+y", "\\ z"]).map(x => x.join("\n") + (random() < 0.5 ? "\n" : "")));
  for (const [a, b] of cases) {
    const out = L.unifiedDiff(a, b, "a", "b");
    if (a === b) assert.equal(out, ""); else assert.equal(applyPatch(a, out), b, JSON.stringify([a, b, out]));
  }
});

test("制表符转空格、删除行尾空白", () => {
  assert.equal(L.expandTabs("a\tb\n\tc", 4), "a   b\n    c");
  assert.equal(L.expandTabs("日\tb", 4), "日  b");
  assert.equal(L.expandTabs("\tb", 4, "abc"), " b");
  assert.deepEqual(plain(L.trimLines("a \t\n　\nb")), { text: "a\n\nb", n: 2 });
  const t = performance.now();
  L.trimLines(" ".repeat(200000) + "x");
  assert.ok(performance.now() - t < 500);
});
