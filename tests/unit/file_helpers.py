# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# GNU General Public License v3.0+ (see LICENSE)

"""Shared fixture and real Ansible invocation for batch-file module tests."""

import base64
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from ansible_collections.jomrr.general.plugins.modules import write_files
from ansible_collections.jomrr.general.tests.unit.repo_helpers import run_module


class FileModuleTestCase(unittest.TestCase):
    """Provide isolated file paths and assertions about public module results."""

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.directory)
        self.path = self.directory / "certificate.der"
        self.data = b"\x30\x82\x00\xff\x80\x00batch-file-secret\r\n"
        self.encoded = base64.b64encode(self.data).decode("ascii")

    def write(self, **options: object) -> dict[str, object]:
        """Invoke one item with optional attributes through the module boundary."""
        check = options.pop("check", False)
        task_diff = options.pop("task_diff", False)
        return run_module(
            write_files.main,
            {
                "files": [{"path": str(self.path), "content": self.encoded, **options}],
                "_ansible_check_mode": check,
                "_ansible_diff": task_diff,
            },
        )

    def assert_redacted(self, result: dict[str, object], value: str = "") -> None:
        """Check public results, excluding Ansible's private transport metadata."""
        output = json.dumps(
            {
                key: result.get(key)
                for key in (
                    "msg",
                    "exception",
                    "invocation",
                    "diff",
                    "content",
                    "paths",
                )
            }
        )
        for secret in (self.encoded, "batch-file-secret", value):
            if secret:
                self.assertNotIn(secret, output)
