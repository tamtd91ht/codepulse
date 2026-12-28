# 38 – DocStudio cho Lead QC: kiểm soát chất lượng tài liệu kiểm thử

Nguồn: file yêu cầu "Yêu cầu cải tiến DocStudio – góc nhìn Lead QC" người dùng giao ngày 25/12/2026. File này ghi kết quả đối
chiếu với code và các quyết định thiết kế; nối tiếp 35 (DocStudio). Chỗ nào khác 35 thì 38 đúng.

## 1. Đối chiếu với code (25/12/2026)

| Mục | Thực tế trong code |
|---|---|
| H-06 | Nút Sửa / Xoá chỉ vẽ **bên trong** mục đã mở, dưới toàn bộ nội dung; chỉ có ở phiên bản hiện hành và khi có `docstudio.kb_edit` / `kb_delete`. |
| H-10 | Import không mất: *Xoá import* đặt trạng thái `discarded` và danh sách lọc bỏ trạng thái này. |
| H-13 | Máy chủ **không** chặn duyệt bản "Cần sinh lại" và **không** chặn tự duyệt; duyệt được thẳng từ `draft` (35 §12.3). |
| H-17 | BRD, SRS, Test case, Biên bản nghiệm thu chọn cùng nhau được. Script automation đứng riêng vì đầu vào là một bộ test case đã duyệt. |
| H-21 | Ma trận đếm số ca trỏ **thẳng** vào mục, không cộng dồn lên chức năng và module. |
| H-22 | Đã có đẩy sang Testcase và *Đồng bộ lại* (35 §12.7), nhưng chỉ hiện khi bộ đã duyệt, nên bộ nháp không thấy nút. |
| Quyền | 21 §18.3: từng thao tác một quyền `docstudio.*` theo dự án, cấp ở Admin › Phân quyền. |

## 2. Thứ tự làm

1. Kho: xác nhận khi xoá, bản thay đổi (changeset), thùng rác, CRUD trên cây (phần 4, 5.C).
2. Soạn test case và quy trình duyệt (5.E, 5.F). 3. Import (5.B). 4. Tổng quan, truy vết (5.A, 5.G).
5. Nối Testcase (5.H). 6. Wizard, cấu hình, trải nghiệm chung (5.D, 5.I, 5.J).

**Import không dùng AI (B2) và quyết định 35 §12.12.** Hai yêu cầu cùng ngày: giữ nguyên bản gốc cả chữ và ảnh, và không để một
file thành một quy tắc. Cách làm: tách theo tiêu đề của tài liệu, mỗi phần **giữ nguyên văn và ảnh** của mình, file gốc vẫn lưu.
Không có AI nào sửa chữ.

## 3. Xác nhận trước khi xoá (yêu cầu 4.0)

- Mọi endpoint xoá của DocStudio, huỷ import và rollback cần `?confirm=true`; thiếu thì 400 và không có gì thay đổi.
- Màn hình dùng một hộp thoại chung (`components/Confirm.tsx`), không dùng `window.confirm` / `window.prompt`. *Huỷ* được chọn sẵn nên
  Enter và Esc đều không xoá; nút xoá màu cảnh báo, ghi rõ hành động và số lượng.
- Ảnh hưởng lớn (module hoặc chức năng có mục con, tài liệu đã duyệt, từ 10 mục, rollback): phải gõ `XOA`.
- `POST /docstudio/{bp}/kb/impact` `{keys}` hoặc `{version}`: số module, chức năng, quy tắc (gồm mục con), tài liệu và test case dựa vào
  chúng. `version` là cho rollback: mục sẽ mất hoặc đổi, số mục được khôi phục, tài liệu đang đúng sẽ thành cũ. `sources` /
  `imports` là các mục nguồn hoặc import đó đã đưa vào kho. Rollback gửi kèm `seen` (phiên bản đã xem ảnh hưởng); kho đã đổi thì 409.

## 4. Bản thay đổi của kho (yêu cầu phần 4)

- Sửa kho bằng tay là soạn một **bản thay đổi** (`biz_changesets`): thêm quy tắc, thêm module / chức năng, sửa, đổi mã, chuyển mục
  cha, xoá. Mỗi người có một bản đang soạn ở mỗi dự án. Kho chưa đổi gì cho tới khi bản được duyệt; khi đó cả bản thành **một**
  phiên bản với ghi chú tự động `+5 / ~2 / -1`.
