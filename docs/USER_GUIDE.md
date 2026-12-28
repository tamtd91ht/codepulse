# CodePulse – Hướng dẫn sử dụng

> Lead gửi phần 1 cho cả team **trước khi bắt đầu pilot** (docs/specs/11: thông báo minh bạch).

## 1. CodePulse đo gì và dùng vào việc gì

**Đo gì**
- Mỗi merge request (và mỗi commit đẩy thẳng lên nhánh chính) được AI review theo một rubric cố định:
  bảo mật, lỗi logic, hiệu năng, khả năng bảo trì, kiểm thử, convention, tài liệu.
- Mỗi vấn đề (finding) có mức độ `critical / high / medium / low / info`. Điểm của một review (0–100)
  tính bằng công thức cố định từ các finding và kích thước thay đổi – **không phải** điểm do AI tự cho.
  Có ít nhất một lỗi critical thì điểm review tối đa 50.
- Kèm các chỉ số quy trình: thời gian chờ review, kích thước MR, số vòng review, tỉ lệ build thành công,
  tỉ lệ lỗi nghiêm trọng đã được sửa ở lần review sau.

**Gửi gì ra ngoài**
- Diff của thay đổi được gửi tới Anthropic (Claude) để review; secret trong code được che trước khi gửi;
  các file nhạy cảm (`.env*`, `*.pem`, `**/secrets/**`…) không bao giờ được gửi. Project nào không cho phép
  gửi code ra ngoài sẽ không được review.
- CodePulse chỉ lưu tối đa 40 dòng trích đoạn quanh mỗi finding, và xoá trích đoạn sau 365 ngày.

**Dùng vào việc gì**
- Là **tín hiệu coaching**: giúp lead thấy chỗ cần hỗ trợ, giúp team chọn chủ đề training.
- **Không** là căn cứ duy nhất để đánh giá hiệu suất, không tự động xếp hạng lương thưởng.

**Ai xem được gì**
| Bạn là | Bạn xem được |
|---|---|
| Developer | Toàn bộ dữ liệu của chính bạn; số liệu tổng hợp (ẩn danh) của team |
| Lead | Dữ liệu từng thành viên trong team mình |
| Manager | Số liệu tổng hợp của các team trực thuộc – không xem điểm từng người |
| Admin | Cấu hình hệ thống |

Mọi lần xem dữ liệu cá nhân của người khác đều được ghi vào nhật ký kiểm tra (audit log).

**Khi AI sai**: bạn khiếu nại (dispute) finding đó; lead của bạn duyệt. Nếu được chấp nhận, finding không còn
tính vào điểm và mọi chỉ số liên quan được tính lại ngay.

## 2. Developer

- Đăng nhập dashboard bằng tài khoản GitLab → trang **Của tôi**: điểm và Quality Index 12 tuần, loại lỗi theo
  tuần, MR/commit gần đây, finding đang mở.
- Trên MR (nếu project bật): một comment tổng hợp của CodePulse, được cập nhật mỗi lần bạn push.
- Trên MR (nếu project bật cờ **Inline**): một discussion ngay tại dòng code cho mỗi lỗi critical/high được tính điểm (tối đa 10 mỗi lần review). Lỗi đã có discussion thì lần review sau không đăng lại.
- **Khiếu nại** (khi bạn cho rằng một finding của mình sai):
  - **Gửi**: mở review → finding → *Khiếu nại* → ghi lý do (ít nhất 5 ký tự, nêu vì sao finding sai; có thể dẫn link hoặc mã commit làm bằng chứng). Trong lúc chờ, finding mang trạng thái *Khiếu nại* và **vẫn tính điểm** cho đến khi được chấp nhận.
  - **Theo dõi** ở *Review › Khiếu nại* (lead/manager chọn *Của tôi*). Mặc định chỉ hiện khiếu nại đang chờ; chọn *Tất cả* để xem cả khiếu nại đã duyệt hoặc đã rút, kèm số đếm. Mỗi khiếu nại có thời điểm gửi, finding (mức, file:dòng, link tới review), trạng thái, ai duyệt và khi nào, **phản hồi của người duyệt**, và finding giờ ra sao.
  - **Trạng thái**:

    | Trạng thái | Nghĩa | Finding |
    |---|---|---|
    | *Chờ lead duyệt* | Đang chờ lead/manager; hiện đã chờ bao nhiêu ngày và ai duyệt được | *Khiếu nại*, vẫn tính điểm |
    | *Chấp nhận* | Finding sai | Không tính điểm nữa; điểm và kết luận merge được tính lại |
    | *Từ chối* | Finding đúng; luôn kèm lý do của người duyệt | Trở lại *Mở*, vẫn tính điểm |
    | *Đã rút* | Bạn tự rút | Trở lại *Mở*, vẫn tính điểm như trước |

  - **Khi đang chờ**, bạn có thể:
    - **Thêm phản biện**: nội dung mới được nối vào cuối, ghi thời điểm *[Bổ sung …]*.
    - **Sửa phản biện**: viết lại toàn bộ; bản cũ vẫn được giữ trong *Lịch sử*.
    - **Rút khiếu nại**: có hộp xác nhận; khiếu nại rời hàng chờ và không tính vào số khiếu nại hay tỷ lệ được chấp nhận của bạn.
    - Mỗi khiếu nại sửa hoặc thêm tối đa **20 lần**, tổng phản biện tối đa 6000 ký tự. Người duyệt được báo khi bạn sửa, thêm hoặc rút (nhiều lần sửa liền nhau chỉ báo một lần trong 10 phút).
    - Nếu người duyệt vừa quyết định đúng lúc bạn sửa, thao tác của bạn bị từ chối và trang tự hiện kết quả mới.
  - **Đã duyệt hoặc đã rút thì không sửa được nữa**. Bị từ chối mà có thêm bằng chứng thì bấm **Bổ sung dẫn chứng**: khiếu nại quay lại hàng chờ, người duyệt được báo. Mỗi finding bị từ chối tối đa **3 lần**; sau đó trao đổi trực tiếp với lead.
  - Bạn đọc được lý do ở mọi trạng thái: phản hồi của người duyệt, điều **cần bổ sung** nếu bị từ chối, và kết luận của AI (nếu đã phân tích) kèm độ tin cậy cao / vừa / thấp. AI chỉ tham khảo; người duyệt quyết định.
  - **Lịch sử**: mỗi khiếu nại có mục *Lịch sử* (bấm để mở): gửi, sửa (kèm bản cũ), thêm, duyệt hoặc rút; ai làm và khi nào.
  - **Thông báo**: có kết quả là bạn nhận thông báo kèm phản hồi. Trang thành viên (thẻ *Khiếu nại*) lưu lại mọi khiếu nại bạn đã gửi.
  - **Chọn đúng kênh** (khiếu nại không phải kênh cho mọi trường hợp):

    | Tình huống | Dùng |
    |---|---|
    | Finding sai, hoặc chấm quá nặng | **Khiếu nại** (sai mức độ thì nêu mức đề xuất) |
    | Lỗi có thật, bạn đã sửa sau review | **Yêu cầu đóng** trên finding, dẫn commit sửa |
    | Lỗi có thật, team đã chấp nhận rủi ro (có ADR / quyết định) | **Yêu cầu đóng** kèm phản biện dẫn mã ADR, ticket hoặc link |

  - Khiếu nại viết "đã có ADR" hoặc "rủi ro đã được chấp nhận" phải **dẫn căn cứ cụ thể** (vd. `ADR-0049`, `SEC-123`, link, đường dẫn file tài liệu); thiếu thì hệ thống không nhận và nhắc bạn bổ sung.
