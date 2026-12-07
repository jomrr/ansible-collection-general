# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# GNU General Public License v3.0+ (see LICENSE)

"""Batch file contracts through real Ansible argument validation and results."""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from unittest.mock import patch

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.jomrr.general.plugins.modules import slurp_files, write_files
from ansible_collections.jomrr.general.tests.unit.file_helpers import FileModuleTestCase
from ansible_collections.jomrr.general.tests.unit.repo_helpers import run_module


class BatchFileTests(FileModuleTestCase):
    """Check byte preservation, optional attributes, predictions and safe failures."""

    def test_slurp_binary_empty_and_check_mode(self) -> None:
        """Reading and check mode return the same complete mapping without changes."""
        self.path.write_bytes(self.data)
        empty = self.directory / "empty"
        empty.touch()
        for check in (False, True):
            result = run_module(
                slurp_files.main,
                {
                    "paths": [os.path.relpath(self.path), str(empty)],
                    "_ansible_check_mode": check,
                },
            )
            self.assertFalse(result["changed"])
            self.assertEqual(
                result["content"], {str(self.path): self.encoded, str(empty): ""}
            )

    def test_slurp_failure_omits_partial_contents(self) -> None:
        """Skip missing paths only when requested; otherwise omit partial contents."""
        self.path.write_bytes(self.data)
        missing = self.directory / "missing"
        for check in (False, True):
            arguments = {
                "paths": [str(self.path), os.path.relpath(missing)],
                "_ansible_check_mode": check,
            }
            result = run_module(slurp_files.main, arguments)
            self.assertTrue(result["failed"])
            self.assertEqual(result["msg"], f"{missing}: {os.strerror(errno.ENOENT)}")
            self.assertNotIn("content", result)
            self.assert_redacted(result)
            skipped = run_module(slurp_files.main, {**arguments, "skip_missing": True})
            self.assertFalse(skipped["changed"])
            self.assertEqual(skipped["content"], {str(self.path): self.encoded})
            self.assertEqual(skipped["missing"], [str(missing)])

    def test_slurp_denied_read(self) -> None:
        """Skipping missing paths never hides permission errors or returns contents."""
        self.path.write_bytes(self.data)
        for skip_missing in (False, True):
            with patch(
                "ansible_collections.jomrr.general.plugins.modules.slurp_files.open",
                side_effect=PermissionError(errno.EACCES, os.strerror(errno.EACCES)),
                create=True,
            ):
                result = run_module(
                    slurp_files.main,
                    {
                        "paths": [str(self.path)],
                        "skip_missing": skip_missing,
                    },
                )
            self.assertTrue(result["failed"])
            self.assertEqual(result["msg"], f"{self.path}: {os.strerror(errno.EACCES)}")
            self.assertNotIn("content", result)

    def test_slurp_nonregular_files(self) -> None:
        """Reject directories and FIFOs before opening, even with skip_missing."""
        directory = self.directory / "directory"
        directory.mkdir()
        os.mkfifo(self.path)
        for path in (directory, self.path):
            for skip_missing in (False, True):
                result = run_module(
                    slurp_files.main,
                    {
                        "paths": [str(path)],
                        "skip_missing": skip_missing,
                    },
                )
                self.assertTrue(result["failed"])
                self.assertEqual(result["msg"], f"{path}: not a regular file")
                self.assertNotIn("content", result)

    def test_force_false_creates_only_missing_files(self) -> None:
        """Create missing files and leave existing content and attributes alone."""
        for check in (True, False):
            result = self.write(force=False, mode="0600", check=check)
            self.assertTrue(result["changed"])
            self.assertEqual(self.path.exists(), not check)
            if not check:
                self.assertEqual(self.path.read_bytes(), self.data)
                self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
            self.path.write_bytes(b"existing contents")
            self.path.chmod(0o600)
            before = self.path.stat()
            with patch(
                "ansible_collections.jomrr.general.plugins.module_utils."
                "_batch_files.open",
                side_effect=AssertionError("Existing contents must not be read"),
                create=True,
            ):
                skipped = self.write(
                    force=False,
                    mode="0644",
                    owner="nonexistent-batch-user",
                    group="nonexistent-batch-group",
                    backup=True,
                    validate="/bin/false %s",
                    diff=True,
                    task_diff=True,
                    check=check,
                )
            self.assertNotIn("failed", skipped)
            self.assertFalse(skipped["changed"])
            self.assertEqual(skipped["paths"], [])
            self.assertNotIn("diff", skipped)
            self.assertNotIn("backups", skipped)
            self.assertEqual(self.path.stat(), before)
            self.assertEqual(self.path.read_bytes(), b"existing contents")
            self.assertEqual(list(self.directory.iterdir()), [self.path])
            self.path.unlink()

    def test_empty_batches(self) -> None:
        """An empty batch is a successful no-op."""
        read = run_module(slurp_files.main, {"paths": []})
        written = run_module(write_files.main, {"files": []})
        self.assertEqual(read["content"], {})
        self.assertFalse(read["changed"])
        self.assertEqual(written["paths"], [])
        self.assertFalse(written["changed"])

    def test_binary_round_trip_and_idempotence(self) -> None:
        """Write binary and empty files and preserve inodes on a repeated batch."""
        empty = self.directory / "empty"
        files = [
            {"path": str(self.path), "content": self.encoded},
            {"path": str(empty), "content": ""},
        ]
        result = run_module(write_files.main, {"files": files})
        self.assertTrue(result["changed"])
        self.assertEqual(result["paths"], [str(self.path), str(empty)])
        self.assertEqual(self.path.read_bytes(), self.data)
        self.assertEqual(empty.read_bytes(), b"")
        self.assert_redacted(result)
        before = self.path.stat()
        repeated = run_module(write_files.main, {"files": files})
        self.assertFalse(repeated["changed"])
        self.assertEqual(repeated["paths"], [])
        self.assertEqual(self.path.stat().st_ino, before.st_ino)
        self.assertEqual(self.path.stat().st_mtime_ns, before.st_mtime_ns)
        self.assert_redacted(repeated)

    def test_new_file_umask_and_omitted_attributes(self) -> None:
        """New files follow umask; later omitted permissions are never reset."""
        previous = os.umask(0o027)
        try:
            self.write()
        finally:
            os.umask(previous)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)
        self.path.chmod(0o604)
        self.assertFalse(self.write()["changed"])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o604)
        self.path.write_bytes(b"old contents")
        self.assertTrue(self.write()["changed"])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o604)

    def test_explicit_new_file_mode_at_publication(self) -> None:
        """New content is never published with permissions exceeding its mode."""
        real_chmod = os.chmod
        real_rename = os.rename
        observed: list[int] = []
        expected = 0

        def observe_chmod(path: str | bytes, mode: int) -> None:
            real_chmod(path, mode)
            target = Path(os.fsdecode(path))
            if target.parent == self.directory and target.stat().st_size:
                permissions = stat.S_IMODE(target.stat().st_mode)
                self.assertEqual(permissions & ~expected, 0)
                observed.append(permissions)

        def observe_rename(source: str | bytes, destination: str | bytes) -> None:
            self.assertEqual(stat.S_IMODE(os.stat(source).st_mode), expected)
            real_rename(source, destination)
            observed.append(stat.S_IMODE(os.stat(destination).st_mode))

        previous = os.umask(0o022)
        try:
            for mode, expected in (("0600", 0o600), ("g+w", 0o664)):
                with self.subTest(mode=mode):
                    observed.clear()
                    with (
                        patch("os.chmod", side_effect=observe_chmod),
                        patch("os.rename", side_effect=observe_rename),
                    ):
                        result = self.write(mode=mode)
                    self.assertTrue(result["changed"])
                    self.assertTrue(observed)
                    self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), expected)
                    self.assertEqual(self.path.read_bytes(), self.data)
                    self.assertFalse(self.write(mode=mode)["changed"])
                    self.path.unlink()
        finally:
            os.umask(previous)

    def test_attribute_only_changes(self) -> None:
        """Explicit attributes converge without replacing unchanged contents."""
        self.path.write_bytes(self.data)
        self.path.chmod(0o600)
        inode = self.path.stat().st_ino
        owner = 65534 if os.getuid() == 0 else os.getuid()
        group = 65534 if os.getuid() == 0 else os.getgid()
        result = self.write(mode="0640", owner=str(owner), group=str(group))
        self.assertEqual(result["paths"], [str(self.path)])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)
        self.assertEqual(self.path.stat().st_ino, inode)
        self.assertEqual(self.path.stat().st_uid, owner)
        self.assertEqual(self.path.stat().st_gid, group)
        self.assertFalse(self.write(mode="u=rw,g=r,o=")["changed"])

    def test_check_mode_before_and_after_convergence(self) -> None:
        """Predict creation, content and attribute changes without writing files."""
        predicted = self.write(check=True, mode="0640")
        self.assertEqual(predicted["paths"], [str(self.path)])
        self.assertEqual(list(self.directory.iterdir()), [])
        self.path.write_bytes(b"old contents")
        self.path.chmod(0o600)
        before = self.path.stat()
        self.assertTrue(self.write(check=True, mode="0640")["changed"])
        self.assertEqual(self.path.read_bytes(), b"old contents")
        self.assertEqual(self.path.stat().st_mode, before.st_mode)
        self.assertTrue(self.write(mode="0640")["changed"])
        self.assertFalse(self.write(check=True, mode="0640")["changed"])

    def test_missing_parent_and_partial_batch(self) -> None:
        """A failed later item reports completed paths without leaking input."""
        missing = self.directory / "missing" / "certificate.der"
        for check in (True, False):
            result = run_module(
                write_files.main,
                {
                    "files": [
                        {"path": str(self.path), "content": self.encoded},
                        {"path": str(missing), "content": self.encoded},
                    ],
                    "_ansible_check_mode": check,
                },
            )
            self.assertTrue(result["failed"])
            self.assertEqual(result["msg"], f"{missing}: {os.strerror(errno.ENOENT)}")
            self.assertEqual(result["paths"], [str(self.path)])
            self.assert_redacted(result)

    def test_invalid_content_and_argument_errors_are_redacted(self) -> None:
        """Real argument validation and malformed base64 never echo secret content."""
        for content in ("batch-file-secret!", "non-ascii-ü", "YWJjZA"):
            result = self.write(content=content)
            self.assertTrue(result["failed"])
            self.assert_redacted(result, content)
            self.assertFalse(self.path.exists())
        for item in (
            {"content": self.encoded},
            {"path": str(self.path), "content": self.encoded, "unknown": True},
        ):
            result = run_module(write_files.main, {"files": [item]})
            self.assertTrue(result["failed"])
            self.assert_redacted(result)

    def test_acl_argument_validation(self) -> None:
        """Reject competing permission models and non-access ACL input before writes."""
        for options in (
            {"mode": "0600", "acl": ["user::rw-", "group::---", "other::---"]},
            {"acl": ["default:user::rw-"]},
            {"acl": ["user::rw-\nother::r--"]},
        ):
            with self.subTest(options=options):
                result = self.write(**options)
                self.assertTrue(result["failed"])
                self.assertFalse(self.path.exists())
                self.assertEqual(list(self.directory.iterdir()), [])
                self.assert_redacted(result)

    def test_symlinks_are_rejected_even_when_contents_match(self) -> None:
        """Both normal and dangling destination links remain untouched."""
        target = self.directory / "target"
        target.write_bytes(self.data)
        self.path.symlink_to(target)
        for check, force in (
            (False, True),
            (True, True),
            (False, False),
            (True, False),
        ):
            result = self.write(check=check, force=force)
            self.assertTrue(result["failed"])
            self.assertEqual(result["msg"], f"{self.path}: is a symbolic link")
            self.assertTrue(self.path.is_symlink())
            self.assertEqual(target.read_bytes(), self.data)
        target.unlink()
        self.assertTrue(self.write()["failed"])
        self.assertTrue(self.path.is_symlink())
        self.assertFalse(target.exists())

    def test_parent_symlinks_and_slurp_links(self) -> None:
        """Allow linked parent directories for writing and linked files for reading."""
        parent = self.directory / "linked-directory"
        parent.symlink_to(self.directory, target_is_directory=True)
        result = self.write(path=str(parent / self.path.name))
        self.assertTrue(result["changed"])
        self.assertEqual(self.path.read_bytes(), self.data)
        link = self.directory / "current.der"
        link.symlink_to(self.path)
        read = run_module(slurp_files.main, {"paths": [str(link)]})
        self.assertEqual(read["content"], {str(link): self.encoded})

    def test_failed_atomic_move_removes_temporary_file(self) -> None:
        """An I/O failure leaves the original file and no temporary content behind."""
        self.path.write_bytes(b"original")
        with patch.object(
            AnsibleModule, "atomic_move", side_effect=OSError(errno.EIO, "I/O error")
        ):
            result = self.write()
        self.assertTrue(result["failed"])
        self.assertEqual(self.path.read_bytes(), b"original")
        self.assertEqual(list(self.directory.iterdir()), [self.path])
        self.assert_redacted(result)

        self.path.unlink()
        previous = os.umask(0o022)
        try:
            with patch.object(
                AnsibleModule,
                "atomic_move",
                side_effect=OSError(errno.EIO, "I/O error"),
            ):
                result = self.write(mode="0600")
            self.assertTrue(result["failed"])
            self.assertEqual(list(self.directory.iterdir()), [])
            self.assertEqual(os.umask(0o022), 0o022)
        finally:
            os.umask(previous)
