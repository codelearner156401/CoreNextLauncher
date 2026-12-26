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
