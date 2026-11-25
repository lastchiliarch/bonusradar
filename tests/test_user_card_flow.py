from __future__ import annotations

from dataclasses import fields
import json
import unittest
from urllib.parse import urlencode

from fastapi.testclient import TestClient

from app.http_app import create_app
from app.models import Activity, UserCard
from app.service import ActivityService, UserCardService
from app.sqlite_repository import create_sqlite_repository
from tests.catalog_fixtures import seed_test_card_catalog


class UserCardAcceptanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repository = create_sqlite_repository()
        seed_test_card_catalog(self.repository)
        self.activity_service = ActivityService(self.repository)
        self.user_card_service = UserCardService(self.repository)
        self.client = TestClient(create_app(self.activity_service, self.user_card_service))

    def tearDown(self) -> None:
        self.client.close()
        self.repository.connection.close()

    def test_user_can_create_get_list_and_delete_card(self) -> None:
        payload = {
            "user_id": "user_001",
            "issuer_bank_code": "cmb_cn",
            "country_code": "CN",
            "region_code": "SH",
            "card_network_code": "visa",
            "card_product_code": "cmb_classic",
            "card_level_code": "platinum",
            "card_type_code": "credit",
            "alias": "常用海淘卡",
        }
        created = self._request(
            "POST",
            "/api/user/cards",
            payload,
        )
        self.assertEqual(201, created["status"])
        card_id = created["body"]["id"]
        self.assertEqual("user_001", created["body"]["user_id"])
        self.assertEqual("bank", created["body"]["activity_type"])
        self.assertEqual(0, created["body"]["is_deleted"])
        self.assertEqual("招商银行", created["body"]["issuer_bank_label"])
        self.assertEqual("招行经典白金信用卡", created["body"]["card_product_label"])
        self.assertEqual("Visa", created["body"]["card_network_label"])
        self.assertEqual("Platinum", created["body"]["card_level_label"])
        db_row = self._get_user_card_row(card_id, include_deleted=True)
        self.assertIsNotNone(db_row)
        self.assertEqual(payload["issuer_bank_code"], db_row["issuer_bank_code"])
        self.assertEqual("bank", db_row["activity_type"])
        self.assertEqual(payload["country_code"], db_row["country_code"])
        self.assertEqual(payload["region_code"], db_row["region_code"])
        self.assertEqual(payload["card_network_code"], db_row["card_network_code"])
        self.assertEqual(payload["card_product_code"], db_row["card_product_code"])
        self.assertEqual(payload["card_level_code"], db_row["card_level_code"])
        self.assertEqual(payload["card_type_code"], db_row["card_type_code"])
        self.assertEqual(payload["issuer_bank_code"], db_row["issuer_entity"])
        self.assertEqual("cmb", db_row["issuer_group"])
        self.assertEqual(payload["card_network_code"], db_row["card_network"])
        self.assertEqual(payload["card_product_code"], db_row["card_product"])
        self.assertEqual("normalized", db_row["normalization_status"])
        self.assertIsNotNone(db_row["raw_data"])
        self.assertEqual(payload["alias"], db_row["alias"])
        self.assertEqual(0, db_row["is_deleted"])
        self.assertIsNone(db_row["deleted_at"])
        recall_keys = self.repository.connection.execute(
            "SELECT key_type, key_value FROM user_entity_recall_keys WHERE user_entity_id = ? ORDER BY key_type, key_value",
            (card_id,),
        ).fetchall()
        self.assertTrue(recall_keys)
        recall_pairs = [(row["key_type"], row["key_value"]) for row in recall_keys]
        self.assertIn(("activity_type", "bank"), recall_pairs)
        self.assertIn(("issuer_entity", "cmb_cn"), recall_pairs)
        self.assertIn(("issuer_group", "cmb"), recall_pairs)
        self.assertIn(("card_network", "visa"), recall_pairs)
        self.assertIn(("card_product", "cmb_classic"), recall_pairs)
        self.assertIn(("region", "SH"), recall_pairs)
        self.assertNotIn(("country", "CN"), recall_pairs)

        detail = self._request("GET", f"/api/user/cards/{card_id}?user_id=user_001")
        self.assertEqual(200, detail["status"])
        self.assertEqual("cmb_cn", detail["body"]["issuer_bank_code"])
        self.assertEqual("招商银行", detail["body"]["issuer_bank_label"])
        db_row = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual("user_001", db_row["user_id"])
        self.assertEqual("cmb_cn", db_row["issuer_bank_code"])

        listing = self._request("GET", "/api/user/cards?" + urlencode({"user_id": "user_001"}))
        self.assertEqual(200, listing["status"])
        self.assertEqual(1, listing["body"]["total"])
        self.assertEqual(card_id, listing["body"]["items"][0]["id"])
        visible_rows = self._list_user_card_rows("user_001")
        self.assertEqual(1, len(visible_rows))
        self.assertEqual(card_id, visible_rows[0]["id"])

        deleted = self._request("DELETE", f"/api/user/cards/{card_id}", {"user_id": "user_001"})
        self.assertEqual(200, deleted["status"])
        self.assertEqual(1, deleted["body"]["is_deleted"])
        self.assertIsNotNone(deleted["body"]["deleted_at"])

        db_row = self._get_user_card_row(card_id, include_deleted=True)
        self.assertIsNotNone(db_row)
        self.assertEqual(1, db_row["is_deleted"])
        self.assertIsNotNone(db_row["deleted_at"])

        list_after_delete = self._request("GET", "/api/user/cards?" + urlencode({"user_id": "user_001"}))
        self.assertEqual(200, list_after_delete["status"])
        self.assertEqual(0, list_after_delete["body"]["total"])

        detail_after_delete = self._request(
            "GET",
            f"/api/user/cards/{card_id}?user_id=user_001",
            expected_status=404,
        )
        self.assertEqual(404, detail_after_delete["status"])

    def test_user_can_update_card_and_db_state_changes(self) -> None:
        created = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_network_code": "visa",
                "card_product_code": "cmb_classic",
                "card_type_code": "credit",
                "alias": "旧备注",
                "region_code": "SH",
            },
        )
        card_id = created["body"]["id"]
        before_update = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual("旧备注", before_update["alias"])
        self.assertEqual("SH", before_update["region_code"])

        updated = self._request(
            "PUT",
            f"/api/user/cards/{card_id}",
            {
                "user_id": "user_001",
                "card_network_code": "visa",
                "card_level_code": "platinum",
                "alias": "新备注",
                "region_code": "BJ",
            },
        )
        self.assertEqual(200, updated["status"])
        self.assertEqual("新备注", updated["body"]["alias"])
        self.assertEqual("BJ", updated["body"]["region_code"])

        db_row = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual("platinum", db_row["card_level_code"])
        self.assertEqual("新备注", db_row["alias"])
        self.assertEqual("BJ", db_row["region_code"])
        self.assertEqual(0, db_row["is_deleted"])
        self.assertIsNone(db_row["deleted_at"])
        self.assertNotEqual(before_update["updated_at"], db_row["updated_at"])

        detail = self._request("GET", f"/api/user/cards/{card_id}?user_id=user_001")
        self.assertEqual("招行经典白金信用卡", detail["body"]["card_product_label"])
        self.assertEqual("新备注", detail["body"]["alias"])

        deleted = self._request("DELETE", f"/api/user/cards/{card_id}", {"user_id": "user_001"})
        self.assertEqual(200, deleted["status"])
        self.assertEqual(1, deleted["body"]["is_deleted"])

    def test_update_card_rejects_duplicate_and_keeps_db_unchanged(self) -> None:
        first = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "hsbc_cn",
                "card_product_code": "hsbc_premier",
                "alias": "卡A",
            },
        )
        second = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "hsbc_cn",
                "card_product_code": "hsbc_travel",
                "alias": "卡B",
            },
        )
        before_second = self._get_user_card_row(second["body"]["id"], include_deleted=True)

        duplicate_update = self._request(
            "PUT",
            f"/api/user/cards/{second['body']['id']}",
            {
                "user_id": "user_001",
                "issuer_bank_code": "hsbc_cn",
                "card_product_code": "hsbc_premier",
            },
            expected_status=409,
        )
        self.assertEqual("duplicate user card", duplicate_update["body"]["error"])

        after_second = self._get_user_card_row(second["body"]["id"], include_deleted=True)
        self.assertEqual(before_second["card_product_code"], after_second["card_product_code"])
        self.assertEqual(before_second["alias"], after_second["alias"])
        self.assertEqual(0, after_second["is_deleted"])

        first_row = self._get_user_card_row(first["body"]["id"], include_deleted=True)
        self.assertEqual("hsbc_premier", first_row["card_product_code"])

    def test_create_card_validates_required_fields_and_formats(self) -> None:
        missing_user = self._request(
            "POST",
            "/api/user/cards",
            {
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
            },
            expected_status=400,
        )
        self.assertIn("missing required fields", missing_user["body"]["error"])
        self.assertEqual(0, self._count_user_cards())

        invalid_type = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
                "card_type_code": "charge",
            },
            expected_status=400,
        )
        self.assertEqual("card_type_code is not supported", invalid_type["body"]["error"])
        self.assertEqual(0, self._count_user_cards())

        invalid_user_id = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "u!",
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
            },
            expected_status=400,
        )
        self.assertEqual("user_id format is invalid", invalid_user_id["body"]["error"])
        self.assertEqual(0, self._count_user_cards())

        arbitrary_string_code = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": " 汇丰 / HSBC ",
                "card_product_code": " 汇丰卓越卡 ",
            },
            expected_status=201,
        )
        self.assertEqual("汇丰 / HSBC", arbitrary_string_code["body"]["issuer_bank_code"])
        self.assertEqual("汇丰卓越卡", arbitrary_string_code["body"]["card_product_code"])
        arbitrary_row = self._get_user_card_row(arbitrary_string_code["body"]["id"], include_deleted=True)
        self.assertEqual("汇丰卓越卡", arbitrary_row["card_product"])
        self.assertEqual("汇丰卓越卡", arbitrary_row["card_code"])
        self.assertEqual(1, self._count_user_cards())

        too_long_issuer_code = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_002",
                "issuer_bank_code": "a" * 65,
                "card_product_code": "cmb_classic",
            },
            expected_status=400,
        )
        self.assertEqual("issuer_bank_code must be at most 64 characters", too_long_issuer_code["body"]["error"])
        self.assertEqual(1, self._count_user_cards())

        too_long_product_code = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_003",
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "b" * 65,
            },
            expected_status=400,
        )
        self.assertEqual("card_product_code must be at most 64 characters", too_long_product_code["body"]["error"])
        self.assertEqual(1, self._count_user_cards())

        invalid_country = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
                "country_code": "cn",
            },
            expected_status=400,
        )
        self.assertEqual("country_code format is invalid", invalid_country["body"]["error"])
        self.assertEqual(1, self._count_user_cards())

        invalid_region = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
                "region_code": "sh-1",
            },
            expected_status=400,
        )
        self.assertEqual("region_code format is invalid", invalid_region["body"]["error"])
        self.assertEqual(1, self._count_user_cards())

        invalid_alias = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
                "alias": "a" * 41,
            },
            expected_status=400,
        )
        self.assertEqual("alias must be at most 40 characters", invalid_alias["body"]["error"])
        self.assertEqual(1, self._count_user_cards())

        invalid_level_for_network = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_network_code": "unionpay",
                "card_product_code": "cmb_classic",
                "card_level_code": "world",
            },
            expected_status=400,
        )
        self.assertEqual(
            "card_level_code is not supported for this card_network_code",
            invalid_level_for_network["body"]["error"],
        )
        self.assertEqual(1, self._count_user_cards())

        missing_network_for_level = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
                "card_level_code": "platinum",
            },
            expected_status=400,
        )
        self.assertEqual(
            "card_network_code is required when card_level_code is set",
            missing_network_for_level["body"]["error"],
        )
        self.assertEqual(1, self._count_user_cards())

        invalid_network_format = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_network_code": "??",
                "card_product_code": "cmb_classic",
            },
            expected_status=400,
        )
        self.assertEqual("card_network_code format is invalid", invalid_network_format["body"]["error"])
        self.assertEqual(1, self._count_user_cards())

        unsupported_network = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_network_code": "discover",
                "card_product_code": "cmb_classic",
            },
            expected_status=400,
        )
        self.assertEqual("card_network_code is not supported", unsupported_network["body"]["error"])
        self.assertEqual(1, self._count_user_cards())

    def test_network_level_linkage_accepts_supported_combinations(self) -> None:
        scenarios = [
            ("user_visa", "cmb_cn", "visa", "cmb_classic", "signature", "Signature"),
            ("user_mc", "hsbc_cn", "mastercard", "hsbc_premier", "world_elite", "World Elite"),
            ("user_up", "citic_cn", "unionpay", "citic_debit", "diamond", "钻石卡"),
            ("user_amex", "hsbc_cn", "amex", "hsbc_travel", "platinum", "Platinum"),
        ]
        for user_id, bank_code, network_code, product_code, level_code, expected_label in scenarios:
            created = self._request(
                "POST",
                "/api/user/cards",
                {
                    "user_id": user_id,
                    "issuer_bank_code": bank_code,
                    "card_network_code": network_code,
                    "card_product_code": product_code,
                    "card_level_code": level_code,
                },
            )
            self.assertEqual(201, created["status"])
            self.assertEqual(network_code, created["body"]["card_network_code"])
            self.assertEqual(level_code, created["body"]["card_level_code"])
            self.assertEqual(expected_label, created["body"]["card_level_label"])
            db_row = self._get_user_card_row(created["body"]["id"], include_deleted=True)
            self.assertEqual(network_code, db_row["card_network_code"])
            self.assertEqual(level_code, db_row["card_level_code"])

    def test_free_text_card_matches_activity_by_exact_issuer_without_group(self) -> None:
        activity = self._activity_model(
            activity_type="bank",
            issuer_entity="bea",
            issuer_group="bea",
            card_network="unionpay",
            card_type_constraint="credit",
            country_code="HK",
            region_code="HK",
        )
        card = self._user_card_model(
            activity_type="bank",
            card_code="udc",
            issuer_bank_code="bea",
            country_code="HK",
            region_code="HK",
            card_network_code="unionpay",
            card_product_code="udc",
            card_level_code="diamond",
            card_type_code="credit",
            issuer_entity="bea",
            issuer_group=None,
            card_network="unionpay",
            card_product="udc",
            card_type="credit",
            card_level="diamond",
        )

        eligible, passed, failed, score = self.user_card_service._match_activity_for_card(activity, card)

        self.assertTrue(eligible)
        self.assertGreater(score, 0)
        self.assertIn("issuer_entity_exact", passed)
        self.assertNotIn("issuer_group_required", failed)

    def test_user_card_access_is_scoped_by_user_id(self) -> None:
        created = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
            },
        )
        card_id = created["body"]["id"]
        db_row = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual("user_001", db_row["user_id"])
        self.assertEqual(0, db_row["is_deleted"])

        detail = self._request(
            "GET",
            f"/api/user/cards/{card_id}?user_id=user_002",
            expected_status=404,
        )
        self.assertEqual(404, detail["status"])

        deleted = self._request(
            "DELETE",
            f"/api/user/cards/{card_id}",
            {"user_id": "user_002"},
            expected_status=404,
        )
        self.assertEqual(404, deleted["status"])

        db_row = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual(0, db_row["is_deleted"])
        self.assertIsNone(db_row["deleted_at"])

    def test_duplicate_card_create_is_idempotent_and_deleted_card_can_be_recreated(self) -> None:
        payload = {
            "user_id": "user_001",
            "issuer_bank_code": "hsbc_cn",
            "card_product_code": "hsbc_premier",
        }
        first = self._request("POST", "/api/user/cards", payload)
        first_row = self._get_user_card_row(first["body"]["id"], include_deleted=True)
        self.assertEqual("hsbc_cn", first_row["issuer_bank_code"])

        duplicate = self._request("POST", "/api/user/cards", payload)
        self.assertEqual(201, duplicate["status"])
        self.assertEqual(first["body"]["id"], duplicate["body"]["id"])
        self.assertEqual(1, self._count_user_cards())

        deleted = self._request(
            "DELETE",
            f"/api/user/cards/{first['body']['id']}",
            {"user_id": "user_001"},
        )
        self.assertEqual(200, deleted["status"])
        deleted_row = self._get_user_card_row(first["body"]["id"], include_deleted=True)
        self.assertEqual(1, deleted_row["is_deleted"])
        self.assertIsNotNone(deleted_row["deleted_at"])

        recreated = self._request("POST", "/api/user/cards", payload)
        self.assertEqual(201, recreated["status"])
        self.assertNotEqual(first["body"]["id"], recreated["body"]["id"])
        recreated_row = self._get_user_card_row(recreated["body"]["id"], include_deleted=True)
        self.assertEqual(0, recreated_row["is_deleted"])
        self.assertEqual(2, self._count_user_cards())

    def test_update_card_validates_fields_and_keeps_db_unchanged(self) -> None:
        created = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
                "country_code": "CN",
                "region_code": "SH",
                "alias": "稳定卡",
            },
        )
        card_id = created["body"]["id"]
        before_row = self._get_user_card_row(card_id, include_deleted=True)

        invalid_country = self._request(
            "PUT",
            f"/api/user/cards/{card_id}",
            {"user_id": "user_001", "country_code": "cn"},
            expected_status=400,
        )
        self.assertEqual("country_code format is invalid", invalid_country["body"]["error"])
        after_country = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual(before_row["country_code"], after_country["country_code"])
        self.assertEqual(before_row["updated_at"], after_country["updated_at"])

        invalid_user = self._request(
            "PUT",
            f"/api/user/cards/{card_id}",
            {"user_id": "u!", "alias": "新别名"},
            expected_status=400,
        )
        self.assertEqual("user_id format is invalid", invalid_user["body"]["error"])
        after_user = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual(before_row["alias"], after_user["alias"])
        self.assertEqual(before_row["updated_at"], after_user["updated_at"])

        invalid_alias = self._request(
            "PUT",
            f"/api/user/cards/{card_id}",
            {"user_id": "user_001", "alias": "b" * 41},
            expected_status=400,
        )
        self.assertEqual("alias must be at most 40 characters", invalid_alias["body"]["error"])
        after_alias = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual(before_row["alias"], after_alias["alias"])
        self.assertEqual(before_row["updated_at"], after_alias["updated_at"])

        missing_network_for_level = self._request(
            "PUT",
            f"/api/user/cards/{card_id}",
            {"user_id": "user_001", "card_level_code": "platinum"},
            expected_status=200,
        )
        self.assertEqual("platinum", missing_network_for_level["body"]["card_level_code"])
        after_missing_network = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual(before_row["card_network_code"], after_missing_network["card_network_code"])
        self.assertEqual("platinum", after_missing_network["card_level_code"])

        invalid_level = self._request(
            "PUT",
            f"/api/user/cards/{card_id}",
            {"user_id": "user_001", "card_network_code": "unionpay", "card_level_code": "world"},
            expected_status=400,
        )
        self.assertEqual(
            "card_level_code is not supported for this card_network_code",
            invalid_level["body"]["error"],
        )
        after_level = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual(after_missing_network["card_network_code"], after_level["card_network_code"])
        self.assertEqual(after_missing_network["card_level_code"], after_level["card_level_code"])
        self.assertEqual(after_missing_network["updated_at"], after_level["updated_at"])

        invalid_network = self._request(
            "PUT",
            f"/api/user/cards/{card_id}",
            {"user_id": "user_001", "card_network_code": "discover"},
            expected_status=400,
        )
        self.assertEqual("card_network_code is not supported", invalid_network["body"]["error"])
        after_network = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual(after_missing_network["card_network_code"], after_network["card_network_code"])
        self.assertEqual(after_missing_network["updated_at"], after_network["updated_at"])

    def test_deleted_card_cannot_be_updated_again(self) -> None:
        created = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
                "alias": "待删除卡",
            },
        )
        card_id = created["body"]["id"]

        deleted = self._request("DELETE", f"/api/user/cards/{card_id}", {"user_id": "user_001"})
        self.assertEqual(200, deleted["status"])
        self.assertEqual(1, deleted["body"]["is_deleted"])

        update_after_delete = self._request(
            "PUT",
            f"/api/user/cards/{card_id}",
            {"user_id": "user_001", "alias": "不该成功"},
            expected_status=404,
        )
        self.assertEqual(404, update_after_delete["status"])

        db_row = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual(1, db_row["is_deleted"])
        self.assertEqual("待删除卡", db_row["alias"])

    def test_list_cards_validates_filter_fields(self) -> None:
        invalid_bank_filter = self._request(
            "GET",
            "/api/user/cards?" + urlencode({"user_id": "user_001", "issuer_bank_code": "a" * 65}),
            expected_status=400,
        )
        self.assertEqual("issuer_bank_code must be at most 64 characters", invalid_bank_filter["body"]["error"])

        invalid_list = self._request(
            "GET",
            "/api/user/cards?" + urlencode({"user_id": "user_001", "country_code": "cn"}),
            expected_status=400,
        )
        self.assertEqual("country_code format is invalid", invalid_list["body"]["error"])

        invalid_list_type = self._request(
            "GET",
            "/api/user/cards?" + urlencode({"user_id": "user_001", "card_type_code": "charge"}),
            expected_status=400,
        )
        self.assertEqual("card_type_code is not supported", invalid_list_type["body"]["error"])

        invalid_page = self._request(
            "GET",
            "/api/user/cards?" + urlencode({"user_id": "user_001", "page": "0"}),
            expected_status=400,
        )
        self.assertEqual("page must be greater than 0", invalid_page["body"]["error"])

        invalid_page_size = self._request(
            "GET",
            "/api/user/cards?" + urlencode({"user_id": "user_001", "page_size": "101"}),
            expected_status=400,
        )
        self.assertEqual("page_size must be less than or equal to 100", invalid_page_size["body"]["error"])

    def test_detail_and_delete_validate_user_id_at_protocol_layer(self) -> None:
        created = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
            },
        )
        card_id = created["body"]["id"]

        missing_user_in_detail = self._request(
            "GET",
            f"/api/user/cards/{card_id}",
            expected_status=400,
        )
        self.assertEqual("user_id is required", missing_user_in_detail["body"]["error"])

        invalid_user_in_detail = self._request(
            "GET",
            f"/api/user/cards/{card_id}?user_id=u!",
            expected_status=400,
        )
        self.assertEqual("user_id format is invalid", invalid_user_in_detail["body"]["error"])

        missing_user_in_delete = self._request(
            "DELETE",
            f"/api/user/cards/{card_id}",
            {},
            expected_status=400,
        )
        self.assertEqual("user_id is required", missing_user_in_delete["body"]["error"])

        db_row = self._get_user_card_row(card_id, include_deleted=True)
        self.assertEqual(0, db_row["is_deleted"])
        self.assertIsNone(db_row["deleted_at"])

    def test_list_cards_supports_filters_and_pagination(self) -> None:
        created_ids = []
        for payload in (
            {
                "user_id": "user_001",
                "issuer_bank_code": "cmb_cn",
                "country_code": "CN",
                "region_code": "SH",
                "card_product_code": "cmb_classic",
                "card_type_code": "credit",
            },
            {
                "user_id": "user_001",
                "issuer_bank_code": "citic_cn",
                "country_code": "CN",
                "region_code": "BJ",
                "card_product_code": "citic_debit",
                "card_type_code": "debit",
            },
            {
                "user_id": "user_001",
                "issuer_bank_code": "boc_cn",
                "country_code": "CN",
                "region_code": "SH",
                "card_product_code": "boc_air",
                "card_type_code": "credit",
            },
            {
                "user_id": "user_002",
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "other_user",
            },
        ):
            created = self._request("POST", "/api/user/cards", payload)
            self.assertEqual(201, created["status"])
            created_ids.append(created["body"]["id"])

        all_rows = self.repository.connection.execute(
            "SELECT * FROM user_cards ORDER BY id ASC"
        ).fetchall()
        self.assertEqual(4, len(all_rows))
        self.assertEqual(3, len([row for row in all_rows if row["user_id"] == "user_001"]))
        self.assertEqual(1, len([row for row in all_rows if row["user_id"] == "user_002"]))
        self.assertEqual(4, len([row for row in all_rows if row["is_deleted"] == 0]))

        filtered = self._request(
            "GET",
            "/api/user/cards?" + urlencode({"user_id": "user_001", "issuer_bank_code": "cmb_cn"}),
        )
        self.assertEqual(200, filtered["status"])
        self.assertEqual(1, filtered["body"]["total"])
        self.assertEqual("cmb_cn", filtered["body"]["items"][0]["issuer_bank_code"])
        filtered_rows = self.repository.connection.execute(
            """
            SELECT uc.*
            FROM user_cards uc
            JOIN cards c ON c.code = uc.card_code
            WHERE uc.user_id = ? AND uc.is_deleted = 0 AND c.issuer_code = ?
            ORDER BY uc.updated_at DESC, uc.id DESC
            """,
            ("user_001", "cmb_cn"),
        ).fetchall()
        self.assertEqual(1, len(filtered_rows))
        self.assertEqual(filtered["body"]["items"][0]["id"], filtered_rows[0]["id"])

        typed = self._request(
            "GET",
            "/api/user/cards?" + urlencode({"user_id": "user_001", "card_type_code": "credit"}),
        )
        self.assertEqual(2, typed["body"]["total"])
        typed_rows = self.repository.connection.execute(
            """
            SELECT uc.*
            FROM user_cards uc
            JOIN cards c ON c.code = uc.card_code
            WHERE uc.user_id = ? AND uc.is_deleted = 0 AND c.card_type_code = ?
            ORDER BY uc.updated_at DESC, uc.id DESC
            """,
            ("user_001", "credit"),
        ).fetchall()
        self.assertEqual(2, len(typed_rows))
        self.assertEqual(
            [item["id"] for item in typed["body"]["items"]],
            [row["id"] for row in typed_rows],
        )

        paged_first = self._request(
            "GET",
            "/api/user/cards?" + urlencode({"user_id": "user_001", "page": "1", "page_size": "2"}),
        )
        self.assertEqual(3, paged_first["body"]["total"])
        self.assertEqual(2, len(paged_first["body"]["items"]))
        expected_page_one = self.repository.connection.execute(
            """
            SELECT * FROM user_cards
            WHERE user_id = ? AND is_deleted = 0
            ORDER BY updated_at DESC, id DESC
            LIMIT 2 OFFSET 0
            """,
            ("user_001",),
        ).fetchall()
        self.assertEqual(
            [item["id"] for item in paged_first["body"]["items"]],
            [row["id"] for row in expected_page_one],
        )

        paged_second = self._request(
            "GET",
            "/api/user/cards?" + urlencode({"user_id": "user_001", "page": "2", "page_size": "2"}),
        )
        self.assertEqual(1, len(paged_second["body"]["items"]))
        expected_page_two = self.repository.connection.execute(
            """
            SELECT * FROM user_cards
            WHERE user_id = ? AND is_deleted = 0
            ORDER BY updated_at DESC, id DESC
            LIMIT 2 OFFSET 2
            """,
            ("user_001",),
        ).fetchall()
        self.assertEqual(
            [item["id"] for item in paged_second["body"]["items"]],
            [row["id"] for row in expected_page_two],
        )
        self.assertTrue(all(card_id in created_ids for card_id in [row["id"] for row in expected_page_one + expected_page_two]))

    def _get_user_card_row(self, card_id: int, include_deleted: bool = False):
        if include_deleted:
            return self.repository._fetch_user_card_row(card_id, self._user_id_for_card(card_id), include_deleted=True)
        row = self.repository.connection.execute("SELECT user_id FROM user_cards WHERE id = ?", (card_id,)).fetchone()
        if row is None:
            return None
        return self.repository.fetch_user_card_row(card_id, row["user_id"])

    def _user_id_for_card(self, card_id: int) -> str:
        row = self.repository.connection.execute("SELECT user_id FROM user_cards WHERE id = ?", (card_id,)).fetchone()
        if row is None:
            raise AssertionError(f"user card {card_id} not found")
        return row["user_id"]

    def _list_user_card_rows(self, user_id: str) -> list:
        return self.repository.connection.execute(
            """
            SELECT * FROM user_cards
            WHERE user_id = ? AND is_deleted = 0
            ORDER BY updated_at DESC, id DESC
            """,
            (user_id,),
        ).fetchall()

    def _count_user_cards(self) -> int:
        row = self.repository.connection.execute("SELECT COUNT(*) AS total FROM user_cards").fetchone()
        return int(row["total"])

    def _activity_model(self, **overrides) -> Activity:
        values = {field.name: None for field in fields(Activity)}
        values.update(
            {
                "id": 1,
                "title": "测试活动",
                "activity_type": "bank",
                "event_type_code": "cashback",
                "issuer_bank_code": "",
                "card_network_code": "",
                "claim_reminder_enabled": 0,
                "urgency_level_code": "normal",
                "start_at": "2026-05-03T00:00:00.000+00:00",
                "end_at": "2026-06-30T00:00:00.000+00:00",
                "lifecycle_status": 130,
                "verification_status": 20,
                "created_by": "admin_001",
                "created_at": "2026-05-03T00:00:00.000+00:00",
                "updated_at": "2026-05-03T00:00:00.000+00:00",
            }
        )
        values.update(overrides)
        return Activity(**values)

    def _user_card_model(self, **overrides) -> UserCard:
        values = {field.name: None for field in fields(UserCard)}
        values.update(
            {
                "id": 1,
                "user_id": "user_001",
                "activity_type": "bank",
                "card_code": "test_card",
                "issuer_bank_code": "test_issuer",
                "is_deleted": 0,
                "created_at": "2026-05-03T00:00:00.000+00:00",
                "updated_at": "2026-05-03T00:00:00.000+00:00",
            }
        )
        values.update(overrides)
        return UserCard(**values)

    def _request(
        self,
        method: str,
        path: str,
        payload: dict | None = None,
        expected_status: int | None = None,
    ) -> dict:
        response = self.client.request(method, path, json=payload)
        status = response.status_code
        raw_text = response.text
        content_type = response.headers.get("Content-Type", "")
        if "application/json" in content_type:
            body = json.loads(raw_text)
        else:
            body = None
        if expected_status is not None:
            self.assertEqual(expected_status, status)
        return {"status": status, "body": body, "text": raw_text}


if __name__ == "__main__":
    unittest.main(verbosity=2)
