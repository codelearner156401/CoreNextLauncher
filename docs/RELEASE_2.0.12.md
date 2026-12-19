# CoreNextLauncher 2.0.12 修复版 — 发布总结

日期：2026-12-19
基线：`f51126e`（tag `backup-before-2.0.12`，2.0.11 官网发布稿与宣传截图已提交）
最终交付：`dist/CoreNextLauncher_2.0.12_Fix.zip`（内含 `CoreNextLauncher.exe`）

---

## 1. 护航 Mod（CNL Sentinel）失效的根因

不是“UDP 端口没通”这么简单，是三条链路同时错了，日志和配置能互相印证：

### 1.1 被注入的游戏版本根本不是 Fabric —— 主因
- `dist/CoreNextLauncher/config/launcher_config.json`：`last_version = "1.20.1"`，`interlink_mod = true`，`game_dir = D:\PCL\.minecraft`。
- `D:\PCL\.minecraft\versions\1.20.1\1.20.1.json`：`mainClass = net.minecraft.client.main.Main`，libraries 中没有 `net.fabricmc:fabric-loader`。
- `D:\PCL\.minecraft\logs\latest.log`（18:09–18:13 的本次运行）：主类栈帧是 `net.minecraft.client.main.Main`，没有任何 Fabric Loader / Fabric Mods / `CNL Sentinel` 记录，进程能正常建房、进食、退出。说明游戏是**原版 1.20.1 直接启动**，`mods/` 里的 jar 从未被读取。原版会忽略 `mods/`。
- 当时 `mods/` 只有 `cnl_sentinel-1.0.0.jar`。启动器在 `main.py` 首次询问后、以及 `main_window.start_launch()` 里都**无条件**调用 `mods_service.ensure_sentinel()`，只看 `interlink_mod` 开关，不看 loader、不看游戏版本。

### 1.2 模组只编了 1.21.1，却会被塞进任意版本
- 旧 `build.gradle` 的 `minecraft` 固定为 `1.21.1`，`fabric.mod.json` 要求 `minecraft ~1.21.1`、`java >=21`。
- 机器上唯一的 Fabric 实例是 `26.2-Fabric 0.19.5`（新版年份版本，26.2），而不是 1.21.1；1.20.1 是原版。
- 旧逻辑对 1.20.1 / 26.2 / 任何版本都投递同一个 `cnl_sentinel-1.0.0.jar`。

### 1.3 缺 Fabric API，且缺少崩溃后的退路
- `mods/` 中没有任何 `fabric-api`；`cnl_sentinel` 的 `fabric.mod.json` 声明 `fabric-api: "*"`。
- 对真正带 Fabric 的版本，Fabric 在解析依赖时就会因缺失 `fabric-api` 抛 ModResolutionException 导致启动失败；旧代码既不自动补，也不在失败后禁用自己。
- 另有 Java 侧小缺陷：`CnlDeathNotifier` 的 `AtomicBoolean DEATH_SENT` 整个进程只允许发送一次；同一会话里回滚后再次极限死亡不会再上报。
- `optimizer.loader_of()` 读取 `net.fabricmc:fabric-loader:` 后返回的是 `"fabric-loader"`，而 `MODDED_LOADERS = ("fabric", "quilt", "forge", "neoforge")`，导致真实 Fabric profile 的启动优化提示也被误判为“原版”。

### 1.4 顺带揪出的两个让前两件事更难发现/恢复的 Bug
- `_on_core_event("done")` 读到了真正的游戏退出码，但 `_on_launch_finished(code)` 拿到的只是 `mc_core` 内核自己的返回码（正常完成时恒为 0）。于是**游戏崩溃后既不会进入崩溃分析，也不会弹出时光机回滚**，更不会自动禁用护航 Mod。2.0.12 改为使用 done 事件里的真实 `exit_code`。
- C++ UDP 的 `socket_handle` 在 Windows 是 `SOCKET`（无符号 64 位），旧代码用 `fd < 0` 判断无效句柄（`INVALID_SOCKET` 不被识别）；`recvfrom` 还是阻塞调用，守护线程异常也无捕获，可能拖累主流程。

