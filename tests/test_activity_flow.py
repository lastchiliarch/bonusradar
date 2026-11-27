from __future__ import annotations

import unittest

from app.models import LifecycleStatus, VerificationStatus
from app.service import InvalidStateTransitionError, ValidationError
from tests.support import HarnessTestCase


class ActivityFlowTest(HarnessTestCase):
    """Activity lifecycle is driven by operators directly in the database/CLI.

    There is no admin HTTP surface any more, so these tests exercise the same
    rules through `ActivityService`.
    """

    def test_create_activity_binds_card_codes(self) -> None:
        activity = self.h.activity_service.create_activity(self.h.create_activity_payload())
        self.assertEqual(["hsbc_hk_pulse"], activity.card_codes)
        self.assertEqual(LifecycleStatus.PENDING_REVIEW, activity.lifecycle_status)
        self.assertEqual(VerificationStatus.PENDING, activity.verification_status)
        self.assertEqual("香港汇丰银行", activity.issuer_bank_name)

    def test_unknown_card_code_is_rejected(self) -> None:
        with self.assertRaises(ValidationError) as raised:
            self.h.activity_service.create_activity(
                self.h.create_activity_payload(card_codes=["not_a_real_card"])
            )
        self.assertIn("unknown card product codes", str(raised.exception))

    def test_activity_requires_at_least_one_card(self) -> None:
        with self.assertRaises(ValidationError) as raised:
            self.h.activity_service.create_activity(self.h.create_activity_payload(card_codes=[]))
        self.assertIn("at least one card product code", str(raised.exception))

    def test_start_must_precede_end(self) -> None:
        with self.assertRaises(ValidationError) as raised:
            self.h.activity_service.create_activity(
                self.h.create_activity_payload(
                    start_at="2026-12-31T00:00:00Z", end_at="2026-01-01T00:00:00Z"
                )
            )
        self.assertIn("start_at must be earlier than end_at", str(raised.exception))

    def test_publish_requires_review(self) -> None:
        activity = self.h.activity_service.create_activity(self.h.create_activity_payload())
        with self.assertRaises(InvalidStateTransitionError) as raised:
            self.h.activity_service.publish_activity(activity.id, "ops")
        self.assertIn("must be verified", str(raised.exception))

    def test_review_then_publish_makes_activity_public(self) -> None:
        activity = self.h.activity_service.create_activity(self.h.create_activity_payload())
        reviewed = self.h.activity_service.review_activity(
            activity.id, {"reviewed_by": "ops", "review_note": "ok", "is_valid": True}
        )
        self.assertEqual(LifecycleStatus.READY, reviewed.lifecycle_status)

        published = self.h.activity_service.publish_activity(activity.id, "ops")
        self.assertEqual(LifecycleStatus.ONLINE, published.lifecycle_status)

        public = self.h.client.get("/api/activities")
        self.assertEqual(200, public.status_code)
        self.assertEqual(1, public.json()["total"])
        item = public.json()["items"][0]
        self.assertFalse(item["has_full_access"])
        self.assertIsNone(item["deep_link"])

    def test_offline_requires_online_state(self) -> None:
        activity = self.h.activity_service.create_activity(self.h.create_activity_payload())
        with self.assertRaises(InvalidStateTransitionError):
            self.h.activity_service.offline_activity(activity.id, "ops", "test")

    def test_offline_then_delete(self) -> None:
        online = self.h.create_online_activity()
        offline = self.h.activity_service.offline_activity(online.id, "ops", "ended")
        self.assertEqual(LifecycleStatus.OFFLINE, offline.lifecycle_status)

        deleted = self.h.activity_service.delete_activity(online.id, "ops", "duplicate")
        self.assertEqual(LifecycleStatus.DELETED, deleted.lifecycle_status)

    def test_claim_reminder_fields_are_computed(self) -> None:
        payload = self.h.create_activity_payload(
            claim_reminder_enabled=True,
            claim_delay_days=30,
            claim_release_time="10:30",
            start_at="2026-01-01T00:00:00Z",
        )
        activity = self.h.activity_service.create_activity(payload)
        self.assertEqual(1, activity.claim_reminder_enabled)
        self.assertEqual("10:30", activity.claim_release_time)
        self.assertEqual(2026, activity.claim_starts_at.year)
        self.assertEqual(30, activity.claim_delay_days)

    def test_user_submission_requires_review(self) -> None:
        user_id = self.h.create_account().user_uid
        activity = self.h.activity_service.submit_user_activity(
            user_id,
            self.h.create_activity_payload(title="用户投稿活动"),
            account_service=self.h.account_service,
        )
        self.assertEqual("user", activity.submission_source)
        self.assertEqual(LifecycleStatus.PENDING_REVIEW, activity.lifecycle_status)
        self.assertTrue(self.h.activity_service.is_user_submission(activity))

    def test_member_detail_unlocks_full_fields(self) -> None:
        online = self.h.create_online_activity(deep_link="https://example.com/act")
        self.h.login_as("member")
        response = self.h.client.get(f"/api/activities/{online.id}")
        self.assertEqual(200, response.status_code)
        self.assertTrue(response.json()["has_full_access"])
        self.assertEqual("https://example.com/act", response.json()["deep_link"])


if __name__ == "__main__":
    unittest.main()
