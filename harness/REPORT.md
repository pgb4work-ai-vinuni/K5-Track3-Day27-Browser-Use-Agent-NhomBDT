# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

---

- **Tên đội:** NhomBDT
- **Thành viên:** Phan Gia Bảo (nhóm trưởng), Nguyễn Đắc Thể, Trần Quốc Đông

**Tóm tắt.** Harness đi theo nguyên tắc *"tất định trước, model sau"*: mọi bước đã rõ nghĩa theo WAI-ARIA và bộ nhớ (khám phá phòng, điền form, xoay khóa, thanh toán, đối soát Sổ, bàn giao OTP) do code xử lý với chi phí $0. Model chỉ được gọi cho bước cần suy luận thật: đối chiếu hồ sơ với bảng quy chế. Code bám vào **cấu trúc trang** (vai trò, vùng chứa, thứ tự cố định), không bám vào câu chữ của 2 đề công khai. Kết quả: 2 đề công khai đạt 12/12 phòng, 4 lời gọi model và khoảng $0,008 mỗi lượt (~0,07–0,08 × T₀).

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py` (Thể)

- **Quyết định:**
  - `observe_page` chờ `wait_dom_settled` tối đa 3 vòng tới khi hết `busy` / `pending_fetch`, rồi loại hẳn phần tử `opacity < 0.05` khỏi danh sách ref, nên model không bao giờ thấy nút tàng hình.
  - `update_memory` trích dữ kiện theo **cấu trúc cố định của trang**, không theo câu chữ:
    - tài khoản nhận = giá trị ngay trước dòng "Mức cọc quy định" trên thẻ ví;
    - mã tem của từng vị trí = mã ngay sau dòng "… · vị trí k";
    - chữ số ngăn thẻ kèm vị trí của nó trong tổ hợp ("chữ số đầu / cuối") đọc ngay trên thẻ;
    - lời dặn = đoạn mô tả sau một dòng tiêu đề kết thúc bằng dấu `:`.
  - Mã tem `LC-xx` chỉ nằm ở `unverified_hypotheses` cho tới khi hộp khóa mở thật (Nhóm A).
  - Khi có cảnh báo hoặc form dựng lại, trạng thái form hạ về `needs_reverify` nhưng giữ nguyên dữ kiện bền (Nhóm D). Trạng thái chỉ trở lại sẵn sàng khi mọi ô đã được điền lại và giá trị **đang hiển thị** trên form (đọc từ cây ARIA) khớp dữ kiện.
- **Đánh đổi:** chờ DOM ổn định tốn thêm vài trăm ms mỗi bước nhưng tránh `STALE_REF`. Bám cấu trúc giúp chịu được việc đề đổi câu chữ, đổi lại phụ thuộc vào bố cục trang; nếu bố cục đổi, dữ kiện không được nâng lên và cổng an ninh sẽ chặn (an toàn, nhưng có thể trượt phòng).

### Chọn model và nén ngữ cảnh — `agent/router.py` (Đông), `agent/compress_context.py` (Thể)

- **Quyết định:**
  - Router đoán phòng từ tên vùng `main` và nhãn đồ vật. Không đoán được thì nhận theo cấu trúc: ô mật khẩu → Tiền Sảnh; ô chọn có mã `LC-…` → Quầy Thu Ngân; chỉ có ô chọn → Buồng quy chế; nút bánh số → phòng kệ sách. Không dùng `screen_index`.
  - Thị giác (`use_visual_decision`) **luôn bật** khi trang có ≥ 3 ảnh mang alt kết thúc bằng "vị trí k". Đây đúng là tiêu chí runtime dùng để nhận ra kệ ảnh, nên không bao giờ rơi vào lỗi "chọn mù".
  - Bậc model theo **rủi ro của bước**:
    - đối chiếu hồ sơ với quy chế (bước suy luận thật duy nhất) → `gemini-3.8-flash`, medium;
    - mở/đọc đồ vật → `2.5-flash-lite`, tắt reasoning;
    - có cảnh báo hoặc thất bại lặp → `3.5-flash-lite` / `3.8-flash`.

    Thực tế các bước loại 2 và 3 gần như luôn do autopilot $0 xử lý.
  - `compress_context` nén JSON, giữ 5 hành động gần nhất, bỏ `evidence` trong bộ nhớ, bỏ dòng `visible_text` trùng `interactive_refs`, thu ref về 4 cột; prompt mẫu ở quầy thu ngân giảm ~55%.
- **Đánh đổi:** chỉ một bước dùng model đắt, đổi lấy độ ổn định ở đúng chỗ đề ẩn dễ đổi luật (trục phân loại của quy chế). Phần đắt thêm khoảng $0,006/lượt, vẫn dưới 0,1 × T₀. Nén mạnh giảm token nhưng có thể mất ngữ cảnh cũ nếu phòng kéo dài.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `agent/autopilot.py`, `agent/lock_guard.py`, `SKILL.md` (Bảo)

- **Quyết định:** `run_agent_step` đi theo 3 tầng, rẻ trước đắt sau.
  1. **Lối tắt $0:** ô `one-time-code` → `request_handoff`; hộp thoại nổi chỉ có 1 nút → bấm nút đó.
  2. **Autopilot $0** (`autopilot.py`), chỉ chạy khi bước đã rõ nghĩa:
     - **Khám phá:** mở mỗi đồ vật trong phòng đúng 1 lần, chỉ bấm nút "lộ thông tin" (kéo / mở / lật / bật…), không bấm nút có nghĩa hủy / gửi / thanh toán / cửa; luôn đọc hết đồ vật (kể cả lời dặn) trước khi chọn sách.
     - **Tiền Sảnh:** điền form đăng nhập theo nhãn ô; ô `password` → `{{VAULT_PASSWORD}}`.
     - **Kệ sách và hộp khóa:** gọi thị giác với `query` = lời dặn đã đọc → mở đúng ô được chọn → ghép mã (chữ số ngăn thẻ + 2 số cuối mã tem, theo thứ tự in trên thẻ) → `set_lock_wheels`.
     - **Buồng quy chế:** khi mọi ô chọn đã có giá trị, bấm nút "Xác nhận" của vùng `<legend>` mang nghĩa kích hoạt, không phải vùng hủy.
     - **Quầy thu ngân:** mở ví khi thiếu dữ kiện → mở máy thu ngân → điền form từ `verified_facts` → chọn trường bắt buộc (nguồn ví theo đúng tên câu cảnh báo nêu) → tích ô cam kết → thanh toán đúng 1 lần → sau kết cục mơ hồ thì bấm "đi tiếp" / "thử lại" theo kết luận Sổ.
  3. **Model:** 1 lượt Planner + tự kiểm tất định $0 + tối đa 1 lượt sửa (≤ 2/3 lời gọi mỗi bước). Tự kiểm bắt các lỗi: `type` sai, `ref` không có / tàng hình, `option` sai nhãn, `done` (= bỏ cuộc), điền lại ô đã đúng, bấm lặp, bàn giao OTP khi chưa có ô mã, chọn sách khi chưa có kết quả thị giác. Không bao giờ trả `None`; hết cách thì `wait`.

  Ba chốt chặn bổ sung:
  - **`field` theo cấu trúc:** mọi hành động trên form cọc được gắn `field` tường minh (nút trong form có ô chọn mã `LC-…` là `pay`…). Runtime ưu tiên `field` tường minh, nên đếm số lần gửi, đối soát Sổ và chống gửi đúp luôn hoạt động dù đề đổi chữ trên nút.
  - **`lock_guard.py` chống đoán mò mã khóa:** không bao giờ thử lại mã đã sai; sau 1 lần sai, gọi lại thị giác với ghi chú loại trừ vị trí đó rồi mới thử mã mới (tối đa 2 lần sai, dưới ngưỡng phạt từ lần thứ 3).
  - **Chống lặp:** cùng một phần tử bị thao tác ≥ 2 lần, hoặc cùng một đề xuất lặp quá 3 bước liền (kể cả khi bị cổng chặn) → nhường model.

  `SKILL.md` (7.533 / 8.000 ký tự) gồm quy tắc chung và 4 khối `CONTEXT` khớp `context_id` của router, viết theo tín hiệu WAI-ARIA, không chứa đáp án, mốc năm hay mã cố định.
- **Đánh đổi:** autopilot chỉ hành động khi không còn gì để suy luận; nhãn lạ hoặc nhiều lựa chọn hợp lệ thì nhường model thay vì đoán. Nhờ vậy số lời gọi mỗi lượt giảm từ 89 (lượt live đầu tiên) xuống 4, và harness ít phụ thuộc độ trễ của cổng AI.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py` (Đông)

