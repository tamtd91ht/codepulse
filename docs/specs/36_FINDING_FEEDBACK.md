# 36 – Review & Finding: khiếu nại, đóng finding, Critical Board, mức độ

> Nguồn: `nang-cap-luong-ai-review-khieu-nai.md` (quan sát giao diện 2026-12-24, người viết không đọc
> được mã nguồn) và bản đối chiếu với mã nguồn của agent cùng ngày. Người dùng 2026-12-24: "fix +
> upgrade đi". Mục **[DECISION]** chờ người dùng chốt; mục khác agent làm theo thứ tự đợt.

## 1. Điều tài liệu nguồn đoán sai (đã đối chiếu code)

| Tài liệu nói | Thực tế |
|---|---|
| "0 quy tắc severity áp dụng" = chưa có quy tắc | Lỗi hiển thị: chip đọc `basis.knowledge.applied_rules`, worker ghi `basis.applied_rules` và chỉ khai theo bất biến / check. Quy tắc mức độ do AI biên dịch từ `.claude`, lead không thêm tay được, hiệu lực chỉ nằm trong prompt. |
| Mã nguồn trống / bị cắt (V2), P1 | Bug: regex che chuỗi ghép hai dấu nháy đơn của hai comment (`don't` … `it's`) và ẩn cả đoạn code ở giữa. Lý do khiếu nại nhận 6000 ký tự nhưng AI chỉ đọc 3000 đầu. |
| Commit chưa hợp nhất chỉ làm đầy hàng chờ (V9) | Kết quả `fixed` trên commit ở nhánh bất kỳ tự đóng finding (người dùng chốt 2026-12-18). Đổi theo D7 (task 11.5a). |
| Không ai quét lại finding đang mở (V14) | Có `_auto_close` sau mỗi review, mặc định tắt, tối đa 15 finding gần đây, khớp theo file. |
| Finding không có người phụ trách (V13) | Cột Người là tác giả review; trống khi tài khoản git chưa nối với người dùng. |
| Review theo từng commit (V20) | MR review theo head; từng commit chỉ khi đẩy thẳng nhánh mặc định hoặc yêu cầu tay. |
| Một finding high bất kỳ kéo điểm về 80 (V18) | Rubric v4: chỉ finding `confirmed` / `skipped` mới chặn trần; độ tin cậy giảm điểm trừ, không ảnh hưởng trần. |

## 2. Đợt 0 – sửa lỗi (task 11.1)

1. `masking.mask_code`: dấu nháy của văn xuôi trong comment (`don't`, `the user's`, `users' tokens`)
   không mở chuỗi. Chỉ đổi khi: đứng sau một từ toàn chữ cái không phải tiền tố chuỗi (`b'..'`,
   `N'..'`, `E'..'`) hay từ khoá đứng trước literal (`return'x'`); không có dấu nháy nào đang mở
   trên dòng hoặc từ dòng trên; và là đuôi rút gọn theo sau bởi khoảng trắng / dấu câu, hoặc là dấu
   nháy cuối của dòng. Trường hợp khác giữ như cũ: che thừa được ưu tiên hơn lộ giá trị.
   Còn lại (có từ trước, chưa sửa): dấu nháy lẻ không theo sau một từ (`'90s`) vẫn ghép chéo dòng.
2. Phân tích khiếu nại đọc đủ 6000 ký tự lý do (`MAX_REASON_CHARS`).
3. Kiểm đóng: file hiện tại giữ đúng số dòng của file (`keep_lines`), bỏ trần 400 dòng, cắt tròn
   dòng ở 20.000 ký tự và ghi vào FILES NOT SHOWN khi cắt. Còn lại: file dài hơn 20.000 ký tự chỉ
   gửi phần đầu, tới 11.2 (mở mã nguồn) mới hết.
4. Khiếu nại được sửa / bổ sung sau khi lead đã xin phân tích: tự chạy phân tích lại cho đúng lead
   đó, đánh dấu ngay trong giao dịch đang khoá của lần sửa (audit `dispute.ai_check`, `auto=edited`).
   Không tự chạy khi: chưa ai xin; một lượt đang chạy (đã tốn tiền: để nó xong, hiện cờ `ai_stale`);
   khiếu nại đã có 5 lượt trả tiền (`AUTO_RERUNS`); repo cấm LLM ngoài; hết ngân sách tháng.
5. Thẻ Căn cứ review: chip "N quy tắc mức độ nạp" (`basis.knowledge.severity_rules`) và
   "x/y bất biến, check có áp dụng" (`basis.applied_rules`).

## 3. Đợt 1 – AI đủ ngữ cảnh, lead có hành động khớp (task 11.2–11.6)

