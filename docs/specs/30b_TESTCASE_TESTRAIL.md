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

Section còn ca đã lưu trữ thì không xoá được (409): phải khôi phục hoặc chuyển các ca đó đi trước. Ca chỉ giao được cho người của dự án (như test của run).

- `archived_at`, `archived_by`. `POST /testcases/archive {ids, archived}`; quyền `tests.edit` như sửa hàng loạt.
- Ca lưu trữ: không còn trong danh sách mặc định, số đếm, thẻ số liệu, độ phủ, báo cáo, baseline mới, run mới, xuất
  mặc định, sinh AI (mọi nơi đang bỏ ca Lỗi thời). Mã, section, nội dung, revision và kết quả giữ nguyên; test của nó
  trong run đang mở vẫn ghi được kết quả.
- Khôi phục trả ca về đúng chỗ cũ. Không tạo revision.
- `DELETE /testcases/{id}` giữ nguyên cho API (quyền `tests.delete`); giao diện chỉ còn Lưu trữ.
- Giới hạn: xoá một section vẫn xoá ca trong đó (hành vi cũ, 30 §14.3). Giao diện mới chỉ cho xoá section không còn
  ca nào (kể cả ca lưu trữ); còn ca thì dùng "Lưu trữ các ca".

## 5. Kết quả của một ca: đọc từ test, theo ngữ cảnh

Kết quả chỉ đọc từ test run của dự án đang xem: bộ dùng chung với dự án khác không làm lộ run của dự án đó.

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

### 7.1 Đã có (2026-12-28)

- Một cây "Tất cả bộ" → Bộ → Section, có số ca, ô tìm bộ / section (không dấu cũng được), thanh tiến độ của nơi đang xem; section của bộ đang xem sửa được ngay trên cây.
- Danh sách nhóm theo section (đóng / mở, tick cả section, thanh tiến độ của section), section trống vẫn hiện khi không lọc; dòng "Thêm ca | Thêm section con" dưới mỗi section, thêm ca nhanh: Enter lưu và nhập tiếp, Esc thôi.
- "Xem kết quả theo": kết quả gần nhất (mặc định) hoặc một test run đang mở; cột Kết quả, bộ lọc Kết quả và số đếm theo đúng ngữ cảnh đó.
- Sắp xếp Section / Ưu tiên / Mã; lọc thêm Kết quả, Nguồn, Giao cho; chip cho từng điều kiện đang bật, "Xoá hết lọc".
- "Cột": bật tắt và đổi thứ tự (Kết quả, Nhãn, Type, Ưu tiên, Người được giao, Trạng thái, Ước tính, Tham chiếu, Jira, Cách chạy, Cập nhật), nhớ theo trình duyệt.
- Thanh hàng loạt: Gắn nhãn, Giao cho, Chuyển section, Lưu trữ (có xác nhận và Hoàn tác 10 giây), các thao tác cũ giữ nguyên. "Hiện ca đã lưu trữ": Khôi phục, và Xoá vĩnh viễn cho người có `tests.delete`.
- Nơi đang xem, ca đang mở, sắp xếp, lọc và ngữ cảnh kết quả nằm trên URL (`section, case, ctx, sort, archived, f_*`).
- Chữ "Thư mục" trên tab này đổi thành "Section".

### 7.2 Khung chi tiết và soạn ca (2026-12-28)

- Bấm một ca: chi tiết mở trong khung bên phải, danh sách vẫn dùng được. Từ 1440px khung là cột thứ ba (dính theo trang); hẹp hơn thì nổi trên danh sách ở mép phải. Nút Ca trước / Ca sau theo đúng thứ tự đang hiện, ca cuối đứng yên (BRD R11).
- Chân khung: kết quả của ca theo ngữ cảnh đang xem, và các nút Passed & tiếp / Failed / Blocked / Retest. Nút chỉ bật khi đã chọn một test run ở "Xem kết quả theo", ca có trong run đó và người dùng có `tests.run`; lý do tắt ghi ngay bên dưới.
- Hành động: Lưu trữ (thay cho Xoá; Xoá vĩnh viễn chỉ ở danh sách đã lưu trữ), Nhân bản (mở luôn bản sao), Sửa (form mở trong ngăn kéo rộng).
- Soạn ca: "Lưu & thêm tiếp" giữ section và template; Ctrl + Enter lưu; đóng hay Huỷ khi có thay đổi chưa lưu thì hỏi lại; ca mới đang viết được giữ trong trình duyệt (mỗi bộ một bản) và khôi phục khi mở lại.
- Phím tắt khi không gõ vào ô nào: J / K (và mũi tên khi đã mở một ca) ca sau / trước, Esc đóng khung, `/` vào ô tìm, N ca mới, E sửa, X tick ca đang mở, P / F / B / R / S ghi kết quả khi đang xem một test run.

### 7.2.1 Sau review giao diện (2026-12-28)

- Trên tab này không xoá được section còn ca (trước đó xoá section sẽ xoá hẳn các ca bên trong); section trống thì xoá được.
- Phím tắt của tab chạy trước phím tắt toàn ứng dụng (N ở đây là ca mới, không phải task mới); giữ phím không lặp lại việc ghi kết quả; một menu đang đóng không còn chặn phím tắt.
- Đổi dự án thì tab dựng lại từ đầu; liên kết sâu chỉ được đọc khi trang đã biết dự án.
- Danh sách tối đa 500 ca một lần: section có ca chưa được tải ghi rõ "chưa được tải", không ghi "trống". Chưa có phân trang.
- Lỗi tải danh sách sau lần đầu hiện ngay trên bảng kèm "Thử lại".

### 7.4 Đóng giai đoạn 1 (2026-12-29)

- Danh sách tải 500 ca một lần; "Tải thêm n ca" ở chân bảng tải 500 ca kế (`offset`), không giới hạn số lần.
- Đang mở khung chi tiết: các cột phụ tự ẩn theo thứ tự ưu tiên (Cập nhật, Cách chạy, Jira, Ước tính, Tham chiếu, Trạng thái, Người được giao, Type, Ưu tiên, Nhãn; Kết quả ẩn sau cùng) để bảng không cuộn ngang; chân bảng ghi số cột đang tạm ẩn. Đóng khung thì hiện lại.
- "Lưu & thêm tiếp" giữ Section, Template, Type và Ưu tiên cho ca kế.
- Gõ `C123` vào ô tìm rồi Enter: mở thẳng ca đó khi nó có trong danh sách.
- Bảng phím tắt (`?`) có nhóm "Tab Testcase".

### 7.3 Chưa có

Dựng danh sách theo vùng nhìn thấy (5.000 ca), kéo đổi độ rộng cột trái / phải, ghi kết quả hàng loạt từ tab này (làm ở màn test run, giai đoạn 3), bình luận và tệp đính kèm khi ghi kết quả từ khung (mở test trong tab Test run để ghi đủ).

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
