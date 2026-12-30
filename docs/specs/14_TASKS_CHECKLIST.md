# 14 – Master Task Checklist

> Agent tick `[x]` khi xong + ghi `PROGRESS.md`. Mỗi phase kết thúc bằng **Demo checkpoint** – dừng chờ người dùng xác nhận.

## Phase 0 – Chốt quyết định `[DECISION]`
- [x] LLM provider & có được gửi code ra ngoài không (01, 11) → Claude Code CLI (`claude -p`) chạy trên worker; code được gửi tới Anthropic
- [x] Review theo MR / cả commit trực tiếp (01) → cả MR và commit push thẳng lên `main`
- [x] Dashboard: Grafana hay web app (10) → web app Next.js
- [x] Auth: JWT nội bộ hay SSO GitLab (09) → SSO GitLab (OIDC)
- [x] Ai xem được điểm cá nhân (11) → chỉ bản thân + lead
- [x] Trọng số severity & luật điểm sàn critical (08) → giữ trọng số mặc định; có critical → score ≤ 50

## Phase 1 – Nền tảng (≈ 1 tuần)
- [x] 1.1 Khởi tạo repo, cấu trúc thư mục, Makefile, Docker Compose (02)
- [x] 1.2 Config bằng pydantic-settings, `.env.example` (13)
- [x] 1.3 Migration toàn bộ schema (03)
- [x] 1.4 Mã hoá secret, logging JSON, healthcheck
- [x] 1.5 CI: lint + test
- [x] **Demo**: `make up` chạy, `/healthz` OK, DB có đủ bảng

## Phase 2 – Thu thập dữ liệu (≈ 1–2 tuần)
- [x] 2.1 GitLab client: phân trang, retry, rate-limit (04)
- [x] 2.2 Collect → raw: commits, MRs, MR diffs/commits/notes, pipelines
- [x] 2.3 Extract/convert → domain; tính `first_review_at`, `review_rounds`
- [x] 2.4 Backfill + incremental sync qua scheduler
- [x] 2.5 Webhook endpoint + dedupe + enqueue
- [x] 2.6 Identity: auto-link, import CSV, trang unmapped (05)
- [x] 2.7 CLI: connections, projects, register-webhook, sync, identity import
- [ ] **Demo**: sync 1 project thật, xem commit/MR gắn đúng người – bỏ qua theo quyết định người dùng (2026-10-22)

## Phase 3 – AI Review (≈ 2 tuần)
- [x] 3.1 `LLMProvider` + 1 provider đã chọn + `FakeLLMProvider` (06)
- [x] 3.2 Lọc file, che secret, chunking diff + lấy context
- [x] 3.3 Prompt + rubric v1 + JSON schema + parser/repair
- [x] 3.4 Hậu xử lý: kiểm tra dòng, confidence, fingerprint dedupe
- [x] 3.5 Worker review MR/commit, trạng thái, superseded khi MR update
- [x] 3.6 Theo dõi token/chi phí + ngân sách tháng
- [x] 3.7 Đăng comment tổng lên MR (bật theo project)
- [x] 3.8 Bộ eval + `make eval` đạt ngưỡng (12)
- [ ] **Demo**: mở MR test có lỗi SQLi → nhận comment critical trong ≤ 2 phút

## Phase 4 – Chấm điểm & Tổng hợp (≈ 1 tuần)
- [x] 4.1 Công thức review_score + test bảng (08)
- [x] 4.2 Metric quy trình: review time, MR size, rounds, build success
- [x] 4.3 Aggregator tuần/tháng cho user & team (upsert, timezone)
- [x] 4.4 Fix rate qua fingerprint
- [x] 4.5 Quality index + MIN_SAMPLE + delta kỳ trước
- [x] 4.6 CLI recompute
- [ ] **Demo**: bảng metric 4 tuần gần nhất có số liệu hợp lý

## Phase 5 – API, Dashboard, Báo cáo (≈ 2 tuần)
- [x] 5.1 REST API + RBAC + audit log (09)
- [x] 5.2 Dispute flow (API + UI tối thiểu) → recompute
- [x] 5.3 Dashboard: Team Overview, Member Detail, Critical Board, Admin (10)
- [x] 5.4 Báo cáo weekly/monthly (Markdown/HTML) + gửi Email/Slack
- [x] 5.5 Báo cáo cá nhân riêng cho từng dev
- [ ] **Demo**: nhận báo cáo tuần thật qua Slack/email

