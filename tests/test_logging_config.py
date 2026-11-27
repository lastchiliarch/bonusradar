from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app.logging_config import PROJECT_ROOT, resolve_log_path


class ResolveLogPathTest(unittest.TestCase):
    def test_no_configuration_means_stdout_only(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(resolve_log_path())

    def test_blank_values_mean_stdout_only(self) -> None:
        with patch.dict(os.environ, {"LOG_FILE": "  ", "LOG_DIR": ""}, clear=True):
            self.assertIsNone(resolve_log_path())

    def test_explicit_file_wins(self) -> None:
        with patch.dict(os.environ, {"LOG_FILE": "/var/log/br/app.log", "LOG_DIR": "/tmp"}, clear=True):
            self.assertEqual(Path("/var/log/br/app.log"), resolve_log_path())

    def test_log_dir_appends_default_filename(self) -> None:
        with patch.dict(os.environ, {"LOG_DIR": "/var/log/br"}, clear=True):
            self.assertEqual(Path("/var/log/br/bonusradar.log"), resolve_log_path())

    def test_log_dir_respects_custom_filename(self) -> None:
        with patch.dict(os.environ, {"LOG_DIR": "/var/log/br", "LOG_FILE_NAME": "api.log"}, clear=True):
            self.assertEqual(Path("/var/log/br/api.log"), resolve_log_path())

    def test_relative_paths_resolve_against_project_root(self) -> None:
        with patch.dict(os.environ, {"LOG_DIR": "log"}, clear=True):
            self.assertEqual(PROJECT_ROOT / "log" / "bonusradar.log", resolve_log_path())
        with patch.dict(os.environ, {"LOG_FILE": "abc.log"}, clear=True):
            self.assertEqual(PROJECT_ROOT / "abc.log", resolve_log_path())

    def test_unwritable_log_path_does_not_raise(self) -> None:
        from app import logging_config

        with patch.dict(os.environ, {"LOG_FILE": "/proc/definitely/not/writable/app.log"}, clear=True):
            with patch.object(logging_config, "_bonusraders_configured", False, create=True):
                try:
                    logging_config.configure_logging()
                finally:
                    import logging

                    logging.getLogger()._bonusraders_configured = False


if __name__ == "__main__":
    unittest.main()
