# CoreNextLauncher 2.1.14 — 阶段 0：基线冻结与失败测试

日期：2026-12-26
基线代码：`45b0cd4`（2.0.12 线上发布后的 main）
工作分支：`release/2.1.14`（本地）
基线 tag：`baseline-2.1.14` → `45b0cd4`
本阶段原则：**不改产品行为**，只冻结基线、记录测量、写会红的回归测试。

---

## 1. 本阶段已完成

- 从 `45b0cd4` 创建 `release/2.1.14` 分支并打 `baseline-2.1.14` tag。
- 记录源代码、现存发行物、许可证、离屏 GUI 内存/构建时间基线：
  [baseline_2_1_14.json](baseline_2_1_14.json)（由 `tools/dev/baseline_2_1_14.py` 生成）。
- 新增 **2.1.14 已知缺口红灯测试**：`tests/test_2_1_14_known_gaps.py`。
  在 2.0.12 代码上结果是 **12/13 FAIL**，这是阶段 0 的预期状态；它不是产品回归，也不是已修复声明。
- 保留现有全部回归：`selftest.py`、`test_sentinel_fix.py`、`test_regression_2_0_12.py`、`test_multiplayer.py`、`test_launch_smoke.py`、`cnl_guard_test.exe` 继续全绿。
- 本阶段**没有**修改任何 `launcher/`、`src/`、`CoreNextLauncher.spec`、`main.py` 产品源码；没有提升版本号（仍是 2.0.12，阶段 1 才升 2.1.14）；未推送远端。

---

## 2. 基线测量（2.0.12 / 45b0cd4，Windows 11）

测量环境：Python 3.14.6，PySide6 6.12.0，PyInstaller 6.22.3，Windows-11-10.0.26200。

| 指标 | 基线值 |
|---|---|
| 源码文件数（`launcher/` + `main.py` + `src/`） | 102 |
| 源码行数（含 `.py`/C++ 头文件，非生成物） | 29,556 |
| 当前发行文件 `dist/CoreNextLauncher.exe` | 66,099,004 B / SHA-256 `c112655c…f095`（onefile） |
| `dist/CoreNextLauncher_2.0.12_Fix.zip` | 65,775,058 B / SHA-256 `aa8514ce…1f9b` |
| onedir `_internal` 是否已存在 | 否（当前唯一发布物是 onefile） |
| 离屏 HTML/Tiffany GUI 构建耗时（含首次 `show`） | 2.148 s |
| 版本扫描就绪时间（离屏、单个临时版本） | 2.962 s |
| 构造前 / 空闲稳定后进程 WorkingSet | 66.3 MB → 105.2 MB（同一进程，离屏源码；非打包 exe 的启动 RSS） |
| 主 Tab 数 / 临时版本库载入数 | 7 / 1 |
| 顶层完整许可证 | `licenses/LGPL-3.0.txt`、`GPL-3.0.txt`、`Apache-2.0.txt` 均不存在；只有 `licenses/PySide6/LICENSE`、`licenses/EasyTier/LICENSE` |
| 仓库根 LICENSE | **MIT**（与“协议继续 LGPLv3”的目标不一致，待拍板） |

> 内存与启动时间是同一脚本、同一 offscreen 配置下的**源码对照基线**，用于后续阶段同条件复测；它不是对用户机器冷启动的承诺，也不能直接和打包 exe 的数值混比。阶段 1 做 onedir 后可以在 `Baseline/After` 里分别记录“源码构建耗时”和“打包 exe 冷启动/内存”。

复现命令：

```powershell
cd D:\dev\CoreLauncher
$py = "C:\Users\13982\AppData\Local\Python\bin\python.exe"
$env:QT_QPA_PLATFORM = "offscreen"
& $py -B tools/dev/baseline_2_1_14.py
```

---

## 3. 红灯基线：2.1.14 已知缺口测试

