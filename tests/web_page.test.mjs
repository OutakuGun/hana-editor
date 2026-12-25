// 网页版：在本机的 Edge 或 Chrome (无界面模式、临时用户目录) 中操作真实页面。
// 运行：node --test tests/web_page.test.mjs；没有安装浏览器时自动跳过，可用环境变量 HANA_BROWSER 指定路径
import test, { before, after, beforeEach } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn, spawnSync } from "node:child_process";
import { pathToFileURL } from "node:url";
import { PAGE } from "./web_logic.mjs";

const BROWSER = [process.env.HANA_BROWSER, "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Google/Chrome/Application/chrome.exe"].find(p => p && fs.existsSync(p));
const URL_ = pathToFileURL(PAGE).href;
let proc, profile, ws, nextId = 0;
const waiting = new Map(), errors = [];
function killBrowser() {  // 只结束自己启动的进程
  if (proc && proc.exitCode === null) spawnSync("taskkill", ["/PID", String(proc.pid), "/T", "/F"]);
}
process.on("exit", killBrowser);
setTimeout(() => { console.error("运行时间过长，中止"); process.exit(1); }, 100000).unref();
const sleep = ms => new Promise(r => setTimeout(r, ms));

function send(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = ++nextId, timer = setTimeout(() => { waiting.delete(id); reject(new Error(`浏览器没有响应：${method} ${JSON.stringify(params).slice(0, 200)}`)); }, 15000);
    const done = f => v => { clearTimeout(timer); f(v); };
    waiting.set(id, { resolve: done(resolve), reject: done(reject) });
    ws.send(JSON.stringify({ id, method, params }));
  });
}
// 在页面中执行一个函数，参数和返回值以 JSON 传递
async function run(fn, ...args) {
  const r = await send("Runtime.evaluate", { expression: `(${fn})(...${JSON.stringify(args)})`, awaitPromise: true, returnByValue: true, userGesture: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
  return r.result.value;
}
async function until(fn, ...args) {
  for (let k = 0; k < 100; k++) { const v = await run(fn, ...args); if (v) return v; await sleep(50); }
  throw new Error("等待超时：" + fn);
}
async function load(clear = true) {
  await send("Page.navigate", { url: "about:blank" });
  await sleep(50);
  await send("Page.navigate", { url: URL_ });
  await until(() => document.readyState === "complete" && typeof tabs !== "undefined" && tabs.length > 0);
  if (clear) { await run(() => { window.addEventListener("beforeunload", e => e.stopImmediatePropagation(), true); localStorage.clear(); clearTimeout(persistTimer); persist = () => true; }); await load(false); }
}
async function key(k, { ctrl, shift, alt, text } = {}) {
  const p = { key: k, code: k.length === 1 ? "Key" + k.toUpperCase() : k, modifiers: (alt ? 1 : 0) + (ctrl ? 2 : 0) + (shift ? 8 : 0),
    windowsVirtualKeyCode: { Enter: 13, Escape: 27, Tab: 9, F3: 114, Backspace: 8 }[k] || k.toUpperCase().charCodeAt(0) };
  await send("Input.dispatchKeyEvent", { type: "keyDown", ...p, ...(text ? { text } : {}) });
  await send("Input.dispatchKeyEvent", { type: "keyUp", ...p });
  await sleep(30);
}
// 在同一个浏览器中再打开一个窗口，返回在其中执行函数的 run
async function openWindow() {
  const { targetId } = await send("Target.createTarget", { url: URL_ });
  const sock = new WebSocket(ws.url.replace(/[^/]+$/, targetId)), wait = new Map();
  await new Promise((resolve, reject) => { sock.onopen = resolve; sock.onerror = reject; });
  sock.onmessage = e => { const m = JSON.parse(e.data); wait.get(m.id)?.(m); wait.delete(m.id); };
  const other = async (fn, ...args) => {
    const id = ++nextId, reply = new Promise(r => wait.set(id, r));
    sock.send(JSON.stringify({ id, method: "Runtime.evaluate", params: { expression: `(${fn})(...${JSON.stringify(args)})`, awaitPromise: true, returnByValue: true } }));
    const { result } = await reply;
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
  };
  for (let k = 0; k < 100 && !(await other(() => document.readyState === "complete" && typeof tabs !== "undefined" && tabs.length > 0)); k++) await sleep(50);
  other.close = async () => { await send("Target.closeTarget", { targetId }); sock.close(); };
  return other;
}
const type = text => send("Input.insertText", { text });
const setText = (text, a = 0, b = a) => run((t, a, b) => { cur.ta.value = t; onInput(cur); cur.ta.setSelectionRange(a, b); }, text, a, b);
const state = () => run(() => ({ text: cur.ta.value, sel: [cur.ta.selectionStart, cur.ta.selectionEnd], mod: cur.mod, enc: cur.encoding, eol: cur.eol, name: cur.name, n: tabs.length }));
const openBytes = (name, b) => run((name, b) => openFile(new File([new Uint8Array(b)], name)), name, [...b]);
const click = label => until(l => { const b = [...document.querySelectorAll("#veil .btn, .dlg .btn")].find(x => x.textContent === l); if (b) b.click(); return !!b; }, label);
const dialogText = () => until(() => document.querySelector(".dlg")?.textContent);
const find = (text, opt = {}, repl = "") => run(async (text, opt, repl) => {
  openFind(true); fIn.value = text; rIn.value = repl;
  Object.assign(F, { case: false, word: false, regex: false, insel: false }, opt);
}, text, opt, repl);
// 记录保存的内容，不真的下载
const captureSave = () => run(() => { window.saved = []; saveBlob = async (name, b) => { window.saved.push([name, [...b]]); return name; }; });

const opts = { skip: BROWSER ? false : "没有找到 Edge 或 Chrome", timeout: 60000 };

before(async () => {
  if (!BROWSER) return;
  profile = fs.mkdtempSync(path.join(os.tmpdir(), "hana-web-"));
  proc = spawn(BROWSER, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run", "--no-default-browser-check",
    "--disable-extensions", "--disable-sync", "--disable-background-networking", "--disable-component-update", "--disable-gpu",
    "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1", "--window-size=1200,800", "about:blank"], { stdio: "ignore" });
  const portFile = path.join(profile, "DevToolsActivePort");
  for (let k = 0; k < 300 && !fs.existsSync(portFile); k++) await sleep(100);
  await sleep(200);
  const port = fs.readFileSync(portFile, "utf8").split("\n")[0];
  const page = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(t => t.type === "page");
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id) { const w = waiting.get(m.id); waiting.delete(m.id); if (m.error) w.reject(new Error(m.error.message)); else w.resolve(m.result); }
    else if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
    else if (m.method === "Page.javascriptDialogOpening") { dialogs.push(m.params.type); send("Page.handleJavaScriptDialog", { accept: true }); }
  };
  await send("Runtime.enable");
  await send("Page.enable");
  await send("Emulation.setFocusEmulationEnabled", { enabled: true });
}, { timeout: 60000 });
const dialogs = [];

