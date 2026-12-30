# 37 – Chuẩn chấm mức độ, finding lặp lại, ngữ cảnh rủi ro và ADR

> Nguồn: "Đề xuất nâng cấp AI review — rút ra từ màn Duyệt khiếu nại" (25/12/2026, 22 khiếu nại đang
> chờ, người viết đọc phân tích AI của 9 khiếu nại, không đọc mã nguồn). Người dùng 2026-12-25:
> "nâng cấp đi". Tiếp nối spec 36: phần nền (quy tắc mức độ theo đường dẫn, sổ rủi ro, mở mã nguồn
> khi phân tích khiếu nại) đã có; spec này làm phần còn thiếu của 5 hướng trong đề xuất.

## 1. Đề xuất so với mã nguồn

| Đề xuất nói | Thực tế |
|---|---|
| Chuẩn chấm mức là "cấu hình của admin", tài liệu chưa hướng dẫn chỉnh prompt | Rubric nằm trong code (`app/review/rubric.py`, có phiên bản). Phần admin / lead chỉnh được: quy tắc review của dự án, quy tắc mức độ theo đường dẫn (36 §4), sổ rủi ro, và từ spec này: tham số hệ thống, repo tài liệu. |
| AI chấm quá nặng | Rubric v4 chỉ hỏi "tác động ở production nếu lỗi có thật", không hỏi môi trường, thời gian khai thác, phạm vi, điều kiện. Bước phân tích khiếu nại lại tự cân các yếu tố đó → hai bước chấm theo hai chuẩn. |
| Một lỗi bị báo nhiều lần | Trong một review và giữa các review của **cùng** MR / commit đã gộp (fingerprint, 36 §4 11.9, `carry_decision`). Giữa các MR / commit khác nhau thì chưa: mỗi review báo lại từ đầu. Lỗi có từ trước nằm ngoài dòng `+` đã là ghi chú `info`; nằm trên dòng `+` (dòng vừa bị sửa) thì vẫn tính cho commit hiện tại. |
| AI chưa biết rủi ro đã chấp nhận | Sổ rủi ro (36 §4 11.8) được code áp **sau** khi model trả lời, model không nhìn thấy: vẫn báo từng route, và khớp theo từ khoá nên trượt khi model diễn đạt khác. Mục sổ không có chỗ ghi mã ADR / ticket. |
| AI không đọc được ADR ở repo docs | Bước phân tích chỉ mở repo khác khi lý do khiếu nại **nhắc tên** repo đó, và repo đó phải bật review sâu. |
| Các kết luận không thống nhất (TTL 3600s và 15 phút) | Mỗi phân tích tự đọc code rồi tự suy ra tham số; không có nơi khai tham số của hệ thống, và phân tích sau không thấy phân tích trước của cùng lỗi. |
| "Xử lý lô 22 khiếu nại" | Việc của lead trên màn Duyệt khiếu nại; hệ thống không tự quyết. Sau spec này nên bấm *Phân tích lại toàn bộ* để các phân tích dùng chung chuẩn. |

## 2. Hướng 1 – Chuẩn chấm mức độ (task 13.1)

**Rubric v5** (`RUBRIC_VERSION = "v5"`; trọng số và cách tính điểm như v4). Mức độ = tác động **ở nơi
và trong điều kiện lỗi thật sự xảy ra**. Với mỗi finding critical / high, model khai `exposure`:

| Trường | Giá trị |
|---|---|
| `environment` | `production` \| `staging` \| `dev` \| `unknown` |
| `window` | `unbounded` (khai thác được mãi) \| `bounded` (tự hết: token hết hạn, TTL) \| `unknown` |
| `scope` | `cross_tenant` \| `tenant` \| `user` \| `unknown` |
| `precondition` | `none` \| `authenticated` \| `privileged` \| `stolen_credential` \| `internal_access` \| `unknown` |
| `why` | một câu: file / cấu hình nào cho thấy điều đó |

- Chỉ khai giá trị khác `unknown` khi code hoặc cấu hình **cho thấy** (và nêu ở `why`); không rõ thì
  `unknown`. Không chắc lỗi có thật thì vẫn hạ `confidence`, không hạ mức (như v3).
