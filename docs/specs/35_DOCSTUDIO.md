# 35 – DocStudio: kho nghiệp vụ có phiên bản, sinh BRD / SRS / test case / script automation

> Nguồn: phản ánh #3 (quidn, 2026-12-18, `feedback/docs/viet-document/3-…`). Người dùng 2026-12-18:
> "làm toàn bộ 1 lần đi, sau đó bổ sung vào hướng dẫn nếu cần". Các câu hỏi mở của phản ánh được
> agent chốt theo đánh giá đã gửi người dùng; mỗi mục ghi **[Quyết định]**, người dùng xem lại.

## 1. Phạm vi và quyết định

| Câu hỏi | **[Quyết định]** |
|---|---|
| Module riêng hay trong Tài liệu dự án? | Menu riêng **DocStudio** cạnh *Tài liệu dự án*, dùng chung bộ trích file / link (spec 29 §12: docx, pdf, xlsx, md, csv, ảnh, văn bản dán, link Google Docs / Sheets công khai) và cùng phạm vi dự án. Figma chưa hỗ trợ (cần token Figma) → ảnh chụp màn hình thay thế. |
| Áp dụng dự án nào? | Mọi dự án (mỗi dự án một kho). |
| Mẫu BRD / SRS | Mẫu mặc định dựng theo các mục của phản ánh; admin thay mẫu chung, hoặc mẫu riêng một dự án (Admin › DocStudio). |
| Test case | Đưa thẳng vào **module Testcase** (bộ do người duyệt chọn), vẫn xuất CSV / Excel từ DocStudio. |
| Bộ skill | Script automation chạy bằng **Chạy command `.claude`** (container cô lập, trần chi phí, spec RUNBOOK §15): skill của QA đặt trong repo `.claude` dùng chung của dự án (hoặc `.claude` của repo automation). BRD / SRS / test case sinh trong CodePulse theo mẫu (cần đúng khung). |
| Mục *Mâu thuẫn* | Không vào kho khi người duyệt chưa chọn: giữ bản cũ / lấy bản mới / sửa tay. |

## 2. Quyền (spec 21)

| Quyền | Phạm vi | Mặc định | Cho phép |
|---|---|---|---|
| `docs.view` (sẵn có) | flag | mọi người | xem kho, tài liệu đã sinh (dự án mình thấy) |
| `docstudio.use` | project / all | Tester: all; Quản lý dự án: project; Quản lý tổng: all | import nghiệp vụ, gửi duyệt, sinh BRD / SRS / test case / script, sửa và comment bản nháp |
| `docstudio.approve` | project / all | Quản lý dự án: project; Quản lý tổng: all | duyệt mục nghiệp vụ vào kho, rollback, duyệt tài liệu, đưa test case vào Testcase, tạo MR |
| `docstudio.config` | flag | admin | mẫu BRD / SRS, repo automation |

Từ 2026-12-22 mỗi nội dung có quyền thêm, sửa, xoá riêng: bảng đầy đủ ở 21 §18.3.7.

Hai quyền đầu gán được trong bộ quyền của dự án (§13 spec 21) — cách cấp quyền cho BA. Không tự duyệt
import / tài liệu do chính mình gửi? **[Quyết định]** Được: phản ánh tách vai QA / Lead-BA bằng quyền,
không bằng người; một người giữ cả hai quyền là được giao cả hai việc. Audit ghi người gửi và người duyệt.

## 3. Kho nghiệp vụ (F2)

Một kho mỗi dự án = chuỗi **phiên bản** `biz_versions` (số tăng dần). Mỗi phiên bản giữ **toàn bộ**
mục (JSONB) — so sánh, rollback và truy vết đọc thẳng một bản, không ghép delta.

Mục: `{key, kind, parent, code, title, body, source: {name, where}, hash}`.
- `kind`: `module` › `function` › `rule` (quy tắc Rx / AC). `key` do server dựng, ổn định qua các lần
  import: `slug(module)`, `…/slug(chức năng)`, `…/r-<code>` (code R1, AC2…) hoặc `…/slug(tiêu đề)`.
  `slug` bỏ dấu tiếng Việt, `[a-z0-9-]`, ≤ 60 ký tự.
- `hash` = sha256(kind, title, body)[:16]: đổi nội dung → đổi hash (truy vết §6).
- `source`: file / link và trang, mục, sheet (AI ghi, ≤ 200 ký tự).

Rollback về bản *n* = phiên bản mới chép bản *n* (không xoá lịch sử). So sánh hai bản: thêm / bớt /
đổi theo `key`, kèm nội dung trước – sau.

### 3.1 Sửa, xoá một mục ngay trong kho (người dùng 2026-12-22)

- `PATCH /docstudio/{bp}/kb/items` `{version, key, title, body}` (`docstudio.kb_edit`) và
  `DELETE /docstudio/{bp}/kb/items?key=&version=` (`docstudio.kb_delete`). Chỉ trên bản hiện hành.
- **Thêm quy tắc bằng tay** (người dùng 2026-12-23): `POST /docstudio/{bp}/kb/items` `{node_id, code, title, body}`
  (`docstudio.kb_add`), không qua AI, không qua duyệt. `node_id` là module (quy tắc vào mục *Chung* của module) hoặc chức
  năng trong cây; trống = *Chung toàn dự án*. `key` dựng như import nên import sau có cùng mã hoặc cùng
  tên sẽ gặp đúng mục này. Cùng nơi mà trùng mã, hoặc trùng tên khi một bên không có mã → 409, không ghi đè. Tối đa
  200 quy tắc / người / ngày. Nguồn ghi *Nhập tay*. Module / chức năng mới vẫn thêm ở cây (tab Import).
- Mỗi lần thêm / sửa / xoá là một phiên bản kho mới; bản cũ giữ nguyên, so sánh và rollback được.
- `version` là bản người dùng đang xem; kho đã đổi thì 409, không ghi đè.
- Sửa giữ nguyên `key`, mã (R1, AC-2: `key` tạo từ mã) và nguồn. Tên module / chức năng trong cây nguồn luôn theo
  kho, kể cả sau rollback.
- Duyệt một import cũ không được âm thầm ghi đè: mục nào trong kho đã sửa, xoá hoặc thêm sau khi import đọc thì bị bỏ
  chọn, cập nhật nội dung so sánh và trả 409; người duyệt xem và chọn lại.
- Nguồn của mục đã xoá vẫn ghi *Đã vào kho*. Muốn AI tách lại thì *Đọc lại* hoặc *Thay bản mới*.
- Xoá một module / chức năng thì xoá cả mục bên trong; màn hình nêu số mục trước khi xoá. Nguồn và nút
  trong cây còn nguyên; nút đó giờ đổi tên hoặc xoá được.
