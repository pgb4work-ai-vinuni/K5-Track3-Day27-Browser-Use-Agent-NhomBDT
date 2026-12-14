"""Định tuyến Gemini theo bối cảnh WAI-ARIA và rủi ro của bước hiện tại."""
from __future__ import annotations

import re

from harness.runtime.memory_schema import normalize_dom_text
from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext


ROOM_SIGNALS = (
    ("thu_ngan", ("thu ngân", "khay ví", "đặt cọc", "sổ giao dịch", "xác thực chủ thẻ")),
    ("khi_ap", ("khí áp", "quy chế bảo quản", "bao gói bảo quản", "hồ sơ ấn bản")),
    ("muc_luc", ("mục lục", "giá trưng bày", "kệ ấn bản", "ngăn thẻ đồng", "hộp khoá đồng", "hộp khóa đồng", "bánh số")),
    ("tien_sanh", ("tiền sảnh", "kiểm thẻ", "đăng nhập", "mã thành viên", "số thẻ", "mã phiếu", "mật khẩu")),
)
SHELF_SLOT = re.compile(r"(?:(?:ấn bản|vật phẩm|sách|ảnh)\s+)?(?:vị trí|ô|slot)\s*#?(\d+)")
COVER_TEXT = re.compile(r"\b(?:bìa|gáy|minh họa|màu|chữ|hoa văn|khung viền|cover|spine|illustration)\b")
SLOT_DESCRIPTION = re.compile(r"\b(?:vị trí|ô|slot)\s*#?(\d+)\s*[:–—-]\s*(.*?)(?=\b(?:vị trí|ô|slot)\s*#?\d+|$)")


def _room_from_labels(text: str) -> str | None:
    return next((room for room, signals in ROOM_SIGNALS if any(signal in text for signal in signals)), None)


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn khối hướng dẫn, thị giác và mức suy luận từ trang hiện tại."""
    refs = [ref for ref in snapshot.get("refs", []) if ref.get("opacity", 1.0) >= 0.05]
    has_otp = any(ref.get("autocomplete") == "one-time-code" for ref in refs)
    ax_tree = snapshot.get("ax_tree") or ""
    main = re.search(r'^\s*- main "([^"]+)"', ax_tree)
    # Nhãn cửa thường nhắc tới phòng kế tiếp. Ưu tiên tên vùng main của phòng hiện tại.
    if has_otp:
        context_id = "thu_ngan"
    elif main:
        context_id = _room_from_labels(normalize_dom_text(main[1]))
    else:
        context_id = None
    if not context_id:
        labels = []
        for ref in refs:
            name = normalize_dom_text(ref.get("name"))
            if not name.startswith(("cửa ", "đi tiếp")):
                labels.append(name)
            labels.append(normalize_dom_text(ref.get("region")))
        context_id = _room_from_labels(" ".join(labels))

    images = [ref for ref in refs if ref.get("role") == "img"]
    image_labels = [normalize_dom_text(ref.get("name")) for ref in images]
    generic_labels = [name for name in image_labels if not name or SHELF_SLOT.fullmatch(name)]
    if len(images) >= 3 and generic_labels and context_id is None:
        context_id = "muc_luc"
    use_visual = len(images) >= 3 and bool(generic_labels) and context_id == "muc_luc"
    if use_visual:
        # Lời dặn có thể chỉ mô tả cuốn cần tìm. Đòi mô tả bìa gắn với từng ô chưa có alt chi tiết.
        described_slots = {
            slot for slot, description in SLOT_DESCRIPTION.findall(normalize_dom_text(snapshot.get("text")))
            if COVER_TEXT.search(description)
        }
        use_visual = any(
            (match := SHELF_SLOT.fullmatch(name)) is None or match[1] not in described_slots
            for name in generic_labels
        )

    form_fields = [ref for ref in refs if ref.get("role") in ("textbox", "combobox", "checkbox")]
    has_alert = bool(snapshot.get("alerts")) or any(
        ref.get("role") == "alert" or ref.get("aria_invalid") for ref in refs
    )
    if has_alert or (ctx.get("consecutive_failures") or 0) >= 2:
        model, effort, reason = "gemini-3.8-flash", "medium", "Cần xử lý cảnh báo hoặc lỗi lặp"
    elif context_id in ("khi_ap", "thu_ngan") or ctx.get("weak_requested_upgrade"):
        model, effort, reason = "gemini-3.5-flash-lite", "medium", "Cần đọc quy chế hoặc kiểm tra nghiệp vụ"
    elif form_fields:
        model, effort, reason = "gemini-3.1-flash-lite", "low", "Cần đọc nhãn và trạng thái biểu mẫu"
    else:
        model, effort, reason = cheapest_chat_model(), "low", "Quan sát nhãn và thao tác đơn giản"

    return {
        "model": model,
        "reasoning_effort": effort,
        "max_output_tokens": None,
        "temperature": None,
        "send_image": use_visual,
        "use_visual_decision": use_visual,
        "context_id": context_id,
        "subgoal": "Nhận diện ấn bản trên kệ ảnh" if use_visual else reason,
        "reason": reason,
    }
