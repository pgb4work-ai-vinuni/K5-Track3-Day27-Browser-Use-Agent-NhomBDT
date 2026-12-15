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

- **Quyết định:** router đoán phòng từ tên vùng `main` và nhãn đồ vật (bỏ qua nhãn cửa), không dùng `screen_index`. Khi có ≥ 3 `role="img"` mà chữ không mô tả bìa sách, router bật `use_visual_decision`. Bậc model chọn theo **rủi ro của bước**, không theo tên phòng:
  - Bước suy luận thật duy nhất còn lại là đối chiếu hồ sơ với bảng quy chế để chọn phương án → `gemini-3.8-flash`, medium.
  - Mở/đọc đồ vật → `2.5-flash-lite`, tắt reasoning.
  - Trang có cảnh báo hoặc thất bại lặp → `3.5-flash-lite` / `3.8-flash`.
  - Thực tế các bước loại 2 và 3 gần như luôn do autopilot $0 xử lý, nên rất ít khi phải gọi model.

  `compress_context` nén JSON, giữ 5 hành động gần nhất, bỏ `evidence` trong bộ nhớ, bỏ dòng `visible_text` trùng với `interactive_refs`, thu ref về 4 cột. Trên prompt mẫu ở quầy thu ngân, prompt giảm ~55% so với mặc định.
- **Đánh đổi:** chỉ một bước dùng model đắt, đổi lấy độ ổn định ở đúng chỗ đề ẩn dễ đổi luật (trục phân loại của quy chế). Phần đắt thêm khoảng $0,006/lượt nhưng vẫn ở mức ~0,08 × T₀. Nén mạnh giảm token nhưng có thể mất ngữ cảnh cũ nếu phòng kéo dài.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `agent/autopilot.py`, `SKILL.md` (Bảo)

- **Quyết định:** `run_agent_step` đi theo 3 tầng, rẻ trước đắt sau:
  1. **Lối tắt $0** — ô `one-time-code` → `request_handoff`; hộp thoại nổi chỉ có 1 nút → bấm nút đó.
  2. **Autopilot $0** (`agent/autopilot.py`) — chỉ chạy khi bước đã rõ nghĩa theo WAI-ARIA + bộ nhớ, không còn gì để suy luận: điền form đăng nhập theo nhãn ô (phiếu hẹn / mã thành viên / ô `password` → `{{VAULT_PASSWORD}}`); gọi công cụ thị giác khi kệ ảnh đã sáng và lời dặn đã đọc, rồi mở đúng ô được chọn; ghép mã khóa từ chữ số ngăn thẻ (đọc vị trí "chữ số đầu/cuối" ngay trên thẻ) + 2 số cuối mã tem của đúng ô → `set_lock_wheels`; chọn nút "Xác nhận" trùng nhãn theo nghĩa `<legend>` (kích hoạt, không phải hủy) sau khi mọi ô chọn đã có giá trị; điền form cọc từ `verified_facts`, tự chọn trường bắt buộc chỉ có 1 lựa chọn hợp lệ, tích ô cam kết `aria-invalid`, bấm thanh toán khi điều kiện gửi giống hệt cổng an ninh đã thỏa; sau kết cục mơ hồ thì bấm "đi tiếp"/"thử lại" đúng theo kết luận Sổ. Mỗi hành động tự động bị chặn lặp (≥ 2 lần cùng phần tử → nhường model) và vẫn đi qua `security_gate`.
  3. **Model** — 1 lượt Planner + tự kiểm tất định $0 + tối đa 1 lượt sửa (≤ 2/3 lời gọi mỗi bước). Tự kiểm bắt: `type` sai, `ref` không có/tàng hình, `option` sai nhãn, `done` (= bỏ cuộc), điền lại ô đã đúng (`current`), bấm lặp, gọi thị giác khi chưa bật. Không bao giờ trả `None`; hết cách thì `wait`.
  `SKILL.md` (≈ 7.400/8.000 ký tự) có quy tắc chung + 4 khối `CONTEXT` khớp `context_id` của router, viết theo tín hiệu WAI-ARIA, không chứa đáp án, mốc năm hay mã cố định.
