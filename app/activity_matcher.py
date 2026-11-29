"""活动匹配引擎：tantivy 内存索引 + MySQL 全量重载。

## 地区建模：三个约束主体，三个字段

一条活动可能同时要求「卡是本地发的」「人常住本地」「这家店在本地」，三者是 **AND**
关系，因此不能挤进一个字段：

===================  ==========  ==========  ==================
字段                  约束谁      硬度         进索引过滤？
===================  ==========  ==========  ==================
``issue_regions``     卡（发卡地）  硬          是（Must）
``regions``           人（所在地）  硬，可改定位  是（Must）
``merchant_regions``  交易（商户）  软，可代充    否（只产出 warnings）
===================  ==========  ==========  ==================

省市两级编码不做层级校验：卡侧候选集 = ``{issue_region, 所属省}``，
人侧候选集 = ``{省, 市}``，活动侧写哪一级都能命中。前提是
``UserCard.regions`` 的第一位是省。

## 其它约定

* 索引只负责过滤，不做打分；召回后在 Python 层做长尾细则与分组聚合。
* 库是真相，索引是派生。写操作只改 MySQL，随后整表重载一次快照。
* 查询线程只读 ``self._snapshot``（一次引用读取），重载线程整块替换，读写不加锁。
* 聚合按**月化价值**选展示档，不按立减面额（见 ``_finalize``）。
"""

from __future__ import annotations

import base64
import json
import logging
from bisect import bisect_left
import threading
import time
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from .activity_row import ALL, ActivityRowError, coerce_activity_row, split_valid_rows
from .regions import province_of

#: 单卡召回的硬上限。命中数触顶说明索引规模已超出内存粗排的适用范围。
SEARCH_LIMIT = 500

#: 标题关键词检索用的分词器名：ngram 对中文友好（"立减""里程"都能切出来）
TITLE_TOKENIZER = "cjk_ngram"

#: 仍可参与的名额状态；``GONE`` 在索引层直接排除
ACTIVE_QUOTA_STATUSES = ("FRESH", "TIGHT", "UNKNOWN")

#: 变更检测指纹。只比 MAX(updated_at) 会漏掉「删除」和「状态改成下线」，
#: 所以同时比行数和一个按行内容聚合的哈希。
RELOAD_FINGERPRINT_SQL = """
SELECT COUNT(*) AS n,
       COALESCE(MAX(updated_at), 0) AS m,
       COALESCE(SUM(CRC32(CONCAT_WS('|', id, status, updated_at))), 0) AS h
FROM activity
"""

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 用户侧模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UserCard:
    """用户持有的一张卡。

    ``regions`` 同时包含省级与市级编码（GB/T 2260，如 ``("41", "4101")``），
    **第一位必须是省**；卡侧与活动侧可能各写一级，靠候选集求交解决，不做层级推导。

    ``issue_region`` 是这张卡的发卡地（省或市），**用户选填**。未填时视为 ``ALL``
    （不限制发卡地，全部命中），但结果会带 ``degraded`` 置信度，前端可据此提示
    「补发卡分行可提高准确度」。

    ``regions`` 为空表示用户没填所在地区：**不加地区约束（放行全部地区）**，
    同样标 ``degraded``。放行是产品决策——漏报比误报更难被用户发现。
    """

    card_id: str
    card_name: str
    country: str
    regions: tuple[str, ...]
    bank: str
    network: str
    card_type: str
    level_weight: int
    product_id: str = "NORMAL"
    issue_region: str | None = None

    @property
    def issue_candidates(self) -> tuple[str, ...]:
        """{发卡地, 所属省}：活动写省或写市都能命中。

        用户未填时返回空元组——表示「不加发卡地约束」，即命中所有 activity，
        而不是只命中 ``issue_regions=["ALL"]`` 的那部分。
        """
        if not self.issue_region:
            return ()
        primary = self.issue_region.upper()
        # 发卡地写的是市级时，所属省也要进候选集：活动写省、卡写市必须能命中
        issued_province = province_of(primary) or ""
        user_province = (self.regions[0] if self.regions else "").upper()
        values = {v for v in (primary, issued_province, user_province) if v}
        return tuple(sorted(values))

    @property
    def issue_guessed(self) -> bool:
        return not self.issue_region

    @property
    def region_guessed(self) -> bool:
        """用户没填所在地区：匹配时放行，但结果必须标 degraded。"""

        return not any(self.regions)

    @property
    def confidence_reasons(self) -> tuple[str, ...]:
        reasons: list[str] = []
        if self.issue_guessed:
            reasons.append("issue_region_missing")
        if self.region_guessed:
            reasons.append("region_missing")
        return tuple(reasons)