- Soạn và gửi duyệt cần `docstudio.use`; duyệt, trả lại (phải có lý do) cần `docstudio.approve`. Người duyệt tự duyệt bản của mình
  được; xoá từ 10 mục trở lên thì phải ghi lý do.
- `rev` tăng mỗi thao tác; thao tác gửi `rev` cũ thì 409, nên hai cửa sổ không ghi đè nhau. Hoàn tác một bước, bấm lần nữa là làm lại.
- Mỗi bước giữ mục **trước** và **sau**. Kho đổi ở đúng mục đó, mã đã bị dùng, nơi đặt không còn, hoặc nơi bị xoá có mục mới: 409
  nêu tên mục, không ghi đè. `op: drop` bỏ riêng thay đổi ở các mục đó, phần còn lại giữ nguyên.
- Bản bị trả lại, khi người soạn sửa tiếp, thành `open`: người khác không thấy cho tới khi gửi lại.
- Mã mục (`key`) chứa mục cha, nên chuyển mục là đổi `key`. Khi duyệt, tài liệu (`refs`, `scope`, từng ca), testcase và nguồn được trỏ
  theo mục mới, không bị "Cần sinh lại" oan; rollback trỏ ngược lại. Nguồn của mục đang import dở thì chưa duyệt chuyển được (409).
- Tab Import chỉ xem các mục đã có trong kho và dẫn sang Kho nghiệp vụ để sửa: bằng tay thì kho chỉ đổi qua bản thay đổi.
- `kb/impact` nhận `draft: true` để tính theo bản thay đổi đang soạn của người gọi.
- Endpoint: `GET /docstudio/{bp}/changeset` (của mình), `GET …/changesets`, `POST …/changeset/steps`,
  `POST /docstudio/changesets/{id}/undo | submit | approve | return | discard`. Các endpoint `kb/items` cũ còn
  cho công cụ gọi trực tiếp, màn hình không dùng nữa. Báo cho người duyệt khi có bản mới làm ở 14.4 (chọn người duyệt).

## 5. Duyệt tài liệu và rà soát test case (yêu cầu 5.E, 5.F)

- `draft` → `review` → `approved`, hoặc `returned` (có lý do) → `draft`. **Chỉ duyệt được bản đang chờ duyệt** (khác 35 §12.3).
- Người tạo, sửa hoặc gửi tài liệu (mọi lần, `biz_docs.writers`) không tự duyệt được, kể cả quản trị. Ai có quyền duyệt cũng duyệt
  được, kể cả khi tài liệu gửi cho người khác; người được chọn mất quyền thì báo cho những người còn lại. `biz_settings.self_approve` của dự án mở khoá việc này;
  `remind_days` (mặc định 2) là số ngày làm việc, thứ Hai đến thứ Sáu, trước khi nhắc lại; 0 là không nhắc. Sửa cần `docstudio.config`.
- **Chặn duyệt** (`DocOut.blockers`, `app/docstudio/gate.py`): `stale`, `questions` (còn `<cần bổ sung…>`), `incomplete` (ca thiếu
  bước hoặc kết quả), `uncovered` (quy tắc trong phạm vi chưa có ca), `review` (ca bị yêu cầu sửa hoặc còn nhận xét chưa xử lý).
  Duyệt vẫn được nếu gửi `reason`; lý do lưu ở tài liệu và Audit log.
- Gửi duyệt chọn được `approver_id` (`GET /docstudio/{bp}/approvers`); không chọn thì báo cho mọi người có quyền duyệt được cấp ở dự
  án. Người gửi nhận thông báo khi duyệt hoặc trả lại. Bản thay đổi kho gửi duyệt cũng báo như vậy.
- Tài liệu đã duyệt không sửa tại chỗ: `POST …/clone` mở **bản sửa đổi** (`revision_of`), mỗi lúc một bản. Bản cũ vẫn dùng cho tới khi
  bản sửa đổi được duyệt, khi đó nó có `replaced_by` và không còn được tính, đồng bộ, tạo MR hay làm nguồn. Bản mới nhận `suite_id`, `case_ids` của bản cũ
  lúc duyệt; xoá bản mới thì bản cũ dùng lại và nhận về. Sinh lại BRD / SRS đã duyệt cũng là một bản sửa đổi.
- **Đã đối chiếu với kho** (`POST …/docs/{id}/checked`): người soạn xác nhận tài liệu đúng với kho hiện hành, gỡ `stale`, ghi Audit.
  Quy tắc của ca đã bỏ giữ mã băm cũ (`result.past_refs`), nên hoàn tác không làm mất nhãn.
