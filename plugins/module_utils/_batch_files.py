# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# GNU General Public License v3.0+ (see LICENSE)

"""Shared file comparison, diffs and atomic replacement for batch modules."""

from __future__ import annotations

import errno
import os
import shlex
import shutil
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypedDict, cast

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.jomrr.general.plugins.module_utils._file_acl import (
    AccessACL,
    prepare_access_acl,
)


def file_argument_spec(diff: bool) -> dict[str, dict[str, object]]:
    """Common per-file options; callers explicitly select their diff default."""
    return {
        "path": {"type": "path", "required": True},
        "mode": {"type": "raw"},
        "owner": {"type": "str"},
        "group": {"type": "str"},
        "backup": {"type": "bool", "default": False},
        "diff": {"type": "bool", "default": diff},
    }


class FileItem(TypedDict):
    """Ansible-validated input; absent optional attributes are normalized to None."""

    path: str
    backup: bool
    diff: bool
    mode: object
    owner: str | None
    group: str | None


class FileOptions(FileItem, total=False):
    """Optional extensions used by the base64 writer."""

    acl: list[str] | None
    validate: str


@dataclass
class FileResult:
    """Outcome of one file operation, excluding its contents."""

    changed: bool
    diffs: list[FileDiff]
    backup_file: str = ""


class AttributeState(TypedDict, total=False):
    """Filesystem properties represented by an Ansible attribute diff."""

    path: str
    state: str
    mode: object
    owner: str | int
    group: str | int
    acl: list[str]


class AttributeDiff(TypedDict):
    """Ansible's structured before/after attribute representation."""

    before: AttributeState
    after: AttributeState
    before_header: str
    after_header: str


class FileDiff(TypedDict, total=False):
    """Ansible diff entry containing text, attributes or a binary-change notice."""

    before: str | AttributeState
    after: str | AttributeState
    before_header: str
    after_header: str
    prepared: str


def _content_diff(path: str, before: bytes | None, after: bytes) -> FileDiff:
    """Decode only explicitly opted-in contents, never partial binary content."""
    try:
        return FileDiff(
            before=(before or b"").decode("utf-8"),
            after=after.decode("utf-8"),
            before_header=path,
            after_header=path,
        )
    except UnicodeDecodeError:
        return FileDiff(prepared=f"{path}: binary content changes\n")


def _attribute_diff(path: str, item: FileOptions, exists: bool) -> AttributeDiff:
    """For a new file, describe requested attributes instead of staging permissions."""
    before = AttributeState(path=path)
    after = AttributeState(path=path)
    if not exists:
        before["state"] = "absent"
        after["state"] = "file"
        if item["mode"] is not None:
            after["mode"] = item["mode"]
        if item["owner"] is not None:
            after["owner"] = item["owner"]
        if item["group"] is not None:
            after["group"] = item["group"]
    return AttributeDiff(
        before=before,
        after=after,
        before_header=f"{path} (file attributes)",
        after_header=f"{path} (file attributes)",
    )


def regular_file_exists(path: str, *, follow_symlinks: bool = False) -> bool:
    """Check file type without reading contents; only absence returns false."""
    if not follow_symlinks and os.path.islink(path):
        raise OSError(errno.ELOOP, "is a symbolic link")
    try:
        mode = os.stat(path).st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode):
        raise OSError(errno.EINVAL, "not a regular file")
    return True


def read_file(path: str) -> bytes | None:
    """Read an existing file; only absence is treated as new content."""
    if not regular_file_exists(path):
        return None
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


def _validate(module: AnsibleModule, command: str, temporary: str) -> None:
    """Run the validator directly with exactly one candidate-path placeholder."""
    try:
        arguments = shlex.split(command)
    except ValueError as error:
        raise OSError(errno.EINVAL, "invalid validate command quoting") from error
    if sum(argument.count("%s") for argument in arguments) != 1:
        raise OSError(errno.EINVAL, "validate must contain exactly one %s")
    arguments = [argument.replace("%s", temporary) for argument in arguments]
    result, _stdout, stderr = cast(
        Callable[..., tuple[int, str, str]], module.run_command
    )(arguments, handle_exceptions=False, expand_user_and_vars=False)
    if result:
        raise OSError(
            errno.EINVAL, f"validation failed (rc={result}): {stderr.strip()}"
        )


