# 36 – Review & Finding: khiếu nại, đóng finding, Critical Board, mức độ

> Nguồn: `nang-cap-luong-ai-review-khieu-nai.md` (quan sát giao diện 2026-12-24, người viết không đọc
> được mã nguồn) và bản đối chiếu với mã nguồn của agent cùng ngày. Người dùng 2026-12-24: "fix +
> upgrade đi". Mục **[DECISION]** chờ người dùng chốt; mục khác agent làm theo thứ tự đợt.

## 1. Điều tài liệu nguồn đoán sai (đã đối chiếu code)

| Tài liệu nói | Thực tế |
|---|---|
| "0 quy tắc severity áp dụng" = chưa có quy tắc | Lỗi hiển thị: chip đọc `basis.knowledge.applied_rules`, worker ghi `basis.applied_rules` và chỉ khai theo bất biến / check. Quy tắc mức độ do AI biên dịch từ `.claude`, lead không thêm tay được, hiệu lực chỉ nằm trong prompt. |
| Mã nguồn trống / bị cắt (V2), P1 | Bug: regex che chuỗi ghép hai dấu nháy đơn của hai comment (`don't` … `it's`) và ẩn cả đoạn code ở giữa. Lý do khiếu nại nhận 6000 ký tự nhưng AI chỉ đọc 3000 đầu. |
| Commit chưa hợp nhất chỉ làm đầy hàng chờ (V9) | Kết quả `fixed` trên commit ở nhánh bất kỳ tự đóng finding (người dùng chốt 2026-12-18). Đổi theo D7 (task 11.5a). |
| Không ai quét lại finding đang mở (V14) | Có `_auto_close` sau mỗi review, mặc định tắt, tối đa 15 finding gần đây, khớp theo file. |
| Finding không có người phụ trách (V13) | Cột Người là tác giả review; trống khi tài khoản git chưa nối với người dùng. |
| Review theo từng commit (V20) | MR review theo head; từng commit chỉ khi đẩy thẳng nhánh mặc định hoặc yêu cầu tay. |
| Một finding high bất kỳ kéo điểm về 80 (V18) | Rubric v4: chỉ finding `confirmed` / `skipped` mới chặn trần; độ tin cậy giảm điểm trừ, không ảnh hưởng trần. |

## 2. Đợt 0 – sửa lỗi (task 11.1)

1. `masking.mask_code`: dấu nháy của văn xuôi trong comment (`don't`, `the user's`, `users' tokens`)
   không mở chuỗi. Chỉ đổi khi: đứng sau một từ toàn chữ cái không phải tiền tố chuỗi (`b'..'`,
   `N'..'`, `E'..'`) hay từ khoá đứng trước literal (`return'x'`); không có dấu nháy nào đang mở
   trên dòng hoặc từ dòng trên; và là đuôi rút gọn theo sau bởi khoảng trắng / dấu câu, hoặc là dấu
   nháy cuối của dòng. Trường hợp khác giữ như cũ: che thừa được ưu tiên hơn lộ giá trị.
   Còn lại (có từ trước, chưa sửa): dấu nháy lẻ không theo sau một từ (`'90s`) vẫn ghép chéo dòng.
2. Phân tích khiếu nại đọc đủ 6000 ký tự lý do (`MAX_REASON_CHARS`).
3. Kiểm đóng: file hiện tại giữ đúng số dòng của file (`keep_lines`), bỏ trần 400 dòng, cắt tròn
   dòng ở 20.000 ký tự và ghi vào FILES NOT SHOWN khi cắt. Còn lại: file dài hơn 20.000 ký tự chỉ
   gửi phần đầu, tới 11.2 (mở mã nguồn) mới hết.
4. Khiếu nại được sửa / bổ sung sau khi lead đã xin phân tích: tự chạy phân tích lại cho đúng lead
   đó, đánh dấu ngay trong giao dịch đang khoá của lần sửa (audit `dispute.ai_check`, `auto=edited`).
   Không tự chạy khi: chưa ai xin; một lượt đang chạy (đã tốn tiền: để nó xong, hiện cờ `ai_stale`);
   khiếu nại đã có 5 lượt trả tiền (`AUTO_RERUNS`); repo cấm LLM ngoài; hết ngân sách tháng.