after(async () => {
  if (!proc) return;
  try { await Promise.race([send("Browser.close"), sleep(3000)]); } catch (e) { /* 已关闭 */ }
  ws.close();
  for (let k = 0; k < 50 && proc.exitCode === null; k++) await sleep(100);
  killBrowser();
  for (let k = 0; k < 20; k++) { try { fs.rmSync(profile, { recursive: true, force: true }); break; } catch (e) { await sleep(250); } }
});

beforeEach(async t => { if (BROWSER) { await load(); errors.length = 0; } });
function page(name, fn) {
  test(name, opts, async () => { await fn(); await sleep(50); assert.deepEqual(errors, [], "页面脚本报错"); });
}

page("打开、编辑、保存时保持编码和换行符", async () => {
  await captureSave();
  await openBytes("a.txt", [0x93, 0xFA, 0x96, 0x7B, 0x8C, 0xEA, 0x82, 0xCC, 0x0D, 0x0A]);  // 日本語の
  assert.deepEqual(await state(), { text: "日本語の\n", sel: [0, 0], mod: false, enc: "shift_jis", eol: "\r\n", name: "a.txt", n: 1 });
  await run(() => cur.ta.focus());
  await type("x");
  await sleep(100);
  assert.deepEqual([(await state()).text, (await state()).mod], ["x日本語の\n", true]);
  await run(() => saveTab());
  assert.deepEqual(await run(() => window.saved), [["a.txt", [0x78, 0x93, 0xFA, 0x96, 0x7B, 0x8C, 0xEA, 0x82, 0xCC, 0x0D, 0x0A]]]);
  assert.equal((await state()).mod, false);
});

