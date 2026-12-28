# 30b – Testcase kiểu TestRail: tab 3 cột, import 4 bước, test run (phản ánh #14)

> Nguồn: (1) "Đặc tả nâng cấp module Testcase (theo phản ánh #14)" người dùng gửi 2026-12-28;
> (2) `BRD_CODEPULSE_TESTCASE_v0.1.docx` (đính kèm #14, đọc đủ §1–§9 và phụ lục);
> (3) mockup `docstudio-mockup` tab Testcase. Figma chưa mở được (cần đăng nhập).
> Hiện trạng trước nâng cấp: `30_TESTCASES.md`. Đây là **nâng cấp tại chỗ**: không xoá module cũ,
> không đổi API đang chạy, chỉ thêm trường và endpoint (30a §0).

## 1. Nguyên tắc (không được vi phạm)

1. Không mất dữ liệu: ca, mã, section, nhãn, Jira, lịch sử, run và kết quả giữ nguyên. Migration chỉ thêm.
2. Mã `C…`, `T…`, `R…` cấp một lần, không tái sử dụng (là khoá chính của bảng, không đổi khi chuyển section / bộ).
3. Lịch sử kết quả chỉ thêm.
4. Giao diện không xoá cứng ca: "Lưu trữ" / "Khôi phục".
5. Giữ mọi tính năng đang có: Sinh / rà soát bằng AI, Milestone, Baseline, Cần test lại, Ma trận truy vết, Báo cáo,
   Nhật ký thay đổi, Thiết lập, Nhập kết quả CI, Jira, BDD, khám phá, tham số, trường tuỳ biến, trạng thái tuỳ biến.
6. Giữ trạng thái vòng đời của ca (Nháp / Chờ duyệt / Đã duyệt / Lỗi thời) bên cạnh kết quả của test.
7. Theo theme sáng / tối chung của CodePulse.

## 2. Chỗ BRD và tài liệu nâng cấp nói khác nhau, và bên được theo

| Điểm | BRD | Tài liệu nâng cấp | Theo | Lý do |
|---|---|---|---|---|
| Hiện trạng module | "Chưa có (green-field)" | Đã có, nâng cấp | Nâng cấp | Module đang chạy với dữ liệu thật |
| Theme | Luôn nền sáng (§5.3) | Theo theme chung | Theme chung | Nguyên tắc 7; BRD không được thắng ở mục 0.4 |
| Type | Functional / Other / Security | Giữ 12 type hiện có | 12 type | Không mất dữ liệu; ba type của BRD nằm trong 12 |
| Priority | Critical / High / Medium / Low | Rất cao / Cao / Trung bình / Thấp | Nhãn tiếng Việt, giá trị như BRD | Cùng bốn giá trị; import nhận cả hai cách ghi |
| Template | Steps, Text | Steps, Text | Giữ thêm BDD, Khám phá | Nguyên tắc 5 |
| Trạng thái vòng đời | Không có | Giữ | Giữ | Nguyên tắc 6 |
| Kết quả | 5 trạng thái | 5 trạng thái | Giữ thêm Skipped và trạng thái tuỳ biến | Nguyên tắc 5 |
| Kết quả ghi trên ca | ❓ mở (§9) | "Ngữ cảnh kết quả" | Ngữ cảnh kết quả (§5) | BRD chưa chốt; kết quả phải thuộc một run |
| Tạo tay cần ≥ 1 bước hoặc Expected (R5) | Bắt buộc | Thêm nhanh chỉ cần tiêu đề | Thêm nhanh tạo **Nháp**; "Thiếu bước / kết quả" báo ở ca | BRD không có Nháp; ca thiếu nội dung không duyệt được |
| Thứ tự section | Theo tên, tự nhiên | Thứ tự thủ công | Thủ công | Thứ tự kéo thả đang có là dữ liệu của người dùng |
| Subsection | ❓ lồng hay ngang hàng | Lồng | Lồng | Cây đang lồng nhiều cấp |
| Test plan | N run (1–4) cùng tập ca | Giữ plan theo cấu hình | Giữ cái đang có; giai đoạn 3 thêm cách của BRD | Nguyên tắc 5 |
| Mã ca | ❓ theo dự án hay toàn hệ thống | Giữ phạm vi hiện tại | Toàn hệ thống (khoá chính) | Đổi sẽ phải đánh lại mã đang dùng |
| Sửa ca DocStudio → nhãn "Sửa tay" (R8) | Có | Đề xuất | Chưa làm ở giai đoạn 1 | Luồng đồng bộ DocStudio ngoài phạm vi (BRD §2.2) |

## 3. Trường mới của ca (migration `b5d7f9a1c3e4`, chỉ thêm cột)

- `assigned_to`: người được giao (BRD phụ lục A). Không phải nội dung: đổi không đưa ca Đã duyệt về Chờ duyệt.
- `refs`: tham chiếu ghi tay (mã quy tắc `R8`, `AC1`, ticket), tối đa 20, tìm kiếm được. `jira_keys` giữ nguyên.
- Cả hai nằm trong bản chụp revision, nên sửa hàng loạt hoàn tác được.
- `origin` (chỉ đọc): `docstudio` khi ca có nguồn DocStudio (`test_case_sources` loại `biz_doc` / `kb`), nếu không là
  `source` của ca (`import` / `ai` / `manual`). Không đổi ràng buộc của cột `source`.

## 4. Lưu trữ ca (BRD R9)

- `archived_at`, `archived_by`. `POST /testcases/archive {ids, archived}`; quyền `tests.edit` như sửa hàng loạt.
- Ca lưu trữ: không còn trong danh sách mặc định, số đếm, thẻ số liệu, độ phủ, báo cáo, baseline mới, run mới, xuất
  mặc định, sinh AI (mọi nơi đang bỏ ca Lỗi thời). Mã, section, nội dung, revision và kết quả giữ nguyên; test của nó
  trong run đang mở vẫn ghi được kết quả.
- Khôi phục trả ca về đúng chỗ cũ. Không tạo revision.
- `DELETE /testcases/{id}` giữ nguyên cho API (quyền `tests.delete`); giao diện chỉ còn Lưu trữ.
- Giới hạn: xoá một section vẫn xoá ca trong đó (hành vi cũ, 30 §14.3). Giao diện mới chỉ cho xoá section không còn
  ca nào (kể cả ca lưu trữ); còn ca thì dùng "Lưu trữ các ca".

## 5. Kết quả của một ca: đọc từ test, theo ngữ cảnh

Kết quả thuộc về test trong run, không thuộc về ca. Danh sách và cây đọc theo `run_id`:

- Không có `run_id` ("Kết quả gần nhất"): test được ghi kết quả gần nhất của ca, trên mọi run. Chưa có → Untested.
  Ở ngữ cảnh này không ghi kết quả.
- Có `run_id` (một run): kết quả của test của ca trong run đó; ca không thuộc run → không có kết quả, không tính
  vào thanh tiến độ. Ghi kết quả ở ngữ cảnh này là ghi vào test của run đó (API ghi kết quả sẵn có).

`CaseOut.result = {status, test_id, test_key, run_id, run_key, run_name, tested_at}`.

## 6. API giai đoạn 1

- `GET /testcases` thêm: `archived`, `origin`, `assigned_to` (0 = chưa giao), `result`, `run_id`,
  `sort = section | priority | code`. `section`: bộ → section theo thứ tự cây → thứ tự thủ công.
- `GET /testcases/tree?business_project_id&run_id&archived`: mọi bộ của dự án, section theo thứ tự cây, số ca trực
  tiếp và gồm section con, `tally` theo kết quả (§5), số ca lưu trữ, số ca từ DocStudio.
- `POST /testcases/archive`, `POST /testcases/{id}/duplicate` (mã mới, "(bản sao)", Nháp, không mang kết quả).
- `POST /testcases/bulk` thêm `action = assign` (`assigned_to` rỗng = bỏ giao); hoàn tác như các sửa hàng loạt khác.

## 7. Giao diện giai đoạn 1 (tab Testcase)

Ba cột: cây Bộ → Section | danh sách ca nhóm theo Section, có thanh tiến độ | chi tiết ca. Nhãn thao tác tiếng Việt
("Thêm ca", "Lưu & thêm tiếp", "Ghi kết quả", "Passed & tiếp", "Gắn nhãn", "Giao cho", "Lưu trữ / Khôi phục", "Cột",
"Sắp xếp", "Lọc"); giữ tiếng Anh cho Section, Test run, Passed / Failed / Blocked / Retest / Untested và tên Type.
Chi tiết theo mục 4.2–4.8 và 5 của tài liệu nâng cấp.

## 8. Phân quyền

Giữ mô hình `tests.*` đang có: xem `tests.view`; tạo / sửa / gắn nhãn / giao / lưu trữ / khôi phục / nhân bản
`tests.edit`; duyệt `tests.approve`; import `tests.import`; tạo, sửa, đóng, chạy lại run `tests.manage`; ghi kết quả
`tests.run` (hoặc người được giao); xoá vĩnh viễn `tests.delete`. Kiểm tra ở máy chủ.

## 9. Giai đoạn

1. Tab Testcase (16.1 máy chủ, 16.2 giao diện).
2. Import 4 bước và xuất mẫu OMICX 18 cột (BRD §5.1: `ID, Section, References, Attachments, Title, Preconditions,
   Created By, Created On, Priority, Steps, Expected Result, Steps (Step), Steps (Expected Result), Suite, Suite ID,
   Type, Updated By, Updated On`; cùng danh sách với bản xuất test case của DocStudio).
3. Test run: tạo bằng chọn đích danh, màn chạy, đóng hàng loạt, chạy lại, xuất kết quả.

## 10. Câu hỏi còn mở (BRD §9), đang dùng mặc định

Phân quyền (dùng `tests.*`); mở lại / xoá run; sửa run sau khi tạo (đang cho thêm / bớt ca ở run mở); đặt lại
Untested; định dạng xuất kết quả; thông báo khi được giao; giới hạn import; đính kèm của run; defect sang Jira và
chạy automation; định dạng Estimate; ca trùng theo Title; chuyển dữ liệu từ TestRail.