---

## 2. 护航 Mod 修复内容

| 项 | 2.0.12 行为 |
|---|---|
| 支持版本 | Minecraft **1.20.1 / 1.21.1**，**仅 Fabric**，要求 Java 17+（1.20.1）/ Java 21+（1.21.1） |
| 版本/加载器检测 | `launcher/services/sentinel.py` 读取版本 JSON：Fabric 库、`mainClass` 或版本名中的 fabric 标记；`inheritsFrom` 决定 MC 版本。非 Fabric、26.2、1.19.4 等一律跳过并写日志，不再复制 jar。 |
| 双版本产物 | 同一份工厂源码编译出两个 jar：`cnl_sentinel-1.0.1+mc1.20.1.jar`（class major 61 / Java 17，`depends.minecraft ~1.20.1`）、`cnl_sentinel-1.0.1+mc1.21.1.jar`（class major 65 / Java 21，`depends.minecraft ~1.21.1`）。 |
| Fabric API | 注入前检查 `mods/` 中是否有活动 Fabric API（按文件名或 `fabric-api` mod id）。缺失则用 Modrinth 安装与当前 MC 版本匹配的 `fabric-api`；在后台任务执行（UI busy 锁开启），下载成功后自动重新进入启动流程，失败则本次跳过注入。 |
| 唯一活动变体 | 同一 `mods/` 里只允许一个版本的 Sentinel 活动；切到另一个受支持版本时，旧变体会被改名为 `.jar.disabled`，避免 Fabric duplicate mod id。旧的 `cnl_sentinel-1.0.0.jar` 也会被清理/禁用。 |
| 崩溃自动禁用 | 注入后游戏以非 0（且非 `-1` 启动失败）退出，或产生新的崩溃报告：活动 jar 自动改名 `*.jar.disabled`，并写入 `mods/.cnl_sentinel.disabled.json` 记录原因/时间/版本。下次启动 `ensure_sentinel` 看到 marker 就不再注入。手动退出（停止按钮）不会触发。 |
| 手动恢复 | 设置页「立即安装到游戏目录」强制清 marker 与 `.disabled` 并部署对应版本；「从游戏目录移除」删除所有 Sentinel jar 与 marker。 |
| 开关与首次询问 | `main.py` 首次询问不再提前无条件复制 jar；只在启动时按 `interlink_mod` 开关走与版本检测相同的门。默认值方面：旧配置保持原值；如用户旧版配置为 true 但版本不兼容，会安全跳过并在日志说明。 |
| 纯净/模组切换 | `set_all_mods_enabled` / `mods_enabled` 现在通过 `is_sentinel_name()` 排除全部 Sentinel 变体（含新命名和旧命名），不会误把守护 Mod 批量禁用或当作玩家 Mod。 |
| Java 模组 | 极限死亡通知从“整个进程只发一次”改为 5 秒冷却，可在同一会话回滚后再次上报；UDP 监听线程绑定失败/接收异常会写 warn 日志，不再静默 `return`/空 catch；日志里会显示监听端口。 |

### C++ UDP（`src/cnl_guard.hpp`、`src/main.cpp`）
- 全部 guard socket 设置非阻塞（Windows `ioctlsocket(FIONBIO)` / POSIX `O_NONBLOCK`）；`recvfrom` 空转改为 50ms 轮询，不再阻塞线程；`stop()` 先置停止标志、join 监听线程、再关 socket，最坏加入约 50ms，实际测试约 0.4s（包含 monitor 500ms 轮询）。
- `invalid_socket()` 正确识别 Windows `INVALID_SOCKET`，修复原来 `fd < 0` 永远假的问题。
- `monitor_loop` / `listener_loop` 全部包 `try/catch`，任何 JSON/管道/线程异常都不会从线程逸出触发 `std::terminate`；`start()` 为 `noexcept` 风格返回 bool。
- `main.cpp` 中 guard 初始化（随机 token/端口绑定）放入 try/catch，失败时清空 token 并继续无 guard 启动；`on_started` 里的优先级、Job、guard 启动、事件发送全部包 try/catch；`stop()` 外层也再包一层。
- `send_udp()` 非阻塞发送、端口 0 或空载荷快速返回。

