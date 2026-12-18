# 34 – Nguồn GitHub (task 6.4)

> Người dùng yêu cầu 2026-12-18: thu thập **và** AI review cho repo GitHub; hỗ trợ github.com và
> GitHub Enterprise Server; xác thực bằng personal access token (classic hoặc fine-grained).

## 1. Phạm vi

| Có | Không (vẫn chỉ GitLab) |
|---|---|
| Kết nối GitHub (PAT), thêm repo bằng URL / `owner/repo` / id, nhập mọi repo của một org/user | Đăng nhập (SSO vẫn là GitLab OIDC, 09) |
| Sync định kỳ: commit, PR, comment/review/push của PR, GitHub Actions run, deployment, issue | Đồng bộ thành viên team theo group GitLab (`teams.gitlab_group_path`), nhập thành viên GitLab |
| AI review PR và commit (cùng luồng v2, RK, kiểm chứng, điểm) | Bảo vệ nhánh, tạo file mẫu của DPI readiness (trả lỗi "chưa hỗ trợ trên GitHub") |
| Comment tổng lên PR, discussion inline (06, 6.2) | Test report JUnit của pipeline (GitHub không có API tương đương) |
| Webhook GitHub (`push`, `pull_request`, `workflow_run`), ký HMAC | Wiki GitHub trong Tổng hợp từ link (29) |
| Link PR / commit / file đúng kiểu GitHub trên web, Telegram, thông báo, MCP | |

## 2. Thiết kế: client tương thích GitLab

- `Connection.kind` = `gitlab` | `github` (cột đã có, mặc định `gitlab`). Admin chọn khi thêm kết nối; không đổi được sau đó.
- `app/collector/github/client.py` – `GitHubClient(GitLabClient)`: **cùng các method** mà collector, review, comment, inline, MCP, Telegram… đang gọi, gọi GitHub REST rồi **trả dữ liệu theo dạng GitLab** (MR = PR, `iid` = số PR, note, pipeline, diff entry `old_path/new_path/diff/new_file/deleted_file/renamed_file`). Nhờ vậy `GitLabCollector`, `extract`, `Converter`, `ReviewService`, `comment`, `inline` dùng lại nguyên vẹn. *Lý do: ~30 module gọi client; một lớp chuyển đổi ở biên ít rủi ro hơn sửa từng module.*
- `app/collector/clients.py` – `make_client(kind, base_url, token, **kw)` là nơi duy nhất tạo client; mọi chỗ `GitLabClient(...)` cũ đi qua đây.
- Lớp raw (`raw_gitlab`) lưu payload **đã chuyển sang dạng GitLab** cho repo GitHub (extract đọc một dạng). Ghi chú trong docstring của bảng.
- URL: `base_url` là địa chỉ web (`https://github.com` hoặc `https://ghe.example.com`). API: `https://api.github.com` cho github.com, `<base_url>/api/v3` cho GHES. Repo được gọi qua `/repositories/{id}/…` (id bền khi repo đổi tên/chuyển owner); `projects.external_id` = id repo GitHub.
- Header: `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`. Phân trang theo `Link: rel="next"` (đã có). Rate limit: 403/429 có `x-ratelimit-remaining: 0` → chờ tới `x-ratelimit-reset` (tối đa `max_retry_after`) rồi thử lại như 429.

### 2.1 Ánh xạ

| GitLab (dạng trả về) | GitHub |
|---|---|
| project | `GET /repositories/{id}`: `path_with_namespace` = `full_name`, `web_url` = `html_url` |
| commits (`since`) | `GET /repositories/{id}/commits?since=` – **chỉ nhánh mặc định** (GitHub không liệt kê mọi nhánh); commit của PR vào qua PR |
| commit_diff / commit | `GET …/commits/{sha}` (`files[].patch` → `diff`; thiếu `patch` mà có thay đổi → `too_large`) |
| merge_requests | `GET …/pulls?state=all&sort=updated&direction=desc`, dừng khi `updated_at < updated_after`, trả theo thứ tự cũ → mới |
| MR state | `open` → `opened`; đã merge → `merged`; còn lại `closed` |
| mr_diffs | `GET …/pulls/{n}/files` |
| mr_notes | timeline `GET …/issues/{n}/timeline`: `commented`, `reviewed` (body hoặc trạng thái), `line-commented` → note thường; `committed` → note hệ thống `added 1 commit` (để `review_rounds` đếm vòng) |
| diff_refs | `base_sha` = `start_sha` = `base.sha`, `head_sha` = `head.sha` |
| pipelines | GitHub Actions runs: `conclusion` success/failure/cancelled/skipped → success/failed/canceled/skipped; `event` pull_request → `merge_request_event` |
| deployments / environments | `GET …/deployments` + status mới nhất; environment không có `tier` (dùng tên + `production_environment`); MR của deployment = PR chứa sha được deploy (`commits/{sha}/pulls`) |
| issues | `GET …/issues` (bỏ PR); không có `issue_type` → incident chỉ theo nhãn; `closed_by` = PR đã merge được nhắc trong timeline |
| user (public email) | `GET /user/{id}` → `public_email` = `email` |
| comment tổng | issue comment (`POST/PATCH …/issues/comments`) |
| discussion inline | review comment `POST …/pulls/{n}/comments` với `commit_id` = head, `path`, `line`, `side=RIGHT` |
| archive | `GET …/tarball/{sha}` (lọc thư mục `path` ở phía CodePulse) |
| hooks | `…/hooks` với `config.secret`, sự kiện `push`, `pull_request`, `workflow_run` |
| group_projects | `GET /orgs/{org}/repos`, không phải org thì `GET /users/{user}/repos` |

