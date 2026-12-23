# 21. Phân quyền theo bộ quyền (permission sets)

> Yêu cầu người dùng 2026-11-03: "sinh ra bộ quyền, gán bộ quyền đó cho member (trừ admin là full quyền); bộ quyền theo các chức năng, gồm cả xem, xoá, sửa, chạy review…; làm một lần nhưng dùng được về sau".
> Quyết định, do người dùng giao chọn phương án tối ưu:
> - mỗi quyền có **phạm vi**;
> - bộ quyền gán **toàn hệ thống**, còn phạm vi dự án vẫn theo quyền `view`/`manage` dự án;
> - làm theo ba giai đoạn A, B, C, mỗi giai đoạn commit riêng.

## 1. Vì sao

Trước spec này, quyền được **ngầm suy** từ dữ liệu: admin, vai trò `lead`/`manager` trong team, quyền `view`/`manage` dự án, cờ `manage_all`. Có 149 endpoint, trong đó 90 cái chỉ admin dùng được, 72 cái tự kiểm tra bên trong. Mỗi lần đổi quyền lại phải sửa rải rác. Spec này đưa quyền về **một danh mục** và **một chỗ kiểm tra**. Admin tạo, sửa và gán bộ quyền mà không cần sửa code.

## 2. Mô hình

**Quyền = chức năng + hành động + phạm vi.**

- **Danh mục quyền** (`app/permissions/catalog.py`) nằm trong code. Mỗi quyền gồm:
  - `key` dạng `nhóm.hành_động`, ví dụ `dispute.decide`;
  - nhãn tiếng Việt và nhóm chức năng (để hiển thị);
  - loại: `flag` (có hoặc không) hoặc `scoped` (có phạm vi);
  - các phạm vi hợp lệ;
  - cờ `sensitive` cho quyền chạm tới dữ liệu cá nhân.
  
  Thêm chức năng mới chỉ cần thêm một dòng vào danh mục.
- **Phạm vi** (với quyền `scoped`), từ hẹp đến rộng:

| Phạm vi | Nghĩa |
|---|---|
| `own` | việc của chính mình |
| `team` | thêm người trong team mình lead hoặc manage (`lead_members` và người trong `managed_teams`) |
| `project` | thêm mọi người trong các dự án mình có quyền `manage` |
| `all` | mọi người trong các dự án mình truy cập được (admin: tất cả) |

  Dự án nào một người **truy cập được** vẫn do `project_grants` (`view`/`manage`) và `manage_all` quyết định. Phạm vi chỉ nói **trong đó** người ấy làm được tới đâu.

- **Bộ quyền** gồm bảng `permission_sets` (tên, mô tả, `builtin`, `auto_role`) và bảng `permission_set_items` (`set_id`, `permission`, `scope`).
- **Gán bộ quyền:** bảng `user_permission_sets` (`user_id`, `set_id`). Quyền hiệu lực của một người là **hợp** các bộ của họ; mỗi quyền lấy phạm vi rộng nhất. Không có quyền "cấm".
- **Bộ có sẵn** (`auto_role`): mỗi bộ làm sẵn cho một vai trò. ~~Người có vai trò tương ứng tự động có bộ đó~~ — **từ 2026-12-07 (§16) vai trò không tự cấp bộ nào**: bộ có sẵn cũng phải gán (cho người hoặc team) như bộ tự tạo, gỡ được; cột `auto_role` chỉ còn là gợi ý "bộ dành cho vai trò X". Admin có thể sửa nội dung bộ có sẵn: sửa bộ "Lead" thì mọi người đang được gán bộ đó đổi theo.

| Bộ có sẵn | Làm sẵn cho (gợi ý; từ §16 không tự gán) |
|---|---|
| Thành viên | mọi người đang hoạt động |
| Lead | người có vai trò `lead` trong một team |
| Manager | người có vai trò `manager` trong một team |
| Quản lý dự án | người có quyền `manage` ở ít nhất một dự án |
| Quản lý tổng | `users.manage_all` |
| Quản trị dự án | người là Lead hoặc Manager của ít nhất một dự án (§10) |

- **Admin** luôn có mọi quyền với phạm vi `all`, không qua bộ quyền.

## 3. Quy tắc cứng: không bộ quyền nào ghi đè

1. Không tự duyệt việc của mình: khiếu nại, yêu cầu đóng finding.
2. Người gửi yêu cầu mới được rút yêu cầu; tác giả thay đổi mới được khiếu nại hoặc gửi yêu cầu đóng.
3. Spec 20 P1–P8: không có điểm tổng cho từng người trên Luồng làm việc; tên người hiển thị theo `can_see_work`.
4. Ngân sách LLM và cổng `allow_external_llm` áp dụng với mọi người, kể cả admin.
5. Phải luôn còn ít nhất một admin đang hoạt động.

Quyền `sensitive` (xem đánh giá hoặc hồ sơ tháng của người khác, xem điểm lưu sẵn) cần xác nhận khi cấp, và mọi thay đổi bộ quyền đều ghi `audit_log` (`permission_set.*`).

## 4. Danh mục quyền (bản 1)

Trong cột Mặc định: **TV** = Thành viên, **L** = Lead, **M** = Manager, **QLDA** = Quản lý dự án, **QLT** = Quản lý tổng. Cột này tái tạo đúng hành vi trước spec 21.

| key | Chức năng | Loại / phạm vi | Mặc định |
|---|---|---|---|
| `overview.view` | Tổng quan dự án | flag | TV |
| `insights.view` | Luồng làm việc | flag | L, M, QLDA, QLT |
| `members.view` | Trang Thành viên (danh sách) | flag | L, M, QLDA, QLT |
| `evaluation.view` | Đánh giá từng người, heatmap | own/team/project/all · sensitive | TV own; L team; QLDA project; QLT all |
| `metrics.person` | Điểm tuần lưu sẵn của một người | own/team/all · sensitive | TV own; L team |
| `metrics.team` | Chỉ số team, hotspot, leaderboard, báo cáo | own/team/all · team gồm cả team manage | TV own (chỉ số team của mình; leaderboard và báo cáo cần team trở lên); L team; M team |
| `review.view` | Kết quả review, finding | own/team/project/all | TV own; L team; QLDA project; QLT all |
| `review.request` | Yêu cầu review commit | own/project/all | TV own; QLDA project; QLT all |
| `review.rerun` | Chạy lại review (tốn ngân sách LLM) | project/all | QLDA project; QLT all |
| `review.author` | Gắn tác giả cho review | project/all | QLDA project; QLT all |
| `finding.close_request` | Gửi yêu cầu đóng finding của mình | own | TV |
| `finding.close_decide` | Từ chối / xác nhận yêu cầu đóng (chạy AI kiểm: `finding.close_check`, đóng dù chưa đạt: `finding.close_override`, §18.3.3) | team/project/all · team gồm cả team manage | L team; M team |
| `finding.lower_far` | Hạ critical thẳng xuống low | team/project/all · team gồm cả team manage | M team |
| `finding.close_manual` | Đóng / mở lại finding thủ công | all | (chỉ admin) |
| `dispute.raise` | Khiếu nại finding của mình | own | TV |
| `dispute.decide` | Duyệt khiếu nại | team/project/all | L team |
| `dispute.ai_check` | Nhờ AI phân tích khiếu nại | team/project/all | L team |
| `evidence.view` | Hồ sơ tháng | own/team/all · sensitive | TV own; L team |
| `evidence.edit_self` | Viết phần của mình trong hồ sơ | own | TV |
| `evidence.lead` | Nhận xét, chốt, bản nháp AI của hồ sơ | team/all | L team |
| `knowledge.view` | Tiền đề review của repo | flag | TV |
| `knowledge.edit` | Làm mới, duyệt, sửa Tiền đề review | project/all | QLDA project; QLT all |
| `knowledge.shared` | Repo .claude dùng chung, làm mới hồ sơ dự án | flag | — |
| `gitlab_members.import` | Tra cứu, nhập người từ GitLab | flag | — |
| `telegram.self` | Liên kết Telegram của mình | flag | TV |
| `assistant.use` | Trợ lý Stetho | flag | M |
| `project.setup` | Quản trị dự án: thêm repo, cấu hình repo, repo .claude, file quy tắc, quy tắc review (§10) | project/all | **Quản trị dự án** project |
| `admin.connections` | Kết nối GitLab | flag | — |
| `admin.projects` | Dự án và repo: tạo, gom, theo dõi, sync, webhook, cấp quyền dự án | flag | — |
| `admin.people` | Người, team, tài khoản Git | flag | — |
| `admin.llm` | LLM, token, chi phí | flag | — |
| `admin.review_settings` | Cấu hình review | flag | — |
| `admin.insights` | Đồng bộ Insights, cấu trúc repo bằng AI | flag | — |
| `admin.notifications` | Webhook, bot Telegram | flag | — |
| `admin.commands` | Chạy command .claude | flag | — |
| `admin.purge` | Xoá dữ liệu | flag | — |
| `admin.permissions` | Tạo, sửa, gán bộ quyền | flag | — |
| `criteria.manage` | Tạo, sửa, nhân bản, lưu trữ bộ tiêu chí (spec 22) | flag | — |
| `criteria.assign` | Gán bộ tiêu chí cho dự án, tính lại (spec 22, migration b0c2d4e6f8a1) | project/all | QLDA project; QLT all |
| `report.member` | Báo cáo thành viên: tổng quan nhiều người và chi tiết một người (spec 23 §9, migration d2e4f6a8b0c3); phạm vi = số liệu của ai | own/team/project/all, nhạy cảm | TV own; Lead team; QLDA project; QLT all; Manager không |
| `report.export` | Xuất Excel báo cáo thành viên (cần thêm `report.member`) | flag | như `report.member` |

Dấu "—" nghĩa là không bộ có sẵn nào có quyền đó: chỉ admin, hoặc bộ do admin tạo.

## 5. Kiểm tra quyền

- `Principal.perms: dict[str, Scope | True]` được tính **một lần mỗi request** trong `load_principal`. Admin không cần tính: luôn đủ quyền.
- `Principal.can(key) -> bool` và `Principal.scope(key) -> Scope | None`.
- `Principal.covers(key, user_id, bp_id) -> bool` trả lời "có quyền `key` trên việc của `user_id` trong dự án `bp_id`". Hàm này thay các kiểm tra rải rác như `can_see_work`, `lead_members`, `_may_decide`.
- Endpoint khai báo bằng `Depends(require("key"))`. Với quyền `scoped`, endpoint còn gọi `covers(...)` trên đối tượng cụ thể.
- `/auth/me` trả `permissions` (key → phạm vi). Frontend dùng `can("key")` cho menu và nút bấm. Các cờ cũ (`insights`, `members_page`, `command_runs`) được giữ trong giai đoạn chuyển tiếp, rồi bỏ ở giai đoạn C.

## 6. Giai đoạn

| Giai đoạn | Nội dung | Hành vi |
|---|---|---|
| **A** | Danh mục; 3 bảng + migration (seed các bộ có sẵn đúng cột Mặc định); `Principal.perms/can/scope/covers`; `require()`; `/auth/me.permissions`; test resolve | **không đổi** |
| **B1** | Review, finding, đóng finding, khiếu nại (`reviews`, `commits` (phần review), `closures`, `disputes`, `activity`, `review_reports`) dùng `require`/`covers` | không đổi (test hiện có giữ nguyên) |
| **B2** | Insights, đánh giá, chỉ số, hồ sơ tháng (`insights`, `evaluation`, `metrics`, `overview`, `evidence`) | không đổi |
| **B3** | Tri thức, GitLab members, Telegram, assistant, commands (`knowledge*`, `claude_repo`, `members`, `telegram`, `assistant`, `commands`, `commits` phần hồ sơ) | không đổi |
| **B4** | Admin (`admin`, `llm`, `settings`, `purge`, `notifications`): `AdminPrincipal` → `require("admin.*")` | không đổi (mặc định chỉ admin) |
| **C** | API quản lý bộ quyền (`/admin/permission-sets`, gán người, xem trước quyền hiệu lực); trang Admin › Phân quyền (ma trận chức năng × phạm vi, nhân bản, gán hàng loạt, cảnh báo quyền nhạy cảm); frontend chuyển sang `can()` | admin bắt đầu tuỳ biến |