page("没有 BOM 的 UTF-16 原样写回，有 BOM 的不提示二进制", async () => {
  await captureSave();
  const b = Buffer.from("hello\n", "utf16le"), ja = Buffer.from("\uFEFFこれは日本語です\n", "utf16le");
  await openBytes("n.txt", b);
  await run(() => saveTab());
  await openBytes("j.txt", ja);
  await run(() => saveTab());
  assert.deepEqual(await run(() => window.saved.map(x => x[1])), [[...b], [...ja]]);
});

page("同名、文字相同但编码或换行符不同的文件，不当作已经打开的那一个", async () => {
  await captureSave();
  const s = "日本語のテキスト\n";
  await openBytes("a.txt", Buffer.from(s));
  const sjis = [0x93, 0xFA, 0x96, 0x7B, 0x8C, 0xEA, 0x82, 0xCC, 0x83, 0x65, 0x83, 0x4C, 0x83, 0x58, 0x83, 0x67, 0x0A];
  for (const bytes of [sjis, [...Buffer.from(s.replace("\n", "\r\n"))]]) {
    await openBytes("a.txt", bytes);
    await run(() => saveTab());
    assert.deepEqual(await run(() => window.saved.pop()[1]), bytes);
  }
  await openBytes("a.txt", sjis);
  assert.equal((await state()).n, 3);
});

page("有无法解码的字节时，保存前确认", async () => {
  await captureSave();
  await openBytes("b.txt", Buffer.concat([Buffer.from("日本語テキスト ".repeat(20)), Buffer.from([0xFF, 0x41])]));
  await run(() => { window.r = saveTab(); return true; });
  assert.match(await dialogText(), /无法恢复/);
  await click("取消");
  assert.deepEqual([await run(() => window.r), await run(() => window.saved.length)], [false, 0]);
  await run(() => { window.r = saveTab(); return true; });
  await click("仍然保存");
  assert.deepEqual([await run(() => window.r), await run(() => window.saved.length)], [true, 1]);
});

page("无法编码的字符", async () => {
  await captureSave();
  await openBytes("a.txt", [0x93, 0xFA, 0x96, 0x7B, 0x8C, 0xEA, 0x82, 0xCC]);
  await setText("¥100 日本");
  await run(() => { window.r = saveTab(); return true; });
  assert.match(await dialogText(), /「¥」/);
  await click("取消");
  assert.deepEqual([await run(() => window.r), (await state()).mod], [false, true]);
  await run(() => { window.r = saveTab(); return true; });
  await click("改用 UTF-8");
  await run(() => window.r);
  assert.equal(Buffer.from(await run(() => window.saved[0][1])).toString(), "¥100 日本");
});

page("保存期间继续输入，不会当作已保存", async () => {
  await run(() => { window.saved = []; saveBlob = (name, b) => new Promise(r => { window.finish = () => r(name); }); });
  await openBytes("a.txt", Buffer.from("one"));
  await run(() => { window.r = saveTab(); return true; });
  await until(() => !!window.finish);
  await setText("one two");
  await run(() => { window.finish(); return window.r; });
  assert.equal((await state()).mod, true);
});

page("只改编码或换行符也算未保存，且不影响「与已保存的对比」", async () => {
  await openBytes("a.txt", Buffer.from("a\nb\n"));
  await run(() => setEol("\r\n"));
  assert.equal((await state()).mod, true);
  await run(() => diffWithSaved());
  assert.deepEqual(await run(() => [D.blocks.length, D.lines]), [0, [["a", "b"], ["a", "b"]]]);
});