## Phase 6 – Mở rộng (tuỳ chọn)
- [x] 6.1 Semgrep / Gitleaks (07, phương án C, user 2026-11-12: gợi ý cho AI, chưa tính điểm); SonarQube để sau khi có
- [x] 6.2 Inline discussion trên MR cho critical/high (06; cờ `post_mr_inline` theo repo, mặc định tắt)
- [x] 6.3 AI tóm tắt "điểm mạnh / cần cải thiện" mỗi tháng cho từng dev – làm thay bằng 9.11 (bản nháp AI của hồ sơ bằng chứng, 20 §6.4)
- [x] 6.4 Collector GitHub (implement interface `Collector`) – thu thập + AI review, github.com + GHES, PAT (34)
- [x] 6.5 Chỉ số DORA (deploy frequency, lead time, CFR, MTTR) như DevLake – làm ở 9.8 + 9.9 (20 §4.10, §5.2–5.3)

## Phase 7 – Hardening & Go-live
- [x] 7.1 Checklist bảo mật & privacy hoàn tất (11)
- [x] 7.2 Monitoring + cảnh báo + backup (13)
- [x] 7.3 Runbook + tài liệu người dùng
- [ ] 7.4 Pilot 1 team 2 tuần → thu feedback, chỉnh rubric/trọng số
- [ ] 7.5 Rollout toàn bộ team