5. Thẻ Căn cứ review: chip "N quy tắc mức độ nạp" (`basis.knowledge.severity_rules`) và
   "x/y bất biến, check có áp dụng" (`basis.applied_rules`).

## 3. Đợt 1 – AI đủ ngữ cảnh, lead có hành động khớp (task 11.2–11.6)

- 11.2 Bước phân tích khiếu nại và kiểm đóng mở được mã nguồn (`app/review/open_source.py`): một
  bản sao chỉ-đọc tạm thời của repo, model trả lời bằng Read / Grep / Glob (`checkout()` +
  `review_in_repo`, như review sâu), rồi xoá.
  - Khiếu nại: bản sao tại commit review đã chấm. Kiểm đóng: tại code mà bước kiểm xét (commit
    sửa mới nhất, hoặc nhánh mặc định).
  - Repo khác cùng dự án (D2): chỉ repo được **nhắc tên** trong phản biện / ghi chú, cùng kết nối
    GitLab, cho dùng LLM ngoài; tối đa 2 repo, ở nhánh mặc định, nằm trong `_cac_repo_khac/<tên>/`.
  - Chỉ với repo đang bật review sâu (`deep_review`), như chính review sâu; repo khác cũng vậy và
    phải đang được theo dõi. Repo tên ngắn ("api", "web") chỉ khớp khi nhắc đủ đường dẫn.
  - Không bao giờ có trong bản sao: file khớp `SENSITIVE_PATHS`; giá trị trong file cấu hình (mọi
    file cấu hình được ghi lại qua `mask_config`: giữ khoá và số dòng, che giá trị); chuỗi trông
    như bí mật trong file mã nguồn (`redact`, giữ số dòng).
  - Bằng chứng model tự tìm chỉ được tính khi model **đã mở file đó bằng Read trong lượt này** và
    dòng có thật; để đóng "đã sửa" thì phải là file của chính repo chứa finding. Lượt có công cụ
    lỗi rồi chạy lại kiểu cũ: không tính bằng chứng ngoài phần đã gửi.
  - Không có bản sao (provider không có công cụ, `LLM_PROVIDER=local`, `REVIEW_AGENT=false`,
    archive quá lớn, GitLab lỗi) hoặc lượt có công cụ lỗi: chạy như trước, một lượt trên dữ liệu
    đã gửi; tiền của lượt lỗi vẫn tính vào ngân sách. Repo `allow_external_llm = false`: không
    kiểm, như trước.
  - Job tối đa 1200 giây (lượt có công cụ 300 giây).
- 11.3 Phân tích khiếu nại có cấu trúc (`finding_disputes.ai_detail`, migration `b4d6f8a0c2e3`),
  bên cạnh kết luận và lời giải thích như cũ:
  - `mechanism`: cơ chế finding mô tả, tại commit được review: `correct` / `wrong` / `partial` /
    `unknown`.
  - `suggested_severity` + `severity_reason`: mức AI cho là đúng và vì sao.
  - `action`: hướng xử lý đề xuất — `keep` (giữ), `lower` (hạ mức), `close_fixed` (lỗi có thật,
    đã sửa sau: thuộc Đóng finding), `close_accepted_risk` (thuộc Đóng finding), `drop` (finding sai).
  - `claims`: tối đa 8 luận điểm của người gửi, mỗi dòng `verified` / `refuted` / `to_verify`
    kèm chỗ đã kiểm; với `to_verify` có `how`: lead cần kiểm gì, ở đâu, bằng lệnh nào.
  - `opened_source`: AI có tự mở được repo hay chỉ đọc phần gửi kèm.
  - Loại khiếu nại người gửi chọn (11.4) được đưa cho AI như một dữ kiện của hệ thống.
  Lead vẫn là người quyết định; trang Duyệt khiếu nại hiện các phần này dưới lời giải thích.