---

## 3. 顺手修复的其他低风险 Bug

1. **游戏崩溃不触发回滚**（`launcher/main_window.py`）：内核退出码与 done 事件里的游戏退出码分离；`_on_launch_finished` 使用 `_game_exit_code`。现在崩溃后会：自动禁用护航 Mod → 600ms 后崩溃分析 → `_force_backup_then_offer()` 时光机崩溃快照/回滚询问。正常退出不受影响；启动失败（-1）也不误触发。
2. **Fabric/Quilt 加载器别名**（`launcher/services/optimizer.py`）：`loader_of()` 把 `"fabric-loader"` / `"quilt-loader"` 归一化为 `"fabric"` / `"quilt"`，真实 Fabric profile 的 `plan_for_launch()` 终于能返回计划。
3. **Java 镜像下载失败无回退**（`launcher/services/java_install.py`）：镜像 HEAD 可用只是候选，不保证内容正确；现依次尝试 清华 → 阿里云 → Adoptium 原地址，任一候选大小/SHA 校验失败或断流会切下一个源，全部失败才抛错。
4. **ZIP 解压路径前缀校验漏洞**（同上）：`startswith(str(target))` 会放过 `C:/x-evil` 等于 `C:/x` 前缀的条目；改为 `Path.relative_to()`。
5. **设置页互联卡片信息/状态**（`launcher/ui/settings_page.py`）：跟随主窗口版本列表选择刷新，显示当前版本是否 Fabric/受支持、Fabric API 是否缺失、mods 中活动/禁用 jar、自动禁用 marker 原因；手动安装走新的兼容性检查。
6. **安装流程的 sentinel 旧引用**：更新 `main.py`、`main_window.py`、`settings_page.py`；`mods.py` 删除旧的 `ensure_sentinel/remove_sentinel/sentinel_resource`，避免再被误用。

---

## 4. 修改文件清单

### 源码（已跟踪）
- `src/cnl_guard.hpp` — 非阻塞 UDP、无效句柄、异常保护、线程生命周期、超时轮询。
- `src/main.cpp` — guard 初始化/启动/停止的异常隔离，真游戏退出码链路保持。
- `launcher/services/sentinel.py`（新增）— 兼容性、变体选择、Fabric API 检查/下载、自动禁用 marker。
- `launcher/services/mods.py` — `is_sentinel_name`；从批量开关和 mods_enabled 排除；移除旧无条件注入函数。
- `launcher/services/optimizer.py` — loader 别名归一化。
- `launcher/services/java_install.py` — 镜像候选回退、`_safe_extract` 修正。
- `launcher/main_window.py` — 启动时 sentinel 门控、Fabric API 后台自动补装、自动禁用、使用真正游戏退出码、设置页版本联动。
- `launcher/ui/settings_page.py` — 新的互联 Mod 状态/说明/手动安装逻辑。
- `launcher/constants.py` — `APP_VERSION = "2.0.12"`。
- `main.py` — 首次询问不再提前复制 jar，文案改为 1.20.1/1.21.1 Fabric。
- `moddev/cnl-sentinel/build.gradle` — 参数化 MC/Yarn/Fabric API/Java 版本；version 1.0.1；输出含 `+mc<ver>`。
- `moddev/cnl-sentinel/gradle.properties` — JDK17/JDK21 工具链路径（仅本机构建机）。
- `moddev/cnl-sentinel/src/main/resources/fabric.mod.json` — `minecraft ~${mc_version}`、`java >=${java_version}`。
- `moddev/cnl-sentinel/src/main/java/.../CnlDeathNotifier.java` — 死亡通知冷却可重复。
- `moddev/cnl-sentinel/src/main/java/.../CnlUdpListener.java` — 绑定/接收日志与异常处理。
- `launcher/resources/mods/cnl_sentinel-1.0.0.jar` — 删除（2.0.11 旧包）。
- `launcher/resources/mods/cnl_sentinel-1.0.1+mc1.20.1.jar`（新增，24,669 B）。
- `launcher/resources/mods/cnl_sentinel-1.0.1+mc1.21.1.jar`（新增，24,670 B）。
- `website/index.html` — 版本号/更新日志更新到 2.0.12。
- `tests/selftest.py` — update-feed 夹具版本 2.0.13（保证 APP_VERSION=2.0.12 时仍测到“更新版本更新”）。
- `docs/RELEASE_2.0.12.md`（本文件）。

