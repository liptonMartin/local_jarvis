"""Run one owner-operated, window-only Yandex Music startup control."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from jarvis.music import windows_process_environment
from jarvis.music_executor import _windows_powershell


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", choices=("terminal", "filtered"))
    parser.add_argument("streams", choices=("console", "piped"))
    parser.add_argument("--setup-root", required=True, type=Path)
    args = parser.parse_args()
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
        environment = windows_process_environment() if args.environment == "filtered" else dict(os.environ)
        environment["JARVIS_ADAPTER_SCRATCH"] = str(scratch)
        with (scratch / "stderr").open("w+b") as stderr:
            streams = (
                {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": stderr}
                if args.streams == "piped" else {}
            )
            with subprocess.Popen(command, env=environment, **streams) as adapter_process:
                try:
                    adapter_process.communicate(timeout=13)
                except subprocess.TimeoutExpired:
                    if adapter_process.poll() is None:
                        adapter_process.kill()
                        adapter_process.wait()
            result = (
                json.loads(report.read_text(encoding="utf-8"))
                if report.is_file() else {"status": "no_probe_report"}
            )
        print(json.dumps({"environment": args.environment, "streams": args.streams, **result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