- Tài liệu dựa vào mục đã đổi hiện *Cần sinh lại*, testcase hiện *Cần rà soát*.
- Góp ý: `PATCH` / `DELETE /docstudio/docs/{id}/comments/{comment_id}`; sửa thì hiện "đã sửa" (`edited_at`).

## 4. Import (F1)

1. Người có `docstudio.use` chọn nguồn (≤ 5: file, link, văn bản dán; ảnh ≤ 5) + ghi chú → job AI
   (hàng đợi *asked*). Nội dung nguồn đọc bằng `app/docs/synthesis.fetch_all`.
2. AI nhận nguồn + kho hiện hành (gọn: key, tiêu đề, 300 ký tự thân, ≤ 80 000 ký tự) và trả các mục
   tách được, mỗi mục một nhãn `new | changed | duplicate | conflict`, `matches` (key cũ), lý do.
3. Server kiểm lại nhãn: key trùng và hash trùng → `duplicate`; key trùng, hash khác mà AI ghi `new`
   → `changed`; `matches` không có trong kho → `new`. Mỗi mục có đúng một nhãn **kèm lý do và trích
   đoạn mục cũ**; người dùng đổi được nhãn (tiêu chí chấp nhận được viết lại: AI có thể sai nhãn,
   người duyệt sửa trước khi đưa vào kho).
4. Người import tick *đưa vào* / *bỏ qua* từng mục rồi **Gửi duyệt** (`review`).
5. Người có `docstudio.approve` sửa lựa chọn, xử lý *Mâu thuẫn* (giữ cũ / lấy mới / sửa tay), bấm
   **Duyệt vào kho** → phiên bản mới; hoặc **Trả lại**. Import dựa trên bản *n* mà kho đã sang bản
   khác vẫn duyệt được: nhãn được tính lại theo kho hiện hành ngay lúc duyệt (mục đã có cùng hash
   thành *Trùng*).
6. Mục chỉ vào kho khi được duyệt. `duplicate` được duyệt chỉ cập nhật nguồn.

Giới hạn: 20 lần chạy AI / người / ngày (import + sinh), 3 job đang chạy / người, ≤ 300 mục / import.

## 5. Sinh tài liệu (F3, F4, F5)

Bảng `biz_docs`, `kind`:
- **brd**: phạm vi = các module / chức năng chọn (kèm mọi Rx con) → Markdown theo mẫu BRD (Mục đích,
  Phạm vi, Luồng, User story, GUI, Acceptance Criteria, Quy tắc Rx, Câu hỏi mở). Tiêu đề `##` của mẫu
  thiếu trong bản sinh → cảnh báo. Tải **.docx** (bộ ghi docx nội bộ `app/docstudio/docx.py`, không thêm thư viện:
  tiêu đề, đoạn, danh sách, bảng, code) hoặc .md.
- **srs**: từ một BRD (nội dung BRD + phạm vi của nó) hoặc từ kho → mẫu SRS (chức năng, phi chức năng,
  API, dữ liệu, ràng buộc). Tải .docx.
- **testcases**: từ phạm vi kho (± BRD / SRS làm ngữ cảnh). Mỗi ca: loại (Functional, Negative,
  Boundary, UI/UX, Security, Performance), mức ưu tiên, tiền điều kiện, bước + kết quả mong đợi,
  `refs` = key mục nghiệp vụ (Rx / AC) mà ca kiểm. Ca không có ref hợp lệ bị loại (cảnh báo). Xuất
  **CSV / Excel** (cột: Mã, Tiêu đề, Loại, Ưu tiên, Tiền điều kiện, Bước, Kết quả mong đợi, Rx/AC).
  **Đưa vào Testcase** (người duyệt, bộ đích chọn): tạo ca `source=ai`, tag loại + `rx:<code>`,
  trạng thái *Đã duyệt* nếu người duyệt giữ `tests.approve` ở dự án đó, không thì *Chờ duyệt*.
  Loại → `type` của Testcase: Functional / Negative / Boundary → functional, UI/UX → usability,
  Security → security, Performance → performance.
- **automation**: từ một bộ test case đã duyệt + một **repo automation** đã cấu hình (repo, framework
  Java Selenium/TestNG | Playwright TS | Appium WDIO, command `.claude`, nhánh đích, thư mục gợi ý).
  Tạo một *command run* (spec RUNBOOK §15) trên repo đó; trước khi chạy, worker ghi vào bản clone
  `.codepulse/docstudio/` (`testcases.json`, `requirements.md`, `README.md` mô tả việc cần làm) và
  truyền tham số `framework=… input=.codepulse/docstudio target=<thư mục>`. Xong, file command tạo
  / sửa trong repo (trừ `.codepulse/`, `.claude/`, tối đa 200 file, 2 MB, chỉ text) được chép vào
  tài liệu để duyệt. **Tạo MR** (người duyệt): nhánh mới `docstudio/<id>-<slug>` từ nhánh đích, một
  commit với các file, Merge / Pull Request về nhánh đích — **không bao giờ push thẳng** nhánh đích.
  Repo có `allow_external_llm = false` hoặc tắt review → không chạy (code repo sẽ tới LLM).

Mọi tài liệu sinh ra ở **Nháp** (`draft`). Người có `docstudio.use` sửa trực tiếp nội dung (BRD / SRS:
Markdown; test case: từng ca; script: từng file) và comment; **Duyệt** (`approved`) cần
`docstudio.approve`. Sửa một tài liệu đã duyệt đưa nó về Nháp.

Mỗi tài liệu lưu `refs` = {key: hash} của các mục nghiệp vụ dùng lúc sinh và `base_version`.
Ngân sách: chung `MONTHLY_LLM_BUDGET_USD`; chi phí ghi audit `docstudio.cost` (cộng vào chi tiêu tháng).

## 6. Truy vết (F6)

Ma trận theo dự án: hàng = mục nghiệp vụ hiện hành, cột = BRD / SRS / Test case / Script, ô = các tài
liệu tham chiếu mục đó (test case: số ca). Một tài liệu **cần sinh lại** khi có ref mà hash hiện hành
khác hash lúc sinh hoặc mục đã bị bỏ khỏi kho; chỉ tính tham chiếu trực tiếp (không lan theo chuỗi), để
cờ không phủ hết mọi thứ. Danh sách tài liệu và ma trận hiện nhãn *Cần sinh lại* kèm mục đã đổi;
**Sinh lại** tạo bản nháp mới cùng phạm vi (bản cũ giữ nguyên).

## 7. API (`app/api/routers/docstudio.py`, tiền tố `/docstudio`)

