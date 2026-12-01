"""BonusRadar 采集宿主：把整条扫群链路跑在**这个 app 进程**下面。

为什么要有这层：macOS 的 TCC 把「访问其他 App 的数据」算在**责任进程**头上。
之前 LaunchAgent 是 `bash → python → BonusRadarWeChatReader.app`，责任进程是 python，
Homebrew 一升级路径变、授权失效，于是反复弹窗。

现在 LaunchAgent 直接运行本 app（`Contents/MacOS/BonusRadarAgent`），再由它 `subprocess`
起采集脚本——子进程继承本 app 的责任身份，所以只需要给这个 app 授一次
「完全磁盘访问权限」，之后 python / 读库 app 都不会再弹。

能力边界：本 app 只做一件事——把 argv 透传给仓库里的
`scripts/run_wechat_activity_agent.sh`，不做别的。
"""

from __future__ import annotations

import os
import subprocess
import sys

#: 构建时写死的仓库路径（app 自己不会去猜 cwd）
PROJECT = "/Users/siconghuang/src/bonusradar"
SCRIPT = "scripts/run_wechat_activity_agent.sh"


def main() -> int:
    script = os.path.join(PROJECT, SCRIPT)
    if not os.path.isfile(script):
        sys.stderr.write(f"找不到采集脚本：{script}\n")
        return 2
    argv = sys.argv[1:]
    if argv and argv[0] not in {"--dry-run"}:
        sys.stderr.write(f"不支持的参数：{argv[0]}\n")
        return 2

    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")
    completed = subprocess.run(["/bin/bash", script, *argv], cwd=PROJECT, env=env)
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
