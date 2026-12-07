# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# GNU General Public License v3.0+ (see LICENSE)

"""Write multiple base64-encoded files with optional filesystem attributes."""

from __future__ import annotations

DOCUMENTATION = r"""
module: write_files
short_description: Write multiple base64-encoded files in one call
version_added: 1.2.0
description:
  - Compare decoded bytes and atomically replace only files with different contents.
  - Temporary files are created in the destination directory, which must exist.
  - New files use the default SELinux context and, when both mode and ACL are omitted,
    the current umask.
  - Explicit modes are applied before writing new content, without a permissive creation window.
  - Existing files retain attributes through Ansible's atomic file replacement.
  - Only explicitly supplied mode, ACL, owner and group values are enforced.
  - ACLs are managed on the target host with getfacl and setfacl.
  - Content replacement is atomic; filesystem attributes and ACLs are applied separately.
  - Unchanged content without explicit attributes leaves the file and its ACL intact.
  - Destination symbolic links are rejected; links in parent directories are allowed.
  - Relative paths are made absolute.
  - Files are processed in order; earlier changes are not rolled back on failure.
  - File contents are returned only in explicitly enabled diffs, never in errors.
  - Only regular destination files are supported.
options:
  files:
    description: Files to write on the managed host.
    type: list
    elements: dict
    required: true
    suboptions:
      path:
        description: Destination file path.
        type: path
        required: true
      content:
        description: Base64-encoded bytes. This value is masked in module diagnostics.
        type: str
        required: true
      diff:
        description:
          - Include content and enforced attribute changes when the task runs in diff mode.
          - Disabled by default. Never enable this for confidential files; both old
            and new contents can be exposed in output and registered results.
          - Invalid UTF-8 content is reported as a binary change without displaying bytes.
        type: bool
        default: false
        version_added: 1.4.0
      mode:
        description:
          - Optional permissions, as a quoted octal value such as C('0640') or
            a symbolic mode such as C(u=rw,g=r,o=).
          - Omitted permissions are not enforced.
          - Uses standard chmod semantics; with an extended POSIX ACL, group bits
            control the ACL mask. Mutually exclusive with O(files[].acl).
        type: raw
      acl:
        description:
          - Complete POSIX access ACL as a list of setfacl entries, for example
            C(user::rw-), C(user:service:r--), C(group::---), C(mask::r--), C(other::---).
          - Replaces the access ACL and removes entries not specified here.
          - An explicit mask is retained. When omitted, setfacl calculates the mask.
          - Default ACLs are not supported because this module manages files.
          - Requires getfacl and setfacl on the managed host and filesystem ACL support.
          - New files start with mode C(0600) before the requested ACL is applied.
          - Mutually exclusive with O(files[].mode). Omitted ACLs are not enforced.
        type: list
        elements: str
        version_added: 1.3.0
      owner:
        description: Optional owner name or numeric user ID.
        type: str
      group:
        description: Optional group name or numeric group ID.
        type: str
attributes:
  check_mode:
    description: Predict content and attribute changes without writing files.
    support: full
  diff_mode:
    description: Only files with O(files[].diff=true) produce diffs; other files remain protected.
    support: partial
author:
  - Jonas Mauer (@jomrr)
"""

EXAMPLES = r"""
- name: Write public configuration with optional diff output
  jomrr.general.write_files:
    files:
      - path: /etc/example/app.conf
        content: "{{ public_configuration | b64encode }}"
        mode: '0644'
        diff: true

- name: Write certificates in one call
  jomrr.general.write_files:
    files:
      - path: /etc/pki/host.pem
        content: "{{ certificates.content['/var/lib/ca/host.pem'] }}"
        mode: '0644'
        owner: root
        group: root
      - path: /srv/share/host.der
        content: "{{ certificates.content['/var/lib/ca/host.der'] }}"
        acl:
          - user::rw-
          - user:service:r--
          - group::---
          - mask::r--
          - other::---
"""

RETURN = r"""
paths:
  description: Absolute requested paths whose contents or attributes changed.
  type: list
  elements: str
  returned: success
  sample:
    - /etc/pki/host.pem
"""

