from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from app.models import parse_datetime, to_beijing_text


class BeijingTimeTextTest(unittest.TestCase):
    def test_utc_midnight_becomes_eight_am(self) -> None:
        self.assertEqual(
            "2026-01-01 08:00（北京时间）",
            to_beijing_text(parse_datetime("2026-01-01T00:00:00Z")),
        )

    def test_end_of_day_utc_stays_same_day(self) -> None:
        self.assertEqual(
            "2026-12-31 23:59（北京时间）",
            to_beijing_text(parse_datetime("2026-12-31T15:59:59Z")),
        )

    def test_crosses_into_next_day(self) -> None:
        self.assertEqual(
            "2027-01-01 04:00（北京时间）",
            to_beijing_text(parse_datetime("2026-12-31T20:00:00Z")),
        )

    def test_naive_datetime_is_treated_as_utc(self) -> None:
        self.assertEqual(
            "2026-06-01 20:30（北京时间）",
            to_beijing_text(datetime(2026, 6, 1, 12, 30)),
        )

    def test_missing_value_is_dash(self) -> None:
        self.assertEqual("-", to_beijing_text(None))

    def test_already_beijing_time_is_not_shifted_twice(self) -> None:
        beijing = datetime(2026, 3, 1, 9, 0, tzinfo=timezone(timedelta(hours=8)))
        self.assertEqual("2026-03-01 09:00（北京时间）", to_beijing_text(beijing))


if __name__ == "__main__":
    unittest.main()