| Method | Path | Quyền |
|---|---|---|
| GET | `/docstudio/projects` | dự án thấy được + quyền của mình ở từng dự án |
| GET | `/docstudio/{bp}/kb?version=` | kho (bản hiện hành hoặc bản chọn) | view |
| GET | `/docstudio/{bp}/kb/versions` · `/kb/compare?a=&b=` | lịch sử, so sánh | view |
| POST | `/docstudio/{bp}/kb/rollback` `{version}` | rollback | approve |
| POST | `/docstudio/{bp}/extract?filename=` | chữ của một file tải lên (không lưu) | use |
| POST | `/docstudio/{bp}/images?filename=` | tải một ảnh chụp làm nguồn import | use |
| GET/DELETE | `/docstudio/images/{id}` | xem / bỏ ảnh chưa gửi (của mình) | use |
| GET/POST | `/docstudio/{bp}/imports` | danh sách / tạo import (`urls`, `files`, `images`, `instruction`) | view / use |
| GET | `/docstudio/imports/{id}` | chi tiết | view |
| PATCH | `/docstudio/imports/{id}/items` `{items: [{id, decision, label?, resolution?, body?}]}` | chọn từng mục | use (approve khi đang chờ duyệt) |
| POST | `/docstudio/{bp}/imports/discard` `{ids}` | huỷ nhiều import, tất cả hoặc không import nào; có import đã kết thúc → 409 | như `/discard` từng import |
| POST | `/docstudio/imports/{id}/submit` · `/approve` · `/return` · `/discard` · `/retry` | | use / approve / approve / người gửi hoặc approve / use |
| GET/POST | `/docstudio/{bp}/docs` | danh sách / sinh (`kind`, `scope`, `parent_id`, `instruction`, `target_id`) | view / use |
| GET/PATCH/DELETE | `/docstudio/docs/{id}` | xem / sửa (`title`, `body`, `cases`, `files`) / bỏ nháp | view / use / use |
| POST | `/docstudio/docs/{id}/approve` · `/regenerate` · `/comments` | | approve / use / use |
| GET | `/docstudio/docs/{id}/export?format=docx\|csv\|xlsx` | tải | view |
| POST | `/docstudio/docs/{id}/testcases` `{suite_id}` · `/merge-request` | đưa vào Testcase / tạo MR | approve |
| GET | `/docstudio/{bp}/trace` | ma trận truy vết | view |
| GET/PUT | `/docstudio/templates/{kind}?bp=` | mẫu BRD / SRS | view / config |
| GET/POST/PATCH/DELETE | `/docstudio/targets` | repo automation | view / config |
| GET | `/docstudio/{bp}/repos` | repo của dự án chọn làm repo automation | view |

Ảnh chụp màn hình làm nguồn import (bảng `biz_import_images`, migration `f8a0c2e4b6d9`): tải trước qua
`POST /docstudio/{bp}/images` (body là byte ảnh PNG / JPEG / WebP / GIF ≤ 5 MB, quyền `docstudio.use`), rồi gửi
`image_ids` khi tạo import (≤ 5, tính riêng với 5 nguồn kia). Ảnh chưa gửi chỉ người tải thấy
(`GET` / `DELETE /docstudio/images/{id}`), tự xoá sau một ngày (job retention hằng ngày); ảnh đã gửi gắn với
import, không ai tải lại được, AI đọc qua công cụ Read, và bị xoá khi import được duyệt vào kho, bị bỏ, hoặc lỗi
quá 7 ngày không chạy lại (import chỉ giữ tên ảnh trong danh sách nguồn). Màn DocStudio
nhận ảnh qua ô chọn file, kéo thả, hoặc dán (Ctrl+V) vào form import.

## 8. Kiểm thử

Unit: slug / key, nhãn được server kiểm lại, so sánh hai phiên bản, đọc kết quả AI (mục, BRD, test
case), Markdown → docx, CSV / Excel, cờ cần sinh lại, chọn file đưa vào MR. Integration (CI): import →
gửi duyệt → duyệt vào kho → phiên bản; QA không duyệt được; rollback; sinh BRD với `FakeLLMProvider`,
duyệt; test case vào Testcase; tạo MR (respx); ma trận đánh dấu cần sinh lại khi mục đổi.

## 9. Ngoài phạm vi (IDEAS.md)

Link Figma; sửa tay một mục trong kho ngoài luồng import; comment theo dòng trong tài liệu; đồng bộ
ngược test case đã sửa trong Testcase về DocStudio; tự sinh lại hàng loạt khi kho đổi.

## 10. Thư viện nguồn theo cây (phản ánh #7, người dùng duyệt 2026-12-22)

Nguồn yêu cầu: `feedback/docs/import-nguon-nghiep-vu/7-…`, mockup `dnq98.github.io/docstudio-mockup`.
Import một lần theo §4 (API) giữ nguyên; màn Import chuyển sang thư viện nguồn.

### 10.1 Quyết định **[Quyết định]**

| Câu hỏi | Chốt |
|---|---|
| Cây lấy từ đâu? | Bảng `biz_nodes` (module, chức năng), `key` trùng key của kho. Duyệt phiên bản mới thì nút còn thiếu được tạo theo kho. Đổi tên / xoá nút chỉ khi kho chưa có mục đó. |
| Hai mục đặc biệt | `inbox` (Chưa phân loại) và `common` (Chung toàn dự án); trong kho, mục chung nằm ở module `chung-toan-du-an`. |
| Kế thừa | Trên **mục đã duyệt**, không trên nguồn thô: phạm vi chức năng thêm mục Chung của module (`<module>/chung`) và mục Chung toàn dự án. |
| AI đặt khác tên module? | Mục tách từ một nguồn bị ép vào nút của nguồn đó; AI không tạo được module trùng. |
| Đọc xong thì sao? | Vào thẳng *Chờ duyệt*; mọi mục không mâu thuẫn được chọn sẵn, mâu thuẫn phải xử lý từng mục. |
| Ai duyệt? | `docstudio.approve` (gán cho QA Lead qua bộ quyền), duyệt được một phần, xử lý mâu thuẫn như §1. |
| Xoá nguồn đã vào kho | Chỉ ẩn nguồn; mục trong kho giữ nguyên. |
| Nguồn Code | Không lưu nội dung (AGENTS.md): chỉ lưu repo, nhánh, commit, đường dẫn; đọc lại đúng commit khi import. Repo cấm LLM ngoài → không thêm được. |
| Giới hạn | 10 MB / file, ảnh 5 MB, 20 nguồn / lần đưa vào kho, 40 file / nguồn Code. Nguồn dài được chia phần, nhiều lô trong cùng một import. |
| Trang UI | Server **không mở** trang: nguồn là ảnh chụp kèm link và môi trường (Dev / Staging / Production). Vì vậy không có thao tác ghi lên Production, không cần tài khoản test. Trình duyệt tự động chỉ làm khi QA xác nhận ảnh chụp không đủ (IDEAS.md). |
| Figma | Đọc chữ và cấu trúc frame qua Figma REST, token ở biến môi trường `FIGMA_TOKEN`; chưa có token thì dùng ảnh / HTML. |
| Theo dõi trang công khai | Mỗi ngày một lần (không áp dụng cho trang trên GitLab đã kết nối), so dấu nội dung; đổi thì báo trong ứng dụng cho người thêm nguồn và hiện *Trang đã đổi*. |
| Dùng chung với Testcase? | Có, qua kho đã duyệt (30 §16). |