Mỗi giai đoạn: lint, mypy, toàn bộ test qua, rồi commit và push. Giai đoạn B thêm **test ma trận**: với mỗi bộ có sẵn, kết quả cho phép/từ chối của các endpoint chính phải đúng như trước.

## 7. Giai đoạn C: API và màn Phân quyền

Mọi endpoint cần `admin.permissions` (mặc định chỉ admin):

| Endpoint | Việc |
|---|---|
| `GET /admin/permissions/catalog` | danh mục theo nhóm chức năng (nhãn, phạm vi, flag, sensitive), nhãn phạm vi |
| `GET /admin/permission-sets` | các bộ kèm items và số người (bộ có sẵn: người có vai trò đó, trừ admin; bộ tự tạo: người được gán còn hoạt động) |
| `POST /admin/permission-sets` | tạo; `from_set_id` để nhân bản (lấy items và mô tả của bộ nguồn) |
| `PATCH /admin/permission-sets/{id}` | tên, mô tả, items (thay cả danh sách) |
| `DELETE /admin/permission-sets/{id}` | chỉ bộ tự tạo |
| `PUT /admin/permission-sets/{id}/users` | thay người được gán; chỉ bộ tự tạo |
| `GET /admin/users/{id}/permissions` | xem trước quyền hiệu lực và bộ nào cho mỗi quyền |

Quyết định (người dùng giao chọn):
- Bộ có sẵn: sửa được items và mô tả; không đổi tên, không đổi `auto_role`, không xoá, không gán tay.
- Quyền `sensitive` cần `confirm_sensitive=true` khi **cấp mới hoặc nới phạm vi** (tạo, sửa, gán người mới), không thì 422 kèm danh sách. Nhân bản không cần, vì bản sao chưa cấp cho ai.
- Người giữ `admin.permissions` mà không phải admin: không cấp quyền mình không có (hoặc rộng hơn mình), không cấp `admin.permissions`, không thêm quyền vào bộ mình đang giữ, không tự gán mình.
- Không request nào tạo ra admin: admin vẫn chỉ là `ADMIN_EMAILS`; body không nhận `builtin`, `auto_role` (trường lạ bị 422).
- Mỗi thay đổi ghi `audit_log`: `permission_set.create|update|delete|assign`.
- Màn Admin › Phân quyền: hai tab con "Bộ quyền" (danh sách + ma trận) và "Quyền hiệu lực". Menu và nút ở các trang khác chuyển sang `can()` ở bước sau.

## 8. Chốt sau giai đoạn B (2026-11-03)

Giai đoạn B tìm thấy những chỗ bản 1 của §4 vượt quá hành vi cũ. Các bộ có sẵn được chỉnh lại theo bảng §4 hiện tại (migration `f8a0b2c4d6e8`), và các chốt tạm bị bỏ:

1. **Quản lý dự án và Quản lý tổng** chưa từng duyệt yêu cầu đóng hay khiếu nại, cũng chưa từng hạ critical xuống low. Bốn quyền đó không còn trong hai bộ này. Chốt `TEAM_AT_MOST` bị bỏ.
2. **Chạy lại review** luôn cần quản lý dự án, vì tốn ngân sách LLM. Phạm vi hợp lệ chỉ còn project/all. Danh sách "có thể chạy lại" vẫn mở cho mọi người, mỗi review tự trả lời có chạy được hay không.
3. **Phạm vi "team" cho từng quyền** (cờ `managed_team` trong danh mục):
   - Phạm vi "team" mặc định chỉ gồm người mình **lead**.
   - Chỉ những quyền manager vốn đã có mới tính cả người của team mình **manage**: `finding.close_decide` (và `close_check`, `close_override` tách từ nó, §18.3.3), `finding.lower_far`, `metrics.team`.
   - Nhờ vậy, người vừa là lead vừa là manager không thấy dữ liệu cá nhân của team mình chỉ manage (Phase 0).
   - Muốn một manager duyệt khiếu nại thì cấp phạm vi `all`, tức trong các dự án họ được xem.
4. **Thành viên** xem được chỉ số tổng hợp của chính team mình (`metrics.team` = own). Bảng xếp hạng và báo cáo tuần cần phạm vi team trở lên.
5. **Ba màn trước chỉ admin dùng** (repo .claude dùng chung, làm mới hồ sơ dự án, nhập người từ GitLab) có quyền riêng: `knowledge.shared` và `gitlab_members.import`. Không bộ có sẵn nào có hai quyền này. Không còn kiểm tra admin cứng, nên bộ tự tạo cũng mở được.
6. **`/auth/me`**: `insights` và `members_page` lấy từ `can("insights.view")` và `can("members.view")`. Bộ tự tạo nào mở hai trang này thì menu cũng hiện theo.
7. **Một khác biệt chấp nhận được:** endpoint có `require` trả 403 ngay khi thiếu quyền. Trước đây nó có thể trả 404 vì không thấy repo, hoặc 422 vì body sai. Không làm lộ thông tin gì.
8. **Chặn leo quyền khi giao quyền quản trị cho người không phải admin** (theo lượt soát an ninh):
   - Tài khoản đăng nhập GitLab chỉ admin được gắn lại. Lý do: gắn tài khoản đăng nhập của mình vào người khác thì lần sau đăng nhập sẽ thành người đó.
   - Các loại tài khoản khác không được gắn vào hay gỡ khỏi chính mình, admin, Quản lý tổng, hoặc người đang giữ quyền `admin.*`.
   - `admin.people`:
     - không đổi thành viên của team mình đang thuộc, lead hoặc manage;
     - không tạo team con trong các team đó;
     - không sửa người đang giữ quyền như trên.
   - Cấp hoặc thu Quản lý tổng: chỉ admin.
   - `admin.projects`:
     - chỉ cấp quyền `manage` dự án nếu chính mình quản lý dự án đó;
     - không chuyển repo vào hay ra một dự án mình có quyền.
   - Chạy lại review cần quyền trên **dự án** chứa review, kể cả review của chính mình, vì việc này tiêu ngân sách LLM.
   - `admin.permissions`: cả việc thu quyền (gỡ người khỏi bộ, xoá bộ) cũng chỉ được trong phạm vi quyền mình đang có.

## 9. Quyền của một người: tick theo chức năng (người dùng 2026-11-03)

Gán bộ quyền trước đây chỉ làm được bên trong một bộ tự tạo. Từ nay:

- Hồ sơ thành viên (Admin › Người & Team) và Admin › Phân quyền › "Quyền của một người" có cùng một màn hình, mở cho người có `admin.permissions`. Màn này **không phải trang dài**:
  - Bên trái là menu các nhóm chức năng, mỗi nhóm có số quyền đang có / tổng.
  - Bấm một nhóm thì bên phải hiện các quyền của nhóm đó. Quyền flag là ô tick, quyền có phạm vi là ô chọn phạm vi.
  - Quyền đã có theo vai trò hiện "Đã có: Team · từ Lead". Ô chọn chỉ cho chọn rộng hơn mức đã có.
  - Có thanh Lưu / Huỷ nằm dính ở cuối, và xác nhận khi cấp quyền nhạy cảm.
- Tab "Bộ quyền" của màn này: xem các bộ theo vai trò, và tick các bộ tự tạo để gán cho người đó (`PUT /admin/users/{id}/permission-sets`).
- Phần tick riêng được lưu ở **bộ quyền riêng** của người đó (`permission_sets.personal_user_id`, migration `c1d3e5f7a9b2`).
  - API: `GET` và `PUT /admin/users/{id}/own-permissions`.
  - Bộ quyền riêng được tạo ở lần tick đầu và bị xoá khi bỏ hết.
  - Bộ này không hiện trong danh sách bộ, và các API của bộ chung trả 404 với nó.
- Các luật áp dụng như mọi lần cấp quyền:
  - không tự cấp cho mình;
  - người không phải admin chỉ cấp hoặc thu được quyền mình đang có, và không bao giờ cấp `admin.permissions`;
  - quyền nhạy cảm phải xác nhận;
  - admin đã có mọi quyền nên trả 409;
  - mọi thay đổi ghi audit `permission_set.personal`.
- **Trình soạn bộ quyền** (Admin › Phân quyền › Bộ quyền) dùng cùng bố cục:
  - Bên trái là menu nhóm chức năng, kèm số quyền đang bật trên tổng, và dấu • khi nhóm có thay đổi chưa lưu.
  - Bên phải là các quyền của nhóm, kèm nút "Chọn hết nhóm" và "Bỏ hết nhóm".
  - Ô tìm kiếm tìm trên mọi nhóm và hiện tên nhóm cạnh từng kết quả.
  - Quyền vừa đổi được tô viền.

## 10. Lead / Manager dự án: tự quản trị dự án (người dùng 2026-11-16)

> Yêu cầu: "cho phép admin tạo project nhưng chưa cần add repo, sau đó admin gán project này cho
> 1 user bất kỳ, thêm role quản trị (lead hoặc manager) cho user đó, thì user đó được phép thêm
> repo vào cho project đó cũng như cấu hình các skills, agents hoặc thêm .claude cho dự án đó".
> Các quyết định dưới đây do người dùng giao chọn (xem memory "decisions-delegated").

**Luồng:**
1. Admin (hoặc người giữ `admin.projects`) tạo dự án ở Admin › Dự án & Repo, **không cần repo**.
2. Tab "Quyền truy cập" của dự án có thêm hai vai trò: **Lead dự án** và **Manager dự án**.
3. Người được giao thấy menu **Quản trị dự án** (`/project-admin`) và nút "Cấu hình dự án" trên
   dashboard dự án. Họ mở cùng drawer như admin, chỉ với dự án của mình.

**Mô hình** (migration `b3d5f7a9c1e4`):
- `project_grants.admin_role` ∈ {`lead`, `manager`} hoặc NULL; chỉ đi với `role = manage`
  (CHECK). Lead/Manager dự án vì vậy có luôn bộ **Quản lý dự án** của dự án đó.
- Quyền mới `project.setup` (phạm vi `project`/`all`). Bộ có sẵn mới **Quản trị dự án**
  (`auto_role = project_admin`) giữ `project.setup` ở `project`, tự gán cho người có `admin_role`.
  - `project` = các dự án mình có quyền `manage` (Lead/Manager dự án luôn có `manage`);
    `all` = mọi dự án mình được xem — cùng nghĩa với mọi quyền khác.
  - Sửa 2026-11-18: trước đây `project` chỉ tính dự án có `admin_role`, nên `project.setup` cấp
    tay (bộ tự tạo, quyền riêng) cho người quản lý dự án thường không phủ dự án nào và menu
    **Quản trị dự án** không hiện. Menu cũng hiện cho người giữ `admin.projects` được uỷ quyền
    (`setup_projects = null`), trước đây bị ẩn nhầm.
  - Admin có thể sửa bộ này hoặc cấp `project.setup` qua bộ tự tạo như mọi quyền khác.
- `Principal.project_admin`, `can_setup_project`, `setup_projects`, `can_staff_project`;
  `/auth/me` trả `project_admin` và `setup_projects` (null = mọi dự án, tức `admin.projects`).

**Lead dự án và Manager dự án làm được, trên dự án của mình:**