- 11.2 Bước phân tích khiếu nại và kiểm đóng chạy trên checkout của repo tại commit cần xét, với
  Read / Grep / Glob (`checkout()` + `review_in_repo`, như review sâu). Vẫn theo
  `allow_external_llm`, `REVIEW_EXCLUDE_PROJECTS`, file nhạy cảm không mở. Repo khác cùng dự án đọc được (D2).
- 11.3 Kết quả có cấu trúc: cơ chế tại commit được review (đúng / sai / một phần / thiếu dữ liệu),
  mức đề xuất kèm lý do, hướng xử lý (giữ / hạ mức / đóng đã sửa / đóng chấp nhận rủi ro / bỏ), bảng
  từng luận điểm của người gửi (đã kiểm đúng / bị bác / lead cần xác minh: kiểm gì, bằng lệnh nào).
- 11.4 Phản hồi finding có loại (migration `a3c5e7b9d1f2`). Form ở trang review hỏi "Bạn muốn nói
  gì về finding này?" với bốn lựa chọn:

  | Loại | Đi vào | Kết quả tính điểm |
  |---|---|---|
  | Finding sai, không phải lỗi (`not_a_bug`) | Khiếu nại | Chấp nhận: bỏ finding khỏi điểm |
  | Lỗi có thật nhưng mức quá nặng (`severity`, kèm mức đề xuất) | Khiếu nại | Hạ mức: giữ finding, đổi mức |
  | Đã sửa ở commit sau | Yêu cầu đóng (kèm commit) | Giữ mức, giữ điểm |
  | Rủi ro đã được chấp nhận | Yêu cầu đóng (phản biện) | Hạ medium / low |

  - `POST /findings/{id}/dispute` nhận `kind` (`not_a_bug` \| `severity`) và `proposed_severity`
    (bắt buộc với `severity`, phải thấp hơn mức hiện tại). Hai loại sau không phải khiếu nại: form
    chỉ sang nút *Yêu cầu đóng*. Client cũ không gửi `kind` vẫn được (`kind` NULL).
  - `POST /disputes/{id}/decide` thêm quyết định `lowered` kèm `severity`: finding trở lại `open`
    ở mức mới (vẫn phải sửa, tính điểm theo mức mới), khiếu nại lưu `severity_before` /
    `severity_after`, tính lại điểm review / tuần / tháng, thông báo cho người gửi. Không nâng mức;
    critical xuống low cần quyền `finding.lower_far` và ghi lý do (như ở Đóng finding).
    Quy tắc critical → low xét theo mức review báo ban đầu (hạ hai lần qua hai khiếu nại vẫn là
    critical → low). Bản sao còn mở của finding ở review khác cùng MR / commit hạ theo; lần push
    sau báo lại cùng lỗi thì giữ mức đã hạ. Finding đã hạ xuống medium / low là finding medium /
    low như mọi finding khác (không qua luồng Đóng finding).
  - Thống kê: tỷ lệ chấp nhận khiếu nại xếp theo mức review báo ban đầu và có thêm số `lowered`;
    hồ sơ bằng chứng có `disputes_lowered`.
  - Cảnh báo "dẫn một commit sửa" chỉ còn hiện ở khiếu nại cũ chưa có loại.
  - Không tạo finding mới cho "phần rủi ro còn lại": hạ mức chính finding đó.
- 11.5 Yêu cầu đóng không đạt có `reason_code` (`finding_closures.reason_code`, migration
  `f2b4d6a8c0e1`): `partial`, `unsure`, `not_fixed`, `argument_unproven`, `not_merged`, `no_change`,
  `too_large`, `bad_commit`, `llm_refused`. `GET /close-requests?reason_code=…` lọc hàng chờ;
  `GET /close-requests/facets` trả `todo_reasons` (số yêu cầu theo lý do) và `awaiting_merge`.
  Dòng có trước migration để NULL.
