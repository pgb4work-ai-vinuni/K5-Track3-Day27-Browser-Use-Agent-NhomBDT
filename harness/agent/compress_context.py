"""Nén prompt theo cấu trúc do runtime dựng cho từng bước."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext


_MAX_PROMPT_CHARS = 60_000
_RECENT_ACTIONS = 5
_REF_COLUMNS = ("ref", "role", "name", "region")
_JSON_BLOCK = re.compile(r"^<(delegation|progress_log|verified_facts|route_and_tools)>\n(.*?)\n</\1>$", re.MULTILINE | re.DOTALL)


def _compact_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _compact_block(match: re.Match[str]) -> str:
    tag, body = match.groups()
    data = json.loads(body)
    if tag == "progress_log":
        actions = data.get("tried_actions_log")
        if isinstance(actions, list):
            data["tried_actions_log"] = [_compact_action(action) for action in actions[-_RECENT_ACTIONS:]]
            if len(actions) > _RECENT_ACTIONS:
                data["older_actions_omitted"] = len(actions) - _RECENT_ACTIONS
    return f"<{tag}>\n{_compact_json(data)}\n</{tag}>"


def _compact_action(action: dict[str, Any]) -> dict[str, Any]:
    row = {key: action[key] for key in ("step", "action_type", "fingerprint", "ok") if key in action}
    if not action.get("ok"):
        row.update({key: action[key] for key in ("gate_verdict", "error_code", "detail") if action.get(key)})
    return row


def _compact_refs(refs: list[dict[str, Any]]) -> str:
    rows = []
    for ref in refs:
        row = [ref[column] for column in _REF_COLUMNS]
        attrs = {key: value for key, value in ref.items() if key not in _REF_COLUMNS}
        if attrs:
            row.append(attrs)
        rows.append(_compact_json(row))
    columns = _compact_json([*_REF_COLUMNS, "attrs (nếu có)"])
    return f'{{"columns":{columns},"rows":[\n' + ",\n".join(rows) + "\n]}"


def _discard_current_closeup_copy(room_context: str, snapshot: Snapshot) -> str:
    visible_text = snapshot.get("text", "").strip()
    if visible_text:
        for ref in snapshot.get("refs", []):
            if ref.get("role") == "button" and ref.get("name", "").startswith("Cất lại: "):
                name = ref["name"].removeprefix("Cất lại: ")
                duplicate = f"\n- [{name}]: {visible_text[:520]}\n"
                room_context = room_context.replace(duplicate, f"\n- [{name}]: xem visible_text.\n", 1)
    return room_context


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Rút gọn lịch sử và khoảng trắng JSON, giữ thông tin dùng để chọn hành động."""
    try:
        before_refs, refs_marker, after_refs = default_prompt.rpartition("\ninteractive_refs:\n")
        refs_text, snapshot_end, tail = after_refs.partition("\n</current_snapshot>")
        prefix, room_marker, room_and_snapshot = before_refs.partition("\n<room_context>\n")
        if not (refs_marker and snapshot_end and room_marker and prefix.startswith("<delegation>\n")):
            return default_prompt

        refs = json.loads(refs_text)
        if not isinstance(refs, list) or not all(isinstance(ref, dict) and ref.get("ref") for ref in refs):
            return default_prompt
        refs_json = _compact_refs(refs)

        prefix = _JSON_BLOCK.sub(_compact_block, prefix)
        room, room_end, snapshot_content = room_and_snapshot.partition("\n</room_context>\n\n<current_snapshot>\n")
        if not room_end:
            return default_prompt
        content = prefix + room_marker + _discard_current_closeup_copy(room, snapshot) + room_end + snapshot_content
        suffix = refs_marker + refs_json + snapshot_end + tail
        prompt = content + suffix
        if len(prompt) > _MAX_PROMPT_CHARS:
            # Giảm phần văn bản DOM theo ngân sách, giữ nguyên alerts, statuses và danh sách ref.
            visible = snapshot.get("text", "")
            visible_block = f"\nvisible_text:\n{visible}\n"
            if not visible or not content.endswith(visible_block):
                return default_prompt
            content = content[:-len(visible_block)] + "\nvisible_text:\n"
            notice = "\n[… văn bản DOM được rút gọn …]\n"
            remaining = _MAX_PROMPT_CHARS - len(content) - len(notice) - len(suffix)
            if remaining <= 0:
                return default_prompt
            head = visible[:remaining // 2].rsplit("\n", 1)[0]
            end = visible[-(remaining - remaining // 2):].split("\n", 1)[-1]
            prompt = content + head + notice + end + suffix

        return prompt if len(prompt) < len(default_prompt) else default_prompt
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return default_prompt