- **Soạn ca tại chỗ**: `PATCH …/docs/{id}` với cả danh sách ca, tự lưu sau khi ngừng gõ, có `base_hash` nên không ghi đè người khác
  (`lib/docstudioSave.ts`). Ca chưa đủ để lưu không giữ các ca khác lại. Tối đa 160 ca, 40 bước, 20 quy tắc; quá thì từ chối, không cắt.
  Hoàn tác / làm lại giữ ở trình duyệt khi còn mở. Audit ghi một dòng cho mỗi lượt sửa (10 phút). Số ca không dùng lại (`last_id`).
- Ca gắn với quy tắc; chỉ gắn chức năng / module khi nơi đó chưa có quy tắc. Liên kết cũ do AI tạo vẫn giữ.
- `result.origin` giữ mã băm từng ca lúc AI viết, để biết ca nào đã sửa tay.
- **Rà soát theo ca** (`case_review`, `POST …/docs/{id}/cases/{case}/review`): Đạt / Cần sửa / Nên bỏ cần `docstudio.doc_approve`; nhận xét
  trên ca hoặc bước cần quyền góp ý. Đánh giá gửi kèm `digest` của ca đã đọc.
  Ca được sửa sau khi đánh giá thì hiện "cần xem lại". Không đổi `content_hash`.

### 5.1 AI đề xuất và câu hỏi mở (yêu cầu E6, E8, E9)

- `POST …/docs/{id}/assist` `{kind, rules, cases}` chạy nền trên bản nháp của bộ test case, mỗi bộ một lượt một lúc; cần
  `docstudio.draft` và `docstudio.generate_tests`, tính vào hạn mức và ngân sách LLM. `kind`: `missing` (quy tắc chưa có ca, hoặc quy
  tắc được chọn), `review` (trùng, mơ hồ), `rewrite` (viết lại bước), `regen` (chỉ ca dựa trên quy tắc đã đổi).
- **AI không sửa bộ ca.** Kết quả là đề xuất (`biz_case_runs.proposals`: thêm, sửa, bỏ, cần xem lại), màn hình so trước / sau;
  `POST …/assist/{run}/decide` áp dụng mọi mục được chấp nhận trong một lần, hoặc không áp dụng gì nếu một ca trong đó đã đổi sau khi
  AI đọc.
- `regen` không gửi ca đã sửa tay (khác `result.origin`) cho AI: ca được giữ và thành mục "cần xem lại". Quyết định hết các mục thì
  bộ hết "cần sinh lại". Bộ không rõ bản AI viết thì mọi ca được coi là sửa tay.
- **Câu hỏi mở** (`biz_questions`): mỗi `<cần bổ sung: …>` trong tài liệu, giao được cho người của dự án (có thông báo), tạo được task ở
  CodePulse hoặc Jira tuỳ nơi dự án quản lý task. Trả lời thì điền thẳng vào chỗ đó. Người được hỏi trả lời được dù không có quyền
  soạn, và việc trả lời không tính là người soạn (vẫn duyệt được tài liệu).

## 6. Import có kiểm soát chất lượng (yêu cầu 5.B)

- **Luôn có bước xem trước**: đọc xong, import ở `ready` (có AI hay không) và chưa ai phải duyệt. Người import sửa rồi *Gửi duyệt*
  (`review`, báo cho người duyệt). Thay cho 35 §10.3, nơi import tự chuyển sang chờ duyệt.
- **Không dùng AI: tách theo cấu trúc** (`app/docstudio/outline.py`): tiêu đề, dòng bảng có mã ở cột đầu, dòng mở đầu bằng mã
  (R, BR, AC, FR, NFR, QT, UC, US, REQ, RULE, VR, YC + số). Chữ còn lại dưới một tiêu đề là một mục mang tên tiêu đề đó, nên không
  có đoạn nào bị bỏ âm thầm. Nguồn gắn vào module: tiêu đề gần nhất có tên riêng thành chức năng. Mục lục, lịch sử, phê duyệt được
  đề xuất nhưng không chọn sẵn. Thay "mỗi nguồn một mục" của 35 §12.1; chữ và ảnh vẫn nguyên văn (35 §12.12).
- `original.lines` là các dòng của nguồn mà mục đứng trên đó; `digest` tính trên riêng phần đó, nên sửa chỗ khác trong file không làm
  mục này thành *đã đổi*. Dòng bảng không có `original`: nội dung là các ô kèm tên cột.
