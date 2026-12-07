# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# GNU General Public License v3.0+ (see LICENSE)

"""Backup and validation contracts through Ansible's real module interface."""

from __future__ import annotations

import json
import shlex
import stat
import sys
from pathlib import Path
from typing import cast

from ansible_collections.jomrr.general.plugins.modules import write_files
from ansible_collections.jomrr.general.tests.unit.file_helpers import FileModuleTestCase
from ansible_collections.jomrr.general.tests.unit.repo_helpers import run_module


class FileValidationTests(FileModuleTestCase):
    """Check accepted and rejected candidates, backups and check mode."""

    def test_backup_lifecycle(self) -> None:
        """Back up only existing content replacements, with Ansible names and modes."""
        for check in (True, False):
            for previous in (None, self.data, b"old content"):
                with self.subTest(check=check, previous=previous):
                    if previous is not None:
                        self.path.write_bytes(previous)
                        self.path.chmod(0o600)
                    result = self.write(backup=True, check=check)
                    expected = not check and previous not in (None, self.data)
                    self.assertEqual("backups" in result, expected)
                    if expected:
                        backup = Path(
                            cast(dict[str, str], result["backups"])[str(self.path)]
                        )
                        self.assertRegex(
                            backup.name,
                            r"certificate.der\.\d+\.\d{4}-\d{2}-\d{2}@"
                            r"\d{2}:\d{2}:\d{2}~$",
                        )
                        self.assertEqual(backup.read_bytes(), previous)
                        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
                        backup.unlink()
                    self.assertEqual(
                        self.path.exists(), previous is not None or not check
                    )
                    if self.path.exists():
                        self.assertEqual(
                            self.path.read_bytes(), previous if check else self.data
                        )
                        self.path.unlink()
        self.path.write_bytes(self.data)
        self.path.chmod(0o600)
        result = self.write(backup=True, mode="0640")
        self.assertTrue(result["changed"])
        self.assertNotIn("backups", result)

    def test_validation_candidates(self) -> None:
        """Validate changed/new contents with requested mode, even in check mode."""
        script = self.directory / "validator.py"
        marker = self.directory / "observed.json"
        script.write_text(
            "import json, pathlib, stat, sys\n"
            "candidate = pathlib.Path(sys.argv[1])\n"
            "pathlib.Path(sys.argv[2]).write_text(json.dumps({\n"
            " 'path': str(candidate), 'mode': stat.S_IMODE(candidate.stat().st_mode),\n"
            " 'parent_mode': stat.S_IMODE(candidate.parent.stat().st_mode),\n"
            " 'length': len(candidate.read_bytes())}))\n"
            "print(candidate.read_bytes())\n",
            encoding="utf-8",
        )
        command = shlex.join([sys.executable, str(script), "%s", str(marker)])
        for check in (True, False):
            for previous in (None, self.data, b"original"):
                with self.subTest(check=check, previous=previous):
                    if previous is not None:
                        self.path.write_bytes(previous)
                        self.path.chmod(0o640)
                    result = self.write(validate=command, mode="0600", check=check)
                    self.assertNotIn("failed", result)
                    self.assertEqual(marker.exists(), previous != self.data)
                    if marker.exists():
                        observed = json.loads(marker.read_text())
                        self.assertEqual(observed["mode"], 0o600)
                        self.assertEqual(observed["parent_mode"], 0o700)
                        self.assertEqual(observed["length"], len(self.data))
                        self.assertFalse(Path(observed["path"]).exists())
                        marker.unlink()
                    if self.path.exists():
                        self.assertEqual(
                            self.path.read_bytes(), previous if check else self.data
                        )
                        self.assertEqual(
                            stat.S_IMODE(self.path.stat().st_mode),
                            0o640 if check else 0o600,
                        )
                        self.path.unlink()
                    self.assert_redacted(result)

    def test_rejected_validation_and_partial_batch(self) -> None:
        """Rejection retains the destination and earlier completed files."""
        script = self.directory / "reject.py"
        script.write_text(
            (
                "import sys\n"
                "print('invalid configuration', file=sys.stderr)\n"
                "sys.exit(3)\n"
                ""
            ),
            encoding="utf-8",
        )
        command = shlex.join([sys.executable, str(script), "%s"])
        for check in (True, False):
            for exists in (False, True):
                with self.subTest(check=check, exists=exists):
                    if exists:
                        self.path.write_bytes(b"original")
                        self.path.chmod(0o640)
                    result = self.write(
                        validate=command, backup=True, mode="0600", check=check
                    )
                    self.assertTrue(result["failed"])
                    self.assertEqual(
                        result["msg"],
                        f"{self.path}: validation failed (rc=3): invalid configuration",
                    )
                    self.assertNotIn("backups", result)
                    self.assertEqual(self.path.exists(), exists)
                    if exists:
                        self.assertEqual(self.path.read_bytes(), b"original")
                        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)
                        self.path.unlink()
                    self.assert_redacted(result)
                    self.assertEqual(list(self.directory.iterdir()), [script])
        earlier = self.directory / "earlier"
        result = run_module(
            write_files.main,
            {
                "files": [
                    {"path": str(earlier), "content": self.encoded},
                    {
                        "path": str(self.path),
                        "content": self.encoded,
                        "validate": command,
                    },
                ]
            },
        )
        self.assertTrue(result["changed"])
        self.assertEqual(result["paths"], [str(earlier)])
        self.assertEqual(earlier.read_bytes(), self.data)

    def test_invalid_validator_commands(self) -> None:
        """Invalid validator commands identify the destination safely."""
        for command in ("true", "true %s %s", "true '%s", "/missing-validator %s"):
            with self.subTest(command=command):
                result = self.write(validate=command, check=True)
                self.assertTrue(result["failed"])
                self.assertTrue(str(result["msg"]).startswith(f"{self.path}: "))
                self.assertFalse(self.path.exists())
                self.assertEqual(list(self.directory.iterdir()), [])
                self.assert_redacted(result)