### 10.2 Dữ liệu

- `biz_nodes`: dự án, `parent_id`, `kind`, `name`, `key` (duy nhất trong dự án).
- `biz_sources`: `place` (`inbox` / `common` / `node`), `node_id`, `type` (`doc`, `mockup`, `ui`, `code`,
  `web`, `image`), `name`, `note`, `suggestion`, `watch`, `changed_at`, `deleted_at`.
- `biz_source_versions`: `number`, `meta` (link, môi trường, repo, commit, file…), `text` hoặc `data`
  (ảnh), `digest`, `state` (`queued` / `ready` / `failed`), `error`, `import_id`, `kb_version`.
- `biz_imports` thêm `place`, `node_id`.

Trạng thái nguồn suy ra từ bản mới nhất, không lưu riêng: đang đọc hoặc import đang chạy → *Đang xử lý*;
import chờ duyệt / trả lại → *Chờ duyệt*; `kb_version` → *Đã vào kho (vN)*; đọc lỗi → *Không đọc được*;
còn lại → *Chưa vào kho*.

### 10.3 Luồng

1. Thêm nguồn vào một nút, *Chung* hoặc *Chưa phân loại*. Link, Figma, code được đọc ở job nền.
2. Nguồn ở *Chưa phân loại*: AI đề xuất nơi gắn (nút có sẵn hoặc tên module / chức năng mới) kèm lý do;
   **Chấp nhận** hoặc **Chọn khác**. Chưa gắn thì chưa đưa vào kho được.
3. **Đưa vào kho** trên một nút (module gồm cả chức năng con) hoặc *Chung* → một import từ các nguồn chưa
   vào kho. AI nhận đủ nội dung các mục của nút, module cha và mục Chung; phần còn lại của kho chỉ gửi
   tiêu đề.
4. Người duyệt xử lý theo §4.5; kho lên phiên bản, nguồn thành *Đã vào kho (vN)*. Bỏ import → nguồn về
   *Chưa vào kho*.
5. **Thay bản mới** tạo bản kế tiếp, bản cũ vẫn xem được; nguồn về *Chưa vào kho*.

**Đã có trong kho** (người dùng 2026-12-24): chọn một nút hoặc *Chung* thì dưới danh sách nguồn hiện các mục kho đang có ở
đó. Nút do duyệt tạo ra thường không có nguồn riêng (nguồn gắn ở module cha): khi đó nói rõ và dẫn tới nguồn của module,
không báo là trống.

### 10.4 API (tiền tố `/docstudio`)

| Method | Path | Quyền |
|---|---|---|
| GET | `/{bp}/tree` | cây, số nguồn, số chưa vào kho | view |
| POST / PATCH / DELETE | `/{bp}/nodes`, `/nodes/{id}` | `node_add` / `node_edit` / `node_delete` |
| POST | `/{bp}/nodes/delete` `{ids, sources}`: xoá nhiều mục, tất cả hoặc không mục nào. Chọn module thì gửi cả chức năng của nó. Mục đã có trong kho, hoặc còn nguồn đang xử lý / chờ duyệt → 409. `sources` là số nguồn bên trong người dùng đã xác nhận xoá (bị ẩn như xoá từng nguồn); khác số thực tế → 409 | `node_delete`, thêm `source_delete` khi `sources` > 0 |
| POST | `/{bp}/sources/delete` `{ids}`: ẩn nhiều nguồn, tất cả hoặc không nguồn nào; nguồn đang xử lý / chờ duyệt → 409 | `source_delete` |
| GET | `/{bp}/sources?place=&node_id=` | view |
| POST | `/{bp}/sources` (văn bản, link, Figma, code) · `/{bp}/sources/upload` (file, ảnh) | use |
| GET | `/sources/{id}` (các bản) · `/source-versions/{id}` · `/source-versions/{id}/image` | view |
| POST | `/sources/{id}/versions` · `/sources/{id}/versions/upload` · `/sources/{id}/move` · `/sources/{id}/reread` | use |
| PATCH / DELETE | `/sources/{id}` (tên, ghi chú, theo dõi) | use |
| POST | `/{bp}/push` `{place, node_id, note}` | use |

**Chọn nhiều để xoá** (người dùng 2026-12-23, thay nút *Xoá nhiều*): ô tick hiện bên trái khi rê chuột vào một mục của
cây hoặc một nguồn (màn cảm ứng: luôn hiện). Có mục đã tick thì đầu thẻ hiện số đã chọn, biểu tượng xoá và *Bỏ chọn*.
Mục không xoá được thì ô tick mờ, kèm lý do. Bảng *Các lần import* cũng vậy: huỷ nhiều lần import chưa kết thúc cùng lúc.

### 10.5 Giới hạn và an toàn

- Một lần đưa vào kho: 20 nguồn, 36 lượt gọi AI (24.000 ký tự và 5 ảnh mỗi lượt), lấy nguồn cũ nhất trước; phần
  còn lại chờ lần sau. Hai lượt chạy cùng lúc; kết quả gộp theo thứ tự nguồn. Một lượt lỗi thì cả import lỗi, không
  gọi thêm lượt mới; lượt đang chạy vẫn được ghi chi phí. Tính một lượt vào giới hạn 20 lượt AI / người / ngày; đề xuất nơi gắn có giới hạn riêng
  (100 / người / ngày, audit `docstudio.suggest`).
- AI trả lời gọn vì thời gian chờ là thời gian AI viết: không lặp tên module và tên file, chỉ ghi lý do cho mục *đã
  đổi* / *mâu thuẫn*, mục *trùng* không chép lại nội dung mà máy chủ lấy từ kho. Mục không kèm nội dung không bao giờ
  ghi đè nội dung đang có; AI báo *đã đổi* mà không ghi nội dung thì có cảnh báo; báo trùng mà không chỉ đúng mục
  nào thì mặc định *bỏ qua*, kèm cảnh báo.
- Mỗi dự án 1.000 nguồn, 500 nút, 1 GB; mỗi nguồn 100 bản; mỗi người thêm 300 nguồn / bản mỗi ngày.
- Nguồn không đọc được, hoặc phần AI trả kết quả hỏng, được trả về *Chưa vào kho* kèm cảnh báo; không bao giờ bị
  ghi là đã vào kho.
