from __future__ import annotations

import unittest

from tests.support import HarnessTestCase


class UserCardFlowTest(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = self.h.create_account()
        self.user_id = self.h.login_as(self.account.username)

    def test_bind_card_from_catalog(self) -> None:
        response = self.h.client.post(
            "/api/user/cards",
            json={"product_code": "hsbc_hk_pulse", "nickname": "主力卡"},
        )
        self.assertEqual(201, response.status_code, response.text)
        body = response.json()
        self.assertEqual("hsbc_hk_pulse", body["product_code"])
        self.assertEqual("汇丰 Pulse 信用卡", body["product_name"])
        self.assertEqual("香港汇丰银行", body["issuer_name"])
        self.assertEqual("Pulse", body["alias"])
        self.assertEqual("主力卡", body["nickname"])
        self.assertEqual("主力卡", body["display_name"])

    def test_card_without_nickname_falls_back_to_alias(self) -> None:
        body = self.h.client.post(
            "/api/user/cards", json={"product_code": "hsbc_hk_red"}
        ).json()
        self.assertIsNone(body["nickname"])
        self.assertEqual("Red", body["alias"])
        self.assertEqual("Red", body["display_name"])

    def test_unsupported_card_is_rejected_and_request_is_queued(self) -> None:
        response = self.h.client.post(
            "/api/user/cards",
            json={"product_code": "招行经典白PLUS"},
        )
        self.assertEqual(400, response.status_code)
        self.assertIn("not supported", response.json()["error"])

        queued = self.h.client.post(
            "/api/user/card-requests",
            json={"input_text": "招行经典白PLUS", "nickname": "经典白", "note": "卡面是金色的"},
        )
        self.assertEqual(201, queued.status_code, queued.text)
        self.assertEqual("pending", queued.json()["status"])
        self.assertEqual("经典白", queued.json()["nickname"])

        pending = self.h.catalog_service.list_card_requests({"status": "pending"})
        self.assertEqual(1, pending["total"])
        request_id = pending["items"][0]["id"]
        reviewed = self.h.catalog_service.review_card_request(
            request_id, {"status": "accepted"}, reviewed_by="ops@example.com"
        )
        self.assertEqual("accepted", reviewed.status)
        self.assertEqual("ops@example.com", reviewed.reviewed_by)

    def test_three_distinct_requesters_are_pinned(self) -> None:
        """同产品 ≥3 人请求自动置顶；同一个人重复提交不算。"""
        for index in range(3):
            account = self.h.create_account(f"requester{index}")
            self.h.catalog_service.create_card_request(
                account.user_uid, {"input_text": "招行经典白PLUS"}
            )
        # 同一个人重复提交，不应凑成热度
        for _ in range(3):
            self.h.catalog_service.create_card_request(
                self.user_id, {"input_text": "民生百夫长"}
            )

        body = self.h.catalog_service.list_card_requests({"status": "pending"})
        first = body["items"][0]
        self.assertEqual("招行经典白PLUS", first["input_text"])
        self.assertTrue(first["pinned"])
        self.assertEqual(3, first["request_count"])
        dupe = next(item for item in body["items"] if item["input_text"] == "民生百夫长")
        self.assertFalse(dupe["pinned"])
        self.assertEqual(1, dupe["request_count"])

    def test_binding_a_card_does_not_send_email(self) -> None:
        """绑卡只写库；命中推送是独立的离线任务。"""
        self.h.import_activities(
            [
                {
                    "id": 1,
                    "title": "建行满1000减50",
                    "start_time": 1_800_000_000,
                    "end_time": 1_800_086_400,
                }
            ]
        )
        response = self.h.client.post(
            "/api/user/cards", json={"product_code": "hsbc_hk_pulse", "nickname": "主力卡"}
        )
        self.assertEqual(201, response.status_code, response.text)
        self.assertEqual([], self.h.email_sender.activity_messages)

    def test_binding_the_same_card_twice_returns_existing(self) -> None:
        first = self.h.client.post(
            "/api/user/cards", json={"product_code": "hsbc_hk_pulse"}
        )
        second = self.h.client.post(
            "/api/user/cards", json={"product_code": "hsbc_hk_pulse"}
        )
        self.assertEqual(201, second.status_code)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(1, len(self.h.repository.list_all_user_cards(self.user_id)))

    def test_only_nickname_can_be_edited(self) -> None:
        card = self.h.client.post(
            "/api/user/cards",
            json={"product_code": "hsbc_hk_pulse", "nickname": "主力卡"},
        ).json()
        updated = self.h.client.put(
            f"/api/user/cards/{card['id']}",
            json={
                "product_code": "hsbc_hk_red",
                "nickname": "换了",
                "issuer_bank_code": "cmb_cn",
                "card_network_code": "visa",
            },
        )
        self.assertEqual(200, updated.status_code, updated.text)
        body = updated.json()
        self.assertEqual("hsbc_hk_pulse", body["product_code"])
        self.assertEqual("换了", body["nickname"])
        self.assertEqual("Pulse", body["alias"])

    def test_update_and_delete_card(self) -> None:
        card = self.h.client.post(
            "/api/user/cards", json={"product_code": "hsbc_hk_pulse"}
        ).json()
        updated = self.h.client.put(
            f"/api/user/cards/{card['id']}", json={"nickname": "换了"}
        )
        self.assertEqual(200, updated.status_code, updated.text)
        self.assertEqual("换了", updated.json()["nickname"])

        cleared = self.h.client.put(
            f"/api/user/cards/{card['id']}", json={"nickname": ""}
        )
        self.assertIsNone(cleared.json()["nickname"])

        deleted = self.h.client.request(
            "DELETE", f"/api/user/cards/{card['id']}", json={}
        )
        self.assertEqual(200, deleted.status_code, deleted.text)
        remaining = self.h.client.get("/api/user/cards", params={}).json()
        self.assertEqual(0, remaining["total"])

    def test_catalog_endpoints_are_read_only(self) -> None:
        catalog = self.h.client.get("/api/user/card-catalog", params={"issuer_code": "hsbc_hk"})
        self.assertEqual(200, catalog.status_code, catalog.text)
        codes = [item["code"] for item in catalog.json()["items"]]
        self.assertIn("hsbc_hk_pulse", codes)
        self.assertNotIn("cmb_classic_platinum", codes)

        meta = self.h.client.get("/api/meta/card-catalog")
        self.assertEqual(200, meta.status_code)
        self.assertGreater(len(meta.json()["issuers"]), 5)


if __name__ == "__main__":
    unittest.main()