运行：

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
& $py -B tests/test_2_1_14_known_gaps.py
# 当前预期 exit 1：RED BASELINE: 12/13 checks failing (expected on 2.0.12)
```

当前 12 个失败项都是**阶段 1/2/4 的待修条目**，不是 2.0.12 必须立即热修的问题：

| 分组 | 失败项 | 归属阶段 |
|---|---|---|
| 版本 | `APP_VERSION` 仍 2.0.12（目标 2.1.14） | 阶段 1 |
| 打包 | 当前 spec 仍是 onefile，没有 `COLLECT(...) + exclude_binaries=True` | 阶段 1 |
| 法律 | 缺 `licenses/LGPL-3.0.txt`、`GPL-3.0.txt`、`Apache-2.0.txt` | 阶段 4 |
| 内存 | `recommend_memory(2048)` 推荐 Xmx=2048，没给系统留余量；`recommend_memory(1024)` 也推 2048（硬下限把 1 GiB 机器顶爆） | 阶段 1 |
| 时光机 | `cnl_death` 事件直接 `_offer_rollback()`，没有先走强制快照 | 阶段 1 |
| 时光机 | 强制快照抛异常时仍自动 `_offer_rollback()`；虽然有 warn 日志，但不满足“备份成功才弹回滚” | 阶段 1 |
| 进程冻结 | `OpenProcess` / `CreateToolhelp32Snapshot` 的 ctypes 没有声明 `HANDLE` 的 restype/argtypes（当前是 `ctypes.c_long`、`argtypes=None`，64 位句柄存在截断风险） | 阶段 1 |

唯一通过的检查是“强制快照失败仍写日志”（`warn`），但弹出回滚顺序检查仍是红的。

### 3.1 进程冻结：不要过早宣称根因

静态审查发现 `process_guard.py` 的 Win32 原型声明不完整（默认 `c_long` 返回 32 位、缺少 argtypes）。**但在本机 2026-12-26 用一个无害的 `ping.exe` 子进程做了功能探针：`suspend_targets(['ping.exe'])` 返回 PID，PowerShell 查线程 `WaitReason=Suspended`；`resume_pids` 后线程恢复到 `ExecutionDelay/EventPairLow`，证明当前 64 位 Python 下基础路径至少能成功。**

因此目前只能判定：
- ctypes ABI 声明不全是真实风险/需要修的隐患；
- **“用户报告的进程冻结失效”尚未复现成单一根因**，阶段 1 必须继续查：启动器真实工作流下配置是否生效、目标名称/空格解析、多进程浏览器、权限、启动失败/关闭时的恢复路径、以及 PyInstaller 冻结环境下的 ctypes 行为；
- 在复现前不会为了“修而有修”去重写整块冻结逻辑。

### 3.2 其他代码审查发现（留作阶段 1 首日复核）

- 物理内存探测：Python `launcher/ui/_common.py:total_physical_memory_mb()` 与 C++ `src/jvm_opts.hpp:total_physical_mem_mb()` 在非 Windows 都直接返回 `8192`，是一硬编码；两边的默认 Xmx/Xms 策略也不一致（Python 建议表 vs C++ auto 公式）。Linux/macOS 要做真内存探测，统一规则。
- 时光机 `_time_machine_tick()` 有 `_time_machine_busy`，但 `_force_backup_then_offer()` 不复用它；定时快照与崩溃/死亡强制快照可能并发滚动 slot。`snapshot()` 目前异常会抛到 Task，但单文件 OSError 是 `continue` 静默跳过，且 manifest 里的 time/bytes 损坏时没有统一清洗路径。阶段 1 要加单实例串行锁、统一路径解析器和失败结果面 UI。
- `time_machine.snapshot()` 找不到存档返回 `None`、空目录也返回 `None`；调用方要区分“没有快照可做”与“快照失败”，不能都当成功。
- `fast_download.candidate_urls()` 现在是“镜像前缀 + 原 URL 放最后”，`modrinth._download_with_fallback()` 是“原 URL 先、镜像后”。没有本地模拟服务器测试“镜像返回 200 HTML/错误文件/断流后是否回退直连”；“恢复 GitHub 下载”阶段 1 先复现真实失败，再按候选重试与校验失败剔除修，不盲改顺序。
- 当前仓库根 [LICENSE](../../LICENSE) 是 MIT，`THIRD_PARTY_NOTICES.md` 写的是项目 MIT、PySide6 LGPLv3。**修改 LICENSE 前必须得到主公选择（整体 LGPL-3.0 还是保留 MIT）**；阶段 0 只把三种完整许可证文本缺失标记为待办，未擅自改许可。

---

## 4. 阶段 0 出口条件与阶段 1 入口

阶段 0 已完成条件：
- [x] 分支/tag/commit 基线可回滚。
- [x] 基线测量落盘。
- [x] 已有回归全绿（见下）。
- [x] 红灯测试可用且已知预期失败项（12/13，不掩盖）。
- [x] 没有改业务代码，未提升版本号。

阶段 1 第一轮按以下顺序动手（每条不超过 3 次尝试，失败就降级记录）：
1. **进程冻结**：补齐 Win32 ctypes 原型并做“启动器真实配置 → 游戏启动 → 冻结 → 游戏退出 → 解冻”的集成测试；先找到可稳定失败的场景再改。
2. **时光机**：`cnl_death` 改“先强制同步快照成功，再弹回滚”；快照串行锁、统一路径、失败日志+UI；保留 A/B/C 三槽。
3. **内存**：统一 Python/C++ 内存策略，修 `recommend_memory` 低内存下不预留的问题；去掉非 Windows 的 8192 硬编码作为阶段 2 一部分。
4. **GitHub 下载**：用本地 HTTP stub + 实际 GitHub URL 各做一次复现，补候选失败回退测试。
5. **打包减负**：migrate spec 到 onedir、裁 Qt 模块，测启动时间/内存，版本升 2.1.14，全局版本与发布包在阶段 4 收口。
6. **法律文本**：等主公确认项目 LICENSE 后统一补全完整 LGPLv3/GPLv3/Apache-2.0 和 NOTICES。

### 既有回归在阶段 0 分支的状态

2026-12-26 已在 `release/2.1.14` 工作树上重新运行（全部 exit 0）：

- `tests/selftest.py` — ALL CHECKS PASSED
- `tests/test_sentinel_fix.py` — 53/53
- `tests/test_regression_2_0_12.py` — 34/34
- `tests/test_multiplayer.py` — 47/47
- `tests/test_launch_smoke.py` — 10/10
- `build/cnl_guard_test.exe` — 10/10（stop 约 407 ms）

---

## 5. 回滚与交付

- 回到 2.0.12 基线：`git switch main` 或 `git switch release/2.1.14` 后 `git reset --hard 45b0cd4`（或直接基于 tag `v2.0.12` / `baseline-2.1.14` 开新分支）。
- 阶段 0 新文件：`docs/RELEASE_2.1.14.md`、`docs/baseline_2_1_14.json`、`tools/dev/baseline_2_1_14.py`、`tests/test_2_1_14_known_gaps.py`。
- 阶段 0 未推送远端；`main` 仍是 `45b0cd4`。

---

# 阶段 1：Windows 2.1.14 修复与 onedir 打包（已完成）

日期：2026-12-26。起始 commit：`d8bdd4a`（阶段 0）。

## 许可决策

主公确认：**维持项目自身 MIT**；PySide6/Qt 继续按 LGPLv3（不换 PyQt）。已补齐：

- `licenses/LGPL-3.0.txt`（GNU 官方文本，165 行）
- `licenses/GPL-3.0.txt`（LGPLv3 引用的 GPLv3，674 行）
- `licenses/Apache-2.0.txt`（Apache 官网文本，202 行）
- `licenses/PyInstaller/COPYING.txt`（bootloader 的 GPLv2 + Bootloader Exception）
- `THIRD_PARTY_NOTICES.md`：删除 onefile 旧说明，明确 2.1.14 以 **onedir** 动态库分发 Qt，用户可在 `_internal/PySide6/` 直接替换兼容 Qt。

## 改动文件

| 文件 | 改动 |
|---|---|
| `launcher/services/time_machine.py` | 统一 `resolve_game_dir`；进程级 RLock 串行；快照失败抛 `TimeMachineError` 不再静默跳过；清单损坏显式报错；临时文件唯一；换槽失败回滚旧槽；恢复时校验 zip 路径并恢复原 saves |
| `launcher/main_window.py` | 时光机统一从 `_time_machine_game_dir()` 取路径；`cnl_death` 改为先 `_force_backup_then_offer`；强制快照成功后才 `_offer_rollback`；失败写 error 日志并弹出警告，不自动回滚；`_rollback_flow_active` 防重入；进程冻结加入失败/未找到目标/未解冻的显式日志 |
| `launcher/services/jvm.py` | 修低内存推荐：<4 GiB 至少预留 512 MiB 或 25%，1 GiB→Xmx 512，2 GiB→Xmx 1536；4 GiB+ 旧档位保持不变 |
| `launcher/services/process_guard.py` | 声明 `CreateToolhelp32Snapshot`/`Process32FirstW`/`Process32NextW`/`OpenProcess`/`CloseHandle` 的完整 ctypes 原型；`th32DefaultHeapID` 使用 pointer-sized；支持逗号/中文逗号/分号/换行；`suspend_targets`/`resume_pids` 可返回具体失败原因 |
| `launcher/services/fast_download.py` | `download_via()` 改为按候选逐个（镜像+原始 URL）尝试内核，用独立候选临时文件，校验文件非空、非 HTML 错误页；未知命令/候选全失败时用内置下载器再试；内置下载器也拒绝 HTML 错误页；不再让旧目标文件冒充成功 |
| `launcher/constants.py` | 全局版本 `2.0.12` → `2.1.14` |
| `CoreNextLauncher.spec` → `packaging/windows/CoreNextLauncher.spec` | onefile 改 onedir（`exclude_binaries=True` + `COLLECT`）；用 `packaging/qt_filters.py` 裁剪 |
| `packaging/qt_filters.py` | Qt 模块白名单（QtCore/QtGui/QtWidgets/QtSvg）；Qt6 DLL 仅保留 4 个；只保留中文 translations；删 qml/quick/opengl/pdf/network/virtualkeyboard、`opengl32sw.dll`、qpdf/qdirect2d/qminimal 插件 |
| `THIRD_PARTY_NOTICES.md`、`licenses/*` | 如上许可改动 |
| `BUILD.md`、`README.md` | 构建命令与 onedir 输出路径；README 版本号改为 2.1.14 |
| `tests/selftest.py`、`tests/test_regression_2_0_12.py` | 只更新与新版本绑定的固定 fixture（flat newer 用 2.1.15；版本断言 2.1.14） |
| `tests/test_2_1_14_windows_fixes.py`（新） | 46 项 Windows 阶段修复回归 |
| `tests/test_2_1_14_known_gaps.py` | 保留阶段 0 红灯清单，现已 13/13 全绿 |

## 修复要点说明

### 时光机

- 所有入口使用同一 `resolve_game_dir()` 解析路径；UI 的 timer、强制快照、回滚查询、恢复都通过 `_time_machine_game_dir()`。
- `cnl_death` 不再直接弹回滚；它进入 `_force_backup_then_offer()`，先跑 `snapshot(crash=True)`。只有成功返回非空 `SnapshotInfo` 才调用 `_offer_rollback()`。如果 `snapshot` 抛错或无可备份存档，写 error 日志并弹出警告，**不自动弹回滚**。
- 服务层 `_LOCK` 串行快照/回滚；定时快照与死亡强制快照不会同时抢同一个槽。仍保持 A/B/C 三槽。
- 单个存档文件读取失败现在会让整次快照失败（保留旧 manifest/旧槽），不再生成“看似成功”的残缺 zip。manifest 损坏也不再被当成空清单静默忽略。
- 回滚恢复失败时，会把半成品 `saves` 移开并尽量把原 `saves.pre_rollback_*` 换回来；zip 成员路径会校验不能逃出游戏目录。

### 内存推荐（Windows 侧）

- 修 `recommend_memory()`：旧逻辑把 `total` 至少当 2048，再强制 Xmx 至少 2048，导致 1 GiB/2 GiB 机器没有系统预留。
- 结果：1024→Xmx 512 / Xms 128；2048→1536 / 384；4096→2048 / 1024；8192→4096 / 1024；16384→6144 / 1536；32768→8192 / 2048；65536→16384 / 4096。
- C++ auto 与非 Windows 内存探测（硬编码 8192）属于阶段 2 跨平台统一项；本阶段没有声称已改。

### 进程冻结

- 阶段 0 实测过当前 Python 下 ping 子进程能挂起/恢复，因此**没有**把“用户报告的冻结失效”虚构成已知根因。本阶段修的是可验证的结构问题：ctypes 64-bit HANDLE 原型 (13 处失败中的 3 项变绿)、分隔符/换行解析、目标未找到/打开失败/挂起失败/未完全解冻的可见日志，以及失败时不静默。
- 新回归 `test_process_guard_real` 会复制一个唯一命名的 ping.exe 到临时目录运行：验证 `suspend_targets` 返回其 PID、PowerShell 查询线程 `WaitReason=Suspended`、`resume_pids` 后恢复、并经由 `MainWindow._freeze_background/_unfreeze_background` 写入日志。用无害的唯一命名子进程，不碰正在用的浏览器。
- 如仍遇到具体目标无法冻结，阶段 1 日志会给出“未找到目标/打开失败 PID/部分解冻失败”而不是静默；后续需要用户提供的真实目标名和日志定位权限或进程保护问题。

### GitHub 下载

- 找到两个可复现的缺陷：① `download_via()` 只把 `candidates[0]`（通常是 ghfast 镜像）交给 C++ 内核，镜像报错就直接抛错，永远不试后续镜像或原始 GitHub URL；② 下载器不验证 HTML 错误页，镜像 200 HTML 会被当成功文件（且旧目标存在时内核校验可能直接接受旧文件）。
- 已修：每个候选独立临时文件；逐个尝试镜像与原始 URL；HTML/空文件拒绝；失败切下个候选；内核失败再用内置下载器重试；成功才 `os.replace` 到目标。内置 Python 下载器同样做 HTML 校验。
- 本地 HTTP stub 测试：镜像返回 `text/html`、直连返回二进制 → 最终文件为正确二进制，`result["url"]` 为原始 GitHub URL；fake kernel 测试也验证镜像→直连两候选顺序。
- 2026-12-26 实时验证：用新 `download_via` 下载 `https://raw.githubusercontent.com/github/gitignore/main/Python.gitignore`（4728 字节），首个镜像候选成功，`attempts=1`，返回 URL 为该镜像候选（这是预期：首选成功不强行直连）。直连 URL 的 Range 探测此前也验证 206，支持正常下载。

## 打包与实测

新构建命令：

```powershell
python -m PyInstaller packaging/windows/CoreNextLauncher.spec --noconfirm --clean `
  --workpath build/win-2.1.14-work --distpath build/win-2.1.14-dist
```

`--distpath` 特意用 `build/win-2.1.14-dist`，因为开发机 `dist/CoreNextLauncher/` 是已有便携工作区（配置/实例），绝不能用它做新的输出目录。

结果：`build/win-2.1.14-dist/CoreNextLauncher/`（`CoreNextLauncher.exe` + `_internal/`），82 个文件，108.3 MiB；Qt6 DLL 从 13 个（含 Qml/Quick/Pdf/OpenGL/Network/VirtualKeyboard 等）裁到 4 个（Core/Gui/Widgets/Svg）；translations 从 99 个文件裁到 `qt_zh_CN.qm`、`qtbase_zh_CN.qm`。发布 zip：

- `dist/CoreNextLauncher_2.1.14_Windows_x64.zip`（阶段 1 时）：47,098,103 B；当前累计包已由阶段 2 重建，见下一节。
- 对比：2.0.12 onefile exe 66,099,004 B；onedir 目录 108.3 MiB（未 UPX，目录形式体积必然更大；zip 压缩后更小）。

离屏隔离工作区启动（`CORENEXTLAUNCHER_HOME` 临时目录 + `QT_QPA_PLATFORM=offscreen`）对比：

| 指标 | 2.0.12 onefile | 2.1.14 onedir |
|---|---:|---:|
| 从 Popen 到 `config/developer_state.json` 出现 | 2.24 s | 0.57–0.71 s |
| 6 秒后进程数 | 2（outer + payload） | 1 |
| WorkingSet（所有 CoreNextLauncher 进程合计） | 107.6 MiB | 98.2–98.5 MiB |
| PrivateMemory | 67.6 MiB | 66.0–66.7 MiB |

说明：以上是离屏自动化的进程级数据，不是用户机器冷启动时间，也不是窗口绘制完成的精确时间；内存下降约 9 MiB WorkingSet，主要来自 onefile 双进程消失及裁剪 Qt；Private 只降约 1–1.6 MiB，**内存降幅有限，不夸大**。启动到该就绪标志变快（多次测量有波动）。

## 测试结果（2026-12-26 全部在最终源码上重跑）

- `tests/selftest.py` — ALL CHECKS PASSED
- `tests/test_sentinel_fix.py` — 53/53
- `tests/test_regression_2_0_12.py` — 34/34
- `tests/test_multiplayer.py` — 47/47
- `tests/test_launch_smoke.py` — 10/10
- `build/cnl_guard_test.exe` — 10/10
- `tests/test_2_1_14_known_gaps.py` — 13/13（阶段 0 红灯全部转绿）
- `tests/test_2_1_14_windows_fixes.py` — 46/46
- `ruff check`（launcher/tests/packaging/tools/dev/baseline_2_1_14.py） — All checks passed
- 最终 onedir：离屏启动存活 7 秒无崩溃，临时工作区成功创建 `config/instances/kernel/tools` 等；未做真实桌面交互点击和真实游戏启动。

## 已知不支持 / 遗留

- Linux/macOS 仍需阶段 2/3：C++ POSIX 平台层、能力位、非 Windows 的 Java 存档/下载选择、UI 隐藏/置灰、打包均未做；Windows-only 功能在非 Windows 的状态仍未实现（阶段 1 未冒充）。
- 未验证真实游戏启动、真实极限死亡 UDP 链路、真实 GUI 鼠标点击（只做单元/服务级/离屏启动 smoke）。
- 进程冻结原始报告的“失效”场景仍缺用户真实目标名/日志，阶段 1 只修死因未复现时的结构问题和可观测性。
- 版本号已在 `APP_VERSION` 和 README 更新；官网静态页、更新接口、GitHub Release、蓝奏云还没有发布 2.1.14（阶段 4 才统一发布）。
- 未推送远端；本阶段改动待提交到 `release/2.1.14`。

---

# 阶段 2：C++ 平台层 + Python 能力门（已完成；Linux/macOS 尚未实机编译）

日期：2026-12-26。起始 commit：`82abede`（阶段 1）。

## 改动文件

| 文件 | 改动 |
|---|---|
| `src/platform/process.hpp` | 新增平台 spawn 接口：argv 数组、cwd、on_started 回调；返回退出码（POSIX 信号→128+sig） |
| `src/platform/process_win.cpp` | 从 `launch.hpp` 抽出原 `CreateProcessW` + Windows 参数转义 + `PROCESS_INFORMATION` 回调（Windows 行为保持不变） |
| `src/platform/process_posix.cpp` | 新增 `posix_spawnp` + `posix_spawn_file_actions_addchdir_np` + `waitpid`（EINTR 重试）；完全不拼接 shell 命令；**未实机编译** |
| `src/platform/memory.hpp/.cpp` | `memory_win.cpp` = GlobalMemoryStatusEx；`memory_posix.cpp` = Linux sysconf / macOS sysctl `hw.memsize` |
| `src/jvm_opts.hpp` | `total_physical_mem_mb()` 改调平台层；未知时保守回落 4096，不再假报 8192；移除自有 windows.h |
| `src/main.cpp` | 新增 `capabilities` 命令（JSON，与 Python 能力门同名）；guard 的 socket/mem-limit/JVM props 全在 `#ifdef _WIN32` 内，Linux/macOS 不创建死亡 UDP、不注入 CNL 属性 |
| `src/launch.hpp` | 类路径分隔符按平台 `;`/`:`；launcher_version 2.1.14；移除自己的 Windows/POSIX spawn 实现，只使用 platform/process.hpp |
| `src/natives.hpp` | 编译器目标架构 arm64/32/64；Linux→natives-linux/linux-arm64，macOS→natives-macos/macos-arm64（同时保留 legacy natives-osx 回退）；tar 解压改为 argv 式的 `cnl_platform::spawn_and_wait`，不再 std::system 拼命令 |
| `src/install.hpp` | 原生库分类器复用 `native_arch_token/native_classifier_key`，`${arch}` 不再硬编码 "64" |
| `CMakeLists.txt` | WIN32 走原静态 curl/OpenSSL；UNIX/macOS 走系统 FindCURL/OpenSSL + Threads；检测 `posix_spawn_file_actions_addchdir_np`，缺失时配置阶段拒绝构建；新增平台源码 |
| `src/http.hpp`、`launcher/services/net.py` | User-Agent 升至 2.1.14（net.py 带平台名） |
| `launcher/platform/__init__.py`、`capabilities.py` | 新增能力矩阵：Windows/Linux/macOS/未知平台；`supports()`、unsupported 文案、`from_core()` 只允许内核收窄不允许放宽、UnsupportedPlatformError |
| `launcher/platform/runtime.py` | 新增 `kernel_binary_name()`（mc_core.exe / mc_core）、`ensure_executable()`（POSIX chmod +x）、`harden_private_file()`（POSIX 0600） |
| `launcher/platform/win32_process.py` | 从 `process_guard` 抽出的 Windows-only ctypes 实现（只在 os.name=="nt" 导入） |
| `launcher/services/process_guard.py` | 改为跨平台 facade；非 Windows 不 import WinDLL/ntdll，所有操作返回 unsupported 并填 failures，保留 `_kernel32` 别名仅 Windows |
| `launcher/dpapi.py`、`launcher/account.py`、`launcher/secrets.py` | wintypes 仅 Windows 导入；非 Windows dpapi 标志 false，账号/密钥文件写后 chmod 0600（不再在配置里伪称 DPAPI） |
| `launcher/paths.py`、`launcher/core_client.py` | 内核名/部署路径按平台 + chmod；POSIX Popen `start_new_session=True`，kill 用 `os.killpg(SIGKILL)` 杀掉 core+JVM 整个进程组；新增 `CoreClient.capabilities()`；超时/收尾也走 `_terminate_process()` |
| `launcher/main_window.py` | 构造时读取能力矩阵；仅 Windows 添加「联机」Tab；Linux/macOS 启动跳过 Sentinel 注入/移除（有日志）；_freeze_background 在非 Windows 直接返回并记录 unsupported |
| `launcher/ui/settings_page.py` | 接收能力矩阵；非 Windows 隐藏冻结控件并显示「当前平台暂不支持」提示；禁用 Sentinel 勾选/安装/移除按钮且状态条给 unsupported；修正 AI 卡 DPAPI 文案（非 Windows 显示本地受限文件 0600）；直接调用 install/remove 也拒绝 |
| `tests/test_2_1_14_platform_layer.py` | 新增 72 项：矩阵、from_core 收窄、真实 Windows `mc_core capabilities`、runtime 命名、SettingsPage 降级、MainWindow freeze gate、process_guard facade |
| `tests/test_2_1_14_windows_fixes.py` | 冻结 integration dummy 补 capabilities=Windows（测试向前兼容） |
| `BUILD.md` | 明确告警：`setup.py` 内嵌模板已过期，不要运行，否则覆盖 src 新平台层/修复 |

## 能力矩阵落地（Python 与 C++ capabilities 同名）

- Windows：全部 true（含 process_freeze、process_priority、memory_monitor、sentinel_injection、hardcore_death_udp、easytier、dpapi、java_auto_install）。
- Linux/macOS：version_scan、download、java_launch、time_machine、update_check、basic_ui = true；Windows-only 功能全部 false；easytier/dpapi false；**java_auto_install 暂 false**（platform Java runtime 适配留到阶段 3，不虚报已完成）。
- 未知平台：全部 false。
- C++ 真机输出（Windows 2026-12-26）：
  `{"core_version":"2.1.14","os":"windows","arch":"64","process_freeze":true,...,"java_launch":true}`。
- 非 Windows 的 C++ guard 仅通过 `#ifdef _WIN32` 被排除；`capabilities` 对应全 false。

## 构建命令

Windows（本机已实际成功）：

```powershell
cmake -S . -B build -G "MinGW Makefiles" -DCMAKE_BUILD_TYPE=Release
cmake --build build -j 4
python -m PyInstaller packaging/windows/CoreNextLauncher.spec --noconfirm --clean `
  --workpath build/win-2.1.14-work --distpath build/win-2.1.14-dist
```

Linux / macOS（**待阶段 3 实机验证；这台 Windows 没有可用 WSL/Docker，未执行**）：

```bash
# Linux: sudo apt install build-essential cmake ninja-build pkg-config libcurl4-openssl-dev libssl-dev zlib1g-dev
cmake -S . -B build-linux -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build-linux -j
# macOS: brew install cmake ninja pkg-config curl openssl@3
cmake -S . -B build-macos -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_PREFIX_PATH="$(brew --prefix curl);$(brew --prefix openssl@3)" \
  -DOPENSSL_ROOT_DIR="$(brew --prefix openssl@3)"
cmake --build build-macos -j
```

CMake 在 UNIX 会检查 `posix_spawn_file_actions_addchdir_np`；没有该符号（老 glibc）会在配置阶段失败，不会静默用错游戏 cwd。Linux 需 glibc ≥ 2.29，macOS 需 10.15+（待实机确认）。

## 测试结果（2026-12-26，最终源码）

- `build/mc_core.exe` Windows C++ 编译成功（新增 3 个平台 .cpp）。
- `tests/test_2_1_14_platform_layer.py` — **72/72 PASS**（矩阵/降级/真实 Windows capabilities/SettingsPage/freeze gate）。
- 既有全部回归：selftest ALL PASSED；sentinel 53/53；regression 34/34；multiplayer 47/47；launch smoke 10/10；C++ guard 10/10；known-gaps 13/13；windows fixes 46/46。
- `ruff check launcher tests packaging tools/dev/baseline_2_1_14.py` — 全清。
- 2.1.14 onedir 用阶段 2 的新 `mc_core.exe` 重建成功：82 文件，108.3 MiB；离屏启动存活，已部署内核 `capabilities` 输出 core_version 2.1.14。

累计发布 zip（已含阶段 2）：

- `dist/CoreNextLauncher_2.1.14_Windows_x64.zip`：**47,113,195 B**，SHA-256 `efd6c021e44feb6a116fd206360b617a9fa989ae198582fede36a25bb7d598db`
- 相比 2.0.12 zip 65,775,058 B 减少约 28.4%。
- `dist/CoreNextLauncher_2.1.14_Windows_x64.zip.sha256.txt` 同步更新。

## 已知不支持 / 遗留（阶段 2 边界）

- **Linux/macOS 没有实机编译和启动**：本机只有 Windows，WSL 没有可用发行版；POSIX 分支只做了代码级实现与 Windows 上的 Python 模拟能力门测试。阶段 2 不能宣称 Linux/macOS 已“可用”。
- 阶段 3 还要做：Adoptium Linux/macOS tar.gz 下载与解压（Java 自动托管 false 当前）、Java 扫描 PATH/常见路径适配、Python `total_physical_memory_mb` 跨平台探测（C++ 已做）、其他 .exe 显示文案/文件对话框、Linux/macOS 实际打包、真正用 Java 启动。
- 非 Windows UI 降级目前覆盖 SettingsPage 冻结/Sentinel/DPAPI 文案、`_freeze_background`、联机 Tab（按 easytier false 不添加）；尚待阶段 3 完整走一遍所有页面（如 EasyTier 内部、Java 安装、文件对话框）。
- `/tests/test_2_1_14_platform_layer.py` 的 Windows 分支测试假定了 Windows 主机；Linux 分支的仿真断言已经写好，但尚未在 Linux 上跑过。
- 阶段 2 未改实际游戏启动逻辑的 Windows 路径；未推送远端。官网/更新接口/Release 仍是 2.0.12（阶段 4 收口）。

---

# 阶段 4：法律/版本/网站文案与线上发布（已完成）

日期：2026-12-26。起始 commit：`fa7e6bf`（阶段 2）。

**范围说明：主公直接指示“4”，阶段 3（Linux/macOS Java 适配、真实打包与实机验证）未执行。**
因此本阶段只把 **Windows 2.1.14** 作为对外候选发布内容；官网文案明确写出 Linux/macOS 适配尚未完成、不包含在本版发布包内。没有虚构 Linux/macOS 安装包。

## 本阶段本地改动

| 文件 | 改动 |
|---|---|
| `website/index.html` | 版本全面切到 2.1.14：title/meta、hero、下载按钮、GitHub Release 链接；文案改成“Windows 修复版”；覆盖更新日志为 2.1.14（时光机、冻结、内存、GitHub 下载、onedir 减负、跨平台边界、许可）；新增“完整解压 zip 后运行 CoreNextLauncher.exe”与“Linux/macOS 适配尚未完成、不包含在本版发布包内”的提示；主视觉 alt 不再声称是 2.1.14 新截图 |
| `tests/test_2_1_14_release_artifacts.py` | 新增 28 项离线发布检查：三份许可证全文 SHA-256、MIT 保留、NOTICES onedir/bootloader、PyInstaller 条款、全局版本、README/网站版本与声明、zip 内外结构 |
| `docs/RELEASE_2.1.14.md` | 追加阶段 4 记录与线上状态 |

许可证/声明本身在阶段 1 已补齐；阶段 4 逐项验证：

- `licenses/LGPL-3.0.txt`：7,652 B，SHA-256 `e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118`
- `licenses/GPL-3.0.txt`：35,149 B，SHA-256 `3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986`
- `licenses/Apache-2.0.txt`：11,358 B，SHA-256 `cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30`
- `LICENSE`（项目自身）保持 **MIT**；`THIRD_PARTY_NOTICES.md` 已说明 onedir Qt 动态库可替换、PyInstaller bootloader 例外条款，并打包 `licenses/PyInstaller/COPYING.txt`。

## 发布包（仍为阶段 2 重建的 Windows onedir 包）

- `dist/CoreNextLauncher_2.1.14_Windows_x64.zip`
  - 47,113,195 B
  - SHA-256 `efd6c021e44feb6a116fd206360b617a9fa989ae198582fede36a25bb7d598db`
- 根目录：`CoreNextLauncher/CoreNextLauncher.exe` + `CoreNextLauncher/_internal/`（内含内核、Qt、许可、第三方声明）。
- 阶段 4 未改产品源码/二进制，因此沿用同一 zip；无需重新打包。

## 测试

- `tests/test_2_1_14_release_artifacts.py` — **28/28 PASS**
- 阶段 1/2 产品回归仍全部通过（selftest、sentinel 53、regression 34、multiplayer 47、launch 10、Windows fixes 46、platform 72、known-gaps 13、guard 10）。
- `ruff check` 全部通过。

## 线上发布状态（已完成，2026-12-26）

起初 Edge 中原有 GitHub/Cloudflare/蓝奏云发布会话均已失效；向主公说明后，主公重新登录并选择“已登录，继续发布”，随后完成以下全部发布并实测：

### Git / GitHub Release

- `main`、`release/2.1.14` 均推到 `origin`，远端为 `33192064b0ef8c34a98a208d8eedf645e2d24ed3`。
- 附注 tag `v2.1.14` 已推送（tag 对象 `d1f963d5fc52e9dfbd20d36454d72e3e8e0ac0c5`）。
- GitHub Release 已发布：<https://github.com/codelearner156401/CoreNextLauncher/releases/tag/v2.1.14>
  - 标题：`CoreNextLauncher v2.1.14 Windows 修复版`
  - `draft=false`、`prerelease=false`、Latest。
  - 唯一附件：`CoreNextLauncher_2.1.14_Windows_x64.zip`，47,113,195 B，state=uploaded。
  - GitHub API 的 asset digest：`sha256:efd6c021e44feb6a116fd206360b617a9fa989ae198582fede36a25bb7d598db`（与本地一致）。
  - 发布正文明确写“仅 Windows，Linux/macOS 尚未完成，不包含在本发布包”；含 onedir 解压运行提示、SHA-256、完整修复说明与验证结果。
  - 过程中误连入的 `*.zip.sha256.txt` 已在发布前删除；API 最终只返回 1 个 zip 附件，无校验值文件混入。
  - Release 下载 URL HEAD 实测 200，Content-Length 47,113,195。

### 蓝奏云

- 在已登录的蓝奏云文件管理器中进入 `cnl` 文件夹，上传 `CoreNextLauncher_2.1.14_Windows_x64.zip`（面板显示 44.93 M）。
- 第一次上传到约 22% 失败（“成功0个，失败1个”），重试后成功；文件管理列表出现 `CoreNextLauncher_2.1.14_W...`，44.9 M，0 秒前。
- 用公开文件夹 <https://wwbix.lanzouu.com/b01i62i8qb> + 提取码 `d6iq` 打开验证：列表首项为 `CoreNextLauncher_2.1.14_Windows_x64.zip`（44.9 M，8 分钟前）；旧 2.0.12/2.0.10/2.0_Beta 文件仍在，未删除。

### 官网（Cloudflare 静态资产 Worker `corenextlauncher`）

- 通过 Cloudflare 控制台“新部署 → 文件夹”上传 `website/` 的 4 个文件：`index.html` 与 `assets/demo_{inject,rollback,settings}.png`；浏览器确认“4 个文件”。
- 旧活动版本 `bb8bd819` → 新部署活动版本 **`af980f7d`**（控制台部署列表显示“已手动部署 就绪”）。
- 实测 `https://corenextlauncher.ccwu.cc/`：200、标题 `CoreNextLauncher 2.1.14`、含“Windows 修复版”“Linux/macOS 适配尚未完成”“GitHub Release”；3 张 PNG 资源均 200，字节数 387371 / 377884 / 547339 与本地一致。

### 更新接口（Cloudflare Worker `cnl-software`）

- 在 Worker 的代码编辑器中更新 JSON 数据后部署；旧活动版本 `72502ce4` → 新活动版本 **`7341bb9c`**（版本已保存、活动/最新）。
- 实测 `https://software.corenextlauncher.ccwu.cc/`：200，`latest_version: "2.1.14"`、`force_update: false`、`download_url: "https://wwbix.lanzouu.com/b01i62i8qb"`，changelog 为 2.1.14 摘要（提到仅 Windows、Linux/macOS 尚未完成）。
- 刚部署时无 cache-buster 请求短暂仍拿到旧 2.0.12；等待传播后多次请求均返回 2.1.14。

### 发布边界

- 这是 **Windows-only 2.1.14 发布**；阶段 3 未执行，Linux/macOS 适配器/安装包没有上线，也没有被官网或 Release 文案宣称可用。
- 真实整局游戏启动、真实极限死亡 UDP 链路仍未实机验收（已在 Release/文档的已知限制中说明）。
- 发布后官网、更新接口、GitHub Release、蓝奏云四者均已实际读取核对；无“未部署”遗留。
