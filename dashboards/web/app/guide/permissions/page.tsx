import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import { GuideNav } from "@/components/GuideNav";
import raw from "@/lib/permission-catalog.json";

export const metadata: Metadata = { title: "Phân quyền" };

const SECTIONS = [
  { id: "quick", label: "Hiểu trong một phút" },
  { id: "layers", label: "Ba câu hỏi quyết định bạn làm được gì" },
  { id: "scope", label: "Phạm vi của một quyền" },
  { id: "sources", label: "Quyền đến từ đâu" },
  { id: "builtin", label: "Bộ quyền có sẵn" },
  { id: "project-roles", label: "Vai trò ở một dự án" },
  { id: "team", label: "Theo vai trong team product" },
  { id: "howto", label: "Việc admin hay làm" },
  { id: "in-project", label: "Phân quyền trong một dự án" },
  { id: "rules", label: "Quyền nhạy cảm và luật chung" },
  { id: "faq", label: "Tình huống thường gặp" },
  { id: "reference", label: "Bảng tra mọi quyền" },
];

/** The built-in sets as the reference table's columns (auto_role → short heading). */
const COLUMNS: [role: string, short: string][] = [
  ["member", "Thành viên"],
  ["lead", "Lead"],
  ["manager", "Manager"],
  ["project_manager", "QL dự án"],
  ["manage_all", "QL tổng"],
  ["project_admin", "QT dự án"],
  ["tester", "Tester"],
];

/** `lib/permission-catalog.json`: written by `app/permissions/guide.py` from the catalog. */
type Perm = {
  key: string;
  label: string;
  scopes: string[];
  sensitive: boolean;
  sensitive_from: string | null;
  managed_team: boolean;
  project_set: boolean;
  defaults: Record<string, string | undefined>;
};
type Catalog = {
  scopes: { key: string; label: string }[];
  groups: { name: string; permissions: Perm[] }[];
};
const catalog = raw as unknown as Catalog;

const SCOPE = Object.fromEntries(catalog.scopes.map((s) => [s.key, s.label])) as Record<string, string>;
const scopeLabel = (scope: string) => (scope === "flag" ? "Có" : (SCOPE[scope] ?? scope));

const ALL: Perm[] = catalog.groups.flatMap((g) => g.permissions);
/** Rights no built-in set holds: an admin's, or a set an admin makes. */
const UNHELD = catalog.groups.flatMap((g) =>
  g.permissions.filter((p) => Object.keys(p.defaults).length === 0).map((p) => ({ ...p, group: g.name })),
);

