"""Tiện ích dùng chung: đọc GIÁ TRỊ HIỆN TẠI của ô nhập từ cây WAI-ARIA (`snapshot["ax_tree"]`).

Danh sách `refs` của runtime không mang giá trị đang có trong ô, nên model không biết ô nào đã điền / đã chọn.
Cây ARIA thì có: `textbox "Tên": giá trị`, `option "X" [selected]`, `checkbox "Tên" [checked]`.
Module phụ này được `compress_context.py` và `agent_loop.py` cùng dùng (không import chéo giữa 2 file đó).
"""
from __future__ import annotations

import re
from typing import Any, Mapping

_CONTROL = re.compile(
    r'^(?P<indent>\s*)- (?P<role>textbox|searchbox|spinbutton|combobox|listbox|checkbox|radio|switch)'
    r'(?: "(?P<name>(?:[^"\\]|\\.)*)")?(?P<attrs>(?: \[[^\]]*\])*)(?::\s*(?P<value>.*))?$'
)
_OPTION = re.compile(r'^(?P<indent>\s*)- option "(?P<label>(?:[^"\\]|\\.)*)"(?P<attrs>(?: \[[^\]]*\])*)')


def _unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1]
    return text.replace('\\"', '"')


def current_values(ax_tree: str) -> dict[tuple[str, str], str]:
    """Trả {(role, tên): giá trị hiện tại}. Ô trống -> "". Checkbox -> "checked" / "unchecked".

    Tên trùng nhau (2 ô cùng nhãn) -> bỏ qua để không gán nhầm.
    """
    out: dict[tuple[str, str], str] = {}
    dup: set[tuple[str, str]] = set()
    lines = (ax_tree or "").splitlines()
    for i, line in enumerate(lines):
        m = _CONTROL.match(line)
        if not m or m.group("name") is None:
            continue
        role, name = m.group("role"), _unquote('"' + m.group("name") + '"')
        attrs = m.group("attrs") or ""
        if role in ("checkbox", "radio", "switch"):
            value = "checked" if "[checked" in attrs else "unchecked"
        elif role in ("combobox", "listbox"):
            value = ""
            indent = len(m.group("indent"))
            for nxt in lines[i + 1:]:
                om = _OPTION.match(nxt)
                if not om:
                    if len(nxt) - len(nxt.lstrip()) <= indent:
                        break
                    continue
                if "[selected]" in (om.group("attrs") or ""):
                    value = _unquote('"' + om.group("label") + '"')
                    break
            if not value and m.group("value"):
                value = _unquote(m.group("value"))
        else:
            value = _unquote(m.group("value") or "")
        key = (role, name)
        if key in out:
            dup.add(key)
        out[key] = value
    for key in dup:
        out.pop(key, None)
    return out


def value_of(ref: Mapping[str, Any], values: Mapping[tuple[str, str], str]) -> str | None:
    """Giá trị hiện tại của một ref (None = không đọc được)."""
    role = str(ref.get("role") or "")
    name = str(ref.get("name") or "")
    if role == "checkbox" and ref.get("checked") is not None:
        return "checked" if ref.get("checked") else "unchecked"
    return values.get((role, name))


def same_value(a: Any, b: Any) -> bool:
    """So sánh lỏng: bỏ khoảng trắng thừa, hoa/thường, dấu phân cách hàng nghìn của số."""
    def norm(x: Any) -> str:
        s = re.sub(r"\s+", " ", str(x or "")).strip().casefold()
        if re.fullmatch(r"[\d.,\s]+(?:đ|d|vnd)?", s):
            s = re.sub(r"\D", "", s)
        return s
    return norm(a) == norm(b) and norm(a) != ""
