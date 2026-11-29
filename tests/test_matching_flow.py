from __future__ import annotations

import unittest

from tests.support import HarnessTestCase


class MatchingFlowTest(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = self.h.create_account()
        self.user_id = self.h.login_as(self.account.username)

    def test_match_is_set_intersection(self) -> None:
        self.h.bind_card(self.user_id, "hsbc_hk_pulse")
        matched = self.h.create_online_activity(title="Pulse 活动", card_codes=["hsbc_hk_pulse"])
        self.h.create_online_activity(title="Red 活动", card_codes=["hsbc_hk_red"])
        self.h.create_online_activity(
            title="汇丰全系活动", card_codes=["hsbc_hk_pulse", "hsbc_hk_red", "hsbc_hk_visa_signature"]
        )

        response = self.h.client.get("/api/account/activity-matches", )
        self.assertEqual(200, response.status_code, response.text)
        body = response.json()
        titles = {item["activity"]["title"] for item in body["items"]}
        self.assertEqual({"Pulse 活动", "汇丰全系活动"}, titles)
        self.assertEqual(2, body["total"])
        self.assertEqual(1, body["user_card_total"])

        pulse_item = next(item for item in body["items"] if item["activity"]["title"] == "Pulse 活动")
        self.assertEqual(["hsbc_hk_pulse"], [card["product_code"] for card in pulse_item["matched_cards"]])
        self.assertEqual(matched.id, pulse_item["activity"]["id"])

    def test_no_cards_means_no_matches(self) -> None:
        self.h.create_online_activity()
        response = self.h.client.get("/api/account/activity-matches", )
        self.assertEqual(0, response.json()["total"])
        self.assertEqual(0, response.json()["user_card_total"])

    def test_offline_activity_is_not_matched(self) -> None:
        self.h.bind_card(self.user_id, "hsbc_hk_pulse")
        activity = self.h.create_online_activity()
        self.h.activity_service.offline_activity(activity.id, "ops", "ended")
        response = self.h.client.get("/api/account/activity-matches", )
        self.assertEqual(0, response.json()["total"])

    def test_saving_a_card_does_not_send_pushes(self) -> None:
        """绑卡只写库；命中推送是独立的离线任务。"""

        self.h.create_online_activity()
        response = self.h.client.post(
            "/api/user/cards", json={"product_code": "hsbc_hk_pulse", "nickname": "主力卡"}
        )
        self.assertEqual(201, response.status_code, response.text)
        self.assertEqual([], self.h.email_sender.activity_messages)

    def test_notify_endpoint_sends_one_digest_email(self) -> None:
        self.h.bind_card(self.user_id, "hsbc_hk_pulse")
        self.h.create_online_activity(title="活动一")
        self.h.create_online_activity(title="活动二")
        response = self.h.client.post(
            "/api/account/activity-matches/notify", json={}
        )
        self.assertEqual(200, response.status_code, response.text)
        self.assertTrue(response.json()["sent"])
        self.assertEqual(2, response.json()["matched_total"])
        self.assertEqual(1, len(self.h.email_sender.activity_messages))


if __name__ == "__main__":
    unittest.main()
