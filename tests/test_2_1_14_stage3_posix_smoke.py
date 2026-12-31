"""Real Linux/macOS smoke for stage 3 (run on POSIX CI runners).

Checks the freshly built C++ core capabilities, Python-side JDK discovery/probe,
and launches a tiny compiled Java main through the POSIX ``mc_core launch`` path
with a real JDK 21. No network, no Minecraft files, no Qt needed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
COUNT = 0
FAILURES: list[str] = []


def check(name: str, condition: bool, detail: object = "") -> None:
    global COUNT
    COUNT += 1
    if condition:
        print("  PASS ", name)
    else:
        print("  FAIL ", name, "->", detail)
        FAILURES.append(name)


JAVA_SOURCE = """
public class SmokeMain {
    public static void main(String[] args) {
        System.out.println("SMOKE_POSIX cwd=" + System.getProperty("user.dir")
            + " javahome=" + System.getProperty("java.home")
            + " args=" + String.join(",", args));
        System.exit(3);
    }
}
"""


def locate_core() -> Path | None:
    override = os.environ.get("CNL_CORE_BINARY")
    candidates = [Path(override)] if override else []
    candidates += [
        ROOT / "build-linux" / "mc_core",
        ROOT / "build-macos" / "mc_core",
        ROOT / "build" / "mc_core",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def main() -> int:
    if os.name == "nt":
        print("SKIP: POSIX-only smoke runs on Linux/macOS CI")
        return 0
    core = locate_core()
    check("built POSIX mc_core exists", core is not None, core)
    if core is None:
        return 1
    check("built POSIX mc_core is executable", os.access(core, os.X_OK), core)

    run = subprocess.run(
        [str(core), "capabilities"],
        input=b"{}",
        capture_output=True,
        timeout=30,
    )
    check("capabilities command exits 0", run.returncode == 0, run.returncode)
    out = run.stdout.decode("utf-8", "replace")
    events = []
    for line in out.splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            events.append(item)
    done = next((e for e in events if e.get("type") == "done"), {})
    data = done.get("data") or {}
    print("  core capabilities:", json.dumps(data, ensure_ascii=False, sort_keys=True))
    check("C++ core version is 2.1.14", data.get("core_version") == "2.1.14", data)
    check("host OS token is linux/osx", data.get("os") in ("linux", "osx"), data.get("os"))
    for feature in ("version_scan", "download", "java_launch", "time_machine", "update_check", "basic_ui", "java_auto_install"):
        check(f"C++ core supports {feature}", data.get(feature) is True, data.get(feature))
    for feature in (
        "process_freeze",
        "process_priority",
        "memory_monitor",
        "sentinel_injection",
        "hardcore_death_udp",
        "easytier",
        "dpapi",
    ):
        check(f"C++ core disables {feature}", data.get(feature) is False, data.get(feature))

    from launcher.platform.capabilities import from_core
    from launcher.platform.memory import total_physical_memory_mb

    normalized = from_core(data)
    check("Python from_core normalizes host", normalized.os_key in ("linux", "macos"), normalized.os_key)
    check("Python normalized capabilities enable Java auto-install", normalized.supports("java_auto_install"))
    check("Python normalized capabilities block Windows-only guard", not normalized.supports("process_freeze"))
    memory_mb = total_physical_memory_mb()
    check("host physical memory probe returns real MiB", isinstance(memory_mb, int) and memory_mb >= 512, memory_mb)

    print("JDK discovery/probe")
    from launcher.services import java_scan

    installs = java_scan.scan_java(None)
    print("  discovered:", [(item.path, item.version, item.major, item.arch, item.source) for item in installs])
    java21 = next((item for item in installs if item.major == 21 and not item.missing), None)
    check("real JDK 21 discovered by POSIX scanner", java21 is not None, installs)
    if java21 is not None:
        check("discovered executable is POSIX bin/java", Path(java21.path).name == "java", java21.path)
        check("probe reads version", bool(java21.version), java21)
        check("probe detects 64-bit ELF/Mach-O", java21.arch == "64", java21.arch)
        check("scanner supplies a source label", bool(java21.source), java21.source)

    java = Path(shutil.which("java") or "")
    javac = Path(shutil.which("javac") or "")
    if not java.is_file():
        java = Path(os.environ.get("JAVA_HOME", "")) / "bin" / "java"
    if not javac.is_file():
        javac = Path(os.environ.get("JAVA_HOME", "")) / "bin" / "javac"
    check("JDK java executable available", java.is_file(), java)
    check("JDK javac executable available", javac.is_file(), javac)
    if not (java.is_file() and javac.is_file()):
        return 1

    tmp = Path(tempfile.mkdtemp(prefix="cnl-posix-smoke-"))
    try:
        source = tmp / "SmokeMain.java"
        source.write_text(JAVA_SOURCE, encoding="utf-8")
        compiled = subprocess.run(
            [str(javac), "-d", str(tmp), str(source)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        check("POSIX javac compiled the smoke main", compiled.returncode == 0, compiled.stderr[-800:])
        if compiled.returncode != 0:
            return 1
        vdir = tmp / "versions" / "cnl-smoke"
        vdir.mkdir(parents=True)
        with zipfile.ZipFile(vdir / "cnl-smoke.jar", "w") as archive:
            archive.write(tmp / "SmokeMain.class", "SmokeMain.class")
        (vdir / "cnl-smoke.json").write_text(
            json.dumps(
                {
                    "id": "cnl-smoke",
                    "type": "release",
                    "mainClass": "SmokeMain",
                    "minecraftArguments": "--alpha --beta",
                }
            ),
            encoding="utf-8",
        )
        payload = {
            "mc_dir": str(tmp),
            "version_id": "cnl-smoke",
            "account": {
                "name": "Smoke",
                "uuid": "00000000-0000-0000-0000-000000000001",
                "access_token": "0",
                "user_type": "legacy",
            },
            "java_path": str(java),
            "max_mem": "512M",
            "min_mem": "256M",
            "offline_mode": True,
            "game_dir": str(tmp),
            "jvm_args": [],
        }
        launched = subprocess.run(
            [str(core), "launch"],
            input=json.dumps(payload).encode("utf-8"),
            capture_output=True,
            timeout=120,
        )
        text = launched.stdout.decode("utf-8", "replace")
        print("  launch output tail:", text[-800:])
        check("POSIX mc_core launch exits 0", launched.returncode == 0, launched.returncode)
        events = []
        smoke = {}
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                if line.startswith("SMOKE_POSIX"):
                    for part in line.split()[1:]:
                        key, _, value = part.partition("=")
                        smoke[key] = value
                continue
            if isinstance(item, dict):
                events.append(item)
        check("real Java process started on POSIX host", bool(smoke.get("javahome")), text[-800:])
        check("Java saw game arguments", smoke.get("args") == "--alpha,--beta", smoke)
        cwd = smoke.get("cwd", "")
        check("game working directory equals requested game_dir", bool(cwd) and Path(cwd).resolve() == tmp.resolve(), (cwd, str(tmp)))
        check(
            "kernel reports real Java exit code 3",
            any(e.get("type") == "done" and (e.get("data") or {}).get("exit_code") == 3 for e in events),
            events[-3:],
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{COUNT} checks, {len(FAILURES)} failures")
    if FAILURES:
        for item in FAILURES:
            print(" -", item)
        return 1
    print("POSIX REAL LAUNCH SMOKE PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