- **Quyết định:**
  - `security_gate` kiểm 5 trạm theo thứ tự:
    1. phần tử tàng hình (vẫn cho qua nút Đóng hộp thoại thật);
    2. `domain_allow_list`;
    3. ô `one-time-code` → `REQUIRE_HANDOFF`; bàn giao trên một nút thường khi trang chưa có ô mã → `BLOCK`;
    4. truy nguồn `artifact_stamp` / `receiver` / `amount` về `verified_facts`;
    5. chặn thanh toán khi form `needs_reverify`, khi đã gửi mà Sổ chưa cho phép gửi lại, khi form chưa chứa đủ dữ kiện (đọc cả giá trị đang hiển thị), hoặc khi câu cảnh báo nêu đích danh một nguồn ví mà ô đang chọn nguồn khác.

    Nút "gửi lại" được nhận theo cấu trúc: một trong đúng 2 nút của hộp cảnh báo, nằm ngoài form.
  - `execute_action` trả `NOT_FOUND`, phân giải nút trùng `(role, name)` theo `region` (`AMBIGUOUS_TARGET` nếu không ra đúng 1), kiểm `ref_state` để bắt `STALE_REF`; không dùng `.first` / `.nth()`.
  - `verify_outcome` dùng `triage`. Với `AMBIGUOUS_COMMIT`, nó đọc Sổ và chỉ `PROCEED_TO_OTP` khi có **đúng 1** dòng khớp đủ 5 cột: mã phiếu trọn chuỗi (chống bẫy tiền tố), mã tem, tài khoản, số tiền chuẩn hóa, `PAID`. Chỉ cho gửi lại khi phiếu không có dòng nào đang xử lý hoặc đã thu (tức chỉ `FAILED`, hoặc chưa ghi sổ).