### 新增测试
- `tests/test_sentinel_fix.py` — 53 项：兼容矩阵、双 jar 元数据、无 API 拒绝、版本切换、自动禁用 marker、强制重装、批量开关排除。
- `tests/test_regression_2_0_12.py` — 34 项：版本号、时光机滚动快照/恢复、Java 镜像候选/zip 路径安全、下载忙锁 UI、设置保存、真实退出码触发崩溃处理。
- `tests/test_launch_smoke.py` — 10 项：真实 `mc_core.exe launch` + 假 Java mainClass；验证 guard 事件、cnl_port/cnl_death_port/cnl_token 传递、游戏参数、真实退出码 3。
- `tests/cnl_guard_test.cpp` — 10 项：C++ UDP harness（INVALID_SOCKET、发送 death、收到 optimize、token、stop 时长）。

---

## 5. 本地验证结果（2026-12-19）

| 验证 | 结果 |
|---|---|
| `tests/selftest.py` | ALL CHECKS PASSED |
| `tests/test_sentinel_fix.py` | 53/53 PASS |
| `tests/test_multiplayer.py` | 47/47 PASS（联机模块不崩溃） |
| `tests/test_regression_2_0_12.py` | 34/34 PASS（含下载页 Tab/按钮锁定、设置保存、时光机、版本号） |
| `tests/test_launch_smoke.py` | 10/10 PASS（真实启动链路、guard 系统属性、exit_code） |
| `build/cnl_guard_test.exe` | 10/10 PASS，stop 约 409ms |
| Fabric API 真实下载（1.20.1） | 成功 `fabric-api-0.92.13+1.20.1.jar`（2,137,259 B），约 48s（本机网络） |
| 冻结版 `dist/CoreNextLauncher.exe` offscreen 启动 | 存活 10s 未崩溃，工作区/内核/工具初始化正常 |
| 打包内容校验 | PyInstaller CArchive 中 `build\mc_core.exe` 与 `build/mc_core.exe` 字节一致；两枚 `cnl_sentinel-1.0.1+mc*.jar` 与 `launcher/resources/mods` 一致 |

`ruff check`（本次涉及的 Python 文件）：All checks passed。`python -m compileall`：通过。

---

## 6. 高风险/未处理项（有意不硬改）

- **26.2 Fabric**：`26.2` 是另一套年份版本，Fabric 官方元数据没有 Yarn 映射；本次不把 Mod 编译到 26.2，启动 26.2-Fabric 时会被兼容性门明确跳过（日志有提示），不会强行注入。想支持需单独适配 26.2 的映射与 API。
- **自动安装 Fabric Loader**：本次只“检测”Fabric；原版 1.20.1 会跳过注回并写日志，不会偷偷把用户选的版本换成 Fabric 版本。用户需先在启动器/百宝箱安装 Fabric 后选择 `fabric-loader-…-1.20.1` 启动。这是为了不改变用户选择的启动目标。
- **Fabric API 自适配**：检测要求活动 jar 的 `fabric.mod.json` 里 `id == "fabric-api"`；文件名仅用于加速候选，不能单靠文件名通过。不深入解析 Fabric API 内部的每一条子模组版本约束；如果玩家手改 jar 内容或放错版本，仍可能由 Fabric 自己报错。自动下载由 Modrinth 按 `game_versions` + `loader=fabric` 精确筛选。
- **任意异常退出都会禁用护航 Mod**：包括与 Mod 无关的崩溃；这是按“注入后崩溃优先保启动器稳定”的保守策略。需要手动在设置页重新安装，marker 才能解除。如果一版希望只对疑似 Mod 崩溃禁用，可后续调策略。
- **UDP 优化实际内存效果**：Java 侧仍是 `System.gc()` 响应 optimize；没有做 JVM 堆参数动态调整。只保证链路可用、不阻塞，不保证所有场景都明显降内存。
- **C++/Java 完整游戏兼容回归**：没有真实跑完 1.20.1/1.21.1 整局游戏与 Fabric 全链路（本机没有 1.21.1/1.20.1 Fabric 安装，也没有网络 Minecraft 正版会话）；已用真实内核启动假 Java 主类 + 真实 UDP harness + 真实 Fabric API 下载验证关键路径。需要玩家装好 Fabric 后实机再确认一次。
- **时光机在游戏运行期间 zip 正在保存的世界**：原有主体逻辑未改（避免大改）；本次只修了“崩溃后回滚根本没触发”的调用链。
> 注：线上发布在 2026-12-19 晚已完成，见下一节。实际托管结构与早期设想不同：官网 `corenextlauncher.ccwu.cc` 是**仅静态资产的 Cloudflare Worker**（`corenextlauncher`），不是 Pages 项目；更新接口是另一个 Worker `cnl-software`。

