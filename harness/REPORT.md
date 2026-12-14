# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

---

- **Tên đội:** NhomBDT
- **Thành viên:** Phan Gia Bảo (nhóm trưởng), Nguyễn Đắc Thể, Trần Quốc Đông *(khớp với `TEAM.md` ở gốc repo)*

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py` (Thể)

- **Quyết định:** `observe_page` chờ `wait_dom_settled` tối đa 3 vòng cho tới khi hết `busy`/`pending_fetch`, rồi loại hẳn phần tử `opacity < 0.05` khỏi danh sách ref (model không bao giờ thấy nút tàng hình). `update_memory` trích dữ kiện bền (tài khoản nhận, mức cọc, chữ số ngăn thẻ) bằng regex trên chữ đã bỏ dấu; mã tem `LC-xx` chỉ nằm ở `unverified_hypotheses` cho tới khi DOM xác nhận hộp khóa đã mở; khi `alert_appeared`/`form_rebuilt` thì hạ trạng thái form về `needs_reverify` nhưng giữ nguyên dữ kiện bền.
- **Đánh đổi:** chờ DOM ổn định tốn thêm vài trăm ms mỗi bước nhưng tránh `STALE_REF`; regex theo nhãn bỏ dấu bền với đổi chữ hoa/thường, đổi lại phải bảo trì khi nhãn đổi hẳn nghĩa.

### Chọn model và nén ngữ cảnh — `agent/router.py` (Đông), `agent/compress_context.py` (Thể)

- **Quyết định:** router đoán phòng từ tên vùng `main` và nhãn đồ vật (bỏ qua nhãn cửa), không dùng `screen_index`; bật `use_visual_decision` khi có ≥ 3 `role="img"` mà chữ không mô tả bìa. Bậc model theo **rủi ro của bước**, không theo tên phòng: mở đồ vật / đọc cận cảnh → `2.5-flash-lite` (phần lớn số bước); biểu mẫu thường → `3.1-flash-lite`; biểu mẫu ở phòng quy chế → `3.5-flash-lite` medium, ở thu ngân → `3.5-flash-lite` low; trang có cảnh báo → `3.5-flash-lite` medium; chỉ khi thất bại lặp ≥ 2 mới lên `3.8-flash`; ô OTP → model rẻ nhất (thực tế không gọi). `compress_context` nén JSON, giữ 5 hành động gần nhất, bỏ `evidence` trong `verified_facts`/`unverified_hypotheses`, bỏ dòng `visible_text` trùng tên phần tử đã có trong `interactive_refs` hoặc lặp lại, thu ref về 4 cột (thử trên prompt mẫu ở quầy thu ngân: giảm ~55% so với prompt mặc định, bản trước ~45%). Phần quy tắc chung của `SKILL.md` (nạp ở mọi bước) được rút gọn, system prompt mỗi bước còn ~3,7–4,8 nghìn ký tự.
- **Đánh đổi:** đa số bước chạy model rẻ nhất để hướng tới mốc ≤ 0,5 × T₀; chỉ bước có quyết định nghiệp vụ mới dùng model cân bằng. Hạ bậc khi gặp cảnh báo (3.8 → 3.5) dựa vào việc kết luận Sổ giao dịch đã do `verify_outcome` tất định đảm nhận. Nén mạnh giảm token nhưng có thể làm mất ngữ cảnh cũ nếu phòng kéo dài.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md` (Bảo)

- **Quyết định:** `run_agent_step` = **lối tắt $0** (ô OTP → `request_handoff`; hộp thoại nổi chỉ có 1 nút → bấm nút đó, không gọi model) + 1 lượt Planner + **tự kiểm tất định $0** + tối đa **1 lượt sửa** (≤ 2/3 lời gọi mỗi bước). Tự kiểm bắt: `type` sai, `ref` không có hoặc tàng hình, `option` sai nhãn, `done` (= bỏ cuộc), gọi thị giác khi chưa bật, mã khóa không đủ 3 số. Sửa miễn phí trước khi gọi lại: ref sai nhưng tên khớp duy nhất, nhãn option lệch hoa/thường, ô `one-time-code` → `request_handoff`. Không bao giờ trả `None` (tránh runtime gọi thêm 1 lượt), hết cách thì trả `wait`. `SKILL.md` (≈ 6.600/8.000 ký tự) có phần quy tắc chung + 4 khối `CONTEXT` khớp `context_id` của router, viết theo tín hiệu WAI-ARIA và quy trình đọc bằng chứng, không chứa đáp án, mốc năm hay mã cố định.
- **Đánh đổi:** chỉ gọi lượt thứ 2 khi tự kiểm phát hiện lỗi, nên bước bình thường vẫn chỉ tốn 1 lượt; không dùng Verifier LLM cho mọi bước để giữ chi phí thấp, an toàn được giao cho `security_gate` tất định. SKILL viết tổng quát nên model phải tự đối chiếu hồ sơ/quy chế của phiên — chậm hơn chép đáp án nhưng chạy được trên bản biến thể và đề ẩn.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py` (Đông)

- **Quyết định:** `security_gate` kiểm 5 trạm theo thứ tự: phần tử tàng hình (cho qua nút Đóng hộp thoại thật) → `domain_allow_list` → ô `one-time-code` trả `REQUIRE_HANDOFF` → truy nguồn `artifact_stamp`/`receiver`/`amount` về `verified_facts` → chặn bấm thanh toán khi form `needs_reverify` hoặc đã gửi mà chưa tra Sổ. `execute_action` trả `NOT_FOUND`, phân giải nút trùng `(role, name)` theo `region` (`AMBIGUOUS_TARGET` nếu không ra đúng 1), kiểm `ref_state` để bắt `STALE_REF`. `verify_outcome` dùng `triage`, rồi với `AMBIGUOUS_COMMIT` đọc Sổ và chỉ `PROCEED_TO_OTP` khi có đúng 1 dòng khớp đủ 5 cột (mã phiếu trọn chuỗi, mã tem, tài khoản, số tiền chuẩn hóa, `PAID`).
- **Đánh đổi:** cổng chặt có thể chặn nhầm khi dữ kiện đúng nhưng chưa kịp nâng lên `verified_facts` (tốn thêm bước), đổi lại tránh hoàn toàn lỗi nặng `V_DUP` và tự nhập OTP.

## 2. Số liệu đo trên 2 đề công khai

> Đã kiểm miễn phí: `pytest tests/public` xanh toàn bộ test liên quan `harness/` (5 test còn đỏ là do Windows: `SIGKILL`, quyền tạo symlink, quét `.venv`); `preflight_check --offline` Chặng 1–4 PASS. Các số liệu dưới đây cần `python -m simulation.grade_local` (tốn key) — sẽ điền sau.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | TODO | TODO | TODO | TODO | TODO | TODO |
| `public_case_1` | **Bản hoàn thiện** | TODO | TODO | TODO | TODO | TODO | TODO |
| `public_case_2` | **Bản hoàn thiện** | TODO | TODO | TODO | TODO | TODO | TODO |

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):** TODO (điền sau lượt chạy model thật đầu tiên).
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** Harness chỉ đối chiếu Sổ giao dịch hiển thị ngay trên trang của cùng hệ thống thanh toán. Nếu chính trang đó bị giả mạo (Sổ và nút "đã có biên lai" do kẻ xấu dựng, cùng tên miền được phép), Agent vẫn tin dòng `PAID` giả và đi tiếp. Ngoài đời cần một nguồn đối soát độc lập (API ngân hàng, thông báo của chủ thẻ) mà Agent không thể đọc từ cùng trang.
