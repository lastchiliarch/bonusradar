#!/usr/bin/env python3
"""安装/卸载 macOS LaunchAgent：定期扫微信群 → 调用远端 MCP 入库。

微信数据库只能在本地读，所以这个任务必须跑在登录用户的 GUI 会话里
（LaunchAgent，不是 cron：cron 拿不到钥匙串和微信容器）。

用法：
    python scripts/install_wechat_activity_agent.py --interval 3600
    python scripts/install_wechat_activity_agent.py --interval 3600 --now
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
    parser.add_argument("--interval", type=int, default=3600, help="运行间隔（秒），默认 1 小时")
    parser.add_argument("--now", action="store_true", help="安装后立刻跑一轮")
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

    # 首选让 LaunchAgent 直接跑「采集宿主 app」：TCC 的责任进程恒为这个 app，
    # 只需给它授一次完全磁盘访问权限（参考 WeChatSentimentReader 的做法）。
    agent_app = Path.home() / "Applications/BonusRadarAgent.app"
    agent_bin = agent_app / "Contents/MacOS/BonusRadarAgent"
    if agent_bin.is_file():
        program = [str(agent_bin)]
        print(f"采集入口：signed app {agent_app}（TCC 主体=app，不再弹 python 授权）")
    else:
        program = [str(wrapper)]
        print(f"采集入口：shell 包装脚本 {wrapper}（TCC 主体会是 python）")

    PLIST.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "Label": LABEL,
        "ProgramArguments": program,
        "StartInterval": max(300, int(args.interval)),
        # 开机不抢跑：登录后等一轮扫描，避免和摘要任务同时读微信库
        "RunAtLoad": False,
        "ProcessType": "Background",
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
    if args.now:
        code = launchctl("kickstart", "-k", f"gui/{os.getuid()}/{LABEL}")
        print(f"kickstart -> {code}（看 log/wechat-activity-agent.log）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