- 11.4 Phản hồi finding có loại (migration `a3c5e7b9d1f2`). Form ở trang review hỏi "Bạn muốn nói
  gì về finding này?" với bốn lựa chọn:

  | Loại | Đi vào | Kết quả tính điểm |
  |---|---|---|
  | Finding sai, không phải lỗi (`not_a_bug`) | Khiếu nại | Chấp nhận: bỏ finding khỏi điểm |
  | Lỗi có thật nhưng mức quá nặng (`severity`, kèm mức đề xuất) | Khiếu nại | Hạ mức: giữ finding, đổi mức |
  | Đã sửa ở commit sau | Yêu cầu đóng (kèm commit) | Giữ mức, giữ điểm |
  | Rủi ro đã được chấp nhận | Yêu cầu đóng (phản biện) | Hạ medium / low |

  - `POST /findings/{id}/dispute` nhận `kind` (`not_a_bug` \| `severity`) và `proposed_severity`
    (bắt buộc với `severity`, phải thấp hơn mức hiện tại). Hai loại sau không phải khiếu nại: form
    chỉ sang nút *Yêu cầu đóng*. Client cũ không gửi `kind` vẫn được (`kind` NULL).
  - `POST /disputes/{id}/decide` thêm quyết định `lowered` kèm `severity`: finding trở lại `open`
    ở mức mới (vẫn phải sửa, tính điểm theo mức mới), khiếu nại lưu `severity_before` /
    `severity_after`, tính lại điểm review / tuần / tháng, thông báo cho người gửi. Không nâng mức;
    critical xuống low cần quyền `finding.lower_far` và ghi lý do (như ở Đóng finding).
    Quy tắc critical → low xét theo mức review báo ban đầu (hạ hai lần qua hai khiếu nại vẫn là
    critical → low). Bản sao còn mở của finding ở review khác cùng MR / commit hạ theo; lần push
    sau báo lại cùng lỗi thì giữ mức đã hạ. Finding đã hạ xuống medium / low là finding medium /
    low như mọi finding khác (không qua luồng Đóng finding).
  - Thống kê: tỷ lệ chấp nhận khiếu nại xếp theo mức review báo ban đầu và có thêm số `lowered`;
    hồ sơ bằng chứng có `disputes_lowered`.
  - Cảnh báo "dẫn một commit sửa" chỉ còn hiện ở khiếu nại cũ chưa có loại.
  - Không tạo finding mới cho "phần rủi ro còn lại": hạ mức chính finding đó.
- 11.5 Yêu cầu đóng không đạt có `reason_code` (`finding_closures.reason_code`, migration
  `f2b4d6a8c0e1`): `partial`, `unsure`, `not_fixed`, `argument_unproven`, `not_merged`, `no_change`,
  `too_large`, `bad_commit`, `llm_refused`. `GET /close-requests?reason_code=…` lọc hàng chờ;
  `GET /close-requests/facets` trả `todo_reasons` (số yêu cầu theo lý do) và `awaiting_merge`.
  Dòng có trước migration để NULL.
- 11.5a Chờ hợp nhất (D7). Trạng thái mới `awaiting_merge` của yêu cầu đóng:
  - Bước kiểm thấy GitLab trả lời chắc chắn rằng commit được gửi **không** nằm trong lịch sử nhánh
    mặc định → không gọi model (không tốn tiền), không đóng finding, ghi `reason_code = not_merged`.
    Nguồn không hỏi được (GitHub: chưa có merge base) thì kiểm như cũ; GitLab lỗi tạm thời thì
    lần kiểm `failed`, chạy lại sau, không quyết trên commit chưa rõ đã hợp nhất.
  - Vẫn là yêu cầu đang mở (một finding một yêu cầu), **không** nằm trong hàng "Chờ duyệt" của lead.
    Người gửi rút được; lead từ chối được; finding được quyết cách khác thì yêu cầu tự khép.
  - Job `closure-merge-watch` (10 phút, `app/workers/closure_merge.py`): hỏi GitLab cho tối đa 40
    yêu cầu lâu chưa xem nhất; mọi commit đã vào nhánh mặc định thì chạy bước kiểm như khi người
    duyệt bấm "Chạy review" (audit `auto`), trừ khi đã hết ngân sách LLM tháng (thử lại lượt sau).
    Chờ quá 30 ngày: yêu cầu chuyển `cancelled` kèm lý do, người gửi gửi lại khi đã hợp nhất.
  - Hợp nhất kiểu squash / rebase (commit đổi mã, mã đã gửi không bao giờ vào nhánh mặc định): người
    duyệt bấm **Kiểm trên nhánh mặc định**; bước kiểm đọc code hiện tại của nhánh mặc định và không
    hỏi vị trí commit nữa. Hạn 30 ngày tính từ lúc gửi yêu cầu.
  - MCP: `close_state` là `pending`, nhãn "Chờ hợp nhất", lời nhắn nói rõ chờ commit vào nhánh mặc định.