| Việc | Endpoint |
|---|---|
| Xem dự án và repo của mình | `GET /business-projects`, `GET /projects` (lọc theo dự án mình quản trị) |
| Thêm repo bằng link / path / ID | `POST /projects` (bắt buộc `business_project_id`) |
| Đọc danh sách kết nối GitLab (tên, URL) | `GET /connections` |
| Cấu hình repo: bật review, deep review, static analysis, comment MR, tự làm mới tiền đề, nhánh, quy tắc repo | `PATCH /projects/{id}`, `PUT /projects/review-branch` |
| Theo dõi / bỏ theo dõi, webhook, sync | `POST /projects/{id}/track|untrack|webhook|sync` |
| Chuyển repo giữa các dự án mình quản trị hoặc gỡ ra khỏi dự án | `PUT /projects/business-project` |
| Quy tắc review của dự án | `PATCH /business-projects/{id}` (tên, mô tả gửi nguyên) |
| File quy tắc | `/business-projects/{id}/rule-files*` |
| Repo `.claude` dùng chung (skills, agents, rules, CLAUDE.md) | `/business-projects/{id}/claude-repo*` |
| Làm mới hồ sơ dự án của repo | `POST /projects/{id}/profile/refresh` |
| Bộ tiêu chí | như trước, qua `criteria.assign` của bộ Quản lý dự án |

**Chỉ Manager dự án** (`can_staff_project`): sửa danh sách quyền truy cập, nhưng chỉ những dòng
trước và sau đều là **Xem** hoặc **Lead dự án**. Người chọn lấy từ
`GET /business-projects/{id}/grant-candidates` (người đang hoạt động), vì Manager dự án không có
`admin.people`.

**Vẫn chỉ admin (`admin.projects`):**
- tạo, đổi tên, xoá dự án;
- nhập cả group GitLab, gỡ hẳn repo (xoá lịch sử);
- review MR theo khoảng ngày (`backfill-reviews`, tốn ngân sách LLM);
- bật/tắt **gửi code ra LLM bên ngoài** (`allow_external_llm`, §3 luật 4);
- cấp quyền `manage` thường và vai trò **Manager dự án**.

**Chặn leo quyền:**
- Repo đã đăng ký mà thuộc dự án khác (mình không quản trị) **hoặc chưa gán dự án** (repo của
  admin) không kéo về được bằng link: 409, nhờ admin. Cũng không chuyển được bằng
  `PUT /projects/business-project`.
- Chấp nhận có chủ đích (người dùng giao quyết định):
  - Repo **chưa đăng ký** thì Lead/Manager đăng ký được mọi repo mà token bot của kết nối thấy,
    như admin. Mỗi lần thêm ghi audit `project.create`. Giới hạn theo group GitLab cho từng dự
    án: ghi ở IDEAS.md.
  - Repo mới nhận mặc định của tổ chức như khi admin thêm (`allow_external_llm` = bật); chỉ admin
    đổi được cờ này sau đó.
  - Manager dự án thấy tên và email của người đang hoạt động (`grant-candidates`) để chọn người.
- Manager dự án không tự sửa dòng của mình; không đụng tới admin, Quản lý tổng, người giữ
  quyền `admin.*` (luật §8.8).
- Token cá nhân gắn một dự án (`token_project`) chỉ quản trị đúng dự án đó.
- Mọi thay đổi ghi audit như trước; `business_project.grants` ghi thêm `lead` và `manager`.

## 11. Bộ quyền gán cho team (người dùng 2026-11-16, docs/specs/31 §19.1)

- Bảng `team_permission_sets (team_id, set_id, granted_by)`: một bộ quyền tự tạo (không phải bộ có sẵn
  theo vai trò) gán được cho một hoặc nhiều team. Người **đang** ở team (theo `team_members`, ngày vào /
  rời) có bộ quyền đó; vào team sau tự có, rời thì mất; không lan sang team con.
- `PUT /admin/permission-sets/{id}/teams {team_ids, confirm_sensitive}`: thay danh sách team. Cùng luật
  với gán người: bộ có sẵn → 409; người không phải admin chỉ gán / gỡ trong phạm vi quyền mình có và không
  gán cho team của chính mình; quyền nhạy cảm cần xác nhận; audit `permission_set.assign_team`.
- `SetOut.teams` liệt kê team được gán; "Quyền hiệu lực" ghi nguồn `via: "team"`.
- Bộ **"Tester"** (migration `a7c9e1b3d5f8`, tự tạo, sửa được): xem tổng quan, tài liệu; viết và chạy
  testcase mọi dự án xem được (`tests.edit`, `tests.run` = all, không xoá / duyệt); Task: xem, tạo, bình
  luận, đính kèm, sửa / giao / chuyển / ghi giờ / liên kết task của mình. Gán cho team QA ở màn Phân quyền.
- Team gắn với một nhóm GitLab (docs/specs/31 §20.7, R2) có thành viên tự đồng bộ mỗi giờ từ thành viên trực
  tiếp của nhóm, nên bộ quyền gán cho team (ví dụ "Tester" cho QA) tự đi theo nhóm GitLab. Chỉ admin gắn nhóm
  (ai trong nhóm sẽ có bộ quyền của team); đồng bộ không đụng dòng thêm tay và dòng lead / manager.

## 12. Phạm vi Team cho quyền cấp dự án, "Quyền của tôi" (docs/specs/31 §21.5)

- `tests.edit/approve/manage/delete`, `tasks.sprint/manage` có mức `team`: dự án mà người khác trong team mình
  lead / manage đang được cấp quyền, trong dự án mình xem được. `project` chỉ với tới dự án đó khi một bộ khác
  của mình cho quyền ấy ở mức team (gộp không làm mất team); bộ Lead có sẵn không nhận các quyền này.
- Mỗi người tự xem quyền hiệu lực và lý do được / không được ở `GET /me/permissions` (trang "Quyền của tôi").

## 13. Quản trị dự án tự phân quyền trong dự án của mình (người dùng 2026-11-19)

> Yêu cầu: "Ở role admin tổng hoặc quản trị dự án, các chức năng như thêm bộ tiêu chí cho dự án, người
> & team, phân quyền … ở phạm vi dự án được gán. Quản trị dự án chỉ được tạo bộ tiêu chí dành riêng cho
> dự án đó … tương tự quyền người và team cũng vậy, chỉ áp dụng cho dự án riêng đó. Phân quyền cũng bị
> giới hạn liên quan đến dự án."
> Chốt với người dùng: (1) không tạo người mới; (2) chia việc Lead / Manager dự án như dưới;
> (3) bộ tiêu chí toàn hệ thống vẫn gán được, chỉ đọc; (4) **không có team riêng của dự án**: dự án
> coi như một team, phần "người & team" chỉ là chọn người có sẵn và **đặt quyền**, không vượt quá
> quyền của người đặt.

**Người trong dự án.** Tài khoản là toàn hệ thống; tạo tài khoản, gắn tài khoản Git, sửa team
toàn hệ thống vẫn chỉ `admin.people`. Quản trị dự án chỉ chọn người đang hoạt động
(`grant-candidates`) để cho vào dự án (tab Quyền truy cập, §10) và đặt quyền cho họ trong dự án.

**Bộ quyền riêng của dự án** (migration `d8f3b1a5c7e2`):
- `permission_sets.business_project_id` (NULL = toàn hệ thống như cũ; có giá trị = riêng dự án đó,
  `ON DELETE CASCADE`; CHECK không phải bộ có sẵn). Tên unique theo `(dự án, lower(name))`; bộ cá nhân
  unique theo `(personal_user_id, dự án)`.
- Chỉ chứa quyền trong `PROJECT_ASSIGNABLE` (catalog): quyền có phạm vi `project` trên việc làm trong dự
  án — review (`view/request/rerun/author`), `finding.close_decide|lower_far`, `dispute.decide|ai_check`,
  `evaluation.view`, `report.member`, `dpi.view|assess|defects`, `docs.edit`, `tests.*` có phạm vi,
  `tasks.*` có phạm vi, `knowledge.edit`, `criteria.assign`, `project.criteria`. Không bao giờ chứa
  quyền flag (sẽ có hiệu lực mọi dự án), `admin.*`, `criteria.manage`, `knowledge.shared`, quyền team /
  cá nhân (`metrics.*`, `evidence.*`, `dpi.calibrate|distribution`), `project.setup`,
  `project.permissions`. Dòng lạ trong DB bị bỏ khi tính quyền.
- Mỗi quyền trong bộ riêng có **một mức duy nhất: cả dự án đó** (scope lưu `project`). Dự án coi như một
  team, nên không có mức team / own trong bộ riêng (người dùng 2026-11-19).
- Chỉ gán cho **người** (`user_permission_sets`) đang có quyền vào dự án; không gán cho team. Mất quyền
  vào dự án thì bộ riêng thôi có hiệu lực (gán vẫn giữ, có lại quyền thì có lại).
- Quyền tick riêng cho một người trong dự án lưu ở bộ cá nhân của dự án (`personal_user_id` +
  `business_project_id`), tạo ở lần tick đầu, xoá khi bỏ hết.

**Tính quyền** (`app/api/security.py`). `Principal.project_perms: dict[bp_id, frozenset[key]]` tính một
lần mỗi request, chỉ cho dự án còn grant. `perms` (toàn hệ thống) bỏ qua mọi bộ của dự án.
- `holds_in(key, bp)`, `local_projects(key)`; `covers` / `covers_project` trả true khi `holds_in`.
- `can(key)` = có ở toàn hệ thống **hoặc** ở một dự án nào đó: đủ để qua `require()`, rồi endpoint kiểm
  tra đối tượng. Các chỗ đọc thẳng phạm vi `project` (`whole_projects`/`work_scope`, `covers_person`/
  `person_scope`, task `may`/`can_assign_new`, `docs.may_edit`, DPI defects, danh sách chạy lại review,
  "Quyền của tôi") cộng thêm `local_projects(key)` — không nơi nào nới phạm vi toàn hệ thống.
- `/auth/me` trả `project_permissions` (dự án → quyền) và `permit_projects`; frontend `can()` /
  `canIn()` đọc cả hai.

- Quyền theo người (`evaluation.view`, `report.member`, `dpi.view|assess`) từ bộ của dự án X phủ
  **người** làm trong X (như mức `project` toàn hệ thống); số liệu của họ vẫn lọc theo việc người xem được
  thấy (`review_scope` tính thêm X). Chấp nhận có chủ đích: đánh giá một người là đánh giá cả người đó.
- Sửa / xoá một bộ của dự án làm đổi quyền của mọi người giữ nó: người không phải admin chỉ làm được khi
  mọi người giữ bộ đều là người mình được đổi quyền (lượt soát 2026-11-19).
- Xoá dự án: bộ tiêu chí riêng của nó **không bị xoá** (điểm đã chấm là lịch sử review), chỉ lưu trữ,
  chuyển thành dùng chung và đổi tên kèm tên dự án; bộ quyền của dự án thì xoá theo dự án.

**Quyền mới** (scoped `project`/`all`, trong bộ có sẵn **Quản trị dự án** ở `project`):

| key | Việc | Lead dự án | Manager dự án |
|---|---|---|---|
| `project.criteria` | Tạo, sửa, nhân bản, lưu trữ bộ tiêu chí riêng của dự án (spec 22 §11) | có | có |
| `project.permissions` (nhạy cảm) | Bộ quyền của dự án, tick quyền cho người trong dự án | không | có |

Không tách bộ có sẵn: `Principal.can_permit_project(bp)` = admin, người giữ `admin.permissions`, hoặc
`project.permissions` ở `all` (dự án mình xem được) / ở `project` **và** là Manager dự án của bp. Lead dự
án cũng giữ bộ Quản trị dự án nhưng không có vai trò Manager nên không phân quyền được; admin bỏ quyền
này khỏi bộ có sẵn thì tắt cho mọi Manager dự án (migration `e4a6c8b0d2f9`).

**Không vượt quá quyền người đặt** (`app/api/routers/project_permissions.py`; cả khi cấp, nới, thu, xoá):
1. Mỗi quyền cấp / thu trong dự án X phải là quyền mình có **trên cả X** (`Principal.whole_project`:
   `all`, `project` + quản lý X, hoặc bộ riêng của X). Danh mục trả `grantable` cho từng quyền.
