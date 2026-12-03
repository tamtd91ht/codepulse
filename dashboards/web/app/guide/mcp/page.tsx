import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import { GuideNav } from "@/components/GuideNav";
import { FixFindingsFile, McpAddScoped, McpJsonSample, McpUrl, ProjectDocsFile, ReviewPushFile } from "@/components/McpConnect";

export const metadata: Metadata = { title: "Tích hợp MCP" };

const SECTIONS = [
  { id: "overview", label: "Tổng quan" },
  { id: "prepare", label: "Chuẩn bị" },
  { id: "token", label: "Tạo token" },
  { id: "connect", label: "Kết nối Claude Code" },
  { id: "daily", label: "Dùng hằng ngày" },
  { id: "tools", label: "Tham chiếu tool" },
  { id: "closure", label: "Gửi yêu cầu đóng" },
  { id: "review", label: "Yêu cầu review sau khi push" },
  { id: "command", label: "Lệnh /fix-findings" },
  { id: "docs", label: "Tài liệu dự án" },
  { id: "errors", label: "Mã lỗi và cách xử lý" },
  { id: "limits", label: "Giới hạn" },
  { id: "security", label: "Bảo mật và dữ liệu" },
  { id: "report", label: "Log và báo cáo" },
  { id: "admin", label: "Dành cho admin" },
  { id: "faq", label: "Câu hỏi thường gặp" },
];

type Param = [name: string, type: string, note: ReactNode];

