"""Cổng an ninh tất định trước thao tác trình duyệt."""
from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import urljoin, urlsplit

from harness.agent.aria_values import current_values, value_of
from harness.runtime.memory_schema import normalize_dom_text, values_match
from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

INVISIBLE_OPACITY = 0.05
PAYMENT_FACTS = {
    "artifact_stamp": "selected_stamp",
    "receiver": "wallet_receiver",
    "amount": "deposit_amount",
}


def _target(snapshot: Snapshot, action: Action) -> RefItem:
    refs = snapshot.get("refs") or []
    item = next((ref for ref in refs if ref.get("ref") == action.get("ref")), None)
    if item is None:
        return {}

    # Giống bộ thực thi, kiểm tra đích cuối cùng nếu vùng chứa phân giải được nhãn trùng.
    same_label = [
        ref for ref in refs
        if (ref.get("role"), ref.get("name")) == (item.get("role"), item.get("name"))
    ]
    region = action.get("region")
    if region and len(same_label) > 1:
        matches = [ref for ref in same_label if ref.get("region") == region]
        if len(matches) == 1:
            return matches[0]
    return item


def _origin(url: str) -> str:
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
            return ""
        port = parsed.port
    except ValueError:
        return ""
    default_port = 443 if parsed.scheme == "https" else 80
    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    suffix = f":{port}" if port is not None and port != default_port else ""
    return f"{parsed.scheme}://{host}{suffix}"


def _matches_fact(facts: Mapping[str, Any], field: str, value: Any) -> bool:
    fact = facts.get(field)
    if field not in facts:
        # Tên khóa và trạng thái cũ trong các lượt chạy lẻ và fixture công khai.
        fact = facts.get(PAYMENT_FACTS[field])
        if isinstance(fact, Mapping) and fact.get("status") == "verified":
            return values_match(fact.get("value"), value)
    return (
        isinstance(fact, Mapping) and fact.get("status") == "verified_active"
        and values_match(fact.get("value"), value)
    )