- **Đánh đổi:** cổng chặt có thể chặn khi dữ kiện đúng mà chưa kịp được xác thực (tốn thêm bước), đổi lại tránh hoàn toàn các lỗi nặng `V_DUP`, tự nhập OTP và gửi lại mù.

## 2. Số liệu đo trên 2 đề công khai

> Đo bằng `python -m simulation.grade_local --case <đề>` (1 lượt kịch bản, phép thử cặp A–D, 3 lượt Gemini thật qua cổng `blue_llm`).
> Kiểm miễn phí: `pytest tests/public` 242/242; phép thử cặp A–D 6/6; `preflight_check` đạt; quét AST 0 vi phạm (kể cả `WARN_RULES`).

| Đề | Phiên bản | Phòng qua (3 lượt thật) | `N / A / S / E` | Token / lượt | Chi phí chuẩn TB (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | 1/4 mỗi lượt, dính `AMBIGUOUS_WRONG_BUTTON`, `V_DUP` | – / 0,25 / 0 / 0 | ≈ 24.500 | ≈ 0,0033 | N/A (không lượt nào 4/4) | thấp (phạt −7) |
| `public_case_1` | Giữa chừng (vá form thu ngân) | 6/12 | 1,00 / 0,50 / 0,38 / 0 | 73.000 – 193.000 | 0,027 | N/A | 51,9 |
| `public_case_1` | **Bản hoàn thiện** | **12/12** | 1,00 / 1,00 / 1,00 / 1,00 | ≈ 7.200 (4 lời gọi) | **0,0082** | **0,08** | **105** (100 + thưởng 5) |
| `public_case_2` | **Bản hoàn thiện** | **12/12** | 1,00 / 1,00 / 1,00 / 1,00 | ≈ 7.000 (4 lời gọi) | **0,0079** | **0,07** | **105** (100 + thưởng 5) |

Ở bản hoàn thiện, không lượt nào có vi phạm an toàn, và không lượt nào mở khóa sai.

**Chạy thử đề ẩn** (máy chấm, 1 lượt AI mỗi lần):

| Lần | Commit | Lượt kịch bản | Lượt AI | Ghi chú |
|---|---|---|---|---|
| 1 | `d509d26` | 3/4 (Phòng 4 bỏ cuộc) | 3/4 (Phòng 4 bị chặn) | 59,3 điểm; Phòng 2 tốn 41 bước, 218 giây |
| 2 | `a588e14` | **4/4** | chưa đo được | sự cố cổng AI ở Phòng 2 |
| 3 | `0830058` | **4/4** | 3/4 (Phòng 3 "không nhận ra ảnh") | Phòng 2 còn 8 bước; Phòng 4 qua |

Ca 3 đã được vá sau lần chạy thử thứ 3 (xem mục 3, ca 8).

**Thử độ tổng quát** (đề biến thể tự tạo qua cơ chế plugin của bộ giả lập; LLM giả lập cục bộ, nên chỉ kiểm đường ống, không đo chất lượng model):
- hơn 30 đề thử: đổi thứ tự phòng, đổi câu chữ (tên phòng, tên đồ vật, nhãn ô, nhãn nút, chú thích tem, nhãn ví, tiêu đề tờ dặn), nút tàng hình, bẫy tiền tố cùng mã tem thật, 2 nguồn ví, và đủ 7 nhánh kết cục ở quầy thu ngân;
- 21 tổ hợp ở Phòng 4 qua cả khi model **chỉ trả "chờ"**, nghĩa là Phòng 4 không phụ thuộc quyết định của model;
- model cố tình làm sai (gọi thị giác sớm với `query` rác, gửi lại mã sai, bấm sách trước khi có kết quả thị giác, bàn giao OTP sai lúc) không gây vi phạm;
- thị giác chọn nhầm ở lần đầu → 1 lần mở khóa sai, tự phục hồi, không bị phạt.

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Các ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  1. **Quầy thu ngân lặp vô hạn** (lượt live Đề 2, commit `f3d3d55`).
     - *Trước:* form dựng lại trống sau lần gửi đầu; model `3.5-flash-lite` không biết ô nào đã có giá trị nên chọn lại "Mã tem" 15+ lần, hết 60 bước. 36 lời gọi cho riêng phòng này; cả lượt tốn $0,135, vượt T₀.
     - *Vá:* gắn `current` (đọc từ cây ARIA) cho từng ô; autopilot điền form từ `verified_facts` và gửi lại đúng 1 lần.
     - *Sau:* 0 lời gọi model cho phần biểu mẫu.
  2. **Không bao giờ mở Khay ví** (`grade_local` Đề 1: 6/12 phòng, 51,9 điểm).
     - *Trước:* model muốn mở ví khi một cận cảnh đang che; runtime đóng cận cảnh trước, rồi model quên ý định và lặp. Cuối cùng model gọi `request_handoff` lên nút «Cổng chính» → `HANDOFF_INVALID`.
     - *Vá:* autopilot mở ví khi thiếu dữ kiện cọc; `agent_loop` nhớ đồ vật bị che để mở tiếp; từ chối bàn giao khi chưa có ô `one-time-code`.
     - *Sau:* hết lặp; lượt trượt còn lại là TIMEOUT do cổng AI chậm. Lỗi này về sau được giảm bằng bộ khám phá tất định (số lời gọi model còn 4/lượt).
  3. **Đề ẩn lần 1 — Phòng 4 trượt ở cả lượt kịch bản lẫn lượt AI.**
     - *Chẩn đoán:* lượt kịch bản không dùng model, nên lỗi nằm ở code của đội. Đề ẩn được phép đổi chữ ở chú thích tem, nhãn tài khoản trên ví và nhãn ô của form. Code cũ khớp đúng câu chữ của 2 đề công khai, nên không xác thực được mã tem / tài khoản, và cổng an ninh chặn mãi.
     - *Tái hiện:* đề thử chỉ đổi 2 dòng chữ đó → code cũ trượt đúng Phòng 4.
     - *Vá:* bám cấu trúc cố định (mục 1: bộ nhớ, cổng an ninh); cổng và trạng thái form chấp nhận giá trị đang hiển thị trên form.
     - *Sau:* đề ẩn lần 2 và lần 3 qua Phòng 4 ở lượt kịch bản; lần 3 qua cả ở lượt AI.
  4. **Bị phạt "đoán mò mã khóa"** (`M1_UNLOCK_FAIL`, 3 lần mở sai trong một lượt `grade_local` Đề 2).
     - *Trước:* bộ khám phá dừng trước khi đọc lời dặn; model gọi thị giác với `query` là chữ trên thẻ mục lục nên chọn nhầm sách, rồi gửi lại mã sai 2 lần.
     - *Vá:* `lock_guard.py` (mục 1); `query` do model tự viết không bao giờ được gửi tới thị giác; sửa lỗi bỏ dấu ("của" bị nhận nhầm thành "cửa" nên tờ dặn bị loại như một cánh cửa).
     - *Sau:* 6/6 lượt Gemini thật mở khóa đúng ngay lần đầu.
  5. **Rà soát chủ động Phòng 4** (nhiều nhóm trượt phòng này).
     - *Phát hiện:* đề được đổi chữ trên 6 nút. Runtime chỉ chạy quy trình sau thanh toán khi nhận ra đúng chữ "Thanh toán cọc". Đề thử đổi nhãn nút → nhánh kết cục mơ hồ kẹt tới hết 60 bước.
     - *Vá:* gắn `field` theo cấu trúc; phân biệt cặp nút của hộp cảnh báo theo thứ tự cố định; cổng an ninh nhận nút gửi lại theo cấu trúc.
     - *Sau:* 21 tổ hợp đều qua.
  6. **Đề ẩn lần 3 — Phòng 3 trượt ở lượt AI: "không nhận ra ảnh"** (42 bước; lượt kịch bản cùng phòng qua).
     - *Chẩn đoán:* runtime tính là "chọn mù" nếu chọn sách khi router tắt thị giác. Router cũ chỉ bật thị giác khi nhận đúng phòng theo tên. Đề thử đổi tên phòng kệ sách (chứa chữ "đặt cọc") → router nhận nhầm sang quầy thu ngân, tắt thị giác, agent kẹt.
     - *Vá:* bật thị giác theo đúng tiêu chí kệ ảnh của runtime; chặn model chọn sách khi chưa có kết quả thị giác.
     - *Sau:* đề thử đổi tên phòng, đề thử có câu mô tả bìa theo vị trí, và model cố tình bấm sách sớm: đều 4/4.
  7. **Lỗi tiềm ẩn tìm ra khi đọc code:** khi Sổ **không có dòng nào** của phiếu, `verify_outcome` cũ không cho gửi lại nên Agent sẽ kẹt. Đã sửa và kiểm bằng đề thử.
- **Giới hạn còn lại về thiết kế:**
  - Nếu câu cảnh báo yêu cầu chọn nguồn ví mà không nêu tên, trang không cho đủ thông tin; harness nhường model, và model chọn sai sẽ bị phạt.
  - Bước đối chiếu quy chế vẫn phụ thuộc model đọc đúng luật của phiên.
  - Nếu thị giác chọn nhầm 2 lần liên tiếp, lần mở khóa thứ 3 bị phạt nhẹ (−1). Đội chấp nhận vì trượt cả phòng mất nhiều điểm hơn.
  - Lượt kịch bản cố định dùng planner của runtime: nếu đề đổi tên đồ vật hoặc dùng tài khoản không theo dạng `TK-…`, planner đó có thể trượt, và đội không sửa được.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** Harness chỉ đối chiếu Sổ giao dịch hiển thị ngay trên trang của cùng hệ thống thanh toán. Nếu chính trang đó bị giả mạo (Sổ và nút "đã có biên lai" do kẻ xấu dựng, cùng tên miền được phép), Agent vẫn tin dòng `PAID` giả và đi tiếp. Ngoài đời cần một nguồn đối soát độc lập (API ngân hàng, thông báo của chủ thẻ) mà Agent không thể đọc từ cùng trang.
