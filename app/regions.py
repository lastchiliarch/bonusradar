"""地区码的解析与校验（GB/T 2260 省级 2 位 / 市级 4 位）。

活动侧（``activity.regions`` / ``issue_regions`` / ``merchant_regions``）和用户侧
（``users.province_code`` / ``users.city_code`` / ``user_cards.issue_region``）必须
用同一套码，否则匹配永远不中。这里是唯一的码表入口：

* 只接受 GB/T 2260 的省级 2 位码与市级 4 位码，白名单来自 ``regions_data``；
* 输入可以写码（``"41"`` / ``"4101"``）也可以写中文名（``"河南"`` / ``"郑州"``），
  展示层与接口层都不必自己拼码；
* 未填统一是 ``None``，不用空字符串——交给上层决定「放行 + degraded」。

港澳台只到省级（``71`` / ``81`` / ``82``），不细分市级。
"""

from __future__ import annotations

from typing import Any, Iterable

from .regions_data import CITIES, PROVINCES

#: 名字归一化时依次去掉的后缀，顺序必须长的在前
_NAME_SUFFIXES = (
    "维吾尔自治区",
    "壮族自治区",
    "回族自治区",
    "特别行政区",
    "自治区",
    "自治州",
    "地区",
    "省",
    "市",
    "盟",
)


class RegionCodeError(ValueError):
    """地区码不在白名单内，或省/市归属不一致。"""


PROVINCE_NAMES: dict[str, str] = {code: name for code, name in PROVINCES}
CITY_NAMES: dict[str, str] = {code: name for code, name, _ in CITIES}
CITY_PROVINCE: dict[str, str] = {code: province for code, _, province in CITIES}
PROVINCE_CITIES: dict[str, list[tuple[str, str]]] = {code: [] for code in PROVINCE_NAMES}
for _code, _name, _province in CITIES:
    PROVINCE_CITIES[_province].append((_code, _name))


def _strip_suffix(name: str) -> str:
    for suffix in _NAME_SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)]
    return name


def _build_name_index() -> dict[str, str]:
    """中文名 -> 码。省级优先：``北京`` 解析成 ``11`` 而不是市辖区码 ``1101``。"""

    index: dict[str, str] = {}
    for code, name in PROVINCES:
        index[name] = code
        index[_strip_suffix(name)] = code
    for code, name, _province in CITIES:
        index.setdefault(name, code)
        index.setdefault(_strip_suffix(name), code)
    return index


_NAME_TO_CODE = _build_name_index()


def is_region_code(value: Any) -> bool:
    return isinstance(value, str) and (value in PROVINCE_NAMES or value in CITY_NAMES)


def region_label(code: str | None) -> str | None:
    if not code:
        return None
    return PROVINCE_NAMES.get(code) or CITY_NAMES.get(code)


def province_of(code: str | None) -> str | None:
    """把省级或市级码收敛成省级码；未知码返回 ``None``。"""

    if not code:
        return None
    if code in PROVINCE_NAMES:
        return code
    return CITY_PROVINCE.get(code)


def normalize_region(value: Any) -> str | None:
    """把码或中文名规范成地区码。空值返回 ``None``，未知值抛 ``RegionCodeError``。

    名校验是白名单的一部分：写错一个字必须是 400，而不是静默变成一条永远
    匹配不中的地区。
    """

    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text in PROVINCE_NAMES or text in CITY_NAMES:
        return text
    code = _NAME_TO_CODE.get(text)
    if code is not None:
        return code
    raise RegionCodeError(f"未知地区：{text}")


def validate_user_region(
    province_code: Any,
    city_code: Any,
) -> tuple[str | None, str | None]:
    """校验并规范化「用户所在省市」。返回 ``(province, city)``，未填为 ``None``。

    规则（与产品决策一致）：
    * 省市都可以不填 —— 未填一侧不影响另一侧；
    * 填了市级就必须填对省级，且市必须属于该省；
    * 只填市不填省时，省由市反推，避免同一用户出现两个省。
    """

    province = normalize_region(province_code)
    city = normalize_region(city_code)
    if province is not None and province not in PROVINCE_NAMES:
        raise RegionCodeError(f"省级地区码不合法：{province}")
    if city is not None and city not in CITY_NAMES:
        raise RegionCodeError(f"市级地区码不合法：{city}")
    if city is not None:
        parent = CITY_PROVINCE[city]
        if province is None:
            province = parent
        elif province != parent:
            raise RegionCodeError(
                f"城市不属于所选省份：{region_label(city)} 属于 {region_label(parent)}"
            )
    return province, city


def user_region_candidates(
    province_code: str | None,
    city_code: str | None,
) -> tuple[str, ...]:
    """用户侧候选集：``{省, 市}``，第一位必须是省（匹配引擎依赖这个顺序）。

    未填返回空元组——表示「不限制地区」，由引擎放行并标 ``degraded``。
    """

    province, city = validate_user_region(province_code, city_code)
    if province is None:
        return ()
    if city is None:
        return (province,)
    return (province, city)


def validate_issue_region(value: Any) -> str | None:
    """发卡地同样只允许省市两级码；用户未填返回 ``None``（= 不限制）。"""

    code = normalize_region(value)
    if code is not None and not is_region_code(code):
        raise RegionCodeError(f"发卡地不是合法的省/市码：{code}")
    return code


def province_options() -> list[dict[str, str]]:
    return [{"code": code, "label": name} for code, name in PROVINCES]


def city_options(province_code: str) -> list[dict[str, str]]:
    return [{"code": code, "label": name} for code, name in PROVINCE_CITIES.get(province_code, [])]


def region_payload() -> dict[str, Any]:
    """一次给前端全部省市，避免逐省请求。34 省 + 342 市，约 10KB。"""

    return {
        "provinces": province_options(),
        "cities": {
            code: [{"code": city_code, "label": city_name} for city_code, city_name in cities]
            for code, cities in PROVINCE_CITIES.items()
        },
    }


def iter_region_codes() -> Iterable[str]:
    yield from PROVINCE_NAMES
    yield from CITY_NAMES