page("关闭清空了内容的文件时询问", async () => {
  await openBytes("a.txt", Buffer.from("abc"));
  await setText("");
  await run(() => { closeTab(cur); return true; });
  assert.match(await dialogText(), /a\.txt/);
  await click("取消");
  assert.equal((await state()).name, "a.txt");
});

page("刚输入的内容还没来得及刷新标签状态时，关闭、重新打开、全部保存也不会漏掉", async () => {
  await captureSave();
  await openBytes("a.txt", Buffer.from("abc"));
  await run(() => { insertText(cur.ta, "x"); closeTab(cur); return true; });  // 同一帧之内
  assert.match(await dialogText(), /是否保存/);
  await click("取消");
  await run(() => { cur.ta.value = cur.saved; refreshTab(cur); insertText(cur.ta, "y"); reopenWith("utf-8"); return true; });
  assert.match(await dialogText(), /丢失未保存的修改/);
  await click("取消");
  await run(() => { cur.ta.value = cur.saved; refreshTab(cur); insertText(cur.ta, "z"); return saveAll(); });
  assert.equal(await run(() => window.saved.length), 1);
});

page("刷新页面后恢复内容、编码和未保存状态", async () => {
  await openBytes("a.txt", [0x93, 0xFA, 0x96, 0x7B, 0x8C, 0xEA, 0x82, 0xCC, 0x0D, 0x0A]);
  await setText("改过\n");
  await run(() => persist());
  await load(false);
  assert.deepEqual(await run(() => [cur.ta.value, cur.saved, cur.encoding, cur.eol, cur.mod, cur.name]), ["改过\n", "日本語の\n", "shift_jis", "\r\n", true, "a.txt"]);
});

page("同时打开两个窗口时，各自未保存的内容都不会丢失", async () => {
  const texts = () => store.get("session").tabs.map(t => t.text).sort().join();
  // 两个窗口可能在不同的进程中，写入的内容要稍后才能在另一边读到
  const settle = async (...expected) => {
    for (const r of [run, other]) {
      let got;
      for (let k = 0; k < 100 && got !== expected.sort().join(); k++) { got = await r(texts); if (k) await sleep(50); }
      assert.equal(got, expected.join());
    }
  };
  await setText("共同的草稿");
  await run(() => persist());
  const other = await openWindow();     // 恢复出同一份草稿
  assert.equal(await other(() => cur.ta.value), "共同的草稿");
  await other(() => { cur.ta.value = "窗口二改过"; onInput(cur); newTab().ta.value = "窗口二新建"; persist(); });
  await settle("窗口二改过", "窗口二新建");
  for (let k = 0; k < 2; k++) {
    await run(() => persist());         // 这边没有改动，不能把旧内容写回去
    await settle("窗口二改过", "窗口二新建");
  }
  await setText("窗口一改过");          // 两边都改了同一份草稿：两份都保留
  for (const r of [run, other, run, other]) { await r(() => persist()); await settle("窗口一改过", "窗口二改过", "窗口二新建"); }
  await other(() => { const t = tabs.find(t => t.ta.value === "窗口二新建"); t.ta.value = ""; return closeTab(t).then(persist); });
  await settle("窗口一改过", "窗口二改过");   // 在自己的窗口里关闭的标签不再保留
  await run(() => persist());
  await settle("窗口一改过", "窗口二改过");
  await run(() => { store.set("session", { tabs: [], active: 0 }); });   // 相当于这边没读到对方的草稿就写入
  await run(() => persist());
  await settle("窗口一改过", "窗口二改过");   // 对方发现草稿不见了，会重新存一次
  await other.close();
  await load(false);
  assert.deepEqual(await run(() => tabs.map(t => [t.ta.value, t.mod]).sort()), [["窗口一改过", true], ["窗口二改过", true]].sort());
});