---

## 7. 交付物

- `dist/CoreNextLauncher_2.0.12_Fix.zip` — 单文件整包（zip 内 `CoreNextLauncher.exe`，deflate，沿用 2.0.11 Final 的格式）。
- `dist/CoreNextLauncher.exe` — 同内容未压缩可执行文件。
- SHA-256 见 `dist/CoreNextLauncher_2.0.12_Fix.zip.sha256.txt`：
  - `CoreNextLauncher_2.0.12_Fix.zip`：`aa8514ceef8b3d5fbefb752da16604708ef1f9bb5c0e3c01a4e3ddc6a07e1f9b`（65,775,058 B）
  - zip 内 `CoreNextLauncher.exe`：`c112655c9ffbf612d6306b9fc4069e240477e4e6a0fccec0d892a91d5389f095`（66,099,004 B）
- 回滚基线：git tag `backup-before-2.0.12` → `f51126e`。

---

## 8. 线上发布记录（2026-12-19 晚）

- **Git**：`main` 已推到 `origin`，代码 tag `v2.0.12` → `9b437f9`。
- **GitHub Release**：已发布 `CoreNextLauncher v2.0.12 修复版`（Latest），tag `v2.0.12`，附件 `CoreNextLauncher_2.0.12_Fix.zip`（62.7 MB，SHA-256 与本地一致）。  
  <https://github.com/codelearner156401/CoreNextLauncher/releases/tag/v2.0.12>
- **蓝奏云**：zip 已上传到账号中的 `cnl` 文件夹；公开文件夹 `https://wwbix.lanzouu.com/b01i62i8qb`（提取码 `d6iq`）已能列出 `CoreNextLauncher_2.0.12_Fix.zip`（62.7 M）。旧 2.0.10 文件仍在，未删除。
- **官网静态资产**：Cloudflare 账号 `635289ce770b15115e4efdeb2644367b` 的静态资产 Worker `corenextlauncher` 手动上传了 `website/` 的 4 个文件（index.html + assets/demo_*.png），新部署版本 `bb8bd819`；刷新 `https://corenextlauncher.ccwu.cc/` 后页面标题、hero 和更新日志均为 2.0.12。
- **更新接口**：Worker `cnl-software` 的 `latest_version` 由旧的 `2.0.0-Beta` 更新到 `2.0.12`，`download_url` 仍为蓝奏云文件夹链接，`force_update` 仍为 `false`；Cloudflare Quick Edit 部署后的活动/最新版本为 `72502ce4`。  
  <https://software.corenextlauncher.ccwu.cc> 实测返回 `{"latest_version":"2.0.12",...}`。
- 操作前旧 Worker 代码备份在本地临时文件 `D:\dev\_cnl_worker_backup_before_2.0.12.js`（未提交，不属于发布包）。
- 说明：这台机器直连 `workers.dev` / 自建域偶尔连接被重置，但 Cloudflare 控制台预览和自定义域 `https://software.corenextlauncher.ccwu.cc` 最终刷新均显示新 JSON；官网页面同样实测刷新成功。