- **Chặn** (`preview.held`, chỉ với import không dùng AI): `whole` là cả nguồn thành một mục, `long` là dài hơn 1.500 ký tự. Còn mục như vậy
  đang chọn thì gửi duyệt và duyệt đều 422, kể cả import cũ đang chờ. Gỡ bằng cách tách tay, bỏ chọn, chạy lại với AI; mục `whole` ngắn thì đặt lại tên
  cũng được, vì khi đó một người đã nói đó là một quy tắc. Ảnh tải lên riêng không bị chặn.
- **Sửa ở bước xem trước** (`docstudio_preview.py`; người import khi `ready`, người duyệt khi `review`):
  `PATCH /docstudio/imports/{id}/items/{n}` tên, mã, nội dung, nơi đặt; `POST …/items/move` nhiều mục;
  `POST …/items/{n}/cut` `{lines}` tách tại các dòng của nguồn. Nơi mới (module, chức năng) được đề xuất kèm mục. Mục có ảnh không gõ lại
  chữ được: tách trước. Mục chỉ có một dòng (ô bảng, đoạn dài) tách theo cột và câu (`units`). Sửa không bao giờ tự gỡ nhãn mâu thuẫn.
  Chỗ đã sửa được nhớ (`source.as`, `source.was`: mã và hash nguồn đưa ra ban đầu), nên bản sau của nguồn vẫn nhận ra mục và giữ chữ
  đã sửa khi nguồn không đổi ở đó. Mã dùng lại trong cùng tài liệu: mục sau để trống mã, có cảnh báo.
- **Sai nơi gắn** (B3): không gọi AI; so tên module / chức năng với tiêu đề và số lần nhắc trong nội dung. Không thấy nhắc tới thì cảnh báo và gợi ý nơi
  khác trong cây hoặc module mới. Chỉ cảnh báo, không chặn.
- **Vị trí nguồn** (B4): `source.version`, `source.line` đi theo mục vào kho; màn hình có *Đối chiếu nguồn*. Word không lưu số trang nên vị trí
  là tiêu đề và dòng.
- Một lần import giữ tối đa 300 mục: nguồn không vừa thì chờ lần sau, không vào một nửa (trừ nguồn đầu tiên).
- **Bản mới của một nguồn** (B5): mục kho lấy từ chính nguồn đó (theo `source.version`; dữ liệu cũ theo tên, khi chỉ một nguồn mang
  tên đó) và nguồn đã được đọc trọn, mà bản mới không còn thì có nhãn `gone`, mặc định giữ lại; chọn thì
  khi duyệt sẽ gỡ khỏi kho trong cùng phiên bản. Gỡ từ 10 mục trở lên cần ghi chú. Tài liệu và ca bị ảnh hưởng lấy từ `kb/impact`.
- **Lịch sử** (B6): `GET …/imports?gone=true` là các lần đã huỷ, `limit` tới 500; lọc theo trạng thái và người gửi.

## 7. Tổng quan và truy vết (yêu cầu 5.A, 5.G)

- **Một nguồn số**: `trace.matrix` tính các hàng, `trace.totals` đếm từ chính các hàng đó, nên Tổng quan và Truy vết không lệch nhau.
  Bấm một số ở Tổng quan mở đúng danh sách đã đếm (`docs?ids=` hoặc bộ lọc `SHOWS`, cùng tên ở máy chủ và màn hình).
- **Cộng dồn**: mỗi hàng tính cả những gì gắn với mục con; một ca gắn nhiều quy tắc chỉ đếm một lần ở chức năng và module.
- Quy tắc **có test case** khi một ca của bộ trong DocStudio, hoặc một ca đang dùng ở menu Testcase viết từ quy tắc đó, kiểm nó. AC là
  quy tắc có mã bắt đầu bằng `AC`. Phần "Chung" của module và của dự án không tính là một chức năng.
- Tài liệu dựa vào một mục đã bị xoá: đánh dấu *cần sinh lại* ở nơi mục đó từng nằm.
- Kết quả gần nhất và bug lấy bằng `links.evidence`, hàm mà ma trận của Testcase dùng (G5). Bug không rõ trạng thái thì tính là đang mở.
  Người không có `tests.view` không thấy hai cột này, và độ phủ của họ chỉ tính các bộ trong DocStudio.
