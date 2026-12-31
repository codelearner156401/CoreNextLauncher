# 阶段 3：Linux / macOS 纯桌面启动器适配（分支 `stage3/2.1.15`）

> 状态：**Linux x64 / macOS Intel x64 已通过 GitHub-hosted runner 真实构建与冒烟；Apple Silicon 实机待补；未合并 `main`，未发布**。当前公开的 2.1.14 仍是 Windows-only 发布（`v2.1.14` / `639d0c8`）；本分支的 Linux/macOS 构建属于 CI 验证产物，不是对外发行包。官网、更新接口、GitHub Release、蓝奏云与 B 站动态均未改动。

基线：`639d0c8`（2.1.14 Windows 修复版线上收口）。阶段 3 不再声称支持 Windows-only 功能：进程冻结、提权/高优先级、UDP 内存监控、CNL Sentinel 注入、极限死亡 UDP 回滚、EasyTier、DPAPI 在 Linux/macOS 仍全部为 false。

## 本阶段实际改动

- **Adoptium 按 OS/架构解析**（`launcher/platform/java.py`、`java_install.py`）：Windows 维持 `os=windows, architecture=x64`；Linux 为 `linux/x64` 或 `linux/aarch64`；macOS 为 `mac/x64` 或 `mac/aarch64`。Windows ARM64 仍解析到既有的 x64 包（沿用已验证路径）。国内镜像 URL 同样使用对应 OS/arch 段。
- **Temurin tar.gz 托管**：Linux/macOS 自动安装改为下载、校验 SHA-256/size、解压 `.tar.gz`，识别 `bin/java` 及 macOS 的 `Contents/Home/bin/java` 布局后扁平放到 `kernel/runtime/temurin-<major>-<version>`。解压前检查路径逃逸和链接目标范围，使用 Python `tar` `data` 过滤器；允许 Adoptium 官方包内指向包内的符号/硬链接，拒绝链接到包外的条目。解压后对 `bin/*`、`jspawnhelper`、`jexec` 补可执行位并调用 POSIX `ensure_executable`。
- **本机 Java 扫描**：
  - POSIX 使用 `bin/java` 而不是 `.exe`；识别 `PATH`、`JAVA_HOME`；
  - Linux 扫描 `/usr/lib/jvm`、`/usr/lib64/jvm`、`/usr/java`、`/opt/java`、`/opt/jdk`、SDKMAN、`~/.jdks`；
  - macOS 扫描 `/Library/Java/JavaVirtualMachines/*`、`~/Library/Java/JavaVirtualMachines/*`、Homebrew `openjdk*` 前缀、`JAVA_HOME`、`PATH`、`~/.jdks`；
  - Minecraft 自带 runtime 同时识别嵌套 `java-runtime-*` 与 macOS `Contents/Home` 布局；
  - ELF/Mach-O 头读取 32/64 位架构（PE 头逻辑保留给 Windows）。
- **路径与版本切换**：`launcher/java.py` 和 C++ `normalize_java_path` 在由 JDK 根目录补全时支持 macOS `Contents/Home/bin/java`；`_component_runtime` 支持 POSIX 与 macOS 嵌套的 `java-runtime-*` 同级组件。
- **内存探测**（`launcher/platform/memory.py`）：Windows 仍为 `GlobalMemoryStatusEx`；Linux 为 `sysconf(_SC_PHYS_PAGES/_SC_PAGE_SIZE)` 并回退 `/proc/meminfo`；macOS 为 `sysctlbyname("hw.memsize")`；所有平台保留保守回退。Java 内存推荐不再在非 Windows 固定为 8 GiB。
- **能力门**：Python 与 C++ 的 `java_auto_install` 对 Linux/macOS 改为 true；其他 Windows-only 项保持 false。`SettingsPage` 的 Java 路径提示、文件过滤器、JDK 浏览起始目录与 Java 自动安装按钮按平台给出。
- **打包**：新增 `packaging/linux/CoreNextLauncher.spec`（Linux onedir）与 `packaging/macos/CoreNextLauncher.spec`（macOS `.app`，含 `Contents/MacOS/CoreNextLauncher` 与 `build/mc_core`）。两者都不打包 Windows EasyTier 二进制，并携带 licenses / NOTICES / DISCLAIMER / LICENSE。
- **CI**：`.github/workflows/platform-posix.yml`（`ubuntu-latest`、`macos-15-intel`）。公开仓库上的 GitHub 托管 runner 执行 C++ 编译、48 项离线 Java 适配单测、真实 POSIX Java 启动冒烟、真实 Adoptium tar.gz 下载安装并执行、PyInstaller 打包、打包后内核与离屏 UI 冒烟，成功时上传各自构建 artifact。macOS arm64 runner 暂时受容量限制，不在当前 workflow matrix 中。
- **CMake / POSIX 编译**：Linux 构建沿用 `_GNU_SOURCE` 暴露 `posix_spawn_file_actions_addchdir_np`；macOS 增加 `_DARWIN_C_SOURCE`，避免严格 C++17 隐藏该 Darwin 扩展声明。macOS AppleClang 的首个真实编译失败暴露 `src/platform/memory_posix.cpp` 缺少 `<cstddef>`（`std::size_t` 未定义），已补头文件；同时修正了单元测试在 macOS `/var` → `/private/var` 符号链接临时目录上的路径比较。

