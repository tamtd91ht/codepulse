# CodePulse – Bộ spec cho AI Agent xây dựng tool đánh giá chất lượng code

> Tên tạm: **CodePulse**. Ý tưởng lấy từ Apache DevLake (collector → domain layer → metrics → dashboard), bổ sung **AI code review có chấm điểm & phân loại severity** theo từng member.

## Mục tiêu một câu
Tự động thu thập commit/MR từ GitLab, cho AI review từng thay đổi, chấm điểm + phân loại lỗi (critical/high/medium/low/info), gắn về từng member, rồi tổng hợp báo cáo theo tuần/tháng.

## Thứ tự đọc & thực hiện (BẮT BUỘC theo thứ tự)

| # | File | Nội dung | Trạng thái |
|---|---|---|---|
| 0 | `AGENTS.md` | Quy tắc làm việc cho AI agent | [ ] |
| 1 | `01_PRD.md` | Yêu cầu sản phẩm, phạm vi, tiêu chí thành công | [ ] |
| 2 | `02_ARCHITECTURE.md` | Kiến trúc, tech stack, cấu trúc thư mục | [ ] |
| 3 | `03_DATA_MODEL.md` | Schema database (DDL) | [ ] |
| 4 | `04_GITLAB_COLLECTOR.md` | Thu thập dữ liệu GitLab (API + webhook) | [ ] |
| 5 | `05_IDENTITY_TEAM_MAPPING.md` | Gộp tài khoản → người → team | [ ] |
| 6 | `06_AI_REVIEW_ENGINE.md` | AI review: rubric, prompt, JSON output | [ ] |
| 7 | `07_STATIC_ANALYSIS.md` | (Tuỳ chọn) Semgrep/SonarQube bổ trợ | [ ] |
| 8 | `08_SCORING_AGGREGATION.md` | Công thức điểm, tổng hợp tuần/tháng | [ ] |
| 9 | `09_API.md` | REST API nội bộ | [ ] |
| 10 | `10_DASHBOARD_REPORTS.md` | Dashboard & báo cáo định kỳ | [ ] |
| 11 | `11_SECURITY_PRIVACY.md` | Bảo mật, quyền, quyền riêng tư | [ ] |
| 12 | `12_TESTING_QA.md` | Chiến lược test, dữ liệu mẫu | [ ] |
| 13 | `13_DEPLOYMENT_OPS.md` | Docker, cấu hình, vận hành | [ ] |
| 14 | `14_TASKS_CHECKLIST.md` | **Checklist tổng theo phase – agent tick khi xong** | [ ] |
| 15–18 | `15_TELEGRAM_BOT.md`, `16_NOTIFICATION_WEBHOOKS.md`, `17_TECHLEAD_REVIEW.md`, `18_DEEP_REVIEW.md` | Mở rộng theo yêu cầu người dùng (10/2026) | [ ] |
| 19 | `19_REVIEW_KNOWLEDGE.md` | **Tri thức review theo dự án (biên dịch `.claude`) + luồng review v2** – thay các mục tương ứng của 06/08/17/18 | [ ] |
| 20 | `20_ENGINEERING_INSIGHTS.md` | **Engineering Insights (luồng làm việc, tải review, rủi ro tri thức, DORA) + hồ sơ bằng chứng cá nhân** – không điểm tổng cá nhân; tách khỏi điểm review của 08 | [ ] |
| 21–22 | `21_PERMISSIONS.md`, `22_CRITERIA_SCORING.md` | Phân quyền theo bộ quyền; bộ tiêu chí chấm điểm có trọng số | [ ] |
| 23 | `23_MEMBER_REPORT.md` | **Báo cáo thành viên và export** (tổng quan, theo tiêu chí, Excel / in) | [ ] |
| 24 | `24_IN_APP_NOTIFICATIONS.md` | **Thông báo trong ứng dụng**: chuông, toast realtime (SSE), lịch sử | [ ] |
| 25 | `25_DPI_SCORECARD.md` | **Đánh giá hiệu suất Developer hàng tháng (DPI)**: 70 tự động + 30 quản lý, quy trình tháng, báo cáo R1–R6 | [ ] |
| 26 | `26_MCP_SERVER.md` | **MCP server cho Claude Code**: đọc finding critical/high theo người/commit/MR, gửi yêu cầu đóng sau khi sửa; token cá nhân | [ ] |
| 29 | `29_PROJECT_DOCS.md` | **Tài liệu dự án**: tải nhiều file (Word/PDF/Markdown/Excel), hiển thị thống nhất có mục lục, tìm không dấu, phiên bản + so sánh + khôi phục, mẫu tài liệu, độ đầy đủ | [ ] |
| 30 | `30_TESTCASES.md` | **Testcase**: kho testcase có cấu trúc + lịch sử, nhập/xuất Google Sheet / Excel, AI sinh và rà soát testcase, testcase cần test lại theo MR / đợt release, review nhắc thiếu test; **mô hình TestRail** (§13–§14): cây thư mục, dạng bước, bước dùng chung, milestone, cấu hình, test plan / run / kết quả, mã tự sinh | [ ] |
| 27 | `27_JIRA.md` | **Jira Data Center làm nguồn task cho DPI**: chỉ đọc, sync JQL, Story Points → độ phức tạp, nối issue ↔ MR theo key, chọn nguồn task gitlab/jira | [ ] |
| 32 | `32_FEEDBACK.md` | **Phản ánh & Đề xuất**: mọi người gửi lỗi / đề xuất; LLM phân loại thành bản .md trên cây Lĩnh vực ▸ Chức năng; người quản lý duyệt, tick chọn, export một file .md cho agent code | [x] |
| 33 | `33_PRESENCE.md` | **Trạng thái online**: mỗi tab giữ một WebSocket (HTTP dự phòng), gộp nhiều tab / thiết bị thành Online / Tạm vắng / Offline của từng người; lịch sử theo đoạn thời gian, thời lượng theo ngày; màn giám sát theo quyền `presence.view`. Hướng tiếp cận dùng lại được: `docs/PRESENCE_PATTERN.md` | [x] |
| 36 | `36_FINDING_FEEDBACK.md` | **Review & Finding**: sửa lỗi che chuỗi / cắt lý do / lệch dòng, tự phân tích lại khiếu nại đã sửa; bước kiểm mở mã nguồn, kết quả có cấu trúc, khiếu nại có loại + hạ mức, quy tắc mức độ được ép, sổ rủi ro, quét lại finding mở, Critical Board có trạng thái và hạn | [ ] |
| 37 | `37_REVIEW_CALIBRATION.md` | **Chuẩn chấm và finding lặp lại**: rubric v5 (model khai môi trường / thời gian khai thác / phạm vi / điều kiện, code ép bậc thang), lỗi có từ trước và finding trùng không tính lại, sổ rủi ro vào prompt kèm mã ADR, repo tài liệu mở khi phân tích khiếu nại, hai mốc commit, tham số hệ thống của dự án | [ ] |
| 38 | `38_DOCSTUDIO_QC.md` | **DocStudio cho Lead QC**: xác nhận khi xoá có nêu ảnh hưởng, bản thay đổi kho duyệt một lần, CRUD trên cây, soạn test case tại chỗ, quy trình duyệt có chặn, tổng quan và truy vết | [ ] |
| 35 | `35_DOCSTUDIO.md` | **DocStudio**: kho nghiệp vụ có phiên bản (import tài liệu → AI tách mục, gắn nhãn mới/đổi/trùng/mâu thuẫn → duyệt), sinh BRD / SRS theo mẫu, test case (vào module Testcase, CSV/Excel), script automation qua command `.claude` + MR; ma trận truy vết, cờ cần sinh lại; quyền `docstudio.use/approve/config` | [x] |
| 34 | `34_GITHUB.md` | **Nguồn GitHub** (task 6.4): kết nối github.com / GitHub Enterprise bằng PAT; sync commit, PR, timeline, Actions, deployment, issue vào cùng bảng; AI review PR/commit, comment tổng + inline lên PR, webhook ký HMAC; client GitHub trả dữ liệu dạng GitLab | [x] |