- 11.6 Chạy lại hàng tồn (D6: người dùng tự bấm, hệ thống không tự chạy lại):
  - Đóng finding: ô chọn ở "Chờ duyệt" + *Chạy AI review N* (`POST /close-requests/run`, có từ
    trước); lọc theo lý do (11.5a) để chọn đúng nhóm "không đạt"; yêu cầu *chờ hợp nhất* chạy
    theo kiểu kiểm trên nhánh mặc định.
  - Duyệt khiếu nại: ô chọn ở "Cần duyệt" + *Nhờ AI phân tích N khiếu nại*
    (`POST /disputes/ai-check`, tối đa 100 mỗi lần). Mỗi mục theo đúng luật của nút đơn (quyền,
    ngân sách tháng, repo cho dùng LLM ngoài); mục không chạy được báo kèm lý do, không chặn
    mục khác.

## 4. Đợt 2 – giảm finding sai mức, dọn bảng (task 11.7–11.11)

- 11.7 Quy tắc mức độ do code ép (`app/review/severity_rules.py`, migration `e7a9c1d3f5b6`; D3:
  bộ đầu theo đường dẫn, chỉ hạ không nâng). Sau khi model trả kết quả, mỗi finding đang mở được
  đối chiếu với quy tắc; quy tắc đầu tiên khớp và làm hạ mức thì áp, ghi vào mô tả finding ("Quy
  tắc mức độ «id»: lý do — hạ từ X xuống Y") và vào căn cứ review (`basis.severity_enforced`).
  - Quy tắc: `id`, `paths` (glob trên đường dẫn file, không phân biệt hoa thường), `categories`
    (tuỳ chọn), `lower_to` (`high` | `medium` | `keep`), `reason`. Không hạ dưới medium: thấp
    hơn là quyết định cho từng finding (khiếu nại, yêu cầu đóng). `keep` không hạ gì: loại
    đường dẫn đó khỏi các quy tắc sau nó (module production tên `docs`, `sample`…).
  - Mẫu đường dẫn phải nêu một tên thư mục / file cụ thể; `*`, `*.py`, `src/*`, `*/app/*` bị từ
    chối. Đổi quy tắc ghi audit log cả bản cũ lẫn bản mới.
  - Áp trước bước kiểm chứng (bước này chọn finding nặng nhất để kiểm).
  - Quy tắc của dự án (`business_projects.severity_rules`, tối đa 50) xét trước, lead / manager
    đặt qua `PATCH /business-projects/{id}` hoặc ở trang quản trị dự án, mục Quy tắc review.
  - Quy tắc có sẵn `non-production-code`: file test, mock, fixture, ví dụ, tài liệu (`docs/`,
    `*.md`), cấu hình chỉ dùng cho dev (`.env.dev*`, `.env.local*`, `.env.example`,
    `application-dev.*`, `docker-compose.dev*`) → tối đa medium.
  - Finding về secret nằm trong code **không** bị quy tắc có sẵn hạ (token trong file test vẫn
    là token đã lộ); quy tắc của dự án chỉ hạ được loại này khi ghi rõ `categories: [security]`.
  - Quy tắc mức độ trong tiền đề review (AI biên dịch từ `.claude`) vẫn chỉ là chữ trong prompt.
  - Chỉ áp cho review mới.
- 11.8 Sổ rủi ro đã chấp nhận (`app/review/risk_register.py`, bảng `accepted_risks`, migration
  `f8b0d2e4a6c7`; D3: lead / manager của dự án và admin thêm được, xem lại sau 90 ngày).
  - Một mục: dự án, tuỳ chọn một repo, `paths` (glob, ít nhất một, cùng giới hạn độ rộng như
    11.7; mẫu có ký tự đại diện phải kèm `category` hoặc `keyword`), tuỳ chọn `category`,
    `keyword` (phải có trong tiêu đề / mô tả finding), `max_severity` (mức nặng nhất mục này
    che), lý do, điều kiện thôi chấp nhận, ngày xem lại.
  - Không bao giờ che: finding về secret trong code; finding nặng hơn `max_severity`; finding
    đã có quyết định (khiếu nại / đóng) trong cùng MR / commit, giữ quyết định đó.
  - Hiệu lực: chưa thu hồi và chưa quá ngày xem lại. Quá ngày thì thôi áp cho tới khi gia hạn.
    Không xoá mục nào: chỉ thu hồi; thêm / gia hạn / thu hồi đều ghi audit log.
  - Khi review: finding đang mở khớp một mục đang hiệu lực được lưu ở mức `info` kèm ghi chú
    ("Rủi ro đã chấp nhận (sổ rủi ro #id …) — ghi nhận, không tính điểm"), và ghi vào căn cứ
    review (`basis.accepted_risks`). Chạy sau quy tắc mức độ (11.7), trước bước kiểm chứng.
  - Lead xác nhận một yêu cầu đóng là "chấp nhận rủi ro" → tự thêm một mục cho đúng file, loại
    và repo của finding đó, che tới mức của finding ấy và **hạ về mức lead đã chọn** (vẫn tính
    điểm ở mức đó, như quyết định gốc), không thành ghi chú. Đã có mục giống thì không thêm.
  - API: `GET/POST /business-projects/{id}/accepted-risks`, `POST /accepted-risks/{id}/extend`,
    `POST /accepted-risks/{id}/revoke` (quyền như sửa quy tắc review của dự án). Giao diện: khối
    "Sổ rủi ro đã chấp nhận" cuối trang Đóng finding.
  - Chỉ áp cho review mới; finding đã lưu không đổi.
- 11.9 Gộp finding trùng vùng dòng trong một review (`postprocess.merge_overlapping`; trước đó
  chỉ gộp theo fingerprint: đường dẫn + loại + đoạn code). Hai finding cùng file, cùng loại, vùng
  dòng chung ít nhất nửa vùng ngắn hơn và dài tương đương (vùng dài ≤ 4 lần vùng ngắn, hoặc ≤ 10
  dòng) là một vấn đề: giữ finding mạnh hơn (mức, rồi độ tin cậy), ghi tiêu đề finding kia vào mô
  tả ("Cùng vùng dòng, review còn nêu: …"). Finding tính điểm không gộp với ghi chú `info`. Chỉ
  áp cho review mới; review cũ không đổi.
- 11.10 Quét lại finding critical / high đang mở (`app/workers/finding_rescan.py`, migration
  `c5e7a9b1d3f4`). Job `finding-rescan` lúc 0h00 mỗi ngày (giờ `REPORT_TZ`, D6), chạy trên worker.
  - Chọn: finding `open`, critical / high, của lượt review hiện hành, chưa có yêu cầu đóng đang
    chờ, chưa bị người duyệt từ chối một đề xuất của hệ thống; cũ nhất (chưa quét, rồi quét lâu
    nhất) trước; tối đa `RESCAN_MAX_FINDINGS` (200) mỗi đêm; mỗi finding quét lại sau
    `RESCAN_EVERY_DAYS` (7) ngày.
  - Bước không tốn tiền (chỉ GitLab): thay đổi gây ra finding phải đã ở nhánh mặc định (MR đã
    merge vào nhánh đó, hoặc commit nằm trong lịch sử của nó), không thì bỏ qua. Rồi đọc file của
    finding trên nhánh mặc định: file không còn → đề xuất; mọi dòng bị gắn cờ (dòng `+` của đoạn
    trích, bỏ dòng ngắn hơn 8 ký tự) còn nguyên → vẫn còn lỗi, không làm gì; có dòng đã mất → hỏi AI.
  - Bước AI: tối đa `RESCAN_MAX_AI` (10) finding mỗi đêm (0 = chỉ chạy bước không tốn tiền),
    không vượt ngân sách LLM tháng, không chạy với repo `allow_external_llm = false` hay file nhạy
    cảm. Cùng bước kiểm của Yêu cầu đóng (`resolve.check` trên file hiện tại), tiền tính vào ngân sách.
  - Kết quả "đã sửa" đủ chắc và có bằng chứng trong file → một yêu cầu đóng ở trạng thái
    `proposed`, `via = system`, không có người gửi. Nó hiện ở "Chờ duyệt"; lead / manager / admin
    của tác giả **xác nhận** (finding đóng "đã sửa", giữ mức và điểm) hoặc **từ chối** (hệ thống
    không đề xuất lại). Job không tự đóng finding nào.
  - Tắt: `RESCAN_ENABLED=false`.
- 11.11 Critical Board (`GET /findings`, `app/review/due.py`, migration `d6f8b0c2e4a5`; hạn và
  người nhận theo D1):
  - Mặc định hiện finding **chưa xong** (`status=unresolved`: đang mở và đang khiếu nại), không
    chỉ finding `open`. Cột **Trạng thái**: chưa xử lý / đang khiếu nại / đã gửi yêu cầu đóng /
    chờ hợp nhất / chờ lead xác nhận đóng.
  - Cột **Hạn**: ngày commit + số ngày theo mức — critical `FINDING_DUE_DAYS_CRITICAL` (7), high
    `FINDING_DUE_DAYS_HIGH` (30); mỗi dự án đặt riêng được (`business_projects.due_days_critical`
    / `due_days_high`, qua `PATCH /business-projects/{id}`; chưa có ô nhập trên trang quản trị).
    Quá hạn hiện "Quá N ngày".
  - Cờ **Cần thu hồi secret** (finding bảo mật nói về secret / token / mật khẩu / key nằm trong
    code) xếp đầu bảng; rồi quá hạn lâu nhất; rồi cũ nhất.
  - "Cùng gốc ×N" khi cùng repo, cùng file, cùng tiêu đề xuất hiện ở nhiều review; tổng theo repo
    và theo người ở đầu bảng; số quá hạn và số cần thu hồi secret ở tiêu đề.
  - Nhắc hạn: job `finding-due` 8h00 mỗi ngày (`REPORT_TZ`). Còn `FINDING_DUE_SOON_DAYS` (2) ngày:
    báo tác giả. Quá hạn: báo người duyệt của tác giả (lead / manager). Quá gấp đôi hạn: báo thêm
    manager của dự án. Mỗi finding mỗi mức báo một lần; mỗi người nhận **một** thông báo gộp cho
    mỗi mức ("N finding … quá hạn"), không phải mỗi finding một thông báo. Người phụ trách vẫn là
    tác giả commit. Tắt: `FINDING_DUE_REMINDERS=false`.

## 5. Đợt 3 – hoàn thiện (task 11.12)

- **Quyết theo lô**: `POST /disputes/decide` nhận `decision` (`accepted` | `rejected`), một `note`
  và tối đa 50 khiếu nại (`items: [{id, seen_edited_at}]`). Mỗi khiếu nại theo đủ luật của duyệt
  đơn và commit riêng; cái bị từ chối được báo kèm lý do, không chặn cái khác. Từ chối vẫn bắt
  buộc ghi lý do. Không có `lowered` (mức mới chọn theo từng finding). Trang Duyệt khiếu nại: ô
  chọn dùng chung với "Nhờ AI phân tích", thêm nút Chấp nhận / Từ chối N.
  Yêu cầu đóng: `POST /close-requests/decide` nhận `action` (`confirm` | `reject`), một `note`
  và tối đa 50 `ids`. `confirm` xác nhận từng đề xuất đúng theo nhận định của bước kiểm (chọn
  kết quả khác thì làm từng cái); `reject` bắt buộc ghi lý do. Trang Đóng finding: ô chọn dùng
  chung với "Chạy AI review".
- **Finding đã hạ mức vẫn gửi được yêu cầu đóng**: finding review báo critical / high, được
  khiếu nại hạ xuống dưới high (11.4) vẫn mở và vẫn phải sửa, nên tác giả vẫn gửi yêu cầu đóng
  được (web và MCP). Finding báo từ đầu dưới high thì không, như cũ.
- **Trang quản trị dự án** (mục Quy tắc review): ô nhập hạn xử lý critical / high theo dự án
  (11.11) và soạn quy tắc mức độ của dự án (11.7).
- **Đề xuất của job quét bị từ chối** áp cho mọi bản sao của finding đó trong các review khác
  của cùng MR / commit (cùng fingerprint), không chỉ dòng bị từ chối.
- **Nhắc quá hạn**: đã làm ở 11.11 (`app/review/due.py`).
- **Nhãn "Do người gửi cung cấp"**: file đã sửa và kết quả test mà Claude Code của tác giả gửi kèm
  yêu cầu đóng (MCP) mang nhãn này; hệ thống không chạy lại chúng.
- **Điểm tạm tính**: `GET /reviews/{id}` trả `pending_decisions` `{disputed, closing}` khi review
  còn finding đang tính điểm mà đang khiếu nại hoặc có yêu cầu đóng đang chờ; trang review hiện
  nhãn "Tạm tính" cạnh điểm. Công thức và trần điểm không đổi (D4).
- **Ước tính chi phí**: `GET /reviews/cost-estimate` trả chi phí trung bình một review có trả phí
  trong 30 ngày (mọi repo); form Yêu cầu review nhân với số commit đang chọn. Là con số định
  hướng: chi phí thật theo kích thước từng thay đổi.

- **Phân tích lại toàn bộ** (user 2026-12-24): trang Duyệt khiếu nại, khi chưa chọn dòng nào, có nút
  "Phân tích lại toàn bộ (N)" cho mọi khiếu nại đang chờ duyệt mà người xem được nhờ AI; hỏi xác
  nhận (số khiếu nại, tốn ngân sách LLM, bao nhiêu phân tích cũ bị thay) rồi gọi
  `POST /disputes/ai-check` theo lô 100. Không thêm API.

## 6. [DECISION]

Đã chốt 2026-12-24:

| # | Câu hỏi | Người dùng chốt |
|---|---|---|
| D1 | Hạn xử lý và người nhận khi quá hạn | Critical 7 ngày, high 30 ngày, cấu hình được; nhắc tác giả trước hạn 2 ngày, quá hạn báo lead, quá gấp đôi hạn báo manager dự án; người phụ trách là tác giả commit. |
| D2 | Bước kiểm đọc được những repo nào | Mọi repo cùng dự án (trừ repo cấm LLM ngoài hoặc trong `REVIEW_EXCLUDE_PROJECTS`). |
| D6 | Chạy lại hàng tồn và quét định kỳ | Chạy lại hàng tồn do người dùng tự bấm; thêm một job quét finding critical / high đang mở lúc 0h00 mỗi ngày. |
| D7 | Commit sửa chưa vào nhánh mặc định | Chờ hợp nhất: trạng thái "chờ hợp nhất", ngoài hàng chờ của lead; khi commit vào nhánh mặc định thì tự kiểm lại trên code hiện tại rồi mới đóng (thay quyết định 2026-12-18). |
| D3 | Bộ quy tắc mức độ đầu tiên; sổ rủi ro | Quy tắc theo đường dẫn (code không chạy ở production → tối đa medium), chỉ hạ không nâng. Sổ rủi ro: lead / manager của dự án (và admin) thêm được, xem lại sau 90 ngày. |
| D4 | Trần điểm | Giữ nguyên công thức; chỉ thêm điểm tạm tính để hiển thị. |
| D5 | Đẩy thẳng nhánh mặc định | Giữ mỗi commit một review. |