- `GET /docstudio/my-work`: việc chờ mình ở mọi dự án: tài liệu chờ duyệt (trừ bản giao cho người khác và bản mình đã viết), import,
  bản thay đổi kho, thứ bị trả lại (kể cả import), người được chọn mất quyền thì tài liệu chờ những người duyệt còn lại, câu hỏi còn trong tài liệu.
- `GET /docstudio/{bp}/overview?module=&person=`: `person` chỉ lọc số của tài liệu và hoạt động; độ phủ không phụ thuộc ai viết.
- `GET …/trace`, `…/trace/item?key=` (các ca của một hàng), `…/trace/export?format=xlsx|csv` cùng bộ lọc với màn hình.
- Tổng quan là tab mặc định; liên kết có `tab`, `doc`, `import`, `item` vẫn mở như trước.

## 8. Nối với menu Testcase (yêu cầu 5.H)

- **H1**: bộ đã duyệt đưa sang Testcase và *Đồng bộ lại* như 35 §5, §12.7: loại, ưu tiên, bước, kết quả, nhãn `rx:<mã>`. Đồng bộ lại cũng
  làm mới nguồn của ca (`sources.repoint`), nên quy tắc đã được đưa vào bộ không còn báo "Cần rà soát". Ca sửa tay được giữ nguyên thì
  nguồn cũng giữ nguyên.
- **H2**: chi tiết ca ở Testcase có *Tài liệu nguồn*, bấm mở đúng quy tắc trong kho (`/docstudio?project=&item=`).
- **H3**: tab *Cần test lại* có danh sách *Nguồn đã thay đổi* (`RegressionOut.sources`): mọi ca đang dùng có quy tắc hoặc tài liệu nguồn đã đổi
  hay không còn, tạo được test run từ đó. Ca rời danh sách khi bấm *Đã rà soát* hoặc khi bộ được sinh lại, duyệt và đồng bộ. Tên nguồn chỉ hiện với người
  xem được DocStudio.
- **H4**: biên bản nghiệm thu đếm theo lần chạy gần nhất của các ca bộ đã đưa sang (35 §12.8).

### 8.1 Đề xuất dài hạn cho hai trình soạn (H5) `[DECISION]`

| | A. Giữ hai trình soạn, một chiều (hiện tại) | B. Một trình soạn chung, dữ liệu ở Testcase |
|---|---|---|
| Cách chạy | Soạn và duyệt ở DocStudio, đưa sang Testcase để chạy | DocStudio mở thẳng ca của Testcase; "bộ" là một lần duyệt trên các ca đó |
| Ưu | Đã chạy; bản nháp không lẫn vào bộ đang dùng; duyệt cả bộ rõ ràng | Hết đồng bộ và hết ca lệch; một nơi sửa; dùng được tham số, bước chung, BDD, trường tuỳ chỉnh ở cả hai |
| Nhược | Ca sửa ở Testcase không quay về DocStudio; phải bấm *Đồng bộ lại* | Phải chuyển dữ liệu các bộ cũ; làm lại nhận xét, rà theo ca, đề xuất AI và bản sửa đổi trên bảng Testcase; rủi ro cao |

**Đề xuất**: giữ A. Nếu nhóm hay sửa ca ở Testcase thì làm thêm một bước nhỏ, *Lấy thay đổi từ Testcase* (ca sửa tay thành đề xuất trong bản sửa đổi của bộ),
trước khi nghĩ tới B. Chưa làm gì ở phần này cho tới khi người dùng chọn.

## 9. Thùng rác, thứ tự và mức ưu tiên (yêu cầu phần 4, 5.C)

- **Thùng rác** (`GET /docstudio/{bp}/trash`): những gì đã xoá trong 30 ngày. Không có gì bị xoá hẳn: mục kho nằm trong các phiên bản cũ, tài
  liệu và nguồn chỉ bị ẩn. Quá 30 ngày thì không hiện nữa, dữ liệu vẫn còn cho lịch sử và Audit log, nên không có nút "xoá vĩnh viễn".
- Mục kho khôi phục qua bản thay đổi (`op: restore`, `version`, `keys`): kèm mục con và mục cha đã mất, phải gửi duyệt như mọi thay đổi khác.
  Mục chỉ chuyển nơi (`biz_changesets.moved`) không tính là đã xoá.
- `POST …/trash/restore` `{docs, sources}`: tất cả hoặc không gì. Tài liệu về **Nháp** dù trước đó đã duyệt; ca ở menu Testcase chỉ trả lại
  khi chưa tài liệu đã duyệt nào khác nhận. Đang có bản sửa đổi khác mở thì phải duyệt hoặc xoá bản đó trước. Cần đúng quyền xoá của loại đó. Nguồn mà nơi gắn đã mất thì về *Chưa phân loại*.