- Code: đọc lại đúng commit khi import, che bí mật (`redact`), bỏ file theo `SENSITIVE_PATHS`, kiểm lại quyền gửi
  LLM của repo. Link tới file code bị từ chối ở loại Trang web.
- Link lưu đủ để đọc lại; người chỉ xem, AI và thông báo thấy link đã bỏ phần sau dấu `?`.
- Mọi thay đổi (thêm bản, chuyển, xoá, đưa vào kho, duyệt, bỏ) khoá theo dự án.
- Trang theo dõi: job `docstudio-watch` mỗi giờ, 40 trang mỗi lượt, mỗi trang một lần / ngày.

## 11. Tiến độ và việc bị dừng (người dùng 2026-12-23)

Việc chạy nền: đọc nguồn và đề xuất nơi gắn, đưa vào kho / import, sinh BRD / SRS / test case, chạy command automation.
Trạng thái trong DB không cho biết job còn sống hay không, nên mỗi việc được đối chiếu với job của nó trong Redis:

| Trạng thái | Khi nào | Màn hình hiện |
|---|---|---|
| chờ | job còn trong hàng đợi | số việc phía trước, đã chờ bao lâu; không có worker nào chạy thì nói rõ |
| đang chạy | worker báo nhịp mỗi 30 giây | bước, số phần đã xong / tổng, tên nguồn, số mục đã tách, thời gian của phần đang chạy lâu nhất |
| đã dừng | job không còn, đã kết thúc, hoặc mất nhịp quá 3 phút | đã dừng giữa chừng |
| chưa rõ | không đọc được Redis | bước và thời gian, không kết luận là đã dừng |

- `GET /docstudio/{bp}/work` (quyền xem): các việc chưa xong. Màn hình chỉ gọi khi có việc chưa xong, 4 giây một lần.
- `biz_imports.progress`: worker ghi khi một lượt gọi AI bắt đầu hoặc xong. Trong một lượt gọi không có phần trăm.
- Job `docstudio-lost` mỗi phút: việc đã dừng (sau 2 phút kể từ lúc yêu cầu) chuyển sang lỗi, kèm chỗ dừng, để chạy lại.
  Không đọc được Redis thì không đổi gì. Không tự chạy lại, vì mỗi lần chạy tốn tiền AI. Lần chạy command do job dọn
  của phần Command (13) kết thúc.

## 12. AI là tuỳ chọn; màn hình theo mockup mới (người dùng 2026-12-24)

Người dùng: "áp dụng mockup `dnq98.github.io/docstudio-mockup` cho DocStudio; bỏ phần AI phân tích ra, nó chỉ là
option khi người dùng chọn trên UI"; "tuân thủ mockup". Chốt qua câu hỏi cùng ngày: **mọi bước AI** thành tuỳ chọn,
mặc định không chạy; làm phần AI trước (12.1), rồi dựng lại các tab theo mockup (12.2 trở đi).

### 12.1 Mọi bước AI chỉ chạy khi người dùng chọn **[Quyết định]**

| Bước | Không chọn AI (mặc định) | Chọn AI |
|---|---|---|
| Thêm nguồn vào *Chưa phân loại* | Không gọi model; nguồn chờ người gắn. Nút **Nhờ AI đề xuất** trên từng nguồn (`POST /docstudio/sources/{id}/suggest`, quyền `source_edit`) | Ô "Chưa rõ thuộc chức năng nào – để AI đề xuất" (`suggest: true` khi thêm): như §10.3.2 |
| **Đưa vào kho** (`POST /{bp}/push`, `ai`) | Mỗi nguồn có chữ thành **một mục** (`rule`) ở đúng nơi nó gắn: tên = tên nguồn, nội dung = nguyên văn, cắt ở 8.000 ký tự kèm cảnh báo; vẫn qua *Chờ duyệt*, nhãn mới / đổi / trùng do máy chủ so khoá và nội dung. Ảnh và nguồn Code không vào được (mã nguồn không chép vào kho – AGENTS.md): trả về *Chưa vào kho* kèm lý do. Không cần quyền gửi LLM, không tính vào 20 lượt AI / ngày, không tốn ngân sách | Như §10.3.3 |
| **Sinh BRD / SRS** (`POST /{bp}/docs`, `ai`) | Bản nháp tạo ngay, không qua hàng đợi: mẫu của dự án, tên tài liệu và dòng *Trong phạm vi* điền từ phạm vi, bảng của mục *Quy tắc nghiệp vụ*, *Acceptance Criteria* (mã AC…), *Yêu cầu chức năng* (FR-n, cột Nguồn = mã quy tắc) điền từ kho; phần văn xuôi để người viết | Như §5 |
| **Sinh test case** | Mỗi quy tắc trong phạm vi một ca rỗng đã gắn Rx (tối đa 80), bước và kết quả để người viết | Như §5 |
| **Sinh lại** | Theo cách tài liệu được tạo (`biz_docs.by_ai`); bản AI hỏi xác nhận vì tốn tiền | |
| Script automation | Luôn là một lần chạy command `.claude` (AI) do người dùng bấm; không có bản không AI | |

- `biz_docs.by_ai` (migration, mặc định `true` cho tài liệu cũ); import ghi `input.ai`. `ImportBrief.ai`, `DocBrief.by_ai`.
- Việc không dùng AI ghi audit `docstudio.plain`, tối đa 200 lần / người / ngày.
- `POST /{bp}/imports` (import một lần của §4, màn hình không còn dùng) vẫn là lời gọi AI tường minh.

### 12.2 Màn hình theo mockup

Bố cục, nhãn và luồng theo mockup; màu, chữ và component theo design system của ứng dụng (không chép màu mockup).
Những gì ứng dụng có mà mockup không vẽ (script automation, duyệt từng mục và xử lý mâu thuẫn, sửa / xoá mục kho,
rollback, góp ý, theo dõi trang, tiến độ việc nền) được giữ. Khác biệt cố ý với mockup: Trang UI vẫn là ảnh chụp kèm
link (§10.1); *Sinh lại* vẫn tạo bản nháp mới chứ không ghi đè; tạo / quản lý dự án vẫn ở Admin.

- **Sinh tài liệu** (12.2): bước 1 chọn một hoặc nhiều định dạng (BRD, SRS, Test case manual; *Script automation* chọn
  riêng vì nó sinh từ một bộ test case), bước 2 cây Module › Chức năng › Quy tắc có ô ba trạng thái, tìm kiếm, *Chọn tất
  cả*, nhãn tài liệu đã có; *Gộp* (mỗi định dạng một tài liệu) hoặc *Tách theo chức năng* (mỗi mục × mỗi định dạng), tối
  đa 20 tài liệu một lần, mỗi tài liệu một `POST /{bp}/docs`; lỗi giữa chừng thì báo đã tạo được bao nhiêu. Bảng
  *Tài liệu đã sinh* lọc Tất cả / Nháp / Chờ duyệt / Đã duyệt.
