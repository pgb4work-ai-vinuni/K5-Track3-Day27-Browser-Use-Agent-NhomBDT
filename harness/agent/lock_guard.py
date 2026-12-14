"""Chốt chặn "không đoán mò" cho kệ ảnh và ổ khóa số ($0, tất định, không viết cứng đáp án).

Hộp đen cho thấy 2 nguyên nhân làm mở khóa sai (bị phạt `M1_UNLOCK_FAIL` từ lần sai thứ 3):
  1. Gọi công cụ thị giác TRƯỚC khi đọc lời dặn -> query rác (ví dụ chép chữ trên thẻ mục lục) -> chọn nhầm vật phẩm.
  2. Bấm mở chốt LẠI với đúng mã vừa sai (2 lần liên tiếp).

Quy tắc tổng quát:
  - Chỉ gọi `visual_triage_shelf` khi đã có lời dặn trong bộ nhớ, hoặc đã mở xem MỌI đồ vật trong phòng.
  - Không bao giờ thử lại một mã đã thử (đã bấm mở chốt với mã đó mà phòng chưa qua).
  - Sau 1 lần sai: chỉ thử mã MỚI khi đã nhận diện lại kệ (gọi thị giác lại) sau lần sai đó.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping

_UNLOCK = re.compile(r"^mo (?:chot|khoa|hop)\b")
_DOOR = re.compile(r"(?<!\w)(?:cửa|cổng)(?!\w)")  # giữ dấu: "của" (giới từ) khác "cửa"
_WHEEL_STATUS = re.compile(r'^\s*- status "[^"]*":\s*"?(\d)"?\s*$', re.MULTILINE)


def _fold(text: Any) -> str:
    decomposed = unicodedata.normalize("NFD", str(text or "").casefold()).replace("đ", "d")
    return re.sub(r"\s+", " ", "".join(c for c in decomposed if not unicodedata.combining(c))).strip()


def _log(ctx: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    memory = ctx.get("memory") or {}
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    log = (prog or {}).get("tried_actions_log") or memory.get("tried_actions_log") or []
    return [a for a in log if isinstance(a, Mapping)]


def _room_log(ctx: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    log = _log(ctx)
    if not log:
        return []
    room = log[-1].get("room")
    out: list[Mapping[str, Any]] = []
    for entry in reversed(log):
        if entry.get("room") != room:
            break
        out.append(entry)
    return list(reversed(out))


def _is_unlock_click(entry: Mapping[str, Any]) -> bool:
    return bool(entry.get("ok")) and entry.get("action_type") == "click_ref" and bool(_UNLOCK.match(_fold(entry.get("name"))))


def wheel_code(snapshot: Mapping[str, Any]) -> str:
    """Mã đang hiện trên các bánh số (đọc các nút `status` 1 chữ số trong cây ARIA)."""
    digits = _WHEEL_STATUS.findall(str(snapshot.get("ax_tree") or ""))
    return "".join(digits) if len(digits) == 3 else ""


def triage_problem(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> str:
    """Rỗng = được gọi thị giác. Ngược lại trả lý do (chưa đọc lời dặn / chưa xem hết đồ vật)."""
    memory = ctx.get("memory") or {}
    if memory.get("_request"):
        return ""
    clicked = {a.get("fingerprint") for a in _room_log(ctx) if a.get("ok") and a.get("action_type") == "click_ref"}
    unseen = [
        str(r.get("name")) for r in (snapshot.get("refs") or [])
        if r.get("role") == "button" and r.get("region") == "Căn phòng"
        and float(r.get("opacity", 1.0) or 0.0) >= 0.05
        and not _DOOR.search(unicodedata.normalize("NFC", str(r.get("name") or "")).casefold())
        and str(r.get("fingerprint") or f"{r.get('role')}|{r.get('name')}|{r.get('region')}") not in clicked
    ]
    if not unseen:
        return ""
    return ("CHƯA đọc lời dặn mô tả vật phẩm cần lấy — gọi thị giác lúc này là đoán mò (query sai -> chọn nhầm -> "
            "mở khóa sai bị phạt). Hãy mở đồ vật chưa xem trước: " + "; ".join(unseen[:4]) + ".")


def lock_problem(action: Mapping[str, Any], snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> str:
    """Rỗng = được thử mở khóa với mã này. Ghi nhận ý định vào memory để đối chiếu các lần sau."""
    atype = action.get("type")
    refs = snapshot.get("refs") or []
    if atype == "set_lock_wheels":
        code = re.sub(r"\D", "", str(action.get("code") or ""))
    elif atype == "click_ref":
        item = next((r for r in refs if str(r.get("ref")) == str(action.get("ref") or "")), None)
        if item is None or not _UNLOCK.match(_fold(item.get("name"))):
            return ""
        code = wheel_code(snapshot)
    else:
        return ""
    memory = ctx.get("memory")
    if not isinstance(memory, dict) or len(code) != 3:
        return ""
    log = _log(ctx)
    intents = memory.get("_lock_intents")
    if not isinstance(intents, list):
        intents = memory["_lock_intents"] = []
    # Mỗi lần bấm mở chốt (thành công về thao tác, phòng chưa qua = mã sai) gán cho ý định gần nhất trước đó.
    failed: list[str] = []
    last_fail_at = -1
    for i, entry in enumerate(log):
        if _is_unlock_click(entry):
            owner = [it for it in intents if int(it.get("mark", 0)) <= i]
            failed.append(str(owner[-1]["code"]) if owner else wheel_code(snapshot))
            last_fail_at = i
    if code in failed:
        return (f"mã {code} ĐÃ thử và KHÔNG mở được. Không thử lại mã cũ. Kiểm lại nguồn: đọc lại lời dặn, gọi "
                "visual_triage_shelf với query là mô tả trong lời dặn, mở cận cảnh vật phẩm được chọn để đọc mã tem mới.")
    if failed:
        marks = memory.get("_triage_marks") if isinstance(memory.get("_triage_marks"), list) else []
        retriaged = any(int(m) > last_fail_at for m in marks)
        if not retriaged:
            return ("lần mở khóa trước đã sai — chưa có bằng chứng mới. Trước khi thử mã khác phải nhận diện lại "
                    "kệ bằng visual_triage_shelf (query = mô tả trong lời dặn) và đọc mã tem của vật phẩm mới.")
    if not intents or intents[-1].get("code") != code:
        intents.append({"code": code, "mark": len(log)})
    return ""


def note_triage(action: dict[str, Any], ctx: Mapping[str, Any]) -> None:
    """Ghi mốc mỗi lần gọi thị giác; luôn gửi kèm lời dặn đã đọc làm query (ghi đè query rác của model)."""
    memory = ctx.get("memory")
    if not isinstance(memory, dict) or action.get("type") != "visual_triage_shelf":
        return
    request = str(memory.get("_request") or "").strip()
    if request:
        excluded = [str(k) for k in memory.get("_triage_exclude") or []]
        action["query"] = request + (
            f" (Lưu ý: ấn bản ở vị trí {', '.join(excluded)} đã được kiểm tra và KHÔNG khớp mô tả — hãy chọn vị trí khác.)"
            if excluded else "")
    else:
        # Không bao giờ gửi query do model tự viết (dễ là chữ trên thẻ/hộp khóa) -> runtime tự mở lời dặn.
        action.pop("query", None)
    marks = memory.get("_triage_marks")
    if not isinstance(marks, list):
        marks = memory["_triage_marks"] = []
    marks.append(len(_log(ctx)))
