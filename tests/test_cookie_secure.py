"""会话 cookie 的 Secure 标志：HTTPS 部署必须开，本地 http 调试必须关。"""

from __future__ import annotations

import os
import unittest
from unittest import mock

from app.http_app import cookie_secure


class CookieSecureTest(unittest.TestCase):
    def test_https_base_url_enables_secure(self) -> None:
        with mock.patch.dict(os.environ, {"APP_BASE_URL": "https://mail.example.com"}, clear=False):
            os.environ.pop("SESSION_COOKIE_SECURE", None)
            self.assertTrue(cookie_secure())

    def test_http_base_url_keeps_it_off(self) -> None:
        with mock.patch.dict(os.environ, {"APP_BASE_URL": "http://127.0.0.1:8000"}, clear=False):
            os.environ.pop("SESSION_COOKIE_SECURE", None)
            self.assertFalse(cookie_secure())

    def test_explicit_override_wins(self) -> None:
        with mock.patch.dict(os.environ, {"APP_BASE_URL": "https://mail.example.com", "SESSION_COOKIE_SECURE": "0"}):
            self.assertFalse(cookie_secure())
        with mock.patch.dict(os.environ, {"APP_BASE_URL": "http://127.0.0.1:8000", "SESSION_COOKIE_SECURE": "1"}):
            self.assertTrue(cookie_secure())


if __name__ == "__main__":
    unittest.main()