2. Không tự gán, không sửa quyền của chính mình; không thêm quyền vào bộ mình đang giữ.
3. Không đặt quyền cho admin (409), Quản lý tổng, người giữ `admin.*`, Manager dự án (chỉ admin), người
   chưa có quyền vào dự án.
4. Không cấp `project.permissions`, `project.setup`; vai trò Manager dự án vẫn chỉ admin giao (§10).
5. Quyền nhạy cảm cần `confirm_sensitive`; mọi thay đổi ghi audit `permission_set.*` kèm
   `business_project_id`.
6. Bộ của dự án khác: 404. API bộ quyền toàn hệ thống (§7, §9) không thấy và không gán bộ của dự án.

**API:** `GET /business-projects/{bp}/permissions/catalog`, `GET …/permissions/people` (người có grant,
vai trò, bộ, quyền tick, quyền hiệu lực, `locked` = lý do không sửa được), `GET|POST
…/permission-sets`, `PATCH|DELETE …/permission-sets/{id}`, `PUT …/permission-sets/{id}/users`,
`PUT /business-projects/{bp}/users/{uid}/permissions {set_ids, permissions, confirm_sensitive}` (một lần
lưu cho một người). "Quyền của tôi" / Xem trước quyền có `project_permissions` theo dự án.

**UI.** Drawer dự án (Admin › Dự án & Repo và Quản trị dự án) có tab **Phân quyền** khi
`permit_projects` gồm dự án: "Quyền từng người" (bảng người, nút chìa khoá mở bố cục §9: nhóm bên trái,
tick bên phải; quyền không cấp được bị khoá kèm lý do; chọn bộ của dự án) và "Bộ quyền của dự án" (tạo,
sửa, xoá, gán người). Tab Quyền truy cập giữ nguyên để thêm người vào dự án (không tạo người mới).

**Giai đoạn (đã làm 2026-11-19):** P1 bộ tiêu chí riêng (spec 22 §11, `c7e2a9d4b6f1`) → P2 lớp quyền
theo dự án (`d8f3b1a5c7e2`) → P3 quyền `project.permissions`, API, UI (`e4a6c8b0d2f9`).

## 14. Nâng cấp danh mục quyền (người dùng 2026-12-03)

> Yêu cầu: tài liệu "Nâng cấp danh mục quyền" (khảo sát màn Admin › Phân quyền) và "phân quyền sát cho
> mọi thành viên team product: PM, leader, sublead, dev, tester, BA". Người dùng giao đối chiếu với code
> và quyết định mục nào làm. Không đổi mô hình: vẫn danh mục + phạm vi + bộ quyền. Migration
> `a3d5f7b9c1e6`.

**Nguyên tắc.** (1) Không ai mất quyền sau khi nâng cấp: quyền mới nào trước đây "đi kèm vai trò" thì
bộ có sẵn của vai trò đó nhận luôn. (2) Không tự nới quyền xem dữ liệu cá nhân: chỉ **mở thêm bậc**, admin
bật khi cần. (3) Không thêm quyền cho chức năng chưa có.

### 14.1 Bậc `project` cho quyền theo người

| key | Trước | Sau |
|---|---|---|
| `metrics.person` | own/team/all | own/team/**project**/all |
| `evidence.view` | own/team/all | own/team/**project**/all |
| `evidence.lead` | team/all | team/**project**/all |
| `presence.view` | own/team/all | own/team/**project**/all |
| `finding.close_manual` | all | **project**/all |

- `project` = mọi người trong dự án mình **manage** (cùng nghĩa với `evaluation.view`, `dpi.view`); PM
  không phải chọn `all` nữa. `finding.close_manual` ở `project`: finding trong repo của dự án mình manage
  (`Principal.covers_project`); `all`: dự án mình xem được; repo ngoài mọi dự án vẫn chỉ admin.
  Người không phải admin **không đóng / mở lại thủ công finding của chính mình** (§3 luật 1).
- **Mặc định giữ nguyên**: bộ Quản lý dự án / Quản lý tổng **không** nhận `metrics.person`,
  `evidence.view`, `presence.view`. Hồ sơ tháng và điểm lưu sẵn theo quyết định Phase 0 là của người đó
  và lead trực tiếp; thời gian online là dữ liệu giám sát. Admin thêm vào bộ (một lần chọn) nếu muốn.
- **Không làm**: `metrics.team` và `dpi.distribution` ở bậc `project`. Hai quyền này đọc số liệu **lưu theo
  team** (`metrics_team_periods`, phân phối theo team); team không thuộc dự án nào, nên "team của dự án"
  sẽ lộ số của người ngoài dự án. Số liệu theo dự án đã có ở `report.member`, Luồng làm việc, `dpi.view`
  = project.

### 14.2 Quyền mới

| key | Việc | Phạm vi | Mặc định |
|---|---|---|---|
| `audit.view` (nhạy cảm) | Xem audit log (`GET /audit-log`, trang `/audit-log`) | project/all | (chỉ admin) |
| `project.members` | Thêm, bớt người xem dự án và Lead dự án | project/all | Quản trị dự án: project |
| `jira.view` | Xem Task Jira của dự án mình xem được | flag | Thành viên |
| `jira.sync` | Chuyển trạng thái issue trên Jira, liên kết / gỡ commit của người khác | project/all | QLDA project; QLT all |
| `docs.archive` | Lưu trữ / khôi phục tài liệu dự án (tách khỏi `docs.edit`) | project/all | QLDA project; QLT all; mọi bộ đang có `docs.edit` nhận cùng phạm vi |
| `tasks.export` | Xuất danh sách task ra CSV | project/all | Thành viên: all |
| `tests.export` | Xuất testcase, test run, báo cáo, truy vết, nhật ký thay đổi | project/all | Thành viên: all |
| `mcp.self` | Tạo token MCP / API của mình | flag | Thành viên |

- **`audit.view`**: `all` đọc mọi dòng, kể cả dòng toàn hệ thống (bộ quyền, tài khoản, token); `project`
  chỉ dòng có `business_project_id` thuộc dự án mình manage, **trừ** dòng `permission_set.*` và
  `api_token.*` (ai được cấp quyền gì, token của ai: chỉ bậc `all`). Chỉ đọc; lọc theo dự án, người, hành động
  (hoặc tiền tố), văn bản, khoảng ngày (mặc định 30 ngày, tối đa 366). Đọc log không ghi log. Không bộ có
  sẵn nào giữ: nhật ký có lượt xem dữ liệu cá nhân, admin cấp cho PM khi cần.
- **`project.members`**: việc Manager dự án vẫn làm (§10) nay là một quyền, để admin thu lại hoặc cấp thêm.
  `Principal.can_staff_project(bp)` = `admin.projects`, hoặc người quản trị được dự án đó
  (`can_setup_project`) **và** giữ `project.members` ở `all`, hoặc ở `project` khi là Manager dự án của bp
  (cùng cách đọc với `project.permissions`). Giới hạn cũ giữ nguyên: chỉ sửa dòng **Xem** / **Lead dự
  án**, không sửa dòng của mình, không đụng admin / Quản lý tổng / người giữ `admin.*`; quyền manage và
  Manager dự án vẫn do admin cấp. Một PM chỉ có quyền manage thường: admin giao vai trò Lead / Manager dự
  án (§10) rồi cấp quyền này; không mở màn Quản trị dự án cho mọi người manage (quyết định 2026-11-16).
  `/auth/me` trả `staff_projects`.
- **Jira**: màn Task Jira trước không có quyền riêng (ai cũng vào được, thấy issue của dự án mình xem).
  `jira.view` là flag vì phạm vi thấy vẫn là "dự án mình xem được" như `tasks.view`; tài liệu yêu cầu đề
  xuất own/project/all nhưng `own` cho Thành viên sẽ làm họ mất issue của đồng đội. `jira.sync` thay điều
  kiện "manager của dự án" khi chuyển trạng thái và liên kết commit của người khác; tác giả vẫn tự liên kết
  commit của mình. Đồng bộ thủ công toàn hệ thống vẫn thuộc `jira.admin`.
- **Xuất file**: phạm vi là **dự án** (`covers_project`), không phải own/team: file xuất là kết quả lọc
  của cả dự án. Xuất task nhiều dự án: chỉ các dự án quyền này phủ; chọn dự án không được phủ thì 403.
  Thành viên giữ `all` để không ai mất nút xuất; muốn siết thì bỏ khỏi bộ Thành viên và cấp `project` cho
  PM. **Không thêm `review.export`**: chưa có chức năng xuất review / finding (báo cáo thành viên đã có
  `report.export`, báo cáo MCP đã có `report.mcp`).
- **`mcp.self`**: chỉ chặn **tạo** token. Token đã có vẫn chạy; xem và thu hồi token của mình luôn được.

### 14.3 Cờ nhạy cảm theo phạm vi

- `report.export` là nhạy cảm (file chứa đúng dữ liệu của `report.member`).
- `review.view` và `tasks.worklog` nhạy cảm **từ bậc team trở lên** (`Permission.sensitive_from`,
  `sensitive_at(scope)`): xem review / giờ làm của chính mình không cần xác nhận, của người khác thì cần.
  Danh mục trả `sensitive_from`; màn Phân quyền chỉ hỏi xác nhận khi phạm vi đang cấp là nhạy cảm. Trong bộ
  quyền của dự án (mức duy nhất `project`) hai quyền này luôn cần xác nhận.
- Sửa kèm: gán nhiều bộ cho một người, phạm vi dùng để xét nhạy cảm là phạm vi **rộng nhất** trong các bộ
  (trước lấy bộ sau cùng).

### 14.4 Lưu trữ bộ quyền

- `permission_sets.archived_at`. `POST /admin/permission-sets/{id}/archive {archived}`; bộ có sẵn: 409.
- Bộ đã lưu trữ: ẩn khỏi danh sách mặc định (ô "Hiện N bộ đã lưu trữ"), **không gán thêm** cho người /
  team (409), gỡ thì được. **Người đang giữ vẫn giữ quyền**: lưu trữ không đổi quyền của ai, nên không cần
  luật "trong phạm vi quyền mình có"; khôi phục thì cần (bộ gán lại được). Audit
  `permission_set.archive|unarchive`.
- Năm bộ mẫu `Testcase - *` do migration `f9b1d3e5a7c0` tạo (spec 30 §15.9), không phải dữ liệu thử:
  không xoá, admin lưu trữ bộ nào không dùng.

### 14.5 Không đổi tên key

`report.mcp`, `project.criteria`, `gitlab_members.import` giữ nguyên. Key là định danh đã lưu trong
`permission_set_items`, audit log, snapshot và tài liệu; trên màn hình cả ba đã nằm đúng nhóm. Đổi tên cần
alias hai chiều và migration dữ liệu mà người dùng không thấy khác gì.

### 14.6 Kiểm chứng "không ai mất quyền"

`codepulse permissions-snapshot --out before.json` → `alembic upgrade head` →
`codepulse permissions-snapshot --out after.json` → `codepulse permissions-snapshot-diff before.json
after.json` (thoát mã 1 nếu có người mất hoặc bị thu hẹp quyền). Snapshot chứa key và phạm vi hiệu lực của
từng người đang hoạt động, kể cả quyền theo dự án (`app/permissions/snapshot.py`). Snapshot chỉ so key
và phạm vi: thay đổi cách đọc một phạm vi (ví dụ `finding.close_manual` = all nay tính theo dự án mình xem
được, không còn với tới repo ngoài mọi dự án) không hiện ở đây.

**Triển khai:** chạy migration **trước** khi đổi sang code mới. Code mới trên database chưa migrate thì
người không phải admin bị 403 ở xuất file, Task Jira, tạo token và thêm thành viên dự án.

### 14.7 Gợi ý phân quyền cho team product

