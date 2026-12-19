"""Regression tests for the v2.0.12 CNL Sentinel fix.

Run from the project root:

    python -B tests/test_sentinel_fix.py

Network is not required: a tiny fake Fabric API jar is written into the temp
``mods/`` folder.  The real bundled sentinel jars (built for 1.20.1 and 1.21.1)
are the files under test.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="cnl-sentinel-test-"))
os.environ.setdefault("CORENEXTLAUNCHER_HOME", str(_TMP / "home"))

from launcher.services import mods, optimizer, sentinel  # noqa: E402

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


def write_mod_jar(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("fabric.mod.json", json.dumps(payload))


def make_fabric_api(game: Path, mc: str) -> Path:
    path = game / "mods" / f"fabric-api-0.92.13+{mc}.jar"
    write_mod_jar(path, {"schemaVersion": 1, "id": "fabric-api", "version": "0.92.13+1.20.1"})
    return path


def fabric_raw(mc: str) -> dict:
    return {
        "id": f"fabric-loader-0.16.14-{mc}",
        "inheritsFrom": mc,
        "mainClass": "net.fabricmc.loader.impl.launch.knot.KnotClient",
        "libraries": [{"name": "net.fabricmc:fabric-loader:0.16.14"}],
    }


def new_game(name: str) -> Path:
    game = _TMP / name
    (game / "versions").mkdir(parents=True, exist_ok=True)
    (game / "mods").mkdir(parents=True, exist_ok=True)
    return game


def run() -> None:
    print("sentinel: compatibility")
    game = new_game("compat")
    for mc in ("1.20.1", "1.21.1"):
        vid = f"fabric-loader-0.16.14-{mc}"
        raw = fabric_raw(mc)
        c = sentinel.compatibility(game, vid, raw)
        check(f"fabric {mc} supported", c.supported, c.reason)
        check(f"fabric {mc} variant", c.resource_name == sentinel.jar_name(mc), c.resource_name)
        check(f"fabric {mc} resource exists", c.resource_path is not None)
        check(f"optimizer loader alias {mc}", optimizer.loader_of(vid, raw) == "fabric", optimizer.loader_of(vid, raw))
        plan = optimizer.plan_for_launch(game, vid, raw)
        check(f"optimizer plan {mc}", plan is not None and plan.loader == "fabric", plan)

    vanilla = {"id": "1.20.1", "mainClass": "net.minecraft.client.main.Main"}
    c = sentinel.compatibility(game, "1.20.1", vanilla)
    check("vanilla rejected", not c.supported and "Fabric" in c.reason, c)

    future = {"id": "26.2-Fabric 0.19.5", "mainClass": "net.fabricmc.loader.impl.launch.knot.KnotClient"}
    c = sentinel.compatibility(game, "26.2-Fabric 0.19.5", future)
    check("26.2 rejected", not c.supported and "26.2" in c.reason, c)

    old = {"id": "fabric-loader-0.16.14-1.19.4", "inheritsFrom": "1.19.4", "mainClass": "KnotClient"}
    c = sentinel.compatibility(game, "fabric-loader-0.16.14-1.19.4", old)
    check("1.19.4 rejected", not c.supported and "1.19.4" in c.reason, c)

    print("sentinel: bundled jars")
    for mc in ("1.20.1", "1.21.1"):
        jar = ROOT / "launcher" / "resources" / "mods" / sentinel.jar_name(mc)
        check(f"bundled jar {mc}", jar.is_file(), jar)
        if jar.is_file():
            meta = mods.read_mod_meta(jar)
            check(f"jar {mc} id", meta.get("mod_id") == "cnl_sentinel", meta.get("mod_id"))
            check(f"jar {mc} version", meta.get("version") == "1.0.1", meta.get("version"))
            depends = meta.get("depends") or {}
            check(f"jar {mc} mc range", depends.get("minecraft") == f"~{mc}", depends)
            check(f"jar {mc} needs api", depends.get("fabric-api") == "*", depends)

    print("sentinel: gating and variants")
    game = new_game("deploy")
    # The 2.0.11 bug: a legacy active sentinel already sits in a vanilla mods/.
    write_mod_jar(game / "mods" / "cnl_sentinel-1.0.0.jar", {"id": "cnl_sentinel", "version": "1.0.0"})
    check("legacy active before", len(sentinel.active_sentinel(game)) == 1)

    dep = sentinel.ensure_sentinel(game, "1.20.1", vanilla)
    check("vanilla does not inject", not dep.installed, dep.reason)
    check("vanilla disabled stale sentinel", len(sentinel.active_sentinel(game)) == 0)
    check("vanilla does not leave crash marker", not sentinel.disabled_marker(game))

    vid120 = "fabric-loader-0.16.14-1.20.1"
    raw120 = fabric_raw("1.20.1")
    dep = sentinel.ensure_sentinel(game, vid120, raw120)
    check("missing Fabric API blocks injection", not dep.installed and "Fabric API" in dep.reason, dep.reason)
    check("still no active sentinel without API", len(sentinel.active_sentinel(game)) == 0)

    api = make_fabric_api(game, "1.20.1")
    check("fabric api detected", sentinel.fabric_api_jar(game) == api)
    dep = sentinel.ensure_sentinel(game, vid120, raw120)
    check("1.20.1 injected with API", dep.installed and dep.path is not None and dep.path.name.endswith("mc1.20.1.jar"), dep)
    check("only one active 1.20.1", [p.name for p in sentinel.active_sentinel(game)] == [sentinel.jar_name("1.20.1")], sentinel.active_sentinel(game))
    if dep.path is not None:
        meta = mods.read_mod_meta(dep.path)
        check("deployed jar is the 1.20.1 build", meta.get("depends", {}).get("minecraft") == "~1.20.1", meta.get("depends"))

    dep2 = sentinel.ensure_sentinel(game, vid120, raw120)
    check("second deploy is idempotent", dep2.installed and dep2.already_active)

    vid121 = "fabric-loader-0.16.14-1.21.1"
    raw121 = fabric_raw("1.21.1")
    dep3 = sentinel.ensure_sentinel(game, vid121, raw121)
    check("1.21.1 injected", dep3.installed and dep3.path.name == sentinel.jar_name("1.21.1"), dep3)
    active_names = [p.name for p in sentinel.active_sentinel(game)]
    check("switch disables old variant", active_names == [sentinel.jar_name("1.21.1")], active_names)
    check("old variant kept disabled", (game / "mods" / (sentinel.jar_name("1.20.1") + ".disabled")).is_file())

    print("sentinel: crash auto-disable")
    changed = sentinel.auto_disable(game, "游戏异常退出（exit 1）", version_id=vid121)
    check("auto disable renamed active jar", bool(changed) and not sentinel.active_sentinel(game), changed)
    check("auto disabled jar exists", (game / "mods" / (sentinel.jar_name("1.21.1") + ".disabled")).is_file())
    check("marker reason recorded", "exit 1" in sentinel.disabled_reason(game), sentinel.disabled_reason(game))
    dep = sentinel.ensure_sentinel(game, vid121, raw121)
    check("next launch does not re-inject", not dep.installed and "自动禁用" in dep.reason, dep.reason)
    dep = sentinel.ensure_sentinel(game, vid121, raw121, force=True)
    check("manual force re-install clears marker", dep.installed and not sentinel.disabled_marker(game), dep.reason)
    check("force leaves one active", [p.name for p in sentinel.active_sentinel(game)] == [sentinel.jar_name("1.21.1")])

    dep = sentinel.ensure_sentinel(game, "1.20.1", vanilla)
    check("switching to vanilla disables active jar", not dep.installed and not sentinel.active_sentinel(game), dep.reason)
    check("incompatible switch writes no crash marker", not sentinel.disabled_marker(game))

    print("mods: sentinel excluded from bulk toggle")
    game2 = new_game("bulk")
    sentinel.ensure_sentinel(game2, vid120, raw120, require_fabric_api=False)
    write_mod_jar(game2 / "mods" / "sodium.jar", {"id": "sodium", "version": "0.5"})
    check("user mod makes modded mode", mods.mods_enabled(game2) is True)
    result = mods.set_all_mods_enabled(game2, False)
    check("bulk disable touches only user mod", result.get("changed") == 1, result)
    check("sentinel still active after purity toggle", len(sentinel.active_sentinel(game2)) == 1)
    check("user mod disabled", (game2 / "mods" / "sodium.jar.disabled").is_file())
    mods.set_all_mods_enabled(game2, True)
    check("user mod re-enabled", (game2 / "mods" / "sodium.jar").is_file())

    game3 = new_game("onlysentinel")
    sentinel.ensure_sentinel(game3, vid120, raw120, require_fabric_api=False)
    check("sentinel does not count as a user mod", mods.mods_enabled(game3) is False)

    print("sentinel: cleanup")
    check("remove deletes jars and marker", sentinel.remove_sentinel(game2) and not sentinel.sentinel_paths(game2))
    check("remove clears marker", not sentinel.disabled_marker(game2))


if __name__ == "__main__":
    try:
        run()
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
    if FAILURES:
        print(f"\n{len(FAILURES)} FAILED: {', '.join(FAILURES)}")
        raise SystemExit(1)
    print(f"\nALL {COUNT} SENTINEL CHECKS PASSED")