- Mỗi thứ Hai bạn nhận email báo cáo cá nhân (chỉ dữ liệu của bạn).

## 3. Lead

- **Tổng quan**: mọi dự án trong một màn hình: số review, điểm trung bình, critical/high mới và đang mở, so với kỳ trước; bấm vào một dự án để xem theo repo, theo thời gian và loại lỗi.

- **Team**: chỉ số tuần/tháng so với kỳ trước, finding theo mức độ, loại lỗi và file "nóng",
  bảng thành viên với xu hướng 8 tuần. Quality Index chỉ hiện khi một người có từ 3 review trong kỳ.
- **Critical Board**: mọi finding critical/high còn mở, lọc theo project/người, cũ nhất trước.
- **Duyệt khiếu nại** (*Review › Khiếu nại*, mặc định *Cần duyệt*): chấp nhận hoặc từ chối, kèm **phản hồi** cho người khiếu nại.
  - Khi **từ chối, lý do là bắt buộc** (ít nhất 10 ký tự: vì sao finding vẫn đúng); khi chấp nhận thì tuỳ chọn.
  - Bạn luôn thấy phản biện mới nhất, kèm *Sửa lúc …*, *Lịch sử* và kết quả các lần khiếu nại trước của cùng finding. Nếu người gửi sửa phản biện sau khi bạn mở trang, quyết định của bạn bị từ chối với thông báo *phản biện vừa được sửa*: tải lại, đọc bản mới rồi duyệt.
  - Khiếu nại bị rút trong lúc bạn đang viết phản hồi thì không duyệt được nữa; trang tự cập nhật.
  - Phân tích AI làm trước khi phản biện bị sửa có ghi chú nên phân tích lại. Khiếu nại đã rút thì không được AI phân tích (không tốn ngân sách).
  - Bạn không thể tự duyệt khiếu nại của mình. Khiếu nại của chính bạn nằm ở *Của tôi*.
- **Yêu cầu đóng finding** (thành viên báo đã sửa critical/high, hoặc phản biện là rủi ro chấp nhận được): lead hoặc manager của tác giả, hoặc admin, bấm **Chạy review** ngay trên finding ở trang review hoặc ở trang *Đóng finding*. AI đọc commit sửa và/hoặc phản biện cùng mã hiện tại, rồi đóng finding nếu đủ điều kiện. Sửa ở nhánh nào cũng được: mã hiện tại được đọc **tại commit mới nhất bạn gửi** (kể cả nhánh chưa merge lên nhánh mặc định); chỉ khi không gửi commit (chỉ phản biện) mới đọc ở nhánh mặc định. Kết quả kiểm ghi dòng *Code đối chiếu: commit …* để biết AI đã xem code ở đâu. Bạn cũng có thể **Từ chối** kèm lý do. Người gửi không tự duyệt được yêu cầu của mình. Ở tab *Chờ duyệt* có thể tích nhiều yêu cầu rồi bấm **Chạy AI review N** để chạy một lần.
  - **Đóng nhờ commit** (AI thấy commit đã sửa): chỉ đổi trạng thái sang *Đã sửa*, **giữ mức và giữ điểm**.
  - **Đóng nhờ phản biện / ghi chú, không có commit** (chấp nhận rủi ro): người xác nhận chọn **Hạ xuống medium**, **Hạ xuống low** (AI có đề xuất sẵn) hoặc **Finding sai** (loại khỏi điểm); điểm review, kết luận merge và chỉ số tuần/tháng được **tính lại**. Hạ critical thẳng xuống low chỉ manager hoặc admin làm được, kèm lý do. Admin đóng thủ công cũng phải chọn: *Đã sửa* (dán commit) hoặc *Chấp nhận rủi ro* (chọn mức).
  - Admin **mở lại** finding thì mức gốc được khôi phục và điểm tính lại.
- **Nhờ AI phân tích (lại)**: trước khi quyết định, bấm nút này để AI đọc lại finding, lý do khiếu nại và đoạn mã (±40 dòng, đã che secret) ở commit đã review, rồi nêu *finding đúng* / *khiếu nại có lý* / *chưa đủ để kết luận*, kèm độ tin cậy, lý do và dòng làm bằng chứng. Khiếu nại có dẫn commit của cùng repo (link hoặc mã commit, tối đa 3) thì AI đọc cả diff của commit đó, và hệ thống tự kiểm rồi ghi kèm: commit đó đã nằm trong code được review hay đến sau, có sửa file của finding không, CodePulse có review riêng cho nó không. File khác mà finding hoặc khiếu nại nêu tên (đường dẫn, tên file, tên class) cũng được đọc ở commit đã review. Lỗi có thật lúc review nhưng đã sửa ở commit sau thì AI vẫn báo *finding đúng* và nói rõ commit nào sửa: trường hợp đó thuộc luồng Đóng finding (đã sửa), còn chấp nhận khiếu nại nghĩa là finding sai. Chỉ để tham khảo: AI không tự duyệt. Tốn ngân sách LLM tháng; repo không cho gửi mã ra LLM ngoài thì không dùng được. Người khiếu nại không thấy phân tích này.
- **Chuẩn chấm mức độ và ngữ cảnh của dự án** (rubric v5; sổ rủi ro ở cuối màn *Đóng finding*, các mục còn lại ở *Admin › Dự án & Repo › (dự án) › Quy tắc review*):
  - AI khai cho mỗi finding: môi trường bị ảnh hưởng, thời gian khai thác được, phạm vi, điều kiện tiên quyết. Hệ thống áp bậc thang: **critical chỉ khi ở production, không giới hạn thời gian, phạm vi rộng**; chỉ ảnh hưởng dev → tối đa medium; cửa sổ ngắn (theo TTL) hoặc phạm vi một tenant → tối đa high. Secret nằm trong code không bị hạ. Mức bị hạ ghi rõ trong finding và ở *Căn cứ review*.
  - **Lỗi có từ trước** trên dòng thay đổi vừa sửa và **finding trùng** một finding đang mở ở thay đổi khác: ghi chú, không tính điểm cho thay đổi hiện tại; finding gốc vẫn mở với người phụ trách của nó.
  - **Sổ rủi ro đã chấp nhận**: mỗi mục có căn cứ (ADR / ticket / link); mục *toàn dự án* (không đường dẫn) cần đủ loại finding, từ khoá và căn cứ. AI review được xem sổ; nhiều chỗ khớp một mục chỉ thành một ghi chú.
  - **Repo tài liệu / ADR**: AI mở repo này khi phân tích khiếu nại và kiểm yêu cầu đóng. **Tham số hệ thống** (vd. thời hạn access token): mọi review và phân tích dùng chung.
  - Màn Duyệt khiếu nại: nhãn *Chưa dẫn ADR / ticket* cho khiếu nại cũ thiếu căn cứ; phân tích AI hiện **hai mốc** (commit được review và nhánh mặc định hiện tại) và các khiếu nại **cùng gốc**. Lỗi đã sửa sau review: từ chối khiếu nại, hướng tác giả dùng Yêu cầu đóng.
  - Review chấm theo rubric cũ không tự đổi; muốn chấm lại theo chuẩn mới thì **Yêu cầu review** cho MR / commit đó (review cũ được đánh dấu thay thế, không xoá).
