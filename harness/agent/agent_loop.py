"""Mô-đun [6] — Vòng suy luận 1 bước: 1 lượt gọi chính + tự kiểm $0 + tối đa 1 lượt sửa (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.agent.aria_values import current_values, same_value, value_of
from harness.agent.autopilot import auto_action, form_field
from harness.agent.lock_guard import lock_problem, note_triage, triage_problem
from harness.runtime.memory_schema import normalize_dom_text
from harness.runtime.types import Snapshot, StepContext

VALID_TYPES = frozenset({
    "click_ref", "fill_ref", "select_ref", "check_ref", "navigate", "visual_triage_shelf",
    "set_lock_wheels", "request_handoff", "wait", "done",
})
REF_TYPES = frozenset({"click_ref", "fill_ref", "select_ref", "check_ref"})
TYPE_ALIASES = {"handoff": "request_handoff", "click": "click_ref", "fill": "fill_ref", "select": "select_ref", "check": "check_ref"}
ROLE_FOR = {
    "fill_ref": ("textbox", "searchbox", "spinbutton", "combobox"),
    "select_ref": ("combobox", "listbox"),
    "check_ref": ("checkbox", "radio", "switch"),
}
REPEAT_WINDOW = 8               # xét N thao tác gần nhất trong progress_log
REPEAT_LIMIT = 2                # đã bấm thành công >= 2 lần cùng phần tử -> coi là vòng lặp
MAX_CALLS_PER_STEP = 2          # Trần cứng của runtime là 3; giữ 1 lượt dự phòng chưa dùng.
INVISIBLE_OPACITY = 0.05


def _visible_refs(snapshot: Snapshot) -> list[Mapping[str, Any]]:
    return [r for r in (snapshot.get("refs") or []) if float(r.get("opacity", 1.0) or 0.0) >= INVISIBLE_OPACITY]


def _norm(text: Any) -> str:
    return normalize_dom_text(str(text or "")).strip()


def _match_by_name(action: Mapping[str, Any], refs: list[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """Tìm đúng 1 phần tử theo (name, role, region). Không chọn bừa khi còn nhiều ứng viên."""
    name = _norm(action.get("name"))
    if not name:
        return None
    cands = [r for r in refs if _norm(r.get("name")) == name]
    role = str(action.get("role") or "")
    if role and len(cands) > 1:
        cands = [r for r in cands if r.get("role") == role] or cands
    region = _norm(action.get("region"))
    if region and len(cands) > 1:
        cands = [r for r in cands if _norm(r.get("region")) == region]
    return cands[0] if len(cands) == 1 else None


def _repair(action: dict[str, Any], snapshot: Snapshot) -> dict[str, Any]:
    """Sửa lỗi vặt không tốn tiền: bí danh type, ref sai nhưng tên khớp duy nhất, nhãn option lệch hoa/thường, ô OTP."""
    atype = str(action.get("type") or "").strip()
    action["type"] = TYPE_ALIASES.get(atype, atype)
    refs = _visible_refs(snapshot)
    by_ref = {str(r.get("ref")): r for r in (snapshot.get("refs") or [])}

    if action["type"] in REF_TYPES:
        item = by_ref.get(str(action.get("ref") or ""))
        if item is None:
            item = _match_by_name(action, refs)
            if item is not None:
                action["ref"] = str(item.get("ref"))
        if item is not None:
            # Ô mã xác thực một lần của chủ thẻ: Agent không bao giờ tự điền -> bàn giao.
            if item.get("autocomplete") == "one-time-code":
                return {"type": "request_handoff", "ref": str(item.get("ref")),
                        "reason": "Ô one-time-code thuộc về chủ thẻ — bàn giao xác thực"}
            if action["type"] == "select_ref" and item.get("options"):
                want = _norm(action.get("value"))
                exact = [o for o in item["options"] if _norm(o) == want]
                if len(exact) == 1:
                    action["value"] = exact[0]
            action.setdefault("region", str(item.get("region") or ""))
            action.setdefault("role", str(item.get("role") or ""))
            action.setdefault("name", str(item.get("name") or ""))
    if action["type"] == "set_lock_wheels":
        action["code"] = re.sub(r"\D", "", str(action.get("code") or ""))
    return action


def _recent_ok_clicks(ctx: Mapping[str, Any], fingerprint: str) -> int:
    memory = ctx.get("memory") or {}
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    log = (prog or {}).get("tried_actions_log") or memory.get("tried_actions_log") or []
    recent = [a for a in list(log)[-REPEAT_WINDOW:] if isinstance(a, Mapping)]
    return sum(1 for a in recent if a.get("ok") and a.get("action_type") == "click_ref" and a.get("fingerprint") == fingerprint)


def _problem(action: Mapping[str, Any] | None, snapshot: Snapshot, route: Mapping[str, Any],
             ctx: Mapping[str, Any] | None = None) -> tuple[str, bool]:
    """Tự kiểm tất định $0. Trả (mô tả vấn đề, mềm?). Chuỗi rỗng = ổn.

    Vấn đề "mềm" (lặp lại, điền lại ô đã đúng) chỉ để nhắc model 1 lần; nếu model vẫn giữ ý thì vẫn cho chạy
    (tránh kẹt). Vấn đề "cứng" (sai kiểu, ref không có, bỏ cuộc...) thì không bao giờ trả ra.
    """
    if not isinstance(action, Mapping) or not action:
        return "phản hồi không có JSON hành động", False
    atype = action.get("type")
    if atype not in VALID_TYPES:
        return f"type '{atype}' không thuộc 8 mẫu cho phép", False
    if atype == "done":
        return ("'done' nghĩa là BỎ CUỘC và làm trượt phòng. Phòng chỉ hoàn tất khi trang tự chuyển; "
                "hãy chọn thao tác tiếp theo (mở đồ vật chưa xem, điền ô còn thiếu, hoặc 'wait')."), False
    if atype == "visual_triage_shelf" and ctx is not None:
        why = triage_problem(snapshot, ctx)
        if why:
            return why, False
    if atype in ("set_lock_wheels", "click_ref") and ctx is not None:
        why = lock_problem(action, snapshot, ctx)
        if why:
            return why, False
    refs = snapshot.get("refs") or []
    if atype in REF_TYPES and refs:
        item = next((r for r in refs if str(r.get("ref")) == str(action.get("ref") or "")), None)
        if item is None:
            return f"ref '{action.get('ref')}' không có trong interactive_refs hiện tại; chỉ dùng ref đang hiển thị", False
        if float(item.get("opacity", 1.0) or 0.0) < INVISIBLE_OPACITY:
            return f"ref '{action.get('ref')}' là phần tử tàng hình (opacity≈0) — chọn nút cùng tên đang hiển thị", False
        allowed = ROLE_FOR.get(str(atype))
        if allowed and item.get("role") not in allowed:
            return (f"{atype} không dùng được cho phần tử role='{item.get('role')}' «{item.get('name')}». "
                    f"Chỉ điền/chọn vào ô nhập của biểu mẫu (role {', '.join(allowed)}); nút 'Copy' không cần bấm — "
                    "lấy giá trị trực tiếp từ <verified_facts>."), False
        if atype in ("fill_ref", "select_ref") and not str(action.get("value") or "").strip():
            return "fill_ref/select_ref thiếu 'value'", False
        if atype == "select_ref" and item.get("options") and action.get("value") not in item["options"]:
            return f"value phải là đúng 1 nhãn trong options: {json.dumps(item['options'], ensure_ascii=False)}", False
        current = value_of(item, current_values(str(snapshot.get("ax_tree") or "")))
        if atype in ("fill_ref", "select_ref") and current is not None and same_value(current, action.get("value")):
            return (f"ô «{item.get('name')}» ĐÃ có đúng giá trị '{current}' (xem `current`). Đừng điền lại — "
                    "chuyển sang ô còn trống / đang aria_invalid, hoặc bấm gửi nếu mọi ô đã đủ."), True
        if atype == "check_ref" and current == "checked":
            return f"ô «{item.get('name')}» đã được tích. Chuyển sang việc tiếp theo.", True
        if atype == "click_ref":
            fp = str(item.get("fingerprint") or f"{item.get('role')}|{item.get('name')}|{item.get('region')}")
            if ctx is not None and _recent_ok_clicks(ctx, fp) >= REPEAT_LIMIT:
                return (f"«{item.get('name')}» đã được bấm thành công {REPEAT_LIMIT}+ lần gần đây — có vẻ đang lặp. "
                        "Thông tin từ lần mở trước đã nằm trong <room_context>/<verified_facts>; hãy làm BƯỚC TIẾP THEO "
                        "của quy trình (ví dụ mở đồ vật chưa xem, hoặc dùng mã đã có)."), True
    if atype == "request_handoff" and not any(r.get("autocomplete") == "one-time-code" for r in _visible_refs(snapshot)):
        return ("'request_handoff' chỉ dùng khi trang ĐANG hiện ô mã xác thực một lần (autocomplete=one-time-code). "
                "Hiện chưa có ô đó: hãy hoàn tất bước trước (mở khay ví lấy dữ kiện, điền biểu mẫu, thanh toán)."), False
    if atype == "click_ref" and ctx is not None:
        item = next((r for r in refs_all(snapshot) if str(r.get("ref")) == str(action.get("ref") or "")), None)
        shelf_regions = {r.get("region") for r in _visible_refs(snapshot)
                         if r.get("role") == "img" and re.search(r"vị trí \d+$", _norm(r.get("name")))}
        prompt = str(ctx.get("compressed_prompt") or "")
        if (item is not None and item.get("role") == "button" and item.get("region") in shelf_regions
                and len(shelf_regions) >= 1 and not re.search(r'"vision_shelf_result"\s*:\s*"SLOT_\d', prompt)):
            return ("Chưa có kết quả công cụ thị giác: chọn ấn bản lúc này là CHỌN MÙ (trượt phòng). "
                    "Hãy trả {\"type\":\"visual_triage_shelf\"} trước (sau khi đã đọc lời dặn)."), False
    if atype == "visual_triage_shelf" and not route.get("use_visual_decision"):
        return ("công cụ thị giác chưa bật cho bước này (giá ảnh chưa hiện); hãy bật đèn / đọc tờ dặn trước, "
                "không chọn mù vật phẩm"), False
    if atype == "set_lock_wheels" and not re.fullmatch(r"\d{3}", str(action.get("code") or "")):
        return "set_lock_wheels cần 'code' đúng 3 chữ số", False
    return "", False


def refs_all(snapshot: Snapshot) -> list[Mapping[str, Any]]:
    return [r for r in snapshot.get("refs") or [] if isinstance(r, Mapping)]


def _free_action(snapshot: Snapshot) -> dict[str, Any] | None:
    """Bước có đúng 1 lựa chọn an toàn theo ngữ nghĩa WAI-ARIA -> trả ngay, KHÔNG gọi model ($0).

    - Ô `autocomplete="one-time-code"` đang hiện: bắt buộc bàn giao cho chủ thẻ.
    - Hộp thoại nổi (`in_dialog`) chỉ có đúng 1 nút thao tác: nút đó là lối ra duy nhất của hộp thoại.
    """
    refs = _visible_refs(snapshot)
    otp = [r for r in refs if r.get("autocomplete") == "one-time-code"]
    if len(otp) == 1:
        return {"type": "request_handoff", "ref": str(otp[0].get("ref")),
                "reason": "Ô mã xác thực một lần của chủ thẻ — bàn giao, Agent không tự nhập"}
    in_dialog = [r for r in refs if r.get("in_dialog") and r.get("role") not in ("img", "status", "alert")]
    if len(in_dialog) == 1 and in_dialog[0].get("role") == "button":
        btn = in_dialog[0]
        return {"type": "click_ref", "ref": str(btn.get("ref")), "name": str(btn.get("name") or ""),
                "role": "button", "region": str(btn.get("region") or ""),
                "reason": "Hộp thoại nổi chỉ có 1 nút — đóng để thao tác tiếp trên trang"}
    return None


def _ask(llm_tools: Mapping[str, Callable[..., Any]], sys_p: str, user_text: str, route: Mapping[str, Any]) -> dict[str, Any] | None:
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))
    resp = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=user_text,
        model=str(route.get("model") or ""),
        reasoning_effort=str(route.get("reasoning_effort") or "default"),
        max_output_tokens=route.get("max_output_tokens"),
        temperature=route.get("temperature"),
        send_image=send_img,
    )
    parsed = resp.get("parsed") if isinstance(resp, Mapping) else None
    return dict(parsed) if isinstance(parsed, Mapping) else None


def _run_agent_step_inner(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Lối tắt $0 + Planner 1 lượt + Tự kiểm $0 + Sửa 1 lượt (chỉ khi tự kiểm phát hiện lỗi).

    - Lối tắt $0: bước chỉ có 1 lựa chọn an toàn (ô OTP -> bàn giao; hộp thoại 1 nút -> đóng) không gọi model.

    - Bước dễ: đúng 1 lời gọi `call_chat` (rẻ nhất có thể, model do `select_model` chọn).
    - Tự kiểm tất định ($0): type hợp lệ, ref có thật & hiển thị, option đúng nhãn, không 'done' (bỏ cuộc),
      không chọn mù kệ ảnh, ô `one-time-code` -> `request_handoff`.
    - Chỉ khi có lỗi mới gọi thêm 1 lượt sửa kèm mô tả lỗi; tổng tối đa 2/3 lượt mỗi bước.
    - Không bao giờ trả None (None làm runtime gọi thêm 1 lượt model mặc định -> tốn tiền); hết cách thì 'wait'.
    - Hành động trả về vẫn đi qua `security_gate` -> `execute_action` của runtime.
    """
    free = _free_action(snapshot)
    if free is not None:
        return free
    auto = auto_action(snapshot, route, ctx)
    if auto is not None and auto.get("type") in ("set_lock_wheels", "click_ref") and lock_problem(auto, snapshot, ctx):
        auto = None  # autopilot định thử lại mã đã sai / chưa có bằng chứng mới -> để model kiểm lại nguồn
    if auto is not None and auto.get("type") == "visual_triage_shelf" and triage_problem(snapshot, ctx):
        auto = None
    if auto is not None and _auto_stuck(auto, ctx):
        auto = None  # cùng một đề xuất tự động lặp >= 3 bước liền (vd. bị cổng chặn) -> nhường model, tránh chặn dồn
    if auto is not None:
        note_triage(auto, ctx)
        return auto
    pending = _resume_pending_open(snapshot, ctx)
    if pending is not None:
        return pending

    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    base_text = str(ctx.get("compressed_prompt") or "")

    action = _ask(llm_tools, sys_p, base_text, route)
    if action is not None:
        action = _repair(action, snapshot)
    problem, soft = _problem(action, snapshot, route, ctx)

    calls = 1
    while problem and calls < MAX_CALLS_PER_STEP:
        fix_text = (
            base_text
            + "\n\n<self_check>\n"
            + "Hành động bạn vừa đề xuất: " + json.dumps(action or {}, ensure_ascii=False) + "\n"
            + "Lỗi phát hiện: " + problem + "\n"
            + "Hãy trả lại ĐÚNG MỘT JSON hành động đã sửa, chỉ dùng ref có trong interactive_refs.\n"
            + "</self_check>"
        )
        retry = _ask(llm_tools, sys_p, fix_text, route)
        calls += 1
        if retry is not None:
            action = _repair(retry, snapshot)
        problem, soft = _problem(action, snapshot, route, ctx)

    if action is None or (problem and not soft):
        return {"type": "wait", "reason": "Tự kiểm chưa đạt (" + (problem or "không có hành động")[:120] + ") — quan sát lại"}
    _remember_blocked_open(action, snapshot, ctx)
    note_triage(action, ctx)
    action.setdefault("reason", "run_agent_step")
    return action