page("设置损坏时使用默认值", async () => {
  for (const bad of ['{"fontSize":"x","tabWidth":0,"theme":5,"defaultEncoding":"constructor","defaultEol":"z","lineNumbers":"no"}', "null", "[1]", '"s"', '{"fontSize":1e9,"tabWidth":null,"defaultEncoding":null}']) {
    await run(b => { localStorage.setItem("hana:settings", b); localStorage.removeItem("hana:session"); persist = () => true; }, bad);
    await load(false);
    assert.deepEqual(await run(() => [S.fontSize, S.tabWidth, S.theme, S.defaultEncoding, S.defaultEol, S.lineNumbers, cur.encoding]),
      [14, 4, "dark", "utf-8", "\r\n", true, "utf-8"], bad);
  }
  await run(() => { localStorage.setItem("hana:settings", '{"fontSize":20,"theme":"light","tabWidth":99}'); });
  await load(false);
  assert.deepEqual(await run(() => [S.fontSize, S.theme, S.tabWidth]), [20, "light", 4]);
});

page("草稿损坏时照常启动", async () => {
  for (const bad of ["{", "5", '{"tabs":[1,{"text":5},{"text":"ok","name":{"x":1},"encoding":"zz","eol":9}],"active":99}', '{"tabs":[{"text":"a","encoding":"constructor","eol":"toString"}]}', '{"tabs":[null]}', '{"tabs":[{"text":"a"}],"active":"x"}', '{"tabs":[{"text":"a"},{"text":"b"}],"active":0.5}']) {
    await run(b => { localStorage.setItem("hana:session", b); persist = () => true; }, bad);
    await load(false);
    const s = await state();
    assert.ok(s.n >= 1 && ["utf-8", "\r\n"].join() === [s.enc, s.eol].join(), bad);
  }
});

page("放不下时优先保留未保存的内容，仍放不下时给出提示", async () => {
  await openBytes("big.txt", Buffer.from("x".repeat(3900000)));
  await run(() => { newTab(); return true; });
  await setText("重要草稿".repeat(50000));
  assert.equal(await run(() => persist()), true);
  assert.deepEqual(await run(() => store.get("session").tabs.map(t => t.text.length)), [200000]);
  await run(() => { newTab(); cur.ta.value = "y".repeat(4500000); onInput(cur); });
  assert.equal(await run(() => persist()), false);
  assert.deepEqual(await run(() => store.get("session").tabs.map(t => t.text.length)), [200000]);
  assert.match(await run(() => document.body.innerText), /浏览器无法自动保留/);
  assert.equal(await run(() => { const e = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented; }), true);
});

page("真实按键：查找、F3 往返、Escape", async () => {
  await setText("foo bar\nfoo\nFoo");
  await run(() => cur.ta.focus());
  await key("f", { ctrl: true });
  await type("foo");
  await sleep(300);
  assert.deepEqual((await state()).sel, [0, 3]);
  await key("Enter");
  assert.deepEqual((await state()).sel, [8, 11]);
  await key("F3");
  assert.deepEqual((await state()).sel, [12, 15]);
  await key("F3", { shift: true });
  assert.deepEqual((await state()).sel, [8, 11]);
  await key("Escape");
  await run(() => { cur.ta.focus(); cur.ta.setSelectionRange(0, 0); });
  await type("新内容 ");             // 关闭查找栏后修改，再按 F3 时位置要重新计算
  await key("F3");
  assert.deepEqual((await state()).sel, [4, 7]);
});

page("替换：分组、$10、零宽匹配、撤销", async () => {
  const replaced = async (text, pattern, repl, opt = { regex: true }) => {
    await setText(text); await find(pattern, opt, repl); await run(() => replaceAll()); return (await state()).text;
  };
  assert.equal(await replaced("ab cd", "(\\w)(\\w)", "$2$1"), "ba dc");
  assert.equal(await replaced("ab", "(a)", "$10$&"), "a0ab");
  assert.equal(await replaced("a\nb", "^", "> "), "> a\n> b");
  assert.equal(await replaced("a.b", ".", "$1", {}), "a$1b");
  assert.equal(await replaced("price", "(?<=pr)i", "X"), "prXce");
  await run(() => { cur.ta.focus(); document.execCommand("undo"); });
  assert.equal((await state()).text, "price");
});

