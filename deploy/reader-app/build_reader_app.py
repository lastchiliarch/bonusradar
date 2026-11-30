#!/usr/bin/env python3
"""构建并签名 BonusRadar 微信读取器 app（只能读白名单群的最近消息）。

    .venv/bin/python deploy/reader-app/build_reader_app.py                 # 群白名单取自 config/wechat_activity_agent.env
    .venv/bin/python deploy/reader-app/build_reader_app.py --groups "群A,群B"
    .venv/bin/python deploy/reader-app/build_reader_app.py --account wxid_xxx --root-name wxid_xxx_ab12 --dest ~/Applications/X.app

产物：~/Applications/BonusRadarWeChatReader.app（adhoc 签名、deep、runtime 加固）。
装好后需要在「系统设置 → 隐私与安全性 → 完全磁盘访问权限」里**只给这个 app** 授权一次；
以后读微信都走它，不再弹「python3.14 想访问其他 App 的数据」。
重建（重新签名）会让旧授权失效，所以群白名单变更后要重新授权一次。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FRAMEWORK = Path("/opt/homebrew/opt/python@3.14/Frameworks/Python.framework/Versions/3.14").resolve()
PY_VERSION = "python3.14"
DEFAULT_READER = Path.home() / ".agents/skills/wechat-summary/scripts/wechat_reader.py"
DEFAULT_SKILL_ENV = Path.home() / ".agents/skills/wechat-summary/.env"
BUNDLE_ID = "local.bonusradar.wechat-reader"
APP_NAME = "BonusRadarWeChatReader"
DISPLAY_NAME = "BonusRadar 微信读取器"


def run(*args: object) -> str:
    return subprocess.run([str(a) for a in args], check=True, capture_output=True, text=True).stdout


def read_kv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def resolve_account(account: str | None) -> tuple[str, str]:
    """返回 (账号 wxid, 容器目录名)。目录名形如 wxid_xxx_ab12。"""

    account = account or read_kv(DEFAULT_SKILL_ENV).get("WECHAT_ACCOUNT") or ""
    if not account.startswith("wxid_"):
        raise SystemExit("需要 --account wxid_xxx（或 skill .env 里的 WECHAT_ACCOUNT）")
    root = Path.home() / "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files"
    candidates = sorted(p.name for p in root.glob(f"{account}*") if (p / "db_storage").is_dir())
    if len(candidates) != 1:
        raise SystemExit(f"容器里找到 {len(candidates)} 个匹配 {account} 的数据目录，无法确定：{candidates}")
    return account, candidates[0]


def resolve_groups(groups_arg: str | None) -> list[str]:
    if groups_arg:
        groups = [item.strip() for item in groups_arg.split(",") if item.strip()]
    else:
        value = read_kv(ROOT / "config/wechat_activity_agent.env").get("WECHAT_ACTIVITY_GROUPS", "")
        groups = [item.strip() for item in value.split(",") if item.strip()]
    if not groups:
        raise SystemExit("群白名单为空：用 --groups 或先在 config/wechat_activity_agent.env 里配 WECHAT_ACTIVITY_GROUPS")
    return groups


def resolve_group_entries(groups: list[str], reader_source: Path, account_id: str, root_name: str) -> list[dict]:
    """构建期把群名解析成 (username, display_name)，运行期就不需要任何群搜索。"""

    import importlib.util

    spec = importlib.util.spec_from_file_location("_build_reader", reader_source)
    if spec is None or spec.loader is None:
        raise SystemExit(f"无法加载 reader：{reader_source}")
    module = importlib.util.module_from_spec(spec)
    # dataclasses 需要模块先登记到 sys.modules 才能解析注解
    import sys as _sys

    _sys.modules["_build_reader"] = module
    spec.loader.exec_module(module)

    root = Path.home() / "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files"
    account = module.discover_account(root, root_name)
    if account.account_id != account_id:
        raise SystemExit(f"账号不符：{account.account_id} != {account_id}")
    reader = module.WeChatReader(account)

    entries = []
    for group in groups:
        try:
            resolved = reader.resolve_group(group)
        except Exception as error:  # noqa: BLE001
            raise SystemExit(f"群名无法唯一解析：{group}（{error}）")
        entries.append(
            {"name": group, "display_name": resolved["display_name"], "username": resolved["username"]}
        )
    return entries


def patch_reader_for_bundled_sqlcipher(reader: Path) -> None:
    source = reader.read_text(encoding="utf-8")
    start = source.index("    candidates = [", source.index("def _load_sqlcipher"))
    end = source.index("    for candidate in candidates:", start)
    patched = (
        '    candidates = [Path(__file__).resolve().parents[1] / "Frameworks/libsqlcipher.dylib"]\n'
    )
    reader.write_text(source[:start] + patched + source[end:], encoding="utf-8")


def bundle_dylibs(runtime_library: Path, frameworks: Path, runtime: Path) -> set[Path]:
    """把 Homebrew 依赖全部搬进 bundle 并改成 @rpath，保证换机器也能跑。"""

    pending = [runtime_library, frameworks / "libsqlcipher.dylib", *runtime.rglob("*.so")]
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


def build(dest: Path, groups: list[dict], account: str, root_name: str, reader_source: Path) -> Path:
    for path in (reader_source, HERE / "activity_entry.py", HERE / "main.c"):
        if not path.is_file():
            raise SystemExit(f"缺少构建输入：{path}")

    staging = Path(tempfile.mkdtemp(prefix="reader-build-", dir=HERE))
    app = staging / f"{APP_NAME}.app"
    contents = app / "Contents"
    resources = contents / "Resources"
    frameworks = contents / "Frameworks"
    macos = contents / "MacOS"
    for directory in (resources, frameworks, macos):
        directory.mkdir(parents=True, exist_ok=True)

    # 内嵌 Python 标准库（不带 site-packages，读库只需要 stdlib + ctypes）
    runtime = resources / "runtime"
    shutil.copytree(
        FRAMEWORK / f"lib/{PY_VERSION}",
        runtime / f"lib/{PY_VERSION}",
        ignore=shutil.ignore_patterns(
            "__pycache__", "site-packages", "test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip"
        ),
    )

    # 只放「读消息」所需的两份代码 + 白名单策略
    shutil.copy2(reader_source, resources / "wechat_reader.py")
    patch_reader_for_bundled_sqlcipher(resources / "wechat_reader.py")
    shutil.copy2(HERE / "activity_entry.py", resources / "activity_entry.py")
    (resources / "reader_policy.json").write_text(
        json.dumps(
            {
                "account": account,
                "root_name": root_name,
                "groups": groups,
                "built_at": dt.datetime.now().isoformat(timespec="seconds"),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # Python 运行时 + SQLCipher
    runtime_library = frameworks / "PythonRuntime.dylib"
    shutil.copy2(FRAMEWORK / "Python", runtime_library)
    run("/usr/bin/install_name_tool", "-id", "@rpath/PythonRuntime.dylib", runtime_library)
    sqlcipher = Path("/opt/homebrew/opt/sqlcipher/lib/libsqlcipher.dylib")
    if not sqlcipher.is_file():
        raise SystemExit("缺少 sqlcipher：brew install sqlcipher")
    shutil.copy2(sqlcipher.resolve(), frameworks / "libsqlcipher.dylib")
    run("/usr/bin/install_name_tool", "-id", "@rpath/libsqlcipher.dylib", frameworks / "libsqlcipher.dylib")

    handled = bundle_dylibs(runtime_library, frameworks, runtime)

    info = {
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
    }
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump(info, handle)

    entitlements = staging / "entitlements.plist"
    with entitlements.open("wb") as handle:
        # 内嵌了自带的 dylib / .so，需要关掉库校验
        plistlib.dump({"com.apple.security.cs.disable-library-validation": True}, handle)

    executable = macos / APP_NAME
    run(
        "/usr/bin/xcrun",
        "clang",
        "-O2",
        "-Wall",
        "-Wextra",
        "-I" + str(FRAMEWORK / f"include/{PY_VERSION}"),
        HERE / "main.c",
        runtime_library,
        "-Wl,-rpath,@executable_path/../Frameworks",
        "-framework",
        "CoreFoundation",
        "-framework",
        "Security",
        "-o",
        executable,
    )

    for binary in sorted(handled, key=str):
        run("/usr/bin/codesign", "--force", "--sign", "-", binary)
    for binary in frameworks.glob("*.dylib"):
        if binary not in handled:
            run("/usr/bin/codesign", "--force", "--sign", "-", binary)
    run(
        "/usr/bin/codesign",
        "--force",
        "--sign",
        "-",
        "--options",
        "runtime",
        "--entitlements",
        entitlements,
        "--identifier",
        BUNDLE_ID,
        app,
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
    parser.add_argument("--groups", help="允许读取的群名，逗号分隔（默认取 config/wechat_activity_agent.env）")
    parser.add_argument("--account", help="微信 wxid（默认取 skill .env 的 WECHAT_ACCOUNT）")
    parser.add_argument("--root-name", help="容器数据目录名（默认自动探测）")
    parser.add_argument("--reader", default=str(DEFAULT_READER), help="wechat_reader.py 路径")
    parser.add_argument("--dest", default=str(Path.home() / f"Applications/{APP_NAME}.app"))
    args = parser.parse_args(argv)

    account, detected = resolve_account(args.account)
    root_name = args.root_name or detected
    if not re.fullmatch(rf"{re.escape(account)}[A-Za-z0-9_]*", root_name):
        raise SystemExit(f"root-name 与账号不匹配：{root_name}")
    groups = resolve_groups(args.groups)
    entries = resolve_group_entries(groups, Path(args.reader).expanduser(), account, root_name)

    dest = build(Path(args.dest).expanduser(), entries, account, root_name, Path(args.reader).expanduser())
    print("已安装：", dest)
    print("账号：", account, "| 容器：", root_name)
    for entry in entries:
        print(f"允许读取：{entry['name']} → {entry['display_name']}（{entry['username']}）")
    print()
    print("下一步（只需一次）：")
    print("  系统设置 → 隐私与安全性 → 完全磁盘访问权限 → + → 选这个 app")
    print(f"  验证：'{dest}/Contents/MacOS/{APP_NAME}' --check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