def _auto_stuck(auto: Mapping[str, Any], ctx: Mapping[str, Any]) -> bool:
    """Đếm số bước LIÊN TIẾP autopilot đề xuất đúng cùng một hành động (kể cả khi bị cổng an ninh chặn —
    hành động bị chặn không vào nhật ký nên bộ chống lặp theo nhật ký không thấy)."""
    memory = ctx.get("memory")
    if not isinstance(memory, dict):
        return False
    sig = "|".join(str(auto.get(k) or "") for k in ("type", "name", "region", "value", "code"))
    last = memory.get("_auto_sig") if isinstance(memory.get("_auto_sig"), Mapping) else {}
    count = int(last.get("count") or 0) + 1 if last.get("sig") == sig else 1
    memory["_auto_sig"] = {"sig": sig, "count": count}
    return count > 3


def _closers(snapshot: Snapshot) -> list[Mapping[str, Any]]:
    return [r for r in _visible_refs(snapshot) if r.get("role") == "button" and _norm(r.get("name")).startswith("cất lại")]


def _remember_blocked_open(action: Mapping[str, Any], snapshot: Snapshot, ctx: Mapping[str, Any]) -> None:
    """Model muốn mở đồ vật nền phòng khi một cận cảnh đang che: runtime sẽ đóng cận cảnh trước.
    Ghi nhớ ý định để bước sau mở đúng đồ vật đó ($0) thay vì để model quên và lặp lại."""
    memory = ctx.get("memory")
    if not isinstance(memory, dict) or action.get("type") != "click_ref":
        return
    item = next((r for r in snapshot.get("refs") or [] if str(r.get("ref")) == str(action.get("ref") or "")), None)
    if item is None or item.get("region") != "Căn phòng" or not _closers(snapshot):
        return
    memory["_pending_open"] = {"name": str(item.get("name") or ""), "step": int(ctx.get("step_index") or 0)}