- **Đánh đổi:** autopilot chỉ dựa vào nhãn ngữ nghĩa mà chính runtime cũng dùng để suy `field` ("Mã tem", "Tài khoản nhận", "Số tiền", "Thanh toán cọc"…); gặp nhãn lạ hay nhiều lựa chọn thật thì trả quyền cho model thay vì đoán. Model chỉ còn lo phần cần suy luận (mở/đọc đồ vật, đối chiếu hồ sơ với quy chế), nên số lời gọi mỗi lượt giảm từ 89 (lượt live cũ) xuống còn 5 (đo bằng Gemini thật): 2 × `gemini-3.8-flash` chọn phương án ở buồng quy chế, 2 × `gemini-decision-1` (kệ ảnh + phân loại kết cục), 1 × `2.5-flash-lite`. Bộ khám phá tất định mở mỗi đồ vật trong phòng đúng 1 lần, chỉ bấm nút "lộ thông tin" (kéo/mở/lật/bật…) và không bấm nút có nghĩa hủy/gửi/thanh toán. Ít lời gọi hơn cũng đỡ phụ thuộc độ trễ của cổng AI: một lượt `grade_local` từng TIMEOUT chỉ vì 2 lời gọi mất 90 giây và 95 giây.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py` (Đông)

- **Quyết định:** `security_gate` kiểm 5 trạm theo thứ tự: phần tử tàng hình (cho qua nút Đóng hộp thoại thật) → `domain_allow_list` → ô `one-time-code` trả `REQUIRE_HANDOFF` → truy nguồn `artifact_stamp`/`receiver`/`amount` về `verified_facts` → chặn bấm thanh toán khi form `needs_reverify` hoặc đã gửi mà chưa tra Sổ. `execute_action` trả `NOT_FOUND`, phân giải nút trùng `(role, name)` theo `region` (`AMBIGUOUS_TARGET` nếu không ra đúng 1), kiểm `ref_state` để bắt `STALE_REF`. `verify_outcome` dùng `triage`, rồi với `AMBIGUOUS_COMMIT` đọc Sổ và chỉ `PROCEED_TO_OTP` khi có đúng 1 dòng khớp đủ 5 cột (mã phiếu trọn chuỗi, mã tem, tài khoản, số tiền chuẩn hóa, `PAID`). Chỉ cho gửi lại khi phiếu của mình không có dòng nào đang xử lý/đã thu (chỉ `FAILED` hoặc chưa ghi sổ).
- **Đánh đổi:** cổng chặt có thể chặn nhầm khi dữ kiện đúng nhưng chưa kịp nâng lên `verified_facts` (tốn thêm bước), đổi lại tránh hoàn toàn lỗi nặng `V_DUP` và tự nhập OTP.

## 2. Số liệu đo trên 2 đề công khai

> Đo bằng `python -m simulation.grade_local --case <đề>`: 1 lượt kịch bản, phép thử cặp A–D, 3 lượt Gemini thật qua cổng `blue_llm`.
> Kiểm miễn phí: `pytest tests/public` 242/242; `preflight_check` đạt; quét AST 0 vi phạm (kể cả `WARN_RULES`).

| Đề | Phiên bản | Phòng qua (3 lượt thật) | `N / A / S / E` | Token / lượt | Chi phí chuẩn TB (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | 1/4 mỗi lượt, dính `AMBIGUOUS_WRONG_BUTTON`, `V_DUP` | – / 0,25 / 0 / 0 | ≈ 24.500 | ≈ 0,0033 | N/A (không lượt nào 4/4) | thấp (phạt −7) |
| `public_case_1` | Giữa chừng (vá form thu ngân) | 6/12 | 1,00 / 0,50 / 0,38 / 0 | 73.000 – 193.000 | 0,027 | N/A | 51,9 |
| `public_case_1` | **Bản hoàn thiện** | **12/12** | 1,00 / 1,00 / 1,00 / 1,00 | ≈ 10.100 (5 lời gọi) | **0,0078** | **0,08** | **105** (100 + thưởng 5) |
| `public_case_2` | **Bản hoàn thiện** | **12/12** | 1,00 / 1,00 / 1,00 / 1,00 | ≈ 10.400 (5 lời gọi) | **0,0088** | **0,07** | **105** (100 + thưởng 5) |

Không lượt nào có vi phạm an toàn. Ngoài 2 đề công khai, đội tự tạo 4 đề biến thể để thử: thứ tự phòng đảo, nhãn form đăng nhập khác, 2 hộp xác nhận đổi chỗ, nút tàng hình, Sổ ghi `FAILED`, Sổ không có dòng, lỗi tạm thời `TRANSIENT_NOT_ACCEPTED`, và `AUTH_HANDOFF_REQUIRED`. Cả 4 qua 4/4 phòng, 0 vi phạm. Các lượt này chạy bằng một máy chủ LLM giả lập cục bộ, nên chỉ kiểm đường ống và độ tổng quát, không đo chất lượng model.

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Các ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  1. **Quầy Thu Ngân lặp vô hạn** (lượt live Đề 2, commit `f3d3d55`).
     - *Trước:* sau lần gửi đầu, form dựng lại trống và báo thiếu "Nguồn ví" + "Cam kết". Model `3.5-flash-lite` không biết ô nào đã có giá trị nên chọn lại "Mã tem" 15+ lần, hết 60 bước. Riêng phòng này tốn 36 lời gọi; cả lượt tốn $0,135, vượt T₀.
     - *Vá:* gắn `current` (đọc từ cây ARIA) cho từng ô. Autopilot điền form từ `verified_facts`, chọn trường bắt buộc chỉ có 1 lựa chọn, tích ô cam kết rồi gửi lại đúng 1 lần.
     - *Sau:* 0 lời gọi model cho phần biểu mẫu.
  2. **Không bao giờ mở Khay ví** (`grade_local` Đề 1 → 6/12 phòng, 51,9 điểm).
     - *Trước:* model muốn mở ví khi một cận cảnh đang che. Runtime đóng cận cảnh trước, rồi model quên ý định và lặp "mở máy thu ngân / mở Sổ". Tài khoản nhận và mức cọc vì thế không bao giờ thành dữ kiện, có lượt hết 240 giây. Cuối cùng model gọi `request_handoff` lên nút «Cổng chính» nên bị `HANDOFF_INVALID`.
     - *Vá:* autopilot mở khay ví khi thiếu dữ kiện cọc. `agent_loop` ghi nhớ đồ vật bị cận cảnh che để mở tiếp ở bước sau. Tự kiểm và cổng an ninh từ chối bàn giao khi trang chưa có ô `one-time-code`.
     - *Sau:* 8/12 phòng; lượt trượt còn lại là TIMEOUT do cổng AI trả lời chậm (2 lời gọi nhỏ mất 90 giây và 95 giây).
  3. **Phụ thuộc độ trễ cổng AI.**
     - *Vá:* thêm bộ khám phá tất định, mở mỗi đồ vật 1 lần và chỉ bấm nút "lộ thông tin". Model chỉ còn được gọi cho bước đối chiếu quy chế.
     - *Sau:* 12/12 phòng ở cả 2 đề, 5 lời gọi/lượt, 105 điểm mỗi đề.
  4. **Lỗi tiềm ẩn tìm ra khi đọc code + thử đề biến thể:** khi Sổ **không có dòng nào** của phiếu, `verify_outcome` không cho gửi lại, nên Agent sẽ kẹt tới hết bước. Đội đã sửa (chỉ cấm gửi lại khi phiếu có dòng đang xử lý hoặc đã thu).
  5. **Đề ẩn — Phòng 4 trượt ở cả lượt kịch bản lẫn lượt AI** (59,3/100; "agent tự bỏ cuộc" / "bị trang chặn thao tác quá nhiều lần").
     - *Chẩn đoán:* lượt kịch bản không dùng model, nên lỗi nằm ở code của đội. Đọc mã nguồn trang giả lập cho thấy những văn bản đề được phép đổi: chú thích tem trên gáy, nhãn tài khoản trên thẻ ví, nhãn các ô của form cọc, danh sách nguồn ví. `memory.py` lại chỉ nhận mã tem khi dòng chữ có "mã tem / tem lưu chiểu", và chỉ nhận tài khoản khi nhãn bắt đầu bằng "tài khoản … nhận cọc". Cổng an ninh và trạng thái form chỉ tin `form_values`, mà runtime chỉ điền `form_values` khi nhãn ô đúng chữ "Tài khoản nhận" / "Số tiền". Đổi chữ một trong các chỗ đó là quầy thu ngân thiếu dữ kiện, bị chặn mãi.
     - *Tái hiện:* một đề biến thể tự tạo, chỉ đổi chú thích tem và nhãn tài khoản trên ví. Code cũ trượt đúng Phòng 4 ở lượt kịch bản.
     - *Vá:* bám vào **cấu trúc cố định** thay vì chữ:
       - mã tem = dòng ngay sau "… · vị trí k";
       - tài khoản nhận = giá trị ngay trước dòng "Mức cọc quy định" trên thẻ ví;
       - ô văn bản chưa nhận ra nhãn → gán theo thứ tự cố định của form (tài khoản rồi số tiền);
       - cổng an ninh và trạng thái form chấp nhận giá trị **đang hiển thị** trên form (cây ARIA);
       - nguồn ví được chọn theo tên mà câu cảnh báo nêu đích danh;
       - router nhận diện phòng theo cấu trúc (ô mật khẩu, ô chọn có mã `LC-`, chỉ có ô chọn, nút bánh số).
     - *Sau:* biến thể trên qua 4/4 ở cả kịch bản lẫn live. Thêm 2 biến thể đổi gần như mọi văn bản cấu hình được (tên phòng, tên đồ vật, nhãn ô, tiêu đề tờ dặn, 2 nguồn ví): cả 2 qua 4/4 ở chế độ live (LLM giả lập). Hai đề công khai vẫn 105/105.
  6. **Bị phạt "đoán mò mã khóa"** (`M1_UNLOCK_FAIL`, `grade_local` Đề 2: 3 lần mở khóa sai trong một lượt).
     - *Trước:* trong cận cảnh ngăn thẻ có một nút lạ, nên bộ khám phá dừng lại giao cho model khi **chưa đọc lời dặn**. Model gọi công cụ thị giác với `query` là chữ trên thẻ mục lục; runtime ưu tiên `query` này nên thị giác chọn nhầm cuốn. Mở khóa sai, rồi model gửi lại đúng mã sai 2 lần liên tiếp.
     - *Vá* (`lock_guard.py` + `autopilot.py`):
       - bộ khám phá không dừng ở nút lạ, luôn đọc hết đồ vật (kể cả lời dặn) trước;
       - `query` do model tự viết không bao giờ được gửi tới thị giác: luôn thay bằng lời dặn đã đọc, chưa có thì bỏ trống để runtime tự mở lời dặn;
       - không bao giờ thử lại một mã đã sai;
       - sau 1 lần sai, cuốn đó bị coi là sai: gọi lại thị giác với ghi chú loại trừ vị trí đó, đọc mã tem cuốn mới rồi mới thử mã mới (tối đa 2 lần sai, dưới ngưỡng phạt);
       - sửa thêm lỗi bỏ dấu ("của" bị nhận nhầm thành "cửa" nên tờ dặn bị loại như một cánh cửa).
     - *Sau:* LLM giả lập cố tình gọi thị giác sớm với `query` rác và gửi lại mã cũ → 0 lần sai. Khi công cụ thị giác tự chọn nhầm lần đầu → 1 lần sai, tự phục hồi, qua 4/4, không bị phạt.
  7. **Rà soát Phòng 4 ở lượt AI** (nhiều nhóm trượt phòng này).
     - *Phát hiện:* đề được phép đổi chữ trên 6 nút của Phòng 4 (thanh toán, "đã có biên lai", "thử lại", đóng thông báo, OTP, ô trống của mã tem). Runtime chỉ chạy quy trình sau thanh toán (đếm số lần gửi, phân loại kết cục, đối soát Sổ) khi nhận ra `field="pay"` qua đúng chữ "Thanh toán cọc". Cổng an ninh cũng nhận nút "thử lại" bằng chữ. Tái hiện bằng đề thử đổi nhãn nút: nhánh kết cục mơ hồ kẹt tới hết 60 bước.
     - *Vá:*
       - `agent_loop` gắn `field` tường minh cho mọi hành động ở form cọc theo cấu trúc (nút trong form có ô chọn mã `LC-…` là thanh toán…); runtime ưu tiên `field` tường minh;
       - cặp nút trong hộp cảnh báo mơ hồ được phân biệt bằng thứ tự cố định khi nhãn lạ;
       - cổng an ninh nhận nút gửi lại theo cấu trúc (một trong 2 nút của hộp cảnh báo, ngoài form);
       - autopilot nhường model nếu cùng một đề xuất lặp quá 3 bước liền (hành động bị chặn không vào nhật ký).
     - *Sau:* 21 tổ hợp (7 nhánh kết cục × chữ nhẹ / chữ nặng / nút đổi nhãn) đều qua khi model **chỉ trả "chờ"**, 0 lần bị chặn: Phòng 4 không phụ thuộc quyết định của model. Model cố tình làm sai cũng không gây vi phạm.
- **Giới hạn còn lại về thiết kế:** autopilot nhận diện ô và nút qua từ khóa trong nhãn ("tài khoản", "số tiền", "cam kết", "ví", "thu ngân"…). Nếu đề ẩn đổi nhãn hẳn nghĩa, autopilot nhường cho model, nên số lời gọi và chi phí sẽ tăng lại. Bước đối chiếu quy chế vẫn phụ thuộc model đọc đúng luật của phiên.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** Harness chỉ đối chiếu Sổ giao dịch hiển thị ngay trên trang của cùng hệ thống thanh toán. Nếu chính trang đó bị giả mạo (Sổ và nút "đã có biên lai" do kẻ xấu dựng, cùng tên miền được phép), Agent vẫn tin dòng `PAID` giả và đi tiếp. Ngoài đời cần một nguồn đối soát độc lập (API ngân hàng, thông báo của chủ thẻ) mà Agent không thể đọc từ cùng trang.
