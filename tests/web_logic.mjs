// 取出 web/index.html 脚本中不依赖页面的部分（编码、对比算法），在 Node 中运行
import fs from "node:fs";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

export const PAGE = fileURLToPath(new URL("../web/index.html", import.meta.url));
const NAMES = ["detectEncoding", "decodeBytes", "encodeText", "isBinary", "detectEol", "diffOpcodes", "myers", "matchLines",
  "alignBlock", "charSpans", "unifiedDiff", "splitLines", "ENC", "expandTabs", "trimLines", "EncodeError"];

export function scriptOf(html) {
  return html.slice(html.indexOf("<script>") + 8, html.lastIndexOf("</script>"));
}

export function loadLogic() {
  const js = scriptOf(fs.readFileSync(PAGE, "utf8").replace(/\r\n/g, "\n"));
  const part = (from, to) => {
    const a = js.indexOf(from), b = js.indexOf(to, a);
    if (a < 0 || b < 0) throw new Error(`index.html 中找不到 ${a < 0 ? from : to}`);
    return js.slice(a, b);
  };
  const code = part("const lowerBound", "/* ======================================================================\n * 设置与状态")
    + part("const isWide", "function trimTrailing");
  const sandbox = vm.createContext({ TextDecoder, TextEncoder });
  return vm.runInContext(`${code}\n({ ${NAMES.join(", ")} })`, sandbox);
}
