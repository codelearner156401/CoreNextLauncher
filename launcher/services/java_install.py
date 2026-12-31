"""Download and unpack a Temurin JDK from the Adoptium API.

Used when no suitable Java is installed: the archive is fetched with a size
and SHA-256 check, extracted under ``CoreNextLauncher/kernel/runtime`` next to the program
and the resulting ``java.exe`` is returned so the launcher can select it
immediately.
"""

from __future__ import annotations

import re
import shutil
import stat
import tarfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..constants import ADOPTIUM_API
from ..paths import kernel_dir
from ..platform.java import current_target, java_executable_name
from ..platform.runtime import ensure_executable
from . import net

# v2.0.11: 国内可直连的 Adoptium 归档镜像，按顺序尝试；全部失败才回落到
# Adoptium API 返回的原地址（通常是 github.com）。文件名全部一致，所以
# 元数据仍以 Adoptium API 为准（版本号、大小、SHA-256 校验不变）。
ADOPTIUM_MIRRORS: tuple[str, ...] = (
    "https://mirrors.tuna.tsinghua.edu.cn/Adoptium",
    "https://mirrors.aliyun.com/adoptium",
)


def mirror_url(mirror: str, release: JavaRelease) -> str:
    """Build the mirror URL for *release* from a mirror base URL."""
    os_part = release.os_name or "windows"
    arch = release.architecture or "x64"
    return f"{mirror.rstrip('/')}/{release.major}/jdk/{arch}/{os_part}/{release.filename}"


def _mirror_ready(url: str) -> bool:
    """Cheap HEAD probe: does *url* exist and look like a downloadable file?"""
    try:
        with net.open_url(url, method="HEAD", timeout=10, retries=1) as response:
            length = int(response.headers.get("Content-Length") or 0)
            return length > 0 or int(response.status) == 200
    except Exception:
        return False


def _download_candidates(
    release: JavaRelease,
    progress: StageCallback | None = None,
) -> list[str]:
    """国内镜像优先（清华 → 阿里云），最后回到 Adoptium 原始地址。

    v2.0.12: 探测通过只是“候选”，不是“已成功”。镜像返回 200 但内容不一致
    （校验失败）或下载中途断流时，调用方会继续尝试下一个候选，而不是卡在
    第一个镜像上直接失败。原始地址始终排在最后，保证总有官方回退。
    """
    candidates: list[str] = []
    for mirror in ADOPTIUM_MIRRORS:
        url = mirror_url(mirror, release)
        if _mirror_ready(url):
            if progress:
                progress(f"已命中镜像源 {mirror.rsplit('/', 1)[-1] or mirror}", 0, release.size)
            candidates.append(url)
    if release.url and release.url not in candidates:
        candidates.append(release.url)
    return candidates

StageCallback = Callable[[str, int, int], None]
CancelCallback = Callable[[], bool]

ARCHIVE_NAME_RE = re.compile(r"OpenJDK\d+U-jdk_(?P<arch>[^_]+)_windows_hotspot", re.IGNORECASE)


@dataclass
class JavaRelease:
    major: int
    version: str
    vendor: str
    url: str
    filename: str
    size: int
    sha256: str
    release_name: str = ""
    # Adoptium API tokens ("windows"/"linux"/"mac", "x64"/"aarch64").
    # Defaults preserve old Windows JavaRelease constructors/tests.
    os_name: str = "windows"
    architecture: str = "x64"

    @property
    def label(self) -> str:
        return f"Temurin {self.version}（{self.major}）"


def _architecture() -> str:
    return current_target().arch


def resolve_release(major: int = 21, architecture: str | None = None) -> JavaRelease:
    """Ask Adoptium for the newest Temurin JDK of *major* for this OS/arch."""
    target = current_target()
    arch = architecture or target.arch
    query = net.query(
        {
            "architecture": arch,
            "image_type": "jdk",
            "os": target.adoptium_os,
            "vendor": "eclipse",
        }
    )
    data = net.get_json(f"{ADOPTIUM_API}/assets/latest/{int(major)}/hotspot?{query}")
    if not isinstance(data, list) or not data:
        raise net.NetworkError(f"Adoptium 没有返回 Java {major} 的下载信息")
    item = data[0]
    binary = item.get("binary") or {}
    package = binary.get("package") or {}
    version_info = item.get("version") or {}
    if not package.get("link"):
        raise net.NetworkError("Adoptium 返回的数据缺少下载地址")
    return JavaRelease(
        major=int(version_info.get("major") or major),
        version=str(version_info.get("openjdk_version") or version_info.get("semver") or major),
        vendor=str(item.get("vendor") or "Eclipse Adoptium"),
        url=str(package["link"]),
        filename=str(package.get("name") or f"temurin-{major}.zip"),
        size=int(package.get("size") or 0),
        sha256=str(package.get("checksum") or ""),
        release_name=str(item.get("release_name") or ""),
        os_name=target.adoptium_os,
        architecture=arch,
    )