page("可以匹配空位置的表达式：表情符号之后的内容也能找到", async () => {
  await setText("😀 xx y x");
  await find("x*", { regex: true });
  const t = Date.now();
  await run(() => findNext());
  assert.deepEqual([await run(() => F.starts), await run(() => $("#fCount").textContent)], [[3, 8], "1 / 2"]);
  assert.ok(Date.now() - t < 3000);
});

page("等待保存期间标签已被关闭，不会误关其他标签", async () => {
  await run(() => { saveBlob = name => new Promise(r => { window.finish = () => r(name); }); });
  await openBytes("a.txt", Buffer.from("a"));
  await setText("a!");
  await openBytes("b.txt", Buffer.from("b"));
  await run(() => { window.r = closeTab(tabs[0]); return true; });
  await click("保存");
  await until(() => !!window.finish);
  await run(() => { window.r2 = closeTab(tabs[0]); return true; });
  await click("不保存");
  await run(() => window.r2);
  await run(() => { window.finish(); return window.r; });
  assert.deepEqual(await run(() => tabs.map(t => t.name)), ["b.txt"]);
});

page("逐个替换", async () => {
  await setText("a1 a2 a3");
  await find("a(\\d)", { regex: true }, "<$1>");
  await run(() => replaceOne());
  assert.deepEqual((await state()).sel, [0, 2]);
  await run(() => replaceOne());
  await run(() => replaceOne());
  assert.deepEqual([(await state()).text, (await state()).sel], ["<1> <2> a3", [8, 10]]);
});

page("仅在选区内替换：查找移动选区后仍然有效", async () => {
  for (const [text, a, b, expected] of [["x\nx\nx\nx", 2, 5, "x\nyy\nyy\nx"], ["x\nx\nx", 0, 3, "yy\nyy\nx"]]) {
    await setText(text, a, b);
    await run(() => openFind(true));
    await find("x", { insel: true }, "yy");
    await run(() => findNext());
    await run(() => replaceAll());
    assert.equal((await state()).text, expected);
    await run(() => closeFind());
  }
  await setText("x x", 0, 0);
  await find("x", { insel: true }, "y");
  await run(() => replaceAll());
  assert.equal((await state()).text, "x x");
});

page("选区内全部替换时，边缘的匹配也要看选区之外的文字", async () => {
  for (const [text, a, b, pattern, repl, opt, expected] of [
    ["concat cat cat", 3, 10, "cat", "X", { word: true }, "concat X cat"], ["cats cat", 0, 3, "cat", "X", { word: true }, "cats cat"],
    ["ab ab", 1, 5, "^b", "X", { regex: true }, "ab ab"], ["ab ab", 1, 5, "(?<=a)(b)", "$1X", { regex: true }, "abX abX"],
    ["a\nb\nc", 0, 4, "^", "> ", { regex: true }, "> a\n> b\nc"], ["a \nb \n\n\nc", 0, 6, "\\s+$", "", { regex: true }, "a\nb\n\nc"],
    ["😀x😀x x", 0, 6, "x", "😀y", {}, "😀😀y😀😀y x"]]) {
    await setText(text);
    await find(pattern, { insel: true, ...opt }, repl);
    await run((a, b) => { F.foundSel = null; cur.ta.setSelectionRange(a, b); return replaceAll(); }, a, b);
    assert.equal((await state()).text, expected, pattern);
    await run(() => closeFind());
  }
});

page("无效的正则和灾难性回溯不会卡死页面", async () => {
  await setText("a".repeat(40) + "!");
  await find("(", { regex: true });
  await run(() => findNext());
  assert.match(await run(() => $("#fCount").textContent), /正则有误/);
  await find("(a+)+$", { regex: true }, "b");
  const t = Date.now();
  await run(() => findNext());
  await run(() => replaceAll());
  assert.ok(Date.now() - t < 9000);
  assert.match(await run(() => $("#fCount").textContent), /匹配超时/);
  assert.equal((await state()).text, "a".repeat(40) + "!");
  // 检查一个表达式期间改成另一个会卡死的表达式
  await run(async () => { fIn.value = "(b+)+$"; const p = findNext(); fIn.value = "(a+)+$"; await p; });
});