## 验证记录

### 本地 Windows 回归（本分支源码）

- `tests/test_2_1_14_stage3_platform_java.py`：**48/48 PASS**（Adoptium 目标/镜像 URL 构造、tar 安全解压、Linux/macOS 真假归档安装、POSIX 扫描/架构解析、macOS 嵌套组件、内存探测）。
- `tests/test_2_1_14_platform_layer.py`：**73/73 PASS**（Linux/macOS 仍禁用进程冻结等 Windows-only 功能，启用 Java 自动托管）。
- `tests/selftest.py` ALL PASSED；`test_2_1_14_windows_fixes.py` 46/46；`test_sentinel_fix.py` 53/53；`test_regression_2_0_12.py` 34/34；`test_multiplayer.py` 47/47；`test_launch_smoke.py` 10/10；`test_2_1_14_known_gaps.py` 13/13；`test_2_1_14_release_artifacts.py` 28/28；`build/cnl_guard_test.exe` ALL PASS；`ruff check launcher tests packaging` 全清。
- 本机仅 Windows，没有可用 WSL/Docker；Linux/macOS 的真机编译、Java 启动、自动安装和打包由 GitHub-hosted runner 实际执行，见下。

### GitHub Actions：Linux（`ubuntu-latest`）

已真实通过（最终 run `52980913848`，Ubuntu job `164039574466`；同 run 的 macOS Intel job 也通过）：

- C++ `mc_core capabilities`：`os=linux`、`arch=64`、`core_version=2.1.14`、`java_auto_install=true`、`java_launch=true`，Windows-only 功能全部 false。
- 真实 POSIX `mc_core launch`：编译并运行 Java `SmokeMain`，JVM 看到 `--alpha --beta`、cwd 正确、返回真实退出码 3。
- 真实 Adoptium 下载安装：Linux x64 Temurin 21 `.tar.gz` 完成校验/解压/补可执行位，`bin/java -version` 成功，运行时被扫描器找到并标记 64 位。
- PyInstaller Linux onedir 构建成功；打包后的 `_internal/build/mc_core capabilities` 通过，离屏启动 `CoreNextLauncher` 存活 15 s 且无 traceback；上传 artifact `CoreNextLauncher-2.1.14-ubuntu-latest`，**91,325,428 B**（GitHub artifact zip；digest `sha256:69d16084a2a436022c8b5f36d61532512c8d4c64ae7a81d5a31cc01e29b8897f`）。

### GitHub Actions：macOS Intel（`macos-15-intel`）

已真实通过（run `52980913848`，job `164039574072`）：

- CMake 配置找到 runner 预装的 curl 8.21.0 / OpenSSL 3.6.3，`posix_spawn_file_actions_addchdir_np` 检测通过，AppleClang 17 Release 编译成功。
- macOS 上 `tests/test_2_1_14_stage3_platform_java.py` **48/48 PASS**；真实 POSIX Java 启动冒烟通过；真实 Temurin 21 `macOS x64 .tar.gz` 下载/校验/解压/补可执行位并成功执行 `-version`，macOS 扫描器能找到托管运行时。
- PyInstaller `.app` 打包成功；`CoreNextLauncher.app` 内打包的 `mc_core capabilities` 通过，离屏启动 app 存活 15 s 无 traceback；上传 artifact `CoreNextLauncher-2.1.14-macos-15-intel`，**43,041,259 B**（GitHub artifact zip；digest `sha256:e694852dadb06143f795be7474045d6d90619ce68f188f4aa0be6137273a7d58`）。

### macOS Apple Silicon：尚未完成实机验证

- `e20c682` 的 `macos-latest` arm64 job 在修复前曾真实启动并暴露 AppleClang 编译问题；修复后 arm64 runner 多次排队/被抢占，未得到最终绿色 arm64 run。因此 aarch64 目标映射、镜像 URL、macOS aarch64 合成归档安装仅在离线单测中验证，不能当作已在 Apple Silicon 真机运行。
- workflow 当前只包含 `macos-15-intel`；后续可在容量允许时恢复 `macos-latest` job 补 arm64 artifact。

## 未完成 / 发布边界

- 本分支**没有 bump 版本、没有修改 Release/网站/更新接口**；CI artifact 不应被宣传为稳定版。
- 当前仅 Linux x64 与 macOS Intel x64 有真实 CI 产物；Apple Silicon arm64 真机/runner 产物待补。分支暂不合并到 `main`，待决定新的跨平台版本号与发布说明后再统一发布。
- Linux/macOS 仍没有真人整局 Minecraft 或真实原生库加载（LWJGL）的实机验收；本轮验证的是 C++ 内核启动真实 JVM、Java 托管和打包 UI 存活。
- 未测签名/公证（macOS Developer ID/notarization、Linux 发行版包/AppImage 等）与实体硬件辅助/GPU 驱动差异。
