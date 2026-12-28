"""Strict YAML-subset parser used ONLY by offline tests when PyYAML is unavailable.

Supports mappings, lists, inline empty collections (`{}`, `[]`), comments,
double/single-quoted strings, booleans, ints, floats, and null.
Production Home Assistant always uses `yaml.safe_load` (PyYAML).
"""

from __future__ import annotations

from typing import Any


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif (
            ch == "#" and not in_single and not in_double and (idx == 0 or line[idx - 1].isspace())
        ):
            return line[:idx].rstrip()
    return line.rstrip()


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if val == "{}":
        return {}
    if val == "[]":
        return []
    if val in ("null", "Null", "NULL", "~", ""):
        return None
    if val in ("true", "True", "TRUE"):
        return True
    if val in ("false", "False", "FALSE"):
        return False
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        inner = val[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1].replace("''", "'")
    import contextlib

    with contextlib.suppress(ValueError):
        if val.startswith(("0x", "-0x")):
            return int(val, 16)
        return int(val)
    try:
        return float(val)
    except ValueError:
        return val


def _split_key_value(content: str) -> tuple[str, str]:
    in_single = False
    in_double = False
    for idx, ch in enumerate(content):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif (
            ch == ":"
            and not in_single
            and not in_double
            and (idx + 1 == len(content) or content[idx + 1].isspace())
        ):
            key_raw = content[:idx].strip()
            key = str(_parse_scalar(key_raw))
            rest = content[idx + 1 :].strip()
            return key, rest
    raise ValueError(f"Expected 'key: value' mapping entry, got: {content!r}")


def load_yaml_subset(text: str) -> Any:
    """Parse a clean YAML subset document into Python dicts/lists/scalars."""
    tokens: list[tuple[int, str]] = []
    for raw_line in text.splitlines():
        if "\t" in raw_line[: len(raw_line) - len(raw_line.lstrip())]:
            raise ValueError(f"Tabs are not allowed in YAML indentation: {raw_line!r}")
        cleaned = _strip_comment(raw_line)
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        tokens.append((indent, cleaned.lstrip(" ")))

    if not tokens:
        return {}

    def _consume_block_scalar(index: int, parent_indent: int) -> tuple[str, int]:
        lines: list[str] = []
        while index < len(tokens) and tokens[index][0] > parent_indent:
            lines.append(tokens[index][1])
            index += 1
        return "\n".join(lines), index

    def _parse_block(index: int, min_indent: int) -> tuple[Any, int]:
        indent, content = tokens[index]
        if content.startswith("- ") or content == "-":
            result_list: list[Any] = []
            while index < len(tokens):
                cur_indent, cur_content = tokens[index]
                if cur_indent < min_indent or cur_indent != indent:
                    break
                if not (cur_content.startswith("- ") or cur_content == "-"):
                    break
                item_str = cur_content[1:].strip() if cur_content.startswith("- ") else ""
                index += 1
                if not item_str:
                    val, index = _parse_block(index, cur_indent + 1)
                    result_list.append(val)
                elif ":" in item_str and not (
                    (item_str.startswith('"') and item_str.endswith('"'))
                    or (item_str.startswith("'") and item_str.endswith("'"))
                ):
                    k, v_str = _split_key_value(item_str)
                    item_dict: dict[str, Any] = {}
                    if v_str == "":
                        if index < len(tokens) and tokens[index][0] > cur_indent:
                            item_dict[k], index = _parse_block(index, cur_indent + 1)
                        else:
                            item_dict[k] = None
                    else:
                        item_dict[k] = _parse_scalar(v_str)
                    # Continue reading sibling keys inside the list item dict
                    if index < len(tokens) and tokens[index][0] > cur_indent:
                        sub_indent = tokens[index][0]
                        while index < len(tokens) and tokens[index][0] == sub_indent:
                            sub_content = tokens[index][1]
                            if sub_content.startswith("- "):
                                break
                            sk, sv_str = _split_key_value(sub_content)
                            index += 1
                            if sv_str == "":
                                if index < len(tokens) and tokens[index][0] > sub_indent:
                                    item_dict[sk], index = _parse_block(index, sub_indent + 1)
                                else:
                                    item_dict[sk] = None
                            elif sv_str in ("|", "|-", "|+", ">", ">-", ">+"):
                                item_dict[sk], index = _consume_block_scalar(index, sub_indent)
                            else:
                                item_dict[sk] = _parse_scalar(sv_str)
                    result_list.append(item_dict)
                else:
                    result_list.append(_parse_scalar(item_str))
            return result_list, index

        result_dict: dict[str, Any] = {}
        while index < len(tokens):
            cur_indent, cur_content = tokens[index]
            if cur_indent < min_indent or cur_indent != indent:
                break
            if cur_content.startswith("- "):
                break
            k, v_str = _split_key_value(cur_content)
            index += 1
            if v_str == "":
                if index < len(tokens) and tokens[index][0] > cur_indent:
                    result_dict[k], index = _parse_block(index, cur_indent + 1)
                else:
                    result_dict[k] = None
            elif v_str in ("|", "|-", "|+", ">", ">-", ">+"):
                result_dict[k], index = _consume_block_scalar(index, cur_indent)
            else:
                result_dict[k] = _parse_scalar(v_str)
        return result_dict, index

    data, next_index = _parse_block(0, tokens[0][0])
    if next_index != len(tokens):
        raise ValueError(f"Unparsed trailing YAML line: {tokens[next_index]!r}")
    return data