- Trang một thành viên có thẻ **Khiếu nại**: mọi khiếu nại họ đã gửi (finding nào, lý do, chấp nhận / từ chối / đã rút, ai duyệt, khi nào), kèm số đếm từng trạng thái. Khiếu nại đã rút không tính vào tỷ lệ được chấp nhận trong báo cáo và hồ sơ bằng chứng.
- Admin: **Admin › Người & Team** → bút ở dòng một người để xem, sửa hồ sơ: tên, email (email dùng để đăng nhập khi chưa gắn GitLab và để gắn commit), ảnh đại diện (PNG/JPEG/WebP ≤ 1 MB, mỗi người một ảnh).
- Chạy lại review bị lỗi/bị bỏ qua từ trang review.
- **Lead dự án / Manager dự án**: admin tạo dự án (chưa cần repo) rồi giao bạn ở *Admin › Dự án & Repo › (dự án) › Quyền truy cập*. Bạn thấy menu **Quản trị dự án** (và nút *Cấu hình dự án* trên dashboard dự án):
  - tab **Repo**: *Thêm repo* từ GitLab hoặc GitHub (dán link, path / `owner/repo` hoặc project ID), bật/tắt review, deep review, static analysis, comment MR, đổi nhánh review, sync, webhook, bỏ theo dõi; gỡ repo ra khỏi dự án;
  - tab **Quy tắc review**: quy tắc của dự án, file quy tắc, quy tắc riêng từng repo;
  - tab **Repo .claude**: repo `.claude` dùng chung (skills, agents, rules, CLAUDE.md) cho command và deep review;
  - tab **Quyền truy cập**: Manager dự án thêm người xem và giao Lead dự án; Lead dự án chỉ xem danh sách.
  - tab **Tiêu chí chấm**: gán bộ tiêu chí cho dự án; *Tạo bộ riêng* hoặc *Nhân bản thành bộ riêng* từ một bộ dùng chung. Bộ riêng chỉ dự án này thấy và dùng; bộ dùng chung chỉ đọc.
  - tab **Phân quyền** (chỉ Manager dự án): *Quyền từng người* — bấm chìa khoá ở một người để tick quyền trong dự án (review, khiếu nại, task, testcase, tài liệu, tiêu chí…) hoặc chọn bộ quyền của dự án; *Bộ quyền của dự án* — tạo bộ, gán cho nhiều người. Quyền chỉ có hiệu lực trong dự án này, chỉ cho người đã có quyền vào dự án, và bạn chỉ cấp được quyền mình đang có ở dự án (quyền khác hiện mờ kèm lý do). Không tự cấp cho mình, không đổi quyền của admin, Quản lý tổng hay Manager dự án khác. Không tạo người mới ở đây.
  - Chỉ admin: đổi tên/xoá dự án, nhập cả group, gỡ hẳn repo, review MR theo khoảng ngày, cho phép gửi code ra LLM bên ngoài, giao Manager dự án. Repo đang thuộc dự án khác thì nhờ admin chuyển.
- Báo cáo tuần (thứ Hai 08:00) và tháng (ngày 1) qua email; kênh chat của team nhận bản không có điểm từng người.

## 3a. Task: quản lý việc gắn với git

Menu **Task** (docs/specs/31) quản lý việc của dự án như Jira, độc lập với Jira, và mỗi task biết code của nó (nhánh, commit, MR, điểm review, critical, pipeline, deploy). Hướng dẫn đầy đủ ở trong ứng dụng: **Hướng dẫn › Quản lý Task** (`/guide/tasks`). Tóm tắt:

- **Bật Task:** người quản lý dự án mở trang Task, chọn dự án "chưa bật" và đi 5 bước: mã dự án (ví dụ `OCX`; task đánh số `OCX-1`, `OCX-2`…) và loại, mẫu (Scrum, Kanban, QA / xử lý lỗi, Mobile, hoặc mẫu đã lưu), thành viên, xác nhận, nhập từ Jira (nếu dự án có issue Jira đồng bộ). Sửa sau ở ⚙ › *Cài đặt Task của dự án*; ⚙ › *Tình trạng bật Task* cho admin. Thẻ *Chuyển khỏi Jira*: mã Jira cũ vẫn nối được, checklist cho Lead, *Ngừng dùng Jira*, dữ liệu demo.
- **Khung trang:** `Task / <Dự án> ▾` đổi dự án, tab Board · Backlog · Danh sách · Báo cáo · Sức khoẻ · Phiên bản · Timeline (phím `1`…`7`), **Của tôi** (Việc của tôi), **+ Tạo** (phím `C`, mọi trang `N`).
- **Tạo task:** form có đính kèm và dán ảnh (Ctrl+V); **+ Tạo nhanh** cuối cột Board với cú pháp `Sửa lỗi OTP @an #bug !cao 3sp ^OCX-12` (chip xem trước, chọn khi mơ hồ). Toast *Đã tạo OCX-12 · Mở · Hoàn tác* (hoàn tác trong 2 phút khi task chưa có gì thêm và chưa ai khác sửa).
- **Board:** kéo thả hoặc dùng bàn phím (Space nhấc / thả), WIP theo cột, một tín hiệu mỗi card (⛔ bị chặn, critical, quá hạn…), *⧉ Hiển thị* (swimlane, gom sub-task, Gọn / Thoáng, thu gọn cột), Hoàn tác 10 giây (Ctrl+Z), cập nhật thời gian thực.
- **Thanh lọc chung** (Board, Danh sách, Backlog): ô tìm hiểu câu lọc (*bug cao chưa giao* → Enter), *Của tôi*, chọn nhiều người làm, chip ghim, *+ Lọc*, *Xoá lọc*; *★ Bộ lọc* lưu, chia sẻ (mình tôi / team / dự án), ghim lên Board, nhận tóm tắt; link trang giữ bộ lọc.
- **Danh sách:** sửa tại ô, chọn nhiều để sửa hàng loạt (có Hoàn tác), xuất CSV. **Backlog:** cột Epic, sprint với sức chứa và tải theo người, *Kiểm tra trước khi bắt đầu*, *Hoàn tất* kèm Đánh giá sprint và *Tạo trang retro*. **Timeline:** kéo đổi hạn / sprint; `/tasks/overview` cho nhiều dự án.
- **Chi tiết task** (ngăn bên phải, `J` / `K` chuyển task): khối Sức khoẻ, dòng thời gian, bình luận `@` nhắc tên / `#` chèn mã, giờ làm, Code, tiêu chí chấp nhận, testcase, Definition of Done. Lý do đóng: chỉ *Đã xong* tính là hoàn thành.
- **Gắn code với task:** ghi mã vào nhánh, commit, MR — CodePulse tự nối và tự chuyển trạng thái theo *Luật git* của dự án:

  | Bạn làm | Task |
  |---|---|
  | tạo nhánh `feature/OCX-12-dang-nhap` (hoặc bấm *Tạo nhánh* trên task) | sang Đang làm |
  | commit `feat(auth): gửi OTP [OCX-12]` | nối commit, kèm điểm review |
  | mở MR có `OCX-12` ở tiêu đề / nhánh | sang Đang review |
  | MR merge vào nhánh mặc định, hoặc commit `Fixes: OCX-12` vào nhánh mặc định | sang Xong |

