# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# GNU General Public License v3.0+ (see LICENSE)

"""Opt-in file diffs through real Ansible arguments and results."""

from __future__ import annotations

import base64
import errno
import json
import os
import stat
from typing import cast
from unittest.mock import patch

from ansible_collections.jomrr.general.plugins.module_utils._batch_files import (
    AttributeDiff,
    FileDiff,
)
from ansible_collections.jomrr.general.plugins.modules import write_files
from ansible_collections.jomrr.general.tests.unit.file_helpers import FileModuleTestCase
from ansible_collections.jomrr.general.tests.unit.repo_helpers import run_module


class FileDiffTests(FileModuleTestCase):
    """Exercise diff visibility, predictions and errors independently of writing."""

    def test_content_diffs(self) -> None:
        """Check text, creation and binary changes without spurious diffs."""
        for check in (True, False):
            for before, after in (
                (None, b"new config\n"),
                (None, b""),
                (b"old config\n", b"new config\n"),
                (b"unchanged\n", b"unchanged\n"),
                (b"old binary\xff", b"new text"),
                (b"old text", b"new binary\xff"),
                (None, b"new binary\xff"),
            ):
                with self.subTest(check=check, before=before, after=after):
                    self.path.unlink(missing_ok=True)
                    if before is not None:
                        self.path.write_bytes(before)
                    result = self.write(
                        content=base64.b64encode(after).decode(),
                        diff=True,
                        task_diff=True,
                        check=check,
                    )
                    diffs = cast("list[FileDiff]", result.get("diff", []))
                    self.assertEqual(result["changed"], before != after)
                    if before == after:
                        self.assertNotIn("diff", result)
                    elif b"\xff" in (before or b"") + after:
                        self.assertEqual(
                            diffs[0],
                            {"prepared": f"{self.path}: binary content changes\n"},
                        )
                        self.assertNotIn("old text", json.dumps(result))
                        self.assertNotIn("new text", json.dumps(result))
                    else:
                        text_diff = diffs[0]
                        self.assertEqual(text_diff["before"], (before or b"").decode())
                        self.assertEqual(text_diff["after"], after.decode())
                        self.assertEqual(text_diff["after_header"], str(self.path))
                    expected = before if check else after
                    if expected is None:
                        self.assertFalse(self.path.exists())
                    else:
                        self.assertEqual(self.path.read_bytes(), expected)

    def test_diff_requires_both_options(self) -> None:
        """Neither per-file opt-in nor task diff mode alone exposes content."""
        for check in (True, False):
            for per_file, task in ((False, True), (True, False), (False, False)):
                self.path.write_bytes(b"old protected text")
                result = self.write(diff=per_file, task_diff=task, check=check)
                self.assertNotIn("diff", result)
                self.assert_redacted(result, "old protected text")

    def test_attribute_diffs(self) -> None:
        """Ansible reports enforced attributes without including unchanged contents."""
        for check in (True, False):
            self.path.unlink(missing_ok=True)
            self.path.write_bytes(self.data)
            self.path.chmod(0o600)
            before = self.path.stat()
            owner = 65534 if os.getuid() == 0 else os.getuid()
            group = 65534 if os.getuid() == 0 else os.getgid()
            result = self.write(
                diff=True,
                task_diff=True,
                check=check,
                mode="0640",
                owner=str(owner),
                group=str(group),
            )
            diffs = cast(list[AttributeDiff], result["diff"])
            self.assertEqual(len(diffs), 1)
            attributes = diffs[0]
            self.assertEqual(attributes["before"]["mode"], "0600")
            self.assertEqual(attributes["after"]["mode"], "0640")
            if os.getuid() == 0:
                self.assertEqual(attributes["before"]["owner"], before.st_uid)
                self.assertEqual(attributes["after"]["owner"], owner)
                self.assertEqual(attributes["after"]["group"], group)
            self.assertEqual(self.path.stat().st_ino, before.st_ino)
            self.assertEqual(
                stat.S_IMODE(self.path.stat().st_mode), 0o600 if check else 0o640
            )
            self.assert_redacted(result)

    def test_mixed_diff_batch(self) -> None:
        """Public diffs never include the adjacent protected file's old or new data."""
        public = self.directory / "public.conf"
        for check in (True, False):
            self.path.write_bytes(b"old protected text")
            public.write_bytes(b"public old")
            result = run_module(
                write_files.main,
                {
                    "files": [
                        {
                            "path": str(public),
                            "content": "cHVibGljIG5ldw==",
                            "diff": True,
                        },
                        {"path": str(self.path), "content": self.encoded},
                    ],
                    "_ansible_check_mode": check,
                    "_ansible_diff": True,
                },
            )
            diffs = cast(list[FileDiff], result["diff"])
            self.assertEqual(diffs[0]["after"], "public new")
            self.assertEqual(len(diffs), 1)
            self.assert_redacted(result, "old protected text")
            self.assertEqual(
                self.path.read_bytes(), b"old protected text" if check else self.data
            )

    def test_diff_read_errors_hide_content(self) -> None:
        """Reject non-regular files and denied reads before creating any diff."""
        for check in (True, False):
            self.path.mkdir()
            result = self.write(diff=True, task_diff=True, check=check)
            self.assertTrue(result["failed"])
            self.assertNotIn("diff", result)
            self.path.rmdir()
            os.mkfifo(self.path)
            result = self.write(diff=True, task_diff=True, check=check)
            self.assertTrue(result["failed"])
            self.assertNotIn("diff", result)
            self.path.unlink()
            self.path.write_bytes(self.data)
            with patch(
                "ansible_collections.jomrr.general.plugins.module_utils."
                "_batch_files.open",
                side_effect=PermissionError(errno.EACCES, os.strerror(errno.EACCES)),
                create=True,
            ):
                result = self.write(diff=True, task_diff=True, check=check)
            self.assertTrue(result["failed"])
            self.assertNotIn("diff", result)
            self.assert_redacted(result)
            self.path.unlink()
