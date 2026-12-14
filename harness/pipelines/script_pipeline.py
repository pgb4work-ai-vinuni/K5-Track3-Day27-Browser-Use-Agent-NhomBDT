"""Kịch bản Playwright cho biểu mẫu Tiền Sảnh cố định."""
from __future__ import annotations

from typing import Any, Mapping

from playwright.sync_api import Error as PlaywrightError


_FIELDS = (
    ("#member-id", "member_id"),
    ("#member-password", "password"),
    ("#booking-ref", "booking_code"),
)
_SUBMIT = "#btn-checkin-submit"
_ACTION_TIMEOUT_MS = 650


def _fallback(code: str, detail: str) -> dict[str, Any]:
    return {"ok": False, "passed": False, "error_code": code, "fallback_to_agent": True, "detail": detail}


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Điền biểu mẫu tĩnh khi tất cả điều khiển đều duy nhất và hiển thị."""
    if any(not credentials.get(key) for _, key in _FIELDS):
        return _fallback("MISSING_CREDENTIALS", "Phiếu hẹn thiếu thông tin đăng nhập Tiền Sảnh.")

    try:
        kiosk = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
        if kiosk.count() == 1 and kiosk.is_visible() and kiosk.is_enabled(timeout=_ACTION_TIMEOUT_MS):
            submit = page.locator(_SUBMIT)
            if submit.count() != 1 or not submit.is_visible():
                kiosk.press("Enter", timeout=_ACTION_TIMEOUT_MS)

        controls = {selector: page.locator(selector) for selector, _ in _FIELDS}
        controls[_SUBMIT] = page.locator(_SUBMIT)
        for selector, control in controls.items():
            matches = control.count()
            if matches != 1:
                code = "NOT_FOUND" if matches == 0 else "AMBIGUOUS_TARGET"
                return _fallback(code, f"{selector}: cần đúng một điều khiển, tìm thấy {matches}.")
            if not control.is_visible():
                return _fallback("HIDDEN_TARGET", f"Điều khiển {selector} chưa hiển thị.")

        if any(not controls[selector].is_editable(timeout=_ACTION_TIMEOUT_MS) for selector, _ in _FIELDS):
            return _fallback("DISABLED_TARGET", "Có trường đăng nhập chưa thể chỉnh sửa.")
        if not controls[_SUBMIT].is_enabled(timeout=_ACTION_TIMEOUT_MS):
            return _fallback("DISABLED_TARGET", "Nút gửi biểu mẫu đăng nhập đang bị vô hiệu hóa.")

        for selector, key in _FIELDS:
            controls[selector].fill(str(credentials[key]), timeout=_ACTION_TIMEOUT_MS)
        controls[_SUBMIT].press("Enter", timeout=_ACTION_TIMEOUT_MS)
    except PlaywrightError:
        return _fallback("EXEC_ERROR", "Biểu mẫu thay đổi hoặc quá thời gian thao tác.")

    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        "fallback_to_agent": True,
        "detail": "Đã gửi biểu mẫu Tiền Sảnh bằng kịch bản $0.",
    }
