"""Real mc_core.exe launch smoke test for v2.0.12.

Builds a tiny fake Minecraft profile whose main class is a normal Java main,
launches it through the real C++ kernel, and asserts that:

* the launch reaches Java with the CNL system properties (cnl_port,
  cnl_death_port, cnl_token) before mainClass;
* the guard emits its port event;
* the kernel reports the game's real exit code in the "done" event (the value
  the Python window now uses for crash rollback and sentinel auto-disable).

No Minecraft files are needed and no network is used.
Run:  python -B tests/test_launch_smoke.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "build" / "mc_core.exe"
JDK_BIN = ROOT / "moddev" / "jdk21" / "jdk-21.0.13.1+2" / "bin"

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


JAVA_SOURCE = """
public class SmokeMain {
    public static void main(String[] args) throws Exception {
        System.out.println("SMOKE_START port=" + System.getProperty("cnl_port")
            + " death=" + System.getProperty("cnl_death_port")
            + " tokenlen=" + (System.getProperty("cnl_token") == null ? 0 : System.getProperty("cnl_token").length())
            + " args=" + args.length);
        Thread.sleep(600);
        System.out.println("SMOKE_EXIT 3");
        System.exit(3);
    }
}
"""


def main() -> int:
    if not CORE.is_file():
        print(f"SKIP: {CORE} not built")
        return 0
    if not (JDK_BIN / "javac.exe").is_file() or not (JDK_BIN / "java.exe").is_file():
        print(f"SKIP: JDK21 not at {JDK_BIN}")
        return 0

    tmp = Path(tempfile.mkdtemp(prefix="cnl-launch-smoke-"))
    try:
        source = tmp / "SmokeMain.java"
        source.write_text(JAVA_SOURCE, encoding="utf-8")
        compiled = subprocess.run(
            [str(JDK_BIN / "javac.exe"), "-d", str(tmp), str(source)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        check("test main compiled", compiled.returncode == 0, compiled.stderr[-500:])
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
                    "minecraftArguments": "--smoke",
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
            "java_path": str(JDK_BIN / "java.exe"),
            "max_mem": "512M",
            "min_mem": "256M",
            "offline_mode": True,
            "game_dir": str(tmp),
            "jvm_args": [],
        }
        run = subprocess.run(
            [str(CORE), "launch"],
            input=json.dumps(payload).encode("utf-8"),
            capture_output=True,
            timeout=120,
        )
        out = run.stdout.decode("utf-8", "replace")
        check("kernel exits 0", run.returncode == 0, run.returncode)
        events = []
        smoke = {}
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                if line.startswith("SMOKE_START"):
                    for part in line.split()[1:]:
                        key, _, value = part.partition("=")
                        smoke[key] = value
                continue
            if isinstance(item, dict):
                events.append(item)

        kinds = [e.get("type") for e in events]
        check("cnl_guard event emitted", "cnl_guard" in kinds, kinds)
        check("done event carries exit_code 3", any(e.get("type") == "done" and (e.get("data") or {}).get("exit_code") == 3 for e in events), events[-3:])
        guard_event = next((e for e in events if e.get("type") == "cnl_guard"), {})
        check("guard event has ports", bool(guard_event.get("optimize_port")) and bool(guard_event.get("death_port")), guard_event)
        check("java saw cnl_port", smoke.get("port") == str(guard_event.get("optimize_port")), (smoke, guard_event))
        check("java saw cnl_death_port", smoke.get("death") == str(guard_event.get("death_port")), (smoke, guard_event))
        check("java saw 16-hex token", smoke.get("tokenlen") == "16", smoke)
        check("game argument reached main", smoke.get("args") == "1", smoke)
        check("real game exit reported", "SMOKE_EXIT 3" in out and "exit_code\":3" in out.replace(" ", ""), out[-500:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if FAILURES:
        print(f"\n{len(FAILURES)} FAILED: {', '.join(FAILURES)}")
        return 1
    print(f"\nALL {COUNT} LAUNCH SMOKE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