## Cách dùng với AI agent
1. Copy toàn bộ thư mục này vào `docs/specs/` của repo mới.
2. Prompt khởi động gợi ý:
   > "Đọc `docs/specs/AGENTS.md` và `docs/specs/00_README.md`, sau đó thực hiện lần lượt các task trong `14_TASKS_CHECKLIST.md`. Sau mỗi task: chạy test, tick checkbox, ghi chú vào `PROGRESS.md`. Dừng lại hỏi tôi khi gặp mục đánh dấu `[DECISION]`."
3. Mỗi phase xong → review thủ công trước khi cho agent làm phase tiếp.

## Ánh xạ ý tưởng từ DevLake
| DevLake | CodePulse |
|---|---|
| Plugin GitLab (collector/extractor/converter) | `collector/gitlab` 3 bước: raw → tool layer → domain |
| Domain layer (`commits`, `pull_requests`…) | Bảng chuẩn hoá trong `03_DATA_MODEL.md` |
| Team Configuration (`users`, `accounts`, `teams`) | `05_IDENTITY_TEAM_MAPPING.md` |
| SonarQube plugin (`cq_issues`) | `07_STATIC_ANALYSIS.md` |
| Metrics PR Review Time, PR Size, Build Success Rate | `08_SCORING_AGGREGATION.md` |
| Grafana dashboards | `10_DASHBOARD_REPORTS.md` |
| Blueprint / Pipeline (lịch thu thập) | Scheduler trong `02_ARCHITECTURE.md` |