- **Smart commit** (bạn tự push): `#time 1h30m` ghi giờ, `#comment …` thêm bình luận, `#done` / `#in-review` / `#dang-lam` chuyển trạng thái.
- **Việc của tôi**, **thông báo** (avatar › *Cài đặt thông báo*: kênh Hộp thư / Telegram / Tắt theo sự kiện, giờ yên lặng, tóm tắt cuối ngày), **quy tắc tự động** (Cài đặt, có *Chạy thử* và *Nhật ký*), **Ctrl+K** và phím tắt (`?` để xem).
- **Phân quyền như Jira** (Admin › Phân quyền, nhóm *Task*): Xem, Tạo, Sửa, Giao, Chuyển trạng thái, Xoá, Bình luận, Đính kèm, Ghi giờ, Liên kết, Kiểm duyệt, Sprint, Quản trị. Phạm vi *của mình* / *team* / *dự án* / *tất cả*. Bộ *Tester* gán cho người hoặc team QA (vai trò không tự cấp bộ quyền, docs/specs/21 §16). Mỗi người xem quyền mình ở avatar › *Quyền của tôi*.
- **Xoá là quyền riêng** của từng nội dung (sprint, phiên bản, bộ testcase, thư mục, plan, milestone, baseline, tài liệu…). Bộ hoặc thư mục còn testcase cần thêm quyền *Xoá testcase*; plan còn run cần thêm quyền *Xoá test run*. Giờ làm ghi nhầm thì bấm bút chì ở *Giờ làm* để sửa.
- **DPI tính theo task CodePulse:** admin vào *DPI hàng tháng › Cấu hình › Nguồn task* chọn **Task CodePulse**. Task xong với lý do *Đã xong* là đầu ra của người được giao; story point quyết định độ phức tạp; Bug có nhãn `production` là lỗi production; Epic và task đóng với lý do khác không tính.
- Trong Claude Code (MCP): `list_my_tasks`, `get_task`, và với token có ô *Cập nhật task*: `move_task`, `comment_task`, `log_work`.

## 3b. Yêu cầu review và kết luận merge

- Menu **Yêu cầu review**: chọn repo, branch, người (bỏ trống = mọi người bạn được review) và khoảng thời gian, bấm *Xem commit* rồi *Review N commit*. Trang tìm hết commit khớp bộ lọc trong khoảng ngày đã chọn (khoảng dài sẽ mất một lúc): trong lúc tìm các nút bị khoá và có thanh tiến độ, bấm *Dừng tìm* để dùng luôn phần đã tìm thấy; tìm xong có thông báo ngay dưới nút Review. Kết quả hiện ngay trên bảng khi xong và lưu như review tự động. Bạn review được việc của mình; lead thêm người mình lead; admin mọi người.
- Mỗi review có **kết luận merge**: ✅ APPROVE (không có critical/high), ⚠️ FIX REQUIRED (có high), ❌ BLOCK (có critical), kèm risk = critical×10 + high×3 + medium×1. Điểm 0–100 vẫn là chỉ số theo dõi theo thời gian; kết luận là câu trả lời cho một thay đổi cụ thể. Khiếu nại được chấp nhận sẽ cập nhật cả điểm lẫn kết luận.
- Mục *Thay đổi làm gì và có đúng hướng không* là nhận xét thiết kế của reviewer (đúng với mô tả MR chưa, over/under-engineering, quan ngại kiến trúc), không tính vào điểm.
- Finding có nhãn quy tắc (ví dụ *Tenant isolation*) nghĩa là vi phạm quy tắc do admin/lead của dự án đặt.
- Review có nhãn **Review sâu** nghĩa là reviewer đã mở mã nguồn để đối chứng: thẻ *Đối chứng trong mã nguồn* cho biết finding nào được giữ, hạ mức hay loại bỏ và vì sao (kèm file bằng chứng). Finding ghi *[ngoài phần thay đổi]* là vấn đề có sẵn trong code cũ, báo để bạn biết, không tính vào điểm của bạn.

## 3c. Phản ánh & Đề xuất

Menu **Phản ánh & Đề xuất** (ai cũng có): báo lỗi, đề xuất tính năng, góp ý cải tiến hoặc hỏi
cách dùng CodePulse. Mở menu từ trang đang gặp vấn đề thì lĩnh vực và trang được điền sẵn. Chọn
loại, viết mô tả và tiêu đề nếu muốn (không bắt buộc; khung gợi ý "Hiện tại / Mong muốn / Vì sao"), bấm **Gửi phản ánh**.
Tên bạn đi kèm phản ánh. AI đọc trong vài giây: phân loại Lĩnh vực ▸ Chức năng, ưu tiên, tóm tắt,
tiêu chí chấp nhận và các phản ánh trùng. Danh sách bên phải cho biết trạng thái (Mới, Đã nhận,
Đã lên kế hoạch, Đã xong, Từ chối) và phản hồi của người duyệt; còn **Mới** thì bạn sửa / xoá được.

**Đính kèm**: ở form gửi bấm **Chọn file**, kéo thả, hoặc dán ảnh chụp màn hình (Ctrl+V) vào ô mô
tả. Chỉ nhận tài liệu Word, Excel, CSV, PDF, TXT và ảnh (PNG, JPG, GIF, WEBP, BMP); tối đa 5 file,
mỗi file ≤ 10 MB. File loại khác, file có macro hoặc file đổi đuôi bị từ chối. Mở một phản ánh để
xem khối **Đính kèm**: bấm tên file hoặc nút tải để tải về; tác giả thêm / gỡ file khi phản ánh
còn **Mới**.

**Link, câu hỏi, mở lại**: dán các link liên quan vào ô **Link liên quan** (mỗi dòng một link). AI đọc
cả nội dung file đính kèm. Khi AI nêu **Câu hỏi cần làm rõ**, bấm **Trả lời** ngay trong phản ánh.
Phản ánh **Đã xong** mà chưa đạt thì bấm **Chưa đạt, mở lại** và nêu tiêu chí chưa đạt.

Người có quyền **feedback.manage** (admin; cấp thêm ở Admin › Phân quyền) thấy tab **Tổng hợp**:
cây Lĩnh vực ▸ Chức năng bên trái, danh sách có ô chọn ở giữa, chi tiết + phân loại bên phải.
Tick các phản ánh (hoặc cả nhánh cây), bấm **Export .md** ở thanh dưới: ra một file Markdown cho
agent code (hướng dẫn, bảng tóm tắt, từng mục với tác giả, tiêu chí chấp nhận, nội dung gốc). Gói
được lưu ở **Lịch sử export** để tải lại.

Đổi trạng thái: một mục thì bấm chip trạng thái ở đầu khung chi tiết và chọn; nhiều mục thì tick
chọn rồi dùng **Chuyển trạng thái ⌄** ở thanh chọn đầu danh sách (có ô ghi chú cho tác giả).
Người gửi nhận thông báo trên chuông mỗi khi phản ánh của họ đổi trạng thái. Sau khi agent nâng
cấp xong một gói, bấm icon ✓ cạnh gói đó trong **Lịch sử export** để chọn lại đúng các mục của gói,
rồi chuyển sang **Đã xong**. Khi chuyển sang Đã xong có thể ghi phiên bản phát hành và người nghiệm thu; bỏ trống thì phiên bản là 1.0, người nghiệm thu để trống.
Khung chi tiết có **Phản ánh liên kết** để nối hai phản ánh (liên quan, trùng, phát sinh từ). Gói
export có file đính kèm thì tải về là file `.zip`.