# Ansible requires DOCUMENTATION, EXAMPLES and RETURN before normal imports.
# pylint: disable=wrong-import-position
import base64
import binascii
import errno
import os
import stat
import tempfile
from collections.abc import Callable
from typing import TypedDict, cast

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.jomrr.general.plugins.module_utils._file_acl import (
    prepare_access_acl,
)

# pylint: enable=wrong-import-position


class FileItem(TypedDict):
    """Ansible-validated input; absent optional attributes are normalized to None."""

    path: str
    content: str
    diff: bool
    mode: object
    acl: list[str] | None
    owner: str | None
    group: str | None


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


def _attribute_diff(path: str, item: FileItem, exists: bool) -> AttributeDiff:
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


def _current(path: str) -> bytes | None:
    """Read an existing file; only absence is treated as new content."""
    if os.path.islink(path):
        raise OSError(errno.ELOOP, "is a symbolic link")
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise OSError(errno.EINVAL, "not a regular file")
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


def _write(
    module: AnsibleModule, path: str, data: bytes, creation_mode: object
) -> int | None:
    """Publish content safely and return the resolved mode for explicit creation."""
    resolved_mode = None
    # Resolve permissions inside a private directory so nobody can open the
    # empty temporary file before its requested restrictions are applied.
    with tempfile.TemporaryDirectory(dir=os.path.dirname(path)) as directory:
        temporary = os.path.join(directory, "content")
        with open(temporary, "wb") as handle:
            if creation_mode is not None:
                current_umask = os.umask(0o777)
                os.umask(current_umask)
                os.chmod(temporary, 0o666 & ~current_umask)
                cast(Callable[..., bool], module.set_mode_if_different)(
                    temporary, creation_mode, False
                )
                resolved_mode = stat.S_IMODE(os.stat(temporary).st_mode)
            handle.write(data)
        # atomic_move applies umask permissions after publishing a new file.
        # Keep that step restrictive until the requested attributes are applied.
        previous_umask = os.umask(0o777) if resolved_mode is not None else None
        try:
            cast(Callable[..., None], module.atomic_move)(temporary, path)
        finally:
            if previous_umask is not None:
                os.umask(previous_umask)
    return resolved_mode


def _attributes(
    module: AnsibleModule,
    item: FileItem,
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


def _converge(
    module: AnsibleModule, item: FileItem, path: str, data: bytes
) -> tuple[bool, list[FileDiff]]:
    """Converge one file and collect only its explicitly enabled diffs."""
    before = _current(path)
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
    if before is None:
        os.stat(os.path.dirname(path))
    acl = (
        prepare_access_acl(module, path, item["acl"], before is not None)
        if item["acl"] is not None
        else None
    )
    if changed and not module.check_mode:
        creation_mode = (0o600 if acl is not None else mode) if before is None else None
        resolved_mode = _write(module, path, data, creation_mode)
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
    return changed, diffs


def main() -> None:
    """Apply a batch using Ansible's argument validation and secret redaction."""
    module = cast(Callable[..., AnsibleModule], AnsibleModule)(
        argument_spec={
            "files": {
                "type": "list",
                "elements": "dict",
                "required": True,
                "mutually_exclusive": [["mode", "acl"]],
                "options": {
                    "path": {"type": "path", "required": True},
                    "content": {"type": "str", "required": True, "no_log": True},
                    "diff": {"type": "bool", "default": False},
                    "mode": {"type": "raw"},
                    "acl": {"type": "list", "elements": "str"},
                    "owner": {"type": "str"},
                    "group": {"type": "str"},
                },
            },
        },
        supports_check_mode=True,
    )
    changed: list[str] = []
    diffs: list[FileDiff] = []
    for item in cast(list[FileItem], module.params["files"]):
        path = os.path.abspath(item["path"])
        try:
            data = base64.b64decode(item["content"], validate=True)
        except (binascii.Error, ValueError):
            module.fail_json(
                msg=f"{path}: invalid base64 content",
                paths=changed,
                changed=bool(changed),
            )
        try:
            file_changed, file_diffs = _converge(module, item, path, data)
            if file_changed:
                changed.append(path)
            diffs.extend(file_diffs)
        except OSError as error:
            module.fail_json(
                msg=f"{path}: {error.strerror}", paths=changed, changed=bool(changed)
            )
    module.exit_json(
        changed=bool(changed), paths=changed, **({"diff": diffs} if diffs else {})
    )


if __name__ == "__main__":
    main()