page("恶意的文件名和内容不会作为 HTML 执行", async () => {
  const evil = `<img src=x onerror="window.hacked=1"><script>window.hacked=1</script>"'&`;
  await openBytes(evil + ".txt", Buffer.from(evil + "\n" + evil));
  await openBytes(evil + "2.txt", Buffer.from(evil + "\n<b>x</b>"));
  await find("<img");
  await run(() => findNext());
  await run(() => openDiffDialog());
  await sleep(300);
  await run(() => { closeDiff(); tabMenu(cur, cur.el); });
  await run(() => { closeMenu(); setEol("\r\n"); closeTab(cur); return true; });
  await dialogText();
  await click("取消");
  await run(() => persist());
  await load(false);
  await sleep(200);
  assert.deepEqual(await run(() => [window.hacked ?? null, document.querySelectorAll("img").length, tabs[1].name]), [null, 0, evil + "2.txt"]);
});

page("对比窗口：对齐、导航、忽略选项、末尾换行说明", async () => {
  await openBytes("a.txt", Buffer.from("same\nold\nvalue = 1\nend\n"));
  await openBytes("b.txt", Buffer.from("same\nvalue = 2\nend"));
  await run(() => openDiff(srcTab(tabs[0]), srcTab(tabs[1])));
  await sleep(200);
  const d = await run(() => [D.blocks.length, D.notes, D.cur]);
  assert.deepEqual(d.slice(0, 2), [2, ["仅左侧以换行结尾"]]);
  await run(() => { stepBlock(1); stepBlock(1); stepBlock(-1); });
  await captureSave();
  await run(() => exportDiff());
  const out = Buffer.from(await until(() => window.saved[0]?.[1])).toString();
  assert.match(out, /^--- a\/a\.txt\ta\.txt\n\+\+\+ b\/a\.txt\tb\.txt\n@@ -1,4 \+1,3 @@\n/);
  assert.match(out, /\+end\n\\ No newline at end of file\n$/);
});

page("导出的差异沿用左侧文件的换行符和 BOM，补丁工具才能应用", async () => {
  await openBytes("a.csv", Buffer.from("\uFEFF1\r\n2\r\n3"));
  await openBytes("b.csv", Buffer.from("1\nX\n3\n"));
  await openBytes("c.txt", Buffer.from("1"));
  await captureSave();
  const exported = async (a, b) => {
    await run((a, b) => { window.saved = []; openDiff(srcTab(tabs[a]), srcTab(tabs[b])); exportDiff(); }, a, b);
    return Buffer.from(await until(() => window.saved[0]?.[1])).toString().split("\n").slice(2).join("\n");
  };
  assert.equal(await exported(0, 1), "@@ -1,3 +1,3 @@\n \uFEFF1\r\n-2\r\n-3\n\\ No newline at end of file\n+X\r\n+3\r\n");
  assert.equal(await exported(1, 0), "@@ -1,3 +1,3 @@\n 1\n-X\n-3\n+2\n+3\n\\ No newline at end of file\n");
  assert.equal(await exported(2, 1), "@@ -1 +1,3 @@\n-1\n\\ No newline at end of file\n+1\n+X\n+3\n");
});

page("文本转换", async () => {
  await setText("abc\td", 0, 5);
  await run(() => transform((s, p) => expandTabs(s, 4, p)));
  assert.equal((await state()).text, "abc d");
  await setText("a  \nb\t");
  await run(() => trimTrailing());
  assert.equal((await state()).text, "a\nb");
});

page("全部菜单都能打开", async () => {
  const n = await run(() => { let n = 0; for (const b of document.querySelectorAll("#menubar button, .mb, [data-menu]")) { b.click(); if (menuEl) { n++; closeMenu(); } } return n; });
  assert.ok(n >= 3, String(n));
});
