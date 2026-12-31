"""Stage 3: offline tests for Linux/macOS Java runtime adapters.

Runs on Windows so the archive/parser logic is testable without a POSIX host.
The real Linux/macOS build + launcher smoke is covered by cross-platform CI.
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import stat
import sys
import tarfile
import tempfile
import urllib.parse
from pathlib import Path
from unittest.mock import patch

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


def _tar_bytes(files: list[tuple[str, bytes, int]], links: list[tuple[str, str]] | None = None) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data, mode in files:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            archive.addfile(info, io.BytesIO(data))
        for name, target in links or []:
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            archive.addfile(info)
    return buffer.getvalue()


def test_target_mapping() -> None:
    print("target mapping")
    from launcher.platform.java import JavaTarget, java_executable_name, target_for

    cases = [
        ("win32", "AMD64", "windows", "windows", "x64", "java.exe"),
        ("win32", "ARM64", "windows", "windows", "x64", "java.exe"),
        ("linux", "x86_64", "linux", "linux", "x64", "java"),
        ("linux", "aarch64", "linux", "linux", "aarch64", "java"),
        ("darwin", "x86_64", "macos", "mac", "x64", "java"),
        ("darwin", "arm64", "macos", "mac", "aarch64", "java"),
    ]
    for system, machine, os_key, adoptium_os, arch, exe in cases:
        target = target_for(system, machine)
        check(
            f"{system}/{machine} -> {adoptium_os}/{arch}/{exe}",
            target
            == JavaTarget(os_key=os_key, adoptium_os=adoptium_os, arch=arch)
            and target.executable_name == exe,
            target,
        )
    check("explicit windows executable helper", java_executable_name("windows") == "java.exe")
    check("explicit linux executable helper", java_executable_name("linux") == "java")


def test_mirror_and_release() -> None:
    print("mirror/release metadata")
    from launcher.platform.java import JavaTarget
    from launcher.services import java_install

    linux = java_install.JavaRelease(
        21, "21.0.5+11", "Eclipse Adoptium", "https://official.invalid/a.tar.gz",
        "OpenJDK21U-jdk_x64_linux_hotspot.tar.gz", 1, "", os_name="linux", architecture="x64",
    )
    mac = java_install.JavaRelease(
        21, "21.0.5+11", "Eclipse Adoptium", "https://official.invalid/b.tar.gz",
        "OpenJDK21U-jdk_aarch64_mac_hotspot.tar.gz", 1, "", os_name="mac", architecture="aarch64",
    )
    check(
        "Linux mirror URL keeps linux/x64",
        java_install.mirror_url("https://mirror.invalid/Adoptium", linux)
        == "https://mirror.invalid/Adoptium/21/jdk/x64/linux/OpenJDK21U-jdk_x64_linux_hotspot.tar.gz",
    )
    check(
        "macOS mirror URL uses Adoptium mac/aarch64",
        java_install.mirror_url("https://mirror.invalid/Adoptium", mac)
        == "https://mirror.invalid/Adoptium/21/jdk/aarch64/mac/OpenJDK21U-jdk_aarch64_mac_hotspot.tar.gz",
    )

    seen: dict[str, object] = {}

    def fake_get_json(url: str) -> object:
        seen["url"] = url
        return [
            {
                "binary": {"package": {
                    "link": "https://official.invalid/OpenJDK21U-jdk_aarch64_mac_hotspot.tar.gz",
                    "name": "OpenJDK21U-jdk_aarch64_mac_hotspot.tar.gz",
                    "size": 123,
                    "checksum": "deadbeef",
                }},
                "version": {"major": 21, "openjdk_version": "21.0.5+11"},
                "vendor": "Eclipse Adoptium",
                "release_name": "jdk-21.0.5+11",
            }
        ]

    with patch.object(java_install, "current_target", return_value=JavaTarget("macos", "mac", "aarch64")), \
            patch.object(java_install.net, "get_json", side_effect=fake_get_json):
        release = java_install.resolve_release(21)
    parsed = urllib.parse.parse_qs(urllib.parse.urlparse(str(seen["url"])).query)
    check("macOS query os=mac", parsed.get("os") == ["mac"], parsed)
    check("macOS query architecture=aarch64", parsed.get("architecture") == ["aarch64"], parsed)
    check("macOS query image_type=jdk", parsed.get("image_type") == ["jdk"], parsed)
    check("release carries OS/arch", release.os_name == "mac" and release.architecture == "aarch64", release)
    check("release parses filename/size/checksum", release.filename.endswith(".tar.gz") and release.size == 123 and release.sha256 == "deadbeef")

    old_target = java_install.current_target
    try:
        java_install.current_target = lambda: JavaTarget("linux", "linux", "aarch64")
        request_url: list[str] = []
        with patch.object(java_install.net, "get_json", side_effect=lambda url: request_url.append(url) or []):
            try:
                java_install.resolve_release(21)
            except Exception:
                pass
        q_linux = urllib.parse.parse_qs(urllib.parse.urlparse(request_url[0]).query)
        check("Linux resolve_release passes os=linux", q_linux.get("os") == ["linux"], q_linux)
    finally:
        java_install.current_target = old_target


def test_tar_safety() -> None:
    print("tar safety")
    from launcher.services import java_install, net

    tmp = Path(tempfile.mkdtemp(prefix="cnl_stage3_tar_"))
    try:
        good = _tar_bytes([
            ("jdk-21.0.5+11/Contents/Home/bin/java", b"#!/bin/sh\n", 0o755),
            ("jdk-21.0.5+11/Contents/Home/release", b"JAVA_VERSION=21\n", 0o644),
        ])
        with tarfile.open(fileobj=io.BytesIO(good), mode="r:gz") as archive:
            names = java_install._safe_extract_tar(archive, tmp / "good")
        for name in names:
            check("safe tar entry extracted", (tmp / "good" / name).is_file(), name)
        found = java_install._find_java(tmp / "good", "mac")
        check("mac Contents/Home/bin/java found", found is not None and found.name == "java", found)

        traversal = _tar_bytes([("../escape.txt", b"x", 0o644)])
        caught = False
        try:
            with tarfile.open(fileobj=io.BytesIO(traversal), mode="r:gz") as archive:
                java_install._safe_extract_tar(archive, tmp / "traversal")
        except net.NetworkError:
            caught = True
        check("tar ../ path traversal is rejected", caught)
        check("traversal did not write outside target", not (tmp / "escape.txt").exists())

        link = _tar_bytes([("jdk/bin/java", b"x", 0o755)], links=[("jdk/bin/link", "/etc/passwd")])
        caught = False
        try:
            with tarfile.open(fileobj=io.BytesIO(link), mode="r:gz") as archive:
                java_install._safe_extract_tar(archive, tmp / "link")
        except net.NetworkError:
            caught = True
        check("tar symlink pointing outside target is rejected", caught)

        internal = _tar_bytes(
            [("jdk-21/bin/java", b"#!/bin/sh\n", 0o755)],
            links=[("jdk-21/bin/java-link", "java")],
        )
        with tarfile.open(fileobj=io.BytesIO(internal), mode="r:gz") as archive:
            java_install._safe_extract_tar(archive, tmp / "internal")
        link_path = tmp / "internal" / "jdk-21" / "bin" / "java-link"
        check("in-tree symlink allowed for official Adoptium archives", link_path.is_symlink(), link_path)
        bundled_java = (tmp / "internal" / "jdk-21" / "bin" / "java").resolve()
        check("in-tree symlink resolves to bundled java", link_path.resolve() == bundled_java)

        mode_target = tmp / "perm" / "bin"
        mode_target.mkdir(parents=True)
        fake_java = mode_target / "java"
        fake_java.write_bytes(b"x")
        java_install._ensure_runtime_permissions(tmp / "perm", "linux")
        if os.name != "nt":
            check("POSIX java executable has x bit", bool(fake_java.stat().st_mode & stat.S_IXUSR))
        else:
            check("POSIX permission normalization is callable on Windows", fake_java.is_file())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _fake_install(test_name: str, os_name: str, arch: str, archive_rel: str, expected_tail: tuple[str, ...]) -> None:
    from launcher.services import java_install

    tmp = Path(tempfile.mkdtemp(prefix="cnl_stage3_install_"))
    try:
        payload = tmp / "payload" / f"OpenJDK21U-jdk_{arch}_{os_name}_hotspot_21.0.5_11.tar.gz"
        payload.parent.mkdir(parents=True)
        blob = _tar_bytes([
            (archive_rel + "/bin/java", b"#!/bin/sh\necho fake-java\n", 0o755),
            (archive_rel + "/release", b"JAVA_VERSION=21.0.5\n", 0o644),
        ])
        payload.write_bytes(blob)
        sha = hashlib.sha256(blob).hexdigest()
        release = java_install.JavaRelease(
            major=21,
            version="21.0.5+11",
            vendor="Eclipse Adoptium",
            url="https://official.invalid/archive.tar.gz",
            filename=payload.name,
            size=len(blob),
            sha256=sha,
            release_name="jdk-21.0.5+11",
            os_name=os_name,
            architecture=arch,
        )
        kernel_base = tmp / "kernel"
        runtime_root = kernel_base / "runtime"
        downloads: list[str] = []

        def fake_download(url: str, dest: Path, **kwargs: object) -> Path:
            downloads.append(url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(payload, dest)
            return dest

        with patch.object(java_install, "resolve_release", return_value=release), \
                patch.object(java_install, "_download_candidates", return_value=[release.url]), \
                patch.object(java_install, "_mirror_ready", return_value=False), \
                patch.object(java_install, "kernel_dir", return_value=kernel_base), \
                patch.object(java_install.net, "download", side_effect=fake_download):
            result = java_install.install_java(21)
        expected = runtime_root / "temurin-21-21.0.5" / Path(*expected_tail)
        check(f"{test_name}: returned java file", result.is_file(), result)
        check(f"{test_name}: flattened path matches", result == expected, (result, expected))
        check(f"{test_name}: top-level wrapper was removed", not (result.parents[3] / "jdk-21.0.5+11").exists() if len(result.parents) > 3 else True)
        check(f"{test_name}: archive removed after success", not (runtime_root / payload.name).exists())
        check(f"{test_name}: official candidate attempted", downloads == [release.url], downloads)
        if os.name != "nt":
            check(f"{test_name}: executable bit after install", bool(result.stat().st_mode & stat.S_IXUSR))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_install_payloads() -> None:
    print("fake archive installs (no network)")
    _fake_install("Linux x64", "linux", "x64", "jdk-21.0.5+11", ("bin", "java"))
    _fake_install("macOS aarch64", "mac", "aarch64", "jdk-21.0.5+11.jdk/Contents/Home", ("Contents", "Home", "bin", "java"))


def test_scan_helpers() -> None:
    print("POSIX Java discovery/probing helpers")
    from launcher.platform.java import java_executable_name
    from launcher.services import java_scan

    tmp = Path(tempfile.mkdtemp(prefix="cnl_stage3_scan_"))
    try:
        game = tmp / "game"
        root = game / "runtime"
        paths = [
            root / "temurin-21" / "bin" / "java",
            root / "java-runtime-delta" / "linux" / "java-runtime-delta" / "bin" / "java",
            root / "mac" / "Contents" / "Home" / "bin" / "java",
        ]
        for path in paths:
            path.parent.mkdir(parents=True)
            path.write_bytes(b"x")
        found = {p.resolve() for p in java_scan._runtime_homes(game, windows=False)}
        check("managed runtime root found", paths[0].resolve() in found, found)
        check("Minecraft nested Linux runtime found", paths[1].resolve() in found, found)
        check("Minecraft macOS Contents runtime found", paths[2].resolve() in found, found)

        home = tmp / "home"
        (home / "bin").mkdir(parents=True)
        (home / "bin" / "java").write_bytes(b"x")
        (home / "bin" / "java.exe").write_bytes(b"x")
        if os.name != "nt":
            (home / "bin" / "java").chmod(0o755)
        explicit = java_scan._java_exe(home, windows=False)
        check("POSIX JDK root resolves bin/java", explicit == home / "bin" / "java", explicit)
        win = java_scan._java_exe(home, windows=True)
        check("Windows JDK root still resolves java.exe", win is not None and win.name == "java.exe", win)

        jdk = tmp / "jdk-21.jdk"
        (jdk / "Contents" / "Home" / "bin").mkdir(parents=True)
        mac_java = jdk / "Contents" / "Home" / "bin" / "java"
        mac_java.write_bytes(b"x")
        if os.name != "nt":
            mac_java.chmod(0o755)
        check("macOS bundle root resolves Contents/Home/bin/java", java_scan._java_exe(jdk, windows=False) == mac_java)

        elf = tmp / "elf-java"
        elf.write_bytes(b"\x7fELF\x02\x01\x01" + b"\0" * 16)
        check("ELF 64-bit header detected", java_scan._binary_arch(elf) == "64")
        elf32 = tmp / "elf-java32"
        elf32.write_bytes(b"\x7fELF\x01\x01\x01" + b"\0" * 16)
        check("ELF 32-bit header detected", java_scan._binary_arch(elf32) == "32")
        macho = tmp / "macho-java"
        macho.write_bytes(b"\xcf\xfa\xed\xfe" + b"\0" * 16)
        check("Mach-O 64-bit header detected", java_scan._binary_arch(macho) == "64")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    from launcher.services.java_resolve import _component_runtime
    tmp = Path(tempfile.mkdtemp(prefix="cnl_stage3_resolve_"))
    try:
        exe = java_executable_name()
        runtime_root = tmp / "runtime"
        delta = runtime_root / "java-runtime-delta" / "bin" / exe
        gamma = runtime_root / "java-runtime-gamma" / "bin" / exe
        delta.parent.mkdir(parents=True)
        gamma.parent.mkdir(parents=True)
        delta.write_bytes(b"x")
        gamma.write_bytes(b"x")
        check("Windows-style sibling Java component", _component_runtime(delta, "java-runtime-gamma", 21) == gamma)
        delta_mac = runtime_root / "java-runtime-delta" / "Contents" / "Home" / "bin" / exe
        gamma_mac = runtime_root / "java-runtime-beta" / "Contents" / "Home" / "bin" / exe
        delta_mac.parent.mkdir(parents=True)
        gamma_mac.parent.mkdir(parents=True)
        delta_mac.write_bytes(b"x")
        gamma_mac.write_bytes(b"x")
        check("macOS nested sibling Java component", _component_runtime(delta_mac, "java-runtime-beta", 21) == gamma_mac)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_memory_probe() -> None:
    print("memory probe")
    from launcher.platform import memory

    amount = memory.total_physical_memory_mb()
    check("physical memory probe returns positive MiB", isinstance(amount, int) and amount >= 512, amount)
    check("unknown OS fallback is 8192", memory._FALLBACK_MB == 8192)


def main() -> int:
    test_target_mapping()
    test_mirror_and_release()
    test_tar_safety()
    test_install_payloads()
    test_scan_helpers()
    test_memory_probe()
    print(f"\n{COUNT} checks, {len(FAILURES)} failures")
    if FAILURES:
        for item in FAILURES:
            print(" -", item)
        return 1
    print("STAGE3 PLATFORM JAVA ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