- **Code ép** (`app/review/exposure.py`), sau quy tắc theo đường dẫn (36 §4 11.7), trước sổ rủi ro
  và bước kiểm chứng; chỉ hạ, không nâng; `unknown` không hạ gì; quy tắc đầu tiên khớp thì áp:

  | Quy tắc | Điều kiện | Mức tối đa |
  |---|---|---|
  | `dev-only` | `environment = dev` | medium |
  | `bounded-and-narrow` | `window = bounded`, `scope` là `tenant` / `user`, và cần điều kiện (`precondition` khác `none`, `unknown`) | medium |
  | `not-production` | `environment = staging` | high |
  | `bounded-window` | `window = bounded` | high |
  | `narrow-reach` | `scope` là `tenant` / `user` và cần điều kiện | high |

  Tức critical chỉ còn cho lỗi khai thác được ở production, không giới hạn thời gian, và hoặc vượt
  tenant hoặc không cần điều kiện gì (quy tắc mẫu của đề xuất).
- Không bao giờ hạ: finding về secret nằm trong code (như 36 §4).
- **Sửa lỗi nhận diện "secret trong code"** (`due.secret_in_code`): trước đây mọi finding bảo mật
  có chữ `token` / `password` / `secret` đều bị coi là secret trong code, nên finding "thiếu kiểm
  tra thu hồi token" không được quy tắc nào hạ, không mục sổ rủi ro nào che, và mang cờ "Cần thu
  hồi secret" trên Critical Board. Nay phải có từ chỉ bí mật **đi cùng** dấu hiệu giá trị nằm
  trong code (hard-code, ghi cứng, mặc định, đã commit, plaintext, `***REDACTED***`…), hoặc model
  tự khai `exposure.secret_in_code = true`. Áp cho cả cờ trên Critical Board của finding cũ.
