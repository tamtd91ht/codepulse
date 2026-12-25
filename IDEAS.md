# IDEAS
- Deep review (2026-10-25): tầng hai cho diff lớn / chạm vùng rule, checkout repo ở `head_sha` vào thư mục tạm chỉ đọc và cho LLM dùng Read/Grep/Glob (không mạng, không ghi, ngân sách riêng) để đối chứng và loại false alarm như quy trình `/review-mr-dev` của omicx. Cần quyết định về bảo mật trước (hiện CLI chạy không tool để diff không thể prompt-inject).

- [DECISION] Review tự động push thẳng lên *nhánh review* của repo (Admin › Repo › Nhánh), không chỉ nhánh mặc định. Lợi: team làm trên develop được review không cần MR. Rủi ro: tốn LLM, rebase/force-push review lại cả loạt commit; nếu làm cần bỏ qua forced push và đặt trần mỗi ngày.
- (2026-10-27, từ phân tích luồng review, ngoài spec 19) Inline discussion trên MR chỉ cho finding `confirmed` critical/high, kèm bằng chứng của bước kiểm chứng; dispute nhiều lần trên cùng rule tự gợi ý sửa lời rule trong RK; model nhỏ (Haiku/Sonnet) cho bước chọn checks và biên dịch tầng tài liệu, Opus cho review và kiểm chứng; "convention probe" định kỳ so sánh code mới với `code_conventions` để báo drift không gắn với review nào.
- (2026-10-27) Khi dự án có nhiều repo cùng RK dùng chung, báo cáo tháng theo dự án: invariant nào bị vi phạm nhiều nhất, ở repo nào, xu hướng theo tuần.


- Chạy command `.claude` cần code của nhiều repo cùng lúc (clone thêm repo và `--add-dir`); hiện mỗi lần chạy chỉ một repo hoặc chỉ repo `.claude` dùng chung (người dùng 2026-10-30).
- Chạy command có MCP server (Jira, Sentry…) trên command worker: hiện `--strict-mcp-config` tắt mọi MCP.
- DPI (spec 25): nhận GitLab Code Quality report (CodeClimate JSON) / SonarQube cho R3 và complexity delta của B4; adapter Jira cho nguồn task; blame mức dòng cho rework 21 ngày (hiện tính mức file).

- Jira (spec 27): webhook Jira thay polling, tạo ticket Jira từ finding, đồng bộ hai chiều (CodePulse ghi lên Jira); hiện chỉ đọc theo JQL.