## 3d. Trạng thái online

Menu **Trạng thái online** cho biết ai đang mở CodePulse và trong bao lâu.

- **Online**: có ít nhất một tab đang mở và bạn có thao tác (chuột, phím, cuộn) trong 5 phút gần nhất.
- **Tạm vắng**: tab còn mở nhưng không thao tác quá 5 phút.
- **Offline**: không còn tab nào mở. Đóng tab hay mất mạng được ghi nhận ngay.

Mở nhiều tab hay nhiều thiết bị vẫn chỉ tính là một người; cột "Đang mở" cho biết số thiết bị và số tab.

Ai xem được gì: mỗi người thấy số liệu của **chính mình**; lead và manager thấy người trong team; admin thấy
tất cả. Bấm biểu tượng lịch sử ở cuối dòng để xem từng ngày: mỗi ngày một thanh 24 giờ, xanh là Online, cam là
Tạm vắng, trống là Offline. Dưới mỗi thanh, mục **Khung giờ** liệt kê cụ thể online, tạm vắng và offline
từ mấy giờ tới mấy giờ. Ở bảng chính, bấm vào ô **Đang mở** để xem người đó đang mở trên những thiết bị nào
(trình duyệt và hệ điều hành; trình duyệt không cho biết tên máy).

Cột **Offline** của một ngày là tổng các khoảng không mở ứng dụng *giữa* lần đầu và lần cuối online hôm đó,
không tính trước giờ bắt đầu và sau giờ nghỉ.

**Admin đăng xuất tài khoản khác.** Ở cuối mỗi dòng, admin có biểu tượng đăng xuất: bấm và xác nhận thì
mọi phiên của tài khoản đó kết thúc ngay trên mọi tab và thiết bị; tab đang mở tự về trang đăng nhập trong
khoảng 30 giây và người đó phải đăng nhập lại qua GitLab. Nút **Đăng xuất tất cả** làm việc đó cho mọi tài
khoản trừ chính admin đang bấm. Tài khoản không bị khoá (muốn chặn hẳn thì đặt "ngừng hoạt động" ở Admin ›
Người & Team); token MCP / API cá nhân không bị ảnh hưởng.

Hệ thống chỉ ghi thời gian, không ghi bạn đang xem trang nào hay gõ gì. Số liệu giữ 180 ngày, chỉ để giám sát:
**không tính vào DPI hay bất kỳ điểm đánh giá nào**. Thời gian online không phải là thời gian làm việc.

## 3e. DocStudio: kho nghiệp vụ, BRD / SRS, test case, script automation

Menu **DocStudio** giữ một **kho nghiệp vụ** cho mỗi dự án (module → chức năng → quy tắc Rx / AC) và sinh tài
liệu từ kho đó. Kho có phiên bản: mỗi lần duyệt là một phiên bản mới, xem lại được, so sánh được, không mất
lịch sử.

**Ai làm gì**
- **QA / BA** (quyền *Dùng DocStudio*): import tài liệu, chọn mục, sinh BRD / SRS / test case / script, sửa
  bản nháp, góp ý.
- **Lead / BA / PM** (quyền *Duyệt DocStudio*): duyệt mục vào kho, xử lý mâu thuẫn, rollback kho, duyệt tài
  liệu, đưa test case vào Testcase, tạo MR cho script.
- **Admin** (quyền *Cấu hình DocStudio*): sửa mẫu BRD, SRS, Test case (cột, tiền tố mã, loại, ưu tiên, quy ước viết) và Biên bản nghiệm thu; khai báo repo automation và bấm *Kiểm tra kết nối repo*.
- Ai xem được tài liệu dự án thì xem được kho và tài liệu DocStudio của dự án đó.

**1. Đưa nghiệp vụ vào kho** (tab *Import*)
1. Bên trái là **cây nghiệp vụ**: *Chưa phân loại*, *Chung toàn dự án*, rồi các module và chức năng. Bấm **+
   Module** hoặc **+ Chức năng** để thêm. Mục đã có trong kho thì sửa hoặc xoá ở tab
   *Kho nghiệp vụ*.
   Xoá nhiều mục: rê chuột vào mục trong cây, hoặc vào nguồn ở bên phải, tick ô hiện ra bên trái rồi bấm biểu tượng
   thùng rác phía trên. Tick module là chọn cả chức năng bên trong; còn nguồn bên trong thì phải tick *Xoá cả nguồn*.
   Mục đã có trong kho phải xoá ở tab *Kho nghiệp vụ* trước; nguồn đang xử lý hoặc chờ duyệt chưa xoá được.
   Việc đang chạy hiện rõ đang chờ, đang ở phần mấy hay đã dừng. Việc bị dừng (ví dụ máy chủ khởi động lại) tự chuyển
   sang *Lỗi* sau vài phút; mở ra rồi bấm **Chạy lại**.
   Bảng *Các lần import* cũng tick được để huỷ nhiều lần import, lọc được theo trạng thái
   và người gửi; lần đã huỷ xem ở *Đã huỷ*.
   **Có sẵn BRD, SRS hay tài liệu khác?** Ở form **Thêm nguồn** chọn *Loại tài liệu* (hoặc bấm **Thêm vào kho tài liệu** ở
   nguồn đã có): file vào thẳng luồng duyệt tài liệu, duyệt xong thì nằm trong **Kho nghiệp vụ** đúng module / chức năng,
   xem và tải về đúng file gốc. Chưa gán nơi thì nằm ở *Chưa phân loại*; gán lại được bất cứ lúc nào.
   Tài liệu đã gửi duyệt như vậy được **duyệt cùng lúc khi lần import chứa file đó được duyệt vào kho**, nếu người duyệt có quyền duyệt tài liệu
   và không phải người tải file lên; nếu không thì nó tiếp tục chờ người duyệt tài liệu. Màn chi tiết lần import có khối *Tài liệu thành phẩm*
   để xem và thêm trước khi duyệt. Nhiều file đã duyệt từ trước: ở cây kho bấm **Thêm tất cả vào kho tài liệu**, xem lại loại từng file rồi gửi duyệt.
   Tài liệu tải lên gắn ở module được đếm là tài liệu của module, không tính là phủ từng chức năng con. Mỗi tài liệu tối đa 10 MB.
2. Chọn một nơi trong cây rồi bấm **Thêm nguồn**. Có 6 loại:
   - **Tài liệu**: file docx, pdf, xlsx, md, txt (≤ 10 MB) hoặc văn bản dán.
   - **Mockup**: ảnh thiết kế, file HTML, hoặc link Figma (khi quản trị đã cấu hình).
   - **Trang UI**: ảnh chụp trang đang chạy, kèm link và môi trường. Hệ thống không tự mở trang.
   - **Code**: một thư mục hoặc file trong repo của dự án, tối đa 40 file. Hệ thống chỉ lưu vị trí và commit,
     không lưu code. Repo cấm gửi code ra LLM ngoài thì không chọn được.
   - **Trang web**: trang công khai, wiki, Google Docs đã chia sẻ. Tick **Theo dõi** để được báo khi trang đổi
     (kiểm tra mỗi ngày một lần; không áp dụng cho trang trên GitLab).
   - **Ảnh**: PNG, JPEG, WebP, GIF (≤ 5 MB); dán bằng Ctrl+V được.