| Vai | Cách có quyền |
|---|---|
| Dev | bộ Thành viên (tự có) |
| Tester | cờ tester hoặc team QA → bộ Tester (tự có) |
| Leader / Sublead | vai trò `lead` trong team (team con cho sublead) → bộ Lead |
| PM | quyền manage ở dự án → bộ Quản lý dự án; thêm vai trò Manager dự án → bộ Quản trị dự án (`project.setup`, `project.members`, `project.permissions`); cấp tay `audit.view`, `evidence.view`, `presence.view` ở `project` nếu cần |
| BA | bộ tự tạo, ví dụ `docs.edit` + `docs.archive` + `tests.edit` ở `all` (dự án mình xem được), hoặc bộ quyền riêng của dự án (§13) |

### 14.8 Ngoài phạm vi

Quyền theo repo; tri thức Stetho theo dự án; tách `tasks.worklog` thành của mình / của người khác;
`metrics.team` theo dự án (cần số liệu lưu theo dự án); bộ quyền mẫu BA / PM có sẵn (IDEAS.md).

## 15. Tài liệu phân quyền trong menu Hướng dẫn (người dùng 2026-12-04)

> Yêu cầu: "vấn đề về phân quyền khá rối, tôi cần tài liệu chi tiết và dễ hiểu nhất liên quan đến phân
> quyền và đưa nó vào 1 nội dung của Menu Hướng dẫn".

- Trang riêng `/guide/permissions` ("Phân quyền") trong thanh tài liệu của menu Hướng dẫn, mọi người đăng
  nhập đều đọc được. Mục 15 của Hướng dẫn sử dụng chỉ còn tóm tắt và dẫn sang trang này.
- 12 mục: hiểu trong một phút; ba câu hỏi (vào dự án nào, có quyền gì, phạm vi tới đâu); phạm vi; năm
  nguồn quyền; bộ có sẵn; vai trò ở dự án; từng vai team product (Dev, Tester, Leader, Sublead, PM, BA,
  Manager của team, Admin); việc admin hay làm; phân quyền trong dự án; quyền nhạy cảm và luật chung; tình
  huống thường gặp; bảng tra mọi quyền.
- **Bảng tra không chép tay.** `app/permissions/guide.py` xuất danh mục (nhãn, bậc, nhạy cảm, mặc định của
  bảy bộ có sẵn, quyền đặt được trong dự án) ra `dashboards/web/lib/permission-catalog.json`; trang đọc
  file này. Test `tests/permissions/test_guide.py` so file với danh mục, nên đổi danh mục mà quên tạo lại
  thì test đỏ. Tạo lại: `python -m app.permissions.guide dashboards/web/lib/permission-catalog.json`.
- Bảng tra là **mặc định khi cài đặt**; bộ có sẵn admin sửa được, nên trang dẫn người đọc tới Admin ›
  Phân quyền và "Quyền của tôi" để xem số liệu thật. Không gọi API danh mục (cần `admin.permissions`).
- Phần chữ (vai, tình huống) viết tay: đổi mặc định của bộ có sẵn trong danh mục thì soát lại mục 5 và 7.

## 16. Quyền tách khỏi vai trò (người dùng 2026-12-07)

> Yêu cầu: "bộ quyền trong thành viên không gỡ được" → "theo tôi phân quyền nên tách riêng ra khỏi vai
> trò".

- **Vai trò** (Thành viên, Lead / Manager của team, Quản lý dự án, Quản lý tổng, Quản trị dự án, Tester)
  chỉ còn quyết định **phạm vi dữ liệu**: bậc "Team" tới những ai, bậc "Dự án" (nhãn: "Dự án mình quản lý") tới dự án nào. Vai trò
  **không cấp quyền**. Quyền chỉ đến từ bộ được gán cho người, bộ gán cho team người đó đang ở, quyền tick
  riêng, và bộ của dự án (§13).
- **Bộ có sẵn** vẫn còn bảy bộ, giữ tên (không đổi tên, không xoá, không lưu trữ), sửa được nội dung. Gán /
  gỡ cho người (`PUT /admin/permission-sets/{id}/users`, `PUT /admin/users/{id}/permission-sets`) và cho
  team (`PUT /admin/permission-sets/{id}/teams`) như bộ tự tạo, cùng luật §7 (không tự gán, trong phạm
  vi quyền mình có, xác nhận quyền nhạy cảm). `auto_role` chỉ dùng để gợi ý.
- **Chuyển đổi không ai đổi quyền** (migration `b4e6a8c0d2f3`): mỗi người được gán sẵn đúng các bộ có sẵn
  mà vai trò cho họ hôm chuyển; mỗi team QA được gán bộ Tester (người vào team QA sau vẫn có).
  [DECISION — tự chốt] Người có vai trò mới **sau** ngày chuyển không tự có bộ: admin gán, màn hồ sơ hiện
  gợi ý "có vai trò Lead nhưng chưa được gán bộ Lead". Lý do: người dùng muốn quyền đi riêng, đổi vai trò
  ở team không được âm thầm đổi quyền.
- [DECISION — tự chốt] **Tài khoản mới tự được gán bộ "Thành viên"** (một dòng `user_permission_sets`, sự
  kiện `after_insert` của `User`, mọi đường tạo tài khoản), gỡ được như mọi bộ. Lý do: không có bộ nào thì
  người mới không xem được cả việc của chính mình; vẫn là gán, không phải vai trò.
- [DECISION — tự chốt] **Mất vai trò không mất bộ** (đổi khỏi trước §16): rời vai trò lead, bỏ cờ
  Quản lý tổng / Tester thì bộ đã gán vẫn giữ, chỉ phạm vi dữ liệu đổi theo. Lý do: đúng ý "tách riêng";
  bù lại màn hồ sơ nhắc "vẫn giữ bộ Lead dù không còn vai trò Lead", hộp xác nhận rời team / bỏ Quản lý
  tổng nói rõ. Bộ gán cho team vẫn mất khi rời team (§11).
- Luật §8 áp cả cho bộ có sẵn: người được uỷ quyền `admin.permissions` không gán / gỡ bộ (có sẵn hay tự
  tạo) của admin, Quản lý tổng, người giữ quyền `admin.*` (403), trên cả hai đường gán.
- Chuyển đổi tính cả membership lead / manager bắt đầu sau ngày chuyển (vai trò cũ sẽ cho bộ vào ngày
  đó). Triển khai: chạy migration và bật code mới cùng lúc, không chạy song song bản cũ.
- **Màn hồ sơ › Phân quyền › Bộ quyền**: một danh sách ô tick gồm cả bộ có sẵn và bộ tự tạo; nhãn "Gợi ý
  cho Lead" khi người đó có vai trò tương ứng; bộ chỉ có qua team hiện riêng ở "Có qua nơi khác" kèm tên
  team và chỗ gỡ; bộ vừa gán tay vừa có qua team ghi rõ bỏ tick vẫn còn qua team.
- API `GET /admin/users/{id}/permissions`: `sets[].via` chỉ còn `given | team | personal`, thêm
  `sets[].teams` (các team của người đó đang được gán bộ). `roles` vẫn trả để hiện gợi ý.
- Hạ phiên bản: bỏ mọi dòng gán bộ có sẵn (cho người và team), vai trò cấp lại như trước.

## 17. Soát và chuẩn hoá phân quyền (người dùng 2026-12-18)

> Yêu cầu: "xem lại phân quyền … có vẻ đang không work đúng, cần chuẩn hoá nó, và bổ sung các chức năng
> đang còn thiếu quyền" → "sửa toàn bộ đi, các bạn khác đang không dùng được".

**Nguyên nhân gốc.** §16 tách quyền khỏi vai trò, nhưng một số hàm dùng chung vẫn quyết định theo vai trò
(lead của team, quyền manage dự án, `manage_all`) mà không đọc bộ quyền: `can_see_work`, `review_scope`,
`seen_people`, `sees_team`, `may_review_work`, `can_see_user`, `visible_users`; bot Telegram và trợ lý
Stetho dùng chúng. Hệ quả hai chiều: gỡ bộ quyền mà vẫn còn quyền (theo vai trò), cấp bộ tự tạo hoặc bộ
của dự án mà vẫn bị chặn. Frontend cũng còn ẩn / hiện menu và nút theo `is_admin` / vai trò thay vì
`can()` / `canIn()` (menu Admin chỉ hiện cho admin dù người được uỷ quyền `admin.*`).

**Chuẩn hoá.**
- Mọi kiểm tra đi qua danh mục: `require(key)` ở endpoint, `covers` / `covers_project` / `covers_person` /
  `covers_team` / `work_scope` trên đối tượng. Các hàm theo vai trò ở trên bị bỏ hoặc viết lại trên danh mục.
  Vai trò chỉ còn quyết định phạm vi chạm tới ai (§16).
- Frontend: menu và nút dùng `can()` / `canIn(bp)`; từng tab Admin theo đúng key của nó.
- Chặn leo quyền (§8.8) áp đủ cho: sửa / xoá bộ quyền (kể cả thu hẹp), quyền riêng của một người, gán bộ
  cho team, thêm người vào team đang mang bộ quyền, xoá người, hạn mức yêu cầu đóng, thu hồi token và buộc
  đăng xuất: người không phải admin không đụng tới admin, Quản lý tổng, người giữ `admin.*`.

**Quyền mới** (migration `fb2d4f6a8c1e`; nguyên tắc §14: không ai mất quyền đang có):

| key | Việc | Loại | Mặc định |
|---|---|---|---|
| `dpi.peer` | Gửi phản hồi đồng nghiệp (DPI) | flag | Thành viên (trước đây ai cũng gửi được) |
| `report.mcp_calls` (nhạy cảm) | Nhật ký gọi tool MCP của mọi người | flag | — (chỉ admin như trước) |
| `tasks.templates` | Sửa, xoá mẫu Task đã lưu của người khác | flag | — |
| `admin.access` (nhạy cảm) | Token và phiên đăng nhập của người khác: xem, thu hồi, buộc đăng xuất | flag | — |
| `admin.system` (nhạy cảm) | Hệ thống: transaction DB đang mở, truy vấn chậm (có nội dung câu truy vấn) | flag | — |
| `usage.view` | Thống kê sử dụng (ẩn danh) | flag | — |

Dùng lại key có sẵn thay vì thêm key: mặc định thông báo Task của tổ chức → `admin.notifications`; xoá hẳn
tài liệu dự án → cần thêm `docs.archive`; tắt bước duyệt testcase → cần thêm `tests.approve`.

**Giữ nguyên có chủ đích:** lịch sử Stetho chỉ admin (spec 28 §9); "đăng xuất mọi người" chỉ admin; các
luật cứng §3, §8.8, §10 (tạo admin, Quản lý tổng, `allow_external_llm`, gắn lại tài khoản đăng nhập GitLab).