- Review qua MCP (spec 26 §22): yêu cầu review MR (`request_review` theo `iid`), tự gọi khi push qua git hook `post-push` (không có sẵn trong git; cần wrapper).
- Tệp quy tắc (spec 17 §1b): tệp quy tắc riêng từng repo (hiện chỉ cấp dự án; repo có file quy tắc trong repo).
- Tài liệu dự án (spec 29 §10): ảnh trong Word/PDF, Mermaid, tô màu code; Stetho đọc tài liệu dự án theo quyền dự án; bình luận và chủ sở hữu tài liệu, nhắc cập nhật tài liệu cũ; đồng bộ Confluence/Drive/`docs/` của repo; OCR PDF scan.
- Tài liệu dự án: khôi phục một phiên bản tải file lên hiện chép lại file gốc (≤ 20 MB) vào phiên bản mới; nên trỏ về file của phiên bản cũ thay vì chép (review 2026-11-11).
- Tài liệu dự án › Tổng hợp từ link (spec 29 §12.7): theo dõi link nguồn và đề xuất cập nhật khi trang đổi; đọc Confluence/Google Docs qua OAuth; tổng hợp từ cả thư mục `docs/` của repo.
- Ảnh trong tài liệu (spec 29 §13): dọn ảnh không còn phiên bản nào dùng; trích ảnh nhúng trong Word/PDF tải lên thành ảnh của tài liệu.
- SonarQube (khi công ty có): đọc `/api/issues/search` vào review như Semgrep (spec 07 phương án A); artifact Code Quality của GitLab (phương án D). Tính finding tĩnh vào điểm sau khi đo tỉ lệ “AI đồng ý”.
- Testcase (spec 30): đồng bộ hai chiều với Google Sheet (cần OAuth Google); TestRail còn thiếu: custom field theo dự án, template BDD / Exploratory, đính kèm ảnh vào kết quả, báo cáo so sánh nhiều run, API công khai cho CI ghi kết quả test tự động; tự dò file test tự động trong repo để nối testcase; AI tự gắn `code_paths` cho testcase từ cây thư mục repo; tự phân tích MR bằng AI khi merge (theo cờ dự án); số liệu testcase trong DPI cho QA.
- Đăng nhập bằng mật khẩu cho người không có tài khoản GitLab: người dùng quyết định KHÔNG làm (2026-11-12) — bắt buộc đăng nhập qua GitLab.
- Báo cáo testcase (spec 30 §15.7, G4): gửi lịch báo cáo qua email hoặc Slack native (OAuth app), qua bot Telegram riêng; xuất PDF dựng ở server (hiện dùng in của trình duyệt); link chia sẻ cho người ngoài không cần đăng nhập (token có hạn); epic Jira thật khi đồng bộ có epic link.
- (2026-11-16, spec 21 §10) Giới hạn repo Lead/Manager dự án được thêm theo group GitLab cho từng dự án (allow-list), hoặc kiểm tra người đó là thành viên repo trên GitLab; hiện token bot thấy repo nào thì họ đăng ký được repo đó.
- (2026-11-16, spec 31) (đã làm DPI đọc task: spec 31 §15) Công cụ nhập một dự án từ Jira sang Task một lần trước khi bỏ Jira.
- (2026-11-16, spec 31) Thông báo task qua Telegram / webhook thông báo; kéo thả bằng bàn phím trên Board; gợi ý @tên khi gõ bình luận.
- (2026-11-18, spec 32) Phản ánh: dán ảnh chụp màn hình như Task; +1 / bình chọn công khai cho phản ánh của người khác; gửi nhanh từ nút nổi ở mọi trang; thông báo cho tác giả khi trạng thái đổi (inbox / Telegram).
- (feedback #1, 2026-11-19) Dán Ctrl+V không cần focus ở ngăn / trang chi tiết task (hiện chỉ form tạo task); cân nhắc vì ở chi tiết, mô tả là chế độ xem chứ không phải ô nhập.
- (feedback #2, 2026-11-19) Có đổi ngăn chi tiết sang dạng đè ở Board / Backlog như Danh sách không: chờ người dùng phản hồi.
- (2026-11-23, spec 33) Trạng thái online: đẩy thay đổi qua SSE thay cho polling 10 giây; chấm online cạnh avatar ở các màn khác; trạng thái tự đặt ("Đang họp", "Đừng làm phiền"); khung giờ làm việc + ngày nghỉ để tính offline trong giờ; bảng tổng hợp theo ngày khi `presence_segments` lớn; xuất Excel.
- Tài liệu dự án (29 §19): bấm loại / nhãn ở chi tiết tài liệu để lọc cây; màn quản trị danh mục loại; tự sinh mã tài liệu theo mẫu của dự án.
- Tài liệu qua MCP (29 §20): MCP resource / prompt; đọc phiên bản cũ và diff; chế độ “đề xuất sửa chờ người duyệt” thay vì lưu thẳng phiên bản; gắn tài liệu với repo / đường dẫn code để Claude tự gợi ý tài liệu liên quan; báo cáo tài liệu nào được agent đọc nhiều / không ai đọc.
- Phân quyền (21 §14): bộ quyền mẫu có sẵn cho BA và PM (gán tay); `metrics.team` / `dpi.distribution` theo dự án (cần lưu số liệu theo dự án); quyền theo repo; tri thức Stetho theo dự án; tách `tasks.worklog` của mình / của người khác; xuất review / finding ra file kèm quyền `review.export`; audit log: xuất file, lọc theo danh sách hành động có thật.
- (2026-12-18, từ 6.2) Tự resolve discussion inline của CodePulse khi finding được đánh dấu fixed (fingerprint) hoặc bị khiếu nại thành công.
- (2026-12-18, review 6.2, low) Inline MR: chỉ nhận marker từ note của chính bot (`author.id`); `parse_diff` + `inline.anchors` dùng `split("\n")` thay `splitlines()` (ký tự `\r`/`\u2028` lẻ làm lệch số dòng); đọc lại `diff_refs` sau `mr_diffs` để bịt khe push chen giữa; khoá Redis theo MR nếu hai review cùng MR có thể chạy song song.
- (2026-12-18) Nâng mypy lên 2.5: bản này báo 24 lỗi mới ở code cũ (unpack `Row`, `int(int | None)`, `Select[Any, ...]`, testcases/reports.py, team_report.py, admin.py…); tạm ghim `mypy<2.5` trong pyproject.toml.
- GitHub (6.4, review leftovers, low): MCP `repo` by numeric id may match a GitLab and a GitHub repo with the same id – flag `ambiguous_repo`; MCP parse of pasted GitHub `/pull/7` URLs via `repo_ref`; route-level webhook tests (headers, allowlist); one GitHub host only – lift by scoping `github_user` keys by host if two hosts are ever needed.
- (2026-12-18, spec 35 §9) DocStudio: comment theo dòng trong tài liệu; đồng bộ ngược test case đã sửa trong Testcase về DocStudio; tự sinh lại hàng loạt khi kho đổi. (Ảnh chụp làm nguồn trên màn DocStudio: đã làm 2026-12-18.)
- (2026-12-18, review DocStudio, để sau) Tạo MR trong job RQ có trạng thái thay vì trong request (GitHub giờ 5 lời gọi nhờ git data API, GitLab một tree/folder + một commit); đồng bộ kết quả command run vào tài liệu automation ngay khi run xong (hook ở worker) thay vì khi mở tài liệu; khoá quota DocStudio bằng `pg_advisory_xact_lock` theo người; test vòng đời job (token, bỏ giữa chừng, lỗi LLM) và 429.
- (2026-12-18, phản ánh #4) Finding đóng nhờ sửa trên nhánh phụ: tự mở lại khi nhánh bị xoá mà commit sửa chưa vào nhánh mặc định; hiện tên nhánh chứa commit (API refs của commit) cạnh "Code đối chiếu".
- (2026-12-18, phản ánh #5) Giới hạn số lần khiếu nại một finding (vd. 3) để tránh khiếu nại lặp sau mỗi lần bị từ chối; thông báo cho người gửi khi khiếu nại chờ quá N ngày.
- (2026-12-18, review phản ánh #5, để sau) Danh sách khiếu nại trả lịch sử đầy đủ (bản cũ đến 6000 ký tự × tối đa 20 lần sửa): chuyển `body` sang endpoint từng khiếu nại nếu trang chậm; huỷ phân tích AI còn đang xếp hàng khi khiếu nại bị rút.
- Phân quyền bậc `own` cho sửa / xoá testcase, tài liệu, bản nháp DocStudio (spec 21 §18.3): cần chốt "của mình" là người tạo hay người sửa cuối.
- Rà soát phân quyền (21 §19): cho admin đánh dấu "cố ý để vậy" một dòng (lead không nhận bộ Lead, người dùng bản sao của bộ có sẵn) để dòng đó thôi hiện; tải gộp membership / grant khi số người lớn (hiện mỗi người một lượt `load_principal`).
- (2026-12-22, phản ánh #7) *Trang UI* đọc bằng trình duyệt chạy ngầm: chỉ làm khi QA xác nhận ảnh chụp không đủ; cần tài khoản test, mạng nội bộ và chặn mọi request ghi trên Production.
- (2026-12-25, spec 37 §5) Lượt review chính mở repo tài liệu / ADR của dự án (hiện chỉ bước phân tích khiếu nại và kiểm đóng mở): thêm một lượt tải archive cho mỗi review; hoặc dựng mục lục ADR (mã, tiêu đề, trạng thái) có cache để đưa vào prompt review.
- (2026-12-25, spec 37 §3) Finding "có từ trước" và finding trùng hiện là ghi chú trong review: một bảng "nợ kỹ thuật của repo" gom các ghi chú đó theo file để có người nhận xử lý.
