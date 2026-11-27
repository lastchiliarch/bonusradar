from __future__ import annotations

import unittest

from app.main import create_repository, parse_args
from app.memory_repository import MemoryRepository


class MainCliTest(unittest.TestCase):
    def test_parse_args_supports_serve_command(self) -> None:
        args = parse_args(["serve", "--host", "127.0.0.1", "--port", "8011", "--backend", "memory"])
        self.assertEqual("serve", args.command)
        self.assertEqual("127.0.0.1", args.host)
        self.assertEqual(8011, args.port)
        self.assertEqual("memory", args.backend)

    def test_parse_args_defaults_to_serve(self) -> None:
        args = parse_args([])
        self.assertEqual("serve", args.command)
        self.assertEqual(8000, args.port)
        self.assertIsNone(args.backend)

    def test_parse_args_supports_dispatch_pushes(self) -> None:
        args = parse_args(["dispatch-pushes", "--activity-id", "12", "--backend", "mysql"])
        self.assertEqual("dispatch-pushes", args.command)
        self.assertEqual(12, args.activity_id)
        self.assertIsNone(args.user_id)

    def test_parse_args_supports_dispatch_claims(self) -> None:
        args = parse_args(["dispatch-claims", "--user-id", "user_1", "--backend", "memory"])
        self.assertEqual("dispatch-claims", args.command)
        self.assertEqual("user_1", args.user_id)
        self.assertEqual("memory", args.backend)

    def test_memory_backend_builds_memory_repository(self) -> None:
        repository = create_repository("memory")
        self.assertIsInstance(repository, MemoryRepository)

    def test_sqlite_backend_is_gone(self) -> None:
        with self.assertRaises(RuntimeError) as context:
            create_repository("sqlite")
        self.assertIn("sqlite backend has been removed", str(context.exception))

    def test_unknown_backend_is_rejected(self) -> None:
        with self.assertRaises(RuntimeError):
            create_repository("postgres")


if __name__ == "__main__":
    unittest.main()