## Phase 8 – Tri thức review theo dự án & luồng review v2 (19)
- [x] 8.1 Bảng `review_knowledge` + `review_knowledge_edits`, model, migration (19 §3.4)
- [x] 8.2 `app/review/knowledge.py`: schema RK, tầng tài liệu (biên dịch không tool, theo lô), gộp hai cấp dự án/repo, trần token, áp sửa tay (19 §3.1–3.3)
- [x] 8.3 Job `build_knowledge_job` + API refresh/versions/approve/edits + audit; review đầu tiên tự dựng; đánh dấu cũ theo sha (19 §3.4–3.5)
- [x] 8.4 Dashboard: thẻ Tiền đề review + nút Rà soát lại dự án + trang chi tiết RK (nguồn, tắt/sửa, Đã bỏ, Mâu thuẫn, Duyệt) (19 §3.5)
- [x] 8.5 Review nạp RK thay trích `.claude` (`claude_kit` chỉ còn fallback khi chưa có RK); `signals.py` chọn checks theo diff; basis.knowledge (19 §4.1)
- [x] 8.6 Eval tự sinh theo dự án `eval --project` + chạy lại eval chung trên rubric hiện tại (19 §5)
- [ ] **Demo**: bấm Rà soát lại trên 1 repo omicx → xem RK, review 1 commit thấy rule_id trỏ về RK
- [x] 8.7 Luồng v2: checkout một lần, [1] review agentic với RK, [1'] dự phòng không tool, chunk 60k (19 §4.1–4.2)
- [x] 8.8 [2] Kiểm chứng độc lập: cột `verified`/`verification`, bằng chứng = dòng không đổi, `rejected` giữ dòng (19 §4.3)
- [x] 8.9 Rubric v4, điểm chỉ tính finding đã kiểm chứng, verdict `needs_human`; comment MR/Telegram/webhook/UI hiện mức mới (19 §4.4–4.5)
- [x] 8.10 Vận hành: transaction tách ba, RateLimiter Redis, đổi tên `DEEP_REVIEW*` → `REVIEW_AGENT*` (19 §4.6, §8) — còn nợ: Admin chọn model từng bước
- [x] 8.11 Thống kê theo rule (chết/nhiễu), tab So với bản trước, tầng thăm dò mã, tự biên dịch theo cờ (19 §3.2, §5)
- [x] 8.12 Đo trước/sau trên DB thật (chi phí, thời gian, ignored_verifications, dispute, lệch điểm) và chỉnh trần (19 §5)
- [ ] **Demo**: cùng 30 commit chạy luồng cũ và v2 → precision theo severity, chi phí/review, lệch điểm khi review lại

## Phase 9 – Engineering Insights & hồ sơ bằng chứng (20) – người dùng yêu cầu 2026-11-03
- [x] 9.1 Spec 20 + mục lục 00 + checklist
- [x] 9.2 `app/insights/flow.py`, `pipelines.py`, `confidence.py` – hàm thuần + test bảng (20 §4.2–4.8, §7)
- [x] 9.3 API `/insights/flow`, `/insights/flow/mrs`, `/insights/review-load` + test quyền (20 §8–9)
- [x] 9.4 Dashboard `/insights`: Luồng làm việc, Tải review (20 §10)
- [x] 9.5 Bảng `commit_files` + converter + CLI `insights backfill-files` (20 §5.1)
- [x] 9.6 `knowledge.py` + API `/insights/knowledge` + tab Rủi ro tri thức (20 §4.9)
- [ ] **Demo**: một dự án thật – 4 chặng 8 tuần gần nhất, top MR chờ, bus factor
- [ ] 9.7 USER_GUIDE "Insights đo gì và không đo gì" + pilot 2–3 team (20 §12) – tài liệu xong (USER_GUIDE §6, §6a; `docs/PILOT.md`: chọn team, chuẩn bị, nhịp tuần, khảo sát, ngưỡng); còn việc tổ chức pilot thật
- [x] 9.8 Deployments collector + DORA (20 §4.10, §5.2; D2 đã chốt: tier production)
- [x] 9.9 Incident từ GitLab (20 §5.3; D3 cập nhật: bản tối thiểu, không Jira, không task)
- [x] 9.10 Hồ sơ bằng chứng: model, job draft, API, UI, audit (20 §6; D1 coaching, D4 bản thân + lead + admin)
- [x] 9.10b Hồ sơ: MR chạm module một người nắm, commit thẳng lên nhánh chính, cảnh báo account chưa gắn người (20 §6.2)
- [x] 9.12 Lấp dữ liệu Insights cho repo đã sync trước Phase 9 (tự chạy một lần, nút admin, CLI; RUNBOOK §16)
- [x] 9.11 Bản nháp AI cho hồ sơ (20 §6.4; thay 6.3)

## Phase 10 – Review qua MCP, tệp quy tắc, tài liệu dự án – người dùng yêu cầu 2026-11-11
- [x] 10.1 MCP `request_review` + `get_review_status`, scope `reviews:request`, giới hạn `mcp_reviews_per_day`, trigger `mcp` vào hàng ưu tiên; tách `queue_commit` dùng chung với trang Yêu cầu review (26 §22)
- [x] 10.2 Hướng dẫn › Tích hợp MCP mục 8 + lệnh `/review-push`; ô tick token; cấu hình hạn mức trong Admin › Cấu hình review (26 §22.5)
- [x] 10.3 Tệp quy tắc dự án: bảng `review_rule_files`, nhập .md/.txt/.doc/.docx nhiều file, đưa vào prompt như nguồn riêng; đọc .doc bằng thư viện chuẩn (17 §1b)
- [x] 10.4 Tài liệu dự án: model + migration + quyền `docs.view`/`docs.edit`, chuyển đổi 7 loại file (thêm .pdf bằng pypdf), phiên bản, tìm toàn văn không dấu, mẫu (29 §3–§9)
- [x] 10.5 Màn `/docs`: cổng 3 cột, tải nhiều file, trình soạn song song, lịch sử + so sánh + khôi phục, xem PDF gốc, độ đầy đủ, in (29 §5–§6)
- [x] 10.6 Tổng hợp từ link (AI): bản nháp tạo mới / bổ sung / nâng cấp theo mẫu chuẩn, link web và GitLab của repo trong dự án, duyệt + so sánh + sửa rồi lưu phiên bản nguồn `link`, nguồn của tài liệu (29 §12); nguồn là file tải lên (29 §12.8) hoặc văn bản dán (29 §12.9) hoặc ảnh chụp màn hình (29 §12.10)
- [x] 10.7 Ảnh trong tài liệu: dán / kéo thả / chọn ảnh trong trình soạn, `asset:<id>`, ảnh ngoài hiện thành link (29 §13); đổi cỡ ảnh (29 §13.1), kéo góc ảnh (29 §13.2), căn ảnh (29 §13.3), chữ chảy quanh ảnh (29 §13.4)
- [x] 10.8 Bảng trong trình soạn: chọn kích thước, thanh bảng (hàng, cột, căn cột, dàn thẳng), dán ô từ Excel (29 §14)
- [x] 10.9 Xoá tài liệu trên thanh công cụ (29 §15); giữ link khi nhập Google Docs/Sheets, .docx, .xlsx, web (29 §16); một tài liệu cho nhiều dự án (29 §17)
- [x] 10.9a Tài liệu: chọn nhiều dự án ngay khi thêm; mã, loại, nhãn không bắt buộc trong mục Nâng cao, hiện ở chi tiết, tìm được; thời gian thêm / cập nhật (29 §19)
- [x] 10.9b Tài liệu qua MCP: `list_docs` / `search_docs` / `get_doc` theo việc (dev, test, ops), `create_doc` / `update_doc` theo mục / `set_doc_info` với scope `docs:write`; bản nháp AI nhận dự án, mã, loại, nhãn; lọc cây theo loại / nhãn (29 §19 bổ sung, §20; 26 §23)
- [x] 10.9c Nâng cấp danh mục quyền (21 §14): bậc `project` cho `metrics.person` / `evidence.*` / `presence.view` / `finding.close_manual`; quyền mới `audit.view` (trang Audit log), `project.members`, `jira.view` / `jira.sync`, `docs.archive`, `tasks.export` / `tests.export`, `mcp.self`; nhạy cảm theo phạm vi; lưu trữ bộ quyền; `permissions-snapshot(-diff)`
- [x] 10.9d Tài liệu phân quyền trong menu Hướng dẫn (21 §15): trang `/guide/permissions`, bảng tra sinh từ danh mục (`app/permissions/guide.py` → `dashboards/web/lib/permission-catalog.json`, có test so khớp).
- [x] 10.10 Testcase: bộ + testcase + lịch sử + bộ dùng chung nhiều dự án, quyền theo `docs.*`, nhập Google Sheet / .xlsx / .csv (đoán cột, sửa cột, nhập lại theo mã), xuất .xlsx / .csv có cột chạy test, độ phủ (30 §3–§5, §10–§11)
- [x] 10.11 AI testcase: sinh từ tài liệu / Jira / link / văn bản / file, rà soát bộ, phân tích MR; testcase cần test lại theo MR (Jira, glob vùng code, file test tự động) + tab "Cần test lại" + thẻ trên trang review; khối GỢI Ý KIỂM THỬ trong prompt review (30 §6–§9)
- [x] 10.12 Mô hình TestRail (30 §13–§14): cây thư mục, template Steps + bước dùng chung, type / estimate / milestone, mã tự sinh C/R/T/P/M/SS, milestone, cấu hình, test plan, test run, ghi kết quả từng bước, lịch sử kết quả, nhập/xuất TestRail CSV, run từ Cần test lại
- [x] 10.13 Testcase nâng cấp giai đoạn 1 (30a, 30 §15): G11 API token + OpenAPI + webhook, G1 kết quả CI + flaky + CLI, G2 liên kết Jira / code quy mô lớn + ma trận truy vết
- [x] 10.14 Testcase nâng cấp giai đoạn 2 (30a, 30 §15): G3 bug Jira từ kết quả, G4 báo cáo + lịch gửi, G6 trạng thái tuỳ biến + Skipped + đính kèm + chỉ người được giao
- [x] 10.15 Testcase nâng cấp giai đoạn 3 (30a, 30 §15.8–§15.11): G5 trường tuỳ biến, G7 vai trò + quy trình duyệt, G10 thao tác hàng loạt + tìm & thay + hoàn tác + AI tìm trùng
- [x] 10.16 Testcase nâng cấp giai đoạn 4 (30a, 30 §15.12–§15.16): G8 BDD + Exploratory, G9 baseline, G12 audit log, G13 tham số hoá
- [x] 10.18 Task: quản lý task gắn git và code review, độc lập với Jira — không gian, workflow, Board, Backlog + sprint, báo cáo, phiên bản, trường tuỳ biến, git sync + luật tự chuyển, smart commit, MCP, AI (31)
- [x] 10.24 Task roadmap P3 – testcase phủ task, DoD, sẵn sàng phát hành, retest (31 §19.4)
- [x] 10.27 Task đợt 2: tin cậy, một màn hình, nhanh tay, QA, nhân rộng, thông báo & quy tắc, đánh giá sprint, đồng bộ team GitLab (31 §20)
- [x] 10.26 Task roadmap: quy tắc tự động, thông báo task (31 §19.7); lọc bằng câu, phím tắt, mật độ, điện thoại (31 §19.8)
- [x] 10.25 Task roadmap P4 (Sprint Health, tổng quan đa dự án) và P5 (mẫu dự án, Kanban) (31 §19.5-19.6)
- [x] 10.23 Task roadmap P2 – Hằng ngày: Việc của tôi, Board swimlane/WIP/tuổi/tạo nhanh, Ctrl+K, sức chứa, Sức khoẻ task (31 §19.3)
- [x] 10.22 Task roadmap P1 – Thoát Jira: bug từ testcase thành task, nhập từ Jira, mã Jira cũ vẫn nối (31 §19.2)
- [x] 10.21 Task roadmap P0 – Nền tảng: resolution, cycle time, Epic bar, sub-task theo cha, SP, Thành phần, bộ quyền theo team (31 §19.1, 21 §11)
- [x] 10.20 Task: mức ưu tiên riêng của dự án (như Jira), lọc ưu tiên trên Board, báo cáo theo ưu tiên (31 §18)
- [x] 10.19 Task: phân quyền như Jira (13 quyền, 31 §4.1) và đính kèm file, ảnh — dán ảnh chụp, kéo thả, ảnh trong mô tả / bình luận (31 §17)
- [x] 10.17 Lead / Manager dự án tự quản trị dự án: dự án tạo trước chưa có repo, vai trò Lead/Manager dự án, thêm repo, cấu hình repo, repo .claude, file quy tắc, màn Quản trị dự án (21 §10)
- [x] 10.28 Trạng thái online (33): socket presence mỗi tab + HTTP dự phòng, gộp nhiều tab / thiết bị, `presence_segments` + sweeper + mốc an toàn, quyền `presence.view` (own / team / all), màn `/presence` với timeline theo ngày, giữ 180 ngày; tài liệu dùng lại `docs/PRESENCE_PATTERN.md`
- [x] 10.30 DocStudio (35, người dùng yêu cầu từ phản hồi QA): kho nghiệp vụ có phiên bản + import có nhãn + duyệt + rollback (F1, F2); BRD / SRS theo mẫu, xuất .docx (F3, F4); test case vào Testcase, CSV / Excel; script automation qua command `.claude` + MR (F5); duyệt, góp ý, truy vết, cờ cần sinh lại (F6); quyền `docstudio.*`
- [x] 10.29 Đăng xuất cưỡng bức (33 §14): `users.session_epoch` + claim `sv`, `session_user` cho mọi đường vào, admin đá một tài khoản / tất cả (trừ mình), socket đóng 4401 và tab tự về `/login`, audit
- [x] 10.31 Sinh testcase từ tài liệu DocStudio (30 §16, phản ánh #6): chọn BRD / SRS (cả bài hoặc từng mục) và phạm vi kho làm nguồn, lưu nguồn theo từng testcase, cờ *Cần rà soát*
- [x] 10.32 DocStudio: thư viện nguồn theo cây Module → Chức năng, nguồn có phiên bản và 5 trạng thái, Đưa vào kho (35 §10, phản ánh #7)
- [x] 10.46 Phản ánh & Đề xuất: đính kèm tài liệu / ảnh (chỉ loại cho phép, kiểm cả nội dung), tải về khi xem (32 §11)
- [x] 10.33 DocStudio: AI đề xuất nơi gắn, kế thừa mục Chung, so với kho theo nút (35 §10)
- [x] 10.34 DocStudio: theo dõi trang công khai, link Figma (35 §10)
- [x] 10.35 DocStudio: sửa / xoá mục trong kho, góp ý; quyền thêm, sửa, xoá riêng cho từng nội dung (21 §18.3.7, 35 §3.1)
- [x] 10.36 Mọi module: quyền xoá riêng từng nội dung; sửa baseline, giờ làm, bằng chứng, mẫu Task, lịch gửi (21 §18.3.8)
- [x] 10.37 DocStudio › Import: xoá nhiều module / chức năng trong cây một lần (35 §10.4)
- [x] 10.38 DocStudio › Kho nghiệp vụ: thêm quy tắc bằng tay, quyền `docstudio.kb_add` (35 §3.1, 21 §18.3.9)
- [x] 10.39 DocStudio › Import: ô tick khi rê chuột ở cây và danh sách nguồn, xoá các mục đã chọn (35 §10.4)
- [x] 10.40 DocStudio › Import: tick và huỷ nhiều lần import ở bảng *Các lần import* (35 §10.4)
- [x] 10.41 DocStudio: tiến độ thật của việc chạy nền, tự phát hiện việc bị dừng (35 §11)
- [x] 10.42 DocStudio › Import nhanh hơn: AI trả lời gọn, chia phần nhỏ và chạy 2 phần cùng lúc (35 §10.5)
- [x] 10.43 DocStudio › Import: nhánh của cây hiện các mục đã có trong kho, không báo trống (35 §10.3)
- [x] 10.44 DocStudio › Import không dùng AI giữ nguyên bản gốc: đủ chữ, ảnh, file gốc; ghi rõ import nào dùng AI (35 §12.12)
- [x] 10.45 DocStudio › Tài liệu: chỉnh sửa và lưu nháp BRD / SRS AI sinh, có xem trước, không ghi đè nhau (35 §12.13)
- [ ] **Demo**: push 2 commit → `/review-push` trong Claude Code → thông báo review xong trên web; nhập 3 file quy tắc vào một dự án → review sau ghi "Tệp quy tắc …" trong Căn cứ review; tải 1 Word + 1 PDF vào Tài liệu dự án, tìm không dấu, sửa và khôi phục phiên bản; dán 1 link wiki + 1 link README GitLab → bản nháp → so sánh → lưu

## Phase 11 – Review & Finding: khiếu nại, đóng finding, Critical Board (36) – người dùng yêu cầu 2026-12-24
- [x] 11.1 Sửa lỗi: che chuỗi nuốt code giữa hai dấu nháy của comment, lý do khiếu nại bị cắt ở 3000 ký tự, số dòng lệch ở kiểm đóng, tự phân tích lại khi khiếu nại được sửa, chip quy tắc mức độ (36 §2)
- [x] 11.2 Phân tích khiếu nại và kiểm đóng mở được mã nguồn (checkout + Read / Grep / Glob) (36 §3), đọc được repo khác cùng dự án (D2)
- [x] 11.3 Kết quả có cấu trúc: cơ chế, mức đề xuất, hướng xử lý, bảng từng luận điểm (36 §3)
- [x] 11.4 Khiếu nại có loại; quyết định hạ mức; loại đã sửa / chấp nhận rủi ro đi luồng Đóng finding (36 §3)
- [x] 11.5 Mã lý do không đạt của yêu cầu đóng (36 §3)
- [x] 11.5a Commit sửa chưa vào nhánh mặc định: chờ hợp nhất rồi tự kiểm lại (36 §3, D7)
- [x] 11.6 Nút chạy lại hàng tồn, người dùng tự bấm (36 §3, D6)
- [x] 11.7 Quy tắc mức độ thêm tay và được code ép (36 §4) – ngưỡng: `[DECISION]` D3
- [x] 11.8 Sổ rủi ro đã chấp nhận (36 §4) – `[DECISION]` D3
- [x] 11.9 Gộp finding trùng vùng dòng trong một review (36 §4)
- [x] 11.10 Quét lại finding critical / high đang mở (36 §4), job 0h00 mỗi ngày (D6)
- [x] 11.11 Critical Board: trạng thái, hạn, nhóm theo gốc, cờ secret (36 §4, D1: 7 / 30 ngày)
- [x] 11.12 Quyết theo lô, nhắc quá hạn, nhãn tự khai, điểm tạm tính, ước tính chi phí (36 §5) – trần điểm: `[DECISION]` D4
- [ ] **Demo**: sửa một khiếu nại đã có phân tích → phân tích tự chạy lại; khiếu nại loại "sai mức" → lead hạ mức, điểm review đổi; Critical Board hiện trạng thái và hạn

## Phase 12 – DocStudio: AI là tuỳ chọn, màn hình theo mockup mới (35 §12) – người dùng yêu cầu 2026-12-24

- [x] 12.1 Mọi bước AI chỉ chạy khi người dùng chọn: đề xuất nơi gắn, Đưa vào kho, sinh BRD / SRS / test case (35 §12.1)
- [x] 12.2 Tab *Sinh tài liệu*: bước 1 chọn nhiều định dạng, bước 2 cây chọn phạm vi, gộp / tách, bảng *Tài liệu đã sinh* có lọc trạng thái (35 §12.2)
- [x] 12.3 Tab *Kho nghiệp vụ*: thư viện tài liệu đã duyệt theo module / chức năng, thanh phiên bản, ＋ để sinh; mục nghiệp vụ và lịch sử giữ ở một phân đoạn riêng
- [x] 12.4 Tab *Import*: thanh dự án, tìm và gập cây, nhóm nguồn kế thừa, thẻ loại nguồn, chọn nơi gắn trong form, *Đưa tất cả nguồn mới vào kho*, cột Phạm vi
- [x] 12.5 Tài liệu: gửi duyệt / trả lại / rút lại, tạo bản nháp mới từ bản đã duyệt (migration)
- [x] 12.6 Chia nhỏ nguồn theo chức năng; gói import theo module, duyệt / trả lại từng gói
- [x] 12.7 Test case: dạng Text / Steps, xuất theo mẫu, đồng bộ lại sang Testcase; Biên bản nghiệm thu

**Demo:** thêm một nguồn văn bản, Đưa vào kho không tick AI → một mục chờ duyệt, không có lượt gọi model; tạo khung BRD
từ kho; tick AI ở từng bước thì chạy như trước.


## Phase 13 – Chuẩn chấm mức độ, finding lặp lại, rủi ro đã biết, ADR (37) – người dùng yêu cầu 2026-12-25

- [x] 13.1 Rubric v5: model khai `exposure` (môi trường, thời gian khai thác, phạm vi, điều kiện), code ép bậc thang; bước phân tích khiếu nại dùng cùng chuẩn (37 §2)
- [x] 13.2 Lỗi có từ trước (`origin = pre_existing`) thành ghi chú, không tính điểm cho thay đổi hiện tại (37 §3)
- [x] 13.3 Finding trùng finding đang mở ở review khác của cùng repo: gắn `duplicate_of`, không tính lại (37 §3)
- [x] 13.4 Sổ rủi ro: mã ADR / ticket, mục toàn dự án, model nhìn thấy sổ và dẫn `risk:<id>`, gộp thành một ghi chú; phân tích khiếu nại đọc sổ (37 §4)
- [x] 13.5 Repo tài liệu / ADR của dự án luôn mở khi phân tích khiếu nại và kiểm đóng; khiếu nại nói có ADR phải dẫn mã / link (37 §5)
- [x] 13.6 Phân tích khiếu nại: hai mốc commit, tham số hệ thống của dự án, phân tích trước của cùng lỗi (37 §6)
- [x] 13.7 Hướng dẫn trong sản phẩm: rủi ro đã chấp nhận / đã sửa sau review đi luồng Đóng finding; chỗ chỉnh chuẩn chấm (37 §7)
- [ ] **Demo**: review một thay đổi chạm route thiếu kiểm tra thu hồi token đã có trong sổ rủi ro → một ghi chú dẫn mục sổ, không tính điểm; khiếu nại "đã có ADR" không dẫn mã bị từ chối khi gửi; phân tích khiếu nại hiện hai mốc commit

## Phase 14 – DocStudio cho Lead QC (38) – người dùng yêu cầu 2026-12-25

- [x] 14.1 Mọi thao tác xoá, huỷ import và rollback qua hộp xác nhận nêu ảnh hưởng; API cần cờ xác nhận (38 §3)
- [x] 14.2 Bản thay đổi kho: gom thêm / sửa / xoá / chuyển, gửi duyệt một lần, một phiên bản; hoàn tác
- [x] 14.2b Thùng rác 30 ngày cho mục, tài liệu và nguồn đã xoá
- [x] 14.3 CRUD ngay trên cây kho: chọn nhiều, chuyển mục cha, mã Rx / AC; tìm, lọc, so sánh phiên bản
- [x] 14.3b Kho: mức ưu tiên của quy tắc, sắp thứ tự, lọc "chưa có test case" và "mới đổi"
- [x] 14.4 Soạn test case tại chỗ, câu hỏi mở, rà soát theo ca; quy trình duyệt có chặn
- [x] 14.4b AI gợi ý ca (đề xuất), sinh lại không ghi đè, giao câu hỏi mở và tạo task Jira
- [x] 14.5 Import: xem trước và sửa, tách theo cấu trúc, chặn mục cả file / quá dài, cảnh báo sai nơi gắn, so bản mới, lịch sử đủ (38 §6)
- [x] 14.6 Tab Tổng quan; truy vết bấm được, đếm đúng, xuất Excel (38 §7)
- [x] 14.7 Nối với Testcase: nguồn theo bộ khi đồng bộ, "Cần test lại" theo nguồn đã đổi, biên bản nghiệm thu; đề xuất H5 chờ chọn (38 §8)
- [x] 14.8 Wizard, mẫu test case, URL, trạng thái trống

**Demo:** luồng nghiệm thu 1–7 ở phần 6 của file yêu cầu.

## Phase 15 – Gói phản ánh #10 đến #13 – người dùng yêu cầu 2026-12-25

- [x] 15.1 Import giữ file gốc, xem đủ hình và bảng, tải về đúng file, liệt kê file cũ thiếu bản gốc (38 §11; YC-1)
- [x] 15.2 Tài liệu có sẵn vào kho tài liệu, duyệt chung một luồng, Chưa phân loại, độ phủ (38 §11; YC-2)
- [x] 15.3 Khiếu nại: lý do ở mọi trạng thái, lần xem xét cuối, độ tin cậy theo mức, bổ sung sau từ chối (37 §10; YC-3)
- [x] 15.4 Phản ánh: trả lời câu hỏi, liên kết, ghi chú khi Đã xong, mở lại; AI đọc đính kèm, link (32 §12; YC-4, YC-6)
- [x] 15.5 Rà soát các phản ánh đã đóng #3, #4, #5, #7 (YC-5): `docs/RA_SOAT_PHAN_ANH_2026-12-25.md`; #8, #9 chờ nguyên văn, #511 đến #516 chờ kiểm trên production
- [x] 15.6 Đợt 2 sau review 28/12: tài liệu import được duyệt cùng lần import, thêm hàng loạt, độ phủ cấp module, SHA-256 và giới hạn 10 MB của file gốc, link phản ánh báo theo dòng (38 §12)
- [x] 15.7 Khiếu nại: kết quả ngay dưới finding ở trang review, lọc "còn bổ sung được", cần bổ sung khi từ chối hàng loạt, nhãn hạ mức (37 §10)

## Phase 16 – Testcase kiểu TestRail (30b) – phản ánh #14, người dùng yêu cầu 2026-12-28

- [x] 16.1 Máy chủ giai đoạn 1: lưu trữ / khôi phục ca, giao cho, tham chiếu, nguồn, kết quả của ca đọc từ test theo ngữ cảnh, cây Bộ → Section của dự án, sắp xếp và lọc mới, nhân bản (30b §3–§6)
- [x] 16.2 Giao diện giai đoạn 1: tab Testcase 3 cột (30b §7)
- [x] 16.3 Giai đoạn 2: import 4 bước, xuất mẫu OMICX 18 cột
- [x] 16.4 Giai đoạn 3: test run (tạo bằng chọn đích danh, màn chạy, đóng hàng loạt, chạy lại, xuất kết quả)

