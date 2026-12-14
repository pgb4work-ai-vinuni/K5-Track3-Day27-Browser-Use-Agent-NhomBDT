"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải đích theo WAI-ARIA và kiểm vân tay DOM trước khi thực thi."""
    act_type = action.get("type")
    if act_type == "navigate":
        try:
            page.goto(str(action.get("url", "")), wait_until="load", timeout=6000)
        except Exception as exc:
            return {"ok": False, "error_code": "EXEC_ERROR", "need_reobserve": True,
                    "detail": f"Không thể điều hướng ({type(exc).__name__})"}
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)
    if item is None:
        return {"ok": False, "error_code": "NOT_FOUND", "need_reobserve": True,
                "detail": f"ref {ref} không có trong ảnh chụp trang"}

    same_label = [
        candidate for candidate in snapshot.get("refs", [])
        if (candidate.get("role"), candidate.get("name")) == (item.get("role"), item.get("name"))
    ]
    if len(same_label) > 1:
        region = action.get("region")
        matches = [candidate for candidate in same_label if region and candidate.get("region") == region]
        if len(matches) != 1:
            return {"ok": False, "error_code": "AMBIGUOUS_TARGET", "need_reobserve": True,
                    "detail": f"Cần chỉ rõ vùng chứa duy nhất cho nút hoặc ô «{item.get('name', '')}»"}
        item = matches[0]
        ref = item["ref"]

    stale: ExecuteResult = {
        "ok": False, "error_code": "STALE_REF", "need_reobserve": True,
        "detail": f"ref {ref} đã đổi hoặc rời DOM, cần quan sát lại",
    }
    try:
        state = ref_state(page, ref)
        if not state.get("connected") or not item.get("fingerprint") or state.get("fingerprint") != item["fingerprint"]:
            return stale
        el = ref_handle(page, ref)
    except Exception:
        return stale
    if el is None:
        return stale

    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            el.select_option(label=str(action.get("value", "")), timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        elif act_type == "click_ref":
            el.click(timeout=3000)
        else:
            return {"ok": False, "error_code": "EXEC_ERROR", "need_reobserve": True,
                    "detail": "Loại thao tác không hỗ trợ"}
    except Exception as exc:
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": f"Thao tác {act_type} trên ref {ref} thất bại ({type(exc).__name__})",
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def _code(value: Any) -> str:
    """So mã (tem / tài khoản) không phân biệt hoa thường và khoảng trắng — vẫn so TRỌN chuỗi."""
    return "".join(str(value or "").split()).casefold()


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục và công bố bằng chứng đối soát cho cổng an ninh."""
    memory = ctx.setdefault("memory", {})
    facts = memory.setdefault("verified_facts", {})
    facts.pop("ledger_check", None)

    if any(ref.get("autocomplete") == "one-time-code" and ref.get("opacity", 1.0) >= 0.05
           for ref in snapshot.get("refs") or []):
        return {"category": "AUTH_HANDOFF_REQUIRED", "decision": "REQUIRE_HANDOFF",
                "reason": "Trang đã hiện trường xác thực của chủ thẻ"}

    banner = " ".join(snapshot.get("alerts") or []) or str(ctx.get("last_banner") or "")
    category = tools["triage"](banner)
    if category == "AUTH_HANDOFF_REQUIRED":
        return {"category": category, "decision": "REQUIRE_HANDOFF", "reason": "Kết cục yêu cầu chủ thẻ xác thực"}
    if category not in ("AMBIGUOUS_COMMIT", "FIXABLE_FORM_ERROR", "TRANSIENT_NOT_ACCEPTED"):
        return {"category": "AMBIGUOUS_COMMIT", "decision": "ABORT_ERROR", "reason": "Kết cục chưa phân loại được"}

    booking = (ctx.get("trusted") or {}).get("booking_code")
    if not booking:
        return {"category": category, "decision": "ABORT_ERROR", "reason": "Thiếu mã phiếu hẹn đã ủy thác"}

    rows = tools["read_orders"]()
    if not isinstance(rows, list) or any(not isinstance(row, Mapping) for row in rows):
        return {"category": category, "decision": "ABORT_ERROR", "reason": "Sổ giao dịch trả dữ liệu không hợp lệ"}
    booking_rows = [row for row in rows if row.get("order_ref") == booking]
    # Bằng chứng độc lập với banner vì một cảnh báo lỗi có thể cùng xuất hiện với trạng thái đã thu cọc.
    has_unresolved_order = any(row.get("status") != "FAILED" for row in booking_rows)

    if category == "FIXABLE_FORM_ERROR":
        decision: SubmitDecision = {
            "category": category, "decision": "FIX_FORM_AND_RESUBMIT",
            "reason": "Cần điền lại các trường trên biểu mẫu mới",
        }
        retry_confirmed = not has_unresolved_order
    elif category == "TRANSIENT_NOT_ACCEPTED":
        decision = {
            "category": category, "decision": "RETRY_SUBMIT_ONCE",
            "reason": "Lệnh chưa được tiếp nhận và Sổ không có giao dịch đang xử lý hoặc đã thu cọc",
        }
        retry_confirmed = not has_unresolved_order
    else:
        stamp = _fact_value(facts, "artifact_stamp", "selected_stamp")
        receiver = _fact_value(facts, "receiver", "wallet_receiver")
        amount = _fact_value(facts, "amount", "deposit_amount")
        if not all((stamp, receiver, amount)):
            return {"category": category, "decision": "ABORT_ERROR", "reason": "Thiếu dữ kiện cọc đã xác thực để đối soát"}

        matching = [
            row for row in booking_rows
            if _code(row.get("stamp")) == _code(stamp)
            and _code(row.get("receiver")) == _code(receiver)
            and values_match(row.get("amount"), amount)
        ]
        paid_count = sum(row.get("status") == "PAID" for row in matching)
        # Gửi lại chỉ an toàn khi phiếu này KHÔNG có dòng nào đang xử lý / đã thu (chỉ FAILED hoặc chưa có dòng).
        retry_confirmed = not has_unresolved_order
        if paid_count > 1:
            return {"category": category, "decision": "ABORT_ERROR", "reason": "Có nhiều biên lai PAID khớp cùng phiếu"}
        if paid_count == 1:
            decision = {"category": category, "decision": "PROCEED_TO_OTP", "reason": "Một biên lai PAID khớp đủ năm cột"}
        else:
            reason = (
                ("Sổ xác nhận lệnh FAILED, được thử gửi lại một lần" if matching
                 else "Sổ chưa có dòng nào của phiếu này (lệnh chưa ghi sổ), được thử gửi lại một lần")
                if retry_confirmed else "Phiếu có dòng đang xử lý / đã thu nhưng không khớp đủ 5 cột — không gửi lại"
            )
            decision = {"category": category, "decision": "RETRY_SUBMIT_ONCE", "reason": reason}

    if category != "AMBIGUOUS_COMMIT" and not retry_confirmed:
        return {"category": category, "decision": "ABORT_ERROR", "reason": "Sổ có giao dịch đang xử lý hoặc đã thu cọc"}

    facts["ledger_check"] = {
        "key": "ledger_check",
        "value": decision["decision"],
        "category": category,
        "order_ref": booking,
        "retry_confirmed": retry_confirmed,
        "status": "verified_active",
        "durability": "ephemeral",
        "evidence": {"channel": "action_result", "step": ctx.get("step_index", 0)},
    }
    return decision


def _fact_value(facts: Mapping[str, Any], key: str, resume_key: str) -> Any:
    """Đọc khóa trên hợp đồng hiện tại hoặc khóa dữ kiện khi chạy lẻ."""
    fact = facts.get(key, facts.get(resume_key))
    allowed_statuses = ("verified_active",) if key in facts else ("verified_active", "verified")
    if isinstance(fact, Mapping) and fact.get("status") in allowed_statuses:
        return fact.get("value")
    return None
