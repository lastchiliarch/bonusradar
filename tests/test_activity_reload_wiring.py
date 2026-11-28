"""lifespan 挂载：reloader 随应用启停。

注意：本文件依赖 create_app(activity_reloader=...) 的签名，与 http_app 的其它
在建改动一起提交（rate limit / get_visible_activity）。
"""

from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app.http_app import create_app
from tests.support import Harness


class LifespanTest(unittest.TestCase):
    def test_reloader_started_and_stopped_with_app(self):
        h = Harness()
        started: list[int] = []

        class FakeReloader:
            def __init__(self) -> None:
                self.cancelled = False

            async def run_forever(self) -> None:
                started.append(1)
                try:
                    import asyncio

                    await asyncio.sleep(3600)
                except BaseException:
                    self.cancelled = True
                    raise

        reloader = FakeReloader()
        app = create_app(
            h.activity_service,
            user_card_service=h.user_card_service,
            account_service=h.account_service,
            resend_webhook_service=h.webhook_service,
            auth_service=h.auth_service,
            card_catalog_service=h.catalog_service,
            activity_reloader=reloader,
        )
        self.assertIs(app.state.activity_reloader, reloader)
        with TestClient(app) as client:
            self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(started, [1])
        self.assertTrue(reloader.cancelled)
        h.close()


if __name__ == "__main__":
    unittest.main()