@dataclass(frozen=True)
class MatchContext:
    """一次查询的用户级上下文。"""

    cards: Sequence[UserCard]
    merchant: str | None = None
    #: 这笔交易发生在哪个地区（省或市）。只用于校验 ``merchant_regions`` 软约束。
    merchant_region: str | None = None
    pay_amount: float | None = None
    #: 标题关键词（如「立减」「里程」「加油」），空则不过滤
    keyword: str | None = None
    audience_tags: frozenset[str] = frozenset({"EXISTING"})
    now_ts: int | None = None
    tz_offset_hours: int = 8

    def now(self) -> int:
        return int(self.now_ts if self.now_ts is not None else time.time())

    def weekday(self) -> int:
        """1=周一 ... 7=周日，按业务时区计算，不依赖部署机器的 TZ。"""
        return time.gmtime(self.now() + self.tz_offset_hours * 3600).tm_wday + 1


@dataclass
class ActivitySnapshot:
    schema: Any
    index: Any
    searcher: Any
    activity_map: dict[int, dict[str, Any]]
    built_at: int
    row_count: int
    title_analyzer: Any = None


# ---------------------------------------------------------------------------
# 引擎
# ---------------------------------------------------------------------------


class ActivityMatchEngine:
    """线程安全的活动匹配引擎。"""

    def __init__(self, search_limit: int = SEARCH_LIMIT) -> None:
        self._snapshot: ActivitySnapshot | None = None
        self._reload_lock = threading.Lock()
        self._search_limit = search_limit
        self._reload_count = 0
        self._last_reload_ms = 0.0

    # -- 只读属性 ---------------------------------------------------------

    @property
    def built_at(self) -> int | None:
        snap = self._snapshot
        return snap.built_at if snap else None

    @property
    def row_count(self) -> int:
        snap = self._snapshot
        return snap.row_count if snap else 0

    def stats(self) -> dict[str, Any]:
        return {
            "row_count": self.row_count,
            "built_at": self.built_at,
            "reload_count": self._reload_count,
            "last_reload_ms": round(self._last_reload_ms, 2),
        }

    # -- schema ----------------------------------------------------------

    @staticmethod
    def _build_schema(tantivy: Any) -> Any:
        builder = tantivy.SchemaBuilder()
        builder.add_unsigned_field("id", stored=True, indexed=True)
        # 多值精确匹配字段：raw 分词器保留原样，不做小写/下划线切分
        for name in (
            "merchants",
            "countries",
            "regions",
            "issue_regions",
            "merchant_regions",
            "banks",
            "networks",
            "card_types",
            "product_ids",
            "audience",
            "quota_status",
        ):
            builder.add_text_field(name, tokenizer_name="raw")
        builder.add_unsigned_field("min_level_weight", fast=True, indexed=True)
        builder.add_unsigned_field("status", fast=True, indexed=True)
        builder.add_text_field("title", tokenizer_name=TITLE_TOKENIZER)
        builder.add_float_field("threshold_amount", fast=True, indexed=True)
        builder.add_float_field("discount_amount", fast=True, indexed=True)
        builder.add_float_field("monthly_value", fast=True, indexed=True)
        builder.add_unsigned_field("start_time", fast=True, indexed=True)
        builder.add_unsigned_field("end_time", fast=True, indexed=True)
        return builder.build()

    # -- 写路径 ----------------------------------------------------------

    def reload_from_db_rows(self, rows: Iterable[Mapping[str, Any]]) -> int:
        """把一整批 activity 行重建为内存索引并原子替换，返回写入文档数。"""
        import tantivy  # 局部导入：未安装时不影响其他模块 import

        started = time.perf_counter()
        with self._reload_lock:
            schema = self._build_schema(tantivy)
            index = tantivy.Index(schema)
            title_analyzer = self._register_title_tokenizer(tantivy, index)
            writer = index.writer(heap_size=30_000_000)

            activity_map: dict[int, dict[str, Any]] = {}
            now = int(time.time())
            valid_rows, rejected = split_valid_rows(rows)
            self._assign_value_scores(valid_rows)
            if rejected:
                logger.warning(
                    "activity.reload.rejected count=%d first_errors=%s",
                    len(rejected),
                    list(rejected[0].errors)[:3],
                )
            for normalized in valid_rows:
                doc_id = normalized["id"]
                activity_map[doc_id] = normalized

                doc = tantivy.Document()
                doc.add_unsigned("id", doc_id)
                doc.add_text("title", normalized["title"])
                for name in (
                    "merchants",
                    "countries",
                    "regions",
                    "issue_regions",
                    "merchant_regions",
                    "banks",
                    "networks",
                    "card_types",
                    "product_ids",
                    "audience",
                    "quota_status",
                ):
                    for value in normalized[name]:
                        doc.add_text(name, value)
                doc.add_unsigned("min_level_weight", normalized["min_level_weight"])
                doc.add_unsigned("status", normalized["status"])
                doc.add_float("threshold_amount", normalized["threshold_amount"])
                doc.add_float("discount_amount", normalized["discount_amount"])
                doc.add_float("monthly_value", normalized["monthly_value"])
                doc.add_unsigned("start_time", normalized["start_time"])
                doc.add_unsigned("end_time", normalized["end_time"])
                writer.add_document(doc)

            writer.commit()
            index.reload()

            self._snapshot = ActivitySnapshot(
                schema=schema,
                index=index,
                searcher=index.searcher(),
                activity_map=activity_map,
                built_at=now,
                row_count=len(activity_map),
                title_analyzer=title_analyzer,
            )
            self._reload_count += 1
            self._last_reload_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "activity.index.reloaded rows=%d elapsed_ms=%.2f",
                len(activity_map),
                self._last_reload_ms,
            )
            return len(activity_map)

    @staticmethod
    def _assign_value_scores(rows: Sequence[dict[str, Any]]) -> None:
        """派生 ``value_score``（1-9）：按 monthly_value 的分位映射。

        规则（见文档 §5.5）：
        * 抽奖类没有期望值（``discount_amount=0``）→ ``None``，不进排序；
        * ``raw_json.value_score`` 是运营手工覆盖开关，优先于派生；
        * 有门槛且折算率 < 0.5% 的凑数活动降一档。

        只在索引构建期算：分位需要全量样本，逐行算不出「分位」。
        """

        distinct = sorted({float(row["monthly_value"] or 0) for row in rows})
        for row in rows:
            override = row["raw_json"].get("value_score")
            if override is not None:
                try:
                    row["value_score"] = min(9, max(1, int(override)))
                except (TypeError, ValueError):
                    row["value_score"] = None
                continue
            reward = float(row["discount_amount"] or 0)
            if row["reward_form"] == "lottery" and reward <= 0:
                row["value_score"] = None
                continue
            if len(distinct) <= 1:
                score = 5
            else:
                position = bisect_left(distinct, float(row["monthly_value"] or 0))
                score = 1 + round(8 * position / (len(distinct) - 1))
            threshold = float(row["threshold_amount"] or 0)
            if threshold > 0 and reward / threshold * 100 < 0.5:
                score = max(1, score - 1)
            row["value_score"] = score

    @staticmethod
    def _register_title_tokenizer(tantivy: Any, index: Any) -> Any:
        """ngram 分词器必须在建索引前注册，否则标题检索会静默 0 命中。"""
        analyzer = tantivy.TextAnalyzerBuilder(tantivy.Tokenizer.ngram()).build()
        index.register_tokenizer(TITLE_TOKENIZER, analyzer)
        return analyzer

    # -- 查询 ------------------------------------------------------------

    @staticmethod
    def _any_or_all(tantivy: Any, schema: Any, field_name: str, values: Sequence[str]) -> Any:
        """``field IN (values) OR field = 'ALL'``"""
        clauses = [(tantivy.Occur.Should, tantivy.Query.term_query(schema, field_name, v)) for v in values]
        clauses.append((tantivy.Occur.Should, tantivy.Query.term_query(schema, field_name, ALL)))
        return tantivy.Query.boolean_query(clauses)

    def _build_card_query(
        self,
        tantivy: Any,
        snap: ActivitySnapshot,
        card: UserCard,
        ctx: MatchContext,
        now_ts: int,
    ) -> Any:
        schema = snap.schema
        must: list[tuple[Any, Any]] = []

        must.append((tantivy.Occur.Must, tantivy.Query.term_query(schema, "status", 1)))
        must.append(
            (
                tantivy.Occur.Must,
                self._any_or_all(tantivy, schema, "quota_status", list(ACTIVE_QUOTA_STATUSES)),
            )
        )
        must.append(
            (tantivy.Occur.Must, self._any_or_all(tantivy, schema, "audience", sorted(ctx.audience_tags)))
        )

        # 约束 1：卡的发卡地（用户未填 → 不加此约束）
        issue_values = list(card.issue_candidates)
        if issue_values:
            must.append(
                (tantivy.Occur.Must, self._any_or_all(tantivy, schema, "issue_regions", issue_values))
            )
        # 约束 2：人的所在地（省、市都试）。用户没填地区时**不加约束**：
        # 放行全部地区并把结果标 degraded，而不是退化成「只匹配国家级活动」——
        # 后者会把省市限定的高价值活动全部静默漏掉。
        user_regions = [region.upper() for region in card.regions if region]
        if user_regions:
            must.append(
                (tantivy.Occur.Must, self._any_or_all(tantivy, schema, "regions", user_regions))
            )

        must.append((tantivy.Occur.Must, self._any_or_all(tantivy, schema, "countries", [card.country.upper()])))
        must.append((tantivy.Occur.Must, self._any_or_all(tantivy, schema, "banks", [card.bank.upper()])))
        must.append((tantivy.Occur.Must, self._any_or_all(tantivy, schema, "networks", [card.network.upper()])))
        must.append((tantivy.Occur.Must, self._any_or_all(tantivy, schema, "card_types", [card.card_type.upper()])))
        must.append((tantivy.Occur.Must, self._any_or_all(tantivy, schema, "product_ids", [card.product_id.upper()])))

        if ctx.merchant:
            must.append(
                (tantivy.Occur.Must, self._any_or_all(tantivy, schema, "merchants", [ctx.merchant.upper()]))
            )

        title_clause = self._build_title_query(tantivy, snap, ctx.keyword)
        if title_clause is not None:
            must.append((tantivy.Occur.Must, title_clause))

        must.append(
            (
                tantivy.Occur.Must,
                tantivy.Query.range_query(
                    schema,
                    "min_level_weight",
                    tantivy.FieldType.Unsigned,
                    lower_bound=0,
                    upper_bound=card.level_weight,
                    include_upper=True,
                ),
            )
        )

        if ctx.pay_amount is not None:
            must.append(
                (
                    tantivy.Occur.Must,
                    tantivy.Query.range_query(
                        schema,
                        "threshold_amount",
                        tantivy.FieldType.Float,
                        lower_bound=0.0,
                        upper_bound=float(ctx.pay_amount),
                        include_upper=True,
                    ),
                )
            )

        must.append(
            (
                tantivy.Occur.Must,
                tantivy.Query.range_query(
                    schema,
                    "start_time",
                    tantivy.FieldType.Unsigned,
                    lower_bound=0,
                    upper_bound=now_ts,
                    include_upper=True,
                ),
            )
        )
        must.append(
            (
                tantivy.Occur.Must,
                tantivy.Query.range_query(
                    schema,
                    "end_time",
                    tantivy.FieldType.Unsigned,
                    lower_bound=now_ts,
                    upper_bound=9_999_999_999,
                    include_lower=True,
                ),
            )
        )

        return tantivy.Query.boolean_query(must)

    @staticmethod
    def _build_title_query(tantivy: Any, snap: ActivitySnapshot, keyword: str | None) -> Any | None:
        """把关键词切成 ngram token 后做 OR，与索引侧用同一个分词器。"""
        keyword = (keyword or "").strip()
        if not keyword or snap.title_analyzer is None:
            return None
        tokens = sorted(
            {tok.strip() for tok in snap.title_analyzer.analyze(keyword) if len(tok.strip()) >= 2}
        )
        if not tokens:
            return None
        return tantivy.Query.boolean_query(
            [(tantivy.Occur.Should, tantivy.Query.term_query(snap.schema, "title", tok)) for tok in tokens]
        )

    def match(self, ctx: MatchContext) -> list[dict[str, Any]]:
        """用用户全部卡片召回，按 group 聚合后返回全部结果。"""
        return self._collect(ctx)

    def has_activity(self, activity_id: int) -> bool:
        """这条活动是否在索引里。迁移期用来区分「新表活动」和「旧表活动」。"""

        snap = self._snapshot
        return bool(snap is not None and activity_id in snap.activity_map)

    def match_activity(self, ctx: MatchContext, activity_id: int) -> dict[str, Any] | None:
        """单条活动的命中结果：详情页只需知道「这一条适不适合我」。

        只看 group 聚合里的 tiers，不用分页；命中多条档位时返回聚合项（含 tiers）。
        """
        for item in self._collect(ctx):
            if item["activity_id"] == activity_id:
                return item
            if any(tier["activity_id"] == activity_id for tier in item["tiers"]):
                return item
        return None

    def match_page(
        self,
        ctx: MatchContext,
        page_size: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """分页版本。

        ``group`` 聚合会让「取前 N 条」的数量不确定（N 条命中可能聚合成 N-6 条），
        所以这里先聚合再切片，游标是 keyset（月化价值, 门槛, group_id），
        而不是 offset——翻页期间新活动上线也不会漏或重复。
        """
        items = self._collect(ctx)
        start = 0
        if cursor:
            key = _decode_cursor(cursor)
            while start < len(items) and _sort_key(items[start]) <= key:
                start += 1
        size = max(1, page_size)
        window = items[start : start + size]
        next_cursor = None
        if start + size < len(items) and window:
            next_cursor = _encode_cursor(_sort_key(window[-1]))
        return {
            "items": window,
            "total": len(items),
            "next_cursor": next_cursor,
            "index_built_at": self.built_at,
            "index_rows": self.row_count,
        }

    def _collect(self, ctx: MatchContext) -> list[dict[str, Any]]:
        """召回 + 长尾过滤 + 按 group 聚合。"""
        snap = self._snapshot
        if snap is None or not ctx.cards:
            return []

        import tantivy

        now_ts = ctx.now()
        weekday = ctx.weekday()
        groups: dict[str, dict[str, Any]] = {}

        for card in ctx.cards:
            query = self._build_card_query(tantivy, snap, card, ctx, now_ts)
            result = snap.searcher.search(query, limit=self._search_limit)
            hits = list(result.hits)
            if len(hits) >= self._search_limit:
                logger.warning(
                    "activity.search.truncated limit=%d card=%s", self._search_limit, card.card_id
                )

            for _score, address in hits:
                doc = snap.searcher.doc(address)
                doc_id = doc.get_first("id")
                act = snap.activity_map.get(doc_id)
                if act is None:
                    continue
                if not self._passes_long_tail(act, ctx, weekday):
                    continue

                reasons = card.confidence_reasons
                confidence = "degraded" if reasons else "exact"
                group_id = act["group_id"]
                tier = {
                    "activity_id": act["id"],
                    "threshold_amount": act["threshold_amount"],
                    "discount_amount": act["discount_amount"],
                    "discount_max": act["discount_max"],
                    "monthly_value": act["monthly_value"],
                    "reward_form": act["reward_form"],
                    "frequency": act["frequency"],
                    "max_times": act["max_times"],
                    "value_score": act.get("value_score"),
                    "end_time": act["end_time"],
                    "confidence": confidence,
                    "confidence_reasons": list(reasons),
                }

                entry = groups.get(group_id)
                if entry is None:
                    entry = groups[group_id] = {
                        "group_id": group_id,
                        "title": act["title"],
                        "tiers": [],
                        "detail": act["raw_json"].get("description", ""),
                        "cards": [],
                        "warnings": set(),
                        "reasons": set(),
                        "merchant_regions": act["merchant_regions"],
                    }
                entry["tiers"].append(tier)
                entry["reasons"].update(reasons)
                entry["warnings"].update(self._merchant_warnings(act, ctx))
                if card.card_id not in [c["card_id"] for c in entry["cards"]]:
                    entry["cards"].append(
                        {"card_id": card.card_id, "card_name": card.card_name, "confidence": confidence}
                    )

        return self._finalize(list(groups.values()))

    @staticmethod
    def _merchant_warnings(act: Mapping[str, Any], ctx: MatchContext) -> set[str]:
        """商户地区是软约束：不满足不排除，只提示。

        群内真实玩法包含「给外地油卡代充」「改定位抢券」，硬过滤会把这些人挡在外面。
        """
        places = act["merchant_regions"]
        if ALL in places:
            return set()
        if not ctx.merchant_region:
            # 查询侧没给交易地区：不判定，只通过 merchant_regions 字段做展示
            return set()
        if ctx.merchant_region.upper() in places:
            return set()
        return {f"需在 {'/'.join(sorted(places))} 的商户消费"}

    @staticmethod
    def _passes_long_tail(act: Mapping[str, Any], ctx: MatchContext, weekday: int) -> bool:
        raw = act["raw_json"]
        valid_weekdays = raw.get("valid_weekdays")
        if isinstance(valid_weekdays, list) and weekday not in valid_weekdays:
            return False
        return True

    @staticmethod
    def _finalize(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """每组选「月化价值最高」的一档作为展示行，其余档位保留在 tiers 里。

        不用「立减最大」：交行王者之战 4 档里 1000 档要刷 16 万，
        按立减最大会把用户刷不到的档位顶到第一。
        """
        results: list[dict[str, Any]] = []
        for entry in groups:
            tiers = sorted(entry["tiers"], key=lambda t: (t["threshold_amount"], -t["monthly_value"]))
            best = max(tiers, key=lambda t: (t["monthly_value"], -t["threshold_amount"]))
            results.append(
                {
                    "group_id": entry["group_id"],
                    "activity_id": best["activity_id"],
                    "title": entry["title"],
                    "threshold_amount": best["threshold_amount"],
                    "discount_amount": best["discount_amount"],
                    "discount_max": best["discount_max"],
                    "monthly_value": best["monthly_value"],
                    "reward_form": best["reward_form"],
                    "frequency": best["frequency"],
                    "max_times": best["max_times"],
                    "tier_count": len(tiers),
                    "tiers": tiers,
                    "value_score": best.get("value_score"),
                    "end_time": best["end_time"],
                    "matched_cards": entry["cards"],
                    "confidence": "degraded" if entry["reasons"] else "exact",
                    "confidence_reasons": sorted(entry["reasons"]),
                    "merchant_regions": entry["merchant_regions"],
                    "warnings": sorted(entry["warnings"]),
                    "detail": entry["detail"],
                }
            )
        results.sort(key=_sort_key)
        return results


def _sort_key(item: Mapping[str, Any]) -> tuple[float, float, str]:
    """排序键：月化价值降序 → 门槛升序 → group_id 升序（保证游标稳定）。"""
    return (-float(item["monthly_value"]), float(item["threshold_amount"]), str(item["group_id"]))


def _encode_cursor(key: tuple[float, float, str]) -> str:
    payload = json.dumps({"mv": key[0], "th": key[1], "gid": key[2]}, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[float, float, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
        return (float(payload["mv"]), float(payload["th"]), str(payload["gid"]))
    except Exception as exc:  # noqa: BLE001 - 非法游标按「从头开始」处理
        raise ValueError(f"invalid cursor: {cursor!r}") from exc


# ---------------------------------------------------------------------------
# 进程级单例
# ---------------------------------------------------------------------------

_engine: ActivityMatchEngine | None = None
_engine_lock = threading.Lock()


def get_engine() -> ActivityMatchEngine:
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = ActivityMatchEngine()
    return _engine
