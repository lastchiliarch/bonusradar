from __future__ import annotations

import unittest

from app.main import parse_args


class MainCliTest(unittest.TestCase):
    def test_parse_args_supports_explicit_serve_command(self) -> None:
        args = parse_args(["serve", "--host", "127.0.0.1", "--port", "8011", "--db", "local.db"])
        self.assertEqual("serve", args.command)
        self.assertEqual("127.0.0.1", args.host)
        self.assertEqual(8011, args.port)
        self.assertEqual("local.db", args.db)