def _safe_extract(archive: zipfile.ZipFile, target: Path) -> list[str]:
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    names = archive.namelist()
    for name in names:
        candidate = (target / name).resolve()
        # v2.0.12: relative_to() instead of startswith(): "C:/x-evil" starts
        # with "C:/x" but is outside the target directory.
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise net.NetworkError("压缩包内包含非法路径，已停止解压") from exc
    archive.extractall(target)
    return names


def _safe_extract_tar(archive: tarfile.TarFile, target: Path) -> list[str]:
    """Extract a Temurin ``.tar.gz``; allow only in-tree symlinks/hardlinks.

    Real Adoptium archives contain internal symlinks, so rejecting every link
    would reject the official JDK.  Validate link destinations first, then use
    Python's ``data`` extraction filter as a second layer against escapes,
    special devices and setuid bits.
    """
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    members = archive.getmembers()
    for member in members:
        candidate = (target / member.name).resolve(strict=False)
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise net.NetworkError("压缩包内包含非法路径，已停止解压") from exc
        if member.issym():
            link_target = (candidate.parent / member.linkname).resolve(strict=False)
            try:
                link_target.relative_to(root)
            except ValueError as exc:
                raise net.NetworkError("Java 压缩包包含指向目标目录外的符号链接，已拒绝解压") from exc
        elif member.islnk():
            link_target = (target / member.linkname).resolve(strict=False)
            try:
                link_target.relative_to(root)
            except ValueError as exc:
                raise net.NetworkError("Java 压缩包包含指向目标目录外的硬链接，已拒绝解压") from exc
        if not (member.isfile() or member.isdir()):
            if not (member.issym() or member.islnk()):
                raise net.NetworkError("Java 压缩包包含不支持的条目类型，已拒绝解压")
    archive.extractall(target, members=members, filter="data")
    return [member.name for member in members]


def _ensure_runtime_permissions(install_dir: Path, os_name: str) -> None:
    """Make Java's POSIX entry points executable after tar extraction."""
    if os_name == "windows":
        return
    for path in install_dir.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(install_dir).parts
        if "bin" in rel_parts or path.name in ("jspawnhelper", "jexec"):
            try:
                path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            except OSError:
                pass


