#!/usr/bin/env python3
"""安装/卸载 macOS LaunchAgent：定期把微信群活动推到远端 MCP。

用法：
    python scripts/install_wechat_activity_agent.py --interval 7200
    python scripts/install_wechat_activity_agent.py --uninstall
"""

from __future__ import annotations

import argparse
import os
import plistlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LABEL = "com.bonusradar.wechat-activity"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
ENV_FILE = ROOT / "config/wechat_activity_agent.env"


def launchctl(*args: str) -> int:
    return subprocess.run(["launchctl", *args], check=False).returncode


def uninstall() -> int:
    launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    if PLIST.exists():
        PLIST.unlink()
    print(f"removed {PLIST}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interval", type=int, default=7200, help="运行间隔（秒），默认 2 小时")
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args(argv)
    if args.uninstall:
        return uninstall()

    if not ENV_FILE.exists():
        print(
            f"缺少 {ENV_FILE}；先复制 config/wechat_activity_agent.env.example 并填写",
            file=sys.stderr,
        )
        return 2
    wrapper = ROOT / "scripts/run_wechat_activity_agent.sh"
    if not wrapper.exists():
        print(f"缺少 {wrapper}", file=sys.stderr)
        return 2

    PLIST.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "Label": LABEL,
        "ProgramArguments": [str(wrapper)],
        "StartInterval": max(300, int(args.interval)),
        "RunAtLoad": False,
        "StandardOutPath": str(ROOT / "log/wechat-activity-agent.log"),
        "StandardErrorPath": str(ROOT / "log/wechat-activity-agent.err.log"),
        "EnvironmentVariables": {"PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")},
        "WorkingDirectory": str(ROOT),
    }
    PLIST.write_bytes(plistlib.dumps(payload))
    PLIST.chmod(0o600)

    launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    code = launchctl("bootstrap", f"gui/{os.getuid()}", str(PLIST))
    if code != 0:
        print(f"launchctl bootstrap failed: {code}", file=sys.stderr)
        return code
    print(f"installed {PLIST} (every {payload['StartInterval']}s)")
    print(f"logs: {ROOT / 'log/wechat-activity-agent.log'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
