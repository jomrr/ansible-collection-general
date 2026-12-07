# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# GNU General Public License v3.0+ (see LICENSE)

"""Write multiple base64-encoded files with optional filesystem attributes."""

from __future__ import annotations

DOCUMENTATION = r"""
module: write_files
short_description: Write multiple base64-encoded files in one call
version_added: 1.2.0
extends_documentation_fragment: jomrr.general.batch_file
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
  - File contents are returned only in explicitly enabled diffs. Validators must not print confidential contents in stderr.
  - Only regular destination files are supported.
  - With O(files[].force=false), existing files are skipped without reading contents or applying attributes.
attributes:
  check_mode:
    description: Predict changes without replacing targets or creating backups. Validation writes a private temporary candidate.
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
        backup: true
        validate: /usr/local/bin/check-config %s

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
backups:
  description: Mapping of original absolute paths to timestamped backup files created in this batch.
  type: dict
  returned: when backups were created
  sample:
    /etc/pki/host.pem: /etc/pki/host.pem.1234.2026-12-07@12:00:00~
"""

# Ansible requires DOCUMENTATION, EXAMPLES and RETURN before normal imports.
# pylint: disable=wrong-import-position
import base64
import binascii
import os
from typing import cast

from ansible_collections.jomrr.general.plugins.module_utils._batch_files import (
    FileDiff,
    FileOptions,
    converge_file,
    file_argument_spec,
    read_file,
    regular_file_exists,
)
from ansible_collections.jomrr.general.plugins.module_utils._file_batch import (
    file_batch_module,
)

# pylint: enable=wrong-import-position


class FileItem(FileOptions):
    """Validated base64 input and its per-file settings."""

    content: str
    force: bool


def main() -> None:
    """Apply a batch using Ansible's argument validation and secret redaction."""
    module = file_batch_module(
        {
            **file_argument_spec(diff=False),
            "content": {"type": "str", "required": True, "no_log": True},
            "acl": {"type": "list", "elements": "str"},
            "validate": {"type": "str", "default": ""},
            "force": {"type": "bool", "default": True},
        },
        mutually_exclusive=[["mode", "acl"]],
    )
    changed = module.paths
    diffs: list[FileDiff] = []
    backups = module.backups
    for item in cast(list[FileItem], module.params["files"]):
        path = item["path"] = os.path.abspath(item["path"])
        try:
            if not item["force"] and regular_file_exists(path):
                continue
            try:
                data = base64.b64decode(item["content"], validate=True)
            except (binascii.Error, ValueError):
                module.fail_json(
                    msg=f"{path}: invalid base64 content",
                    paths=changed,
                    changed=bool(changed),
                )
            result = converge_file(module, item, path, read_file(path), data)
            if result.changed:
                changed.append(path)
            diffs.extend(result.diffs)
            if result.backup_file:
                backups[path] = result.backup_file
        except OSError as error:
            module.fail_json(
                msg=f"{path}: {error.strerror}",
                paths=changed,
                changed=bool(changed),
                **({"backups": backups} if backups else {}),
            )
    module.exit_json(
        changed=bool(changed),
        paths=changed,
        **({"diff": diffs} if diffs else {}),
        **({"backups": backups} if backups else {}),
    )


if __name__ == "__main__":
    main()