def install_java(
    major: int = 21,
    progress: StageCallback | None = None,
    cancel: CancelCallback | None = None,
) -> Path:
    """Download + extract Temurin *major* and return the ``java`` executable."""
    if progress:
        progress("正在查询 Adoptium 最新版本…", 0, 0)
    release = resolve_release(major)
    runtime_root = kernel_dir() / "runtime"
    runtime_root.mkdir(parents=True, exist_ok=True)
    folder_name = f"temurin-{release.major}-{release.version.split('+')[0]}"
    install_dir = runtime_root / folder_name
    archive_path = runtime_root / release.filename

    if install_dir.is_dir():
        existing = _find_java(install_dir)
        if existing is not None:
            if progress:
                progress(f"已存在 {release.label}，直接使用", 1, 1)
            return existing

    if progress:
        progress(f"正在下载 {release.label}（{release.size / (1024 * 1024):.0f} MB）…", 0, release.size)

    last = {"done": 0, "total": release.size}

    def on_chunk(done: int, total: int) -> None:
        last["done"] = done
        last["total"] = total or release.size
        if progress:
            progress("正在下载 Java 运行时…", done, last["total"])

    candidates = _download_candidates(release, progress)
    last_error: Exception | None = None
    for index, download_url in enumerate(candidates):
        if cancel is not None and cancel():
            raise net.NetworkError("已取消 Java 安装")
        try:
            net.download(
                download_url,
                archive_path,
                expected_sha256=release.sha256 or None,
                expected_size=release.size or None,
                progress=on_chunk,
                cancel=cancel,
                timeout=120,
            )
            last_error = None
            break
        except Exception as exc:  # noqa: BLE001 - every failed source is retried
            last_error = exc
            if cancel is not None and cancel():
                raise net.NetworkError("已取消 Java 安装") from exc
            if progress and index + 1 < len(candidates):
                progress(f"下载源校验/连接失败，切换下一个源：{exc}", 0, release.size)
    if last_error is not None:
        raise last_error

    if cancel is not None and cancel():
        archive_path.unlink(missing_ok=True)
        raise net.NetworkError("已取消 Java 安装")

    if progress:
        progress("正在解压 Java 运行时…", 0, 0)
    temp_dir = runtime_root / f".{folder_name}.tmp"
    if temp_dir.exists():
        shutil.rmtree(temp_dir, ignore_errors=True)
    try:
        suffix = release.filename.lower()
        if suffix.endswith(".zip"):
            with zipfile.ZipFile(archive_path) as archive:
                names = _safe_extract(archive, temp_dir)
        elif suffix.endswith((".tar.gz", ".tgz")):
            with tarfile.open(archive_path, "r:gz") as archive:
                names = _safe_extract_tar(archive, temp_dir)
        else:
            raise net.NetworkError(f"不支持的 Java 归档格式：{release.filename}")
        java = _find_java(temp_dir, release.os_name)
        if java is None:
            raise net.NetworkError("解压后没有找到 Java 可执行文件，压缩包可能不完整")
        # Temurin archives wrap everything in a single jdk-21.x.y+z directory;
        # flatten that one level so the runtime folder layout stays predictable.
        top_entries = {name.split("/")[0] for name in names if name and not name.startswith("/")}
        top_entries.discard("")
        top_entries.discard(".")
        top_entries.discard("..")
        top = temp_dir / next(iter(top_entries)) if len(top_entries) == 1 else None
        if install_dir.exists():
            shutil.rmtree(install_dir, ignore_errors=True)
        if top is not None and top.is_dir() and _find_java(top, release.os_name) is not None:
            top.rename(install_dir)
            shutil.rmtree(temp_dir, ignore_errors=True)
        else:
            temp_dir.rename(install_dir)
        archive_path.unlink(missing_ok=True)
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise

    java = _find_java(install_dir, release.os_name)
    if java is None:
        raise net.NetworkError("Java 安装完成但找不到可执行文件")
    if release.os_name != "windows":
        _ensure_runtime_permissions(install_dir, release.os_name)
        ensure_executable(java)
    java = _find_java(install_dir, release.os_name)
    if java is None:
        raise net.NetworkError("Java 安装完成但找不到可执行文件")
    if progress:
        progress(f"Java 安装完成：{java}", 1, 1)
    return java


def _find_java(root: Path, os_name: str | None = None) -> Path | None:
    name = java_executable_name(os_name)
    patterns = (
        f"bin/{name}",
        f"Contents/Home/bin/{name}",
        f"*/bin/{name}",
        f"*/*/bin/{name}",
        f"*/*/*/bin/{name}",
        f"*/Contents/Home/bin/{name}",
        f"*/*/Contents/Home/bin/{name}",
        f"*/*/*/Contents/Home/bin/{name}",
    )
    for pattern in patterns:
        for candidate in root.glob(pattern):
            if candidate.is_file():
                return candidate
    return None


def suggested_major(mc_version: str, manifest_major: int | None = None) -> int:
    """Pick the Java major a Minecraft version expects."""
    if manifest_major:
        return int(manifest_major)
    match = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", str(mc_version or ""))
    if not match:
        return 21
    major = int(match.group(1))
    minor = int(match.group(2))
    patch = int(match.group(3) or 0)
    if major >= 26:
        # New version scheme (26.x) targets Java 25.
        return 25
    if major != 1:
        return 21
    if minor >= 21:
        return 21
    if minor == 20:
        # 1.20.5 switched from Java 17 to Java 21.
        return 21 if patch >= 5 else 17
    if minor >= 18:
        return 17
    if minor == 17:
        return 16
    return 8