- Quy tắc áp được ghi vào mô tả finding ("Mức độ theo phạm vi ảnh hưởng «id»: … — hạ từ X xuống
  Y") và căn cứ review (`basis.exposure_enforced`). `exposure` lưu ở `review_findings.exposure`
  (JSONB) để trang review và bước phân tích khiếu nại đọc lại.
- Tắt phần code ép: `EXPOSURE_RULES=false` (model vẫn khai, mức giữ như model chấm).
- **Một chuẩn cho cả hai bước**: bước phân tích khiếu nại (`dispute_check`) nhận cùng bảng yếu tố
  và cùng bậc thang khi đề xuất `suggested_severity`, và được đưa `exposure` mà review đã khai.
- Chỉ áp cho review mới. Review cũ (v4) không so sánh như cùng rubric và không chạy lại tại chỗ
  được (*Review lại* trả 409 như trước); muốn chấm lại theo v5 thì dùng **Yêu cầu review** cho
  thay đổi đó. Khi review v5 của cùng thay đổi, cùng sha xong, review rubric cũ chuyển
  `superseded` (trước đây cả hai cùng `done` và thay đổi bị tính hai lần).

## 3. Hướng 2 – Lỗi lặp lại, lỗi có từ trước (task 13.2, 13.3)

- 13.2 **Có từ trước** (`origin`). Mỗi finding khai `origin`: `introduced` (thay đổi này đưa vào),
  `worsened` (có từ trước, thay đổi này làm nặng thêm), `pre_existing` (có từ trước, thay đổi này
  chỉ chạm vào dòng đó). `pre_existing` được lưu ở mức `info` với tiền tố "[có từ trước]" và ghi
  mức review báo: báo cho tác giả, **không tính điểm** cho thay đổi này (như finding ngoài phần
  thay đổi, spec 18). Chỉ nhận lời khai `pre_existing` khi thay đổi **thay thế** dòng ở chỗ
  đó (hunk chứa finding có dòng bị xoá): dòng thêm thuần tuý và file mới là của chính thay đổi
  này. Không nhận với finding về secret trong code. Đếm ở `deep.dropped.pre_existing_as_info` /
  `pre_existing_refused`.
- 13.3 **Trùng finding đang mở ở review khác** (`review_findings.duplicate_of`). Sau khi model trả
  lời, finding đang mở (trên `info`) được so với finding **chưa xử lý** (`open` / `disputed`, trên
  `info`) của các review hiện hành (`done`) cùng repo nhưng **khác** MR / commit (không tính MR đã
  đóng mà không merge): cùng fingerprint, hoặc cùng file + loại + tiêu đề **và** vùng dòng gần nhau
  (lệch tối đa 10 dòng; tiêu đề chung chung không đủ). Finding **nặng hơn** finding đang mở thì
  không gộp. Khớp → lưu ở mức `info`, ghi "Trùng finding #N đang mở (review
  #R): không tính lại cho thay đổi này", `duplicate_of = N`, căn cứ review `basis.duplicates`.
  Finding gốc vẫn là finding phải sửa (hạn, Critical Board, người phụ trách không đổi). Chạy trước
  bước kiểm chứng (không tốn tiền kiểm bản trùng). Finding về secret không gộp kiểu này.
  **Khi finding gốc không còn được theo dõi** (job đêm, cùng lượt quét 36 §4 11.10): review của
  thay đổi gốc đã được thay (head mới, lần mới) mà review mới vẫn báo lỗi đó → ghi chú trỏ sang
  dòng mới; review mới không còn báo, hoặc MR gốc đã đóng mà không merge → ghi chú trở lại là
  finding ở mức review đã báo, review đó được tính điểm lại. Finding gốc đã có người quyết (đã
  sửa, sai, chấp nhận rủi ro) thì ghi chú giữ nguyên.
  Còn lại: cùng lỗi gốc ở **file khác** (thiếu một lời gọi ở từng route) không phải trùng
  fingerprint: thuộc sổ rủi ro (§4).

## 4. Hướng 3 – Rủi ro đã biết trong ngữ cảnh review (task 13.4)

- Mục sổ rủi ro có thêm `reference` (mã ADR, ticket hoặc link; ≤ 300 ký tự).
- **Mục toàn dự án** (không `paths`): cho lỗ hổng chung của nền tảng. Bắt buộc có `category`,
  `keyword` (≥ 4 ký tự) và `reference`. Mục có `paths` giữ luật cũ.
- **Model nhìn thấy sổ**: các mục đang hiệu lực của repo vào prompt review (khối `RỦI RO ĐÃ CHẤP
  NHẬN`, tối đa 30 mục / 6.000 ký tự, là dữ liệu do lead viết, đã che secret). Model được dặn:
  vấn đề thuộc một mục thì báo **một lần** cho cả thay đổi, ghi `rule_id = "risk:<id>"`, không lặp
  lại theo từng route / file.
- Khớp khi áp sổ: finding ghi `risk:<id>` của một mục **có `paths` và có loại** thì không cần khớp
  từ khoá nữa (đường dẫn, loại, mức tối đa, secret vẫn xét). Mục chỉ có từ khoá (không loại) vẫn
  phải khớp từ khoá: lời dẫn của model (diff có thể xui nó) không được nới mục đó. Mục toàn dự án luôn phải khớp từ khoá.
- Mục toàn dự án phải nêu `max_severity` (mức nặng nhất được che).
- Nhiều finding của một review cùng thành ghi chú theo **một** mục có từ khoá (hoặc được review
  dẫn `risk:<id>`) → giữ một ghi chú, ghi các chỗ
  còn lại vào nó ("Cùng mục sổ rủi ro, còn ở: file:dòng…"): một finding cấp nền tảng. Mục hạ về
  mức vẫn tính điểm (`lower_to` khác `info`) không gộp.
- Bước phân tích khiếu nại và kiểm đóng nhận các mục đang hiệu lực của repo (khối `<so_rui_ro>`):
  khiếu nại nói "rủi ro đã chấp nhận" mà có mục khớp → `close_accepted_risk`, dẫn mục; không có →
  luận điểm đó là `to_verify`.

## 5. Hướng 4 – ADR (task 13.5)

- **Repo tài liệu của dự án** (`business_projects.docs_project_id`): một repo của chính dự án, do
  lead / manager / admin chọn ở trang quản trị dự án (mục Quy tắc review). Bước phân tích khiếu
  nại và kiểm đóng **luôn** mở nó cạnh repo của finding (`_cac_repo_khac/<tên>/`, nhánh mặc định),
  không cần ai nhắc tên; prompt nói rõ ADR / tài liệu nằm ở đó. Điều kiện: cùng kết nối, đang theo
  dõi, không cấm LLM ngoài; **không** cần bật review sâu (chọn làm repo tài liệu là đồng ý cho
  đọc). Không tính vào giới hạn 2 repo được nhắc tên. File nhạy cảm và giá trị cấu hình vẫn bị
  loại / che như mọi bản sao. Khi repo **của finding** tắt review sâu: mã nguồn của nó không
  được chép, bản sao chỉ có repo tài liệu (prompt nói rõ), để vẫn kiểm được ADR người viết dẫn.
- Lượt review chính **không** mở repo tài liệu (thêm một lượt tải cho mỗi review): rủi ro đã chấp
  nhận tới review qua sổ rủi ro (§4) kèm mã ADR. Ghi ở `IDEAS.md`.
- **Khiếu nại phải dẫn được căn cứ**: lý do nói đã có ADR / quyết định chấp nhận rủi ro mà không
  có mã ADR (`ADR-0049`), mã ticket (`ABC-123`), link hoặc đường dẫn file tài liệu → `POST
  /findings/{id}/dispute` và sửa / bổ sung lý do trả 422 kèm hướng dẫn. Khiếu nại đang chờ có từ
  trước: `missing_reference = true` ở `GET /disputes`, trang Duyệt khiếu nại hiện nhãn "Chưa dẫn
  ADR / ticket"; AI được báo điều đó như một dữ kiện.

## 6. Hướng 5 – Các kết luận thống nhất (task 13.6)

- **Hai mốc**: phân tích khiếu nại ghi `ai_detail.anchors`: commit đã review, đầu nhánh mặc định
  lúc phân tích, và các dòng bị gắn cờ ở nhánh mặc định `unchanged` / `changed` / `file_gone`
  (cùng phép so của job quét 36 §4 11.10, không tốn tiền, và cùng điều kiện: thay đổi được review
  phải đã nằm trên nhánh mặc định; MR chưa merge / commit nhánh khác → `not_on_branch`, không so). AI nhận điều đó như dữ kiện; trang
  Duyệt khiếu nại hiện hai mốc, và khi code đã đổi thì nhắc: lỗi có thật lúc review mà đã sửa sau
  là việc của **Đóng finding**, không phải khiếu nại.
- **Tham số hệ thống của dự án** (`business_projects.review_facts`, tối đa 30 dòng `{key, value,
  source}`): một nguồn sự thật cho những con số các phân tích hay phải đoán (TTL token, môi trường
  nào fail-fast…). Lead / manager / admin khai ở trang quản trị dự án. Vào prompt review, phân
  tích khiếu nại và kiểm đóng (khối `THAM SỐ HỆ THỐNG` / `<tham_so>`): dùng giá trị này, không tự
  suy ra giá trị khác; code cho thấy khác thì nói rõ chỗ lệch.
- **Phân tích trước của cùng lỗi**: khi phân tích một khiếu nại, AI nhận tối đa 3 phân tích đã
  xong của khiếu nại khác trên cùng repo, cùng file mà cùng fingerprint, cùng tiêu đề hoặc cùng
  loại với vùng dòng chồng nhau (mức đề xuất, hướng xử lý, lý do về mức). Kết luận khác thì phải nói vì sao.
  `ai_detail.related` ghi các khiếu nại đó; trang Duyệt khiếu nại hiện "Cùng gốc: #N".

## 7. Hướng dẫn trong sản phẩm (task 13.7)

Trợ lý / hướng dẫn nêu: muốn đóng theo diện rủi ro đã chấp nhận thì dùng **Đóng finding** kèm ADR,
không dùng khiếu nại; lỗi đã sửa sau review cũng là Đóng finding; chỗ chỉnh chuẩn chấm của dự án.

## 8. Quyết định

Hướng đi do đề xuất 25/12 nêu và người dùng yêu cầu làm. Agent chọn các ngưỡng dưới đây làm mặc
định, người dùng đổi được:

| # | Câu hỏi | Mặc định đang dùng |
|---|---|---|
| E1 | Bậc thang `exposure` (§2) | Như bảng §2; tắt bằng `EXPOSURE_RULES=false`. |
| E2 | Lỗi có từ trước trên dòng vừa sửa | Ghi chú `info`, không tính điểm, không lên Critical Board. |
| E3 | Finding trùng finding đang mở của người khác | Không tính cho người đến sau; finding gốc giữ nguyên người phụ trách. |
| E4 | Khiếu nại nói có ADR mà không dẫn | Chặn khi gửi / sửa (422); khiếu nại cũ chỉ gắn nhãn. |
| E5 | Lượt review chính có mở repo tài liệu không | Không (chi phí); chỉ bước phân tích khiếu nại và kiểm đóng. |

## 9. Chưa làm

- Chưa đọc phân tích AI của #153 → #137 (nhóm migration / dữ liệu #143–#146, #148): đề xuất nguồn
  cũng nêu vậy. Nếu nhóm đó có mẫu khác thì bổ sung sau.
- Chưa chạy `make eval` với rubric v5 (tốn tiền model): cần người dùng cho chạy.
- Reviewer nêu, giữ nguyên có chủ ý:
  - Migration `a4c6e8f0b2d5` (FK + index `duplicate_of`) đã chạy, không viết lại; index mới
    (`d3f5b7c9e1a8`) tạo `CONCURRENTLY`.
  - `ai_detail.related` theo repo, không theo người: lead của một thành viên thấy mã khiếu nại,
    mức AI đề xuất và quyết định của khiếu nại cùng lỗi trong cùng repo của thành viên khác
    (cùng dự án). Cần vậy để kết luận thống nhất.

## 10. Minh bạch kết quả xét khiếu nại (phản ánh #10, tiếp #5 – người dùng 2026-12-25; task 15.3)

- **Người gửi đọc được nhận xét của AI** về khiếu nại của mình (trước đây chỉ người duyệt): kết luận, lý do, từng luận điểm (đúng / sai / chưa chứng minh được, kèm
  dẫn chứng còn thiếu). Không gồm hướng xử lý đề xuất cho người duyệt, hai mốc commit và khiếu nại của người khác.
- **Lý do ở mọi trạng thái chưa được chấp nhận**: đang chờ thì nói rõ chưa ai xem, AI đang phân tích, hoặc AI đã nhận xét mà người duyệt chưa quyết; bị từ chối thì
  có phản hồi và *Cần bổ sung* (`needed_evidence`, người duyệt nên ghi).
- **Xem xét lần cuối** (`last_review`): lần mới nhất trong các quyết định (kể cả lần từ chối đã được xét lại) và lần phân tích của AI.
- **Độ tin cậy theo mức**: cao (từ 80%), vừa (từ 60%), thấp; là mức chắc chắn của AI về chính kết luận đó, không phải khả năng được chấp nhận. Số thô ở chú thích khi rê chuột.
- **Bổ sung sau từ chối**: `POST /disputes/{id}/evidence` `{add}` cho khiếu nại mới nhất của finding còn mở; khiếu nại về lại hàng chờ, người duyệt được báo kèm nội dung mới,
  AI phân tích lại nếu trước đó đã từng được nhờ (cùng giới hạn 36 §2). Lần từ chối cũ chuyển vào lịch sử (`rejected`, `reopened`), không mất.
- **Giới hạn**: một finding bị từ chối tối đa 3 lần, tính cả khiếu nại gửi mới; sau đó trao đổi trực tiếp với lead.
- AI so sánh với khiếu nại khác thì ghi ở `comparison`, chỉ người duyệt thấy; câu nào trong lý do,
  lý do mức và luận điểm vẫn nhắc tới khiếu nại khác thì bị bỏ khi trả cho người khiếu nại.

**Đưa kết quả tới chỗ người gửi nhìn** (người dùng 2026-12-30; task 15.7):

- **Trang review**: dưới mỗi finding có khối kết quả của khiếu nại gần nhất không bị rút (`GET /disputes?pending=false&review_id=`): quyết định, lý do, *Cần bổ sung*,
  lần xem cuối, độ tin cậy, nút *Bổ sung dẫn chứng*. Thông báo duyệt khiếu nại dẫn tới đây. Hết 3 lượt thì nói rõ và ẩn form khiếu nại.
- **Khiếu nại của tôi**: bộ lọc *Bị từ chối, còn bổ sung được* kèm số lượng.
- **Từ chối hàng loạt** nhận `needed_evidence` chung cho các khiếu nại đã chọn.
- **Chưa có AI phân tích** thì nói rõ là chưa có độ tin cậy.
- Trang thành viên: khiếu nại được *hạ mức* có nhãn riêng (trước đây hiện "Chờ duyệt").

Quyết định của người dùng (2026-12-30): AI **không** tự phân tích khi có khiếu nại mới, chỉ chạy khi người có quyền yêu cầu; dẫn chứng chỉ là chữ và **link**, không
đính kèm file; **không** lưu kết quả AI của các lần phân tích trước.
