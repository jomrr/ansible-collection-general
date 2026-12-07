# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# GNU General Public License v3.0+ (see LICENSE)

"""Preserve batch progress when Ansible file helpers call fail_json directly.

Ansible exposes no failure-context callback for its file helpers. This adapter
extends only the public failure method and delegates serialization, redaction
and process termination unchanged. It can be removed if those helpers accept
caller-supplied failure context.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import NoReturn, cast

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.jomrr.general.plugins.module_utils._ini_files import (
    ChangedOption,
)


class FileBatchModule(AnsibleModule):
    """An Ansible module retaining completed file operations in failure results."""

    paths: list[str]
    backups: dict[str, str]
    option_changes: dict[str, list[ChangedOption]] | None

    def fail_json(self, msg: str, **kwargs: object) -> NoReturn:
        """Add progress before Ansible handles the original failure normally."""
        # Argument validation may fail before file_batch_module initializes progress.
        paths: list[str] = getattr(self, "paths", [])
        backups: dict[str, str] = getattr(self, "backups", {})
        options: dict[str, list[ChangedOption]] | None = getattr(
            self, "option_changes", None
        )
        kwargs.setdefault("paths", paths)
        kwargs.setdefault("changed", bool(paths))
        if backups:
            kwargs.setdefault("backups", backups)
        if options is not None:
            kwargs.setdefault("options", options)
        cast(Callable[..., NoReturn], super().fail_json)(msg=msg, **kwargs)


def file_batch_module(
    options: dict[str, dict[str, object]],
    mutually_exclusive: list[list[str]] | None = None,
) -> FileBatchModule:
    """Build the shared file-list schema and initialize batch progress."""
    files: dict[str, object] = {
        "type": "list",
        "elements": "dict",
        "required": True,
        "options": options,
    }
    if mutually_exclusive is not None:
        files["mutually_exclusive"] = mutually_exclusive
    module = cast(Callable[..., FileBatchModule], FileBatchModule)(
        argument_spec={"files": files},
        supports_check_mode=True,
    )
    module.paths = []
    module.backups = {}
    module.option_changes = None
    return module
