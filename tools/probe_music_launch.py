"""Run one owner-operated, window-only Yandex Music startup control."""

import argparse
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import uuid4

from jarvis.music import encode_message, now_ms, windows_process_environment
from jarvis.music_executor import _windows_powershell


FATAL_SOURCE = re.compile(
    rb"\bFATAL:(?:[A-Za-z0-9_.-]+[/\\])*([A-Za-z0-9_.-]+\.(?:cc|cpp|h))"
    rb"(?:\(([0-9]{1,6})\)|:([0-9]{1,6}))\]"
)


def fatal_sources(path: Path) -> list[str]:
    if not path.is_file():
        return []
    with path.open("rb") as stream:
        content = stream.read(64 * 1024)
    return sorted({
        f"{name.decode('ascii')}:{(paren_line or colon_line).decode('ascii')}"
        for name, paren_line, colon_line in FATAL_SOURCE.findall(content)
    })


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", choices=("terminal", "filtered"))
    parser.add_argument("streams", choices=("console", "piped"))
    parser.add_argument("--setup-root", required=True, type=Path)
    parser.add_argument("--executor-path", action="store_true")
    parser.add_argument("--chromium-fatal", action="store_true")
    args = parser.parse_args()
    if args.executor_path and args.streams != "piped":
        parser.error("--executor-path requires piped streams.")
    if sys.platform != "win32":
        parser.error("This probe requires Windows.")

    adapter = Path(__file__).resolve().parents[1] / "src/jarvis/defaults/yandex_music.ps1"
    setup = args.setup_root.resolve(strict=True)
    probe_root = setup / ".jarvis-local" / "music"
    probe_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="launch-probe-", dir=probe_root) as temporary:
        scratch = Path(temporary)
        report = scratch / "result.json"
        command = [
            str(_windows_powershell()), "-NoLogo", "-NoProfile", "-NonInteractive",
            "-File", str(adapter), "-LaunchProbeReport", str(report),
        ]
        if args.chromium_fatal:
            command.append("-ProbeChromiumLog")
        payload = None
        if args.executor_path:
            command.append("-ProbeExecutorPath")
            payload = encode_message({
                "request_id": uuid4().hex, "action": "default", "deadline_ms": now_ms() + 10_000,
            })
        environment = windows_process_environment() if args.environment == "filtered" else dict(os.environ)
        environment["JARVIS_ADAPTER_SCRATCH"] = str(scratch)
        with (scratch / "stderr").open("w+b") as stderr:
            streams = (
                {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": stderr}
                if args.streams == "piped" else {}
            )
            with subprocess.Popen(command, env=environment, **streams) as adapter_process:
                try:
                    adapter_process.communicate(payload, timeout=13)
                except subprocess.TimeoutExpired:
                    if adapter_process.poll() is None:
                        adapter_process.kill()
                        adapter_process.wait()
            result = (
                json.loads(report.read_text(encoding="utf-8"))
                if report.is_file() else {"status": "no_probe_report"}
            )
        if args.chromium_fatal:
            result["chromium_fatal_sources"] = fatal_sources(scratch / "chromium-fatal.log")
        route = "executor" if args.executor_path else "probe"
        print(json.dumps({"environment": args.environment, "streams": args.streams, "route": route, **result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