3. Chưa biết gắn vào đâu thì thêm vào *Chưa phân loại*: AI đề xuất nơi gắn kèm lý do, bạn bấm **Chấp nhận**
   hoặc **Chọn khác**.
4. Bấm **Đưa vào kho (n)** để gửi các nguồn chưa vào kho ở nơi đang chọn (module gồm cả chức năng bên trong), tối đa
   20 nguồn mỗi lần:
   - **Không tick *Dùng AI tách mục*** (mặc định): không có AI nào đọc. Tài liệu được tách theo tiêu đề, bảng quy tắc
     có mã và các dòng R1, AC-1; mỗi mục **giữ nguyên bản gốc**: đủ chữ, bảng và ảnh trong file Word, ảnh tải lên riêng, và
     **Tải file gốc**. Với PDF, Excel, .doc và HTML, màn hình hiện
     phần chữ; hình và bố cục xem ở file gốc. Riêng nguồn Code cần AI nên ở lại.
   - **Tick *Dùng AI tách mục***: AI đọc nguồn, tách thành chức năng, quy tắc và so với kho. AI chỉ đọc phần chữ của tài
     liệu, chưa xem ảnh nằm trong đó.

   Mỗi import ghi rõ *Dùng AI* hay *Không dùng AI*. Mỗi mục có nhãn **Mới**, **Thay đổi**, **Trùng** hoặc **Mâu thuẫn**.
   Đọc xong, import ở **Xem trước**, chưa gửi cho ai:
   - **Sửa** tên, mã, nội dung hoặc nơi đặt của từng mục; *Chuyển mục đã chọn* để chuyển nhiều mục sang module / chức năng khác.
   - **Tách mục**: tick những dòng bắt đầu mục mới. Mục là cả một file hoặc dài hơn 1.500 ký tự phải tách (hoặc bỏ tick)
     thì mới gửi duyệt được.
   - **Đối chiếu nguồn** mở đúng đoạn trong tài liệu gốc. Nội dung lệch với nơi gắn thì có cảnh báo kèm gợi ý.
   - Đưa bản mới của một nguồn vào kho: mục không còn trong bản mới có nhãn **Bị bỏ**, tick thì mới gỡ khỏi kho.
     *Xem tài liệu bị ảnh hưởng* cho biết tài liệu và test case nào phải sinh lại.

   Xong thì bấm **Gửi duyệt**. File tải lên trước 25/12/2026 chỉ còn phần chữ: tải lại để có ảnh và file gốc.
5. Người duyệt mở lần import, bỏ tick mục không muốn lấy, xử lý từng mục **Mâu thuẫn** (*Giữ bản cũ*, *Lấy bản
   mới*, *Sửa tay*) rồi bấm **Duyệt vào kho**. **Trả lại** thì người import chọn lại mục và bấm **Gửi duyệt**.

Trạng thái của nguồn: *Chưa vào kho*, *Đang xử lý*, *Chờ duyệt*, *Đã vào kho (vN)*, *Không đọc được*. Bấm tên
nguồn để xem nội dung, các phiên bản, **Thay bản mới**, **Đọc lại** (link, code), **Chuyển** hoặc **Xoá**. Nguồn
đang xử lý hoặc chờ duyệt thì chưa sửa được. Xoá nguồn không làm mất mục đã vào kho.

Bấm một module hoặc chức năng trên cây thì ngoài nguồn còn thấy phần **Đã có trong kho**: các quy tắc kho đang có ở đó.
Chức năng do AI tách ra thường không có nguồn riêng, vì tài liệu gắn ở module; bấm **Xem nguồn ở …** để tới tài liệu đó.

**Quy tắc chung được kế thừa**: quy tắc gắn thẳng vào module áp dụng cho mọi chức năng của module; quy tắc ở
*Chung toàn dự án* áp dụng cho mọi module. BRD, SRS và test case của một chức năng luôn tính cả hai.

Mục chỉ vào kho khi được duyệt. Mục *Trùng* được duyệt chỉ cập nhật nguồn.

**2. Kho nghiệp vụ** (tab *Kho nghiệp vụ* › *Mục nghiệp vụ & lịch sử*): cây module / chức năng / quy tắc. Tìm theo mã,
tên, nội dung; lọc theo loại hoặc nguồn. Bấm tên một mục để xem đủ nội dung và nguồn (file, trang / mục).

**Sửa kho bằng tay** (cần quyền dùng DocStudio): các nút ở cuối mỗi dòng để thêm quy tắc, thêm chức năng, nhân bản,
sửa, xoá. Tick nhiều mục (giữ Shift để chọn cả khoảng) rồi **Chuyển** hoặc xoá một lần. Mọi thay đổi gom vào **bản thay
đổi đang soạn** của bạn, kho chưa đổi gì. Soạn xong bấm **Gửi duyệt**; người duyệt mở bản đó, xem trước / sau từng mục
rồi **Duyệt** (cả bản thành một phiên bản) hoặc **Trả lại** kèm lý do. **Hoàn tác** lấy lại thao tác vừa làm. Nếu trong
lúc đó người khác đã đổi cùng một mục, hệ thống nêu tên mục và cho bỏ riêng thay đổi ấy. Chuyển mục sang nơi khác không
làm tài liệu và testcase mất liên kết.

**Lịch sử**: xem một phiên bản cũ, so sánh hai phiên bản bất kỳ, hoặc **Quay về** (cần quyền rollback) để tạo phiên bản
mới giống phiên bản cũ.

**Khi xoá**, hộp xác nhận nêu số mục, tài liệu và test case bị ảnh hưởng. Enter và Esc không bao giờ xoá; việc lớn
(module có mục bên trong, tài liệu đã duyệt, từ 10 mục, quay về phiên bản cũ) phải gõ `XOA`.

**Quyền thêm, sửa, xoá** được cấp riêng cho từng loại: module / chức năng, nguồn, import, mục trong kho, tài liệu,
góp ý (Admin › Phân quyền, nhóm *DocStudio*). Không có quyền thì nút tương ứng không hiện. Góp ý của mình thì mình
sửa và xoá được.

**3. Sinh tài liệu** (tab *Tài liệu*)
- **BRD**: chọn module / chức năng (bỏ trống là cả kho). AI viết đúng khung mẫu (Mục đích, Phạm vi, Luồng,
  User story, GUI, Acceptance Criteria, Quy tắc Rx, Câu hỏi mở). Mục mẫu bị thiếu hiện cảnh báo. Tải Word
  (.docx) hoặc Markdown.
  Mở tài liệu và bấm **Chỉnh sửa** để sửa nội dung cạnh phần xem trước, rồi **Lưu nháp** (Ctrl+S) bao nhiêu lần cũng
  được. Sửa xong thì **Gửi duyệt**. SRS và biên bản nghiệm thu cũng vậy.
- **SRS**: từ một BRD hoặc từ kho (chức năng, phi chức năng, API, dữ liệu, ràng buộc). Tải Word.
- **Test case**: từ phạm vi kho, có thể kèm BRD / SRS. Mỗi ca có loại (Functional, Negative, Boundary,
  UI/UX, Security, Performance), mức ưu tiên, bước, kết quả mong đợi và **Rx / AC** nó kiểm. Tải Excel / CSV.
  Sau khi duyệt, bấm **Đưa vào Testcase** để tạo một bộ testcase mới trong module Testcase: mỗi ca có tag
  loại và `rx:<mã>`, ở trạng thái *Đã duyệt* nếu bạn có quyền duyệt testcase, không thì *Chờ duyệt*.
  Khi dùng AI, chọn được kỹ thuật thiết kế, loại test case, số tối thiểu cho mỗi quy tắc và ngôn ngữ. Trước khi tạo, màn
  hình cho biết sẽ phủ bao nhiêu quy tắc và quy tắc nào còn thiếu nội dung.
