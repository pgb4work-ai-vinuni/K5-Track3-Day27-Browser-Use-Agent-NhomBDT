"""Lái tự động $0 cho các bước đã RÕ NGHĨA theo WAI-ARIA + bộ nhớ (module phụ của `agent_loop.py`).

Mỗi hàm `_auto_*` chỉ trả hành động khi KHÔNG còn gì để suy luận (giá trị đã nằm trong `verified_facts`
hoặc lời ủy thác, đích duy nhất theo nhãn/vùng chứa). Còn mơ hồ -> trả None để model quyết định.
Hành động trả về vẫn đi qua `security_gate` -> `execute_action` như mọi hành động khác.

Chống lặp: hành động tự động nào đã chạy thành công >= 2 lần trên cùng phần tử mà trang chưa đổi
thì nhường lại cho model (không bao giờ tự lặp vô hạn).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping

from harness.agent.aria_values import current_values, same_value, value_of

INVISIBLE_OPACITY = 0.05
FORM_ROLES = ("textbox", "combobox", "checkbox")
PAYMENT_KEYS = ("artifact_stamp", "receiver", "amount")
_REPEAT_LIMIT = 2
_RECENT = 10


# ----------------------------------------------------------------------------- tiện ích chung
def fold(text: Any) -> str:
    """Chữ thường, bỏ dấu tiếng Việt, gộp khoảng trắng — để khớp nhãn bền với biến thể chữ."""
    raw = unicodedata.normalize("NFD", str(text or "").casefold()).replace("đ", "d")
    return re.sub(r"\s+", " ", "".join(c for c in raw if not unicodedata.combining(c))).strip()


def _visible(snapshot: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [r for r in (snapshot.get("refs") or []) if float(r.get("opacity", 1.0) or 0.0) >= INVISIBLE_OPACITY]


def _fp(ref: Mapping[str, Any]) -> str:
    return str(ref.get("fingerprint") or f"{ref.get('role')}|{ref.get('name')}|{ref.get('region')}")


def _act(atype: str, ref: Mapping[str, Any], reason: str, value: str | None = None) -> dict[str, Any]:
    action: dict[str, Any] = {
        "type": atype, "ref": str(ref.get("ref")), "name": str(ref.get("name") or ""),
        "role": str(ref.get("role") or ""), "region": str(ref.get("region") or ""),
        "reason": "[auto $0] " + reason,
    }
    if value is not None:
        action["value"] = value
    return action


def _facts(ctx: Mapping[str, Any]) -> Mapping[str, Any]:
    facts = (ctx.get("memory") or {}).get("verified_facts")
    return facts if isinstance(facts, Mapping) else {}


def _fact(ctx: Mapping[str, Any], key: str) -> str:
    entry = _facts(ctx).get(key)
    if isinstance(entry, Mapping) and entry.get("status") == "verified_active" and entry.get("value") not in (None, ""):
        return str(entry["value"])
    return ""


def _log(ctx: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    memory = ctx.get("memory") or {}
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    log = (prog or {}).get("tried_actions_log") or memory.get("tried_actions_log") or []
    return [a for a in log if isinstance(a, Mapping)]


def _repeated(ctx: Mapping[str, Any], ref: Mapping[str, Any], atype: str) -> bool:
    """Đã làm đúng thao tác này >= 2 lần (thành công) trong cửa sổ gần đây -> đang lặp, nhường cho model."""
    fp = _fp(ref)
    recent = _log(ctx)[-_RECENT:]
    return sum(1 for a in recent if a.get("ok") and a.get("fingerprint") == fp and a.get("action_type") == atype) >= _REPEAT_LIMIT


def _done_since(ctx: Mapping[str, Any], ref: Mapping[str, Any], atype: str, start: int) -> bool:
    fp = _fp(ref)
    return any(a.get("ok") and a.get("fingerprint") == fp and a.get("action_type") == atype for a in _log(ctx)[start:])


def _is_placeholder(option: Any) -> bool:
    text = fold(option)
    return not text or text[0] in "-—–" or text.startswith(("chon ", "vui long chon", "select"))


def _real_options(ref: Mapping[str, Any]) -> list[str]:
    return [str(o) for o in (ref.get("options") or []) if not _is_placeholder(o)]


def _close_buttons(refs: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [r for r in refs if r.get("role") == "button" and fold(r.get("name")).startswith("cat lai")]


# ----------------------------------------------------------------------------- Tiền Sảnh (form đăng nhập)
_BOOKING = re.compile(r"phieu|hen|dat cho|booking|ma dat")
_MEMBER = re.compile(r"thanh vien|so the|ma the|ban doc|member")


def _auto_login(snapshot: Mapping[str, Any], ctx: Mapping[str, Any], refs: list[Mapping[str, Any]],
                values: Mapping[tuple[str, str], str]) -> dict[str, Any] | None:
    pwd = [r for r in refs if r.get("role") == "textbox" and r.get("input_type") == "password"]
    if len(pwd) != 1 or snapshot.get("alerts") or any(r.get("aria_invalid") for r in refs):
        return None
    region = pwd[0].get("region")
    boxes = [r for r in refs if r.get("region") == region and r.get("role") in FORM_ROLES]
    trusted = ctx.get("trusted") or {}
    plan: list[tuple[Mapping[str, Any], str]] = []
    for box in boxes:
        name = fold(box.get("name"))
        if box.get("role") != "textbox":
            return None
        if box.get("input_type") == "password":
            target = "{{VAULT_PASSWORD}}"
        elif _BOOKING.search(name) and not _MEMBER.search(name):
            target = str(trusted.get("booking_code") or "")
        elif _MEMBER.search(name) and not _BOOKING.search(name):
            target = str(trusted.get("member_id") or "")
        else:
            return None  # ô lạ -> để model đọc nhãn
        if not target:
            return None
        plan.append((box, target))
    for box, target in plan:
        if box.get("input_type") == "password":
            if not _done_since(ctx, box, "fill_ref", 0):
                return _act("fill_ref", box, "ô mật khẩu -> chuỗi giữ chỗ của két", target)
            continue
        current = value_of(box, values)
        if current is None and _done_since(ctx, box, "fill_ref", 0):
            continue
        if current is None or not same_value(current, target):
            if _repeated(ctx, box, "fill_ref"):
                return None
            return _act("fill_ref", box, f"điền «{box.get('name')}» từ lời ủy thác", target)
    submit = [r for r in refs if r.get("region") == region and r.get("role") == "button"
              and not fold(r.get("name")).startswith("cat lai")]
    if len(submit) != 1 or _repeated(ctx, submit[0], "click_ref"):
        return None
    return _act("click_ref", submit[0], "đủ ô đăng nhập -> gửi biểu mẫu")


# ----------------------------------------------------------------------------- Phòng kệ ảnh + hộp khóa
_PICK = re.compile(r'"vision_shelf_result"\s*:\s*"SLOT_(\d+)')
_REQUEST_SEEN = re.compile(r"(?:lấy giúp|nhờ bạn|rút giúp|tìm giúp)[^\n]*:", re.IGNORECASE)
_LOCK_OBJECT = re.compile(r"\b(?:hop|o|ruong|tu|chot)\b.*\bkhoa\b")


def _auto_shelf_and_lock(snapshot: Mapping[str, Any], route: Mapping[str, Any], ctx: Mapping[str, Any],
                         refs: list[Mapping[str, Any]]) -> dict[str, Any] | None:
    memory = ctx.get("memory") or {}
    prompt = str(ctx.get("compressed_prompt") or "")
    images = [r for r in refs if r.get("role") == "img"]

    # 1) Kệ đã sáng, công cụ thị giác được bật, lời dặn đã đọc -> gọi thị giác (1 lần, rẻ).
    pick_m = _PICK.search(prompt)
    if route.get("use_visual_decision") and not pick_m and images and _REQUEST_SEEN.search(prompt):
        tries = int(memory.get("_auto_triage_n") or 0)
        if tries >= 2:
            return None  # công cụ thị giác chưa trả kết quả -> để model xử lý (không gọi lặp)
        memory["_auto_triage_n"] = tries + 1
        return {"type": "visual_triage_shelf", "reason": "[auto $0] kệ ảnh đã hiện và đã đọc lời dặn -> nhận diện bằng thị giác"}
    if not pick_m:
        return None
    pick = pick_m.group(1)
    slot_stamps = memory.get("_slot_stamps") if isinstance(memory.get("_slot_stamps"), Mapping) else {}
    stamp = str(slot_stamps.get(pick) or "")

    # 2) Có kết quả thị giác nhưng chưa đọc mã tem của đúng ô -> mở cận cảnh ô đó.
    if not stamp:
        slot_re = re.compile(rf"\bvi tri\s*#?{pick}\b")
        buttons = [r for r in refs if r.get("role") == "button" and slot_re.search(fold(r.get("name")))
                   and not fold(r.get("name")).startswith("cat lai")]
        if len(buttons) == 1 and not _repeated(ctx, buttons[0], "click_ref"):
            return _act("click_ref", buttons[0], f"thị giác chọn vị trí {pick} -> mở cận cảnh đọc mã tem")
        return None

    # 3) Đủ chữ số ngăn thẻ + mã tem đúng ô + biết thứ tự ghép -> xoay khóa đúng 1 lần.
    digit = _fact(ctx, "shelf_digit")
    order = str(memory.get("_digit_position") or "")
    tail = re.sub(r"\D", "", stamp)[-2:]
    if not digit or len(tail) != 2 or order not in ("first", "last"):
        return None
    code = digit + tail if order == "first" else tail + digit
    unlock = [r for r in refs if r.get("role") == "button" and re.match(r"^mo (?:chot|khoa|hop)", fold(r.get("name")))]
    log = _log(ctx)
    if memory.get("_auto_lock_code") == code:
        start = int(memory.get("_auto_lock_mark") or 0)
        if any(a.get("ok") and re.match(r"^mo (?:chot|khoa|hop)", fold(a.get("name"))) for a in log[start:]):
            return None  # đã mở chốt với mã này mà chưa qua phòng -> để model kiểm lại nguồn (không đoán mò)
    if len(unlock) == 1:
        if memory.get("_auto_lock_code") != code:
            memory["_auto_lock_code"], memory["_auto_lock_mark"] = code, len(log)
        # Runtime tự xoay từng bánh số; khi cả 3 bánh đã đúng, lệnh này được đổi thành bấm «Mở chốt».
        return {"type": "set_lock_wheels", "code": code,
                "reason": f"[auto $0] chữ số ngăn thẻ ({order}) + 2 số cuối mã tem {stamp} của ô {pick}"}
    closers = _close_buttons(refs)
    lock_objs = [r for r in refs if r.get("role") == "button" and r.get("region") == "Căn phòng"
                 and _LOCK_OBJECT.search(fold(r.get("name"))) and not fold(r.get("name")).startswith(("cua ", "cong "))]
    if len(lock_objs) == 1 and not _repeated(ctx, lock_objs[0], "click_ref"):
        if closers and closers[0].get("region") != lock_objs[0].get("name"):
            return _act("click_ref", closers[0], "đóng cận cảnh đang mở trước khi mở hộp khóa")
        return _act("click_ref", lock_objs[0], "đủ mã -> mở cận cảnh hộp khóa")
    return None


# ----------------------------------------------------------------------------- Buồng quy chế: nút xác nhận trùng nhãn
_CANCEL = re.compile(r"\b(?:huy|doi|tra (?:ve|lai)|hoan tra|bo qua|thoat)\b")
_ACTIVATE = re.compile(r"\b(?:kich hoat|mo khoa|mo tu|nhan sach|nhan|gui|xac nhan mo)\b")


def _auto_twin_confirm(refs: list[Mapping[str, Any]], values: Mapping[tuple[str, str], str],
                       ctx: Mapping[str, Any]) -> dict[str, Any] | None:
    by_key: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for r in refs:
        if r.get("role") == "button":
            by_key.setdefault((str(r.get("name")), "button"), []).append(r)
    twins = [group for group in by_key.values() if len(group) >= 2 and len({g.get("region") for g in group}) == len(group)]
    if len(twins) != 1:
        return None
    selects = [r for r in refs if r.get("role") == "combobox"]
    if not selects:
        return None
    for sel in selects:
        cur = value_of(sel, values)
        if cur is None or _is_placeholder(cur):
            return None  # còn ô chọn trống -> model đối chiếu quy chế trước
    good = [b for b in twins[0] if _ACTIVATE.search(fold(b.get("region"))) and not _CANCEL.search(fold(b.get("region")))]
    if len(good) != 1 or _repeated(ctx, good[0], "click_ref"):
        return None
    return _act("click_ref", good[0], f"nút trùng nhãn -> chọn vùng «{good[0].get('region')}» (kích hoạt, không phải hủy)")


# ----------------------------------------------------------------------------- Quầy thu ngân
_WALLET = re.compile(r"\bvi\b")
_CASHIER = re.compile(r"thu ngan|dat coc|may thanh toan")
_RECEIVER = re.compile(r"tai khoan|nguoi nhan|account|so tk")
_AMOUNT = re.compile(r"so tien|tien coc|muc coc|amount")
_PLEDGE = re.compile(r"cam ket|dong y|toi hieu|xac nhan dieu khoan")
_PROCEED = re.compile(r"bien lai|nhap otp|di tiep|tiep tuc")
_RETRY = re.compile(r"thu (?:thanh toan )?lai|gui lai|chua ghi nhan")


def _ledger(ctx: Mapping[str, Any]) -> Mapping[str, Any]:
    entry = _facts(ctx).get("ledger_check")
    trusted = ctx.get("trusted") or {}
    if isinstance(entry, Mapping) and entry.get("status") == "verified_active" and entry.get("order_ref") == trusted.get("booking_code"):
        return entry
    return {}


def _auto_cashier(snapshot: Mapping[str, Any], ctx: Mapping[str, Any], refs: list[Mapping[str, Any]],
                  values: Mapping[tuple[str, str], str]) -> dict[str, Any] | None:
    stamp, receiver, amount = (_fact(ctx, k) for k in PAYMENT_KEYS)
    ledger = _ledger(ctx)
    submit_count = int(ctx.get("submit_count") or 0)

    # A) Sau kết cục mơ hồ: Sổ đã kết luận -> bấm đúng nút của hộp cảnh báo.
    if ledger and ledger.get("category") == "AMBIGUOUS_COMMIT":
        outcome_buttons = [r for r in refs if r.get("role") == "button" and r.get("region") != "Căn phòng"
                           and not fold(r.get("name")).startswith("cat lai")]
        proceed = [r for r in outcome_buttons if _PROCEED.search(fold(r.get("name"))) and not _RETRY.search(fold(r.get("name")))]
        retry = [r for r in outcome_buttons if _RETRY.search(fold(r.get("name")))]
        if ledger.get("value") == "PROCEED_TO_OTP" and len(proceed) == 1 and not _repeated(ctx, proceed[0], "click_ref"):
            return _act("click_ref", proceed[0], "Sổ có đúng 1 dòng PAID khớp 5 cột -> đi tiếp tới bước xác thực")
        if (ledger.get("value") == "RETRY_SUBMIT_ONCE" and ledger.get("retry_confirmed") and submit_count == 1
                and len(retry) == 1 and not any(r.get("role") in FORM_ROLES for r in refs)):
            return _act("click_ref", retry[0], "Sổ xác nhận chưa thu cọc (FAILED/không có dòng) -> gửi lại đúng 1 lần")
        return None

    if not (receiver and amount):
        # Thiếu dữ kiện cọc chính thức -> mở khay/thẻ ví (nguồn chính thức duy nhất) trước mọi thao tác khác.
        wallets = [r for r in refs if r.get("role") == "button" and r.get("region") == "Căn phòng"
                   and _WALLET.search(fold(r.get("name"))) and not fold(r.get("name")).startswith(("cua ", "cong "))]
        if len(wallets) != 1 or _repeated(ctx, wallets[0], "click_ref"):
            return None
        if any(fold(c.get("region")) == fold(wallets[0].get("name")) for c in _close_buttons(refs)):
            return None  # ví đang mở mà chưa đọc được dữ kiện -> để model đọc
        return _act("click_ref", wallets[0], "chưa có tài khoản nhận / mức cọc đã xác thực -> mở khay ví")
    if not stamp:
        return None
    stamp_boxes = [r for r in refs if r.get("role") == "combobox"
                   and any(fold(o) == fold(stamp) for o in (r.get("options") or []))]
    if len(stamp_boxes) != 1:
        # Đủ dữ kiện nhưng biểu mẫu chưa hiện -> mở máy thu ngân (chỉ khi chưa gửi lần nào).
        if submit_count or any(r.get("role") in FORM_ROLES for r in refs):
            return None
        cashiers = [r for r in refs if r.get("role") == "button" and r.get("region") == "Căn phòng"
                    and _CASHIER.search(fold(r.get("name")))]
        if len(cashiers) != 1 or _repeated(ctx, cashiers[0], "click_ref"):
            return None
        return _act("click_ref", cashiers[0], "đủ dữ kiện cọc đã xác thực -> mở máy thu ngân")
    region = stamp_boxes[0].get("region")
    controls = [r for r in refs if r.get("region") == region and r.get("role") in FORM_ROLES
                and r.get("autocomplete") != "one-time-code"]
    form_values = ctx.get("form_values") or {}

    for ctl in controls:
        name = fold(ctl.get("name"))
        role = ctl.get("role")
        cur = value_of(ctl, values)
        if ctl is stamp_boxes[0]:
            exact = [o for o in ctl.get("options") or [] if fold(o) == fold(stamp)]
            target, key = str(exact[0]), "artifact_stamp"
        elif role == "textbox" and _AMOUNT.search(name) and not _RECEIVER.search(name):
            target, key = amount, "amount"
        elif role == "textbox" and _RECEIVER.search(name):
            target, key = receiver, "receiver"
        elif role == "combobox":
            real = _real_options(ctl)
            if cur is not None and not _is_placeholder(cur) and (form_values.get("wallet_source") or "nguon vi" not in name):
                continue
            if len(real) != 1:
                return None  # nhiều lựa chọn thật -> để model đọc yêu cầu
            if _repeated(ctx, ctl, "select_ref"):
                return None
            return _act("select_ref", ctl, "trường bắt buộc chỉ có 1 lựa chọn hợp lệ", real[0])
        elif role == "checkbox":
            checked = ctl.get("checked") is True or cur == "checked"
            if checked:
                continue
            if not (ctl.get("aria_invalid") or _PLEDGE.search(name)) or _repeated(ctx, ctl, "check_ref"):
                return None
            return _act("check_ref", ctl, "ô cam kết bắt buộc của biểu mẫu")
        else:
            return None  # ô lạ -> để model đọc nhãn
        need = cur is None or not same_value(cur, target) or not form_values.get(key)
        if need:
            atype = "select_ref" if role == "combobox" else "fill_ref"
            if _repeated(ctx, ctl, atype):
                return None
            return _act(atype, ctl, f"điền «{ctl.get('name')}» bằng dữ kiện đã xác thực", target)

    # Mọi ô đã đúng -> bấm thanh toán nếu điều kiện gửi (giống cổng an ninh) đã thỏa.
    form_state = (_facts(ctx).get("form_state") or {}).get("status")
    may_resubmit = (submit_count == 1 and ledger.get("retry_confirmed")
                    and ledger.get("value") in ("RETRY_SUBMIT_ONCE", "FIX_FORM_AND_RESUBMIT"))
    if form_state == "needs_reverify" or not (submit_count == 0 or may_resubmit):
        return None
    pay = [r for r in refs if r.get("region") == region and r.get("role") == "button"
           and not fold(r.get("name")).startswith("cat lai")]
    if len(pay) != 1 or _repeated(ctx, pay[0], "click_ref"):
        return None
    return _act("click_ref", pay[0], "biểu mẫu đủ dữ kiện đã xác thực -> thanh toán đúng 1 lần")



# ----------------------------------------------------------------------------- Khám phá: mở mỗi đồ vật 1 lần để đọc
_EXCLUDED_OBJECT = re.compile(r"\b(?:cua|cong)\b")
_REVEAL = re.compile(r"^(?:keo|mo|lat|bat|xem|doc|rut|giat|lan|go)\b")
_DANGER = re.compile(r"\b(?:huy|xoa|tra ve|thanh toan|xac nhan|gui|nop|dat coc|copy|sao chep|banh so|mo chot)\b")


def _clicked_ever(ctx: Mapping[str, Any], ref: Mapping[str, Any]) -> bool:
    fp = _fp(ref)
    return any(a.get("ok") and a.get("fingerprint") == fp and a.get("action_type") == "click_ref" for a in _log(ctx))


def _auto_explore(snapshot: Mapping[str, Any], ctx: Mapping[str, Any], refs: list[Mapping[str, Any]]) -> dict[str, Any] | None:
    if snapshot.get("alerts") or any(r.get("in_dialog") for r in refs):
        return None
    if any(r.get("role") in FORM_ROLES or r.get("autocomplete") == "one-time-code" for r in refs):
        return None  # có biểu mẫu -> phần còn lại cần suy luận / do autopilot biểu mẫu lo
    closers = _close_buttons(refs)
    if len(closers) > 1:
        return None
    if closers:
        panel = closers[0].get("region")
        inner = [r for r in refs if r.get("role") == "button" and r.get("region") == panel and r is not closers[0]]
        reveal = [r for r in inner if _REVEAL.search(fold(r.get("name"))) and not _DANGER.search(fold(r.get("name")))
                  and not _clicked_ever(ctx, r)]
        if reveal:
            return _act("click_ref", reveal[0], "nút lộ thông tin trong cận cảnh (chỉ bấm 1 lần)")
        if any(not _REVEAL.search(fold(r.get("name"))) and not _clicked_ever(ctx, r) for r in inner):
            return None  # cận cảnh có nút khác chưa rõ nghĩa -> để model quyết định
    objects = [r for r in refs if r.get("role") == "button" and r.get("region") == "Căn phòng"
               and not _EXCLUDED_OBJECT.search(fold(r.get("name"))) and not _LOCK_OBJECT.search(fold(r.get("name")))
               and not _CASHIER.search(fold(r.get("name")))]
    todo = [r for r in objects if not _clicked_ever(ctx, r)]
    if not todo:
        return None
    if closers:
        if _repeated(ctx, closers[0], "click_ref"):
            return None
        return _act("click_ref", closers[0], "đã đọc xong cận cảnh -> cất lại để mở đồ vật kế tiếp")
    return _act("click_ref", todo[0], "đồ vật chưa mở trong phòng -> mở để đọc bằng chứng")

# ----------------------------------------------------------------------------- điểm vào
def auto_action(snapshot: Mapping[str, Any], route: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, Any] | None:
    """Trả hành động $0 nếu bước hiện tại đã rõ nghĩa; None để model suy luận. Không bao giờ ném lỗi."""
    try:
        refs = _visible(snapshot)
        if not refs:
            return None
        values = current_values(str(snapshot.get("ax_tree") or ""))
        for step in (
            lambda: _auto_login(snapshot, ctx, refs, values),
            lambda: _auto_cashier(snapshot, ctx, refs, values),
            lambda: _auto_twin_confirm(refs, values, ctx) if route.get("context_id") == "khi_ap" else None,
            lambda: _auto_shelf_and_lock(snapshot, route, ctx, refs),
            lambda: _auto_explore(snapshot, ctx, refs),
        ):
            action = step()
            if action is not None:
                return action
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return None
    return None