- 11.5a Chờ hợp nhất (D7). Trạng thái mới `awaiting_merge` của yêu cầu đóng:
  - Bước kiểm thấy GitLab trả lời chắc chắn rằng commit được gửi **không** nằm trong lịch sử nhánh
    mặc định → không gọi model (không tốn tiền), không đóng finding, ghi `reason_code = not_merged`.
    Nguồn không hỏi được (GitHub: chưa có merge base) thì kiểm như cũ; GitLab lỗi tạm thời thì
    lần kiểm `failed`, chạy lại sau, không quyết trên commit chưa rõ đã hợp nhất.
  - Vẫn là yêu cầu đang mở (một finding một yêu cầu), **không** nằm trong hàng "Chờ duyệt" của lead.
    Người gửi rút được; lead từ chối được; finding được quyết cách khác thì yêu cầu tự khép.
  - Job `closure-merge-watch` (10 phút, `app/workers/closure_merge.py`): hỏi GitLab cho tối đa 40
    yêu cầu lâu chưa xem nhất; mọi commit đã vào nhánh mặc định thì chạy bước kiểm như khi người
    duyệt bấm "Chạy review" (audit `auto`), trừ khi đã hết ngân sách LLM tháng (thử lại lượt sau).
    Chờ quá 30 ngày: yêu cầu chuyển `cancelled` kèm lý do, người gửi gửi lại khi đã hợp nhất.
  - Hợp nhất kiểu squash / rebase (commit đổi mã, mã đã gửi không bao giờ vào nhánh mặc định): người
    duyệt bấm **Kiểm trên nhánh mặc định**; bước kiểm đọc code hiện tại của nhánh mặc định và không
    hỏi vị trí commit nữa. Hạn 30 ngày tính từ lúc gửi yêu cầu.
  - MCP: `close_state` là `pending`, nhãn "Chờ hợp nhất", lời nhắn nói rõ chờ commit vào nhánh mặc định.
- 11.6 Chạy lại hàng tồn: nút chạy lại các mục đã chọn, người dùng tự bấm (D6).

## 4. Đợt 2 – giảm finding sai mức, dọn bảng (task 11.7–11.11)

- 11.7 Quy tắc mức độ: lead thêm / sửa tay; sau khi model trả kết quả, code ép `lower_to` /
  `raise_to` theo `when` và ghi quy tắc đã áp vào finding. Ngưỡng bộ đầu: **[DECISION]** D3.
- 11.8 Sổ rủi ro đã chấp nhận (phạm vi repo / đường dẫn / quy tắc, điều kiện thoát, ngày xem lại),
  nạp vào căn cứ review; finding khớp sổ thành ghi chú, không chấm điểm; đóng nhờ phản biện tự thêm
  mục. Ai được thêm: **[DECISION]** D3.
- 11.9 Gộp finding trùng vùng dòng trong một review (hiện chỉ gộp theo đường dẫn + loại + đoạn code).
- 11.10 Quét lại finding critical / high đang mở trên nhánh mặc định: bước không tốn tiền trước
  (file không còn, đoạn code bị gắn cờ không còn), AI sau, kết quả vào trạng thái `proposed`. Job lúc
  0h00 mỗi ngày (D6), cũ nhất trước, có trần số finding mỗi lượt và theo ngân sách LLM tháng.
- 11.11 Critical Board: cột trạng thái (kể cả đang khiếu nại, chờ đóng), hạn theo mức, nhóm theo
  gốc, tổng theo repo / người, cờ "cần thu hồi secret" lên đầu. Hạn và người nhận theo D1.

## 5. Đợt 3 – hoàn thiện (task 11.12)

Quyết theo lô, nhắc quá hạn, nhãn "do người gửi cung cấp", điểm tạm tính cho finding đang khiếu nại /
chờ đóng, ước tính chi phí ở form Yêu cầu review.

## 6. [DECISION]

Đã chốt 2026-12-24:

| # | Câu hỏi | Người dùng chốt |
|---|---|---|
| D1 | Hạn xử lý và người nhận khi quá hạn | Critical 7 ngày, high 30 ngày, cấu hình được; nhắc tác giả trước hạn 2 ngày, quá hạn báo lead, quá gấp đôi hạn báo manager dự án; người phụ trách là tác giả commit. |
| D2 | Bước kiểm đọc được những repo nào | Mọi repo cùng dự án (trừ repo cấm LLM ngoài hoặc trong `REVIEW_EXCLUDE_PROJECTS`). |
| D6 | Chạy lại hàng tồn và quét định kỳ | Chạy lại hàng tồn do người dùng tự bấm; thêm một job quét finding critical / high đang mở lúc 0h00 mỗi ngày. |
| D7 | Commit sửa chưa vào nhánh mặc định | Chờ hợp nhất: trạng thái "chờ hợp nhất", ngoài hàng chờ của lead; khi commit vào nhánh mặc định thì tự kiểm lại trên code hiện tại rồi mới đóng (thay quyết định 2026-12-18). |

Còn chờ:

| # | Câu hỏi |
|---|---|
| D3 | Ngưỡng bộ quy tắc mức độ đầu tiên; ai được thêm vào sổ rủi ro, chu kỳ xem lại. |
| D4 | Trần điểm: thêm ngưỡng độ tin cậy hay giữ nguyên. |
| D5 | Đẩy thẳng nhánh mặc định: gom review theo lần đẩy hay giữ từng commit. |