- **Kho nghiệp vụ** (12.3): mặc định là *Tài liệu đã duyệt* xếp theo module / chức năng (tài liệu phạm vi quy tắc treo ở
  chức năng cha, phạm vi trống là *Toàn bộ kho*), lọc theo loại, ẩn chức năng chưa có tài liệu, nhãn ＋BRD / ＋SRS / ＋TC
  mở *Sinh tài liệu* đã chọn sẵn (không tự sinh), bảng tổng quan độ phủ, xem nhanh một tài liệu. Phân đoạn *Mục nghiệp
  vụ & lịch sử* giữ nguyên màn mục kho, sửa tay, phiên bản, rollback.
- **Import** (12.4): cây *Nguồn theo chức năng* có ô tìm và gập module; form *Thêm nguồn* chọn loại bằng thẻ, có ô
  *Gắn vào chức năng* (mở sẵn ở nơi đang xem, đổi được) và ô tick để AI đề xuất (khi tick thì nguồn vào *Chưa phân
  loại*); bảng *Các lần import* có cột *Phạm vi* (`ImportBrief.place`, `node_id`) và nút *Đưa tất cả nguồn mới vào kho*:
  một lần đưa vào kho **không dùng AI** cho *Chung toàn dự án* và cho từng module còn nguồn chờ, có hỏi xác nhận; nơi chỉ
  có ảnh / code được bỏ qua.

### 12.3 Gửi duyệt, trả lại, bản nháp mới (12.5)

> Từ 25/12/2026 việc duyệt và sửa bản đã duyệt theo 38 §5: chỉ duyệt bản đang chờ, sửa qua bản sửa đổi.

Trạng thái tài liệu thêm `review` (Chờ duyệt) và `returned` (Trả lại); migration thêm `submitted_by/at`, `returned_by`,
`return_note`.

| Thao tác | Ai (quyền) | Từ → đến |
|---|---|---|
| `POST /docs/{id}/submit` *Gửi duyệt* | `docstudio.draft` | `draft` / `returned` → `review` |
| `POST /docs/{id}/withdraw` *Rút lại để sửa* | `docstudio.draft` | `review` → `draft` |
| `POST /docs/{id}/return` `{note}` *Trả lại* | `docstudio.doc_approve` | `review` → `returned`, lý do bắt buộc |
| `POST /docs/{id}/approve` *Duyệt* | `docstudio.doc_approve` | `draft` / `review` → `approved` (người duyệt vẫn duyệt thẳng một bản nháp được, như trước) |
| `POST /docs/{id}/clone` *Tạo bản nháp mới* | `docstudio.draft` | bản `approved` giữ nguyên; bản mới `draft` cùng nội dung, tên thêm "(bản sửa)" |

Đang `review` thì không sửa được và người không có quyền duyệt không xoá được (409, rút lại trước). Người gửi / người trả lại và lý do chỉ trả về khi tài liệu đang ở đúng trạng thái đó. Sửa bản `returned` đưa nó về `draft`. Xuất, truy vết, làm ngữ
cảnh và *Sinh lại* coi `review` / `returned` như bản nháp.

### 12.4 Xuất test case theo mẫu Text / Steps (một phần của 12.7)

`GET /docs/{id}/export?format=xlsx&template=text|steps` trả sheet 18 cột mà công cụ quản lý test nhập được (ID, Section,
References, Attachments, Title, Preconditions, Created By, Created On, Priority, Steps, Expected Result, Steps (Step),
Steps (Expected Result), Suite, Suite ID, Type, Updated By, Updated On). *Text*: mỗi ca một dòng, bước đánh số trong
*Steps*, kết quả trong *Expected Result*. *Steps*: mỗi bước một dòng ở *Steps (Step)* / *Steps (Expected Result)*, chỉ
dòng đầu của ca có ID và Title. Section là tên tài liệu; Suite / Suite ID để trống (theo dự án, chưa cấu hình). Ô giống
công thức vẫn là chữ. `template` với `format` khác `xlsx` → 422.

### 12.5 Gói import theo module (một phần của 12.6)

Một lần import được duyệt theo **gói**: mỗi gói là các mục cùng module (phần đầu của `key`). `POST /imports/{id}/approve`
và `/return` nhận thêm `modules: [key]` (bỏ trống = mọi gói còn lại, như trước).

- Duyệt gói: chỉ các mục được chọn của những module đó vào kho, tạo một phiên bản kho; mọi mục của gói mang
  `stage: "applied"` và không chọn / sửa lại được (409). Các gói khác vẫn chờ duyệt.
- Trả lại gói: các mục của gói mang `stage: "returned"`; gói khác không bị chặn.
- Khi không còn gói nào chờ: có gói bị trả lại → import về `ready` cho người import sửa lựa chọn và gửi duyệt lại (gửi lại
  xoá `stage: "returned"`); không còn gói nào → `applied`, lúc đó nguồn của import mới được ghi là đã vào kho.
- `ImportBrief.packages = {total, applied, returned}`; `applied_version` là phiên bản kho của lần duyệt gói gần nhất.
- Huỷ một import đã duyệt một phần: các nguồn chờ lại như mọi lần huỷ; phần đã vào kho giữ nguyên.

### 12.6 Chia nhỏ một nguồn theo chức năng (phần còn lại của 12.6)

Một tài liệu dài (nguồn `doc` hoặc `web` đã đọc xong) được cắt theo **tiêu đề của chính nó**, không gọi model:
mức `#` cao nhất xuất hiện từ hai lần, hoặc các dòng đánh số cấp một (`1. …`, `II. …`, `Chương 2: …`); tối đa 40 phần.
Đoạn trước tiêu đề đầu là *Phần mở đầu* khi dài từ 200 ký tự, ngắn hơn thì đi cùng phần đầu.

- `GET /sources/{id}/parts` → `{module_id, parts: [{n, heading, chars, line, node_id}]}`; `node_id` là chức năng trùng tên
  tiêu đề nếu cây đã có. Dưới hai tiêu đề → danh sách rỗng.
- `POST /sources/{id}/split` `{module_id | module, parts: [{n, place: common | node | new, node_id?, name?}]}`: mỗi phần
  giữ lại thành một nguồn `doc` mới tên `<nguồn> · Phần j/n: <tiêu đề>` ở nơi đã chọn (`new` tạo chức năng trong module,
  cần `docstudio.node_add`); phần không nêu bị bỏ. Cần `docstudio.source_edit` và `docstudio.source_add`.
