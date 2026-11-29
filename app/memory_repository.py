from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from typing import Any

from .models import (
    Account,
    AccountStatus,
    Activity,
    ActivityListQuery,
    ActivityListResult,
    AuthSession,
    CardProduct,
    CardProductListQuery,
    CardProductListResult,
    CardRequest,
    CreateAccountCommand,
    CreateActivityCommand,
    CreateAuthSessionCommand,
    CreateCardProductCommand,
    CreateCardRequestCommand,
    CreateIssuerCommand,
    CreateUserCardCommand,
    EmailSendLog,
    FileAsset,
    Issuer,
    LifecycleStatus,
    UpdateAccountCommand,
    UpdateActivityCommand,
    UpdateUserCardCommand,
    UserCard,
    UserCardListQuery,
    UserCardListResult,
    VerificationStatus,
    utc_now,
)
from .repository import (
    AccountRepository,
    ActivityRepository,
    AuthRepository,
    CatalogRepository,
    UserCardRepository,
)


def _page(items: list[Any], page: int, page_size: int) -> list[Any]:
    start = max(page - 1, 0) * page_size
    return items[start : start + page_size]


class MemoryRepository(
    ActivityRepository,
    CatalogRepository,
    UserCardRepository,
    AccountRepository,
    AuthRepository,
):
    """In-memory repository used by tests and local smoke runs.

    There are exactly two storage implementations in this project: this one and
    MySQL. Keep them behaviourally identical.
    """

    def __init__(self) -> None:
        self.activities: dict[int, dict[str, Any]] = {}
        #: 新 activity 表（索引/公共页数据源），键是 id
        self.activity_rows: dict[int, dict[str, Any]] = {}
        self.activity_rejected_rows: list[dict[str, Any]] = []
        self.index_push_dispatches: set[tuple[int, str]] = set()
        self.index_claim_dispatches: set[tuple[int, str]] = set()
        self.activity_cards: dict[int, list[str]] = {}
        self.activity_status_logs: list[dict[str, Any]] = []
        self.push_dispatches: set[tuple[int, str]] = set()
        self.claim_dispatches: set[tuple[int, str]] = set()
        self.file_assets: dict[int, FileAsset] = {}

        self.issuers: dict[str, Issuer] = {}
        self.card_products: dict[str, CardProduct] = {}
        self.card_requests: dict[int, CardRequest] = {}
        self.user_cards: dict[int, dict[str, Any]] = {}

        self.accounts: dict[str, Account] = {}
        self.account_status_logs: list[dict[str, Any]] = []
        self.email_send_logs: dict[int, EmailSendLog] = {}
        self.resend_webhook_events: dict[str, str] = {}

        self.auth_sessions: dict[int, AuthSession] = {}

        self._activity_seq = 1
        self._user_card_seq = 1
        self._card_request_seq = 1
        self._account_seq = 1
        self._email_log_seq = 1
        self._session_seq = 1
        self._file_asset_seq = 1

    # ------------------------------------------------------------------
    # activities
    # ------------------------------------------------------------------

    def create_activity(self, command: CreateActivityCommand) -> Activity:
        now = utc_now()
        payload = asdict(command)
        card_codes = payload.pop("card_codes", [])
        activity_id = self._activity_seq
        self._activity_seq += 1
        row = {
            "id": activity_id,
            **payload,
            "lifecycle_status": int(LifecycleStatus.PENDING_REVIEW),
            "verification_status": int(VerificationStatus.PENDING),
            "review_note": None,
            "reviewed_by": None,
            "published_at": None,
            "offline_at": None,
            "deleted_at": None,
            "created_at": now,
            "updated_at": now,
        }
        self.activities[activity_id] = row
        self.activity_cards[activity_id] = list(card_codes)
        self.log_status_transition(
            activity_id, None, row["lifecycle_status"], "created", None, row["created_by"], now
        )
        return self._to_activity(row)

    def get_activity(self, activity_id: int) -> Activity | None:
        row = self.activities.get(activity_id)
        return None if row is None else self._to_activity(row)

    def update_activity(self, activity_id: int, command: UpdateActivityCommand) -> Activity:
        row = self._must_activity_row(activity_id)
        payload = {
            key: value for key, value in asdict(command).items() if value is not None
        }
        card_codes = payload.pop("card_codes", None)
        row.update(payload)
        row["updated_at"] = utc_now()
        if card_codes is not None:
            self.activity_cards[activity_id] = list(card_codes)
        return self._to_activity(row)

    def update_status(
        self,
        activity_id: int,
        lifecycle_status: int,
        verification_status: int | None,
        review_note: str | None,
        reviewed_by: str | None,
        published_at: datetime | None,
        offline_at: datetime | None,
        deleted_at: datetime | None,
        updated_at: datetime,
    ) -> Activity:
        row = self._must_activity_row(activity_id)
        row["lifecycle_status"] = lifecycle_status
        if verification_status is not None:
            row["verification_status"] = verification_status
        if review_note is not None:
            row["review_note"] = review_note
        if reviewed_by is not None:
            row["reviewed_by"] = reviewed_by
        if published_at is not None:
            row["published_at"] = published_at
        if offline_at is not None:
            row["offline_at"] = offline_at
        if deleted_at is not None:
            row["deleted_at"] = deleted_at
        row["updated_at"] = updated_at
        return self._to_activity(row)

    def log_status_transition(
        self,
        activity_id: int,
        from_status: int | None,
        to_status: int,
        reason_code: str,
        reason_detail: str | None,
        operator_user_id: str | None,
        created_at: datetime,
    ) -> None:
        self.activity_status_logs.append(
            {
                "activity_id": activity_id,
                "from_status": from_status,
                "to_status": to_status,
                "reason_code": reason_code,
                "reason_detail": reason_detail,
                "operator_user_id": operator_user_id,
                "created_at": created_at,
            }
        )

    def list_activities(self, query: ActivityListQuery) -> ActivityListResult:
        rows = list(self.activities.values())
        if query.lifecycle_status is not None:
            rows = [row for row in rows if row["lifecycle_status"] == int(query.lifecycle_status)]
        if query.verification_status is not None:
            rows = [row for row in rows if row["verification_status"] == int(query.verification_status)]
        if query.activity_type:
            rows = [row for row in rows if row["activity_type"] == query.activity_type]
        if query.issuer_bank_code:
            rows = [row for row in rows if row["issuer_bank_code"] == query.issuer_bank_code]
        if query.event_type_code:
            rows = [row for row in rows if row["event_type_code"] == query.event_type_code]
        if query.created_by:
            rows = [row for row in rows if row["created_by"] == query.created_by]
        if query.card_code:
            rows = [row for row in rows if query.card_code in self.activity_cards.get(row["id"], [])]
        if query.card_network_code:
            rows = [row for row in rows if self._activity_matches_network(row, query.card_network_code)]
        if query.ends_before is not None:
            rows = [row for row in rows if row["end_at"] <= query.ends_before]
        if query.keyword:
            keyword = query.keyword.strip().lower()
            rows = [
                row
                for row in rows
                if keyword in str(row["title"]).lower() or keyword in str(row["summary"] or "").lower()
            ]
        rows.sort(key=lambda row: (row["updated_at"], row["id"]), reverse=True)
        total = len(rows)
        return ActivityListResult(
            items=[self._to_activity(row) for row in _page(rows, query.page, query.page_size)],
            total=total,
            page=query.page,
            page_size=query.page_size,
        )

    def list_online_activities(self) -> list[Activity]:
        rows = [
            row for row in self.activities.values() if row["lifecycle_status"] == int(LifecycleStatus.ONLINE)
        ]
        rows.sort(key=lambda row: (row["end_at"], -(row["value_score"] or 0), -row["id"]))
        return [self._to_activity(row) for row in rows]

    # -- 新 activity 表（与 MySQL 语义保持一致） -------------------------

    def count_activity_rows(self) -> int:
        return len(self.activity_rows)

    def list_activity_rows(
        self,
        *,
        keyword: str | None = None,
        bank: str | None = None,
        network: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = [row for row in self.activity_rows.values() if int(row.get("status", 1)) == 1]
        if keyword:
            needle = keyword.strip().lower()
            rows = [row for row in rows if needle in str(row.get("title") or "").lower()]
        if bank:
            token = bank.strip().upper()
            rows = [row for row in rows if token in {str(v).upper() for v in row.get("banks") or []}]
        if network:
            token = network.strip().upper()
            rows = [row for row in rows if token in {str(v).upper() for v in row.get("networks") or []}]
        rows.sort(key=lambda row: (int(row.get("end_time") or 0), -int(row.get("id") or 0)))
        total = len(rows)
        start = max(0, int(offset))
        return rows[start : start + max(1, int(limit))], total

    def get_activity_row(self, activity_id: int, *, only_online: bool = True) -> dict[str, Any] | None:
        row = self.activity_rows.get(int(activity_id))
        if row is None:
            return None
        if only_online and int(row.get("status", 1)) != 1:
            return None
        return row

    def upsert_activity_row(self, row: dict[str, Any]) -> None:
        now = utc_now()
        stored = {**row, "created_at": row.get("created_at") or now, "updated_at": now}
        # 与 MySQL 保持一致：audience / quota_status 在库里是单值，不是 list
        for column in ("audience", "quota_status"):
            value = stored.get(column)
            if isinstance(value, (list, tuple)):
                stored[column] = value[0] if value else None
        self.activity_rows[int(stored["id"])] = stored

    def load_activity_rows(self) -> list[dict[str, Any]]:
        return list(self.activity_rows.values())

    def list_push_users(self) -> list[dict[str, Any]]:
        return [
            {
                "user_uid": account.user_uid,
                "email": account.email,
                "province_code": account.province_code,
                "city_code": account.city_code,
                "push_min_value_amount": account.push_min_value_amount,
            }
            for account in self.accounts.values()
            if account.push_email_enabled == 1
            and account.status == int(AccountStatus.ACTIVE)
            and account.email
        ]

    def list_index_push_dispatches(self, user_id: str) -> set[int]:
        return {activity_id for activity_id, uid in self.index_push_dispatches if uid == user_id}

    def record_index_push_dispatch(
        self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: datetime
    ) -> None:
        self.index_push_dispatches.add((int(activity_id), user_id))

    def list_index_claim_dispatches(self, user_id: str) -> set[int]:
        return {activity_id for activity_id, uid in self.index_claim_dispatches if uid == user_id}

    def record_index_claim_dispatch(
        self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: datetime
    ) -> None:
        self.index_claim_dispatches.add((int(activity_id), user_id))

    def insert_activity_rejected(
        self,
        *,
        payload: dict[str, Any],
        errors: list[str],
        source_id: str | None = None,
        created_at: datetime | None = None,
    ) -> None:
        self.activity_rejected_rows.append(
            {
                "source_id": source_id,
                "payload": payload,
                "errors": list(errors),
                "created_at": created_at or utc_now(),
            }
        )

    def _activity_matches_network(self, row: dict[str, Any], network_code: str) -> bool:
        """卡组织筛选：看活动声明的卡组织限制，或挂在的卡里是否有该卡组织的卡。"""

        if row.get("card_network_code") == network_code:
            return True
        for code in self.activity_cards.get(row["id"], []):
            product = self.card_products.get(code)
            if product is not None and product.network_code == network_code:
                return True
        return False

    def set_activity_cards(self, activity_id: int, card_codes: list[str]) -> None:
        self._must_activity_row(activity_id)
        self.activity_cards[activity_id] = list(dict.fromkeys(card_codes))

    def list_activity_cards(self, activity_id: int) -> list[str]:
        return list(self.activity_cards.get(activity_id, []))

    def list_activities_for_card_codes(self, card_codes: list[str]) -> list[Activity]:
        wanted = set(card_codes)
        if not wanted:
            return []
        rows = [
            row
            for row in self.activities.values()
            if row["lifecycle_status"] == int(LifecycleStatus.ONLINE)
            and wanted.intersection(self.activity_cards.get(row["id"], []))
        ]
        rows.sort(key=lambda row: (row["end_at"], -(row["value_score"] or 0), -row["id"]))
        return [self._to_activity(row) for row in rows]

    def list_push_targets(self, activity_id: int | None, user_id: str | None) -> list[dict[str, Any]]:
        targets: list[dict[str, Any]] = []
        for row in self.activities.values():
            if row["lifecycle_status"] != int(LifecycleStatus.ONLINE):
                continue
            if activity_id is not None and row["id"] != activity_id:
                continue
            codes = set(self.activity_cards.get(row["id"], []))
            if not codes:
                continue
            for card in self.user_cards.values():
                if card["deleted_at"] is not None or card["product_code"] not in codes:
                    continue
                if user_id is not None and card["user_id"] != user_id:
                    continue
                if (row["id"], card["user_id"]) in self.push_dispatches:
                    continue
                target = {"activity_id": row["id"], "user_id": card["user_id"]}
                if target not in targets:
                    targets.append(target)
        return targets

    def record_push_dispatch(
        self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: datetime
    ) -> None:
        self.push_dispatches.add((activity_id, user_id))

    def list_claim_targets(
        self, current_time: datetime, activity_id: int | None, user_id: str | None
    ) -> list[dict[str, Any]]:
        targets: list[dict[str, Any]] = []
        for row in self.activities.values():
            if row["claim_reminder_enabled"] != 1 or row["claim_starts_at"] is None:
                continue
            if row["claim_starts_at"] > current_time:
                continue
            if row["lifecycle_status"] not in (int(LifecycleStatus.ONLINE), int(LifecycleStatus.OFFLINE)):
                continue
            if activity_id is not None and row["id"] != activity_id:
                continue
            codes = set(self.activity_cards.get(row["id"], []))
            if not codes:
                continue
            for card in self.user_cards.values():
                if card["deleted_at"] is not None or card["product_code"] not in codes:
                    continue
                if user_id is not None and card["user_id"] != user_id:
                    continue
                if (row["id"], card["user_id"]) in self.claim_dispatches:
                    continue
                target = {"activity_id": row["id"], "user_id": card["user_id"]}
                if target not in targets:
                    targets.append(target)
        return targets

    def record_claim_dispatch(
        self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: datetime
    ) -> None:
        self.claim_dispatches.add((activity_id, user_id))

    def create_file_asset(
        self,
        *,
        storage_backend: str,
        bucket_name: str | None,
        object_key: str,
        file_category: str,
        original_filename: str,
        content_type: str,
        size_bytes: int,
        md5_hex: str,
        created_by: str | None,
        created_at: datetime,
        updated_at: datetime,
    ) -> FileAsset:
        asset = FileAsset(
            id=self._file_asset_seq,
            storage_backend=storage_backend,
            bucket_name=bucket_name,
            object_key=object_key,
            file_category=file_category,
            original_filename=original_filename,
            content_type=content_type,
            size_bytes=size_bytes,
            md5_hex=md5_hex,
            created_by=created_by,
            created_at=created_at,
            updated_at=updated_at,
        )
        self._file_asset_seq += 1
        self.file_assets[asset.id] = asset
        return asset

    def get_file_asset(self, asset_id: int) -> FileAsset | None:
        return self.file_assets.get(asset_id)

    # ------------------------------------------------------------------
    # catalog
    # ------------------------------------------------------------------

    def upsert_issuer(self, command: CreateIssuerCommand) -> Issuer:
        now = utc_now()
        existing = self.issuers.get(command.code)
        issuer = Issuer(
            code=command.code,
            name=command.name,
            country_code=command.country_code,
            is_active=1,
            created_at=existing.created_at if existing else now,
            updated_at=now,
        )
        self.issuers[issuer.code] = issuer
        return issuer

    def get_issuer(self, code: str) -> Issuer | None:
        return self.issuers.get(code)

    def list_issuers(self, include_inactive: bool = False) -> list[Issuer]:
        items = [issuer for issuer in self.issuers.values() if include_inactive or issuer.is_active == 1]
        items.sort(key=lambda issuer: (issuer.name, issuer.code))
        return items

    def upsert_card_product(self, command: CreateCardProductCommand) -> CardProduct:
        now = utc_now()
        existing = self.card_products.get(command.code)
        product = CardProduct(
            code=command.code,
            display_name=command.display_name,
            alias=command.alias,
            issuer_code=command.issuer_code,
            network_code=command.network_code,
            level_code=command.level_code,
            type_code=command.type_code,
            is_active=1,
            created_at=existing.created_at if existing else now,
            updated_at=now,
        )
        self.card_products[product.code] = product
        return self._with_issuer_name(product)

    def get_card_product(self, code: str) -> CardProduct | None:
        product = self.card_products.get(code)
        return None if product is None else self._with_issuer_name(product)

    def list_card_products(self, query: CardProductListQuery) -> CardProductListResult:
        items = list(self.card_products.values())
        if not query.include_inactive:
            items = [item for item in items if item.is_active == 1]
        if query.issuer_code:
            items = [item for item in items if item.issuer_code == query.issuer_code]
        if query.network_code:
            items = [item for item in items if item.network_code == query.network_code]
        if query.keyword:
            keyword = query.keyword.strip().lower()
            items = [
                item
                for item in items
                if keyword in item.display_name.lower()
                or keyword in (item.alias or "").lower()
                or keyword in item.code.lower()
                or keyword in (self.issuers.get(item.issuer_code).name.lower() if item.issuer_code in self.issuers else "")
            ]
        items.sort(key=lambda item: (item.display_name, item.code))
        total = len(items)
        page_items = _page(items, query.page, query.page_size)
        return CardProductListResult(
            items=[self._with_issuer_name(item) for item in page_items],
            total=total,
            page=query.page,
            page_size=query.page_size,
        )

    def list_card_products_by_codes(self, codes: list[str]) -> list[CardProduct]:
        return [
            self._with_issuer_name(self.card_products[code]) for code in codes if code in self.card_products
        ]

    def create_card_request(self, command: CreateCardRequestCommand) -> CardRequest:
        request = CardRequest(
            id=self._card_request_seq,
            user_id=command.user_id,
            input_text=command.input_text,
            nickname=command.nickname,
            note=command.note,
            status="pending",
            reviewed_by=None,
            reviewed_at=None,
            created_at=utc_now(),
        )
        self._card_request_seq += 1
        self.card_requests[request.id] = request
        return request

    def list_card_requests(self, status: str | None = None, limit: int = 50) -> list[CardRequest]:
        items = list(self.card_requests.values())
        if status:
            items = [item for item in items if item.status == status]
        items.sort(key=lambda item: item.id, reverse=True)
        return items[:limit]

    def review_card_request(
        self, request_id: int, status: str, reviewed_by: str | None, reviewed_at: datetime
    ) -> CardRequest:
        request = self.card_requests.get(request_id)
        if request is None:
            raise KeyError(f"card request {request_id} not found")
        updated = CardRequest(
            id=request.id,
            user_id=request.user_id,
            input_text=request.input_text,
            nickname=request.nickname,
            note=request.note,
            status=status,
            reviewed_by=reviewed_by,
            reviewed_at=reviewed_at,
            created_at=request.created_at,
        )
        self.card_requests[request_id] = updated
        return updated

    # ------------------------------------------------------------------
    # user cards
    # ------------------------------------------------------------------

    def create_user_card(self, command: CreateUserCardCommand) -> UserCard:
        now = utc_now()
        card_id = self._user_card_seq
        self._user_card_seq += 1
        self.user_cards[card_id] = {
            "id": card_id,
            "user_id": command.user_id,
            "product_code": command.product_code,
            "nickname": command.nickname,
            "issue_region": command.issue_region,
            "created_at": now,
            "updated_at": now,
            "deleted_at": None,
        }
        return self._to_user_card(self.user_cards[card_id])

    def get_user_card(self, card_id: int, user_id: str) -> UserCard | None:
        row = self.user_cards.get(card_id)
        if row is None or row["user_id"] != user_id or row["deleted_at"] is not None:
            return None
        return self._to_user_card(row)

    def get_user_card_by_product(self, user_id: str, product_code: str) -> UserCard | None:
        for row in self.user_cards.values():
            if row["user_id"] == user_id and row["product_code"] == product_code and row["deleted_at"] is None:
                return self._to_user_card(row)
        return None

    def update_user_card(self, card_id: int, user_id: str, command: UpdateUserCardCommand) -> UserCard | None:
        row = self.user_cards.get(card_id)
        if row is None or row["user_id"] != user_id or row["deleted_at"] is not None:
            return None
        for key, value in asdict(command).items():
            if key in {"clear_nickname", "clear_issue_region"} or value is None:
                continue
            row[key] = value
        if command.clear_nickname:
            row["nickname"] = None
        if command.clear_issue_region:
            row["issue_region"] = None
        row["updated_at"] = utc_now()
        return self._to_user_card(row)

    def delete_user_card(self, card_id: int, user_id: str, deleted_at: datetime) -> UserCard | None:
        row = self.user_cards.get(card_id)
        if row is None or row["user_id"] != user_id or row["deleted_at"] is not None:
            return None
        row["deleted_at"] = deleted_at
        row["updated_at"] = deleted_at
        return self._to_user_card(row)

    def list_user_cards(self, query: UserCardListQuery) -> UserCardListResult:
        rows = [
            row
            for row in self.user_cards.values()
            if row["user_id"] == query.user_id and row["deleted_at"] is None
        ]
        if query.issuer_code:
            rows = [
                row
                for row in rows
                if self._product(row["product_code"]) and self._product(row["product_code"]).issuer_code == query.issuer_code
            ]
        if query.network_code:
            rows = [
                row
                for row in rows
                if self._product(row["product_code"]) and self._product(row["product_code"]).network_code == query.network_code
            ]
        if query.type_code:
            rows = [
                row
                for row in rows
                if self._product(row["product_code"]) and self._product(row["product_code"]).type_code == query.type_code
            ]
        rows.sort(key=lambda row: (row["updated_at"], row["id"]), reverse=True)
        total = len(rows)
        return UserCardListResult(
            items=[self._to_user_card(row) for row in _page(rows, query.page, query.page_size)],
            total=total,
            page=query.page,
            page_size=query.page_size,
        )

    def list_all_user_cards(self, user_id: str) -> list[UserCard]:
        rows = [
            row
            for row in self.user_cards.values()
            if row["user_id"] == user_id and row["deleted_at"] is None
        ]
        rows.sort(key=lambda row: (row["id"],))
        return [self._to_user_card(row) for row in rows]

    # ------------------------------------------------------------------
    # accounts
    # ------------------------------------------------------------------

    def create_account(self, command: CreateAccountCommand) -> Account:
        now = utc_now()
        account = Account(
            id=self._account_seq,
            user_uid=command.user_uid,
            username=command.username,
            password_hash=command.password_hash,
            email=command.email,
            email_verified=command.email_verified,
            status=command.status,
            push_email_enabled=command.push_email_enabled,
            push_min_value_amount=command.push_min_value_amount,
            activity_submission_permission=command.activity_submission_permission,
            pending_email=command.pending_email,
            pending_email_verified=command.pending_email_verified,
            closed_at=None,
            deleted_at=None,
            created_at=now,
            updated_at=now,
            province_code=None,
            city_code=None,
        )
        self._account_seq += 1
        self.accounts[account.user_uid] = account
        return account

    def get_account_by_email(self, email: str) -> Account | None:
        normalized = email.strip().lower()
        for account in self.accounts.values():
            if (account.email or "").lower() == normalized:
                return account
            if (account.pending_email or "").lower() == normalized:
                return account
        return None

    def get_account_by_username(self, username: str) -> Account | None:
        normalized = username.strip().lower()
        for account in self.accounts.values():
            if account.username.lower() == normalized:
                return account
        return None

    def get_account_by_user_uid(self, user_uid: str) -> Account | None:
        return self.accounts.get(user_uid)

    def list_accounts(self, keyword: str, limit: int = 20) -> list[Account]:
        keyword = (keyword or "").strip().lower()
        items = [
            account
            for account in self.accounts.values()
            if not keyword
            or keyword in account.username.lower()
            or keyword in (account.email or "").lower()
            or keyword in account.user_uid.lower()
        ]
        items.sort(key=lambda account: account.updated_at, reverse=True)
        return items[:limit]

    def update_account(self, user_uid: str, command: UpdateAccountCommand) -> Account:
        account = self.accounts.get(user_uid)
        if account is None:
            raise KeyError(f"account {user_uid} not found")
        payload = asdict(account)
        for key, value in asdict(command).items():
            if key in {"clear_pending_email", "clear_closed_at", "clear_region", "clear_city"} or value is None:
                continue
            payload[key] = value
        if command.clear_pending_email:
            payload["pending_email"] = None
        if command.clear_closed_at:
            payload["closed_at"] = None
        if command.clear_region:
            payload["province_code"] = None
            payload["city_code"] = None
        elif command.clear_city:
            payload["city_code"] = None
        payload["updated_at"] = utc_now()
        updated = Account(
            **{key: value for key, value in payload.items() if key in Account.__dataclass_fields__}
        )
        self.accounts[user_uid] = updated
        return updated

    def log_account_status_transition(
        self,
        user_uid: str,
        from_status: int | None,
        to_status: int,
        reason_code: str,
        operator_user_id: str | None,
        created_at: datetime,
    ) -> None:
        self.account_status_logs.append(
            {
                "user_uid": user_uid,
                "from_status": from_status,
                "to_status": to_status,
                "reason_code": reason_code,
                "operator_user_id": operator_user_id,
                "created_at": created_at,
            }
        )

    def save_resend_webhook_event(
        self,
        svix_id: str,
        svix_timestamp: str,
        event_type: str,
        resend_email_id: str | None,
        payload: str,
        received_at: datetime,
    ) -> bool:
        if svix_id in self.resend_webhook_events:
            return False
        self.resend_webhook_events[svix_id] = event_type
        return True

    def create_email_send_log(
        self,
        provider: str,
        scene: str,
        recipient_email: str,
        recipient_email_masked: str,
        subject: str | None,
        status: str,
        resend_email_id: str | None,
        error_code: str | None,
        error_message: str | None,
        last_webhook_event: str | None,
        created_at: datetime,
    ) -> EmailSendLog:
        log = EmailSendLog(
            id=self._email_log_seq,
            provider=provider,
            scene=scene,
            recipient_email=recipient_email,
            recipient_email_masked=recipient_email_masked,
            subject=subject,
            status=status,
            resend_email_id=resend_email_id,
            error_code=error_code,
            error_message=error_message,
            last_webhook_event=last_webhook_event,
            created_at=created_at,
            updated_at=created_at,
        )
        self._email_log_seq += 1
        self.email_send_logs[log.id] = log
        return log

    def update_email_send_log(
        self,
        email_log_id: int,
        *,
        status: str | None = None,
        resend_email_id: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        last_webhook_event: str | None = None,
        updated_at: datetime,
    ) -> EmailSendLog:
        current = self.email_send_logs.get(email_log_id)
        if current is None:
            raise KeyError(f"email log {email_log_id} not found")
        payload = asdict(current)
        for key, value in (
            ("status", status),
            ("resend_email_id", resend_email_id),
            ("error_code", error_code),
            ("error_message", error_message),
            ("last_webhook_event", last_webhook_event),
        ):
            if value is not None:
                payload[key] = value
        payload["updated_at"] = updated_at
        updated = EmailSendLog(
            **{key: value for key, value in payload.items() if key in EmailSendLog.__dataclass_fields__}
        )
        self.email_send_logs[email_log_id] = updated
        return updated

    def get_email_send_log(self, email_log_id: int) -> EmailSendLog | None:
        return self.email_send_logs.get(email_log_id)

    def get_email_send_log_by_resend_email_id(self, resend_email_id: str) -> EmailSendLog | None:
        for log in self.email_send_logs.values():
            if log.resend_email_id == resend_email_id:
                return log
        return None

    # ------------------------------------------------------------------
    # auth
    # ------------------------------------------------------------------

    def create_auth_session(self, command: CreateAuthSessionCommand) -> AuthSession:
        session = AuthSession(
            id=self._session_seq,
            session_token_hash=command.session_token_hash,
            user_uid=command.user_uid,
            session_type=command.session_type,
            status=command.status,
            created_at=utc_now(),
            expires_at=command.expires_at,
            revoked_at=None,
            last_seen_at=None,
            ip_address=command.ip_address,
            user_agent=command.user_agent,
        )
        self._session_seq += 1
        self.auth_sessions[session.id] = session
        return session

    def get_auth_session_by_token_hash(self, session_token_hash: str) -> AuthSession | None:
        for session in self.auth_sessions.values():
            if session.session_token_hash == session_token_hash:
                return session
        return None

    def touch_auth_session(self, session_id: int, last_seen_at: datetime) -> AuthSession:
        session = self.auth_sessions.get(session_id)
        if session is None:
            raise KeyError(f"auth session {session_id} not found")
        payload = asdict(session)
        payload["last_seen_at"] = last_seen_at
        updated = AuthSession(
            **{key: value for key, value in payload.items() if key in AuthSession.__dataclass_fields__}
        )
        self.auth_sessions[session_id] = updated
        return updated

    def revoke_auth_session(self, session_id: int, revoked_at: datetime) -> AuthSession:
        session = self.auth_sessions.get(session_id)
        if session is None:
            raise KeyError(f"auth session {session_id} not found")
        payload = asdict(session)
        payload["revoked_at"] = revoked_at
        payload["status"] = "revoked"
        updated = AuthSession(
            **{key: value for key, value in payload.items() if key in AuthSession.__dataclass_fields__}
        )
        self.auth_sessions[session_id] = updated
        return updated

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _must_activity_row(self, activity_id: int) -> dict[str, Any]:
        row = self.activities.get(activity_id)
        if row is None:
            raise KeyError(f"activity {activity_id} not found")
        return row

    def _to_activity(self, row: dict[str, Any]) -> Activity:
        payload = {key: value for key, value in row.items() if key in Activity.__dataclass_fields__}
        payload["card_codes"] = list(self.activity_cards.get(row["id"], []))
        return Activity(**payload)

    def _product(self, code: str) -> CardProduct | None:
        return self.card_products.get(code)

    def _with_issuer_name(self, product: CardProduct) -> CardProduct:
        issuer = self.issuers.get(product.issuer_code)
        return CardProduct(
            code=product.code,
            display_name=product.display_name,
            alias=product.alias,
            issuer_code=product.issuer_code,
            network_code=product.network_code,
            level_code=product.level_code,
            type_code=product.type_code,
            is_active=product.is_active,
            created_at=product.created_at,
            updated_at=product.updated_at,
            issuer_name=issuer.name if issuer else None,
        )

    def _to_user_card(self, row: dict[str, Any]) -> UserCard:
        product = self._with_issuer_name(self._product(row["product_code"])) if self._product(row["product_code"]) else None
        return UserCard(
            id=row["id"],
            user_id=row["user_id"],
            product_code=row["product_code"],
            nickname=row["nickname"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            deleted_at=row["deleted_at"],
            alias=product.alias if product else None,
            product_name=product.display_name if product else None,
            issuer_code=product.issuer_code if product else None,
            issuer_name=product.issuer_name if product else None,
            network_code=product.network_code if product else None,
            level_code=product.level_code if product else None,
            type_code=product.type_code if product else None,
            issue_region=row.get("issue_region"),
        )