### 2.2 Id

Note, pipeline, deployment, issue, incident dùng id nguồn làm khoá chính. Id GitHub được đổi thành `GITHUB_ID_BASE + kind × 10¹³ + id` (`GITHUB_ID_BASE = 5 × 10¹⁴`, kind: 0 issue/run/deployment, 1 issue comment, 2 review, 3 review comment, 4 commit của timeline; commit không có id riêng nên id lấy từ băm `repo/PR/sha`, cùng commit ở hai PR thành hai note) – luôn < `JIRA_ID_OFFSET` (10¹⁵) nên issue GitHub vẫn được coi là issue của repo, và không đụng id GitLab. Client đổi ngược khi gọi GitHub (sửa comment, chi tiết run).

### 2.3 Danh tính

- Tài khoản GitHub: `accounts.kind = github_user`, `external_key` = id user GitHub, tên = `login`. Commit vẫn theo `git_email`.
- Autolink: email công khai của tài khoản GitHub như GitLab; noreply `<id>+<login>@users.noreply.github.com` gắn theo id.
- Quy tắc `<login>@<domain công ty>` chỉ dùng cho GitLab và GitHub Enterprise; **không** dùng trên github.com (ai cũng đăng ký được login bất kỳ).
- Id user chỉ duy nhất trong một máy chủ, nên một hệ thống chỉ nối **một máy chủ GitHub** (github.com *hoặc* một GHES; nhiều token trên cùng máy chủ thì được). Thêm kết nối GitHub tới máy chủ khác bị từ chối (409).
- Nhập thành viên (Admin › Người & Team) chỉ qua GitLab: tạo tài khoản `gitlab_user` dùng để đăng nhập, nên kết nối GitHub bị từ chối (400).

## 3. Webhook

`POST /api/v1/webhooks/github`: kiểm `X-Hub-Signature-256` (HMAC-SHA256 thân request, khoá = `webhook_secret` của kết nối GitHub có repo đó, so sánh hằng thời gian), dedupe theo `X-GitHub-Delivery` (7 ngày), allowlist IP như GitLab. Sự kiện được đổi sang dạng GitLab rồi vào `process_gitlab_event` cùng `project_id` đã xác định (không tra lại theo `external_id`, tránh trùng id giữa hai nguồn):

| GitHub | GitLab |
|---|---|
| `push` | `Push Hook` |
| `pull_request` `opened`/`reopened`/`synchronize`/`closed` (merged) | `Merge Request Hook` `open`/`reopen`/`update`/`merge` |
| `workflow_run` `completed` | `Pipeline Hook` |
| `ping`, khác | bỏ qua |

- PR từ fork (`head.repo.id` khác repo) không kích hoạt gì qua webhook – người ngoài mở PR trên repo công khai không tự gọi AI review; sync định kỳ vẫn thu thập PR đó. Push tag (`refs/tags/…`) bị bỏ qua.
- Thân request tối đa 25 MB; thiếu chữ ký `sha256=` bị từ chối (401) trước khi đọc JSON. Nếu đưa vào hàng đợi lỗi, khoá dedupe được xoá để GitHub gửi lại được.
- Token webhook GitLab không bao giờ được so với secret của kết nối GitHub.

## 4. Giao diện

- Admin › Kết nối: chọn **GitLab / GitHub**; GitHub: base URL mặc định `https://github.com`, gợi ý scope (classic: `repo`, `admin:repo_hook` nếu đăng ký webhook; fine-grained: Contents, Pull requests, Issues, Actions, Deployments read; Pull requests + Issues write nếu đăng comment; Webhooks write).
- Nhãn tài khoản `github_user` = "GitHub". Chữ "GitLab" trên form thêm repo đổi theo kết nối.
- Link web sinh qua `app/collector/links.py` (`mr_url`, `commit_url`, `blob_url`) theo loại kết nối: GitLab `/-/merge_requests/{iid}`, `/-/commit/{sha}`, `/-/blob/{sha}/{path}`; GitHub `/pull/{n}`, `/commit/{sha}`, `/blob/{sha}/{path}`.

## 5. Kiểm thử

- Unit: ánh xạ từng endpoint bằng respx (PR, files, timeline, runs, deployments, issues, comment, review comment, tarball, hooks, rate limit), mã hoá/giải id, webhook ký đúng/sai, đổi sự kiện.
- Integration (CI): sync một repo GitHub giả vào domain; review PR GitHub với `FakeLLMProvider`, comment + inline đăng đúng endpoint.

## 6. Giới hạn đã biết

- Commit ngoài nhánh mặc định và ngoài PR không được sync (review commit vẫn được khi có sha).
- Không có test report, không có `tier` của environment, incident chỉ theo nhãn.
- PR > 3000 file: GitHub chỉ trả 3000 file đầu.
- Danh sách Actions run lọc theo **thời điểm tạo**: run lưu ở trạng thái chưa xong (≤ 35 ngày, tối đa 100 run) được đọc lại từng cái mỗi lần sync. Deployment được đọc lại trong 7 ngày sau khi tạo (đợi duyệt, đang chạy).
- Note push được đặt giờ theo committer date của commit, không theo giờ push.
- Danh sách commit GitHub không có số dòng thêm/bớt (stats) nên cột LOC của commit chưa có khi chỉ sync danh sách.