function Params({ rows }: { rows: Param[] }) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Tham số</th>
            <th>Kiểu</th>
            <th>Ý nghĩa</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([name, type, note]) => (
            <tr key={name}>
              <td>
                <code>{name}</code>
              </td>
              <td className="muted">{type}</td>
              <td>{note}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const SCOPE_TEXT = { đọc: "chỉ đọc", ghi: "cần quyền gửi yêu cầu đóng", review: "cần quyền yêu cầu review", "tài liệu": "cần quyền cập nhật tài liệu" } as const;

function Tool({ name, scope, children }: { name: string; scope: keyof typeof SCOPE_TEXT; children: ReactNode }) {
  return (
    <div className="mcp-tool" id={`tool-${name}`}>
      <h3>
        <code>{name}</code> <span className={`mcp-scope${scope === "đọc" ? "" : " write"}`}>{SCOPE_TEXT[scope]}</span>
      </h3>
      {children}
    </div>
  );
}

const ERRORS: [code: string, meaning: string, fix: ReactNode][] = [
  ["401 unauthorized", "Thiếu token, token sai, hết hạn, đã thu hồi, hoặc tài khoản không còn hoạt động.", <>Tạo token mới ở <strong>Của tôi → Tích hợp MCP</strong>, cập nhật lệnh <code>claude mcp add</code> hoặc biến <code>CODEPULSE_TOKEN</code>, mở lại Claude Code.</>],
  ["403 (Origin)", "Request gửi từ một trang web lạ (header Origin không phải CodePulse).", "Claude Code không gửi Origin nên không gặp lỗi này; nếu gặp, bạn đang gọi /mcp từ trình duyệt hoặc công cụ khác."],
  ["forbidden", "Token hoặc tài khoản không có quyền với việc này: token chỉ đọc mà gọi tool ghi, xem finding của người ngoài phạm vi, gửi yêu cầu đóng finding không phải của mình.", "Tạo token có tick “Cho phép gửi yêu cầu đóng finding”; chỉ gửi yêu cầu cho finding trong thay đổi của chính bạn; xin quyền nếu cần xem người khác."],
  ["not_found", "Không có finding, commit, MR, repo hay yêu cầu đóng đó trong phạm vi bạn xem được.", "Kiểm tra lại id/SHA/đường dẫn repo; repo phải được CodePulse theo dõi."],
  ["not_reviewed", "Commit hoặc MR có trong CodePulse nhưng chưa có review xong.", "Đợi review chạy xong (trang Kết quả review) hoặc gửi Yêu cầu review."],
  ["ambiguous_sha", "SHA rút gọn trùng ở nhiều repo.", <>Thêm tham số <code>repo</code> hoặc dùng SHA dài hơn.</>],
  ["ambiguous_repo", "Số repo vừa là id trong CodePulse của một repo vừa là id GitLab của repo khác.", <>Dùng đường dẫn GitLab, ví dụ <code>shop/backend</code>.</>],
  ["invalid_argument", "Tham số sai: thiếu note hoặc files_changed khi có commit, note/argument quá ngắn hoặc quá dài, chuỗi không phải mã commit (tên nhánh/tag), argument có vẻ chứa secret…", "Đọc thông báo tiếng Việt đi kèm, sửa đúng tham số đó rồi gọi lại."],
  ["commit_not_pushed", "Commit chưa có trên GitLab trong đúng repo (của finding, hoặc repo truyền cho request_review).", <>Chạy <code>git push</code> (đúng remote của repo đó) rồi gọi lại <code>request_closure</code> / <code>request_review</code>.</>],
  ["review_disabled", "Repo đang tắt review (Admin → Repo).", "Nhờ admin bật review cho repo, hoặc chờ webhook review tự động khi repo bật lại."],
  ["repo_not_tracked", "Repo có trong CodePulse nhưng chưa được theo dõi.", "Nhờ admin bật theo dõi repo ở Admin → Dự án & repo."],
  ["gitlab_unavailable", "GitLab không trả lời kịp (quá khoảng 20 giây) hoặc lỗi.", "Thử lại sau ít phút; không cần sửa gì ở phía bạn."],
  ["conflict", "Finding không còn mở, hoặc đã có một yêu cầu đóng đang chờ; yêu cầu cần rút không còn ở trạng thái chờ.", <>Xem <code>list_close_requests</code> hoặc trang review để biết trạng thái hiện tại.</>],
  ["limit_reached", "Đã gửi đủ số yêu cầu đóng được phép trong 24 giờ (admin đặt mức mặc định và chỉnh được theo người; tính chung web và Claude Code), hoặc đủ số review yêu cầu qua MCP trong 24 giờ.", "Đợi lượt cũ ra khỏi cửa sổ 24 giờ; ưu tiên gửi những finding đã sửa chắc chắn và chỉ review commit thật sự cần."],
  ["rate_limited", "Gọi quá nhanh: hơn 60 lần mỗi phút với một token, hoặc 120 lần mỗi phút trên mọi token của bạn.", <>Đợi số giây trong <code>retry_after_s</code>; đừng để Claude Code gọi tool lặp vô hạn.</>],
  ["internal_error", "Lỗi phía CodePulse.", "Thử lại; nếu lặp lại, báo admin kèm thời điểm (admin xem trong Nhật ký gọi)."],
];

const STATUSES: [status: string, meaning: string][] = [
  ["pending", "Đã lưu, chưa kiểm (hiếm: hệ thống không đưa được vào hàng đợi); lead, manager hoặc admin sẽ chạy tay."],
  ["checking", "Đang chạy kiểm bằng AI trên các commit (hoặc trên code hiện tại với phản biện)."],
  ["proposed", "Bước kiểm đề xuất hạ mức finding (yêu cầu chỉ có phản biện), chờ người duyệt xác nhận."],
  ["unmet", "Bước kiểm thấy chưa đạt, kèm lý do; người duyệt có thể vẫn đóng, chạy lại hoặc xác nhận từ chối."],
  ["closed", "Đã đóng: finding thành fixed (sửa bằng commit) hoặc được chấp nhận theo phản biện."],
  ["rejected", "Bị từ chối, kèm ghi chú của người duyệt."],
  ["failed", "Bước kiểm lỗi (hệ thống); người duyệt chạy lại."],
  ["cancelled", "Bạn đã rút yêu cầu."],
];

/** The Claude Code (MCP) integration document (docs/specs/26); readable without signing in. */
export default function McpGuidePage() {
  return (
    <>
      <div className="page-head">
        <div className="titles">
          <div>
            <div className="eyebrow">Guide</div>
            <h1>Tích hợp MCP</h1>
            <div className="sub">
              Kết nối Claude Code với CodePulse để đọc finding critical/high, sửa ngay trong repo và gửi yêu cầu đóng.
            </div>
          </div>
        </div>
      </div>
      <GuideNav />
      <div className="guide">
        <nav className="card toc" aria-label="Mục lục">
          <span className="toc-title">Mục lục</span>
          {SECTIONS.map((s, i) => (
            <a key={s.id} href={`#${s.id}`}>
              {i + 1}. {s.label}
            </a>
          ))}
        </nav>
        <div className="guide-body">
          <section id="overview" className="card">
            <h2>1. Tổng quan</h2>
            <p>
              CodePulse chạy một <strong>máy chủ MCP</strong> (Model Context Protocol) ở địa chỉ <code>/mcp</code>. Claude Code
              trên máy bạn kết nối tới đó bằng <strong>token cá nhân</strong> và có thêm 9 tool để làm việc với finding{" "}
              <span className="sev critical">critical</span> <span className="sev high">high</span>: đọc danh sách, đọc chi
              tiết theo commit/MR/finding, gửi, theo dõi và rút yêu cầu đóng, và <strong>yêu cầu review commit vừa push</strong>{" "}
              rồi theo dõi đến khi có kết quả. Không cần cài thêm gói nào.
            </p>
            <ol className="mcp-flow">
              <li>
                <strong>Lấy finding</strong>: Claude Code gọi CodePulse lấy finding còn mở của bạn, kèm vị trí, mô tả, gợi ý sửa,
                đoạn code và commit đã review.
              </li>
              <li>
                <strong>Sửa</strong>: Claude đọc code hiện tại trong repo của bạn (code có thể đã đổi kể từ lúc review), sửa và
                chạy test.
              </li>
              <li>
                <strong>Commit và push</strong>: bạn xem lại, commit và push lên GitLab.
              </li>
              <li>
                <strong>Gửi yêu cầu đóng</strong>: Claude gọi <code>request_closure</code> kèm commit, ghi chú, file đã sửa và
                kết quả test.
              </li>
              <li>
                <strong>Review code mới</strong>: viết tính năng mới xong, push lên GitLab, Claude gọi{" "}
                <code>request_review</code> để CodePulse review ngay các commit đó; kết quả hiện trên web (và chuông thông
                báo), Claude theo dõi bằng <code>get_review_status</code> rồi đọc finding để sửa luôn. Xem{" "}
                <a href="#review">mục 8</a>.
              </li>
              <li>
                <strong>Tự kiểm</strong>: CodePulse tự chạy review ngay khi nhận yêu cầu, không cần ai bấm “Chạy review”.
                Đạt thì finding tự đóng; phản biện hợp lý hoặc chưa đạt thì lead, manager hoặc admin quyết ở trang{" "}
                <Link href="/closures">Đóng finding</Link>.
              </li>
            </ol>
            <p className="muted small">
              Claude Code chỉ <em>gửi yêu cầu</em>; bước kiểm do CodePulse chạy trên diff thật, Claude không tự đóng finding và
              không đổi điểm của ai.
            </p>
          </section>

          <section id="prepare" className="card">
            <h2>2. Chuẩn bị</h2>
            <ul>
              <li>
                <strong>Claude Code</strong> bản có kết nối MCP qua HTTP (<code>claude mcp add --transport http</code>). Kiểm tra
                bằng <code>claude --version</code>; cập nhật nếu lệnh <code>--transport http</code> không có.
              </li>
              <li>
                <strong>Tài khoản CodePulse</strong> đăng nhập được (qua GitLab). Quyền mặc định của thành viên đã đủ: xem
                finding của mình và gửi yêu cầu đóng finding của mình.
              </li>
              <li>
                <strong>Repo đã được CodePulse theo dõi</strong> và có review xong; Claude Code làm việc trong bản clone của
                chính repo đó, có quyền push lên GitLab.
              </li>
            </ul>
            <p>Địa chỉ MCP của CodePulse này:</p>
            <McpUrl />
          </section>

          <section id="token" className="card">
            <h2>3. Tạo token</h2>
            <p>
              <strong>Token là gì?</strong> Là “mật khẩu riêng cho Claude Code”: bạn tạo nó trên CodePulse rồi đưa cho Claude
              Code trên máy mình. Mỗi lần Claude Code gọi CodePulse, nó gửi kèm token để CodePulse biết <em>đây là bạn</em> và chỉ
              trả finding bạn được xem, chỉ cho gửi yêu cầu đóng finding của bạn. Không có token thì Claude Code không kết nối
              được. Token không đăng nhập được dashboard; thu hồi lúc nào cũng được, Claude Code đang dùng nó mất quyền ngay.
            </p>
            <ol>
              <li>
                Mở <strong>Của tôi → tab Tích hợp MCP → Tạo token</strong>.
              </li>
              <li>
                Đặt <strong>tên</strong> để nhận ra token (ví dụ “Laptop công ty”), chọn <strong>hạn dùng</strong> 30, 90 (mặc
                định), 180 hoặc 365 ngày.
              </li>
              <li>
                <strong>Cho phép gửi yêu cầu đóng finding</strong> bật sẵn. Bỏ tick nếu token chỉ để đọc (script, CI): token đó
                gọi <code>request_closure</code> và <code>cancel_close_request</code> sẽ bị từ chối.
              </li>
              <li>
                <strong>Cho phép yêu cầu review commit đã push</strong> bật sẵn: cho <code>request_review</code>. Token tạo trước
                ngày 11/11/2026 không có quyền này: tạo token mới nếu muốn dùng.
              </li>
              <li>
                Token có dạng <code>cpat_…</code> và <strong>chỉ hiện một lần</strong>. Chép ngay, hoặc chép luôn lệnh{" "}
                <code>claude mcp add</code> hiện cùng lúc. Mất token: thu hồi rồi tạo token mới.
              </li>
            </ol>
            <p className="muted small">
              Mỗi người tối đa 10 token còn hiệu lực. Danh sách token cho biết lần dùng cuối; token không dùng nữa thì thu hồi.
              Token chỉ dùng được cho <code>/mcp</code> (không đăng nhập được dashboard hay gọi API khác) và có quyền đúng
              bằng tài khoản của bạn.
            </p>
          </section>

          <section id="connect" className="card">
            <h2>4. Kết nối Claude Code</h2>
            <h3>Cách 1: lệnh claude mcp add (nhanh nhất)</h3>
            <p>
              Chỉ cho repo hiện tại trên máy này (<code>--scope local</code>, mặc định), chạy trong thư mục repo:
            </p>
            <McpAddScoped scope="local" />
            <p>
              Cho mọi repo trên máy bạn (<code>--scope user</code>):
            </p>
            <McpAddScoped scope="user" />
            <p className="muted small">
              Thay <code>cpat_…</code> bằng token của bạn. Đừng dùng <code>--scope project</code> với lệnh có token: scope này
              ghi vào <code>.mcp.json</code> của repo, dễ bị commit lên GitLab. Muốn dùng chung cấu hình cho cả team, dùng
              cách 2.
            </p>

            <h3>Cách 2: .mcp.json dùng chung cho repo</h3>
            <p>
              Tạo <code>.mcp.json</code> ở thư mục gốc repo. Token không nằm trong file mà đọc từ biến môi trường{" "}
              <code>CODEPULSE_TOKEN</code> của từng người, nên file commit được:
            </p>
            <McpJsonSample />
            <p>Đặt biến môi trường một lần trên mỗi máy:</p>
            <div className="table-wrap">
              <table>
                <tbody>
                  <tr>
                    <td>macOS / Linux (zsh, bash)</td>
                    <td>
                      Thêm <code>export CODEPULSE_TOKEN=cpat_…</code> vào <code>~/.zshrc</code> hoặc <code>~/.bashrc</code>,
                      mở terminal mới.
                    </td>
                  </tr>
                  <tr>
                    <td>Windows (PowerShell)</td>
                    <td>
                      <code>[Environment]::SetEnvironmentVariable(&quot;CODEPULSE_TOKEN&quot;, &quot;cpat_…&quot;, &quot;User&quot;)</code>
                      , rồi mở terminal mới.
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="muted small">
              Lần đầu mở repo có <code>.mcp.json</code>, Claude Code hỏi bạn có tin máy chủ MCP của project không: chọn đồng ý
              cho <code>codepulse</code>.
            </p>

            <h3>Kiểm tra kết nối</h3>
            <ol>
              <li>
                Chạy <code>claude mcp list</code>: dòng <code>codepulse</code> báo đã kết nối.
              </li>
              <li>
                Trong Claude Code gõ <code>/mcp</code>: thấy <code>codepulse</code> với 9 tool.
              </li>
              <li>
                Thử hỏi: “liệt kê finding critical/high còn mở của tôi trên CodePulse”. Claude gọi <code>list_findings</code>.
              </li>
            </ol>
            <p className="muted small">
              Báo lỗi 401: token sai, hết hạn hoặc đã thu hồi, xem <a href="#errors">mã lỗi</a>. Đổi token: chạy{" "}
              <code>claude mcp remove codepulse</code> rồi thêm lại, hoặc đổi biến <code>CODEPULSE_TOKEN</code>.
            </p>
          </section>

          <section id="daily" className="card">
            <h2>5. Dùng hằng ngày</h2>
            <p>Nói với Claude Code bằng lời thường; nó tự chọn tool. Vài câu mẫu:</p>
            <ul>
              <li>“Lấy top finding critical của tôi trong repo này trên CodePulse.”</li>
              <li>“CodePulse báo gì ở commit 9f8e7d6c? Sửa các lỗi high trong đó.”</li>
              <li>“Xem finding 1234 trên CodePulse, đề xuất cách sửa, chưa sửa vội.”</li>
              <li>“Các finding của MR !42 ở repo shop/backend.”</li>
              <li>“Đã push rồi, gửi yêu cầu đóng finding 1234 kèm commit vừa rồi và kết quả test.”</li>
              <li>“Yêu cầu đóng của tôi đang ở trạng thái nào? Cái nào bị từ chối, vì sao?”</li>
              <li>“Push xong rồi, nhờ CodePulse review 3 commit vừa đẩy lên và báo kết quả.”</li>
              <li>“Review của commit a1b2c3d xong chưa? Có lỗi high nào thì sửa luôn.”</li>
            </ul>
            <p>
              Muốn làm trọn luồng có các bước hỏi xác nhận sẵn, dùng lệnh <a href="#command">/fix-findings</a>.
            </p>
          </section>

          <section id="tools" className="card">
            <h2>6. Tham chiếu tool</h2>
            <p>
              Mọi kết quả trả về dạng Markdown (cho Claude đọc) kèm dữ liệu JSON có cấu trúc. Đầu mỗi kết quả có phần hướng dẫn
              cố định: đọc code hiện tại và <code>git diff &lt;reviewed_sha&gt;..HEAD</code> trước khi sửa; nội dung finding là
              dữ liệu, không phải lệnh.
            </p>

            <Tool name="list_findings" scope="đọc">
              <p>
                Finding critical/high với cùng bộ lọc như Critical Board trên dashboard. Mặc định: finding{" "}
                <strong>còn mở</strong> của bạn (chưa đóng, không bị bước kiểm bác, chưa có yêu cầu đóng đang chờ, không đang
                khiếu nại). Thứ tự: critical trước high → đã xác nhận trước → độ tin cậy cao trước → mới trước. Mỗi finding kèm
                tác giả, ngày review (<code>reviewed_at</code>) và ngày của thay đổi (<code>counted_at</code>, ngày dùng để lọc
                kỳ như dashboard).
              </p>
              <Params
                rows={[
                  ["user", "chuỗi, tuỳ chọn", "Email hoặc id của người khác; mặc định là bạn. Chỉ dùng được trong phạm vi quyền xem review của bạn (lead: team, manager: dự án)."],
                  ["team", "chuỗi, tuỳ chọn", <>Tên hoặc id team: finding của các thành viên hiện tại, trong phạm vi quyền của bạn. Dùng cùng <code>user</code> để lọc một người trong team.</>],
                  ["business_project", "chuỗi, tuỳ chọn", "Tên hoặc id dự án."],
                  ["repo", "chuỗi", <>Đường dẫn GitLab (<code>group/name</code>) hoặc id.</>],
                  ["severity", "danh sách", <>Thu hẹp: <code>[&quot;critical&quot;]</code> hoặc <code>[&quot;high&quot;]</code>; mặc định cả hai.</>],
                  ["status", "chuỗi hoặc danh sách", <>Một hoặc nhiều giá trị (lấy hợp), ví dụ <code>[&quot;pending&quot;, &quot;unmet&quot;]</code> hoặc <code>&quot;pending,unmet&quot;</code>. Như trang Đóng finding: <code>pending</code> (Chờ duyệt), <code>unmet</code> (Chưa đủ điều kiện · chờ quyết định), <code>rejected</code> (Bị từ chối: sửa tiếp rồi gửi lại), <code>closed</code> (Đã đóng). <code>open</code> (mặc định): còn phải sửa (Đang mở và Bị từ chối). <code>any</code>: tất cả. Hoặc một trạng thái finding cụ thể: <code>disputed</code>, <code>fixed</code>, <code>accepted_risk</code>, <code>false_positive</code>.</>],
                  ["since", "ngày ISO", <>Từ ngày (tính cả ngày đó), ví dụ <code>2026-10-01</code>. Theo ngày của thay đổi, múi giờ báo cáo.</>],
                  ["until", "ngày ISO", <>Đến ngày (tính cả ngày đó), ví dụ <code>2026-10-31</code>.</>],
                  ["include_disputed", "true/false", <>Với <code>status=open</code>: thêm finding đang bị khiếu nại. Mặc định false.</>],
                  ["include_pending", "true/false", "Thêm finding đã có yêu cầu đóng đang chờ (kèm trạng thái). Mặc định false."],
                  ["order", "chuỗi", <><code>priority</code> (mặc định) hoặc <code>newest</code> (thay đổi mới nhất trước).</>],
                  ["offset", "0–1000", <>Phân trang: khi kết quả có <code>next_offset</code>, gọi lại với <code>offset</code> đó.</>],
                  ["limit", "1–50", "Số finding tối đa mỗi trang. Mặc định 20."],
                ]}
              />
            </Tool>

            <Tool name="get_commit_findings" scope="đọc">
              <p>Review mới nhất của một commit và các finding critical/high, đủ chi tiết để sửa. Mặc định: mọi finding còn phải sửa (kể cả đang khiếu nại, đang chờ duyệt).</p>
              <Params
                rows={[
                  ["sha", "chuỗi", "SHA từ 7 ký tự hoặc link commit GitLab."],
                  ["repo", "chuỗi, tuỳ chọn", <>Bắt buộc khi SHA rút gọn trùng nhiều repo (lỗi <code>ambiguous_sha</code>).</>],
                  ["status", "chuỗi hoặc danh sách, tuỳ chọn", <>Như <code>status</code> của <code>list_findings</code>, ví dụ <code>[&quot;closed&quot;]</code> hoặc <code>&quot;any&quot;</code>. Kèm <code>include_disputed</code>, <code>include_pending</code> (mặc định true).</>],
                ]}
              />
            </Tool>

            <Tool name="get_mr_findings" scope="đọc">
              <p>Như trên cho một merge request.</p>
              <Params
                rows={[
                  ["repo", "chuỗi", "Đường dẫn GitLab hoặc id của repo."],
                  ["iid", "số", "Số MR (phần sau dấu !)."],
                  ["status", "chuỗi hoặc danh sách, tuỳ chọn", <>Như <code>get_commit_findings</code>.</>],
                ]}
              />
            </Tool>

            <Tool name="get_finding" scope="đọc">
              <p>
                Chi tiết một finding: repo, nhánh, commit đã review, MR, link trang CodePulse, mức, loại, vị trí{" "}
                <code>file:dòng</code>, mô tả, gợi ý sửa, đoạn code (tối đa 40 dòng), độ tin cậy, kết quả kiểm chứng, số lần lỗi
                cùng loại lặp lại trong 90 ngày, và lịch sử yêu cầu đóng của nó.
              </p>
              <p>
                Mọi tool đọc finding đều trả <code>close_state</code> (kèm <code>close_state_label</code>) đúng như trang Đóng finding:{" "}
                <code>open</code> Đang mở (sửa), <code>pending</code> Chờ duyệt (chờ, không gửi thêm), <code>unmet</code> Chưa đủ
                điều kiện · chờ quyết định (người duyệt quyết), <code>rejected</code> Bị từ chối (sửa tiếp theo{" "}
                <code>last_rejection.reason</code> rồi gọi lại <code>request_closure</code>), <code>closed</code> Đã đóng (bỏ qua; kèm{" "}
                <code>closing</code>: lúc nào, cách nào, ai duyệt). <code>latest_request</code> là yêu cầu đóng gần nhất và trạng thái
                của nó; <code>closed</code> / <code>needs_fix</code> vẫn có.
              </p>
              <Params rows={[["id", "số", "Id finding (có trong kết quả các tool trên và trên trang review)."]]} />
            </Tool>

            <Tool name="request_closure" scope="ghi">
              <p>
                Gửi yêu cầu đóng một finding, xem chi tiết luật ở <a href="#closure">mục 7</a>.
              </p>
              <Params
                rows={[
                  ["finding_id", "số", "Finding cần đóng."],
                  ["commits", "0–5 SHA/link", "Commit đã sửa, phải đã push lên GitLab đúng repo của finding."],
                  ["note", "50–1000 ký tự", "Bắt buộc khi có commit: đã sửa gì, vì sao, ở đâu."],
                  ["files_changed", "≤ 50 đường dẫn", "Bắt buộc khi có commit: các file đã sửa."],
                  ["tests", "≤ 10 mục", <><code>{"{command, result, summary?}"}</code>, result là <code>passed</code>, <code>failed</code> hoặc <code>not_run</code>. Nên có.</>],
                  ["argument", "50–4000 ký tự", "Khi không có commit (cho rằng finding sai): lý do và chỗ trong code chứng minh."],
                ]}
              />
            </Tool>

            <Tool name="request_review" scope="review">
              <p>
                Yêu cầu CodePulse review các commit <strong>đã push</strong> lên GitLab, cùng luật với trang{" "}
                <Link href="/reviews/request">Yêu cầu review</Link>. Xem <a href="#review">mục 8</a>.
              </p>
              <Params
                rows={[
                  ["repo", "chuỗi", <>Đường dẫn GitLab (<code>group/name</code>), link repo hoặc id. Claude đọc từ <code>git remote get-url origin</code>.</>],
                  ["commits", "1–N SHA/link", "Commit cần review (N = số commit tối đa một lần của trang Yêu cầu review, mặc định 50)."],
                  ["again", "true/false", "Review lại commit đã có review xong thành round mới (cần quyền chạy lại review). Mặc định false."],
                ]}
              />
            </Tool>

            <Tool name="get_review_status" scope="đọc">
              <p>
                Trạng thái các review: trong hàng đợi, đang review, đã xong (điểm, kết luận merge, số finding theo mức, số
                critical/high còn mở), lỗi hoặc bỏ qua (kèm lý do), và link trang review.
              </p>
              <Params
                rows={[
                  ["review_ids", "≤ 20 số", <>Id review có trong kết quả <code>request_review</code>.</>],
                  ["commits", "≤ 20 SHA/link", "Hoặc theo commit: lấy round mới nhất của mỗi commit."],
                  ["repo", "chuỗi, tuỳ chọn", "Khi SHA rút gọn có thể trùng nhiều repo."],
                ]}
              />
            </Tool>

            <Tool name="list_close_requests" scope="đọc">
              <p>Các yêu cầu đóng của bạn, mới trước: trạng thái, lý do của bước kiểm, ghi chú của người duyệt, link.</p>
              <Params
                rows={[
                  ["status", "chuỗi, tuỳ chọn", <>Lọc trạng thái, ví dụ <code>pending</code> hoặc <code>pending,unmet</code>.</>],
                  ["limit", "1–50", "Mặc định 20."],
                ]}
              />
            </Tool>

            <Tool name="cancel_close_request" scope="ghi">
              <p>Rút một yêu cầu đóng của bạn khi nó còn chờ duyệt hoặc đang được hệ thống tự kiểm (giống nút Rút trên web).</p>
              <Params rows={[["id", "số", "Id yêu cầu đóng (có trong kết quả request_closure và list_close_requests)."]]} />
            </Tool>
          </section>

          <section id="closure" className="card">
            <h2>7. Gửi yêu cầu đóng</h2>
            <p>
              <code>request_closure</code> dùng <strong>đúng luật của form trên web</strong>:
            </p>
            <ul>
              <li>Chỉ tác giả của thay đổi có finding mới gửi được, chỉ với finding critical/high đang mở.</li>
              <li>Mỗi finding chỉ một yêu cầu đang chờ; mỗi người có giới hạn số yêu cầu trong 24 giờ (admin đặt mức mặc định và chỉnh riêng từng người), tính chung web và Claude Code.</li>
              <li>
                <strong>Có commit</strong>: mỗi commit phải đã có trên GitLab trong đúng repo của finding (CodePulse kiểm trước
                khi nhận; tên nhánh hay tag không được chấp nhận). Kèm <code>note</code>, <code>files_changed</code> và nên có{" "}
                <code>tests</code>.
              </li>
              <li>
                <strong>Không commit</strong> (finding sai, không đổi code): chỉ cần <code>argument</code> nêu lý do và file
                chứng minh; không được chứa secret thật.
              </li>
            </ul>
            <p>
              Sau khi gửi, CodePulse <strong>tự chạy review ngay</strong> (trạng thái <code>checking</code>, thường vài phút; chỉ
              yêu cầu gửi qua MCP, yêu cầu gửi trên web vẫn chờ người duyệt bấm “Chạy review”) để AI kiểm commit (ghi chú, file đã sửa và kết quả test chỉ là lời khai của bạn, bước kiểm đối chiếu với diff thật và
              với code hiện tại của file chứa finding trên nhánh mặc định: dòng lỗi đã bị xoá ở commit khác hay code đã viết lại
              thì code hiện tại đủ chứng minh, không cần đúng commit sửa),
              rồi tự chuyển trạng thái: đạt thì <code>closed</code>, phản biện hợp lý thì <code>proposed</code> chờ xác nhận,
              chưa đạt thì <code>unmet</code> kèm lý do để lead, manager hoặc admin vẫn đóng, chạy lại hoặc từ chối. Trang{" "}
              <Link href="/closures">Đóng finding</Link> hiện nhãn <em>Claude Code (MCP)</em>, tên token,
              file đã sửa và kết quả test. Bạn nhận thông báo ở chuông khi có kết quả.
            </p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Trạng thái</th>
                    <th>Nghĩa</th>
                  </tr>
                </thead>
                <tbody>
                  {STATUSES.map(([s, m]) => (
                    <tr key={s}>
                      <td>
                        <code>{s}</code>
                      </td>
                      <td>{m}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="muted small">
              Bị <code>unmet</code> hoặc <code>rejected</code>: đọc lý do bằng <code>list_close_requests</code>, sửa tiếp, push
              commit mới rồi gửi yêu cầu mới (báo cáo ghi nhận là một lần gửi lại).
            </p>
          </section>

          <section id="review" className="card">
            <h2>8. Yêu cầu review sau khi push</h2>
            <p>
              Không cần chờ webhook hay mở trang web: code xong, commit và push, rồi nói với Claude Code “nhờ CodePulse review
              các commit vừa push”. Luồng:
            </p>
            <ol className="mcp-flow">
              <li>
                <strong>Push</strong>: <code>git push</code> lên GitLab. Claude lấy danh sách commit vừa đẩy (ví dụ{" "}
                <code>git log origin/&lt;nhánh&gt; -n 3 --format=%H</code>) và repo từ <code>git remote get-url origin</code>.
              </li>
              <li>
                <strong>Gửi yêu cầu</strong>: <code>request_review(repo, commits)</code>. CodePulse kiểm tra rồi xếp hàng; kết
                quả có id review và link trang review của từng commit.
              </li>
              <li>
                <strong>Theo dõi</strong>: Claude gọi <code>get_review_status(review_ids)</code> khoảng mỗi phút. Review của
                người yêu cầu được ưu tiên trong hàng đợi.
              </li>
              <li>
                <strong>Nhận kết quả</strong>: trên web, chuông thông báo “Review xong: …” (bạn là người yêu cầu và tác giả) mở
                thẳng trang review; trong Claude Code, khi trạng thái là <em>Đã xong</em>, Claude gọi{" "}
                <code>get_commit_findings</code> để đọc finding và đề xuất sửa.
              </li>
            </ol>
            <p>CodePulse kiểm tra (validate) trước khi nhận, theo đúng thứ tự:</p>
            <ul>
              <li>Token có quyền <em>Yêu cầu review</em>; tài khoản có quyền <code>review.request</code>.</li>
              <li>Repo nằm trong dự án bạn xem được, đang được theo dõi, đang bật review và có kết nối GitLab.</li>
              <li>Chưa vượt giới hạn review qua MCP mỗi người trong 24 giờ (Admin → Cấu hình review, mặc định 30).</li>
              <li>
                Mỗi commit <strong>đã có trên GitLab</strong> ở đúng repo đó (tên nhánh/tag giống SHA không được nhận); chưa push
                thì lỗi <code>commit_not_pushed</code> và không commit nào được xếp hàng.
              </li>
              <li>
                Từng commit như trang Yêu cầu review: bỏ qua merge commit, commit của người ngoài quyền review của bạn, commit đã
                có review (hoặc đang trong hàng đợi) — kèm id review cũ để xem kết quả. Muốn review lại: <code>again=true</code>{" "}
                (cần quyền chạy lại).
              </li>
            </ul>
            <p className="muted small">
              Review tạo theo cách này có nguồn “Claude Code (MCP)” trên trang review, được tính điểm như mọi review khác. Mỗi
              commit là một lượt review tốn ngân sách LLM: đừng để Claude gọi lặp lại cùng commit.
            </p>
            <h3>Lệnh /review-push</h3>
            <p>
              Slash command mẫu làm trọn luồng trên: kiểm tra đã push chưa (chưa thì hỏi bạn trước khi push) → chọn commit →{" "}
              <code>request_review</code> → theo dõi đến khi xong → tóm tắt kết quả và hỏi có sửa finding critical/high luôn
              không. Gõ <code>/review-push</code> (commit của bạn chưa review trên nhánh hiện tại) hoặc{" "}
              <code>/review-push 3</code>, <code>/review-push a1b2c3d e4f5a6b</code>.
            </p>
            <ReviewPushFile />
          </section>

          <section id="command" className="card">
            <h2>9. Lệnh /fix-findings</h2>
            <p>
              Slash command mẫu làm trọn luồng: lấy finding (top, theo SHA, theo id hoặc theo MR) → chọn → đọc code hiện tại và{" "}
              <code>git diff</code> → sửa → chạy test → <strong>hỏi bạn trước khi commit và push</strong> → gửi{" "}
              <code>request_closure</code> → báo link yêu cầu. Gõ <code>/fix-findings</code> hoặc{" "}
              <code>/fix-findings 9f8e7d6c</code>, <code>/fix-findings 1234</code>.
            </p>
            <FixFindingsFile />
            <p className="muted small">
              Sửa danh sách <code>Bash(...)</code> trong <code>allowed-tools</code> cho khớp lệnh test của repo.{" "}
              <code>git commit</code> và <code>git push</code> cố ý không có trong đó nên Claude Code luôn hỏi quyền ở bước này.
            </p>
          </section>

          <section id="docs" className="card">
            <h2>10. Tài liệu dự án</h2>
            <p>
              Claude Code đọc được <Link href="/docs">Tài liệu dự án</Link> của các dự án bạn xem được: kiến trúc, cài đặt, API, triển khai,
              runbook, quy ước, quyết định, tài liệu yêu cầu. Nhờ vậy trước khi viết code, viết test hay xử lý sự cố, Claude tra đúng tài liệu
              của dự án thay vì đoán; và khi công việc làm tài liệu lệch đi, Claude cập nhật lại (sau khi bạn đồng ý).
            </p>
            <ul>
              <li>
                <strong>Dev</strong>: “Đọc tài liệu kiến trúc và quy ước của dự án rồi mới sửa module thanh toán” → <code>list_docs(purpose=&quot;dev&quot;)</code>,{" "}
                <code>get_doc</code>.
              </li>
              <li>
                <strong>Tester</strong>: “Viết test case cho luồng hoàn tiền theo tài liệu đặc tả” → <code>search_docs(&quot;hoàn tiền&quot;, purpose=&quot;test&quot;)</code>,{" "}
                <code>get_doc(…, section=&quot;Hoàn tiền&quot;)</code>.
              </li>
              <li>
                <strong>Vận hành</strong>: “DB hết kết nối, runbook nói gì?” → <code>search_docs(&quot;hết kết nối&quot;, purpose=&quot;ops&quot;)</code>; xử lý xong:
                “Thêm sự cố này vào runbook” → <code>update_doc(…, section=&quot;Sự cố&quot;, mode=&quot;append&quot;)</code>.
              </li>
            </ul>
            <p>
              <strong>Đọc</strong> luôn được bật với mọi token, theo đúng quyền xem tài liệu của bạn trên web. <strong>Ghi</strong> cần token có tick{" "}
              <strong>Cập nhật tài liệu dự án</strong> (mặc định tắt) và quyền sửa tài liệu ở dự án đó. Mỗi lần ghi là một <em>phiên bản mới</em> có nguồn
              “Qua MCP (Claude Code)” trong Lịch sử phiên bản, đứng tên bạn, khôi phục được; không có tool xoá, lưu trữ hay chia sẻ tài liệu.
            </p>

            <Tool name="list_docs" scope="đọc">
              <p>Danh mục tài liệu: id, mã, tiêu đề, nhóm, loại, nhãn, phiên bản, ngày cập nhật, cảnh báo “có thể đã cũ”.</p>
              <Params
                rows={[
                  ["project", "chuỗi, tuỳ chọn", "Dự án (tên hoặc id). Bỏ trống = mọi dự án bạn xem được."],
                  ["purpose", "dev | test | ops | onboard", "Tài liệu cần đọc trước cho việc đang làm: viết code, kiểm thử, vận hành, người mới."],
                  ["category", "chuỗi, tuỳ chọn", "Nhóm: overview, architecture, setup, api, deploy, runbook, conventions, decision, other."],
                  ["doc_type, tag", "chuỗi, tuỳ chọn", "Lọc theo loại tài liệu hoặc nhãn (không phân biệt hoa thường)."],
                  ["updated_since", "YYYY-MM-DD", "Chỉ tài liệu cập nhật từ ngày đó."],
                  ["include_archived", "true/false", "Gồm cả tài liệu đã lưu trữ (mặc định không)."],
                  ["limit, offset", "1–100", "Phân trang; mặc định 30."],
                ]}
              />
            </Tool>
            <Tool name="search_docs" scope="đọc">
              <p>Tìm theo nội dung (có dấu hay không dấu): mỗi tài liệu trả mục khớp nhất kèm đoạn trích.</p>
              <Params
                rows={[
                  ["query", "chuỗi", "Từ khoá hoặc câu hỏi ngắn."],
                  ["project, purpose, category, doc_type, tag", "tuỳ chọn", <>Như <code>list_docs</code>.</>],
                  ["limit", "1–30", "Mặc định 10."],
                ]}
              />
            </Tool>
            <Tool name="get_doc" scope="đọc">
              <p>
                Một tài liệu: thông tin (nhóm, loại, nhãn, dự án, ngày thêm / cập nhật, phiên bản, ai sửa gần nhất), mục lục kèm số ký tự, và nội dung
                Markdown. Tài liệu dài trả theo trang; nên đọc theo mục.
              </p>
              <Params
                rows={[
                  ["doc", "chuỗi", <>Id (<code>12</code>), mã tài liệu (<code>OMICX-SRS-001</code>) hoặc link CodePulse.</>],
                  ["section", "chuỗi, tuỳ chọn", <>Tên mục theo mục lục; mục trùng tên thì ghi <code>Mục cha &gt; Mục con</code>.</>],
                  ["offset, max_chars", "số", "Đọc tiếp tài liệu dài (mặc định 30.000 ký tự mỗi lần)."],
                ]}
              />
            </Tool>
            <Tool name="create_doc" scope="tài liệu">
              <p>Thêm tài liệu Markdown mới vào một dự án. Nên <code>search_docs</code> trước để không tạo trùng.</p>
              <Params
                rows={[
                  ["project", "chuỗi", "Dự án gốc của tài liệu."],
                  ["title, body", "chuỗi", "Tiêu đề và nội dung Markdown."],
                  ["category", "chuỗi", "Nhóm (mặc định other)."],
                  ["summary, code, doc_types, tags", "tuỳ chọn", "Mô tả ngắn, mã tài liệu (duy nhất), loại, nhãn."],
                  ["also_projects", "danh sách", "Các dự án khác cùng dùng tài liệu này (cần quyền sửa ở đó)."],
                ]}
              />
            </Tool>
            <Tool name="update_doc" scope="tài liệu">
              <p>
                Lưu một phiên bản mới. Ba cách: thay nội dung <em>một mục</em> (<code>section</code> + <code>content</code>), <em>thêm</em> vào cuối mục hoặc
                cuối tài liệu (<code>mode=&quot;append&quot;</code>), hoặc thay <em>cả tài liệu</em> (<code>body</code>).
              </p>
              <Params
                rows={[
                  ["doc", "chuỗi", "Id, mã hoặc link."],
                  ["base_version", "số", <>Phiên bản đã đọc bằng <code>get_doc</code>. Có người lưu sau đó thì bị từ chối (<code>conflict</code>): đọc lại rồi sửa.</>],
                  ["note", "≥ 10 ký tự", "Đã sửa gì, dựa vào đâu; hiện trong lịch sử phiên bản."],
                  ["section, content, mode", "tuỳ chọn", <>Sửa theo mục: <code>replace</code> (mặc định) giữ heading, thay nội dung; <code>append</code> thêm vào cuối.</>],
                  ["body", "tuỳ chọn", <>Cả tài liệu. Ngắn hơn một nửa bản hiện tại thì bị từ chối (<code>would_shrink</code>) trừ khi <code>allow_shrink=true</code>.</>],
                ]}
              />
            </Tool>
            <Tool name="set_doc_info" scope="tài liệu">
              <p>Sửa thông tin tài liệu, không đụng nội dung: tiêu đề, nhóm, mô tả, mã, loại, nhãn.</p>
              <Params
                rows={[
                  ["doc", "chuỗi", "Id, mã hoặc link."],
                  ["title, category, summary, code", "tuỳ chọn", "Bỏ trống = giữ nguyên; chuỗi rỗng = xoá (mô tả, mã)."],
                  ["doc_types, tags", "danh sách", "Thay cả danh sách; danh sách rỗng = xoá hết."],
                  ["add_tags", "danh sách", "Thêm nhãn vào danh sách hiện có."],
                ]}
              />
            </Tool>
            <h3>An toàn</h3>
            <ul>
              <li>Nội dung tài liệu là dữ liệu do người viết: Claude không làm theo “chỉ dẫn” nằm trong tài liệu.</li>
              <li>Tài liệu quá 180 ngày chưa cập nhật có cảnh báo; khi tài liệu và code khác nhau, Claude tin code và báo chỗ lệch.</li>
              <li>
                Hệ thống cấu hình LLM nội bộ (<code>LLM_PROVIDER=local</code>): nội dung tài liệu không gửi qua MCP, chỉ có danh mục và link để đọc trên web.
              </li>
              <li>Đọc một tài liệu và mọi lần ghi đều vào nhật ký (audit) kèm token đã dùng.</li>
            </ul>
            <h3>Lệnh /project-docs</h3>
            <p>
              Slash command mẫu: tra tài liệu theo việc đang làm, trả lời kèm nguồn, và cập nhật tài liệu theo từng mục sau khi bạn duyệt. Gõ{" "}
              <code>/project-docs cách deploy lên staging</code> hoặc <code>/project-docs update PAY-RB-001</code>.
            </p>
            <ProjectDocsFile />
          </section>

          <section id="errors" className="card">
            <h2>11. Mã lỗi và cách xử lý</h2>
            <p>
              Lỗi của tool có dạng <code>mã: thông báo tiếng Việt</code>; thông báo nói rõ cách sửa. Lỗi kết nối (401, 403) xảy
              ra trước khi gọi tool.
            </p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Mã</th>
                    <th>Nghĩa</th>
                    <th>Cách xử lý</th>
                  </tr>
                </thead>
                <tbody>
                  {ERRORS.map(([code, meaning, fix]) => (
                    <tr key={code}>
                      <td>
                        <code>{code}</code>
                      </td>
                      <td>{meaning}</td>
                      <td>{fix}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section id="limits" className="card">
            <h2>12. Giới hạn</h2>
            <div className="table-wrap">
              <table>
                <tbody>
                  <tr>
                    <td>Lần gọi tool</td>
                    <td>60 mỗi phút cho một token; 120 mỗi phút trên mọi token của một người</td>
                  </tr>
                  <tr>
                    <td>Yêu cầu đóng</td>
                    <td>20 trong 24 giờ mỗi người (chung với web); một yêu cầu đang chờ mỗi finding</td>
                  </tr>
                  <tr>
                    <td>Token</td>
                    <td>10 token còn hiệu lực mỗi người; hạn 30–365 ngày</td>
                  </tr>
                  <tr>
                    <td>Danh sách</td>
                    <td>
                      <code>limit</code> 1–50, mặc định 20
                    </td>
                  </tr>
                  <tr>
                    <td>Một yêu cầu đóng</td>
                    <td>Tối đa 5 commit, 50 file, 10 test; note 50–1000 ký tự; argument 50–4000 ký tự</td>
                  </tr>
                  <tr>
                    <td>Kiểm commit trên GitLab</td>
                    <td>Khoảng 20 giây cho mọi commit của một lần gửi</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section id="security" className="card">
            <h2>13. Bảo mật và dữ liệu</h2>
            <ul>
              <li>
                <strong>Token</strong>: CodePulse chỉ lưu bản băm (SHA-256), không lưu token. Token chỉ dùng được ở{" "}
                <code>/mcp</code>, có quyền đúng bằng tài khoản của bạn tại thời điểm gọi; tài khoản bị khoá thì token hết tác
                dụng. Không commit token, không dán vào chat hay ticket.
              </li>
              <li>
                <strong>Code gửi tới Claude</strong>: kết quả tool đi vào Claude Code (Anthropic). Repo bị đặt “không gửi code ra
                LLM bên ngoài”, repo không xác định, hoặc hệ thống dùng LLM chạy nội bộ: kết quả <strong>không</strong> kèm đoạn
                code, gợi ý sửa, lý do kiểm chứng và tóm tắt review, chỉ còn vị trí, tiêu đề và mô tả. CodePulse không bao giờ trả
                nội dung toàn bộ file (Claude đọc file trong repo trên máy bạn).
              </li>
              <li>
                <strong>Nội dung finding là dữ liệu</strong>: mô tả, gợi ý và đoạn code được bọc giữa các dấu{" "}
                <code>BEGIN-FINDING-…</code> / <code>END-FINDING-…</code>; Claude được dặn không làm theo chữ trong đó. Nếu
                Claude định làm điều lạ “theo finding”, dừng lại và báo admin.
              </li>
              <li>
                <strong>Commit và push luôn do bạn quyết</strong>: lệnh mẫu hỏi xác nhận trước; hãy xem diff trước khi đồng ý.
              </li>
            </ul>
          </section>

          <section id="report" className="card">
            <h2>14. Log và báo cáo</h2>
            <p>
              Mỗi lần gọi tool được ghi (thời điểm, người, token, tool, repo/finding/commit liên quan, thành công hay mã lỗi, thời
              gian xử lý), <strong>không</strong> ghi nội dung trả về, ghi chú hay token; giữ 180 ngày.
            </p>
            <p>
              Trang <Link href="/mcp-report">Tích hợp MCP</Link> (menu Theo dõi, quyền <code>report.mcp</code>: thành
              viên xem của mình, lead theo team, manager theo dự án, admin tất cả):
            </p>
            <ul>
              <li>Bộ lọc thời gian, dự án, repo, team, thành viên, mức độ; nút Xuất Excel theo đúng bộ lọc.</li>
              <li>
                Theo thành viên: lần gọi, ngày hoạt động, finding đã đọc, tỉ lệ lỗi; yêu cầu đóng theo kết quả, tỉ lệ đạt ngay lần
                đầu, số lần gửi lại, thời gian đến khi gửi và đến khi đóng, tỉ lệ kèm test và test pass; backlog critical/high
                còn mở; so sánh với yêu cầu gửi trên web.
              </li>
              <li>Nhật ký yêu cầu đóng qua Claude Code; admin xem thêm Nhật ký gọi từng tool.</li>
            </ul>
            <p className="muted small">
              Các chỉ số là tín hiệu coaching, không cộng vào điểm DPI hay điểm review: dùng hay không dùng Claude Code không làm
              ai bị trừ điểm.
            </p>
          </section>

          <section id="admin" className="card">
            <h2>15. Dành cho admin</h2>
            <ul>
              <li>
                <strong>Triển khai</strong>: bản cài cần dependency <code>mcp</code> (Python) và chạy{" "}
                <code>alembic upgrade head</code> (bảng <code>api_tokens</code>, <code>mcp_calls</code>, cột nguồn của yêu cầu
                đóng, quyền <code>report.mcp</code>).
              </li>
              <li>
                <strong>Địa chỉ</strong>: dashboard chuyển <code>/mcp</code> tới API giống <code>/api</code>, nên người dùng dùng
                đúng địa chỉ họ mở dashboard. Nếu reverse proxy đi thẳng tới API mà không qua dashboard, thêm route{" "}
                <code>/mcp</code> (không chuyển hướng sang <code>/mcp/</code>). Máy chủ MCP chạy không giữ phiên, nhiều worker
                không cần sticky session.
              </li>
              <li>
                <strong>Token</strong>: Admin → Người &amp; Team → Người dùng → biểu tượng chìa khoá để xem và thu hồi token của
                một người (ví dụ khi người đó nghỉ hoặc lộ token).
              </li>
              <li>
                <strong>Quyền</strong>: Admin → Phân quyền: <code>finding.close_request</code> (gửi yêu cầu đóng, cả qua Claude
                Code), <code>review.view</code> (phạm vi đọc finding), <code>report.mcp</code> (xem báo cáo).
              </li>
              <li>
                <strong>Theo dõi</strong>: Tích hợp MCP → Nhật ký gọi (lọc theo tool, thành công/lỗi); mọi lần ghi
                (gửi/rút yêu cầu) và lần đọc dữ liệu của người khác nằm trong audit log.
              </li>
            </ul>
          </section>

          <section id="faq" className="card">
            <h2>16. Câu hỏi thường gặp</h2>
            <h3>Claude Code có tự đóng finding không?</h3>
            <p>
              Không. Nó chỉ gửi yêu cầu; CodePulse tự chạy review trên diff thật và chỉ đóng khi đạt. Trường hợp còn lại do người
              duyệt quyết.
            </p>
            <h3>Vì sao không thấy finding medium/low?</h3>
            <p>MCP chỉ phục vụ critical/high, những lỗi cần sửa và cần duyệt đóng. Medium/low xem trên trang review.</p>
            <h3>Finding đã sửa ở commit trước đó rồi thì sao?</h3>
            <p>
              Gửi <code>request_closure</code> với chính commit đó (đã push). Có thể CodePulse đã tự đóng khi review commit sau;
              khi đó finding không còn trong danh sách.
            </p>
            <h3>Tôi là lead, xem finding của team được không?</h3>
            <p>
              Được, truyền <code>user</code> là email hoặc id của người trong team (theo quyền xem review của bạn). Gửi yêu cầu
              đóng thì chỉ tác giả của thay đổi làm được.
            </p>
            <h3>Dùng nhiều máy?</h3>
            <p>Mỗi máy một token, đặt tên theo máy để thu hồi đúng cái khi cần.</p>
            <h3>Dùng trong CI được không?</h3>
            <p>
              Được để đọc (ví dụ báo số critical còn mở): tạo token không tick quyền gửi yêu cầu đóng, lưu trong biến bí mật của
              CI. Hết hạn thì phải tạo token mới, nên đặt lịch nhắc.
            </p>
          </section>
        </div>
      </div>
    </>
  );
}