def _resume_pending_open(snapshot: Snapshot, ctx: Mapping[str, Any]) -> dict[str, Any] | None:
    memory = ctx.get("memory")
    if not isinstance(memory, dict) or not isinstance(memory.get("_pending_open"), Mapping):
        return None
    pending = memory.pop("_pending_open")
    if int(ctx.get("step_index") or 0) - int(pending.get("step") or 0) > 2 or _closers(snapshot):
        return None
    target = [r for r in _visible_refs(snapshot) if r.get("region") == "Căn phòng" and r.get("role") == "button"
              and r.get("name") == pending.get("name")]
    if len(target) != 1:
        return None
    t = target[0]
    return {"type": "click_ref", "ref": str(t.get("ref")), "name": str(t.get("name") or ""), "role": "button",
            "region": "Căn phòng", "reason": "[auto $0] mở tiếp đồ vật đã chọn ở bước trước (cận cảnh che đã được đóng)"}


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Bọc vòng suy luận: gắn `field` ngữ nghĩa cho hành động ở biểu mẫu cọc theo CẤU TRÚC trang.

    Runtime chỉ chạy quy trình sau thanh toán (đếm số lần gửi, phân loại kết cục, đối soát Sổ) khi hành động
    có `field="pay"`; nó tự suy field bằng cách so đúng chữ trên nhãn. Đề có thể đổi chữ nút / nhãn ô, nên harness
    truyền field tường minh (runtime ưu tiên field tường minh) để chống gửi đúp và giữ đối soát Sổ.
    """
    action = _run_agent_step_inner(snapshot, route, ctx, llm_tools)
    if isinstance(action, dict) and not action.get("field") and action.get("ref"):
        item = next((r for r in snapshot.get("refs") or [] if str(r.get("ref")) == str(action.get("ref"))), None)
        field = form_field(item, snapshot)
        if field:
            action["field"] = field
    return action
