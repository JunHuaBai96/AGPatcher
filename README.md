# AGPatcher

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D6?style=flat-square&logo=windows&logoColor=white)
![License](https://img.shields.io/badge/License-GPLv3-18181B?style=flat-square)
![Version](https://img.shields.io/badge/Version-3.0.0-238636?style=flat-square)

> **简介**：通用补丁工具，同时提供 GUI 与 CLI，用于 **Antigravity** 系列产品（App 2.0、IDE、CLI 与 VS Code 扩展）。基于 Python（`tkinter` + `Pillow`）编写，支持自动检测目标组件、修改前自动生成 `.bak` 备份、一键还原、面向自动化的 JSON 输出，以及通过 GitHub Releases 进行带 SHA-256 校验的自更新。

本项目 fork 自 [florichdev/AGPatcher](https://github.com/florichdev/AGPatcher)，当前发布版本 3.0.0。工具会自动查找已安装的组件，修改前创建备份，并支持安全回滚。

---

## 支持的产品

| 产品 | 目标组件 | 版本 |
|---|---|---|
| **Antigravity App (2.0)** | `language_server` | `2.0` / `2.40+` / `2.41+` |
| **Antigravity IDE** | `main.js` + 内置 `agy.exe` + 加载器 | `2.10.0+` |
| **Antigravity CLI** | `agy` / `antigravity` | `1.5.31+` |
| **VS Code 扩展** | `extension.js` + `agy` | 最新版本 |

---

## GUI 界面特性

- **暗色主题**：GitHub Dark 风格（`#0F1117` / `#161B22`），`Montserrat` 字体 + Font Awesome 图标。
- **自动搜索与手动选择路径**：显示每个产品的状态（`已打补丁`、`未打补丁`、`部分应用`、`未找到`），并可手动选择文件夹/文件。
- **一键打补丁与还原**：可对所有找到的产品或选择性应用补丁，并支持从备份完整恢复。
- **自动更新**：内置通过 GitHub Releases 检查新版本（指向 `JunHuaBai96/AGPatcher`），下载前校验 SHA-256。
- **与 Google 最新版本对齐**：检查 `antigravity.google/docs/changelog/`。

---

## 安装与运行

### 1. 现成 EXE（推荐）
从 [Releases](https://github.com/JunHuaBai96/AGPatcher/releases) 下载 `AGPatch-3.0.0-Windows-x64.exe`，并以管理员身份运行（当目标文件位于受保护的系统目录时需要）。

### 2. 从源码运行
需要 **Python 3.10+** 和 `Pillow`（GUI 依赖）：

```bash
git clone https://github.com/JunHuaBai96/AGPatcher.git
cd AGPatcher
pip install pillow
python -m ag_patcher
```

### 3. 自行构建 `dist/AGPatcher.exe`
需要 `PyInstaller`（`pip install pyinstaller pillow`）：

```powershell
.\build_exe.ps1
```

生成的可执行文件位于 `dist/AGPatcher.exe`。

---

## CLI 模式与参数

不带参数运行时打开图形界面。控制台模式可用命令和参数：

```bash
# 交互式控制台菜单
python -m ag_patcher --cli

# 检查所有产品状态
python -m ag_patcher check

# 对所有找到的产品应用补丁
python -m ag_patcher patch

# 从备份恢复原始文件
python -m ag_patcher restore
```

附加参数：
- `--target {ide,manager,cli,vscode}` — 指定具体产品，而非检查全部。
- `--path "<路径>"` — 手动指定文件或安装目录路径。
- `--json` — 以 JSON 格式输出结果（便于脚本与 CI 使用）。

JSON 单点检查示例：
```bash
python -m ag_patcher check --target ide --json
```

---

## 测试

```bash
python -m unittest discover -s tests -v
```

---

## 许可证

本项目基于 **GNU GPL v3.0** 发布 — 详见 [LICENSE](LICENSE)。

---

## 支持项目

如果这个工具对你有帮助：
- **USDT (TON):** `UQDpgPWBsoRrKDh8IYR0Y3G1KkPkhQ6aXCGeJMO9wjojchkB`
- **USDT (TRC20):** `TULPxAHKiPVCijoh2KvbAgj5HToX3z7Z6M`