**Ảnh hưởng khi triển khai.** Người có vai trò lead / manager / manage dự án nhưng **chưa được gán** bộ
tương ứng (người nhận vai trò sau ngày chuyển §16) trước đây vẫn dùng được một số màn nhờ vai trò; nay cần
gán bộ (màn hồ sơ đã gợi ý "có vai trò Lead nhưng chưa được gán bộ Lead"). Chạy migration trước khi bật code.
Danh sách những người này: `codepulse permissions-role-gaps` (mỗi dòng: id, email, bộ còn thiếu theo vai trò).
Chạy cùng `permissions-snapshot` trước / sau triển khai để biết ai cần được gán bộ.
Gắn và **đồng bộ** team với nhóm GitLab chỉ admin (người dùng 2026-12-18): đồng bộ đổi thành viên team, kéo
theo người giữ bộ quyền của team (§11); người giữ `admin.people` không làm được.
Người được uỷ quyền `admin.permissions` không cấp / thu quyền `admin.*` nào (không chỉ `admin.permissions`),
không gán tài khoản Telegram cho ai (bot nhận người theo tài khoản Telegram), và không sửa / xoá bộ quyền có
người giữ là admin, Quản lý tổng hay người giữ `admin.*` — gồm cả bộ Thành viên (mọi người đều giữ): bộ đó
chỉ admin sửa. Nhật ký gọi MCP (`report.mcp_calls`) của người không phải admin vẫn chỉ gồm lượt gọi về repo
của dự án họ xem được.
Duyệt testcase của bộ dùng chung: người giữ `tests.approve` ở **bất kỳ** dự án nào chứa bộ đều duyệt / từ chối được,
qua nút Duyệt hay qua sửa trạng thái (một luật, `approval.may_approve_suite`; người dùng chốt 2026-12-18). Xoá thì vẫn
chỉ dự án gốc (spec 30 §3).
Bổ sung cùng ngày: người được uỷ quyền `admin.people` không đổi / xoá ảnh đại diện của admin, Quản lý tổng, người
giữ `admin.*` (ảnh của mình và người thường vẫn được). Bot Telegram, khi một tên khớp nhiều người, chỉ nêu tên
người trong phạm vi xem của người hỏi và người của dự án gắn bot — không bao giờ cả hệ thống. Công cụ MCP trả
cùng một lỗi `forbidden` cho "không có người này" và "không có quyền xem người này" với người không phải admin.
`/auth/me` bỏ hai cờ cũ `insights`, `members_page` (frontend đọc `can("insights.view")`, `can("members.view")`);
giữ `command_runs`, `jira_tasks` (trạng thái máy chủ: bật chạy command, đã kết nối Jira) và `is_admin` (luật
chỉ-admin).

## 18. Quyền theo từng chức năng (người dùng 2026-12-21)

> Yêu cầu: tài liệu "Yêu cầu nâng cấp hệ thống phân quyền CodePulse" (rà soát 21/12/2026), đối chiếu với
> code, viết lại rồi làm luôn. Bản gốc đề xuất đổi toàn bộ key sang `module.đối_tượng.hành_động` và sửa
> 10 "lỗi" của các bộ; bản này giữ những gì đúng, sửa chỗ lệch với code và với các quyết định trước.

### 18.1 Mục tiêu

1. Nhìn một bộ quyền là biết người đó làm được gì với từng chức năng: quyền nào đang gộp các việc có mức
   rủi ro khác nhau (sửa / xoá / duyệt / xuất / tốn ngân sách LLM / cấu hình) thì tách.
2. **Bật thì hiện, tắt thì ẩn**: nút, tab, menu gắn với đúng một quyền; thiếu quyền thì không hiện
   (không hiện rồi báo lỗi). Có quyền nhưng bị chặn bởi trạng thái dữ liệu (run đã đóng) thì hiện mờ kèm lý do.
3. **Tách không làm ai đổi quyền** (bước 1); các thay đổi quyền có chủ đích làm riêng (bước 2, §18.5) và
   chỉ gồm những gì người dùng đã duyệt.

### 18.2 Đối chiếu bản yêu cầu với code

- Danh mục có **96 quyền, 24 nhóm** (không phải 119). `tests.delete`, `tests.approve`, `tests.run`,
  `docs.archive` đã tách từ trước (spec 30 §15.9, §14): `tests.edit` không gồm xoá, duyệt.
- Không phải lỗi mà là **quyết định đã ghi**, giữ nguyên trừ khi người dùng lật lại:
  Thành viên xuất file ở `all` (§14.2 — nay được thu hẹp, §18.5); Manager chỉ xem số tổng hợp (Phase 0,
  người dùng giữ 2026-12-21); Quản lý tổng không có `metrics.person` / `evidence.view` / `presence.view`
  (§14.1); 12 quyền "không thuộc bộ nào" là quyền chỉ admin, admin cấp khi cần (§14.2, §17).
- Là lỗ hổng thật: bộ Quản lý dự án / Quản lý tổng không có `dispute.decide`, `dispute.ai_check`,
  `finding.close_decide`, `finding.close_manual` dù mô tả "xử lý việc của mọi người trong dự án"; tài
  khoản bot được gán bộ Thành viên như người thật.
- **Không đổi tên key** (§14.5): key cũ giữ nguyên, nghĩa hẹp lại còn phần cốt lõi; phần tách ra là key
  mới, đặt tên theo kiểu sẵn có `nhóm.việc`. Lý do: key đã nằm trong `permission_set_items`, audit log,
  snapshot, bộ quyền của dự án và quyền riêng từng người.
- **Phạm vi của quyền con = phạm vi của quyền cũ.** Bản gốc cho nhiều quyền con chỉ `project/all` trong
  khi `tests.edit` / `tests.manage` có `team`: người đang giữ ở `team` sẽ mất quyền. Quyền con tách từ
  quyền dự án (`PROJECT_TEAM_KEYS`, `PROJECT_ASSIGNABLE`) kế thừa đúng bậc và cách đọc bậc của quyền cũ.
- Hợp các bộ: Tester cũng giữ bộ Thành viên, nên cột "không được" của ma trận chỉ đúng khi bộ Thành viên
  không cấp quyền đó.

### 18.3 Quyền mới (bước 1: tách, không ai đổi quyền)

Mỗi dòng: quyền con, lấy từ quyền cũ nào (migration chép mọi dòng của quyền cũ, cùng phạm vi, ở mọi bộ:
bộ có sẵn, tự tạo, quyền riêng của một người, bộ của dự án).

**Testcase** (bậc `team/project/all`, cách đọc như `tests.edit`):

| key | Việc | Tách từ |
|---|---|---|
| `tests.edit` | Thêm, sửa testcase và bộ testcase; chia sẻ bộ cho dự án khác (giữ key, hẹp lại) | — |
| `tests.import` | Nhập testcase từ Excel / CSV / file `.feature` | `tests.edit` |
| `tests.sections` | Tạo, sửa, chuyển thư mục | `tests.edit` |
| `tests.shared_steps` | Thêm, sửa, xoá bước dùng chung | `tests.edit` |
| `tests.ai` | AI sinh / rà soát testcase (tốn ngân sách LLM); áp kết quả vẫn cần `tests.edit` | `tests.edit` |
| `tests.manage` | Tạo, sửa, đóng test run / test plan; baseline; nhập kết quả CI; lịch gửi báo cáo (giữ key, hẹp lại) | — |
| `tests.run_delete` | Xoá test run / test plan (không khôi phục được) | `tests.manage` |
| `tests.milestones` | Thêm, sửa, xoá milestone | `tests.manage` |
| `tests.config` | Cấu hình module của dự án: trường tuỳ biến, trạng thái kết quả, bộ cấu hình môi trường, cài đặt dự án | `tests.manage` |
| `tests.mr_ai` | Phân tích ảnh hưởng của MR bằng AI (tốn ngân sách LLM) | `tests.manage` |
| `tests.export_audit` (bậc `project/all`) | Xuất truy vết, nhật ký thay đổi | `tests.export` |

**Tài liệu dự án** (bậc `project/all`):

| key | Việc | Tách từ |
|---|---|---|
| `docs.edit` | Sửa nội dung, thông tin, khôi phục phiên bản, chia sẻ cho dự án khác, ảnh trong nội dung (giữ key) | — |
| `docs.create` | Thêm tài liệu mới (soạn hoặc tải file) | `docs.edit` |
| `docs.version` | Tải file làm phiên bản mới | `docs.edit` |
| `docs.ai` | Tổng hợp tài liệu từ link bằng AI (tốn ngân sách LLM); áp bản nháp vẫn cần `docs.create` / `docs.edit` | `docs.edit` |

**DocStudio** (bậc `project/all`, trừ cờ):

| key | Việc | Tách từ |
|---|---|---|
| `docstudio.view` (cờ) | Xem kho nghiệp vụ và tài liệu đã sinh | `docs.view` |
| `docstudio.use` | Import nghiệp vụ: tải nguồn, ảnh, sửa / gửi / huỷ bản import của mình (giữ key, hẹp lại) | — |
| `docstudio.generate` | Sinh BRD / SRS (tốn ngân sách LLM) | `docstudio.use` |
| `docstudio.generate_tests` | Sinh bộ test case và script automation (tốn ngân sách LLM) | `docstudio.use` |
| `docstudio.draft` | Sửa, bình luận, huỷ bản nháp tài liệu | `docstudio.use` |
| `docstudio.approve` | Duyệt / trả lại nghiệp vụ vào kho, sửa bản import của người khác (giữ key, hẹp lại) | — |
| `docstudio.doc_approve` | Duyệt tài liệu đã sinh; huỷ tài liệu đã duyệt (sửa tài liệu đã duyệt là `docstudio.draft`: nó về nháp, cần duyệt lại) | `docstudio.approve` |
| `docstudio.rollback` | Rollback kho nghiệp vụ về phiên bản cũ | `docstudio.approve` |
| `docstudio.push_tests` | Đưa bộ test case đã duyệt vào Testcase (cần thêm `tests.edit`) | `docstudio.approve` |
| `docstudio.mr` | Tạo merge request script automation | `docstudio.approve` |

Nhập testcase (`tests.import`) gồm cả cập nhật testcase trùng mã và tạo thư mục, bộ testcase mà file
cần; AI áp kết quả và nhập kết quả CI cũng tạo thư mục cần thiết. Đó là một phần của việc nhập, không
cần `tests.sections` (review 2026-12-21).

Bản gốc đề xuất tách bốn quyền sinh (BRD, SRS, test case, automation) và `docs.download`. Gộp thành hai
quyền sinh vì cùng mức rủi ro, cùng người dùng. **Không làm `docs.download`**: xem tài liệu đã là gửi file
về trình duyệt, cấm tải mà cho xem không chặn được gì. **Chưa làm bậc `own`** cho sửa / xoá testcase,
tài liệu, bản nháp: cần định nghĩa "của mình" (người tạo hay người sửa cuối) và chưa ai yêu cầu cụ thể;
ghi vào IDEAS.md. Ghi kết quả test được giao cho mình vốn đã không cần `tests.run`.

Các module còn lại (Task, Review, Khiếu nại, DPI, Jira, Quản trị…) làm theo cùng cách ở đợt sau, mỗi
module một commit: liệt kê endpoint ghi, tách quyền gộp việc rủi ro khác nhau (ứng viên đầu tiên:
`tasks.manage`).

#### 18.3.1 Task (2026-12-21, migration `e8f0a2c4b6d1`)

`tasks.manage` gộp cả cấu hình dự án lẫn quyền trên mọi task. Phần cấu hình tách thành bốn quyền, phạm vi
`team / project / all` như `tasks.manage` (đọc theo dự án, `PROJECT_TEAM_KEYS`); migration chép
`tasks.manage` sang cả bốn ở mọi bộ nên không ai đổi quyền. `tasks.manage` **không còn gồm** bốn quyền này.

| Quyền mới | Màn / endpoint |
|---|---|
| `tasks.config` | Bật Task; Cài đặt › Mã và loại, Trạng thái, Ưu tiên, Luật git, Trường tuỳ biến, DoD; áp / lưu mẫu; danh sách người của dự án khi bật Task |
| `tasks.versions` | Tab Phiên bản: tạo, sửa, xoá, phát hành |
| `tasks.automation` | Cài đặt › Quy tắc tự động: lưu, chạy thử |
| `tasks.import` | Cài đặt › Nhập từ Jira, Chuyển khỏi Jira (ngừng dùng Jira, danh sách kiểm, dữ liệu demo để tập huấn); "Bật quy tắc gợi ý" ở đó cần thêm `tasks.automation` |

Sửa, xoá mẫu Task mình đã lưu cần `tasks.config` (như lưu mẫu); `tasks.templates` sửa, xoá mẫu của mọi người.
`tasks.manage` giữ: mọi quyền trên task của dự án (sửa, giao, chuyển, xoá, nội dung của người khác),
sprint, gỡ liên kết git tự động, xoá hàng loạt, "Tình trạng bật Task". Danh sách dự án trả `rights` (các
quyền trên đang giữ ở dự án đó); tab ⚙ Cài đặt hiện khi có ít nhất một trong `config`, `automation`,
`import`, mỗi mục chỉ hiện cho người có quyền của nó.