- **Tài liệu đã sinh**: tìm theo tên hoặc số; lọc theo loại, chức năng, người tạo, *Cần sinh lại*. Tick nhiều tài liệu để gửi duyệt,
  tải về một file zip hoặc xoá cùng lúc. Địa chỉ trang giữ tài liệu đang mở, copy gửi cho nhau được.
- **Sinh testcase ngay trong module Testcase**: ở một bộ testcase, *Sinh testcase bằng AI* có phần **DocStudio** để
  chọn BRD, SRS (cả bài hoặc từng mục) và module / chức năng của kho làm nguồn, tối đa 5 nguồn mỗi lần. Mỗi
  testcase thêm vào bộ có dòng **Tài liệu nguồn**, bấm để mở đúng tài liệu. Khi nguồn đổi, testcase hiện
  *Cần rà soát*: xem lại, sửa nếu cần rồi bấm **Đã rà soát**.
- **Script automation**: chọn một bộ test case **đã duyệt** và một repo automation. CodePulse chạy command
  `.claude` của team trên repo đó (đưa test case và yêu cầu vào thư mục `.codepulse/docstudio/`). Script
  command viết trong thư mục đích hiện ở tài liệu để xem. Người duyệt bấm **Duyệt** rồi **Tạo MR**: script
  lên một nhánh mới `docstudio/…` và có Merge / Pull Request về nhánh đích. Nhánh đích không bao giờ bị ghi
  thẳng.

Mọi tài liệu sinh ra là **Nháp**. Soạn xong bấm **Gửi duyệt** và chọn người duyệt; người đó nhận thông báo, quá 2 ngày
làm việc thì được nhắc lại. Người tạo, sửa hoặc gửi tài liệu không tự duyệt được, trừ khi dự án cho phép (tab *Cấu hình*
› *Duyệt tài liệu*). Khung **Cần xử lý trước khi duyệt** nêu việc còn thiếu: cần sinh lại, chỗ "cần bổ sung", ca thiếu
bước hoặc kết quả, quy tắc chưa có ca, nhận xét chưa xử lý. Người duyệt vẫn duyệt được nếu ghi lý do; lý do vào nhật ký.

**Nhờ AI** trên bản nháp của bộ test case: chọn *Gợi ý ca còn thiếu*, *Rà ca trùng hoặc mơ hồ* hoặc *Viết lại bước cho rõ*. AI chỉ
đưa đề xuất; bạn xem trước / sau rồi tick và bấm **Chấp nhận** hoặc **Bỏ qua**. Khi quy tắc trong kho đổi, nút **Viết lại ca bị ảnh
hưởng** chỉ làm lại các ca dựa trên quy tắc đó; ca bạn đã sửa tay được giữ và hiện *Cần xem lại*.

**Câu hỏi mở** liệt kê mọi chỗ *cần bổ sung*. Giao cho người trong dự án (người đó nhận thông báo), tạo task nếu cần; câu trả lời được
điền thẳng vào tài liệu.

Tài liệu có nhãn *Cần sinh lại* mà nội dung vẫn đúng, hoặc bạn đã sửa cho đúng, thì bấm **Đã đối chiếu với kho** để gỡ nhãn.

Muốn sửa tài liệu đã duyệt thì bấm **Mở bản sửa đổi**. Bản đã duyệt vẫn được dùng cho tới khi bản sửa đổi được duyệt.
**Sinh lại** tạo một bản mới từ kho hiện hành; bản cũ vẫn giữ để so.

**Soạn test case**: mở bộ test case, bấm vào một ca để sửa ngay tại chỗ: tiêu đề, loại, ưu tiên, dữ liệu, từng bước và
quy tắc được kiểm. Nội dung tự lưu sau khi ngừng gõ. Có thêm ca, nhân bản, kéo đổi thứ tự, tick nhiều ca để đổi loại /
ưu tiên hoặc bỏ; **Hoàn tác** (Ctrl+Z) lấy lại thao tác vừa làm. Lọc được ca thiếu bước, còn câu hỏi mở, cần xử lý hoặc
đã sửa tay. Phím tắt xem ở nút **?** trên thanh đầu trang.

**Rà soát từng ca**: người duyệt chọn *Đạt*, *Cần sửa* hoặc *Nên bỏ* và ghi nhận xét cho cả ca hoặc một bước. Người soạn
lọc *Cần xử lý*, sửa ca rồi bấm **Đánh dấu đã xử lý**.

**4. Truy vết** (tab *Truy vết*): mỗi mục nghiệp vụ có những BRD, SRS, test case, script nào dựa vào, kết quả chạy gần
nhất và bug đang mở. Số ở chức năng và module gồm cả các mục bên trong. Bấm một ô để xem từng tài liệu và ca; ô trống có nút
**Sinh**. Lọc theo module, loại mục hoặc tình trạng (chưa có test case, cần sinh lại…), rồi **Tải Excel** đúng những dòng đang xem.
Khi một mục đổi hoặc bị bỏ khỏi kho, mọi tài liệu dựa vào nó hiện **Cần sinh lại**.

**5. Tổng quan** (tab mở đầu tiên): việc đang chờ bạn, độ phủ test case, chỗ còn thiếu và hoạt động 7 ngày qua. Bấm vào một
số để mở đúng danh sách đó.

Giới hạn: mỗi người 20 lần chạy AI mỗi ngày (import và sinh tài liệu), 3 việc cùng lúc, tối đa 300 mục một
lần import. Chi phí tính vào ngân sách LLM chung của tháng.

## 4. Bot Telegram (nếu dự án của bạn có)

- Liên kết một lần: **Của tôi → Telegram → Tạo mã liên kết**, gửi `/link MÃ` cho bot. Gõ `/whoami` để kiểm tra.
- Ra lệnh trong chat riêng hoặc nhóm team:
  - `/review mr 123 api` – review MR !123 của repo api (dán link MR cũng được).
  - `/review commit a1b2c3d` – review một commit.
  - `/review last` / `/review lastmr` – commit / MR gần nhất của bạn.
  - Lead: `/review today an@company.vn binh@company.vn` (commit hôm nay của các bạn đó), `/review open` (MR đang mở chưa review), `/review last @username`.
  - `/status`, `/critical`, `/score` – xem nhanh review gần đây, lỗi nghiêm trọng đang mở, điểm kỳ gần nhất.
  - `/report user=tamtd time=04-2026,10-2026` – báo cáo review theo khoảng thời gian (bỏ `time` = tháng này; `time=04-2026`, `time=15-04-2026..30-06-2026`, `time=q2-2026`, `time=7d`, `time=lastmonth` đều được; `user=all` cho cả team).
  - Người quản lý dự án/admin: thêm `again=1` vào lệnh `/review` để review lại mục đã review (mặc định không review lại).
- Khi review xong, bot trả về cùng chat: điểm, số finding theo mức độ và link xem chi tiết trên dashboard.
- Quyền giống dashboard: bạn chỉ review được việc của mình; lead review được người trong team mình.

Cú pháp mới của lệnh review (dạng cũ vẫn dùng được):