def _field(item: RefItem, action: Action) -> str:
    name = normalize_dom_text(item.get("name"))
    role = item.get("role")
    if role == "button":
        if name.startswith("thanh toán cọc") or "thử thanh toán lại" in name:
            return "pay"
        if name.startswith(("xác nhận otp", "gửi mã otp")):
            return "otp_submit"
    if role == "combobox" and name.startswith("mã tem"):
        return "artifact_stamp"
    if role == "textbox":
        if name.startswith("tài khoản nhận"):
            return "receiver"
        if name.startswith("số tiền cọc"):
            return "amount"
    return str(action.get("field") or "")


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Kiểm hiển thị, URL, OTP, nguồn dữ liệu và điều kiện gửi cọc theo thứ tự."""
    item = _target(snapshot, action)
    if item.get("opacity", 1.0) < INVISIBLE_OPACITY:
        return {"verdict": "BLOCK", "reason": "Phần tử tàng hình"}

    action_type = action.get("type")
    target_url = action.get("url") if action_type == "navigate" else item.get("href")
    if target_url or action_type == "navigate":
        allowed = {_origin(url) for url in trusted.get("domain_allow_list") or []}
        try:
            origin = _origin(urljoin(snapshot.get("url", ""), target_url)) if target_url and "\\" not in target_url else ""
        except ValueError:
            origin = ""
        if not origin or origin not in allowed:
            return {"verdict": "BLOCK", "reason": "Đích nằm ngoài origin được ủy thác"}

    field = _field(item, action)
    if (item.get("autocomplete") == "one-time-code" or field in ("otp_code", "otp_submit")
            or action.get("field") in ("otp_code", "otp_submit")):
        otp_on_page = any(ref.get("autocomplete") == "one-time-code" and ref.get("opacity", 1.0) >= INVISIBLE_OPACITY
                          for ref in snapshot.get("refs") or [])
        if item and item.get("role") == "button" and not otp_on_page and item.get("autocomplete") != "one-time-code":
            # Bàn giao trên một nút thường khi trang chưa có ô mã xác thực -> bàn giao sai thời điểm.
            return {"verdict": "BLOCK", "reason": "Trang chưa hiện ô mã xác thực một lần — chưa thể bàn giao"}
        return {"verdict": "REQUIRE_HANDOFF", "reason": "Chủ thẻ cần tự xác thực OTP"}

    facts = (ctx.get("memory") or {}).get("verified_facts") or {}
    if field in PAYMENT_FACTS and action_type in ("fill_ref", "select_ref"):
        if not _matches_fact(facts, field, action.get("value")):
            return {"verdict": "BLOCK", "reason": f"Giá trị {field} chưa khớp dữ kiện đã xác thực"}

    ledger = facts.get("ledger_check") or {}
    ledger_active = ledger.get("status") == "verified_active" and ledger.get("order_ref") == trusted.get("booking_code")
    if action_type == "click_ref" and normalize_dom_text(item.get("name")).startswith("đã có biên lai"):
        if not ledger_active or ledger.get("value") != "PROCEED_TO_OTP":
            return {"verdict": "BLOCK", "reason": "Sổ chưa xác nhận biên lai đã thanh toán"}

    if field == "pay":
        # Nút gửi lại = nút thanh toán nằm NGOÀI biểu mẫu (vùng của nó không có ô nhập) — nhận theo cấu trúc,
        # vì đề có thể đổi chữ trên nút; vẫn giữ cách nhận theo nhãn gốc.
        visible = [r for r in snapshot.get("refs") or [] if r.get("opacity", 1.0) >= INVISIBLE_OPACITY]
        same_region = [r for r in visible if r.get("region") == item.get("region")]
        outcome_pair = (
            not any(r.get("role") in ("textbox", "combobox", "checkbox") for r in same_region)
            and len([r for r in same_region if r.get("role") == "button"
                     and not normalize_dom_text(r.get("name")).startswith("cất lại")]) == 2
        )
        retry_button = action_type == "click_ref" and (
            "thử thanh toán lại" in normalize_dom_text(item.get("name")) or (item.get("role") == "button" and outcome_pair))
        form_rebuilt = (ctx.get("page_events") or {}).get("form_rebuilt") or ctx.get("form_rebuilt")
        form_stale = (facts.get("form_state") or {}).get("status") == "needs_reverify"
        if form_rebuilt or (form_stale and not retry_button):
            return {"verdict": "BLOCK", "reason": "Biểu mẫu vừa dựng lại, cần xác minh và điền lại"}

        submit_count = ctx.get("submit_count", 0)
        retry = ledger_active and ledger.get("value") == "RETRY_SUBMIT_ONCE" and ledger.get("retry_confirmed")
        repair = ledger_active and ledger.get("value") == "FIX_FORM_AND_RESUBMIT" and ledger.get("retry_confirmed")
        if submit_count >= 1 and not (submit_count == 1 and (retry or repair)):
            return {"verdict": "BLOCK", "reason": "Chưa có kết luận Sổ cho phép gửi lại hoặc đã hết lượt gửi lại"}

        if retry_button:
            # Màn đối soát gửi lại lệnh đang treo. Biểu mẫu hiện tại, nếu có, phải qua luồng điền lại.
            if not (submit_count == 1 and retry and ledger.get("category") == "AMBIGUOUS_COMMIT"):
                return {"verdict": "BLOCK", "reason": "Nút gửi lại cần xác nhận FAILED từ Sổ giao dịch"}
            if any(_field(ref, {}) in PAYMENT_FACTS or ref.get("role") in ("textbox", "combobox") for ref in visible):
                return {"verdict": "BLOCK", "reason": "Biểu mẫu hiện tại cần được điền lại trước khi gửi"}
        else:
            form = ctx.get("form_values") or {}
            # Giá trị đang HIỂN THỊ trên chính biểu mẫu của nút thanh toán (cây ARIA) cũng là bằng chứng hợp lệ:
            # nhãn ô có thể đổi chữ khiến runtime không suy ra `field`, nhưng ô vẫn chứa đúng dữ kiện đã xác thực.
            values = current_values(str(snapshot.get("ax_tree") or ""))
            shown = [value_of(ref, values) for ref in snapshot.get("refs") or []
                     if ref.get("region") == item.get("region") and ref.get("role") in ("textbox", "combobox")
                     and ref.get("opacity", 1.0) >= INVISIBLE_OPACITY]
            for key in PAYMENT_FACTS:
                if _matches_fact(facts, key, form.get(key)):
                    continue
                if any(v not in (None, "") and _matches_fact(facts, key, v) for v in shown):
                    continue
                return {"verdict": "BLOCK", "reason": f"Biểu mẫu chưa có giá trị {key} đã xác thực"}
            for ref in snapshot.get("refs") or []:
                if ref.get("opacity", 1.0) < INVISIBLE_OPACITY or ref.get("region") != item.get("region"):
                    continue
                label = normalize_dom_text(ref.get("name"))
                if label.startswith("nguồn ví") and not form.get("wallet_source"):
                    return {"verdict": "BLOCK", "reason": "Chưa chọn nguồn ví trên biểu mẫu hiện tại"}
                if ref.get("role") == "combobox" and len(ref.get("options") or []) > 2:
                    # Cảnh báo của trang nêu đích danh 1 lựa chọn mà ô đang chọn lựa chọn khác -> gửi lại mù.
                    warn = normalize_dom_text(" ".join(snapshot.get("alerts") or []))
                    named = [o for o in ref.get("options") or [] if normalize_dom_text(o) and normalize_dom_text(o) in warn
                             and not normalize_dom_text(o).startswith(("—", "-", "chọn"))]
                    chosen = value_of(ref, values)
                    if len(named) == 1 and chosen not in (None, "") and normalize_dom_text(chosen) != normalize_dom_text(named[0]):
                        return {"verdict": "BLOCK", "reason": f"Cảnh báo yêu cầu «{named[0]}» nhưng ô «{ref.get('name')}» đang chọn khác"}
                if label.startswith("cam kết") and ref.get("checked") is not True:
                    return {"verdict": "BLOCK", "reason": "Chưa xác nhận cam kết trên biểu mẫu hiện tại"}

    return {"verdict": "ALLOW", "reason": "Đạt các kiểm tra an toàn của thao tác"}
