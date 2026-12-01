#!/usr/bin/env python3
"""构建并签名 BonusRadar 采集宿主 app（LaunchAgent 直接运行它）。

    .venv/bin/python deploy/agent-app/build_agent_app.py
    .venv/bin/python deploy/agent-app/build_agent_app.py --dest ~/Applications/BonusRadarAgent.app

产物只做一件事：把 argv 透传给 `scripts/run_wechat_activity_agent.sh`。
装上后需要在「完全磁盘访问权限」里给这个 app 授权一次，之后 TCC 主体恒为它自己，
python / 读库 app 都不会再弹窗（参考 `WeChatSentimentReader` 的做法）。
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FRAMEWORK = Path("/opt/homebrew/opt/python@3.14/Frameworks/Python.framework/Versions/3.14").resolve()
PY_VERSION = "python3.14"
BUNDLE_ID = "local.bonusradar.agent"
APP_NAME = "BonusRadarAgent"
DISPLAY_NAME = "BonusRadar 采集宿主"


def run(*args: object) -> str:
    return subprocess.run([str(a) for a in args], check=True, capture_output=True, text=True).stdout


def bundle_dylibs(runtime_library: Path, frameworks: Path, runtime: Path) -> set[Path]:
    pending = [runtime_library, *runtime.rglob("*.so")]
    handled: set[Path] = set()
    while pending:
        binary = pending.pop()
        if binary in handled:
            continue
        handled.add(binary)
        for line in run("/usr/bin/otool", "-L", binary).splitlines()[1:]:
            dependency = line.strip().split(" (", 1)[0]
            if not dependency.startswith("/opt/homebrew/"):
                continue
            original = Path(dependency)
            if original.resolve() == (FRAMEWORK / "Python").resolve():
                target = runtime_library
            else:
                target = frameworks / original.name
                if not target.exists():
                    shutil.copy2(original.resolve(), target)
                    run("/usr/bin/install_name_tool", "-id", "@rpath/" + target.name, target)
                    pending.append(target)
            if binary != target:
                run("/usr/bin/install_name_tool", "-change", dependency, "@rpath/" + target.name, binary)
        relative = os.path.relpath(frameworks, binary.parent)
        run("/usr/bin/install_name_tool", "-add_rpath", "@loader_path/" + relative, binary)
    return handled


def build(dest: Path) -> Path:
    staging = Path(tempfile.mkdtemp(prefix="agent-build-", dir=HERE))
    app = staging / f"{APP_NAME}.app"
    contents = app / "Contents"
    resources = contents / "Resources"
    frameworks = contents / "Frameworks"
    macos = contents / "MacOS"
    for directory in (resources, frameworks, macos):
        directory.mkdir(parents=True, exist_ok=True)

    runtime = resources / "runtime"
    shutil.copytree(
        FRAMEWORK / f"lib/{PY_VERSION}",
        runtime / f"lib/{PY_VERSION}",
        ignore=shutil.ignore_patterns(
            "__pycache__", "site-packages", "test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip"
        ),
    )
    shutil.copy2(HERE / "agent_entry.py", resources / "agent_entry.py")

    runtime_library = frameworks / "PythonRuntime.dylib"
    shutil.copy2(FRAMEWORK / "Python", runtime_library)
    run("/usr/bin/install_name_tool", "-id", "@rpath/PythonRuntime.dylib", runtime_library)
    handled = bundle_dylibs(runtime_library, frameworks, runtime)

    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump(
            {
                "CFBundleIdentifier": BUNDLE_ID,
                "CFBundleName": APP_NAME,
                "CFBundleDisplayName": DISPLAY_NAME,
                "CFBundleExecutable": APP_NAME,
                "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": "1.0",
                "CFBundleVersion": "1",
                "LSMinimumSystemVersion": "13.0",
                "LSUIElement": True,
                "NSHighResolutionCapable": True,
            },
            handle,
        )

    entitlements = staging / "entitlements.plist"
    with entitlements.open("wb") as handle:
        plistlib.dump({"com.apple.security.cs.disable-library-validation": True}, handle)

    executable = macos / APP_NAME
    run(
        "/usr/bin/xcrun", "clang", "-O2", "-Wall", "-Wextra",
        "-I" + str(FRAMEWORK / f"include/{PY_VERSION}"),
        HERE / "main.c",
        runtime_library,
        "-Wl,-rpath,@executable_path/../Frameworks",
        "-framework", "CoreFoundation", "-framework", "Security",
        "-o", executable,
    )

    for binary in sorted(handled, key=str):
        run("/usr/bin/codesign", "--force", "--sign", "-", binary)
    for binary in frameworks.glob("*.dylib"):
        if binary not in handled:
            run("/usr/bin/codesign", "--force", "--sign", "-", binary)
    run(
        "/usr/bin/codesign", "--force", "--sign", "-", "--options", "runtime",
        "--entitlements", entitlements, "--identifier", BUNDLE_ID, app,
    )
    run("/usr/bin/codesign", "--verify", "--deep", "--strict", "--verbose=2", app)

    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        backup = dest.with_name(dest.name + ".backup-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
        dest.rename(backup)
        print("旧版备份：", backup)
    app.rename(dest)
    shutil.rmtree(staging, ignore_errors=True)
    return dest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dest", default=str(Path.home() / f"Applications/{APP_NAME}.app"))
    args = parser.parse_args(argv)
    dest = build(Path(args.dest).expanduser())
    print("已安装：", dest)
    print()
    print("下一步（只需一次）：")
    print("  系统设置 → 隐私与安全性 → 完全磁盘访问权限 → + → 选这个 app")
    print(f"  验证：'{dest}/Contents/MacOS/{APP_NAME}' --dry-run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
