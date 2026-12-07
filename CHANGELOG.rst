===============================
jomrr.general 1.5 Release Notes
===============================

.. contents:: Topics

v1.5.1
======

Bugfixes
--------

- ini_files - leave missing files absent when all requested options have state=absent, including in check and diff mode.

v1.5.0
======

Minor Changes
-------------

- ini_files - manage multiple INI options and files in one call with backups, check mode and per-file diffs.
- slurp_files - add skip_missing to omit absent files and report their paths separately while retaining other failures.
- write_files - add per-file force=false to create missing files without changing existing contents or attributes.
- write_files - add per-file timestamped backups and candidate validation, including validation in check mode.

New Modules
-----------

- ini_files - Set multiple INI options in multiple files in one call

v1.4.0
======

Minor Changes
-------------

- write_files - add per-file opt-in content and attribute diffs, including check mode and binary change notices.

Bugfixes
--------

- write_files - reject non-regular destination files before reading them.

v1.3.0
======

Minor Changes
-------------

- write_files - add mutually exclusive mode and acl options; acl manages the complete POSIX access ACL idempotently, including check mode.

Bugfixes
--------

- write_files - prevent temporary permission widening when creating a file with an explicit mode.

v1.2.0
======

Minor Changes
-------------

- slurp_files - read multiple files as base64 in one module invocation.
- write_files - write multiple base64-encoded files atomically with optional permissions and ownership.

New Modules
-----------

- slurp_files - Read multiple files as base64 in one call
- write_files - Write multiple base64\-encoded files in one call

v1.1.0
======

Minor Changes
-------------

- repo - resolve desired repository declarations and caller-supplied presets.
- repo_apt - manage selected APT sources with a strict, dependency-free DEB822 parser.
- repo_rpm - manage DNF, DNF5 and Zypper sections while preserving unrelated configuration.

New Plugins
-----------

Filter
~~~~~~

- repo - Resolve desired repositories and caller\-supplied presets

New Modules
-----------

- repo_apt - Manage desired APT sources while preserving unspecified settings
- repo_rpm - Manage desired DNF and Zypper repository settings

v1.0.0
======

Minor Changes
-------------

- Add the mac module and lookup plugin with shared SHA-256 address generation and the 52:54 prefix.
- Hash names directly by default; positive module counts generate indexed addresses.
- Install development dependencies directly from pyproject.toml without a uv.lock file.
- License the collection under GPL-3.0-or-later.
- Manage collection metadata, documentation, tooling and workflows through Ansible Factory.
- Return calculated MAC addresses in module check mode without reporting changes.

Bugfixes
--------

- mac - embed module and lookup documentation in Python to prevent duplicate Galaxy entries.
