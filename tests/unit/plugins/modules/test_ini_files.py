# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# GNU General Public License v3.0+ (see LICENSE)

"""INI batch behavior through real Ansible arguments, results and filesystem I/O."""

from __future__ import annotations

import builtins
import os
from typing import cast
from unittest.mock import patch

from ansible_collections.jomrr.general.plugins.modules import ini_files
from ansible_collections.jomrr.general.tests.unit.file_helpers import FileModuleTestCase
from ansible_collections.jomrr.general.tests.unit.repo_helpers import run_module


class IniFileTests(FileModuleTestCase):
    """Check line preservation, batching, partial failures and diff controls."""

    def test_option_edits_and_idempotence(self) -> None:
        """Edit selected lines and add sections while retaining unrelated content."""
        original = (
            "# header\n"
            "[service]\n"
            "# port = example\n"
            "port = 80\n"
            "remove = obsolete\n"
            "keep = unchanged\n"
            "\n"
            "# trailing\n"
            "[other]\n"
            "port = 99\n"
            ""
        )
        for compact in (False, True):
            separator = "=" if compact else " = "
            self.path.write_text(original, encoding="utf-8")
            files = [
                {
                    "path": str(self.path),
                    "no_extra_spaces": compact,
                    "options": [
                        {"section": "service", "option": "port", "value": "443"},
                        {"section": "service", "option": "remove", "state": "absent"},
                        {"section": "service", "option": "added", "value": "yes"},
                        {"section": "new", "option": "item", "value": "enabled"},
                    ],
                }
            ]
            expected = (
                "# header\n"
                "[service]\n"
                f"port{separator}443\n"
                "keep = unchanged\n"
                f"added{separator}yes\n"
                "\n"
                "# trailing\n"
                "[other]\n"
                "port = 99\n"
                "[new]\n"
                f"item{separator}enabled\n"
                ""
            )
            for check in (True, False):
                result = run_module(
                    ini_files.main,
                    {
                        "files": files,
                        "_ansible_check_mode": check,
                        "_ansible_diff": True,
                    },
                )
                self.assertEqual(result["paths"], [str(self.path)])
                changes = cast(dict[str, list[dict[str, str]]], result["options"])
                self.assertEqual(
                    [item["option"] for item in changes[str(self.path)]],
                    ["port", "remove", "added", "item"],
                )
                self.assertEqual(self.path.read_text(), original if check else expected)
                diffs = cast(list[dict[str, str]], result["diff"])
                self.assertEqual(diffs[0]["before"], original)
                self.assertEqual(diffs[0]["after"], expected)
            before = self.path.stat()
            for check in (True, False):
                repeated = run_module(
                    ini_files.main,
                    {
                        "files": files,
                        "_ansible_check_mode": check,
                        "_ansible_diff": True,
                    },
                )
                self.assertFalse(repeated["changed"])
                self.assertNotIn("diff", repeated)
                self.assertEqual(repeated["options"], {})
                self.assertEqual(self.path.stat().st_ino, before.st_ino)

    def test_batch_reads_writes_and_diff_controls(self) -> None:
        """Read and rename once per file; keep its diff control independent."""
        hidden = self.directory / "private.ini"
        self.path.write_text("[main]\na = before\nb = before\n", encoding="utf-8")
        files = [
            {
                "path": str(self.path),
                "options": [
                    {"section": "main", "option": "a", "value": "after"},
                    {"section": "main", "option": "b", "value": "after"},
                ],
            },
            {
                "path": str(hidden),
                "diff": False,
                "options": [
                    {"option": "credential", "value": "private-value"},
                ],
            },
        ]
        with (
            patch("builtins.open", wraps=builtins.open) as opened,
            patch("os.rename", wraps=os.rename) as renamed,
        ):
            result = run_module(ini_files.main, {"files": files, "_ansible_diff": True})
        self.assertEqual(
            sum(call.args == (str(self.path), "rb") for call in opened.call_args_list),
            1,
        )
        self.assertEqual(
            sum(
                os.fsdecode(call.args[1]) == str(self.path)
                for call in renamed.call_args_list
            ),
            1,
        )
        self.assertEqual(result["paths"], [str(self.path), str(hidden)])
        self.assertNotIn("private-value", str(result["diff"]))
        self.assertIn("credential = private-value", hidden.read_text())

    def test_partial_failure_and_creation(self) -> None:
        """A later absent destination fails without rolling back earlier changes."""
        missing = self.directory / "absent.ini"
        option = {"section": "section", "option": "key", "value": "value"}
        for check in (True, False):
            result = run_module(
                ini_files.main,
                {
                    "files": [
                        {"path": str(self.path), "options": [option]},
                        {"path": str(missing), "create": False, "options": [option]},
                    ],
                    "_ansible_check_mode": check,
                },
            )
            self.assertTrue(result["failed"])
            self.assertTrue(result["changed"])
            self.assertEqual(result["paths"], [str(self.path)])
            self.assertEqual(
                list(cast(dict[str, object], result["options"])), [str(self.path)]
            )
            self.assertEqual(self.path.exists(), not check)
            self.assertFalse(missing.exists())
            self.assertNotIn("diff", result)

        # File helpers terminate through fail_json; their failures need progress too.
        self.path.unlink()
        failed_attributes = run_module(
            ini_files.main,
            {
                "files": [
                    {"path": str(self.path), "options": [option]},
                    {
                        "path": str(missing),
                        "options": [option],
                        "owner": "nonexistent-jomrr-batch-user",
                    },
                ]
            },
        )
        self.assertTrue(failed_attributes["failed"])
        self.assertEqual(failed_attributes["paths"], [str(self.path)])
        self.assertTrue(failed_attributes["changed"])

    def test_duplicate_options_comments_and_global_section(self) -> None:
        """Prefer the matching value, preserve commented removals and later sections."""
        self.path.write_text(
            (
                "# explanation\n"
                "root=old\n"
                "[main]\n"
                "key = wrong\n"
                "# key = right\n"
                "key = duplicate\n"
                "# remove = example\n"
                "remove = active\n"
                "[main]\n"
                "key = later\n"
                ""
            ),
            encoding="utf-8",
        )
        result = run_module(
            ini_files.main,
            {
                "files": [
                    {
                        "path": str(self.path),
                        "options": [
                            {"option": "root", "value": "new"},
                            {"section": "main", "option": "key", "value": "right"},
                            {"section": "main", "option": "remove", "state": "absent"},
                        ],
                    }
                ]
            },
        )
        self.assertTrue(result["changed"])
        self.assertEqual(
            self.path.read_text(),
            (
                "# explanation\n"
                "root = new\n"
                "[main]\n"
                "key = right\n"
                "# remove = example\n"
                "[main]\n"
                "key = later\n"
                ""
            ),
        )

    def test_invalid_input_and_nontext_files(self) -> None:
        """Reject malformed options and undecodable files without content in errors."""
        self.path.write_bytes(self.data)
        result = run_module(
            ini_files.main, {"files": [{"path": str(self.path), "options": []}]}
        )
        self.assertTrue(result["failed"])
        self.assert_redacted(result)
        self.assertEqual(self.path.read_bytes(), self.data)
        self.path.unlink()
        for option in (
            {"option": "key"},
            {"option": "key", "value": "one\nsecond=two"},
        ):
            result = run_module(
                ini_files.main,
                {"files": [{"path": str(self.path), "options": [option]}]},
            )
            self.assertTrue(result["failed"])
            self.assertFalse(self.path.exists())