- **Mức ưu tiên** của quy tắc (`op: priority`, nhiều mục một lần) và **thứ tự** (`op: order`: danh sách đầy đủ các mục cùng cấp, bấm lên / xuống
  hoặc kéo thả) là lời của nhóm, không phải của nguồn: không nằm trong mã băm nên không làm tài liệu "Cần sinh lại", và import sau giữ nguyên. Thứ tự lưu ở mục cha
  (`order`), nên sắp cả nhóm chỉ là một thay đổi; thứ tự module lưu ở `pos`. Mức ưu tiên có trong phần quy tắc gửi AI.
- Lọc thêm: tiêu chí (AC), *Chưa có test case* (cùng số với Truy vết), *Mới đổi ở phiên bản này*.

## 10. Sinh tài liệu, mẫu và cấu hình (yêu cầu 5.D, 5.I, 5.J)

- **D1, D2**: BRD, SRS, Test case, Biên bản chọn cùng nhau được; Script automation chọn riêng và bị mờ, kèm lý do và link, khi chưa có repo dùng được
  hoặc chưa có bộ test case đã duyệt. Nút tạo chỉ bật khi đủ định dạng và phạm vi, nhãn nút ghi đúng số tài liệu.
- **D3**: lựa chọn được giữ theo dự án khi đổi tab (trong bộ nhớ trang, tải lại trang thì mất).
- **D4**: `POST …/docs` nhận `case_options` `{techniques, types, per_rule 1-10, language vi|en}` cho bộ do AI viết, lưu ở `biz_docs.options` và dùng lại khi
  *Sinh lại*. Quy tắc có ít test case hơn số tối thiểu được nêu ở cảnh báo của bộ, không tự viết thêm.
- **D5**: trước khi tạo hiện số quy tắc, AC sẽ phủ; quy tắc dưới 15 ký tự nội dung và không có bản gốc là *chưa đủ nội dung*; báo khi một bộ vượt 80 test case.
- **D6**: danh sách tài liệu (`limit` tối đa 500) tìm theo tên hoặc số, lọc loại, chức năng, người tạo, *Cần sinh lại*. Chọn nhiều: gửi duyệt và xoá gọi lần
  lượt API của từng tài liệu nên giữ nguyên mọi kiểm tra; tải về là `GET /docstudio/{bp}/docs/export?ids=` (zip, tối đa 30; văn bản là docx, test case là xlsx).
- **I1**: `biz_templates.kind` thêm `testcases` và `acceptance`. Mẫu test case là JSON `{prefix, categories, priorities, columns, guide}`: tiền tố mã và cột chỉ áp dụng
  cho file tải về (mã ở màn hình và Testcase vẫn là `TC-n`, vì đồng bộ dựa vào mã đó); loại, ưu tiên và quy ước viết đi vào prompt. Mẫu Text / Steps chỉ
  đổi tiền tố. Mẫu biên bản là Markdown có chỗ điền `{{pham_vi}}`, `{{ket_qua_kiem_thu}}` (bắt buộc), `{{tieu_de}}`, `{{du_an}}`, `{{ngay}}`, `{{thong_tin_chung}}`.
- **I2**: `POST /docstudio/targets/check` thử kết nối repo, nhánh và command; chỉ đọc, không ghi gì. Placeholder thư mục đổi theo framework.
- **J**: tài liệu đang mở nằm trong URL (`tab=docs&doc=`), nút Back đóng nó; kho trống thì mọi tab có nút *Tới tab Import*; bảng dài có tiêu đề dính; giao diện dùng
  một từ *test case*.

## 11. Tài liệu có sẵn trong kho tài liệu (phản ánh #12, #13 – người dùng 2026-12-25)

**Nguyên nhân #13**: import chỉ tạo *mục nghiệp vụ* (`biz_versions`), không tạo *tài liệu* (`biz_docs`), còn tab *Kho nghiệp vụ* chỉ vẽ tài liệu.
BRD import rồi duyệt nên không bao giờ hiện trên cây.

