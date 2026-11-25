from __future__ import annotations

import subprocess
import unittest
from pathlib import Path


class FrontendPageRuntimeTest(unittest.TestCase):
    def test_register_page_submit_runs_without_global_script_conflicts(self) -> None:
        script = Path(__file__).with_name("register_page_runtime_check.js")
        result = subprocess.run(
            ["node", str(script)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            0,
            result.returncode,
            msg=f"stdout:\n{result.stdout}\n\nstderr:\n{result.stderr}",
        )

