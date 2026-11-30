"""BonusRadar 微信读取器：唯一能力 = 读白名单群的最近消息，用于抽活动。

刻意**不实现**任何其它能力：
* 不能切账号 / 指定数据目录（账号与容器路径在构建时写死）；
* 不能搜索群、枚举成员、按人读消息；
* 只能读 ``reader_policy.json`` 里登记的群，群名必须完全一致；
* 只能按「时间窗（≤ 26 小时）」或「最近 N 条（≤ 1500）」两种方式取数；
* 不读 env、不吃 sys.path，代码全部来自签名 bundle 自己（见 main.c）。

请求：从 stdin 读一个 JSON 对象
    {"group": "群名", "since": "2026-11-30T00:00:00+08:00", "until": "2026-11-30T23:59:59+08:00"}
    {"group": "群名", "latest": 300}
返回：{"ok": true, "data": {"group": {...}, "messages": [...]}}，出错返回 {"ok": false, "error": "..."}
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

RESOURCES = Path(__file__).resolve().parent
TIMEZONE = ZoneInfo("Asia/Shanghai")
MAX_SPAN_SECONDS = 26 * 3600
MAX_LATEST = 1500
ALLOWED_FIELDS = {"group", "since", "until", "latest"}


def load_policy() -> dict:
    policy = json.loads((RESOURCES / "reader_policy.json").read_text(encoding="utf-8"))
    if not isinstance(policy, dict):
        raise ValueError("invalid policy")
    account = policy.get("account")
    root_name = policy.get("root_name")
    groups = policy.get("groups")
    if not isinstance(account, str) or not account.startswith("wxid_"):
        raise ValueError("invalid policy")
    if not isinstance(root_name, str) or not root_name.startswith(account):
        raise ValueError("invalid policy")
    if not isinstance(groups, list) or not groups:
        raise ValueError("invalid policy")
    for entry in groups:
        if not isinstance(entry, dict) or set(entry) != {"name", "display_name", "username"}:
            raise ValueError("invalid policy")
        if not all(isinstance(entry[key], str) and entry[key] for key in entry):
            raise ValueError("invalid policy")
    return policy


def match_group(requested: str, policy: dict) -> dict:
    """只能命中构建期登记的群；别名与真实群名都接受，但绝不做模糊搜索。"""

    for entry in policy["groups"]:
        if requested in (entry["name"], entry["display_name"]):
            return entry
    raise ValueError("invalid group")


def load_reader():
    """只加载 bundle 自带的 reader，绝不吃调用方的 sys.path。"""

    name = "_bonusradar_bundled_reader"
    spec = importlib.util.spec_from_file_location(name, RESOURCES / "wechat_reader.py")
    if spec is None or spec.loader is None:
        raise ValueError("missing reader")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _timestamp(value: str) -> int:
    parsed = dt.datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() != dt.timedelta(hours=8):
        raise ValueError("invalid timestamp")
    return int(parsed.timestamp())


def validate_request(request: object, policy: dict) -> dict:
    """三种取数方式，别的一律拒绝：

    * ``{"group", "latest"}``            —— 最近 N 条
    * ``{"group", "until", "latest"}``   —— 截至某时刻往前 N 条（增量回扫上下文）
    * ``{"group", "since", "until"}``    —— 时间窗，跨度 ≤ 26 小时
    """

    if not isinstance(request, dict) or not set(request) <= ALLOWED_FIELDS:
        raise ValueError("invalid fields")
    group = request.get("group")
    if not isinstance(group, str):
        raise ValueError("invalid group")
    match_group(group, policy)

    latest = request.get("latest")
    since_raw = request.get("since")
    until_raw = request.get("until")

    if latest is not None and (type(latest) is not int or not 1 <= latest <= MAX_LATEST):
        raise ValueError("invalid latest")

    if until_raw is None and since_raw is None:
        if latest is None:
            raise ValueError("需要 latest 或 since/until")
        return {"group": group, "since": None, "until": None, "latest": latest}

    if until_raw is not None and since_raw is None:
        if latest is None:
            raise ValueError("until 需要配合 latest")
        return {"group": group, "since": None, "until": _timestamp(until_raw), "latest": latest}

    if since_raw is None or until_raw is None:
        raise ValueError("invalid window")
    since, until = _timestamp(since_raw), _timestamp(until_raw)
    if not 0 <= until - since <= MAX_SPAN_SECONDS:
        raise ValueError("invalid span")
    if latest is not None:
        raise ValueError("时间窗不接受 latest")
    return {"group": group, "since": since, "until": until, "latest": None}


def read_messages(request: dict, policy: dict) -> dict:
    module = load_reader()
    root = Path.home() / "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files"
    account = module.discover_account(root, policy["root_name"])
    expected = root / policy["root_name"]
    if account.account_id != policy["account"] or Path(account.data_root).resolve() != expected.resolve():
        raise ValueError("account mismatch")

    entry = match_group(request["group"], policy)
    reader = module.WeChatReader(account)
    messages = reader.messages(
        entry["username"],
        request["latest"],
        since_timestamp=request["since"],
        until_timestamp=request["until"],
        timezone=TIMEZONE,
    )
    return {
        "group": {"username": entry["username"], "display_name": entry["display_name"], "name": entry["name"]},
        "messages": messages,
    }


def emit(payload: dict) -> None:
    # 显式按 UTF-8 写 bytes：main.c 用的是 isolated 解释器，stdio 的 locale 编码不可依赖
    sys.stdout.buffer.write((json.dumps(payload, ensure_ascii=True) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def main() -> int:
    argv = sys.argv[1:]
    try:
        policy = load_policy()
    except Exception:  # noqa: BLE001 - 任何异常都不暴露内部细节
        emit({"ok": False, "error": "internal error"})
        return 1

    if argv == ["--check"]:
        emit(
            {
                "ok": True,
                "data": {
                    "account": policy["account"],
                    "groups": [entry["name"] for entry in policy["groups"]],
                    "display_names": [entry["display_name"] for entry in policy["groups"]],
                },
            }
        )
        return 0
    if argv:
        emit({"ok": False, "error": "request must come from stdin"})
        return 64

    try:
        raw = sys.stdin.buffer.read(16384).decode("utf-8")
        request = json.loads(raw)
        parsed = validate_request(request, policy)
        data = read_messages(parsed, policy)
    except json.JSONDecodeError:
        emit({"ok": False, "error": "invalid json"})
        return 65
    except ValueError as error:
        emit({"ok": False, "error": str(error)[:200] or "invalid request"})
        return 65
    except Exception:  # noqa: BLE001 - 读库失败、群不存在等一律收敛成一句
        emit({"ok": False, "error": "reader failed"})
        return 1

    emit({"ok": True, "data": data})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
