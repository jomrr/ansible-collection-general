# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# GNU General Public License v3.0+ (see LICENSE)

"""Manage INI options across files in one module invocation."""

from __future__ import annotations

DOCUMENTATION = r"""
module: ini_files
short_description: Set multiple INI options in multiple files in one call
version_added: 1.5.0
extends_documentation_fragment: jomrr.general.batch_file.ini
description:
  - Read each file once, edit the requested options in memory and atomically replace it at most once.
  - Match the single-value, exclusive behavior of M(community.general.ini_file), including
    reuse of commented option lines, duplicate option removal and insertion before trailing comments.
  - Only the first matching section is edited. Unspecified options and sections are retained.
  - Files use UTF-8. Missing final newlines are added when options are processed.
  - New files use the current umask unless O(files[].mode) is specified.
  - Explicit modes protect new contents from the start. Omitted attributes are not enforced.
  - Destination directories must exist. Final-component symlinks and non-regular files are rejected;
    symlinks in parent directories are allowed.
  - Files are processed in order. A failure stops the batch without rolling back earlier changes.
  - Use task-level C(no_log=true) when inputs contain secrets; disabling a file's diff only hides its diff.
attributes:
  check_mode:
    description: Predict changes without writing files or creating backups.
    support: full
  diff_mode:
    description: Show changes when task diff mode is enabled, except for files with O(files[].diff=false).
    support: full
author:
  - Jonas Mauer (@jomrr)
"""

EXAMPLES = r"""
- name: Set service options in one call
  jomrr.general.ini_files:
    files:
      - path: /etc/example/service.ini
        mode: '0640'
        backup: true
        options:
          - section: server
            option: port
            value: '8443'
          - section: server
            option: obsolete
            state: absent
      - path: /etc/example/client.ini
        no_extra_spaces: true
        options:
          - section: client
            option: endpoint
            value: https://example.org
"""

RETURN = r"""
paths:
  description: Absolute paths whose contents or attributes changed, including completed files on failure.
  type: list
  elements: str
  returned: always
  sample: [/etc/example/service.ini]
options:
  description: Changed option identifiers by absolute path; values are omitted. Attribute-only changes have an empty list.
  type: dict
  returned: always
  sample:
    /etc/example/service.ini:
      - section: server
        option: port
        state: present
backups:
  description: Mapping of original absolute paths to the timestamped backup files created in this batch.
  type: dict
  returned: when backups were created
  sample:
    /etc/example/service.ini: /etc/example/service.ini.1234.2026-12-07@12:00:00~
"""

# Ansible requires DOCUMENTATION, EXAMPLES and RETURN before normal imports.
# pylint: disable=wrong-import-position
import errno
import os
from typing import cast

from ansible_collections.jomrr.general.plugins.module_utils._batch_files import (
    FileDiff,
    FileOptions,
    converge_file,
    file_argument_spec,
    read_file,
)
from ansible_collections.jomrr.general.plugins.module_utils._file_batch import (
    file_batch_module,
)
from ansible_collections.jomrr.general.plugins.module_utils._ini_files import (
    ChangedOption,
    IniOption,
    edit_ini,
)

# pylint: enable=wrong-import-position


class IniFile(FileOptions):
    """Validated file options and their in-memory edits."""

    options: list[IniOption]
    create: bool
    no_extra_spaces: bool


def _desired(item: IniFile, before: bytes | None) -> tuple[bytes, list[ChangedOption]]:
    if before is None and not item["create"]:
        raise OSError(errno.ENOENT, os.strerror(errno.ENOENT))
    try:
        text = (before or b"").decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("INI file is not valid UTF-8") from error
    after, options = edit_ini(text, item["options"], item["no_extra_spaces"])
    # Preserve a BOM and the original bytes when no option requires editing.
    return (
        before if before is not None and after == text else after.encode("utf-8")
    ), options


def main() -> None:
    """Apply a sequence of files and report completed changes on errors."""
    module = file_batch_module(
        {
            **file_argument_spec(diff=True),
            "create": {"type": "bool", "default": True},
            "no_extra_spaces": {"type": "bool", "default": False},
            "options": {
                "type": "list",
                "elements": "dict",
                "required": True,
                "required_if": [["state", "present", ["value"]]],
                "options": {
                    "section": {"type": "str"},
                    "option": {"type": "str", "required": True},
                    "value": {"type": "str"},
                    "state": {
                        "type": "str",
                        "choices": ["present", "absent"],
                        "default": "present",
                    },
                },
            },
        }
    )
    paths = module.paths
    options: dict[str, list[ChangedOption]] = {}
    module.option_changes = options
    diffs: list[FileDiff] = []
    backups = module.backups
    for item in cast(list[IniFile], module.params["files"]):
        path = item["path"] = os.path.abspath(item["path"])
        try:
            before = read_file(path)
            after, changed_options = _desired(item, before)
            # All requested removals are already satisfied when the file is absent.
            if before is None and item["options"] and not changed_options:
                continue
            result = converge_file(module, item, path, before, after)
            if result.changed:
                paths.append(path)
                options[path] = changed_options if before != after else []
            diffs.extend(result.diffs)
            if result.backup_file:
                backups[path] = result.backup_file
        except (OSError, ValueError) as error:
            message = error.strerror if isinstance(error, OSError) else str(error)
            module.fail_json(
                msg=f"{path}: {message}",
                changed=bool(paths),
                paths=paths,
                options=options,
                **({"backups": backups} if backups else {}),
            )
    module.exit_json(
        changed=bool(paths),
        paths=paths,
        options=options,
        **({"diff": diffs} if diffs else {}),
        **({"backups": backups} if backups else {}),
    )


if __name__ == "__main__":
    main()
