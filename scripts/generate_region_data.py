#!/usr/bin/env python3
"""生成 ``app/regions_data.py``（GB/T 2260 省市两级码表）。

数据源是公开的行政区划 JSON（省 -> 市 -> 区）。这里只保留省（2 位）与市（4 位）
两级；``市辖区`` / ``省直辖县级行政区划`` 这类占位名统一改成省名，前端不会看到
「市辖区」这种选项。

用法::

    python scripts/generate_region_data.py                     # 从默认 URL 拉取
    python scripts/generate_region_data.py --source pca.json   # 用本地文件
"""

from __future__ import annotations

import argparse
import io
import json
import pathlib
import urllib.request

DEFAULT_SOURCE = (
    "https://raw.githubusercontent.com/modood/"
    "Administrative-divisions-of-China/master/dist/pca-code.json"
)

GENERIC_CITY_NAMES = {
    "市辖区",
    "县",
    "省直辖县级行政区划",
    "自治区直辖县级行政区划",
}

# GB/T 2260 里有省级码、但公开数据集通常不含的行政单位
EXTRA_PROVINCES: tuple[tuple[str, str], ...] = (
    ("71", "台湾省"),
    ("81", "香港特别行政区"),
    ("82", "澳门特别行政区"),
)

OUTPUT = pathlib.Path(__file__).resolve().parent.parent / "app" / "regions_data.py"


def load(source: str) -> list[dict]:
    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source, timeout=30) as response:  # noqa: S310 - 固定数据源
            return json.load(response)
    return json.loads(pathlib.Path(source).read_text(encoding="utf-8"))


def build(payload: list[dict]) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    provinces: list[tuple[str, str]] = []
    cities: list[tuple[str, str, str]] = []
    seen_cities: set[str] = set()
    for province in payload:
        province_code = str(province["code"])
        if len(province_code) != 2:
            continue
        province_name = province["name"]
        provinces.append((province_code, province_name))
        for city in province.get("children") or []:
            city_code = str(city["code"])
            if len(city_code) != 4 or city_code in seen_cities:
                continue
            seen_cities.add(city_code)
            city_name = city["name"]
            if city_name in GENERIC_CITY_NAMES:
                city_name = province_name
            cities.append((city_code, city_name, province_code))
    provinces.extend(EXTRA_PROVINCES)
    return provinces, cities


def render(provinces, cities) -> str:
    out = io.StringIO()
    out.write(
        '"""地区码表（GB/T 2260 省级 2 位 / 市级 4 位）。\n\n'
        "由公开行政区划数据生成，仅保留省市两级；市级条目覆盖地区、自治州与盟。\n"
        "港澳台只到省级。生成脚本见 ``scripts/generate_region_data.py``。\n"
        '"""\n\n'
        "from __future__ import annotations\n\n"
    )
    out.write("PROVINCES: tuple[tuple[str, str], ...] = (\n")
    for code, name in provinces:
        out.write(f'    ("{code}", "{name}"),\n')
    out.write(")\n\n")
    out.write("CITIES: tuple[tuple[str, str, str], ...] = (\n")
    for code, name, province_code in cities:
        out.write(f'    ("{code}", "{name}", "{province_code}"),\n')
    out.write(")\n")
    return out.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=DEFAULT_SOURCE, help="JSON 文件路径或 URL")
    parser.add_argument("--output", default=str(OUTPUT), help="输出文件")
    args = parser.parse_args()

    provinces, cities = build(load(args.source))
    pathlib.Path(args.output).write_text(render(provinces, cities), encoding="utf-8")
    print(f"wrote {args.output}: {len(provinces)} provinces, {len(cities)} cities")


if __name__ == "__main__":
    main()
