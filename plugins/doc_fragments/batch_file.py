# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# GNU General Public License v3.0+ (see LICENSE)

"""Static batch-file schemas; Ansible does not merge nested suboptions deeply."""

from dataclasses import dataclass


@dataclass
class ModuleDocFragment:
    """Complete file-list variants for Ansible and static documentation loaders."""

    DOCUMENTATION = r"""
options:
  files:
    description: Files to write on the managed host.
    type: list
    elements: dict
    required: true
    suboptions:
      path:
        description: Destination file path. Relative paths are made absolute.
        type: path
        required: true
      owner:
        description: Optional owner name or numeric user ID. Omitted ownership is not enforced.
        type: str
      group:
        description: Optional group name or numeric group ID. Omitted ownership is not enforced.
        type: str
      content:
        description: Base64-encoded bytes. This value is masked in module diagnostics.
        type: str
        required: true
      force:
        description:
          - Replace existing contents when different. Defaults to V(true).
          - With V(false), only missing files are created. Existing regular files are
            left unchanged, including attributes, without backups, validation or diffs.
          - Destination symlinks and non-regular files are still rejected.
        type: bool
        default: true
        version_added: 1.5.0
      diff:
        description:
          - Include content and enforced attribute changes when the task runs in diff mode.
          - Disabled by default. Never enable this for confidential files; both old
            and new contents can be exposed in output and registered results.
          - Invalid UTF-8 content is reported as a binary change without displaying bytes.
        type: bool
        default: false
        version_added: 1.4.0
      backup:
        description:
          - Create an Ansible timestamped backup before replacing an existing file with different contents.
          - No backup is created for new files, unchanged contents or check mode, or when validation fails.
        type: bool
        default: false
        version_added: 1.5.0
      validate:
        description:
          - Command to check changed contents before replacement, with exactly one C(%s) placeholder for the candidate path.
          - Runs without a shell, including in check mode. Unchanged contents are not validated.
          - The candidate has the requested attributes inside a private directory; access is never broader than the target.
          - A nonzero exit status leaves this destination untouched and stops the batch.
          - Failure reports the destination, exit status and stderr. The validator must not print confidential contents
            in stderr. Stdout is discarded. Use a read-only validator because it also runs in check mode.
        type: str
        default: ''
        version_added: 1.5.0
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
"""

    INI = r"""
options:
  files:
    description: INI files and the options to manage on the target host.
    type: list
    elements: dict
    required: true
    suboptions:
      path:
        description: Destination file path. Relative paths are made absolute.
        type: path
        required: true
      owner:
        description: Optional owner name or numeric user ID. Omitted ownership is not enforced.
        type: str
      group:
        description: Optional group name or numeric group ID. Omitted ownership is not enforced.
        type: str
      options:
        description: Options applied in order. Values are single-line strings.
        type: list
        elements: dict
        required: true
        suboptions:
          section:
            description: Section name. Omit for options before the first section.
            type: str
          option:
            description: Case-sensitive option name.
            type: str
            required: true
          value:
            description: Desired value, required when O(files[].options[].state=present).
            type: str
          state:
            description: Set the option or remove all its active occurrences in the selected section.
            type: str
            choices: [present, absent]
            default: present
      no_extra_spaces:
        description: Write C(option=value) instead of C(option = value), as with M(community.general.ini_file).
        type: bool
        default: false
      create:
        description:
          - Allow missing files to be created. Removing options alone leaves a missing file absent.
          - If false, a missing file fails.
        type: bool
        default: true
      backup:
        description: Create an Ansible timestamped backup before replacing existing changed contents; never in check mode.
        type: bool
        default: false
      diff:
        description: Show content and enforced attribute changes with task diff mode. Disable for confidential files.
        type: bool
        default: true
      mode:
        description: Optional quoted octal or symbolic permissions, using standard Ansible chmod semantics.
        type: raw
"""
