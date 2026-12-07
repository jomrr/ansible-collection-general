# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# GNU General Public License v3.0+ (see LICENSE)

"""Read several files in a single module invocation."""

from __future__ import annotations

DOCUMENTATION = r"""
module: slurp_files
short_description: Read multiple files as base64 in one call
version_added: 1.2.0
description:
  - Read files on the managed host and return their contents keyed by absolute path.
  - Relative paths are resolved against the module's working directory.
  - Symbolic links are followed. File contents are held in memory.
  - Use task-level C(no_log=true) when reading confidential files.
  - Only regular files are supported; symbolic links to regular files remain allowed.
options:
  paths:
    description: Files to read on the managed host.
    type: list
    elements: path
    required: true
  skip_missing:
    description:
      - Skip missing files and report their absolute paths separately in RV(missing).
      - Defaults to V(false), which fails on the first missing file without returning partial contents.
      - Permission errors and non-regular files always fail, including with this option enabled.
    type: bool
    default: false
    version_added: 1.5.0
attributes:
  check_mode:
    description: Read the same files without modifying them.
    support: full
  diff_mode:
    description: File contents are returned as data, never as a diff.
    support: none
author:
  - Jonas Mauer (@jomrr)
"""

EXAMPLES = r"""
- name: Read certificates from the CA host in one call
  jomrr.general.slurp_files:
    paths:
      - /var/lib/ca/host.pem
      - /var/lib/ca/host.der
  delegate_to: ca.example.org
  register: certificates
  no_log: true
"""

RETURN = r"""
content:
  description: Base64-encoded file contents keyed by absolute path.
  type: dict
  returned: success
  sample:
    /tmp/example.txt: aGVsbG8K
missing:
  description: Absolute paths skipped because they do not exist, in input order.
  type: list
  elements: str
  returned: success when skip_missing=true
  sample: [/tmp/absent.txt]
"""

# Ansible requires DOCUMENTATION, EXAMPLES and RETURN before normal imports.
# pylint: disable=wrong-import-position
import base64
import errno
import os
from collections.abc import Callable
from typing import cast

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.jomrr.general.plugins.module_utils._batch_files import (
    regular_file_exists,
)

# pylint: enable=wrong-import-position


def main() -> None:
    """Read all requested files or fail without returning partial contents."""
    module = cast(Callable[..., AnsibleModule], AnsibleModule)(
        argument_spec={
            "paths": {"type": "list", "elements": "path", "required": True},
            "skip_missing": {"type": "bool", "default": False},
        },
        supports_check_mode=True,
    )
    content = {}
    missing: list[str] = []
    for requested in cast(list[str], module.params["paths"]):
        path = os.path.abspath(requested)
        try:
            if not regular_file_exists(path, follow_symlinks=True):
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT))
            with open(path, "rb") as handle:
                content[path] = base64.b64encode(handle.read()).decode("ascii")
        except OSError as error:
            if module.params["skip_missing"] and error.errno == errno.ENOENT:
                missing.append(path)
                continue
            module.fail_json(msg=f"{path}: {error.strerror}")
    module.exit_json(
        changed=False,
        content=content,
        **({"missing": missing} if module.params["skip_missing"] else {}),
    )


if __name__ == "__main__":
    main()
