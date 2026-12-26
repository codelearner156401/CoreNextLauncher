"""Stage-4 release/legal checks for CoreNextLauncher 2.1.14 (offline).

Run from the project root:

    python -B tests/test_2_1_14_release_artifacts.py

These checks do not require network; online deployment is recorded separately
in docs/RELEASE_2.1.14.md.
"""

from __future__ import annotations

import hashlib
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAILURES: list[str] = []
COUNT = 0


def check(name: str, condition: bool, detail: object = "") -> None:
    global COUNT
    COUNT += 1
    if condition:
        print("  PASS ", name)
    else:
        print("  FAIL ", name, "->", detail)
        FAILURES.append(name)


def main() -> int:
    print("license texts")
    expected = {
        "LGPL-3.0.txt": "e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118",
        "GPL-3.0.txt": "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986",
        "Apache-2.0.txt": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
    }
    for name, digest in expected.items():
        path = ROOT / "licenses" / name
        raw = path.read_bytes() if path.is_file() else b""
        check(f"licenses/{name} exists", path.is_file(), path)
        check(f"{name} canonical SHA-256", hashlib.sha256(raw).hexdigest() == digest, len(raw))
    check("project LICENSE remains MIT", (ROOT / "LICENSE").read_text(encoding="utf-8", errors="replace").startswith("MIT License"))
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8", errors="replace")
    check("notices describes onedir Qt distribution", "onedir" in notices and "单文件可执行程序（onefile）" not in notices)
    check("notices lists PyInstaller bootloader license", "PyInstaller bootloader" in notices)
    check("PyInstaller license bundle present", (ROOT / "licenses" / "PyInstaller" / "COPYING.txt").is_file())

    print("global version / docs")
    from launcher import APP_VERSION

    check("APP_VERSION == 2.1.14", APP_VERSION == "2.1.14", APP_VERSION)
    readme = (ROOT / "README.md").read_text(encoding="utf-8", errors="replace")
    check("README version 2.1.14", "`版本 2.1.14`" in readme)
    check("README build path updated", "packaging/windows/CoreNextLauncher.spec" in readme and "build/win-2.1.14-dist" in readme)
    website = (ROOT / "website" / "index.html").read_text(encoding="utf-8", errors="replace")
    check(
        "website title/version is 2.1.14",
        "<title>CoreNextLauncher 2.1.14" in website
        and 'content="CoreNextLauncher 2.1.14' in website
        and "2.0.12 更新日志" not in website,
    )
    check("website labels Windows release", "Windows 修复版" in website and "Windows 版" in website)
    check("website does not claim Linux/macOS release", "Linux/macOS 适配尚未完成" in website)
    check("website links GitHub v2.1.14 release", "releases/tag/v2.1.14" in website)
    check("website explains full zip extraction", "完整解压" in website and "CoreNextLauncher.exe" in website)
    check("website changelog mentions onedir + 28% smaller", "onedir" in website and "28%" in website)
    check("website changelog mentions time machine failure visibility", "不再吞异常" in website)
    check("website changelog does not promise shipped Linux build", "Linux/macOS 客户端尚未完成" in website)

    print("release zip (if built)")
    archive = ROOT / "dist" / "CoreNextLauncher_2.1.14_Windows_x64.zip"
    if archive.is_file():
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
        check("zip contains onedir exe", "CoreNextLauncher/CoreNextLauncher.exe" in names)
        check("zip contains _internal payload", any(n.startswith("CoreNextLauncher/_internal/") for n in names))
        check("zip contains full GPLv3", any(n.endswith("licenses/GPL-3.0.txt") for n in names))
        check("zip contains full LGPLv3", any(n.endswith("licenses/LGPL-3.0.txt") for n in names))
        check("zip contains third-party notices", any(n.endswith("THIRD_PARTY_NOTICES.md") for n in names))
        check("zip contains inner kernel", any(n.endswith("build/mc_core.exe") for n in names))
        check("zip has expected one top-level folder", all(n.startswith("CoreNextLauncher/") for n in names), names[:2])
    else:
        print("  SKIP  release zip not present in this checkout")

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURES:")
        for item in FAILURES:
            print("  -", item)
        return 1
    print(f"ALL {COUNT} RELEASE / LEGAL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
