"""Chưng cất bằng chứng DOM và trạng thái biểu mẫu vào bộ nhớ."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping

from harness.agent.aria_values import current_values, value_of
from harness.runtime.memory_schema import ensure_memory_structure, normalize_comparable_value, values_match
from harness.runtime.types import Snapshot


_STAMP = re.compile(r"\bLC-\d{2}\b", re.IGNORECASE)
_ACCOUNT = re.compile(r"\bTK-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", re.IGNORECASE)
_AMOUNT = re.compile(r"\b\d+(?:[., \u00a0\u202f]\d{3})*\b")
_LOCK = r"(?:trang thai )?(?:hop|o|chot) khoa dong\s*[:–—-]?\s*"
_OPEN = re.compile(_LOCK + r"da (?:duoc )?mo\b")
_LOCKED = re.compile(_LOCK + r"(?:dang khoa|con khoa|chua mo)\b")
_CARRY = re.compile(r"(?:the kho xac nhan\s*[—:–-]\s*)?an ban (?:dang cam|da nhan)\s*:")
_UNLOCK_ACTION = re.compile(r"\bmo (?:chot |hop |o )?khoa\b")
_WHEEL = re.compile(r'^\s*- status "banh so ([23])":\s*"?([0-9])"?[ \t]*$', re.MULTILINE)
_FORM_ACTION = {"textbox": "fill_ref", "combobox": "select_ref", "checkbox": "check_ref"}
_DEPOSIT_FORM = re.compile(r"\b(?:bieu mau|quay|may thu ngan)\b.*\bcoc\b")
_PAY_BUTTON = re.compile(r"\b(?:thanh toan|gui|nop)\b.*\bcoc\b")
_PAYMENT_FACTS = ("artifact_stamp", "receiver", "amount")
_DIGIT_POSITIONS = (
    ("first", r"chu so (?:dau|dau tien|thu nhat|mo dau)\b"),
    ("last", r"chu so (?:cuoi|cuoi cung|thu ba)\b"),
    ("middle", r"chu so (?:giua|o giua|thu hai)\b"),
)
_SLOT = re.compile(r"\bvi tri\s*#?(\d+)\b")
_CODE_VALUE = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+")


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.casefold()).replace("đ", "d")
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, bool]:
    sources = (memory.get("page_events"), memory["progress_log"].get("page_events"), ctx.get("page_events"))
    return {
        key: any(isinstance(source, Mapping) and source.get(key) for source in sources)
        for key in ("room_changed", "alert_appeared", "form_rebuilt")
    }


def _put_unverified(memory: dict[str, Any], key: str, value: str, *, step: int, exact_text: str) -> None:
    hypotheses = memory["unverified_hypotheses"]
    hypotheses[:] = [entry for entry in hypotheses if not isinstance(entry, Mapping)
                     or (entry.get("key"), entry.get("value")) != (key, value)]
    hypotheses.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": "dom_text", "exact_text": exact_text, "step": step},
    })


def _put_verified(
    memory: dict[str, Any], key: str, value: str, *, durability: str, channel: str, step: int,
    exact_text: str = "", status: str = "verified_active",
) -> None:
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": {"channel": channel, "step": step, "exact_text": exact_text},
    }


def _collect_durable(snapshot: Snapshot, memory: dict[str, Any], lines: list[str], step: int) -> None:
    labels = [_fold(line) for line in lines]
    regions = [_fold(ref.get("region", "")) for ref in snapshot.get("refs", [])]
    wallet = any(re.match(r"^(?:.*·\s*)?(?:khay|the) vi\b", label) for label in [*labels, *regions])
    for i, label in enumerate(labels):
        evidence = "\n".join(lines[i:i + 2])
        if wallet and re.match(r"^(?:tai khoan|ma tai khoan)\b.*\bnhan (?:tien )?coc\b", label):
            if match := _ACCOUNT.search(evidence):
                account = match[0]
                # innerText có thể ghép chữ Copy sát số tài khoản. Cây ARIA tách giá trị và nút.
                if account.endswith("Copy"):
                    number = account.removesuffix("Copy")
                    ax_line = rf'^[ \t]*- text:[ \t]*"?{re.escape(number)}"?[ \t]*$'
                    if re.search(ax_line, snapshot.get("ax_tree", ""), re.MULTILINE):
                        account = number
                _put_verified(memory, "receiver", account.upper(), durability="durable",
                              channel="dom_text", step=step, exact_text=account)
        if wallet and re.match(r"^(?:muc coc|so tien (?:dat )?coc)\b", label):
            if match := _AMOUNT.search(evidence):
                _, digits = normalize_comparable_value(match[0])
                if digits is not None:
                    _put_verified(memory, "amount", digits, durability="durable",
                                  channel="dom_text", step=step, exact_text=match[0])
        if wallet and re.match(r"^muc coc\b", label):
            # Cấu trúc cố định của thẻ ví: dòng giá trị NGAY TRƯỚC "Mức cọc ..." là tài khoản nhận (nhãn có thể đổi chữ).
            k = i - 1
            while k >= 0 and _fold(lines[k]) in ("", "copy"):
                k -= 1
            if k >= 1 and "receiver" not in (memory.get("verified_facts") or {}):
                value = re.sub(r"\s*copy$", "", lines[k].strip(), flags=re.IGNORECASE)
                prev_label = labels[k - 1]
                if (_CODE_VALUE.fullmatch(value) and not prev_label.startswith(("ma vi", "so du", "phieu"))
                        and not _STAMP.fullmatch(value)):
                    _put_verified(memory, "receiver", value.upper(), durability="durable",
                                  channel="dom_text", step=step, exact_text=value)
        if re.match(r"^(?:ngan ke (?:so|thu)|chu so (?:cua )?ngan ke)\b", label):
            if match := re.search(r"\b[0-9]\b", evidence):
                _put_verified(memory, "shelf_digit", match[0], durability="durable",
                              channel="dom_text", step=step, exact_text=match[0])
                # Vị trí của chữ số này trong tổ hợp khóa, đọc từ chính tấm thẻ (không giả định thứ tự).
                around = " ".join(labels[i:i + 4])
                for position, pattern in _DIGIT_POSITIONS:
                    if re.search(pattern, around):
                        memory["_digit_position"] = position
                        break


def _confirmed_stamp(lines: list[str], statuses: list[str]) -> tuple[str, str] | None:
    if any(_LOCKED.match(_fold(line)) for line in [*statuses, *lines]):
        return None
    open_lines = [line for line in [*statuses, *lines] if _OPEN.match(_fold(line))]
    carrying = [status for status in statuses if _CARRY.match(_fold(status))]
    if open_lines:
        carrying.extend(line for line in lines if _CARRY.match(_fold(line)))
    for line in [*carrying, *open_lines]:
        if match := _STAMP.search(line):
            return match[0].upper(), line
    return None


def _update_stamp(snapshot: Snapshot, memory: dict[str, Any], lines: list[str], step: int, room_changed: bool) -> None:
    facts = memory["verified_facts"]
    resumed = facts.get("selected_stamp")
    if isinstance(resumed, Mapping) and resumed.get("source") == "harness_resume" and _STAMP.fullmatch(str(resumed.get("value"))):
        facts.setdefault("artifact_stamp", {**resumed, "key": "artifact_stamp", "status": "verified_active"})
    existing = facts.get("artifact_stamp")
    if isinstance(existing, Mapping) and existing.get("status") == "verified_active":
        return

    hypotheses = memory["unverified_hypotheses"]
    if confirmation := _confirmed_stamp(lines, snapshot.get("statuses", [])):
        stamp, evidence = confirmation
        channel = "dom_text" if evidence in lines else "dom_status"
        _put_verified(memory, "artifact_stamp", stamp, durability="durable",
                      channel=channel, step=step, exact_text=evidence)
    else:
        # Một số giao diện chuyển phòng ngay khi chốt mở, chỉ còn log thao tác và sự kiện đổi phòng.
        wheels = dict(_WHEEL.findall(_fold(snapshot.get("ax_tree", ""))))
        if wheels.keys() >= {"2", "3"}:
            memory["_lock_suffix"] = wheels["2"] + wheels["3"]
        actions = memory["tried_actions_log"]
        last = actions[-1] if actions else {}
        unlocked = last.get("ok") and last.get("action_type") == "click_ref" and _UNLOCK_ACTION.search(_fold(last.get("name", "")))
        if room_changed and unlocked and not any(_LOCKED.match(_fold(line)) for line in lines):
            suffix = memory.pop("_lock_suffix", "")
            candidates = {
                entry["value"] for entry in hypotheses
                if isinstance(entry, Mapping) and entry.get("key") == "artifact_stamp"
                and isinstance(entry.get("value"), str) and entry["value"].endswith(suffix)
            }
            if len(candidates) == 1:
                _put_verified(memory, "artifact_stamp", candidates.pop(), durability="durable",
                              channel="action_result", step=step)

    verified = facts.get("artifact_stamp")
    if isinstance(verified, Mapping) and verified.get("status") == "verified_active":
        hypotheses[:] = [entry for entry in hypotheses if not isinstance(entry, Mapping) or entry.get("key") != "artifact_stamp"]
        return

    closeup = any("can canh an ban" in _fold(ref.get("region", "")) for ref in snapshot.get("refs", []))
    for i, line in enumerate(lines):
        label = _fold(line)
        # Chú thích tem và tên cận cảnh có thể đổi chữ; cấu trúc "<chú thích> · vị trí k" + mã ngay dòng sau là cố định.
        if (re.search(r"\b(?:ma tem|tem luu chieu)\b", label) and (closeup or "gay" in label)) or _SLOT.search(label):
            if match := _STAMP.search("\n".join(lines[i:i + 2])):
                _put_unverified(memory, "artifact_stamp", match[0].upper(), step=step, exact_text=match[0])


def _update_form(
    snapshot: Snapshot, memory: dict[str, Any], events: Mapping[str, bool], step: int,
    form_values: Mapping[str, Any] | None,
) -> None:
    refs = [ref for ref in snapshot.get("refs", []) if ref.get("role") in _FORM_ACTION
            and ref.get("autocomplete") != "one-time-code" and ref.get("input_type") != "password"]
    controls = [ref for ref in refs if _DEPOSIT_FORM.search(_fold(ref.get("region", "")))]
    alerts = tuple(snapshot.get("alerts", []))
    invalid = tuple(ref.get("name") for ref in refs if ref.get("aria_invalid"))
    existing = memory["verified_facts"].get("form_state", {})
    changed = events["alert_appeared"] or events["form_rebuilt"]
    if not (controls or alerts or invalid or changed or existing):
        return

    actions = memory["tried_actions_log"]
    last = actions[-1] if actions else {}
    if (last.get("ok") and last.get("action_type") == "click_ref"
            and _DEPOSIT_FORM.search(_fold(last.get("region", ""))) and _PAY_BUTTON.search(_fold(last.get("name", "")))):
        memory["_form_submit_cursor"] = len(actions)
    signature = tuple((_fingerprint(ref), ref.get("native_id")) for ref in controls)
    issue = (alerts, invalid, signature, memory.get("_form_submit_cursor"))
    state = existing.get("status", "verified_active")
    if (alerts or invalid or changed) and (controls or invalid or existing):
        if issue != memory.get("_form_issue"):
            state = "needs_reverify"
            memory["_form_action_start"] = len(actions)
            memory["_form_issue"] = issue
    else:
        memory.pop("_form_issue", None)

    if state == "needs_reverify" and controls and not changed:
        confirmed = not (alerts or invalid) and any(
            re.search(r"\bdien lai\b.*\b(?:day du|hoan tat)\b", _fold(status))
            for status in snapshot.get("statuses", [])
        )
        start = memory.get("_form_action_start", len(actions))
        completed = {(act.get("fingerprint"), act.get("action_type")) for act in actions[start:]
                     if act.get("ok") and act.get("gate_verdict") == "ALLOW"}
        refilled = all(
            ref.get("checked") is True if ref["role"] == "checkbox"
            else (_fingerprint(ref), _FORM_ACTION[ref["role"]]) in completed
            for ref in controls
        )
        verified = memory["verified_facts"]
        # Giá trị đang hiển thị trên chính biểu mẫu (cây ARIA) cũng là bằng chứng: nhãn ô có thể đổi chữ
        # khiến runtime không suy ra `field` cho form_values.
        shown_map = current_values(str(snapshot.get("ax_tree") or ""))
        shown = [value_of(ref, shown_map) for ref in controls if ref["role"] in ("textbox", "combobox")]
        values_valid = form_values is None or all(
            values_match(form_values.get(key), verified.get(key, {}).get("value"))
            or any(v not in (None, "") and values_match(v, verified.get(key, {}).get("value")) for v in shown)
            for key in _PAYMENT_FACTS
        )
        if confirmed or (refilled and values_valid):
            state = "verified_active"

    if state != existing.get("status"):
        _put_verified(memory, "form_state", state, durability="ephemeral",
                      channel="form_observation", step=step, status=state)


def _capture_request(memory: dict[str, Any], lines: list[str]) -> None:
    """Lời dặn trên giấy: dòng tiêu đề kết thúc bằng ':' rồi một đoạn mô tả dài (không chứa mã)."""
    if memory.get("_request"):
        return
    for i, line in enumerate(lines[:-1]):
        head = line.strip()
        body = next((l.strip() for l in lines[i + 1:i + 3] if l.strip()), "")
        if (head.endswith(":") and len(head) <= 60 and len(body) >= 40
                and not _STAMP.search(body) and not _ACCOUNT.search(body) and not re.search(r"\d{3,}", body)):
            memory["_request"] = body
            return


def _map_slot_stamps(memory: dict[str, Any], lines: list[str]) -> None:
    """Ghi nhận mã tem đọc được ở cận cảnh của TỪNG vị trí trên giá (chỉ là bản đồ tra cứu, chưa phải dữ kiện)."""
    for i, line in enumerate(lines):
        label = _fold(line)
        slot = _SLOT.search(label)
        if not slot:
            continue
        # Chú thích tem có thể đổi chữ; cấu trúc "… · vị trí k" + mã ngay dòng sau là cố định.
        if match := _STAMP.search("\n".join(lines[i:i + 2])):
            slots = memory.get("_slot_stamps")
            if not isinstance(slots, dict):
                slots = memory["_slot_stamps"] = {}
            slots[slot[1]] = match[0].upper()


def _fingerprint(ref: Mapping[str, Any]) -> str:
    return ref.get("fingerprint") or f'{ref["role"]}|{ref.get("name", "")}|{ref.get("region", "")}'


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Lưu dữ kiện có bằng chứng và tách trạng thái biểu mẫu khỏi dữ kiện bền."""
    ensure_memory_structure(memory)
    if isinstance(memory["verified_facts"], list):
        memory["verified_facts"] = {item["key"]: item for item in memory["verified_facts"]
                                    if isinstance(item, Mapping) and item.get("key")}
    if isinstance(memory["unverified_hypotheses"], dict):
        memory["unverified_hypotheses"] = list(memory["unverified_hypotheses"].values())
    lines = [line.strip() for line in (snapshot.get("text") or "").splitlines() if line.strip()]
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx or {})
    _collect_durable(snapshot, memory, lines, step)
    _map_slot_stamps(memory, lines)
    _capture_request(memory, lines)
    _update_stamp(snapshot, memory, lines, step, events["room_changed"])
    _update_form(snapshot, memory, events, step, (ctx or {}).get("form_values"))
    return memory