#### 18.3.2 Review (2026-12-21, migration `fc9bc693eb89`)

Kiểm kê: `review.view` (xem kết quả, Critical Board), `review.request` (yêu cầu review), `review.author`
(gắn tác giả) mỗi quyền một loại việc, giữ nguyên. `review.rerun` gộp ba việc khác mức nên tách; phạm vi
`project / all` như cũ, migration chép `review.rerun` sang hai quyền mới ở mọi bộ.

| Quyền | Việc |
|---|---|
| `review.rerun` (hẹp lại) | Chạy lại review lỗi, bị bỏ qua, bị treo (khôi phục, kết quả chưa có) |
| `review.new_round` | Review lại review đã xong thành vòng mới (kết quả cũ bị thay, điểm có thể đổi): nút "Review lại", chọn hàng loạt ở Kết quả review, "review lại" ở Yêu cầu review, MCP và bot Telegram (`again`), nút "Review lại" ở Task Jira, review lại kết quả sơ sài khi chấm lại theo bộ tiêu chí |
| `review.oversize` | Chạy lại review bị bỏ qua vì vượt giới hạn số dòng, bỏ qua giới hạn (tốn nhiều LLM) |

Danh sách "có thể chạy lại" và cờ `can_rerun` theo trạng thái: đã xong → `review.new_round`, còn lại →
`review.rerun`; chi tiết review có thêm `can_oversize`.

#### 18.3.3 Đóng finding (2026-12-21, migration `feac6c2bf144`)

Kiểm kê: `finding.close_request` (gửi, rút yêu cầu của mình), `finding.lower_far` (hạ critical xuống
low), `finding.close_manual` (đóng / mở lại tay) mỗi quyền một loại việc, giữ nguyên.
`finding.close_decide` gộp chạy AI (tốn LLM), từ chối / xác nhận, và đóng ngược kết luận của AI nên
tách; phạm vi `team / project / all` (`managed_team`) như cũ, migration chép sang hai quyền mới ở mọi bộ.

| Quyền | Việc |
|---|---|
| `finding.close_check` | "Chạy review" / "Chạy review lại" yêu cầu đóng, từng cái hoặc hàng loạt |
| `finding.close_decide` (hẹp lại) | Từ chối, xác nhận đề xuất; đóng finding đã xác định không phải lỗi |
| `finding.close_override` | "Đóng finding" khi AI kết luận chưa đạt (ghi lý do) |

Tab "Chờ duyệt", số đếm và quyền thấy yêu cầu tính theo bất kỳ quyền nào trong ba; mỗi yêu cầu trả
`can_check`, `can_settle`, `can_override` (`can_decide` = có ít nhất một). Luật cứng §3 giữ nguyên:
không ai xử lý yêu cầu về việc của chính mình. Lỗi 403 từ `require` nay ghi cả key quyền thiếu.

#### 18.3.4 Khiếu nại (kiểm kê 2026-12-21: không tách)

| Quyền | Endpoint | Việc |
|---|---|---|
| `dispute.raise` (own) | `POST /findings/{id}/dispute`, `PATCH /disputes/{id}`, `POST /disputes/{id}/withdraw` | Gửi, sửa / thêm phản biện, rút khiếu nại của mình |
| `dispute.decide` | `POST /disputes/{id}/decide` | Chấp nhận hoặc từ chối (từ chối bắt buộc lý do) |
| `dispute.ai_check` | `POST /disputes/{id}/ai-check` | Nhờ AI phân tích (tốn LLM) |

Mỗi quyền một loại việc (việc của mình / duyệt / tốn LLM) nên không tách. Chấp nhận và từ chối cùng là
"duyệt" một quyết định có / không về cùng một khiếu nại; tách hai nút đó ra sẽ cho phép chỉ một chiều
quyết định, không giảm rủi ro. Xem danh sách cần `review.view` (mọi bộ có sẵn giữ `dispute.decide` đều có).

#### 18.3.5 DPI (2026-12-21, migration `ffe32e6aeef5`)

Kiểm kê: `dpi.view`, `dpi.self`, `dpi.dispute`, `dpi.distribution`, `dpi.calibrate`, `dpi.final_view`,
`dpi.defects`, `dpi.peer` mỗi quyền một loại việc, giữ nguyên. Hai quyền gộp việc khác mức nên tách,
phạm vi như quyền cũ; migration chép sang quyền mới ở mọi bộ.

| Quyền | Việc |
|---|---|
| `dpi.assess` (hẹp lại) | Chấm 30 điểm quản lý, duyệt / bác mục tự khai, xác nhận comment review (D1), trả lời khiếu nại DPI (cùng `dpi.calibrate`) |
| `dpi.suggest` | Nhờ AI gợi ý điểm quản lý (tốn LLM) |
| `dpi.finalize` | Chốt kỳ đánh giá sau 1:1, kèm kế hoạch tháng sau |
| `dpi.admin` (hẹp lại) | Cấu hình rubric, profile, level từng người, cờ chạy thử, nguồn task |
| `dpi.run` | Chạy tính DPI tháng, chạy lại dữ liệu DPI |
| `dpi.lock` | Khoá scorecard đã chốt (không mở lại được) |

Scorecard trả thêm `can.suggest`; `can.finalize`, `can.lock` theo quyền mới. Quyền con của một quyền dạng
cờ (`dpi.run`, `dpi.lock`) không cấp theo dự án: `PROJECT_ASSIGNABLE` chỉ nhận quyền con khi quyền cha
cấp được theo dự án.

#### 18.3.6 Hồ sơ tháng (2026-12-21, migration `ffebf49b0943`)

Kiểm kê: `evidence.view` (xem) và `evidence.edit_self` (phần của mình) mỗi quyền một loại việc, giữ
nguyên. `evidence.lead` gộp ba việc khác mức nên tách, phạm vi như quyền cũ (chỉ lead trực tiếp ở
phạm vi team, §20 D4); migration chép sang quyền mới ở mọi bộ.

| Quyền | Việc |
|---|---|
| `evidence.lead` (hẹp lại) | Viết nhận xét của lead, thêm bằng chứng, sửa mục tiêu |
| `evidence.close` | Trả lại, chốt ("Đã xem"), chia sẻ hồ sơ cho người được đánh giá |
| `evidence.ai_draft` | Nhờ AI nháp nhận xét (tốn LLM); xem bản nháp cần quyền này hoặc `evidence.lead` |

Hồ sơ trả `can.return` / `can.review` / `can.share` theo `evidence.close`, `can.ai_draft` theo
`evidence.ai_draft`; các nút đã theo `can` nên giao diện không đổi.

#### 18.3.7 DocStudio: mỗi nội dung có quyền thêm, sửa, xoá riêng (người dùng 2026-12-22, migration `b70ec6b7c618`)

> Người dùng: "cái nào có tạo thì có chỉnh sửa và xoá, và có phân quyền cho từng nội dung".

| Nội dung | Thêm | Sửa | Xoá |
|---|---|---|---|
| Module, chức năng (cây) | `docstudio.node_add` | `docstudio.node_edit` | `docstudio.node_delete` |
| Nguồn | `docstudio.source_add` | `docstudio.source_edit` (thay bản, đọc lại, chuyển, theo dõi) | `docstudio.source_delete` (ẩn) |
| Import | `docstudio.use` | `docstudio.use` (chọn mục) / `docstudio.approve` khi chờ duyệt | `docstudio.import_delete` (của mình) / `docstudio.approve` |
| Mục trong kho | duyệt import (`docstudio.approve`), hoặc nhập tay `docstudio.kb_add` (§18.3.9) | `docstudio.kb_edit` **mới** | `docstudio.kb_delete` **mới** |
| Tài liệu sinh ra | `docstudio.generate`, `docstudio.generate_tests` | `docstudio.draft` | `docstudio.doc_delete` (bản đã duyệt cần thêm `docstudio.doc_approve`) |
| Góp ý | `docstudio.draft` hoặc `docstudio.doc_approve` | người viết **mới** | người viết, hoặc `docstudio.comment_moderate` **mới** |
| Mẫu BRD / SRS, repo automation | `docstudio.config` | `docstudio.config` | `docstudio.config` |

- Migration chép quyền mới từ quyền cũ ở mọi bộ, cùng phạm vi: `node_*`, `source_*`, `import_delete` từ
  `docstudio.use`; `kb_*` từ `docstudio.approve`; `doc_delete` từ `docstudio.draft`; `comment_moderate` từ
  `docstudio.doc_approve`. Không ai mất quyền. Người duyệt có thêm sửa / xoá mục kho và xoá góp ý.
- `docstudio.use` hẹp lại: đưa nguồn vào kho, chọn mục, gửi duyệt, chạy lại import.
- Chuyển nguồn vào module / chức năng **chưa có** cần thêm `docstudio.node_add`.
- `docstudio.doc_delete` và `docstudio.comment_moderate` tách từ quyền đã được tách trước đó, nên
  `SPLIT_FROM` giờ là một chuỗi (`split_root`).

#### 18.3.8 Mọi module: xoá tách khỏi thêm / sửa (người dùng 2026-12-22, migration `c4a7e19d52f8`)

> Người dùng: "làm cho các mục khác theo bạn đề xuất" (cùng luật với §18.3.7).

| Nội dung | Thêm, sửa | Xoá |
|---|---|---|
| Testcase | `tests.edit` | `tests.delete` |
| Bộ testcase | `tests.suites` **mới** (từ `tests.edit`; gồm lưu trữ, chia sẻ) | `tests.suite_delete` **mới** (từ `tests.delete`) |
| Thư mục | `tests.sections` | `tests.section_delete` **mới** (từ `tests.delete`) |
| Bước dùng chung | `tests.shared_steps` | `tests.shared_step_delete` **mới** (từ `tests.shared_steps`) |
| Test run | `tests.manage` | `tests.run_delete` |
| Test plan | `tests.manage` | `tests.plan_delete` **mới** (từ `tests.run_delete`) |
| Milestone | `tests.milestones` | `tests.milestone_delete` **mới** (từ `tests.milestones`) |
| Baseline | `tests.baselines` **mới** (từ `tests.manage`) | `tests.baseline_delete` **mới** (từ `tests.manage`) |
| Lịch gửi báo cáo | `tests.schedules` **mới** (từ `tests.manage`), gồm cả xoá | |
| Sprint | `tasks.sprint` | `tasks.sprint_delete` **mới** (từ `tasks.sprint`; `tasks.manage` bao gồm, như `tasks.sprint`) |
| Phiên bản | `tasks.versions` | `tasks.version_delete` **mới** (từ `tasks.versions`) |
| Tài liệu dự án | `docs.create`, `docs.edit`, `docs.version` | `docs.delete` **mới** (từ `docs.archive`), vẫn cần `docs.edit` |
| Phản ánh | tác giả, khi còn *Mới* | tác giả khi còn *Mới*; `feedback.delete` **mới** (từ `feedback.manage`) |

- **Xoá kéo theo nội dung khác thì cần cả quyền xoá nội dung đó:** bộ / thư mục còn testcase cần thêm `tests.delete`;
  plan còn run cần thêm `tests.run_delete`. Nếu không, quyền xoá hẹp sẽ xoá được thứ người đó không được xoá.
- Migration chép quyền mới từ quyền cũ ở mọi bộ, cùng phạm vi. Không ai mất hay được thêm quyền.
- Ngoại lệ: nhập Google Sheet / Excel (`tests.import`) vẫn tự tạo bộ cho sheet mới, như trước. DocStudio đưa ca vào
  **bộ mới** thì cần `tests.suites`.