```
/review type=mr id=412 repo=global-api      MR !412 của repo …global-api
/review type=commit user=tamtd              commit gần nhất của tamtd
/review type=commit user=tamtd range=7d     commit 7 ngày qua của tamtd
/review type=mr user=an                     MR gần nhất của An (bỏ user = của bạn)
```
Repo và người viết tắt được; bot tự chọn, còn mơ hồ thì hỏi lại.

Trên điện thoại chỉ cần gõ `/review` rồi bấm nút: chọn Commit gần đây hoặc MR đang mở, chọn repo (nếu dự án có nhiều), chọn **của ai** (Mọi người hoặc một người bạn được review), bot đưa danh sách, bạn tick các mục muốn review rồi bấm **Review đã chọn**. Nút **👤 Người** trong danh sách cho lọc lại. Mục đã review hiện ✅ kèm kết quả, mục đang chạy hiện ⏳, mục ngoài quyền của bạn hiện 🚫. Không cần mở GitLab để lấy số MR hay mã commit.

## 5. Đọc các chỉ số

| Chỉ số | Ý nghĩa |
|---|---|
| Điểm review | 100 trừ phần phạt theo mức độ × độ tin cậy, chia theo kích thước MR (mỗi 200 dòng) |
| Điểm TB | Trung bình có trọng số theo số dòng đã review |
| Mật độ lỗi | Phần phạt trên mỗi 100 dòng thay đổi |
| Fix rate | Tỉ lệ lỗi critical/high biến mất ở lần review sau của cùng MR |
| Quality Index | 50% điểm TB + 20% (mật độ lỗi thấp) + 15% build thành công + 15% fix rate; phần không có dữ liệu được bỏ qua |

## 6a. Hồ sơ tháng cho 1:1

Trang thành viên → **Hồ sơ tháng (1:1)**. Chỉ **bạn, lead trực tiếp của bạn và admin** xem được; quản lý dự án và HR không xem. Hồ sơ **không có điểm** và không dùng làm căn cứ lương thưởng: nó giúp buổi 1:1 bắt đầu từ việc thật.

1. Đầu tháng hệ thống tạo nháp cho tháng trước: MR bạn đã merge (đáng chú ý trước), MR của đồng đội bạn đã review, lỗi critical/high đã được kiểm chứng trên việc của bạn, MR phải chờ review lâu bất thường.
2. **Bạn** bổ sung việc ngoài Git (sự cố, thiết kế, hướng dẫn đồng đội…) và tự nhận xét, rồi bấm **Gửi cho lead**. Số liệu được chốt lúc gửi.
3. **Lead** đọc, viết nhận xét có dẫn chứng, có thể **Trả lại** để bạn bổ sung, rồi bấm **Đã xem**.
4. Trong **1:1** hai bên ghi **Mục tiêu tháng sau**; lead **Chốt**. Sau đó bạn vẫn ghi được phản hồi của mình.

Lead có thể bấm **Tạo bản nháp** (AI) sau khi hồ sơ được gửi: bản nháp chỉ dùng số liệu đã chốt (không gửi mã nguồn), mỗi câu dẫn tới MR/lỗi/bằng chứng; chỉ lead thấy, phải sửa và bấm **Dùng làm nhận xét** mới thành nhận xét.

Ghi chú và bằng chứng bổ sung được xoá sau 24 tháng, chỉ giữ trạng thái.

## 6. Luồng làm việc (Insights): đo gì và không đo gì

Menu **Luồng làm việc** (chỉ hiện với **lead trở lên**: lead, manager, quản lý dự án, admin) cho thấy công việc chảy qua team thế nào. Thành viên xem số liệu của mình ở trang *Của tôi* và *Hồ sơ tháng*. Đây là chỉ số **của dự án/repo** để cải thiện quy trình (đặt SLA review, tách MR nhỏ, giảm phụ thuộc một người), **không** dùng để chấm điểm hay xếp hạng ai. Không có điểm tổng cho từng người.

| Chỉ số | Cách tính | Ai "cầm bóng" |
|---|---|---|
| Viết code | Commit đầu tiên → mở MR | Tác giả |
| Chờ review | MR sẵn sàng (hết draft) → phản hồi đầu tiên của người khác (comment hoặc approve) | Reviewer / team |
| Review → merge | Phản hồi đầu tiên → merge | Tác giả + reviewer |
| Merge không review | MR merge khi chưa có ai khác phản hồi | Quy trình |
| Cỡ MR | Dòng thay đổi (bỏ file lock, vendor…); XL ≥ 1000 dòng là khó review kỹ, không phải lỗi của ai | — |
| Tải review | Mỗi người review bao nhiêu MR (không đếm số comment, không chấm comment hay dở) | Team |
| Rủi ro tri thức | Thành phần nào chỉ một người nắm (bus factor 1), người nắm đã vắng, hoặc người nắm là account chưa gắn người; là rủi ro của team. Thành phần được nhận từ **cấu trúc repo**: module build (pom.xml, package.json…), package tính năng, hoặc tên file khi mã tổ chức theo tầng (WalletController, WalletService → Wallet). Test đi cùng mã nó kiểm tra; mã sinh ra, thư viện, lockfile bị bỏ. Phần nắm tính theo số lần chạm file, giảm một nửa sau mỗi 90 ngày; commit hàng loạt (import, đổi tên, format) chỉ tính một lần. Kết quả hiện dạng **cây** Repo › Module › Thành phần › Package con. Mỗi rủi ro chỉ tính **một** cảnh báo, ở cấp cao nhất nó đúng: nếu cả repo phụ thuộc một người thì chỉ có một cảnh báo ở repo, các cấp dưới cùng người đó ghi *thừa hưởng*. Cấp dưới do người khác nắm thì là cảnh báo riêng. Package con chỉ để tham khảo; repo chỉ có 1–2 người đóng góp thì chỉ cảnh báo ở cấp repo. Thẻ con **Cảnh báo** liệt kê đường dẫn đầy đủ và lý do, **Cây thành phần** cho mở từng cấp. Thẻ con **Cấu trúc repo** cho xem repo được chia thế nào; admin có thể bấm **Phân tích cấu trúc bằng AI** để gom thành thành phần nghiệp vụ (AI chỉ đọc đường dẫn, không đọc mã nguồn) | Team |
| Triển khai (DORA) | Số lần deploy production, lead time (commit đầu → lên production), tỉ lệ thay đổi lỗi (deploy hỏng + bị rollback), thời gian khôi phục. Production = môi trường tier production của GitLab, hoặc tên production/prod; admin đặt riêng cho repo ở tab này. Sự cố = issue GitLab loại incident hoặc có nhãn `incident`: số sự cố / deploy và thời gian khôi phục (mở → đóng) | Team |

- Thời gian tính theo lịch (cả cuối tuần), dùng **trung vị** và p75; ít hơn 5 MR trong kỳ thì không hiện trung vị.
- Comment tóm tắt do CodePulse đăng lên MR không được tính là review.
- Mọi con số bấm xuống được danh sách MR tạo nên nó. Tên người chỉ hiện với ai được xem việc của người đó (bản thân, lead, quản lý dự án, admin); người khác thấy "Một thành viên".
- Khi dữ liệu sync cũ hoặc quá ít, trang hiện cảnh báo thay vì đưa số trông như chắc chắn.

Câu hỏi về cách tính hoặc dữ liệu của bạn: liên hệ admin CodePulse của công ty.
