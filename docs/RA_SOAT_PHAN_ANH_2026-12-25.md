# Rà soát phản ánh đã đóng #3, #4, #5, #7, #8, #9 (YC-5, 2026-12-25)

Cách rà: đối chiếu từng tiêu chí với code và kiểm thử tự động. **Chưa** chạy tay trên bản
production và chưa gọi AI thật. "Đạt (test)" = có kiểm thử tự động cho đúng hành vi đó.

## #3 DocStudio: kho có phiên bản, sinh tài liệu

| Tiêu chí | Kết quả | Bằng chứng |
|---|---|---|
| Import ra danh sách mục có nhãn, chỉ mục được duyệt vào kho | Đạt (test) | `test_import_review_approve_versions_and_rollback`, `test_apply_takes_only_approved_and_resolves_conflicts` |
| Mỗi lần duyệt một phiên bản, so sánh, quay lại, mục có nguồn | Đạt (test) | như trên, `test_compare_two_versions` |
| Sinh BRD theo mẫu, tải .docx; SRS từ BRD hoặc kho | Đạt (test, AI giả) | `test_brd_testcases_testcase_module_and_trace`, `test_docx_is_a_word_package` |
| Test case gắn AC/Rx, xuất CSV/Excel; script qua Merge Request | Đạt (test) | `test_csv_and_xlsx_rows`, `test_automation_target_and_merge_request` |
| Nháp, đúng người mới duyệt; chỉ Admin cấu hình | Đạt (test) | `test_docstudio_rights.py`, `test_docstudio_review.py` |
| Nghiệp vụ đổi thì tài liệu, script thành cần sinh lại | Đạt (test) | `test_staleness_and_matrix`, `test_docstudio_assist.py` |

## #4 Đóng finding đọc sai nhánh

| Tiêu chí | Kết quả | Bằng chứng |
|---|---|---|
| Đọc code tại commit ở nhánh bất kỳ | Đạt (test) | `test_the_code_is_read_at_the_newest_commit_named_on_any_branch` |
| Kiểm lại #511 đến #516 (commit 99b6326) | **Chưa xác nhận** | cần dữ liệu production: mở từng yêu cầu, bấm chạy lại bước kiểm |
| Hai yêu cầu cùng commit theo cùng quy tắc | Đạt (test) | chờ hợp nhất áp dụng cho mọi commit chưa vào nhánh mặc định |
| Nêu rõ chưa vào nhánh mặc định | Đạt (test) | `test_a_fix_not_on_the_default_branch_waits_for_the_merge_then_is_checked` |
| Hiện nhánh / commit đã dùng để kiểm | Đạt (test) | dòng "Code đối chiếu: …" ghi cùng kết luận |

## #5 Khiếu nại

Cả 5 tiêu chí đạt (test): trạng thái và lý do (`test_the_developer_sees_the_outcome_and_the_lead_s_answer`,
`test_a_rejection_needs_a_reason`), sửa / thêm phản biện (`test_the_raiser_edits_and_adds_to_a_pending_dispute`),
rút (`test_the_raiser_withdraws_a_pending_dispute`), lịch sử (cùng các test đó). Phần #5 không
nói tới, là lý do khi AI đánh giá hoặc khi còn treo, đã làm ở YC-3.

## #7 Thư viện nguồn

| Tiêu chí | Kết quả | Bằng chứng |
|---|---|---|
| Cây module / chức năng, số nguồn và số chưa vào kho | Đạt (test) | `test_from_sources_to_the_knowledge` |
| Chưa phân loại có đề xuất nơi gắn | Đạt, **chỉ khi người dùng bấm** | `test_a_place_is_suggested_only_when_asked` (người dùng chốt 24/12) |
| Đủ 6 loại nguồn; Trang UI chỉ đọc | Đạt một phần | máy chủ không mở trang UI: người dùng đưa ảnh chụp và link (35 §10.1) |
| Thay bản mới, xem bản cũ, 5 trạng thái | Đạt (test) | `test_status`, `test_a_document_is_previewed_corrected_and_its_new_version_compared` |
| Sinh tài liệu dùng cả nguồn module cha và Chung | Đạt (test) | `test_inherited_rules` |
| Đưa vào kho qua duyệt mới tăng phiên bản | Đạt (test) | `test_from_sources_to_the_knowledge` |

## #8, #9 Kho dạng cây, sinh tài liệu, duyệt

Nguyên văn tiêu chí của hai phản ánh này không có trong các file đã nhận, nên **chưa rà được
theo từng tiêu chí**. Phần đã làm được ghi ở 35 §12 và có kiểm thử. Để rà đủ: export #8, #9 từ
CodePulse.

## Việc còn lại trên production

1. #4: kiểm lại #511 đến #516.
2. #7: nếu cần máy chủ tự mở trang UI thì gửi phản ánh mới (thêm việc quản lý tài khoản test).
3. Nối #10 với #5 (Phản ánh liên kết, "Liên quan") ở màn Phản ánh.