function Table({ head, rows }: { head: string[]; rows: ReactNode[][] }) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            {head.map((h) => (
              <th key={h}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {r.map((c, j) => (
                <td key={j}>{c}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const B = ({ children }: { children: ReactNode }) => <strong>{children}</strong>;

const SCOPES: ReactNode[][] = [
  [<B key="s">Của mình</B>, "Việc của chính bạn", "Bạn xem review của commit bạn viết; sửa task bạn tạo hoặc đang được giao"],
  [
    <B key="s">Team</B>,
    "Thêm việc của người trong team bạn lead",
    "Lead team Backend xem review và duyệt khiếu nại của các dev trong team Backend",
  ],
  [
    <B key="s">Dự án mình quản lý</B>,
    "Thêm việc của mọi người trong các dự án bạn có quyền Quản lý",
    "PM của dự án A sửa mọi task, mọi testcase của dự án A, nhưng không của dự án B (nơi PM chỉ có quyền Xem)",
  ],
  [
    <B key="s">Tất cả</B>,
    "Mọi dự án bạn vào được (không phải cả công ty)",
    "Tester có “Thiết kế testcase” ở Tất cả viết testcase ở mọi dự án mình được cho vào",
  ],
];

const SOURCES: ReactNode[][] = [
  [
    <B key="s">Bộ có sẵn, gán cho người hoặc team</B>,
    "Bảy bộ làm sẵn cho từng vai trò (Lead, Manager, Tester…). Vai trò không tự cấp bộ: admin gán, và gỡ được như mọi bộ.",
    "Admin › Phân quyền, hoặc hồ sơ người đó › Phân quyền › Bộ quyền",
  ],
  [
    <B key="s">Bộ tự tạo, gán cho người</B>,
    "Admin tạo một bộ (ví dụ “BA”) rồi chọn người giữ.",
    "Admin › Phân quyền › Bộ quyền",
  ],
  [
    <B key="s">Bộ tự tạo, gán cho team</B>,
    "Ai đang ở team thì có bộ đó; vào team sau tự có, rời team thì mất. Không lan sang team con.",
    "Admin › Phân quyền › Bộ quyền › Gán cho team",
  ],
  [
    <B key="s">Quyền tick riêng cho một người</B>,
    "Thêm vài quyền cho đúng một người mà không cần tạo bộ.",
    "Admin › Phân quyền › Quyền hiệu lực, hoặc hồ sơ người ở Admin › Người & Team",
  ],
  [
    <B key="s">Quyền trong một dự án</B>,
    "Bộ quyền riêng của dự án và quyền tick cho người trong dự án. Chỉ có hiệu lực ở đúng dự án đó.",
    "Mở dự án › tab Phân quyền (Manager dự án hoặc admin)",
  ],
];

const BUILTIN: ReactNode[][] = [
  [<B key="s">Thành viên</B>, "Mọi tài khoản đang hoạt động", "Việc của chính mình: review, khiếu nại, hồ sơ tháng, DPI của mình; xem và tạo Task, xem Testcase, Tài liệu, Task Jira; xuất file; tạo token MCP"],
  [<B key="s">Lead</B>, "Người có vai trò lead ở một team", "Xem dữ liệu từng người trong team; duyệt yêu cầu đóng finding và khiếu nại; nhận xét, chốt hồ sơ tháng; chấm DPI; sửa, giao task của người trong team"],
  [<B key="s">Manager</B>, "Người có vai trò manager ở một team", "Chỉ số tổng hợp của team (không xem điểm từng người); duyệt yêu cầu đóng finding; phân phối điểm DPI; trạng thái online của team"],
  [<B key="s">Quản lý dự án</B>, "Người có quyền Quản lý ở ít nhất một dự án", "Trong dự án mình quản lý: xem review và báo cáo của mọi người, chạy lại review, quản trị Task và Testcase, sửa và lưu trữ tài liệu, gán bộ tiêu chí, chuyển trạng thái issue Jira"],
  [<B key="s">Quản lý tổng</B>, "Người được admin bật cờ Quản lý tổng", "Như Quản lý dự án nhưng ở mọi dự án, thêm hiệu chỉnh điểm DPI. Không vào màn Quản trị"],
  [<B key="s">Quản trị dự án</B>, "Lead dự án hoặc Manager dự án", "Thêm và cấu hình repo, bộ tiêu chí riêng của dự án; Manager dự án thêm: thành viên dự án và phân quyền trong dự án"],
  [<B key="s">Tester</B>, "Người có cờ Tester trong hồ sơ, hoặc thuộc team được đánh dấu là team QA", "Viết và chạy testcase ở mọi dự án mình vào được; tạo task (báo bug) và làm việc trên task của mình"],
];

const PROJECT_ROLES: ReactNode[][] = [
  [<B key="s">Xem</B>, "Vào được dự án: thấy dashboard, task, testcase, tài liệu của dự án", "Admin, hoặc Manager dự án"],
  [<B key="s">Quản lý</B>, "Như Xem, và nhận bộ Quản lý dự án cho dự án này", "Admin"],
  [<B key="s">Lead dự án</B>, "Như Quản lý, thêm: repo, cấu hình repo, repo .claude, file quy tắc, quy tắc review, bộ tiêu chí riêng", "Admin, hoặc Manager dự án"],
  [<B key="s">Manager dự án</B>, "Như Lead dự án, thêm: cho người vào xem dự án, giao Lead dự án, phân quyền trong dự án", "Admin"],
];

const ROLES: { who: string; via: ReactNode; can: ReactNode; cannot: ReactNode; more: ReactNode }[] = [
  {
    who: "Dev",
    via: <>Bộ <B>Thành viên</B> (tài khoản mới tự được gán)</>,
    can: "Xem review, finding, điểm, hồ sơ tháng, DPI của mình; yêu cầu review commit của mình; khiếu nại và gửi yêu cầu đóng finding của mình; tạo task, sửa và chuyển trạng thái task của mình; xem Testcase, Tài liệu, Task Jira; xuất danh sách task và testcase; tạo token MCP",
    cannot: "Xem dữ liệu của người khác; xoá task; sửa task của người khác; viết testcase; sửa tài liệu",
    more: "Dev cần viết testcase: tick “Thiết kế testcase” cho người đó trong dự án (tab Phân quyền của dự án)",
  },
  {
    who: "Tester",
    via: <>Bộ <B>Thành viên</B> + bộ <B>Tester</B>, gán cho người hoặc cho team QA</>,
    can: "Mọi việc của Dev, thêm: thiết kế testcase và ghi kết quả test ở mọi dự án mình vào được",
    cannot: "Xoá hoặc duyệt testcase; tạo và đóng test run, test plan, milestone (đó là việc của người dẫn dắt test)",
    more: "Test lead: gán thêm bộ mẫu “Testcase - Lead”, hoặc tick “Tạo, sửa, đóng test run…” và “Duyệt testcase” ở dự án",
  },
  {
    who: "Leader",
    via: <>Bộ <B>Lead</B>, admin gán (vai trò lead quyết định “team” là những ai)</>,
    can: "Xem review, đánh giá, báo cáo, hồ sơ tháng, DPI, trạng thái online của từng người trong team; duyệt khiếu nại và yêu cầu đóng finding; chấm DPI; sửa, giao, chuyển trạng thái task của người trong team; ghi kết quả test giao cho người trong team",
    cannot: "Xem người ngoài team; chạy lại review; lập sprint; xoá task; quản trị dự án",
    more: "Leader kiêm điều phối dự án: admin cấp thêm quyền Quản lý ở dự án đó",
  },
  {
    who: "Sublead",
    via: <>Bộ <B>Lead</B>, admin gán; là lead của <B>team con</B></>,
    can: "Như Leader, nhưng chỉ với người trong team con của mình",
    cannot: "Xem người của team cha hoặc team con khác",
    more: "Tạo team con ở Admin › Người & Team rồi đặt sublead làm lead của team con",
  },
  {
    who: "PM",
    via: <>Bộ <B>Quản lý dự án</B>, admin gán; vai trò <B>Quản lý</B> ở dự án quyết định dự án nào. Thêm bộ <B>Quản trị dự án</B> nếu là Manager dự án</>,
    can: "Trong dự án mình quản lý: xem review, đánh giá, báo cáo, DPI của mọi người; yêu cầu và chạy lại review; quản trị Task (sprint, trạng thái, xoá task); quản trị Testcase; sửa, lưu trữ tài liệu; gán bộ tiêu chí; chuyển trạng thái issue Jira. Là Manager dự án: thêm repo, thêm người vào dự án, phân quyền trong dự án",
    cannot: "Duyệt khiếu nại và yêu cầu đóng finding (việc của lead); xem hồ sơ tháng, điểm tuần lưu sẵn, trạng thái online của từng người; xem audit log; chấm DPI",
    more: "Admin thêm “Xem hồ sơ tháng”, “Xem điểm tuần lưu sẵn”, “Xem trạng thái online”, “Xem audit log” ở bậc Dự án khi công ty muốn PM xem",
  },
  {
    who: "BA",
    via: <>Bộ <B>Thành viên</B> + một <B>bộ tự tạo</B> (ví dụ “BA”) gán cho người hoặc team BA</>,
    can: "Tuỳ bộ. Gợi ý: “Thêm, sửa tài liệu dự án”, “Lưu trữ / khôi phục tài liệu”, “Thiết kế testcase”, “Sửa task” ở bậc Tất cả (mọi dự án BA vào được)",
    cannot: "Mặc định chỉ như Dev: xem tài liệu, không sửa",
    more: "BA chỉ làm một dự án: không tạo bộ chung, tick quyền cho BA ngay trong dự án đó",
  },
  {
    who: "Manager của team",
    via: <>Bộ <B>Manager</B>, admin gán (vai trò manager quyết định team nào)</>,
    can: "Chỉ số tổng hợp, bảng xếp hạng, báo cáo của team; duyệt yêu cầu đóng finding; hạ critical xuống low; phân phối điểm DPI; trạng thái online; trợ lý Stetho",
    cannot: "Xem điểm, review, hồ sơ của từng người (chủ đích: manager xem số tổng hợp, lead xem từng người)",
    more: "Cần duyệt khiếu nại: admin cấp “Duyệt khiếu nại” ở bậc Tất cả",
  },
  {
    who: "Admin",
    via: "Tài khoản admin của hệ thống",
    can: "Mọi quyền ở bậc rộng nhất, không qua bộ quyền",
    cannot: "Vượt ngân sách LLM và cổng gửi code ra LLM bên ngoài (áp dụng cho mọi người)",
    more: "Giao bớt việc quản trị: tạo bộ chứa các quyền nhóm Quản trị rồi gán cho người phụ trách",
  },
];

function Steps({ items }: { items: ReactNode[] }) {
  return (
    <ol>
      {items.map((s, i) => (
        <li key={i}>{s}</li>
      ))}
    </ol>
  );
}

const FAQ: [q: string, a: ReactNode][] = [
  [
    "Tôi không thấy một menu hoặc một nút mà đồng nghiệp thấy",
    <>Mở <Link href="/me/permissions">Quyền của tôi</Link> (bấm tên bạn ở góc trên): mỗi quyền ghi bạn có ở bậc nào và từ bộ nào. Thiếu thì nhờ admin, hoặc Manager dự án nếu chỉ cần trong một dự án.</>,
  ],
  [
    "Tôi có quyền ở bậc Dự án nhưng không làm được ở dự án A",
    "Bậc Dự án chỉ tính dự án bạn có quyền Quản lý. Ở dự án A bạn chỉ có quyền Xem. Cách xử lý: admin cấp quyền Quản lý ở A, hoặc Manager dự án A tick quyền đó cho bạn trong dự án.",
  ],
  [
    "Vừa được cấp quyền mà chưa thấy gì thay đổi",
    "Quyền có hiệu lực ngay ở lần gọi kế tiếp. Tải lại trang để menu và nút cập nhật.",
  ],
  [
    "PM cần xem hồ sơ tháng hoặc trạng thái online của người trong dự án",
    "Mặc định không có. Admin sửa bộ Quản lý dự án (cho mọi PM) hoặc tick riêng cho một PM: “Xem hồ sơ tháng”, “Xem trạng thái online” ở bậc Dự án. Đây là quyền nhạy cảm nên phải xác nhận.",
  ],
  [
    "Chỉ muốn PM được xuất file",
    "Bỏ “Xuất danh sách task” và “Xuất testcase, test run…” khỏi bộ Thành viên, rồi thêm hai quyền đó ở bậc Dự án vào bộ Quản lý dự án.",
  ],
  [
    "Lead vừa lead team A vừa manage team B, vì sao không thấy điểm của người team B",
    "Đúng thiết kế. Bậc Team của quyền xem dữ liệu cá nhân chỉ tính người mình lead. Team mình manage chỉ thấy số tổng hợp.",
  ],
  [
    "Một người chuyển team thì quyền thế nào",
    "Bộ gán cho team đi theo team: rời team thì mất, vào team mới thì có bộ của team mới. Bộ gán thẳng cho người (cả bộ Lead, Manager) và quyền tick riêng thì giữ nguyên; phạm vi “Team” tự đổi theo team mới.",
  ],
  [
    "Muốn thu một quyền mà mọi người đang có",
    "Không có quyền “cấm”. Phải bỏ quyền đó khỏi mọi bộ người ấy đang giữ. Màn Quyền hiệu lực ghi quyền đến từ bộ nào.",
  ],
  [
    "Bộ quyền không dùng nữa",
    "Bấm Lưu trữ: bộ ẩn khỏi danh sách, không gán thêm được, người đang giữ vẫn còn quyền. Muốn thu quyền thì gỡ người khỏi bộ trước, hoặc xoá bộ.",
  ],
  [
    "Tôi tự đóng finding của mình được không",
    "Không. Bạn gửi yêu cầu đóng, lead duyệt. Kể cả người có quyền “Đóng / mở lại finding thủ công” cũng không đóng finding của chính mình (trừ admin).",
  ],
];

export default function PermissionsGuidePage() {
  return (
    <>
      <div className="page-head">
        <div className="titles">
          <div>
            <div className="eyebrow">Guide</div>
            <h1>Phân quyền</h1>
            <div className="sub">Ai làm được gì trong CodePulse, vì sao, và cách cấp hoặc thu quyền.</div>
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
          <section id="quick" className="card">
            <h2>1. Hiểu trong một phút</h2>
            <ul>
              <li>
                Một <B>quyền</B> là một việc cụ thể, ví dụ “Sửa task” hay “Duyệt khiếu nại”. Hệ thống có {ALL.length} quyền, chia theo{" "}
                {catalog.groups.length} nhóm chức năng.
              </li>
              <li>
                Phần lớn quyền có <B>phạm vi</B>: làm việc đó trên việc của ai. Bốn bậc từ hẹp đến rộng: <em>Của mình</em>, <em>Team</em>,{" "}
                <em>Dự án mình quản lý</em> (gọi tắt: bậc Dự án), <em>Tất cả</em>.
              </li>
              <li>
                Một <B>bộ quyền</B> là một nhóm quyền đặt tên, ví dụ “Lead”. Người ta nhận quyền qua bộ, không nhận từng quyền lẻ.
              </li>
              <li>
                Một người có thể giữ nhiều bộ. Quyền của họ là <B>tổng</B> các bộ, mỗi quyền lấy bậc rộng nhất. Không có quyền “cấm”.
              </li>
              <li>
                <B>Admin</B> luôn có mọi quyền. Mọi người khác: không có trong bộ nào thì không làm được.
              </li>
            </ul>
            <p className="muted">
              Xem quyền của chính bạn và lý do: bấm tên bạn ở góc trên, chọn <Link href="/me/permissions">Quyền của tôi</Link>.
            </p>
          </section>

          <section id="layers" className="card">
            <h2>2. Ba câu hỏi quyết định bạn làm được gì</h2>
            <Table
              head={["Câu hỏi", "Do đâu quyết định", "Ai đặt"]}
              rows={[
                [
                  <B key="q">1. Bạn vào được dự án nào?</B>,
                  "Quyền truy cập của từng dự án: Xem, Quản lý, Lead dự án, Manager dự án. Người có cờ Quản lý tổng vào mọi dự án.",
                  "Admin; Manager dự án (chỉ Xem và Lead dự án)",
                ],
                [<B key="q">2. Bạn có quyền gì?</B>, "Các bộ quyền bạn giữ, cộng quyền tick riêng.", "Admin; Manager dự án trong dự án của mình"],
                [<B key="q">3. Quyền đó với tới đâu?</B>, "Phạm vi của quyền: Của mình, Team, Dự án mình quản lý, Tất cả.", "Đặt cùng lúc với quyền"],
              ]}
            />
            <p>
              Ba câu phải cùng “có”. Ví dụ: bạn có “Sửa task” ở bậc Tất cả nhưng không được cho vào dự án B, thì bạn không thấy và không sửa
              được task của dự án B.
            </p>
          </section>

          <section id="scope" className="card">
            <h2>3. Phạm vi của một quyền</h2>
            <Table head={["Bậc", "Nghĩa", "Ví dụ"]} rows={SCOPES} />
            <ul>
              <li>Bậc rộng hơn gồm cả bậc hẹp hơn: có bậc Dự án thì cũng có Team và Của mình.</li>
              <li>
                Quyền không có phạm vi (ví dụ “Xem tài liệu dự án”, “Tạo task”) chỉ có hai trạng thái: có hoặc không. Chúng áp dụng trong các
                dự án bạn vào được.
              </li>
              <li>
                <B>Team</B> với quyền xem dữ liệu cá nhân chỉ tính người bạn <em>lead</em>. Một số quyền tính cả team bạn <em>manage</em>; cột
                “Ghi chú” ở <a href="#reference">bảng tra</a> ghi rõ.
              </li>
              <li>
                <B>Dự án mình quản lý</B> (bậc Dự án) chỉ tính dự án bạn có quyền Quản lý (kể cả Lead dự án, Manager dự án), không tính dự án bạn chỉ Xem.
              </li>
              <li>Không phải quyền nào cũng có đủ bốn bậc. Ví dụ “Chạy lại review” chỉ có Dự án và Tất cả vì tốn ngân sách LLM.</li>
            </ul>
          </section>

          <section id="sources" className="card">
            <h2>4. Quyền đến từ đâu</h2>
            <p>Có năm nguồn. Quyền hiệu lực của bạn là tổng của cả năm.</p>
            <Table head={["Nguồn", "Hoạt động thế nào", "Đặt ở đâu"]} rows={SOURCES} />
          </section>

          <section id="builtin" className="card">
            <h2>5. Bộ quyền có sẵn</h2>
            <p>
              Bảy bộ này làm sẵn cho từng vai trò nhưng <strong>không tự gán</strong>: vai trò chỉ quyết định phạm vi dữ liệu, còn quyền đến từ bộ được gán. Admin gán, gỡ cho người hoặc team, sửa được nội dung; không đổi tên, không xoá được. Tài khoản mới tự được gán bộ Thành viên. Chi tiết từng quyền ở{" "}
              <a href="#reference">bảng tra</a>.
            </p>
            <Table head={["Bộ", "Làm sẵn cho", "Cho phép (tóm tắt)"]} rows={BUILTIN} />
            <p className="muted">
              Ngoài ra có năm bộ mẫu “Testcase - Admin dự án / Lead / Tester / Developer / Guest”. Admin gán cho người
              hoặc team khi cần, hoặc lưu trữ bộ không dùng.
            </p>
          </section>

          <section id="project-roles" className="card">
            <h2>6. Vai trò ở một dự án</h2>
            <p>
              Đặt ở tab <B>Quyền truy cập</B> của dự án (Admin › Dự án &amp; Repo, hoặc menu Quản trị dự án). Mỗi người có một trong bốn mức ở
              mỗi dự án.
            </p>
            <Table head={["Mức", "Được gì", "Ai cấp được"]} rows={PROJECT_ROLES} />
            <p className="muted">
              Người không có dòng nào ở dự án thì không thấy dự án đó. Manager dự án không sửa dòng của chính mình và không đụng tới admin,
              Quản lý tổng.
            </p>
          </section>

          <section id="team" className="card">
            <h2>7. Theo vai trong team product</h2>
            <p>Mặc định của từng vai. “Không làm được” là mặc định, admin cấp thêm được.</p>
            {ROLES.map((r) => (
              <div key={r.who}>
                <h3>{r.who}</h3>
                <Table
                  head={["Mục", "Nội dung"]}
                  rows={[
                    ["Có quyền nhờ", r.via],
                    ["Làm được", r.can],
                    ["Không làm được", r.cannot],
                    ["Cần thêm", r.more],
                  ]}
                />
              </div>
            ))}
          </section>

          <section id="howto" className="card">
            <h2>8. Việc admin hay làm</h2>
            <p>Tất cả ở Admin › Phân quyền (cần quyền “Tạo, sửa, gán bộ quyền”).</p>
            <h3>Xem một người đang có quyền gì</h3>
            <Steps
              items={[
                <>Mở tab <B>Quyền hiệu lực</B>, chọn người.</>,
                "Bên trái là các nhóm chức năng kèm số quyền đang có. Bấm một nhóm để xem từng quyền, bậc đang có và bộ đã cho quyền đó.",
              ]}
            />
            <h3>Cấp thêm vài quyền cho đúng một người</h3>
            <Steps
              items={[
                <>Ở <B>Quyền hiệu lực</B> (hoặc hồ sơ người ở Admin › Người &amp; Team), chọn nhóm chức năng.</>,
                "Tick quyền, hoặc chọn bậc rộng hơn bậc người đó đang có.",
                "Bấm Lưu. Quyền nhạy cảm sẽ hỏi xác nhận.",
              ]}
            />
            <h3>Tạo bộ quyền cho một nhóm người (ví dụ BA)</h3>
            <Steps
              items={[
                <>Tab <B>Bộ quyền</B>, bấm <B>Tạo bộ quyền</B>. Muốn bắt đầu từ một bộ có sẵn thì bấm <B>Nhân bản</B> trên bộ đó.</>,
                "Đặt tên, chọn nhóm chức năng bên trái, tick quyền và chọn bậc bên phải. Ô “Tìm quyền” tìm trên mọi nhóm.",
                <>Lưu, rồi gán: chọn từng người, hoặc <B>Gán cho team</B> để cả team có bộ đó.</>,
              ]}
            />
            <h3>Có người mới lên Lead, Manager, Tester…</h3>
            <p>
              Vai trò không tự cấp quyền. Mở hồ sơ người đó › <B>Phân quyền</B> › <B>Bộ quyền</B>: màn hình gợi ý bộ hợp với vai trò
              (“Gợi ý cho Lead”), tick rồi Lưu. Muốn gỡ thì bỏ tick, kể cả bộ có sẵn.
            </p>
            <h3>Đổi quyền mặc định của một bộ có sẵn</h3>
            <p>
              Sửa thẳng bộ có sẵn (ví dụ bộ Lead). Thay đổi áp dụng ngay cho mọi người đang được gán bộ đó, nên cân nhắc trước khi bỏ một
              quyền.
            </p>
            <h3>Bỏ một bộ không dùng</h3>
            <p>
              <B>Lưu trữ</B>: bộ ẩn khỏi danh sách và không gán thêm được, người đang giữ vẫn còn quyền. <B>Xoá</B> (chỉ bộ tự tạo): mọi người
              giữ bộ mất quyền của bộ đó.
            </p>
          </section>

          <section id="in-project" className="card">
            <h2>9. Phân quyền trong một dự án</h2>
            <p>
              Manager dự án (và admin) tự phân quyền cho người trong dự án của mình, không cần nhờ admin. Mở dự án, tab <B>Phân quyền</B>.
            </p>
            <ul>
              <li>
                <B>Quyền từng người</B>: bấm biểu tượng chìa khoá ở dòng của một người, tick quyền. Quyền chỉ có hiệu lực trong dự án này.
              </li>
              <li>
                <B>Bộ quyền của dự án</B>: tạo bộ riêng (ví dụ “QC dự án A”) rồi gán cho người trong dự án.
              </li>
              <li>Mỗi quyền ở đây chỉ có một mức: cả dự án đó.</li>
              <li>
                Chỉ các quyền về công việc trong dự án mới đặt được ở đây (review, finding, khiếu nại, task, testcase, tài liệu, bộ tiêu chí,
                DPI, báo cáo). Cột “Đặt trong dự án” ở <a href="#reference">bảng tra</a> ghi rõ.
              </li>
              <li>
                Manager dự án chỉ cấp được quyền chính mình đang có trên cả dự án, không tự cấp cho mình, không đặt quyền cho admin, Quản lý
                tổng hay Manager dự án khác.
              </li>
              <li>Người mất quyền vào dự án thì quyền trong dự án thôi có hiệu lực; được cho vào lại thì có lại.</li>
            </ul>
          </section>

          <section id="rules" className="card">
            <h2>10. Quyền nhạy cảm và luật chung</h2>
            <h3>Quyền nhạy cảm</h3>
            <p>
              Quyền chạm tới dữ liệu cá nhân của người khác (đánh giá, hồ sơ tháng, DPI, báo cáo thành viên, trạng thái online, audit log…) có
              nhãn <span className="pill warn">Nhạy cảm</span>. Khi cấp mới hoặc nới bậc, màn hình hỏi xác nhận và thay đổi được ghi vào audit
              log. “Xem kết quả review” và “Ghi giờ làm” chỉ nhạy cảm từ bậc Team trở lên.
            </p>
            <h3>Luật không bộ quyền nào vượt được</h3>
            <ul>
              <li>Không ai tự duyệt việc của mình: khiếu nại, yêu cầu đóng finding, đóng finding thủ công.</li>
              <li>Chỉ tác giả mới khiếu nại hoặc gửi yêu cầu đóng finding của mình; chỉ người gửi mới rút yêu cầu.</li>
              <li>Ngân sách LLM và cổng gửi code ra LLM bên ngoài áp dụng cho mọi người, kể cả admin.</li>
              <li>Hệ thống luôn còn ít nhất một admin đang hoạt động.</li>
              <li>
                Người được giao quyền phân quyền mà không phải admin: không cấp quyền mình không có, không cấp rộng hơn bậc của mình, không
                tự cấp cho mình.
              </li>
            </ul>
            <h3>Theo dõi</h3>
            <p>
              Mọi thay đổi bộ quyền và mọi lần xem dữ liệu cá nhân của người khác đều ghi audit log. Người có quyền “Xem audit log” đọc ở menu{" "}
              <Link href="/audit-log">Audit log</Link>: bậc Dự án thấy nhật ký của dự án mình quản lý, bậc Tất cả thấy cả thay đổi phân quyền
              và tài khoản.
            </p>
          </section>

          <section id="faq" className="card">
            <h2>11. Tình huống thường gặp</h2>
            {FAQ.map(([q, a]) => (
              <div key={q}>
                <h3>{q}</h3>
                <p>{a}</p>
              </div>
            ))}
          </section>

          <section id="reference" className="card">
            <h2>12. Bảng tra mọi quyền</h2>
            <p>
              Mỗi ô là bậc mà bộ có sẵn đó giữ theo mặc định khi cài đặt; “Có” là quyền không có phạm vi; “–” là không có. Admin có thể đã
              sửa các bộ này: số liệu thật của hệ thống bạn xem ở Admin › Phân quyền, của riêng bạn ở{" "}
              <Link href="/me/permissions">Quyền của tôi</Link>.
            </p>
            <p className="muted">
              QL dự án = Quản lý dự án, QL tổng = Quản lý tổng, QT dự án = Quản trị dự án (Lead / Manager dự án).
            </p>
            {catalog.groups.map((g) => (
              <div key={g.name}>
                <h3>{g.name}</h3>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Quyền</th>
                        <th>Bậc chọn được</th>
                        {COLUMNS.map(([role, short]) => (
                          <th key={role}>{short}</th>
                        ))}
                        <th>Đặt trong dự án</th>
                        <th>Ghi chú</th>
                      </tr>
                    </thead>
                    <tbody>
                      {g.permissions.map((p) => {
                        const defaults = p.defaults;
                        const notes = [
                          p.managed_team ? "Team gồm cả team mình manage" : null,
                          p.sensitive && p.sensitive_from ? `Nhạy cảm từ bậc ${scopeLabel(p.sensitive_from)}` : null,
                        ].filter(Boolean);
                        return (
                          <tr key={p.key}>
                            <td>
                              {p.label}{" "}
                              {p.sensitive && !p.sensitive_from && <span className="pill warn">Nhạy cảm</span>}
                              <div className="muted small">
                                <code>{p.key}</code>
                              </div>
                            </td>
                            <td>{p.scopes.length ? p.scopes.map(scopeLabel).join(", ") : "Có / không"}</td>
                            {COLUMNS.map(([role]) => (
                              <td key={role}>{defaults[role] ? scopeLabel(defaults[role]) : "–"}</td>
                            ))}
                            <td>{p.project_set ? "Được" : "–"}</td>
                            <td>{notes.join("; ")}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
            <h3>Quyền chưa bộ có sẵn nào giữ</h3>
            <p>Chỉ admin làm được, cho tới khi admin đưa quyền vào một bộ tự tạo hoặc tick cho một người:</p>
            <ul>
              {UNHELD.map((p) => (
                <li key={p.key}>
                  {p.label} <span className="muted small">({p.group})</span>
                </li>
              ))}
            </ul>
          </section>
        </div>
      </div>
    </>
  );
}
