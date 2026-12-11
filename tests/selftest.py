"""Self-test for the CoreNextLauncher service layer and the Qt UI.

Run from the project root:

    python tests/selftest.py

No network access is required: HTTP calls are replaced with local fixtures and
the Minecraft server ping is answered by a tiny in-process server.
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TEST_HOME = tempfile.mkdtemp(prefix="cnl-selftest-")
atexit.register(shutil.rmtree, _TEST_HOME, True)
os.environ["CORENEXTLAUNCHER_HOME"] = _TEST_HOME

from launcher import APP_VERSION, dev_state, paths
from launcher.config import CONFIG_PATH, AppConfig, load_config, save_config
from launcher.dev_state import STATE_PATH as DEV_STATE_PATH
from launcher.services import (
    backup,
    crash,
    instances,
    jvm,
    modpack,
    mods,
    screenshots,
    servers,
    update_feed,
)

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  PASS  {name}")
    else:
        print(f"  FAIL  {name} {detail}")
        FAILURES.append(name)


def expect_raises(name: str, function, exception: type) -> None:
    try:
        function()
    except exception:
        print(f"  PASS  {name}")
        return
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL  {name} (unexpected {type(exc).__name__}: {exc})")
        FAILURES.append(name)
        return
    print(f"  FAIL  {name} (no exception)")
    FAILURES.append(name)


# --------------------------------------------------------------------- fixtures
def make_mod_jar(path: Path, mod_id: str, name: str, version: str, depends: dict | None = None) -> None:
    payload = {
        "schemaVersion": 1,
        "id": mod_id,
        "name": name,
        "version": version,
        "description": f"{name} test fixture",
        "depends": depends or {},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("fabric.mod.json", json.dumps(payload))
        archive.writestr("assets/readme.txt", "fixture")


def make_png(path: Path, width: int = 320, height: int = 180) -> None:
    import zlib

    raw = b""
    for _ in range(height):
        raw += b"\x00" + bytes([40, 80, 160]) * width

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw))
    png += chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


def build_game_dir(root: Path) -> Path:
    game = root / "game"
    (game / "versions" / "1.20.1").mkdir(parents=True, exist_ok=True)
    (game / "versions" / "1.20.1" / "1.20.1.json").write_text(
        json.dumps({"id": "1.20.1", "type": "release", "mainClass": "net.minecraft.client.main.Main"}),
        encoding="utf-8",
    )
    make_mod_jar(game / "mods" / "sodium.jar", "sodium", "Sodium", "0.5.13", {"fabric-api": "*"})
    make_mod_jar(game / "mods" / "iris.jar.disabled", "iris", "Iris", "1.7.0")
    (game / "saves" / "world").mkdir(parents=True, exist_ok=True)
    (game / "saves" / "world" / "level.dat").write_bytes(b"level")
    make_png(game / "screenshots" / "2026-10-30_21.00.00.png")
    (game / "crash-reports").mkdir(parents=True, exist_ok=True)
    (game / "crash-reports" / "crash-2026-10-30_21.00.00-client.txt").write_text(
        "---- Minecraft Crash Report ----\n"
        "Description: Rendering screen\n"
        "Minecraft Version: 1.20.1\n"
        "Java Version: 17.0.8, Microsoft\n"
        "java.lang.OutOfMemoryError: Java heap space\n"
        "JVM Flags: -Xmx2G -Xms1G\n"
        "Fabric Mods: sodium 0.5.13, iris 1.7.0\n",
        encoding="utf-8",
    )
    (game / "logs").mkdir(parents=True, exist_ok=True)
    (game / "logs" / "latest.log").write_text("[21:00:00] [main/INFO]: test\n", encoding="utf-8")
    return game


# ----------------------------------------------------------------------- tests
def test_config(root: Path) -> None:
    print("config")
    config = AppConfig(backup_keep=99, ai_model="  deepseek-chat  ")
    config.normalized()
    check("backup_keep clamped", config.backup_keep == 30, str(config.backup_keep))
    check("ai_model trimmed", config.ai_model == "deepseek-chat", config.ai_model)
    path = root / "config.json"
    save_config(config, path)
    loaded = load_config(path)
    check("config roundtrip", loaded.backup_keep == 30 and loaded.ai_model == "deepseek-chat")
    legacy = root / "legacy_config.json"
    legacy.write_text(
        json.dumps(
            {
                "game_dir": str(root),
                "offline": True,
                "offline_ack": True,
                "developer_unlocked": True,
            }
        ),
        encoding="utf-8",
    )
    migrated = load_config(legacy)
    keys = migrated.to_dict()
    check(
        "legacy developer/offline keys ignored",
        "offline" not in keys
        and "offline_ack" not in keys
        and "developer_unlocked" not in keys,
    )
    check(
        "jvm defaults",
        loaded.jvm_preset == "auto" and loaded.jvm_args == [],
        f"{loaded.jvm_preset} {loaded.jvm_args}",
    )
    check(
        "animation speed clamped in config",
        AppConfig(animation_speed=9.0).normalized().animation_speed == 2.5,
    )
    check(
        "three theme profiles",
        set(AppConfig().normalized().theme_profiles) == {"liquid", "frosted", "html"},
    )
    jvm_config = AppConfig(
        jvm_preset="g1",
        jvm_args=["-XX:+UseG1GC", " -XX:+UseG1GC ", "", "-Xss4M"],
    ).normalized()
    check(
        "jvm args sanitised",
        jvm_config.jvm_args == ["-XX:+UseG1GC", "-Xss4M"],
        str(jvm_config.jvm_args),
    )
    check("invalid jvm preset falls back", AppConfig(jvm_preset="bogus").normalized().jvm_preset == "auto")


def test_workspace() -> None:
    print("workspace")
    workspace = paths.ensure_workspace()
    check("workspace uses env override", str(workspace.root) == _TEST_HOME, str(workspace.root))
    for name, folder in (
        ("config", workspace.config),
        ("kernel", workspace.kernel),
        ("instances", workspace.instances),
        ("cache", workspace.cache),
        ("logs", workspace.logs),
        ("exports", workspace.exports),
        ("skins", workspace.skins),
    ):
        check(f"workspace {name} dir", folder.is_dir(), str(folder))
    check(
        "default instance created",
        (workspace.instances / "default").is_dir(),
        str(workspace.instances),
    )
    kernel = paths.deploy_kernel()
    has_source = (paths.app_root() / "build" / "mc_core.exe").is_file()
    check("kernel deployed", kernel.is_file() or not has_source, str(kernel))


def test_instances(game: Path) -> None:
    print("instances")
    paths.ensure_workspace()
    source = instances.create_instance("clone-source")
    (source / "versions" / "1.20.1").mkdir(parents=True, exist_ok=True)
    (source / "versions" / "1.20.1" / "1.20.1.json").write_text(
        json.dumps({"id": "1.20.1"}), encoding="utf-8"
    )
    make_mod_jar(source / "mods" / "sodium.jar", "sodium", "Sodium", "0.5.13")
    (source / "saves" / "world").mkdir(parents=True, exist_ok=True)
    (source / "saves" / "world" / "level.dat").write_bytes(b"level")
    (source / "logs").mkdir(parents=True, exist_ok=True)
    (source / "logs" / "latest.log").write_text("log", encoding="utf-8")

    cloned = instances.clone_instance(source, "clone-full", include_saves=True)
    check("clone versions copied", (cloned / "versions" / "1.20.1" / "1.20.1.json").is_file())
    check("clone mods copied", (cloned / "mods" / "sodium.jar").is_file())
    check("clone saves copied", (cloned / "saves" / "world" / "level.dat").is_file())
    check("clone skips logs", not (cloned / "logs").exists())

    lite = instances.clone_instance(source, "clone-lite", include_saves=False)
    check("clone without saves", not (lite / "saves").exists())
    check("clone still copies mods", (lite / "mods" / "sodium.jar").is_file())

    names = {item.name for item in instances.list_instances()}
    check("instances listed", {"clone-source", "clone-full", "clone-lite"} <= names, str(names))
    instances.delete_instance("clone-full")
    instances.delete_instance("clone-lite")
    instances.delete_instance("clone-source")
    check("instance deleted", not (instances.root_dir() / "clone-full").exists())


def test_jvm() -> None:
    print("jvm recommendation")
    cases = (
        (8192, 4096, 1024),
        (16384, 6144, 1536),
        (32768, 8192, 2048),
        (65536, 16384, 4096),
    )
    for total, max_mb, min_mb in cases:
        advice = jvm.recommend_memory(total)
        check(
            f"memory advice for {total} MB",
            (advice.max_mb, advice.min_mb) == (max_mb, min_mb),
            f"{advice.max_mb}/{advice.min_mb}",
        )
    check("g1 preset args", "-XX:+UseG1GC" in jvm.preset_args("g1"))
    check("zgc preset args", jvm.preset_args("zgc") == ["-XX:+UseZGC"])
    check("auto preset empty", jvm.preset_args("auto") == [])
    check(
        "preset detection",
        jvm.preset_for_args(["-XX:+UseZGC"]) == "zgc"
        and jvm.preset_for_args(["-XX:+UseG1GC", "-XX:+AlwaysPreTouch"]) == "performance",
    )
    check("sanitize drops newlines", jvm.sanitize_args(["-Xmx4G\n", "-Xss4M"]) == ["-Xss4M"])
    check("sanitize caps duplicates", jvm.sanitize_args(["-Xss4M", "-Xss4M"]) == ["-Xss4M"])


def test_isolation(root: Path) -> None:
    print("isolation")
    from launcher.services import isolation

    instance = root / "isolation-instance"
    version_dir = instance / "versions" / "1.20.1"
    version_dir.mkdir(parents=True)
    (version_dir / "1.20.1.json").write_text("{}", encoding="utf-8")
    (instance / "mods").mkdir()
    (instance / "mods" / "shared.jar").write_text("jar", encoding="utf-8")
    isolation.set_isolation(instance, "1.20.1", True, migrate=True)
    check("isolation enabled", isolation.is_enabled(instance, "1.20.1"))
    check("isolation copies mods", (version_dir / "mods" / "shared.jar").is_file())
    check(
        "isolation changes game dir",
        isolation.game_dir(instance, "1.20.1") == version_dir,
    )
    (version_dir / "mods" / "isolated.jar").write_text("jar", encoding="utf-8")
    isolation.set_isolation(instance, "1.20.1", False, migrate=True)
    check("isolation disabled", not isolation.is_enabled(instance, "1.20.1"))
    check("isolation merges back", (instance / "mods" / "isolated.jar").is_file())


def test_skins(root: Path) -> None:
    print("skins")
    from PySide6.QtGui import QColor, QImage

    from launcher.services import skins

    image = QImage(64, 64, QImage.Format.Format_ARGB32)
    image.fill(QColor("#e0ac69"))
    source = root / "skin-test.png"
    image.save(str(source))
    check("skin model steve", skins.detect_model(image) == "steve")
    entry = skins.import_skin(source, "自测皮肤")
    check("skin imported", entry.path.is_file() and entry.model == "steve")
    check("skin listed", any(item.path == entry.path for item in skins.list_skins()))
    skins.delete_skin(entry)
    check("skin deleted", not entry.path.exists())


def test_account_cache() -> None:
    print("account cache")
    from launcher.account import Account

    fresh = Account(
        name="Steve",
        uuid="0",
        access_token="token",
        expires_at=time.time() - 10,
        cached_at=time.time(),
    )
    stale = Account(
        name="Steve",
        uuid="0",
        access_token="token",
        expires_at=time.time() - 10,
        cached_at=time.time() - 31 * 86400,
    )
    check("credentials cached within 30 days", fresh.within_cache(30))
    check("stale credentials rejected", not stale.within_cache(30))


def test_dev_state(root: Path) -> None:
    print("developer state")
    path = root / "developer_state.json"
    state = dev_state.reset_state(path)
    check(
        "startup reset disables everything",
        not state.developer_unlocked and not state.offline and not state.offline_ack,
    )
    path.write_text(
        json.dumps({"developer_unlocked": True, "offline": True, "offline_ack": True}),
        encoding="utf-8",
    )
    check("tampered file is readable", dev_state.read_state(path).offline_active)
    state = dev_state.reset_state(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    check(
        "reset wipes persisted flags",
        raw.get("developer_unlocked") is False
        and raw.get("offline") is False
        and raw.get("offline_ack") is False,
    )
    check("reset returns disabled state", not state.developer_unlocked and not state.offline)
    dev_state.save_state(dev_state.DeveloperState(True, True, True), path)
    check("session state can be saved", dev_state.read_state(path).offline_active)
    dev_state.save_state(dev_state.DeveloperState(True, True, False), path)
    check(
        "offline without acknowledgement stays disabled",
        not dev_state.read_state(path).offline_active,
    )
    dev_state.reset_state(path)


def test_crash(game: Path) -> None:
    print("crash analysis")
    analysis = crash.analyze(game)
    check("crash report found", analysis is not None)
    if analysis is None:
        return
    titles = [finding.title for finding in analysis.findings]
    check("OOM detected", "内存不够用" in titles, str(titles))
    check("game version parsed", analysis.game_version == "1.20.1", analysis.game_version)
    check("java version parsed", "17.0.8" in analysis.java_version, analysis.java_version)
    check("advice mentions memory", "内存" in crash.plain_text(analysis))
    since = crash.analyze_since(game, time.time() - 5)
    check("analyze_since recent", since is not None)
    old = crash.analyze_since(game, time.time() + 60)
    check("analyze_since future", old is None)


def test_mods(game: Path) -> None:
    print("mod management")
    loaded, _folder = mods.load_mods(game)
    check("mods loaded", len(loaded) == 2, str(len(loaded)))
    check("disabled detected", any(not item.enabled for item in loaded))
    sodium = next(item for item in loaded if item.mod_id == "sodium")
    check("metadata read", sodium.name == "Sodium" and sodium.version == "0.5.13")
    report = mods.scan_conflicts(loaded)
    check("missing dependency detected", any(dep == "fabric-api" for _s, dep, _j in report.missing))
    new_path = mods.set_mod_enabled(sodium.path, False)
    check("disable renames jar", new_path.name.endswith(".jar.disabled"), new_path.name)
    check("file exists after rename", new_path.is_file())
    again = mods.set_mod_enabled(new_path, True)
    check("enable restores name", again.name == "sodium.jar", again.name)


def test_backup(game: Path) -> None:
    print("save backup")
    first = backup.backup_saves(game, keep=2)
    check("first backup created", len(first.created) == 1, str(first.created))
    second = backup.backup_saves(game, keep=2)
    check("unchanged world skipped", not second.created and second.skipped)
    level = game / "saves" / "world" / "level.dat"
    time.sleep(0.02)
    level.write_bytes(b"level changed")
    os.utime(level, (time.time() + 1, time.time() + 1))
    third = backup.backup_saves(game, keep=2)
    check("changed world backed up", len(third.created) == 1)
    archives = list(backup.backups_dir(game).glob("world_*.zip"))
    check("retention applied", len(archives) <= 2, str(archives))
    with zipfile.ZipFile(third.created[0]) as archive:
        check("zip contains world", "world/level.dat" in archive.namelist())


def test_screenshots(game: Path) -> None:
    print("screenshots")
    items = screenshots.list_screenshots(game)
    check("screenshot listed", len(items) == 1, str(len(items)))
    if items:
        check("dimensions parsed", (items[0].width, items[0].height) == (320, 180), items[0].resolution)
    target = game / "screenshots" / "2026-10-30_21.00.00.png"
    screenshots.delete_screenshot(target)
    check("screenshot deleted", not target.exists())
    expect_raises("refuse delete outside screenshots", lambda: screenshots.delete_screenshot(game / "level.dat"), ValueError)
    make_png(target)


def make_mrpack(path: Path) -> None:
    index = {
        "formatVersion": 1,
        "game": "minecraft",
        "versionId": "1.0.0",
        "name": "Test Pack",
        "summary": "Self-test pack",
        "files": [
            {
                "path": "mods/example.jar",
                "hashes": {"sha1": "0" * 40},
                "env": {"client": "required", "server": "optional"},
                "downloads": ["https://example.invalid/example.jar"],
                "fileSize": 10,
            },
            {
                "path": "mods/server-only.jar",
                "hashes": {"sha1": "1" * 40},
                "env": {"client": "unsupported", "server": "required"},
                "downloads": ["https://example.invalid/server-only.jar"],
                "fileSize": 10,
            },
        ],
        "dependencies": {"minecraft": "1.20.1", "fabric-loader": "0.16.10"},
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("modrinth.index.json", json.dumps(index))
        archive.writestr("overrides/config/example.toml", "enabled = true\n")
        archive.writestr("client-overrides/options.txt", "guiScale:2\n")


def test_modpack(root: Path) -> None:
    print("mrpack import")
    archive = root / "pack.mrpack"
    make_mrpack(archive)
    info = modpack.read_pack(archive)
    check("pack name", info.name == "Test Pack", info.name)
    check("mc version", info.mc_version == "1.20.1", info.mc_version)
    check("loader", info.loader == "fabric" and info.loader_version == "0.16.10")
    check("client files only", len(info.files) == 1, str(len(info.files)))
    check("override count", info.override_count == 2, str(info.override_count))
    game = root / "import-game"
    game.mkdir()
    written = modpack.extract_overrides(archive, game)
    check("overrides extracted", written == 2, str(written))
    check("nested file", (game / "config" / "example.toml").is_file())
    (game / "config" / "example.toml").unlink()
    (game / "options.txt").write_text("guiScale:4\n", encoding="utf-8")
    written_again = modpack.extract_overrides(archive, game, overwrite=False)
    check("only missing override written", written_again == 1, str(written_again))
    check("existing override preserved", (game / "options.txt").read_text() == "guiScale:4\n")
    written_force = modpack.extract_overrides(archive, game, overwrite=True)
    check("overwrite honoured", written_force == 2, str(written_force))
    bad = root / "bad.mrpack"
    with zipfile.ZipFile(bad, "w") as archive_zip:
        archive_zip.writestr("readme.txt", "not a pack")
    expect_raises("reject non-mrpack", lambda: modpack.read_pack(bad), modpack.ModpackError)


class FakeMinecraftServer(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self._stop = threading.Event()

    @staticmethod
    def _varint(value: int) -> bytes:
        out = bytearray()
        while True:
            byte = value & 0x7F
            value >>= 7
            if value:
                out.append(byte | 0x80)
            else:
                out.append(byte)
                return bytes(out)

    @staticmethod
    def _read_varint(conn: socket.socket) -> int:
        result = 0
        for shift in range(0, 35, 7):
            byte = conn.recv(1)[0]
            result |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return result
        return result

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _addr = self.sock.accept()
            except OSError:
                return
            try:
                conn.settimeout(3)
                self._read_varint(conn)  # packet length
                self._read_varint(conn)  # packet id (handshake)
                self._read_varint(conn)  # protocol
                length = self._read_varint(conn)
                conn.recv(length)  # host
                conn.recv(2)  # port
                self._read_varint(conn)  # next state
                self._read_varint(conn)  # status packet length
                self._read_varint(conn)  # status packet id
                status = {
                    "version": {"name": "1.20.1", "protocol": 763},
                    "players": {"max": 20, "online": 3, "sample": [{"name": "Steve"}]},
                    "description": {"text": "Hello ", "extra": [{"text": "World"}]},
                    "favicon": "data:image/png;base64,AAAA",
                }
                payload = json.dumps(status).encode()
                body = b"\x00" + self._varint(len(payload)) + payload
                conn.sendall(self._varint(len(body)) + body)
            except (OSError, IndexError):
                pass
            finally:
                conn.close()

    def stop(self) -> None:
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass


def test_servers() -> None:
    print("server ping")
    host, port = servers.split_address("example.com:25566")
    check("address split", (host, port) == ("example.com", 25566))
    host, port = servers.split_address("[::1]:25565")
    check("ipv6 split", (host, port) == ("::1", 25565))
    fake = FakeMinecraftServer()
    fake.start()
    try:
        status = servers.ping("127.0.0.1", fake.port, timeout=3)
        check("server online", status.online, status.error)
        check("motd flattened", status.motd == "Hello World", status.motd)
        check("players parsed", (status.players_online, status.players_max) == (3, 20))
        check("version parsed", status.version_name == "1.20.1")
        check("sample parsed", status.sample == ["Steve"])
        check("latency measured", status.latency_ms >= 0)
    finally:
        fake.stop()
    offline = servers.ping("127.0.0.1", 1, timeout=0.6)
    check("offline handled", not offline.online and offline.error)


def test_update_feed() -> None:
    print("update feed")
    check("version parse", update_feed.parse_version("v1.9.4") == (1, 9, 4))
    check("newer detected", update_feed.is_newer("v1.10.0", "1.9.9"))
    check("same not newer", not update_feed.is_newer("v1.9.4", "1.9.4"))
    check("older not newer", not update_feed.is_newer("v1.0.0", APP_VERSION))
    check("current not newer", not update_feed.is_newer(APP_VERSION, APP_VERSION))

    # Flat manifest (the shape the release server returns today).
    flat = update_feed.parse_manifest(
        {
            "version": "2.0.12",
            "changelog": "修复若干问题",
            "download_url": "https://x/app.zip",
            "published_at": "2026-12-01",
        }
    )
    check("flat version", flat.version == "2.0.12", flat.version)
    check("flat changelog", flat.changelog == "修复若干问题")
    check("flat download", flat.download_url == "https://x/app.zip")
    check("flat newer", update_feed.is_newer(flat.version, APP_VERSION))

    # Nested + aliased manifest must parse to the same thing.
    nested = update_feed.parse_manifest(
        {"data": {"tag_name": "v2.0.11", "body": "A\nB", "url": "https://y/app.zip"}}
    )
    check("nested version", nested.version == "2.0.11", nested.version)
    check("nested changelog", nested.changelog == "A\nB")
    check("nested download", nested.download_url == "https://y/app.zip")

    # Asset-only manifest.
    asset_only = update_feed.parse_manifest(
        {
            "latest_version": "2.0.12",
            "assets": [{"browser_download_url": "https://z/app.zip"}],
        }
    )
    check("asset version", asset_only.version == "2.0.12")
    check("asset download", asset_only.download_url == "https://z/app.zip")

    # A manifest without a version is an error, not a silent "up to date".
    try:
        update_feed.parse_manifest({"changelog": "x"})
    except update_feed.UpdateFeedError:
        check("missing version rejected", True)
    else:
        check("missing version rejected", False)

    # The exact Cloudflare Worker contract.
    worker = update_feed.parse_manifest(
        {
            "latest_version": "2.0.10",
            "download_url": "https://wwbix.lanzouu.com/b01i62i8qb",
            "changelog": "更新说明...",
            "force_update": False,
        }
    )
    check("worker version", worker.version == "2.0.10", worker.version)
    check("worker download", worker.download_url.startswith("https://wwbix.lanzouu.com/"))
    check("worker changelog", worker.changelog == "更新说明...")
    check("worker force_update false", worker.mandatory is False)
    forced = update_feed.parse_manifest({"latest_version": "2.0.11", "force_update": True})
    check("worker force_update true", forced.mandatory is True)

    # "v2.0.10" and "2.0.10" describe the same build in either direction.
    for left, right in (
        ("v2.0.10", "2.0.10"),
        ("2.0.10", "v2.0.10"),
        ("V2.0.10", "2.0.10"),
        ("2.0.10", "2.0.10.0"),
    ):
        check(f"same version {left}=={right}", update_feed.same_version(left, right))
    check("v2.0.11 is newer than 2.0.10", update_feed.is_newer("v2.0.11", "2.0.10"))
    check("v2.0.10 not newer than 2.0.10", not update_feed.is_newer("v2.0.10", "2.0.10"))
    check("current version not newer than itself",
          not update_feed.is_newer(APP_VERSION, APP_VERSION))


def test_legal_gate(root: Path) -> None:
    print("legal gate")
    from launcher.config import AppConfig
    from launcher.ui import eula_dialog

    check("eula_accepted defaults to False", AppConfig().normalized().eula_accepted is False)
    check(
        "non-bool eula value rejected",
        AppConfig(eula_accepted="yes").normalized().eula_accepted is False,
    )
    html = eula_dialog.build_document_html()
    for phrase in ("与 Mojang 无关联", "不提供盗版", "AI 辅助生成", "按现状提供", "不承担连带责任"):
        check(f"gate shows {phrase}", phrase in html)
    check("gate includes disclaimer", "免责声明" in html)
    check("gate includes third-party notices", "第三方组件声明" in html)
    with tempfile.TemporaryDirectory() as temp:
        cpath = Path(temp) / "c.json"
        accepted = AppConfig(eula_accepted=True).normalized()
        save_config(accepted, cpath)
        check("eula_accepted persists", load_config(cpath).eula_accepted is True)


def test_java_scan() -> None:
    print("java scan")
    from launcher.services import java_install

    expectations = {
        "1.8.9": 8,
        "1.12.2": 8,
        "1.16.5": 8,
        "1.17.1": 16,
        "1.20.1": 17,
        "1.20.4": 17,
        "1.20.6": 21,
        "1.21.1": 21,
        "1.21.4": 21,
        "26.2": 25,
    }
    for version, expected in expectations.items():
        check(
            f"java major for {version}",
            java_install.suggested_major(version) == expected,
            str(java_install.suggested_major(version)),
        )
    try:
        installs = __import__("launcher.services.java_scan", fromlist=["scan_java"]).scan_java(None)
    except Exception as exc:  # noqa: BLE001
        check("java scan runs", False, str(exc))
        return
    check("java scan returns list", isinstance(installs, list))
    check(
        "java entries well formed",
        all(item.path and item.major >= 0 for item in installs),
        str(installs[:2]),
    )


def test_ui(root: Path) -> None:
    print("ui construction")
    from PySide6.QtWidgets import QApplication

    from launcher import theme
    from launcher.core_client import CoreClient
    from launcher.main_window import MainWindow

    game = build_game_dir(root)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    # The UI test runs from the source tree, where the launcher stores its
    # config next to main.py.  Preserve any real config and put it back.
    original_config = CONFIG_PATH.read_bytes() if CONFIG_PATH.is_file() else None
    original_dev_state = DEV_STATE_PATH.read_bytes() if DEV_STATE_PATH.is_file() else None
    theme.apply_theme(app, "dark")
    check(
        "dark stylesheet includes toolbox rules",
        "QTableWidget#ModTable" in app.styleSheet()
        and "QFrame#DropZone" in app.styleSheet(),
    )
    config = AppConfig(game_dir=str(game), java_path="java")
    window = MainWindow(CoreClient(), config)
    window.show()
    for _ in range(25):
        app.processEvents()
        time.sleep(0.03)
    check("main tabs", window.tabs.count() == 7)
    check(
        "settings tab is last",
        window.tabs.tab_bar.tabText(window.tabs.count() - 1) == "设置",
        window.tabs.tab_bar.tabText(window.tabs.count() - 1),
    )
    check(
        "start page present",
        window.start_page is not None
        and window.tabs.tab_bar.tabText(0) == "启动",
    )
    window.open_version_browser()
    for _ in range(4):
        app.processEvents()
        time.sleep(0.02)
    check(
        "version browser is a subpage",
        window.tabs.stack.count() == window.tabs.count() + 1,
        str(window.tabs.stack.count()),
    )
    window.tabs.stack.currentWidget().back_button.click()
    for _ in range(15):
        app.processEvents()
        time.sleep(0.03)
    check(
        "subpage back returns to base tab",
        window.tabs.stack.count() == window.tabs.count(),
        str(window.tabs.stack.count()),
    )
    check("subpage back restores start page", type(window.tabs.stack.currentWidget()).__name__ == "StartPage")
    window.open_skin_page()
    for _ in range(4):
        app.processEvents()
        time.sleep(0.02)
    check("skin page is a subpage", type(window.tabs.stack.currentWidget()).__name__ == "SkinPage")
    window.tabs.stack.currentWidget().back_button.click()
    for _ in range(15):
        app.processEvents()
        time.sleep(0.03)

    check(
        "frameless window buttons",
        hasattr(window, "min_button")
        and hasattr(window, "max_button")
        and hasattr(window, "close_button"),
    )
    window.settings_page.style_combo.setCurrentIndex(
        window.settings_page.style_combo.findData("frosted")
    )
    for _ in range(5):
        app.processEvents()
        time.sleep(0.02)
    from launcher import theme as theme_module

    check("theme style switches live", theme_module.current_style() == "frosted")
    check("frosted uses light base", theme_module.current_theme() == "light")
    window.settings_page.style_combo.setCurrentIndex(
        window.settings_page.style_combo.findData("liquid")
    )
    window.settings_page.animation_speed_slider.setValue(250)
    from launcher import anim as anim_module

    check("animation speed clamped", anim_module.speed() == 2.5)
    window.settings_page.animation_speed_slider.setValue(100)
    check(
        "developer/offline reset on startup",
        not window.dev_state.developer_unlocked
        and not window.settings_page.developer_state().offline_active,
    )
    check("developer card hidden at startup", window.settings_page.dev_card.isHidden())
    window.toolbox_page.set_game_dir(str(game))
    window.tabs.setCurrentIndex(3)
    for index in range(window.toolbox_page.tabs.count()):
        window.toolbox_page.tabs.setCurrentIndex(index)
        for _ in range(12):
            app.processEvents()
            time.sleep(0.03)
    check("mods table rows", window.toolbox_page.mods_tab.table.rowCount() == 2)
    mods_tab = window.toolbox_page.mods_tab
    mods_tab.table.selectAll()
    mods_tab._batch_set_enabled(False)
    for _ in range(20):
        app.processEvents()
        time.sleep(0.03)
    check(
        "batch disable renames every mod",
        len(list((game / "mods").glob("*.jar.disabled"))) == 2,
        str(list((game / "mods").iterdir())),
    )
    mods_tab.table.selectAll()
    mods_tab._batch_set_enabled(True)
    for _ in range(20):
        app.processEvents()
        time.sleep(0.03)
    check(
        "batch enable restores every mod",
        len(list((game / "mods").glob("*.jar"))) == 2,
        str(list((game / "mods").iterdir())),
    )
    check("saves listed", window.toolbox_page.shortcuts_tab.save_list.count() == 1)
    check("screenshots loaded", len(window.toolbox_page.screenshots_tab.items) == 1)
    check(
        "diagnose finds report",
        "crash" in window.toolbox_page.diagnose_tab.report_info.text(),
        window.toolbox_page.diagnose_tab.report_info.text(),
    )
    check("instance page lists default", window.instance_page.table.rowCount() >= 1)
    window.settings_page._optimize_memory()
    check(
        "memory recommendation applied",
        window.settings_page.max_mem_combo.currentText().endswith("M"),
        window.settings_page.max_mem_combo.currentText(),
    )
    check("jvm editor populated", window.settings_page.jvm_args_list.count() >= 1)
    for _ in range(7):
        window.settings_page._on_version_clicked()
    for _ in range(3):
        app.processEvents()
        time.sleep(0.02)
    check(
        "developer mode can be unlocked for the session",
        window.settings_page.developer_state().developer_unlocked
        and window.dev_state.developer_unlocked,
    )
    check("developer card shown after unlock", not window.settings_page.dev_card.isHidden())
    check("cached login disabled by default", not window.settings_page.cached_login_enabled())
    window.settings_page.cached_login_check.setChecked(True)
    check("cached login can be enabled explicitly", window.settings_page.cached_login_enabled())
    window.settings_page.cached_login_check.setChecked(False)
    check("developer state persisted for the session", DEV_STATE_PATH.is_file())
    window._on_theme_changed("light")
    for _ in range(6):
        app.processEvents()
        time.sleep(0.02)
    check("light stylesheet applied", "QTableWidget#ModTable" in app.styleSheet())
    window._on_theme_changed("dark")
    app.processEvents()
    window.close()
    for _ in range(5):
        app.processEvents()
        time.sleep(0.02)
    check("window closed", not window.isVisible())
    check(
        "developer/offline reset on close",
        not dev_state.read_state(DEV_STATE_PATH).developer_unlocked,
    )
    if original_config is None:
        CONFIG_PATH.unlink(missing_ok=True)
    else:
        CONFIG_PATH.write_bytes(original_config)
    if original_dev_state is None:
        DEV_STATE_PATH.unlink(missing_ok=True)
    else:
        DEV_STATE_PATH.write_bytes(original_dev_state)


def main() -> int:
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        game = build_game_dir(root)
        test_config(root)
        test_workspace()
        test_instances(game)
        test_jvm()
        test_account_cache()
        test_isolation(root)
        test_skins(root)
        test_dev_state(root)
        test_crash(game)
        test_mods(game)
        test_backup(game)
        test_screenshots(game)
        test_modpack(root)
        test_servers()
        test_update_feed()
        test_legal_gate(root)
        test_java_scan()
        test_ui(root)
    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILED: " + ", ".join(FAILURES))
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