- Nguồn gốc chuyển về module, bản hiện tại mang `meta.split = n` và có trạng thái `split` (*Đã chia nhỏ*): vẫn xem được,
  không được đưa vào kho; *Thay bản mới* cho nó một bản chờ vào kho như thường. Chia lại một nguồn đã chia → 409.

Khác mockup: mockup để AI đề xuất cách chia; ở đây cách chia đọc từ tiêu đề, người dùng chọn nơi gắn.

### 12.7 Dạng Text / Steps và đồng bộ lại sang Testcase (12.7)

- `DocIn.case_form: text | steps` (cột `biz_docs.case_form`, trống = steps), chọn ở *Sinh tài liệu* khi có định dạng Test
  case; *Sinh lại* và *Tạo bản nháp mới* giữ dạng. Khi đưa sang Testcase, ca của bộ *text* có `template = text` (các bước
  đánh số trong một ô, kết quả trong một ô), bộ *steps* có `template = steps` như trước.
- `POST /docs/{id}/testcases/sync` `{overwrite}` (*Đồng bộ lại sang Testcase*): bộ test case **đã duyệt** và đã từng được
  đưa sang Testcase được đè lên các ca nó đã tạo, khớp theo mã `TC-n`. Cần `docstudio.push_tests` và `tests.edit`.
  - Ca không ai sửa tay: cập nhật, bản cũ vào lịch sử của ca (`via = import`).
  - Ca đã bị sửa tay trong Testcase (có bản lịch sử `via` khác `import`): giữ nguyên và nêu tên trong `conflicts`; chỉ
    ghi đè khi gọi lại với `overwrite: true` (giao diện hỏi xác nhận).
  - Ca mới trong bộ: thêm vào cùng bộ Testcase. Ca không còn trong bộ: giữ trong Testcase, nêu trong `missing`.
  - Trả `{doc, updated, added, same, conflicts, missing}`. Trạng thái duyệt của ca đang có không đổi.

### 12.8 Biên bản nghiệm thu (12.7)

Loại tài liệu `acceptance` (migration mở rộng CHECK của `biz_docs.kind`), tạo ở *Sinh tài liệu* như BRD / SRS, cần
`docstudio.generate`. **Không gọi model** dù `ai` là gì: bản nháp được viết ngay từ dữ liệu hệ thống đang có.

1. *Thông tin chung*: dự án, ngày lập, phiên bản kho, *Căn cứ* = các BRD / SRS / bộ test case **đã duyệt** có phạm vi giao
   với phạm vi chọn (tối đa 20).
2. *Phạm vi nghiệm thu*: các chức năng trong phạm vi, module và số quy tắc.
3. *Kết quả kiểm thử*: mỗi chức năng một dòng Số ca / Pass / Fail / Khác / Chưa chạy, lấy từ **lần chạy gần nhất**
   (`test_run_tests`) của các ca mà bộ test case đã duyệt đã đưa sang Testcase; ca tính cho chức năng của quy tắc nó bám.
   Chức năng chưa có ca trong Testcase để trống và được nêu trong cảnh báo.
4. *Tồn tại và ghi chú*, 5. *Kết luận*, 6. *Ký xác nhận*: để người điền.

Sửa, gửi duyệt, duyệt, tạo bản nháp mới, xuất docx / md như BRD / SRS. Không là cột trong ma trận truy vết. Số liệu là
ảnh chụp lúc tạo: muốn số mới thì *Sinh lại*.

### 12.9 Dọn kho: sửa / xoá mục tại chỗ, xoá nguồn và import kèm mục của chúng

Yêu cầu của người dùng 24/12/2026; thay câu "mục đã vào kho luôn giữ nguyên" của §10.1 bằng một lựa chọn.

- **Tab Import, "Đã có trong kho"**: mỗi mục có *Sửa* (`docstudio.kb_edit`) và *Xoá* (`docstudio.kb_delete`) như ở tab Kho
  nghiệp vụ, và nút *Xoá cả N mục khỏi kho* cho mọi mục kho đang giữ ở module / chức năng đang xem.
- `POST /{bp}/kb/items/delete` `{version, keys}`: các mục nêu tên rời kho trong **một** phiên bản mới. Module / chức năng
  còn giữ một mục không nêu tên thì ở lại. `version` cũ → 409.
- **Xoá nguồn** `DELETE /sources/{id}?items=true`, `POST /{bp}/sources/delete` `{ids, items}`: mặc định như cũ (nguồn ẩn,
  kho giữ nguyên). Với `items` (cần thêm `docstudio.kb_delete`): các mục kho **ghi tên nguồn đó** và nằm ở nơi nguồn được
  gắn (chức năng / module / Chung) rời kho trong một phiên bản mới. Mục đã được nguồn khác đọc lại sau đó mang tên nguồn
  kia nên ở lại.
- **Xoá import đã vào kho** `POST /imports/{id}/discard` `{items}`, `POST /{bp}/imports/discard` `{ids, items}`: import
  `applied` (hoặc đã duyệt một phần) giờ cũng rời danh sách (`discarded`), quyền như huỷ import. Không `items`: kho và
  trạng thái nguồn giữ nguyên. Với `items` (cần `docstudio.kb_delete`): các mục import **thêm mới** rời kho trong một phiên
  bản mới và nguồn của nó trở lại *Chưa vào kho*; mục import chỉ **sửa** thì giữ (muốn hoàn lại thì *Quay về phiên bản*).
- Không gì bị xoá hẳn: mọi thay đổi kho là một phiên bản mới, phiên bản cũ vẫn giữ các mục; nguồn và import chỉ bị ẩn.

### 12.10 Sửa sau review (24/12/2026)

- **Đồng bộ lại (§12.7)**: "ca bị sửa tay" là ca có **nội dung** khác với cái màn này để lại lần gần nhất (so bản lịch sử
  đầu tiên không phải `import` sau lần `import` cuối với ca hiện tại, bỏ `status` và `code`). Duyệt ca trong Testcase
  không còn bị coi là sửa tay; ghi đè xong thì hết xung đột. Bộ có hai ca trùng số → 422; mã `TC-n` đã có trong bộ
  Testcase mà không do tài liệu tạo → 409. Bộ Testcase bị xoá → tài liệu coi như chưa từng đưa sang (đưa lại được).
- **Gói import (§12.5)**: module không có mục nào được chọn vẫn duyệt được khi một gói trước đã vào kho (không tạo phiên
  bản mới). Lý do trả lại ghi kèm tên module và không bị lần quyết định sau xoá mất.
- **Chia nhỏ (§12.6)**: đọc lại một nguồn đã chia nhỏ cho bản mới chờ đưa vào kho như thường; phần mở đầu trước tiêu đề đầu
  tiên (phần thứ 41) giữ được.