- **Hai loại duyệt, hai tên gọi**: *duyệt vào kho nghiệp vụ* (mục tách từ nguồn) và *duyệt tài liệu* (BRD, SRS, test case, biên bản).
- **Thêm vào kho tài liệu**: `POST /docstudio/sources/{id}/document` `{kind, title?, scope?, keep_only?, submit}` tạo `biz_docs` với `imported = true`,
  `source_version_id` trỏ tới bản của nguồn, `body` là phần chữ. Đi chung luồng Nháp → Chờ duyệt → Đã duyệt (§5), không có lý do chặn. Có ở form
  *Thêm nguồn* (chọn *Loại tài liệu*), ở khung nguồn và ở cây kho.
- **Giữ nguyên bản gốc** (tiếp 35 §12.12): xem đúng chữ, bảng, ảnh của file Word; PDF có *Xem đúng như bản gốc* (mở trong trình đọc của trình duyệt); tải về là đúng file
  đã tải lên. Không sửa, mở bản sửa đổi hay sinh lại ở đây: thay bản mới của file ở nguồn, thêm lại, duyệt xong thì thay bản cũ.
- **Bản trích xuất** cho AI là phần chữ, ảnh được nêu bằng tên tại đúng chỗ; file gốc không bao giờ bị ghi đè.
- **Chỉ lưu trữ** (`biz_sources.keep_only`): nguồn không bị đưa đi tách mục.
- **Vị trí** là khoá của module / chức năng trong cây nguồn, kể cả khi kho nghiệp vụ chưa có mục đó; đổi tên trong cây thì tài liệu theo. Không gán thì nằm ở
  *Chưa phân loại* và không tính là phủ chức năng nào (khác tài liệu sinh từ toàn bộ kho). `PATCH /docstudio/docs/{id}/place` gán lại, kể cả khi đã duyệt.
- **Độ phủ** (thanh ở kho, *Chưa có BRD* ở Truy vết) tính cả tài liệu tải lên; nhãn *Cần sinh lại* không áp dụng cho chúng.
- **BRD đã duyệt trước đây**: `GET /docstudio/{bp}/library/sources` là các file đã duyệt vào kho nghiệp vụ mà chưa là tài liệu. Chúng hiện ngay trên cây, đúng chức năng,
  kèm nút *Thêm vào kho tài liệu*. Không tự chuyển thành "đã duyệt", vì chưa ai duyệt chúng như một tài liệu.
  Danh sách xét việc **đã từng được duyệt vào kho** (`biz_source_versions.approved_version`, migration `a4c6e8f0b2d3`), không xét trạng thái của bản mới nhất:
  file được tải lại (bản mới còn chờ) hoặc nguồn bị chuyển chỗ / chia nhỏ vẫn hiện, ở nơi nguồn đang nằm. Nguồn như vậy chỉ hiện khi kho hiện hành
  còn ít nhất một mục đọc từ nó (theo bản của nguồn hoặc theo tên nguồn), nên gỡ mục theo import, theo nguồn hay rollback đều làm nó rời danh sách. Nguồn đã bị chuyển chỗ trước migration này không khôi phục được dấu đó: đưa vào kho lại thì hiện.
- **File tải lên trước khi có lưu bản gốc** không khôi phục được hình: `GET …/library/text-only` liệt kê ở tab Import để tải lại.
- Người tải file lên không tự duyệt được tài liệu đó. Câu hỏi "cần bổ sung" trong file tải lên không trả lời ở đây (file không đổi).
- Sinh tài liệu từ một tài liệu tải lên mà không chọn phạm vi: chỉ lấy các chức năng có trong kho; không có thì phải chọn. Zip tối đa 60 MB file gốc.
- Định dạng: docx, doc, pdf, xlsx, md, txt đều giữ file gốc; riêng docx hiện được ảnh ngay trên màn hình.

## 12. Tài liệu import được duyệt cùng lần import (phản ánh #12, #13, #11 – đợt 2, review 2026-12-28)

Bổ sung cho §11; chỗ nào khác §11 thì mục này thay.

- **Một logic tạo tài liệu** (`app/docstudio/shelf.py`): nút *Thêm vào kho tài liệu* và việc duyệt lần import cùng gọi `shelf.draft`; việc duyệt
  cùng gọi `_approved` của `approve_doc`. Không có đường thứ hai.
- **Loại tài liệu** vẫn chọn ở form *Thêm nguồn* (ô *Loại tài liệu*, mặc định *Chỉ là nguồn nghiệp vụ*), ở khung nguồn, ở cây kho, và nay ở màn chi tiết
  lần import (khối *Tài liệu thành phẩm*, người duyệt thấy và thêm được trước khi duyệt). Không đoán bằng AI; tên file chỉ là gợi ý hiện ra để sửa.
