"""活动判重：看「活动本身」，不看渠道。

同一个活动会被多个渠道反复报到（不同微信群、公众号、银行 App、人工录入），
渠道之间的差别全在「报道方式」上，不在活动本身：

* 标题措辞不同——``农行`` / ``农业银行``、``满3万元`` / ``满30000``、多个``活动``后缀；
* ``countries`` 少写一个、``product_ids`` 一边 ``ALL`` 一边具体卡；
* 起止时间被截到 23:59:59 还是次日 00:00:00，或者只说了「月底前」被兜底成采集当天。

所以判重不能挂在 ``raw_json.source_ref``（渠道 + 消息 id）上，也不能只比标题字符串。
这里的判据是**活动字段本身**：

1. **同一性指纹** ``activity_fingerprint``
   规范化标题 + 天粒度窗口 + 全部关键字段完全相等 → ``identical``，
   覆盖「同一条线报被重跑 / 同一渠道重复上报」。
2. **候选桶** ``activity_signature``
   按发卡行分桶（同一个月再收窄，窗口被兜底过就不收窄），桶内逐条比字段。
3. **字段判定** ``same_activity``
   发卡行 / 卡产品 / 国家 / 卡组织 / 卡种 / 门槛 / 优惠额 / 频次 / 奖励形式 / 场景
   必须全部**兼容**（一边没写算通配，两边都写就必须一致），窗口要么重叠、要么
   有一边是兜底出来的（兜底值没有信息量）。冲突一律不合并。
4. **区分度兜底**
   两边都是「无金额 + 无具体卡 + 场景不全」时字段没有区分度，这时才用标题相似度
   兜底（≥ ``MERGE_TITLE_SIMILARITY``），避免同一家银行同月的活动被糊成一条。

被字段冲突挡住、但标题又很像的，只报 ``near_duplicate``（带 ``conflicts`` 列表）交给人看：
「交行最红星期五（加油）」和「（超市）」、同一活动不同档位的「满1万返50 / 满2万返100」
都属于这一类，绝不自动合并。自动合并的每一条都会出现在报告里（命中 id + 原因），可回溯。
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo

#: 起止时间按这个时区切「天/月」。活动都是国内/港卡口径，统一 +08。
DEFAULT_TIMEZONE = "Asia/Shanghai"

#: 字段全兼容时，标题要像到这个程度才合并
MERGE_TITLE_SIMILARITY = 0.55
#: 只有场景/频次/奖励形式冲突时的合并阈值（这几个字段模型经常猜，但也是
#: 「最红星期五（加油）/（超市）」这类子活动的唯一区分点，所以要求文案几乎一致）
SCALAR_CONFLICT_TITLE_SIMILARITY = 0.85
#: 只有卡产品/国家/卡组织/卡种冲突时的合并阈值
SOFT_CONFLICT_TITLE_SIMILARITY = 0.8
#: 报「疑似重复」的最低标题相似度
NEAR_DUPLICATE_MIN_SIMILARITY = 0.4

#: 软集合字段：不同渠道的报道粒度本来就不一样，``ALL``/缺省算通配
LIST_FIELDS = ("product_ids", "countries", "card_types", "networks")
#: 金额：两边都写了就必须一致，否则是不同档位
AMOUNT_FIELDS = ("threshold_amount", "discount_amount")
#: 场景类字段：金额缺失时的主要区分依据。
#: ``frequency`` 故意不在里面——它是模型最容易随口猜的（monthly/weekly/once 混着报），
#: 拿它当冲突项会把同一条活动挡在 0.85 的高门槛外面。
SCALAR_FIELDS = ("scenario", "reward_form")


def _as_list(value: Any) -> list[str]:
    """库里 JSON 列可能返回 str，也可能返回已解析的 list，两种都收。"""

    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                return _as_list(json.loads(text))
            except json.JSONDecodeError:
                return [text]
        return [text]
    if isinstance(value, (list, tuple)):
        result: list[str] = []
        for item in value:
            result.extend(_as_list(item))
        return result
    return [str(value)]


def _codes(value: Any) -> list[str]:
    return sorted({item.strip().upper() for item in _as_list(value) if item and item.strip()})


def _amount(value: Any) -> str:
    if value is None or value == "":
        return ""
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return str(value).strip()


def _scalar(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip().upper()


def normalize_title(value: Any) -> str:
    """标题规范化：NFKC（全角转半角）、小写、只留字母数字与汉字。

    ``汇立 Welab 扣账卡三活动叠加（全年回赠+加码赏）`` → ``汇立welab扣账卡三活动叠加全年回赠加码赏``
    """

    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).lower()
    return "".join(char for char in text if char.isalnum() or "\u4e00" <= char <= "\u9fff")


def title_similarity(left: Any, right: Any) -> float:
    left_text = normalize_title(left)
    right_text = normalize_title(right)
    if not left_text or not right_text:
        return 0.0
    if left_text == right_text:
        return 1.0
    return SequenceMatcher(None, left_text, right_text).ratio()


def _day(timestamp: Any, timezone_name: str) -> str:
    try:
        seconds = int(timestamp)
    except (TypeError, ValueError):
        return ""
    moment = datetime.fromtimestamp(seconds, ZoneInfo(timezone_name))
    return moment.strftime("%Y-%m-%d")


def day_window(row: Mapping[str, Any], timezone_name: str = DEFAULT_TIMEZONE) -> list[str]:
    return [_day(row.get("start_time"), timezone_name), _day(row.get("end_time"), timezone_name)]


def month_window(row: Mapping[str, Any], timezone_name: str = DEFAULT_TIMEZONE) -> list[str]:
    return [item[:7] for item in day_window(row, timezone_name)]


def raw_json_of(row: Mapping[str, Any]) -> dict[str, Any]:
    raw = row.get("raw_json")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return raw if isinstance(raw, dict) else {}


def window_inferred(row: Mapping[str, Any]) -> dict[str, str]:
    """这条活动的起止是不是兜底出来的（``raw_json.time_inferred``）。"""

    inferred = raw_json_of(row).get("time_inferred")
    return inferred if isinstance(inferred, dict) else {}


def _digest(payload: dict[str, Any]) -> str:
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def activity_fingerprint(row: Mapping[str, Any], timezone_name: str = DEFAULT_TIMEZONE) -> str:
    """完全同一性：规范化标题 + 天粒度窗口 + 全部关键字段。"""

    payload: dict[str, Any] = {
        "banks": _codes(row.get("banks")),
        "title": normalize_title(row.get("title")),
        "window": day_window(row, timezone_name),
    }
    for name in LIST_FIELDS:
        payload[name] = _codes(row.get(name))
    for name in AMOUNT_FIELDS:
        payload[name] = _amount(row.get(name))
    for name in SCALAR_FIELDS:
        payload[name] = _scalar(row.get(name))
    return _digest(payload)


def activity_signature(row: Mapping[str, Any], timezone_name: str = DEFAULT_TIMEZONE) -> str:
    """候选桶：只按发卡行分桶。

    不能拿月份当桶键：跨渠道报道的窗口经常被兜底成采集月（11 月报 12 月才开始的
    活动），桶键一旦带上月份就再也对不上了。发卡行是稳定且最有区分度的字段。
    """

    _ = timezone_name
    return _digest({"banks": _codes(row.get("banks")) or ["ALL"]})


def _set_compatible(left: list[str], right: list[str]) -> bool:
    """集合字段：缺省/ALL 通配，具体值有交集即可。"""

    if not left or not right:
        return True
    if "ALL" in left or "ALL" in right:
        return True
    return bool(set(left) & set(right))


def _scalar_compatible(left: str, right: str) -> bool:
    if not left or not right:
        return True
    return left == right


def _amount_compatible(left: str, right: str) -> bool:
    """金额比较：空和 0 都算「没说」，只有两边都给了不同的值才算冲突。

    库里没填的门槛存成 0，跟「确实没有门槛」是一个值；一条报道写了「满200」、
    另一条没写，不该因此判成两条不同的活动。
    """

    def _given(value: str) -> bool:
        return bool(value) and value not in {"0.00", "0", "0.0"}

    if not _given(left) or not _given(right):
        return True
    return left == right


def field_conflicts(row: Mapping[str, Any], other: Mapping[str, Any]) -> list[str]:
    """列出两条活动在「关键字段」上的冲突项；空列表表示兼容。

    发卡行也在里面：桶是按发卡行分的，但 ``ALL`` 桶的行要跟谁都比一遍。
    """

    conflicts: list[str] = []
    if not _set_compatible(_codes(row.get("banks")), _codes(other.get("banks"))):
        conflicts.append("banks")
    for name in LIST_FIELDS:
        if not _set_compatible(_codes(row.get(name)), _codes(other.get(name))):
            conflicts.append(name)
    for name in AMOUNT_FIELDS:
        if not _amount_compatible(_amount(row.get(name)), _amount(other.get(name))):
            conflicts.append(name)
    for name in SCALAR_FIELDS:
        if not _scalar_compatible(_scalar(row.get(name)), _scalar(other.get(name))):
            conflicts.append(name)
    return conflicts


def _windows_compatible(
    row: Mapping[str, Any], other: Mapping[str, Any], timezone_name: str
) -> bool:
    """窗口要重叠；任何一边是兜底值就当「不确定」，不否决。"""

    if window_inferred(row) or window_inferred(other):
        return True
    left = month_window(row, timezone_name)
    right = month_window(other, timezone_name)
    if not all(left + right):
        return True
    return left[0] <= right[1] and right[0] <= left[1]


def merge_threshold(conflicts: Iterable[str]) -> float | None:
    """按冲突类型给出合并所需的标题相似度；``None`` 表示绝不自动合并。

    * 发卡行冲突 → 根本不是一个活动，只报疑似；
    * 金额冲突 → 不同档位，只报疑似；
    * 软集合字段（卡/国家/卡组织/卡种）冲突 → 要求文案很像（``0.80``）；
    * 场景类字段冲突（模型经常猜）→ 要求文案比较像（``0.75``）；
    * 无冲突 → ``0.55``。
    """

    names = set(conflicts)
    if "banks" in names:
        return None
    if names & set(AMOUNT_FIELDS):
        return None
    if names & set(LIST_FIELDS):
        return SOFT_CONFLICT_TITLE_SIMILARITY
    if names & set(SCALAR_FIELDS):
        return SCALAR_CONFLICT_TITLE_SIMILARITY
    return MERGE_TITLE_SIMILARITY


def same_activity(
    row: Mapping[str, Any],
    other: Mapping[str, Any],
    *,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> tuple[bool, list[str]]:
    """是不是同一条活动。返回 ``(是否同一条, 冲突字段)``。

    字段兼容只是「有资格合并」，标题相似度仍然要过线——只靠字段会把同一家银行
    同月的不同活动糊成一条（文案差得远的一定不是同一条）。
    """

    conflicts = field_conflicts(row, other)
    if not _windows_compatible(row, other, timezone_name):
        return False, conflicts + ["window"]
    threshold = merge_threshold(conflicts)
    if threshold is None:
        return False, conflicts
    if title_similarity(row.get("title"), other.get("title")) < threshold:
        return False, conflicts or ["title"]
    return True, conflicts


def _describe(row: Mapping[str, Any], timezone_name: str = DEFAULT_TIMEZONE) -> dict[str, Any]:
    return {
        "matched_id": row.get("id"),
        "matched_title": row.get("title"),
        "banks": _codes(row.get("banks")),
        "window": day_window(row, timezone_name),
    }


class ActivityDedupeIndex:
    """拿一批已有活动建索引，逐条判重。

    用法::

        index = ActivityDedupeIndex(repository.load_activity_rows())
        match = index.check(row)
        if match["duplicate"]: ...      # 跳过，不写库
        index.add(row)                  # 批内也要去重
    """

    def __init__(
        self,
        rows: Iterable[Mapping[str, Any]] = (),
        *,
        timezone_name: str = DEFAULT_TIMEZONE,
    ) -> None:
        self.timezone_name = timezone_name
        self._by_fingerprint: dict[str, Mapping[str, Any]] = {}
        self._by_signature: dict[str, list[Mapping[str, Any]]] = {}
        for row in rows:
            self.add(row)

    def __len__(self) -> int:
        return len(self._by_fingerprint)

    def add(self, row: Mapping[str, Any]) -> None:
        self._by_fingerprint.setdefault(activity_fingerprint(row, self.timezone_name), row)
        self._by_signature.setdefault(activity_signature(row, self.timezone_name), []).append(row)

    def candidates(self, row: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        """这条行可能重复的已有行（同发卡行桶 + ``ALL`` 桶）。"""

        return self._candidates(row)

    def _candidates(self, row: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        """同桶候选。发卡行是 ``ALL``/空的行跟谁都可能重复，扫全部。"""

        banks = _codes(row.get("banks"))
        if not banks or "ALL" in banks:
            buckets = list(self._by_signature.values())
        else:
            buckets = [
                self._by_signature.get(activity_signature(row, self.timezone_name), ()),
                self._by_signature.get(_all_bank_signature(), ()),
            ]
        seen: dict[Any, Mapping[str, Any]] = {}
        for bucket in buckets:
            for candidate in bucket:
                seen.setdefault(candidate.get("id"), candidate)
        return list(seen.values())

    def check(self, row: Mapping[str, Any]) -> dict[str, Any]:
        """返回 ``{"duplicate": {...} | None, "near_duplicates": [...]}``。"""

        identical = self._by_fingerprint.get(activity_fingerprint(row, self.timezone_name))
        if identical is not None:
            return {
                "duplicate": {
                    **_describe(identical, self.timezone_name),
                    "reason": "identical",
                    "similarity": 1.0,
                },
                "near_duplicates": [],
            }

        best: dict[str, Any] | None = None
        near: dict[Any, dict[str, Any]] = {}
        for candidate in self._candidates(row):
            similarity = title_similarity(row.get("title"), candidate.get("title"))
            matched, conflicts = same_activity(row, candidate, timezone_name=self.timezone_name)
            entry = {**_describe(candidate, self.timezone_name), "similarity": round(similarity, 3)}
            if matched:
                if best is None or similarity > best["similarity"]:
                    best = {**entry, "reason": "same_activity"}
                continue
            if similarity >= NEAR_DUPLICATE_MIN_SIMILARITY:
                near[candidate.get("id")] = {
                    **entry,
                    "reason": "near_duplicate",
                    "conflicts": conflicts,
                }

        return {"duplicate": best, "near_duplicates": list(near.values())}


def _all_bank_signature() -> str:
    return _digest({"banks": ["ALL"]})