def _prepare_candidate(
    module: AnsibleModule, item: FileOptions, temporary: str, acl: AccessACL | None
) -> int | None:
    """Set candidate attributes even during check mode; never touch the destination."""
    path = item["path"]
    exists = os.path.exists(path)
    creation_mode = (0o600 if acl is not None else item["mode"]) if not exists else None
    validate = bool(item.get("validate", ""))
    if validate and exists:
        original = os.stat(path)
        os.chown(temporary, original.st_uid, original.st_gid)
        shutil.copystat(path, temporary)
    check_mode = module.check_mode
    module.check_mode = False
    try:
        if creation_mode is not None:
            current_umask = os.umask(0o777)
            os.umask(current_umask)
            os.chmod(temporary, 0o666 & ~current_umask)
            cast(Callable[..., bool], module.set_mode_if_different)(
                temporary, creation_mode, False
            )
        if validate:
            _attributes(module, item, temporary, item["mode"], None)
            if acl is not None:
                acl.apply(module, temporary)
        return (
            stat.S_IMODE(os.stat(temporary).st_mode)
            if creation_mode is not None
            else None
        )
    finally:
        module.check_mode = check_mode


def _write(
    module: AnsibleModule, item: FileOptions, data: bytes, acl: AccessACL | None
) -> tuple[int | None, str]:
    """Validate privately, back up only accepted replacements, then publish."""
    path = item["path"]
    backup_file = ""
    # The private directory prevents access before permissions are applied and
    # bounds access even when the requested final mode grants additional readers.
    with tempfile.TemporaryDirectory(dir=os.path.dirname(path)) as directory:
        temporary = os.path.join(directory, "content")
        with open(temporary, "wb") as handle:
            resolved_mode = _prepare_candidate(module, item, temporary, acl)
            handle.write(data)
        if item.get("validate"):
            _validate(module, item["validate"], temporary)
        if not module.check_mode:
            if item["backup"] and os.path.exists(path):
                try:
                    backup_file = cast(Callable[[str], str], module.backup_local)(path)
                except Exception as error:
                    # backup_local wraps copy errors in a plain Exception.
                    raise OSError(errno.EIO, "could not create backup") from error
            # atomic_move chmods a new destination after rename. Keep it private
            # until the requested attributes are applied to the published file.
            previous_umask = os.umask(0o777) if resolved_mode is not None else None
            try:
                try:
                    cast(Callable[..., None], module.atomic_move)(temporary, path)
                except OSError:
                    raise
                except Exception as error:
                    # atomic_move uses plain exceptions for fallback failures.
                    raise OSError(errno.EIO, "atomic replacement failed") from error
            finally:
                if previous_umask is not None:
                    os.umask(previous_umask)
    return resolved_mode, backup_file


def _attributes(
    module: AnsibleModule,
    item: FileOptions,
    path: str,
    mode: object,
    diff: AttributeDiff | None,
) -> bool:
    """Apply explicit attributes and let Ansible populate their diff."""
    attributes = {
        key: value
        for key, value in {
            "mode": mode,
            "owner": item["owner"],
            "group": item["group"],
        }.items()
        if value is not None
    }
    if not attributes:
        return False
    file_args = cast(
        Callable[..., dict[str, object]], module.load_file_common_arguments
    )({"path": path, **attributes})
    return cast(Callable[..., bool], module.set_fs_attributes_if_different)(
        file_args, False, diff=diff
    )


def converge_file(
    module: AnsibleModule,
    item: FileOptions,
    path: str,
    before: bytes | None,
    data: bytes,
) -> FileResult:
    """Converge one file and collect only its explicitly enabled diffs."""
    changed = before != data
    diffs: list[FileDiff] = []
    # _diff is Ansible's documented module interface for task-level diff mode.
    attributes_diff = (
        _attribute_diff(path, item, before is not None)
        if getattr(module, "_diff", False) and item["diff"]
        else None
    )
    if attributes_diff is not None and changed:
        diffs.append(_content_diff(path, before, data))
    mode = item["mode"]
    backup_file = ""
    if before is None:
        os.stat(os.path.dirname(path))
    entries = item.get("acl")
    acl = (
        prepare_access_acl(module, path, entries, before is not None)
        if entries is not None
        else None
    )
    if changed and (not module.check_mode or item.get("validate")):
        resolved_mode, backup_file = _write(module, item, data, acl)
        if resolved_mode is not None:
            mode = resolved_mode
    changed |= _attributes(
        module, item, path, mode, attributes_diff if before is not None else None
    )
    if acl is not None and acl.changed:
        if attributes_diff is not None:
            attributes_diff["before"]["acl"] = acl.before.strip().splitlines()
            attributes_diff["after"]["acl"] = acl.text.splitlines()
        if not module.check_mode:
            acl.apply(module, path)
        changed = True
    if (
        attributes_diff is not None
        and attributes_diff["before"] != attributes_diff["after"]
    ):
        diffs.append(
            FileDiff(
                before=attributes_diff["before"],
                after=attributes_diff["after"],
                before_header=attributes_diff["before_header"],
                after_header=attributes_diff["after_header"],
            )
        )
    return FileResult(changed, diffs, backup_file)