- **Duyệt lần import** (`POST /docstudio/imports/{id}/approve`, khi lần import thành *Đã vào kho*): với mỗi nguồn loại Tài liệu của lần import,
  - tài liệu của đúng bản đó đang **Chờ duyệt** được duyệt luôn, `approved_by` là người duyệt lần import, `base_version` là phiên bản kho vừa tạo;
  - nguồn đã là tài liệu đã duyệt mà lần import mang **bản mới** của file: tạo bản sửa đổi cùng loại, tên, vị trí, duyệt xong thì thay bản cũ;
  - chỉ khi người duyệt lần import có `docstudio.doc_approve` **và** không phải người tải file / gửi tài liệu (trừ khi dự án bật *tự duyệt*). Không đủ
    điều kiện thì tài liệu tiếp tục chờ người duyệt tài liệu như §5 (bản sửa đổi mới tạo thì báo cho họ). Bản **Nháp** không được duyệt theo.
  - Lần import ở Xem trước, Chờ duyệt, Lỗi, Đã huỷ, hoặc mới duyệt một phần gói: không tài liệu nào đổi trạng thái.
  - Chỉ áp dụng cho file có **ít nhất một mục được đưa vào kho** ở lần import đó; file mà người duyệt bỏ hết mục thì tài liệu của nó vẫn chờ.
  - Mỗi nguồn mỗi loại chỉ một tài liệu đang mở: nếu đã có bản nháp / chờ duyệt / bị trả lại cùng loại (của file này hay file trước) thì không tạo
    bản sửa đổi mới; bản đó do người duyệt tài liệu xử lý trước. Bản sửa đổi tự tạo ghi audit `docstudio.doc.follow`, không có người gửi.
  - `ImportOut.documents`: các nguồn loại Tài liệu của lần import và tài liệu của từng nguồn.
- **Thay bản mới** trên nguồn đã là tài liệu: kho tiếp tục giữ bản đã duyệt (`upload.newer` báo có bản mới) cho tới khi bản mới được duyệt.
- **Độ phủ**: tài liệu tải lên chỉ phủ đúng nơi nó được gắn. Gắn ở **module** thì được đếm là tài liệu và theo loại, **không** tính là phủ từng chức năng
  con (cây kho ghi "n tài liệu cấp module"); máy chủ (`trace.matrix`) và giao diện (`covers`) cùng một quy tắc. Tài liệu sinh từ kho không đổi.
  **Biên bản nghiệm thu** (`acceptance.rests_on`) cũng vậy: biên bản cho một chức năng không lấy tài liệu tải lên gắn ở module làm cơ sở;
  biên bản cho module lấy cả tài liệu gắn ở module và ở các chức năng của nó.
- **Thêm tất cả vào kho tài liệu**: ở cây kho, một hộp liệt kê từng file đã duyệt vào kho nghiệp vụ kèm loại sẽ gán (sửa được, *Không thêm* để bỏ qua),
  rồi gửi duyệt từng file qua đúng API của nút đơn. Không tự backfill; kho nghiệp vụ không có phiên bản mới.
- **File gốc** (#12): `meta.sha256` là SHA-256 của file đã tải lên, hiện cạnh nút *Tải file gốc*. Một tài liệu tối đa 10 MB: quá thì 413 nêu tên file,
  dung lượng và giới hạn (trước đây 10–20 MB bị báo "không đọc được"); giao diện chặn trước khi gửi. Bản xem trên màn hình luôn ghi rõ nó là bản trích /
  dựng lại khi không phải nguyên văn (pdf, doc, xlsx, docx), và ghi rõ khi nguồn chỉ còn phần chữ hoặc là một phần cắt ra.
- **Chưa phân loại**: ô tích ở form *Thêm nguồn* là để AI đề xuất nơi gắn; không tích thì chọn *Chưa phân loại* ở ô trên, không có lời gọi AI nào.
- **Sinh tài liệu**: thêm thẻ lọc *Trả lại* (thẻ *Nháp* vẫn gồm cả bản bị trả lại).
- **Phản ánh (#11)**: dòng link sai được báo theo **số dòng**, mọi dòng sai cùng lúc; `<links>` được nêu là dữ liệu trong prompt phân tích.

Chưa làm, chờ quyết định: mô hình "mỗi file không dùng AI là một quy tắc" (đợt 2 mục 2.4); người tải file tự duyệt lần import của mình thì tài liệu vẫn
chờ người khác (theo §5), trừ khi dự án bật tự duyệt.
