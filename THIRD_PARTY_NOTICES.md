# 第三方组件声明 / Third-Party Notices

本项目的源代码以 MIT 许可证发布（见 `LICENSE`）。本文件列出项目**分发**（打包发布）时随附的第三方组件、其许可证类型与版权归属。

所有第三方组件均按其**原有许可证**分发，本项目不对其进行任何再许可。完整许可证文本与版权声明保留在 `licenses/` 目录及相应组件源码中。

---

## 1. 运行时与界面组件

### 1.1 PySide6 / Qt for Python

| 项目 | 内容 |
| --- | --- |
| 组件 | PySide6（Qt for Python）及其依赖的 Qt 运行库 |
| 许可证 | **GNU Lesser General Public License v3 (LGPL-3.0)** |
| 版权 | Copyright (C) The Qt Company Ltd. |
| 用途 | 提供启动器的图形界面（窗口、控件、绘图、SVG 渲染） |
| 分发形式 | 通过 PyInstaller **onedir** 分发未修改的 PySide6/Qt 动态库（`_internal/PySide6/*.dll`） |
| 许可文本 | `licenses/PySide6/LICENSE`；完整 **LGPL-3.0** 见 `licenses/LGPL-3.0.txt`，其引用的 **GPL-3.0** 见 `licenses/GPL-3.0.txt` |

说明：本项目选择 LGPLv3 许可选项，以**动态链接**方式使用 PySide6/Qt 库，且未修改其源代码。依据 LGPLv3，用户有权替换这些库。自 2.1.14 起 Windows 发布包为 **onedir** 目录：Qt 动态库作为独立文件位于 `_internal/PySide6/`，用户可直接替换为兼容的 Qt 版本；也可修改源码后按仓库构建文档重新构建。本项目源代码（MIT）完全开放，允许并鼓励此类修改。

### 1.2 Python 运行时

| 项目 | 内容 |
| --- | --- |
| 组件 | CPython 解释器（打包时嵌入） |
| 许可证 | **Python Software Foundation License (PSF-2.0)** |
| 版权 | Copyright (c) Python Software Foundation |
| 用途 | 运行启动器应用层代码 |

### 1.3 PyInstaller bootloader

| 项目 | 内容 |
| --- | --- |
| 组件 | PyInstaller 打包引导器（bootloader） |
| 许可证 | **GPL-2.0-or-later + PyInstaller Bootloader Exception** |
| 版权 | Copyright (c) PyInstaller Development Team；Copyright (c) Giovanni Bajo |
| 用途 | 引导打包后的 Python 应用，本身不修改应用源码许可证 |
| 许可文本 | `licenses/PyInstaller/COPYING.txt` |

---

## 2. 网络与联机组件

### 2.1 EasyTier

| 项目 | 内容 |
| --- | --- |
| 组件 | EasyTier（`easytier-core.exe`、`easytier-cli.exe`、`wintun.dll`、WinDivert） |
| 许可证 | **Apache License 2.0** |
| 版权 | Copyright (c) The EasyTier Authors |
| 用途 | 提供 P2P 虚拟局域网能力，实现启动器内置联机功能 |
| 分发形式 | 以**未经修改**的原始二进制文件形式随包分发（位于 `tools/easytier/`） |
| 许可文本 | `licenses/EasyTier/` |

说明：本项目未修改 EasyTier 的二进制文件，仅作为独立进程调用。原始版权、专利、商标与免责声明均予保留。EasyTier 及其依赖（Wintun、WinDivert）各自适用其自身许可证，详见其官方仓库。

---

## 3. C++ 内核依赖

C++ 内核（`mc_core.exe`）以静态链接方式构建，分发时仅依赖 Windows 系统 DLL。

### 3.1 libcurl

