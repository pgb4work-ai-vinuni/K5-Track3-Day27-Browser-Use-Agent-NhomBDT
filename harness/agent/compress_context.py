"""Nén prompt theo cấu trúc do runtime dựng cho từng bước."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.agent.aria_values import current_values, value_of
from harness.runtime.types import Snapshot, StepContext


_MAX_PROMPT_CHARS = 60_000
_RECENT_ACTIONS = 5
_REF_COLUMNS = ("ref", "role", "name", "region")
_FORM_ROLES = ("textbox", "searchbox", "spinbutton", "combobox", "listbox", "checkbox", "radio", "switch")
_UNVERIFIED_BLOCK = re.compile(r"<unverified_hypotheses>\n((?:[^\n\[{]*\n)?)([\[{].*?)\n</unverified_hypotheses>", re.DOTALL)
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
    elif tag == "verified_facts":
        data = _compact_facts(data)
    return f"<{tag}>\n{_compact_json(data)}\n</{tag}>"


def _compact_facts(data: Any) -> Any:
    """Bỏ phần `evidence` (chỉ phục vụ hạ tầng / cổng an ninh) — model chỉ cần giá trị và trạng thái."""
    if isinstance(data, dict):
        return {
            str(k): {f: v[f] for f in ("value", "status", "durability") if f in v} if isinstance(v, dict) else v
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [
            {f: v[f] for f in ("key", "value", "status", "durability") if f in v} if isinstance(v, dict) else v
            for v in data
        ]
    return data


def _compact_unverified(prefix: str) -> str:
    """Thu gọn JSON trong khối <unverified_hypotheses> (giữ dòng tiêu đề cảnh báo của hạ tầng)."""
    match = _UNVERIFIED_BLOCK.search(prefix)
    if not match:
        return prefix
    try:
        data = json.loads(match.group(2))
    except ValueError:
        return prefix
    body = match.group(1) + _compact_json(_compact_facts(data))
    return prefix[:match.start()] + "<unverified_hypotheses>\n" + body + "\n</unverified_hypotheses>" + prefix[match.end():]


def _dedupe_visible_text(visible: str, refs: list[dict[str, Any]]) -> str:
    """Bỏ dòng chữ trùng hệt tên phần tử đã có trong interactive_refs và dòng lặp lại; giữ nguyên thứ tự."""
    names = {_squash(ref.get("name")) for ref in refs if ref.get("name")}
    seen: set[str] = set()
    kept = []
    for line in visible.split("\n"):
        key = _squash(line)
        if not key:
            if kept and kept[-1] != "":
                kept.append("")
            continue
        if key in names or key in seen:
            continue
        seen.add(key)
        kept.append(line.strip())
    return "\n".join(kept).strip()


def _squash(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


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


def _attach_current_values(refs: list[dict[str, Any]], snapshot: Snapshot) -> None:
    """Gắn `current` (giá trị đang có trong ô, đọc từ cây WAI-ARIA) cho ô nhập — để model không điền lại ô đã xong."""
    alerts = [str(a).strip() for a in (snapshot.get("alerts") or []) if str(a).strip()]
    for ref in refs:
        desc = str(ref.get("described_by") or "").strip()
        if desc and any(desc == a or desc in a for a in alerts):
            ref["described_by"] = "(= alerts)"  # tránh lặp nguyên câu cảnh báo ở từng ô
    values = current_values(str(snapshot.get("ax_tree") or ""))
    if not values:
        return
    for ref in refs:
        if ref.get("role") not in _FORM_ROLES or ref.get("input_type") == "password":
            continue
        if ref.get("role") == "checkbox" and "checked" in ref:
            continue  # runtime đã đưa sẵn trạng thái `checked`
        current = value_of(ref, values)
        if current is not None:
            ref["current"] = current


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
        _attach_current_values(refs, snapshot)
        refs_json = _compact_refs(refs)

        prefix = _compact_unverified(_JSON_BLOCK.sub(_compact_block, prefix))
        room, room_end, snapshot_content = room_and_snapshot.partition("\n</room_context>\n\n<current_snapshot>\n")
        if not room_end:
            return default_prompt
        visible_raw = snapshot.get("text", "")
        visible_block_raw = f"\nvisible_text:\n{visible_raw}\n"
        if visible_raw and snapshot_content.endswith(visible_block_raw):
            slim = _dedupe_visible_text(visible_raw, refs)
            snapshot_content = snapshot_content[:-len(visible_block_raw)] + f"\nvisible_text:\n{slim}\n"
        else:
            slim = visible_raw
        content = prefix + room_marker + _discard_current_closeup_copy(room, snapshot) + room_end + snapshot_content
        suffix = refs_marker + refs_json + snapshot_end + tail
        prompt = content + suffix
        if len(prompt) > _MAX_PROMPT_CHARS:
            # Giảm phần văn bản DOM theo ngân sách, giữ nguyên alerts, statuses và danh sách ref.
            visible = slim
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