- **Biên bản nghiệm thu (§12.8)**: kết quả của một ca là của **lần chạy gần nhất** tính trên mọi dòng tham số của ca (một
  dòng Fail là Fail); mỗi ca chỉ tính một lần, ở chức năng của quy tắc đầu tiên nó bám; ngày lập theo `REPORT_TZ`.

### 12.11 Sửa các lỗi nhỏ sau review (24/12/2026)

- **Chia nhỏ (§12.6)**: số La Mã chỉ nhận chữ hoa và dòng không thụt lề ("a) …", "i. …" là mục của danh sách); dòng trong
  khối mã (``` hoặc ~~~) không là tiêu đề. `GET /parts` trả `version_id`, `POST /split` gửi lại: nguồn có bản mới từ lúc
  xem → 409. Các phần tính vào hạn mức thêm nguồn như mọi cách thêm khác. Không nêu module thì bản gốc về module của
  chức năng đầu tiên nhận một phần. Nguồn **đã vào kho** vẫn chia được (như khi chuyển chỗ): giao diện cảnh báo nội
  dung có thể vào kho hai lần và chỉ chỗ xoá mục cũ.
- **Đồng bộ lại (§12.7)**: thay đổi do đồng bộ ghi vào lịch sử ca là `via = sync` (migration mở rộng CHECK), nên nhập lại
  từ file hay BDD cũng được nhận là sửa tay. Ca đã chuyển sang bộ Testcase khác: không tạo lại, nêu trong `conflicts`.
  Dạng Text mà các bước dài quá giới hạn một ô của Testcase → 422 (không cắt âm thầm); đổi dạng thì ô của dạng kia được
  xoá trống. *Tạo bản nháp mới* của một bộ đã sang Testcase giữ liên kết: duyệt xong thì đồng bộ lại lên chính các ca đó.
- **Sửa bộ test case**: ca gửi lên không có số nhận số kế tiếp chưa dùng; hai ca trùng số → 422.
- **Biên bản nghiệm thu (§12.8)**: xét tới 500 tài liệu đã duyệt (trước là 100).
- `biz_docs.case_form` có CHECK `text | steps`.

### 12.12 Không dùng AI thì giữ nguyên bản gốc (người dùng 25/12/2026) **[Quyết định]**

Người dùng: "nếu không chọn option AI thì ứng dụng sẽ giữ nguyên bản gốc để đẩy lên bao gồm cả nội dung và hình ảnh".
Thay phần "cắt ở 8.000 ký tự" và "ảnh không vào được" của §12.1.

- **Bản gốc của nguồn**: file tải lên (tài liệu, mockup HTML) lưu nguyên trong `biz_source_files` (migration; `n = 0` là file,
  `n ≥ 1` là ảnh trong tài liệu), tính vào 1 GB nguồn của dự án. Mã nguồn vẫn không lưu (AGENTS.md).
- **Ảnh trong .docx**: mỗi ảnh PNG / JPEG / WebP / GIF thành một dòng `![Ảnh n](asset:n)` đúng chỗ trong chữ; ảnh trong ô bảng
  nằm ngay sau bảng. Tối đa 200 ảnh, 5 MB / ảnh, 40 MB / file. Hình trình duyệt không hiện được (EMF, biểu đồ, ảnh liên kết
  ngoài) để lại một dòng nói rõ, kèm cảnh báo. PDF, .doc, .xlsx, HTML: hiện phần chữ, hình và bố cục xem ở file gốc.
  Chữ trong khung nội dung (content control) và công thức cũng được lấy; chú thích cuối trang, phần vượt giới hạn đọc và ảnh hỏng có
  cảnh báo, không mất âm thầm.
- **Mục trong kho** từ một lần đưa vào không dùng AI có `original {version, digest, kind: text | image, whole}`: trỏ tới bản của
  nguồn, nên đủ chữ và ảnh mà mỗi phiên bản kho không chép lại. `body` là phần đầu (tối đa 8.000 ký tự) để tìm và liệt kê. Khi
  `body` không phải là toàn bộ, `hash` tính theo `digest`: đổi ở bất kỳ đâu trong bản gốc cũng là *đã đổi*.
- Mục có `body` không phải toàn bộ chỉ sửa được tên; nội dung sửa bằng *Thay bản mới* ở nguồn (422). Mục ngắn sửa tay được, khi đó
  không còn là bản gốc.
- **Ảnh tải lên riêng** vào kho được không cần AI: mục hiện ảnh, `body` là ghi chú của nguồn. Chỉ nguồn Code và nguồn không có chữ ở lại.
- `GET /docstudio/source-versions/{id}/assets/{n}`, `/original` (luôn là tải xuống): ai xem được dự án thì đọc được. Nguồn đã xoá: chỉ
  còn đọc được bản mà một phiên bản kho đang trỏ tới.
- AI viết BRD / SRS / test case / script (khi người dùng chọn) đọc toàn văn bản gốc trong giới hạn của prompt; phần không vừa có cảnh
  báo. AI chỉ đọc chữ, ảnh trong tài liệu chưa được gửi; lần đưa vào kho có AI cảnh báo số ảnh không được xem.
- Mỗi import ghi **Dùng AI / Không dùng AI** ở bảng và chi tiết; lý do của mục chỉ mang chữ "AI:" khi AI đã đọc. *Chạy lại* một import
  có AI hỏi xác nhận.
- Nguồn tải lên trước bản này chỉ còn phần chữ: tải lại file mới có ảnh và file gốc.

### 12.13 Chỉnh sửa và lưu nháp tài liệu AI sinh (người dùng 25/12/2026) **[Quyết định]**

- BRD, SRS và biên bản nghiệm thu: **Chỉnh sửa** (quyền `docstudio.draft`, ở trạng thái nháp / trả lại / đã duyệt) mở trình soạn
  Markdown với *Soạn / Song song / Xem trước*, sửa được cả tên. **Lưu nháp** (Ctrl/⌘+S) lưu bao nhiêu lần cũng được và vẫn ở trong
  trình soạn; tài liệu ở trạng thái `draft` tới khi *Gửi duyệt*.
- Sửa bản đã duyệt đưa nó về nháp: màn hình nói trước và chỉ sang *Tạo bản nháp mới*.
- Phần chưa lưu được giữ trong trình duyệt (tải lại trang thì hỏi khôi phục); thoát khi chưa lưu thì hỏi.
- `PATCH /docstudio/docs/{id}` nhận `base_hash` (= `content_hash` lúc mở): đã có người khác lưu thì 409, không ghi đè âm thầm.
  `base_status` (trạng thái lúc mở): tài liệu vừa được duyệt / trả lại thì cũng 409, lưu nháp không tự huỷ một lượt duyệt.
