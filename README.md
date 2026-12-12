# Hana Editor

一个类似サクラエディタ的轻量文本编辑器，带左右并排的文件对比功能。
提供三种形式：

- **Windows 安装包**：`HanaEditor-Setup-1.1.exe`，不需要 Python，可添加右键菜单「用 Hana Editor 打开」
- **源码运行**：纯 Python + Tkinter，不需要任何第三方库
- **网页版**：单个 `web/index.html`，用浏览器直接打开；文件只在浏览器内处理，不会上传

默认深色主题，可在右上角的太阳 / 月亮图标切换为浅色主题。

## 安装包

双击 `HanaEditor-Setup-1.1.exe` 安装。可选择只为当前用户安装（不需要管理员权限），可选：

- 桌面快捷方式
- 文件右键菜单「用 Hana Editor 打开」
- 「发送到」菜单：用编辑器打开 / 文件对比（选中 2 个文件发送即可对比）

开始菜单中有「Hana Editor」和「Hana 文件对比」两个入口。卸载请在 Windows「应用」中进行。
设置保存在 `%APPDATA%\HanaEditor\settings.json`。

### 自己生成安装包

需要 Python 3.10+、PyInstaller 和 Inno Setup 6：

```powershell
pip install --user pyinstaller
```

```powershell
winget install --id JRSoftware.InnoSetup --scope user
```

```powershell
powershell -ExecutionPolicy Bypass -File .\installer\build.ps1
```

生成的文件在 `dist\HanaEditor-Setup-1.1.exe`，独立运行版在 `dist\HanaEditor\`。

## 源码运行

- 双击 `HanaEditor.bat`，或把文件拖到 `HanaEditor.bat` 上直接打开
- 把两个文件一起拖到 `HanaDiff.bat` 上，直接进入对比
- 命令行：

```powershell
python main.py 文件1.txt 文件2.log
```

```powershell
python main.py --diff 旧版本.txt 新版本.txt
```

需要 Python 3.10 以上（自带 Tkinter）。

## 网页版

用浏览器打开 `web/index.html` 即可（也可以发布为网页）。功能与桌面版基本相同：

- 多标签、编码自动识别、按指定编码和换行符保存
- 即时查找 / 替换（JavaScript 正则语法，用 `$1` 引用分组）、跳转到行、行号、全角空格标记
- 左右并排的文件对比、行内差异高亮、导出 unified diff
- 把文件拖进页面即可打开；在对比视图中拖入 2 个文件直接对比
- 未保存的标签会保存在浏览器里，刷新页面后自动恢复

浏览器的部分快捷键无法占用，所以网页版用 Alt+N 新建、Alt+W 关闭标签、Alt+PgDn / Alt+PgUp 切换标签。

## 编辑器功能

- 多标签；中键点击标签关闭，右键标签有更多操作
- 自动识别编码：UTF-8 / UTF-8 (BOM) / Shift_JIS / EUC-JP / JIS / UTF-16 / GB18030 / Big5
  - 识别错了可以用「文件 → 用指定编码重新打开」
  - 点击状态栏上的编码或换行符，可以切换保存时使用的编码 / 换行符
- 行号（点击行号选中整行）、高亮当前行、标出全角空格
- 状态栏显示行 / 列、光标处字符的 Unicode 码位、选中字数
- 浮动查找栏（Ctrl+F）：输入时即时高亮所有匹配，显示「第几个 / 共几个」
  - 区分大小写（Aa）、全字匹配（ab）、正则表达式（.*）
  - 展开后可替换，可仅在选区内替换
  - 在查找框中按 ↑ / ↓ 调出历史记录
- 回车自动缩进、插入 / 覆盖模式（Insert 键，桌面版）
- 转换：大小写、全角 ⇔ 半角英数、制表符转空格、删除行尾空白
- 文件被其他程序修改时提示重新加载（桌面版）

## 文件对比

「工具 → 文件对比」（Ctrl+Shift+D）：

- 左右并排显示，自动插入空行让两边对齐，滚动同步
- 颜色区分：修改的行、行内不同的文字、仅左侧有、仅右侧有
- 右侧的缩略图显示所有差异的位置，点击即可跳转
- F8 / Shift+F8 或 Alt+↓ / Alt+↑ 在差异之间跳转
- 可忽略空白、忽略大小写
- 可以直接对比编辑器里尚未保存的内容（「与保存的版本对比」「与其他标签对比」）

## 快捷键（桌面版）

| 按键 | 功能 |
|---|---|
| Ctrl+N / Ctrl+O / Ctrl+S | 新建 / 打开 / 保存 |
| Ctrl+Shift+S | 另存为 |
| Ctrl+W | 关闭标签 |
| Ctrl+Tab | 切换标签 |
| Ctrl+F / F3 / Shift+F3 | 查找 / 下一个 / 上一个 |
| Ctrl+R（或 Ctrl+H） | 替换 |
| Ctrl+G（或 Ctrl+J） | 跳转到行 |
| Esc | 关闭查找栏 |
| Ctrl+滚轮、Ctrl+加号 / 减号、Ctrl+0 | 字体放大 / 缩小 / 恢复 |
| Ctrl+Shift+D | 文件对比 |

## 文件说明

| 文件 | 内容 |
|---|---|
| `main.py` | 编辑器主程序 |
| `diffview.py` | 文件对比窗口 |
| `ui.py` | 主题、图标按钮、标签栏等界面组件 |
| `common.py` | 配色与共用函数 |
| `textio.py` | 编码 / 换行符识别与读写 |
| `dnd.py` | Windows 文件拖放 |
| `web/index.html` | 网页版（单文件） |
| `installer/` | 图标生成、PyInstaller / Inno Setup 打包脚本 |