| 项目 | 内容 |
| --- | --- |
| 组件 | libcurl 8.11.x（TLS 后端：Windows Schannel） |
| 许可证 | **curl License**（MIT/X 派生） |
| 版权 | Copyright (c) Daniel Stenberg and curl contributors |
| 用途 | HTTP/HTTPS 下载（版本清单、资源、库文件） |
| 许可文本 | `third_party/curl-8.11.0/COPYING` |

### 3.2 OpenSSL

| 项目 | 内容 |
| --- | --- |
| 组件 | OpenSSL 3.x |
| 许可证 | **Apache License 2.0** |
| 版权 | Copyright (c) The OpenSSL Project Authors |
| 用途 | 加密、哈希（SHA-1/SHA-256 校验）与 TLS 支持 |
| 许可文本 | 见 OpenSSL 官方发行包，或系统工具链中的 `LICENSE.txt` |

### 3.3 nlohmann/json

| 项目 | 内容 |
| --- | --- |
| 组件 | nlohmann/json v3.11.3（单头文件） |
| 许可证 | **MIT License** |
| 版权 | Copyright (c) Niels Lohmann |
| 用途 | C++ 内核中的 JSON 解析与序列化 |
| 许可文本 | `third_party/json.hpp`（文件头部包含完整 MIT 声明） |

### 3.4 Windows SDK / 系统库

C++ 内核链接 Windows 系统库（`kernel32`、`advapi32`、`shell32`、`user32` 等）及 MinGW-w64 运行库。这些组件随 Windows 或工具链分发，适用其各自许可条款，不在本项目的再分发范围内。

---

## 4. 内容与数据来源

本项目自身不分发任何游戏内容。运行时可能访问以下**官方或公开**服务，其数据与服务条款由各自运营方负责：

| 服务 | 用途 | 条款归属 |
| --- | --- | --- |
| `piston-meta.mojang.com` / Mojang 资源 CDN | 版本清单、客户端、资源文件 | Mojang / Microsoft |
| `api.adoptium.net` | 下载 Temurin Java 运行时 | Eclipse Adoptium |
| `api.modrinth.com` | 模组搜索、版本与下载 | Modrinth |
| `meta.fabricmc.net` | Fabric 加载器元数据 | FabricMC |
| EasyTier 公共节点 | 联机中转 | The EasyTier Authors 及节点提供者 |

---

## 5. 合规声明

- 本项目**不包含**任何 Minecraft 游戏本体文件、官方美术资源或账号凭证。
- 本项目**不重新许可**任何第三方组件。各组件许可证的效力优先于本项目自身的 MIT 许可证（就对应组件而言）。
- 若您是某个组件的权利人，认为本项目的分发方式不符合其许可证要求，请通过仓库 Issue 联系，我们会在核实后及时调整或移除相关内容。

---

## English Summary

This project's own source code is licensed under MIT (see `LICENSE`). The distributed builds bundle the following third-party components, each under its own license and copyright, reproduced here with the full texts kept in `licenses/`:

- **PySide6 / Qt for Python** — LGPL-3.0 — Copyright (C) The Qt Company Ltd. Used as dynamically linked, unmodified runtime libraries; users may replace them.
- **PyInstaller bootloader** — GPL-2.0-or-later with Bootloader Exception — Copyright (c) PyInstaller Development Team.
- **EasyTier** — Apache-2.0 — Copyright (c) The EasyTier Authors. Shipped as unmodified binaries under `tools/easytier/`.
- **libcurl** — curl License — Copyright (c) Daniel Stenberg and contributors.
- **OpenSSL** — Apache-2.0 — Copyright (c) The OpenSSL Project Authors.
- **nlohmann/json** — MIT — Copyright (c) Niels Lohmann.
- **CPython** — PSF-2.0 — Copyright (c) Python Software Foundation.

No third-party component is relicensed by this project; where a third-party license conflicts with MIT, the third-party license prevails for that component.

The full LGPL-3.0, GPL-3.0 and Apache-2.0 license texts are in `licenses/LGPL-3.0.txt`, `licenses/GPL-3.0.txt` and `licenses/Apache-2.0.txt`.
