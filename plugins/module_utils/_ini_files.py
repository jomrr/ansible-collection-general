# Copyright: (c) 2026, Jonas Mauer <jomrr@online.de>
# Portions adapted from community.general.ini_file:
# Copyright (c) 2012, Jan-Piet Mens; 2015, Ales Nosek; 2017, 2023, Ansible Project
# GNU General Public License v3.0+ (see LICENSE)

"""Lossless option editing for the single-value, exclusive ini_file contract."""

from __future__ import annotations

import re
from typing import TypedDict


class IniOption(TypedDict):
    """One validated desired option; values are required only for present entries."""

    section: str | None
    option: str
    value: str | None
    state: str


class ChangedOption(TypedDict):
    """Identify a changed option without including its value."""

    section: str | None
    option: str
    state: str


def _bounds(lines: list[str], section: str | None) -> tuple[int, int] | None:
    if not section:
        return 0, next(
            (i for i, line in enumerate(lines) if line.startswith("[")), len(lines)
        )
    pattern = re.compile(r"^\[\s*" + re.escape(section.strip()) + r"\s*]")
    for start, line in enumerate(lines):
        if pattern.match(line):
            end = next(
                (i for i in range(start + 1, len(lines)) if lines[i].startswith("[")),
                len(lines),
            )
            return start, end
    return None


def _edit_lines(lines: list[str], item: IniOption, compact: bool) -> list[str]:
    pattern = re.compile(
        r"[ \t]*(?P<comment>[#;]?)[ \t]*"
        + re.escape(item["option"])
        + r"[ \t]*(?P<sep>=|$)[ \t]*(?P<value>.*)"
    )
    matches = {
        i: match for i, line in enumerate(lines) if (match := pattern.match(line))
    }
    if item["state"] == "absent":
        return [
            line
            for i, line in enumerate(lines)
            if i not in matches or matches[i]["comment"]
        ]
    # ini_file prefers an existing matching value before reusing a different one.
    selected = next(
        (i for i, match in matches.items() if match["value"] == item["value"]), None
    )
    usable = {
        i for i, match in matches.items() if not (match["comment"] and not match["sep"])
    }
    if selected is None:
        selected = next((i for i in matches if i in usable), None)
    newline = item["option"] + ("=" if compact else " = ") + str(item["value"]) + "\n"
    result = [
        newline if i == selected else line
        for i, line in enumerate(lines)
        if i == selected or i not in usable
    ]
    if selected is None:
        insertion = next(
            (
                i + 1
                for i in range(len(result) - 1, -1, -1)
                if not re.match(r"^[ \t]*([#;].*)?$", result[i])
            ),
            0,
        )
        result.insert(insertion, newline)
    return result


def edit_option(text: str, item: IniOption, compact: bool) -> str:
    """Edit the first matching section using ini_file's default exclusive semantics."""
    for value in (item["section"], item["option"], item["value"]):
        if value is not None and any(char in value for char in ("\n", "\r", "\0")):
            raise ValueError("INI sections, options and values must be single lines")
    if (
        not item["option"].strip()
        or "=" in item["option"]
        or item["option"].lstrip().startswith(("[", "#", ";"))
    ):
        raise ValueError("invalid INI option name")
    if item["section"] and "]" in item["section"]:
        raise ValueError("invalid INI section name")
    if not text and item["state"] == "absent":
        return text
    lines = text.splitlines(keepends=True) or ["\n"]
    if not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    bounds = _bounds(lines, item["section"])
    if bounds is None:
        if item["state"] == "present":
            lines += _edit_lines([f"[{item['section']}]\n"], item, compact)
    else:
        start, end = bounds
        lines[start:end] = _edit_lines(lines[start:end], item, compact)
    return "".join(lines)


def edit_ini(
    text: str, options: list[IniOption], compact: bool
) -> tuple[str, list[ChangedOption]]:
    """Apply options in order in memory and return value-free change identifiers."""
    changed: list[ChangedOption] = []
    for item in options:
        after = edit_option(text, item, compact)
        if after != text:
            changed.append(
                ChangedOption(
                    section=item["section"], option=item["option"], state=item["state"]
                )
            )
        text = after
    return text, changed