- Sửa lịch gửi báo cáo cũng cần `tests.export` như lúc tạo (tắt lịch thì không).
- **Nội dung trước đây tạo được mà không sửa được**, nay sửa được:
  `PATCH /testcases/baselines/{id}` (tên, mô tả, milestone; testcase đã chụp không đổi),
  `PATCH /tasks/{key}/worklogs/{id}` (người ghi hoặc `tasks.moderate`; tổng giờ của task theo),
  `PATCH /tasks/templates/{id}` (tên, mô tả; ai xoá được thì sửa được),
  `PATCH /evidence/{user}/{period}/items/{id}` (người thêm, khi hồ sơ còn mở). Lịch gửi báo cáo có nút *Sửa*.
- **Cố ý không sửa / xoá:** kết quả test, lịch sử, audit, bản export phản ánh, điểm DPI đã khoá.
- Giữ một quyền cấu hình cho cả thêm, sửa, xoá: trường, trạng thái, cấu hình môi trường (`tests.config`), cấu hình Task
  (`tasks.config`), mẫu BRD / SRS (`docstudio.config`), và các mục trong Admin.

#### 18.3.9 DocStudio: thêm quy tắc bằng tay (người dùng 2026-12-23, migration `d9e3b5a71c64`)

`docstudio.kb_add` tách từ `docstudio.approve`, chép ở mọi bộ, cùng phạm vi: quy tắc nhập tay vào thẳng kho không qua
duyệt, nên mặc định chỉ người duyệt có. Tester không có; admin cấp thêm nếu cần.

### 18.4 Ẩn / hiện và kiểm ở server

- Backend là nơi chặn thật: mỗi endpoint ghi kiểm đúng quyền con (`require` qua `covers_project`), 403
  kèm tên quyền thiếu.
- Nút trên từng bản ghi đọc cờ `can_*` do server tính (đúng phạm vi, đúng dự án), không tự suy ở
  frontend; nút cấp màn hình dùng `can()` / `canIn()`. Không điều kiện theo tên vai trò.
- Dự án chưa bật module thì ẩn với mọi người (giữ như hiện tại). Đổi bộ quyền có hiệu lực ở lần tải trang
  sau (`/auth/me` không cache), không cần đăng nhập lại.

### 18.5 Bước 2: thay đổi quyền có chủ đích (người dùng duyệt 2026-12-21)

Chỉ các điểm sau làm quyền hiệu lực khác trước; một migration dữ liệu riêng, `permissions-snapshot-diff`
phải chỉ ra đúng các điểm này:

1. **Thành viên** bỏ `tasks.export`, `tests.export` (phạm vi `all` trái mô tả "việc của chính mình").
   Quản lý dự án nhận `project`, Quản lý tổng `all`, Tester `tests.export: all`. Lead và Thành viên mất
   nút xuất; admin cấp lại bằng bộ tự tạo nếu cần.
2. **Quản lý dự án** nhận `dispute.decide`, `dispute.ai_check`, `finding.close_decide`,
   `finding.close_manual` ở `project`; **Quản lý tổng** ở `all`. Luật cứng §3 vẫn đứng trên: không tự
   duyệt việc của mình.
   Điểm này **lật lại chốt §8.1** (2026-11-03: hai bộ này không duyệt), theo yêu cầu nâng cấp mục 3.2 của
   người dùng; người giữ "Quản lý dự án" nay duyệt được khiếu nại / yêu cầu đóng trong dự án mình.
3. **Tester** nhận `tests.manage`, `tests.milestones` ở `all` (tạo, sửa, đóng run / plan, milestone;
   không xoá run, không cấu hình), `tasks.delete: own`. Giữ `docstudio.use` và các quyền con (import,
   sinh BRD / SRS) như hiện tại (người dùng chọn giữ).
4. **Tài khoản bot**: cột `users.is_bot`; bot không tự nhận bộ Thành viên, migration gỡ bộ Thành viên khỏi
   tài khoản đánh dấu bot. Màn Phân quyền hiện nhãn "Bot".

Giữ nguyên (người dùng chọn 2026-12-21): `assistant.use` chỉ ở Manager; Manager chỉ xem số tổng hợp;
`dpi.assess` và `dpi.calibrate` không đổi.

Các bộ **tự tạo** (Administrator, PM dự án, năm bộ "Testcase - …", Vận hành Task) là dữ liệu của admin,
không sửa bằng migration. Màn Phân quyền cảnh báo (§18.6) để admin tự sửa; danh sách việc cần làm nằm ở
PROGRESS.md khi xong.

### 18.6 Màn Phân quyền

1. Quyền trong bộ nhóm theo chức năng, nhãn bằng lời người dùng, nhãn phụ cho quyền tốn ngân sách LLM,
   không khôi phục được, nhạy cảm.
2. Nút cả nhóm: *Chỉ xem / Thao tác / Toàn quyền* (đặt các quyền của nhóm theo mức).
3. Cảnh báo khi lưu: mô tả có "của mình" / "được giao" / "dự án" mà chọn `all`; bộ chứa `admin.*`;
   "Chưa cấp cho ai ngoài admin" liệt kê quyền không nằm trong bộ nào đang được gán.
4. "Xem thử như người này": hiện menu và các quyền hiệu lực của một người (chỉ nhãn, không dữ liệu của họ),
   cần `admin.permissions`, ghi audit. Tab **Quyền hiệu lực** đã cho biết quyền đến từ bộ nào (§9, explain).

**Đã làm (2026-12-21).** Danh mục trả `notes` (`llm`, `irreversible`; catalog `NOTES`) và `split_from`;
màn hiện nhãn "Tốn LLM", "Không khôi phục", "tách từ …". Mức nhanh theo nhóm, mỗi quyền ở phạm vi rộng
nhất (admin thu hẹp sau): *Chỉ xem* = quyền `*view`; *Thao tác* = thêm mọi quyền trừ duyệt, xoá, cấu hình,
quản trị, quyền không khôi phục được (danh sách `NOT_OPERATE` ở `PermissionSets.tsx`); *Toàn quyền* = cả
nhóm. Cảnh báo khi lưu chỉ xét quyền vừa thêm / nới: mô tả hẹp mà phạm vi Tất cả, `admin.*`, quyền tốn LLM.
"Xem thử": `GET /admin/users/{id}/preview` (cần `admin.permissions`, audit `permission.preview`) trả đúng
câu trả lời `/auth/me` của người đó (`app/api/auth.me_out`); màn dựng menu bằng cùng hàm với thanh bên
(`components/navItems.ts`), nên menu xem thử là menu thật. Thẻ "Chưa cấp cho ai ngoài admin" tính từ các
bộ đang gán cho người hoặc team.

**Phạm vi "Dự án mình quản lý" (2026-12-22).** Người dùng cấp quyền DocStudio ở phạm vi `project` cho
người chỉ có grant xem: menu hiện, vào được, không nút nào dùng được. Nghĩa của phạm vi giữ nguyên (§2: chỉ
dự án mình có grant manage; người dùng chọn giữ), chỉ làm rõ giao diện: nhãn `project` đổi từ "Dự án" thành
"Dự án mình quản lý" (màn Phân quyền, Quyền của tôi, trang Hướng dẫn); `SetOut.no_manage` liệt kê người
đang hoạt động được gán bộ mà không quản lý dự án nào (không phải admin, không Quản lý tổng, không grant
manage); màn sửa bộ hiện cảnh báo nêu tên họ ngay khi một quyền được đặt ở `project` (chưa cần lưu) kèm cách
sửa (chọn Tất cả, hoặc bộ quyền riêng của dự án, §13), và nhắc lại khi lưu, kể cả khi thu từ `all` về
`project`. Quyền trên cả dự án (`PROJECT_ONLY` ở catalog: chỉ có bậc `project/all` như DocStudio, Tài liệu;
`PROJECT_TEAM_KEYS` như Testcase, cấu hình Task; `dpi.defects`) thì "chưa có hiệu lực"; quyền trên việc của từng
người thì nói phần còn lại theo bậc nó có: việc của chính họ, và / hoặc của người trong team họ lead. `no_manage` gồm cả người giữ
bộ qua team. Màn quyền của một người (tick riêng và gán bộ, §9) cảnh báo cùng lời, theo `no_manage` của
`/admin/users/{id}/permissions`, tính trên phạm vi rộng nhất của quyền đang tick và các bộ đang chọn. Trang
Hướng dẫn gọi tắt là "bậc Dự án". Chưa tính: `project.permissions` / `project.members` ở `project` cần là
Manager dự án chứ không chỉ grant manage; quyền người đó đã có qua bộ riêng của dự án (§13).

### 18.7 Nghiệm thu

- Bước 1: `permissions-snapshot-diff` trước / sau không có ai mất hoặc bị thu hẹp quyền; mỗi quyền mới
  xuất hiện ở đúng những người giữ quyền cũ.
- Bước 2: diff chỉ gồm các điểm §18.5.
- Test: mỗi endpoint đã tách trả 403 khi thiếu quyền con và chạy khi có; cờ `can_*` theo quyền con;
  migration lên / xuống chạy lại được.

## 19. Rà soát phân quyền (người dùng 2026-12-22)

> Đánh giá vận hành: một quyền chỉ chạy khi ba thứ khớp (vào được dự án, có quyền trong một bộ, phạm vi với
> tới dự án đó), lệch một thứ thì quyền im lặng không chạy và người dùng chỉ thấy "không làm được gì". Người
> dùng chọn tên **Rà soát phân quyền** (không dùng "sức khỏe phân quyền").

**Màn Admin › Phân quyền › Rà soát** (`GET /admin/permissions/review`, cần `admin.permissions`;
`app/permissions/checkup.py`). Bốn danh sách, chỉ người đang hoạt động, không tính admin:

| Danh sách | Điều kiện | Sửa |
|---|---|---|
| Có vai trò nhưng chưa có bộ của vai trò đó | như `permissions-role-gaps` (§17; lệnh nay đọc cùng hàm) | nút "Gán bộ …" |
| Quyền ở "Dự án mình quản lý" nhưng không quản lý dự án nào | `dead`: quyền trong `PROJECT_ONLY`; `narrowed`: quyền còn tới việc của mình / team mình lead (§18.6) | mở quyền của người đó |
| Có quyền nhưng không vào được dự án nào | không có grant nào | mở Dự án & Repo |
| Không có bộ quyền nào | không được gán bộ nào: trực tiếp, qua team, hay bộ của dự án | nút "Gán bộ Thành viên" |

- Tài khoản bot không tính ở "không có bộ quyền nào" và không bị coi là thiếu bộ Thành viên (§18.5).
- Quyền trên cả dự án cũng được cấp ở `team` (`team_granted`) thì không tính là không với tới.
- Nút gán đọc lại các bộ đang gán cho người đó rồi gọi `PUT /admin/users/{id}/permission-sets` (các bộ đó +
  bộ này), hỏi lại trước khi gán và nêu quyền nhạy cảm của bộ; mọi luật §7, §8.8 giữ nguyên. Không endpoint
  ghi mới. Không gửi danh sách người của bộ: danh sách đang hiện có thể cũ, gửi lại sẽ gỡ bộ của người vừa
  được gán (review 2026-12-22).
- Quản lý tổng không bao giờ tính là "không quản lý dự án nào" hay "không vào được dự án nào".
- Dòng cố ý để vậy (không gán bộ Lead cho một lead) chưa ẩn được: ghi ở IDEAS.md.
- Chưa tính: quyền người đó đã có qua bộ riêng của dự án (§13) khi xét "không với tới"; `project.permissions`
  / `project.members` cần vai trò Manager dự án.

**Hiện lý do ở chỗ bị chặn.** Màn chỉ xem được có đường dẫn "Vì sao?" sang Quyền của tôi kèm quyền và dự án
(`/me/permissions?check=<key>&project=<id>`), trang hỏi luôn và trả lời bằng lời. Đã làm ở DocStudio; các màn
khác làm dần theo cùng cách.
