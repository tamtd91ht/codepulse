"""The permission catalog (docs/specs/21 §4): every right a permission set may hold, and what
the built-in sets hold by default. Adding a feature = adding a line here (and to its tests).

A permission is a `flag` (held or not) or `scoped`: held over own work, the teams one leads or
manages, the dự án one manages, or everything one can access (docs/specs/21 §2).
"""

from dataclasses import dataclass
from typing import Literal

Scope = Literal["own", "team", "project", "all"]
SCOPES: tuple[Scope, ...] = ("own", "team", "project", "all")
FLAG = "flag"  # the "scope" of a flag permission when held
RANK: dict[str, int] = {"own": 1, "team": 2, "project": 3, "all": 4, FLAG: 4}

AutoRole = Literal[
    "member", "lead", "manager", "project_manager", "manage_all", "project_admin", "tester"
]
AUTO_ROLES: tuple[AutoRole, ...] = (
    "member",
    "lead",
    "manager",
    "project_manager",
    "manage_all",
    "project_admin",
    "tester",
)


@dataclass(frozen=True)
class Permission:
    key: str
    group: str  # the feature, as the admin screen groups them
    label: str
    scopes: tuple[Scope, ...] = ()  # empty: a flag
    sensitive: bool = False  # touches one person's data: confirmed and audited when granted
    # Whether "team" also reaches the people of the teams one only manages (role manager), not
    # just those one leads: a manager sees team aggregates, never per-person data (Phase 0), so
    # only the close-request decisions a manager made before spec 21 say yes.
    managed_team: bool = False
    # docs/specs/21 §14: sensitive only from this scope up (one's own reviews or hours are not
    # personal data of someone else; a team's are). None: at every scope, when `sensitive`.
    sensitive_from: Scope | None = None

    @property
    def is_flag(self) -> bool:
        return not self.scopes

    def sensitive_at(self, scope: str) -> bool:
        """Granting this permission at `scope` is confirmed and audited as sensitive."""
        if not self.sensitive:
            return False
        return self.sensitive_from is None or RANK.get(scope, 0) >= RANK[self.sensitive_from]


def _p(
    key: str,
    group: str,
    label: str,
    scopes: str = "",
    sensitive: bool = False,
    managed_team: bool = False,
    sensitive_from: Scope | None = None,
) -> Permission:
    return Permission(
        key,
        group,
        label,
        tuple(scopes.split()) if scopes else (),  # type: ignore[arg-type]
        sensitive or sensitive_from is not None,
        managed_team,
        sensitive_from,
    )


CATALOG: tuple[Permission, ...] = (
    _p("overview.view", "Tổng quan", "Xem Tổng quan dự án"),
    _p("insights.view", "Luồng làm việc", "Xem Luồng làm việc"),
    _p("members.view", "Thành viên", "Xem trang Thành viên"),
    _p("evaluation.view", "Thành viên", "Xem đánh giá từng người", "own team project all", True),
    _p(
        "metrics.person",
        "Thành viên",
        "Xem điểm tuần lưu sẵn của một người",
        "own team project all",
        True,
    ),
    _p(
        "metrics.team",
        "Thành viên",
        "Xem chỉ số team, hotspot, bảng xếp hạng, báo cáo",
        "own team all",
        managed_team=True,
    ),
    # docs/specs/23 §9: the member report (overview of many people, one person's detail) and its
    # Excel export. The scope says whose numbers one sees; export needs the view as well.
    _p(
        "report.member",
        "Báo cáo thành viên",
        "Xem báo cáo thành viên (tổng quan và chi tiết)",
        "own team project all",
        True,
    ),
    # §14: the file holds what `report.member` shows, so it is as sensitive.
    _p("report.export", "Báo cáo thành viên", "Xuất Excel báo cáo thành viên", sensitive=True),
    # docs/specs/26 §13.2: the Claude Code (MCP) report, scoped like `report.member`; its call
    # log is admins' only. A coaching signal, never part of DPI or review scores.
    _p(
        "report.mcp",
        "Tích hợp MCP",
        "Xem báo cáo tích hợp MCP (Claude Code) và xuất Excel",
        "own team project all",
        True,
    ),
    # §14: making one's own Claude Code (MCP) / API tokens. Tokens already made keep working
    # without it, and anyone may always revoke their own.
    _p("mcp.self", "Tích hợp MCP", "Tạo token MCP (Claude Code) / API của mình"),
    # 2026-12-18 audit: the call log of every tool call (docs/specs/26 §13.2) was admins' only by
    # role; now a right an admin can delegate.
    _p(
        "report.mcp_calls",
        "Tích hợp MCP",
        "Xem nhật ký gọi tool MCP của mọi người",
        sensitive=True,
    ),
    # §14: other people's findings feed their scores: sensitive from "team" up.
    _p(
        "review.view",
        "Review",
        "Xem kết quả review và finding",
        "own team project all",
        sensitive_from="team",
    ),
    _p("review.request", "Review", "Yêu cầu review commit/MR", "own project all"),
    _p("review.rerun", "Review", "Chạy lại review (tốn ngân sách LLM)", "project all"),
    _p("review.author", "Review", "Gắn tác giả cho review", "project all"),
    _p("finding.close_request", "Đóng finding", "Gửi yêu cầu đóng finding của mình", "own"),
    _p(
        "finding.close_decide",
        "Đóng finding",
        "Chạy review / từ chối / xác nhận yêu cầu đóng",
        "team project all",
        managed_team=True,
    ),
    _p(
        "finding.lower_far",
        "Đóng finding",
        "Hạ critical thẳng xuống low",
        "team project all",
        managed_team=True,
    ),
    # §14: "project" = the findings in the repos of a dự án one manages.
    _p("finding.close_manual", "Đóng finding", "Đóng / mở lại finding thủ công", "project all"),
    _p("dispute.raise", "Khiếu nại", "Khiếu nại finding của mình", "own"),
    _p("dispute.decide", "Khiếu nại", "Duyệt khiếu nại", "team project all"),
    _p("dispute.ai_check", "Khiếu nại", "Nhờ AI phân tích khiếu nại", "team project all"),
    _p("evidence.view", "Hồ sơ tháng", "Xem hồ sơ tháng", "own team project all", True),
    _p("evidence.edit_self", "Hồ sơ tháng", "Viết phần của mình trong hồ sơ", "own"),
    _p(
        "evidence.lead",
        "Hồ sơ tháng",
        "Nhận xét, chốt, bản nháp AI của hồ sơ",
        "team project all",
        True,
    ),
    # docs/specs/25 §7: the monthly DPI scorecard and its cycle.
    _p("dpi.view", "DPI", "Xem scorecard DPI", "own team project all", True),
    _p("dpi.self", "DPI", "Tự khai, gửi bước tự đánh giá", "own"),
    _p("dpi.dispute", "DPI", "Khiếu nại một chỉ số DPI của mình", "own"),
    _p("dpi.assess", "DPI", "Chấm 30 điểm quản lý, duyệt tự khai", "team project all", True),
    _p("dpi.distribution", "DPI", "Xem phân phối điểm DPI (không theo từng người)", "team all"),
    _p("dpi.calibrate", "DPI", "Hiệu chỉnh điểm DPI từng người", "team project all", True),
    _p("dpi.final_view", "DPI", "Xem scorecard DPI đã chốt (HR)", sensitive=True),
    _p("dpi.defects", "DPI", "Xác nhận RCA lỗi production", "team project all"),
    _p("dpi.admin", "DPI", "Cấu hình rubric, profile, level, cờ chạy thử"),
    # 2026-12-18 audit: peer feedback had no right of its own (everyone, always).
    _p("dpi.peer", "DPI", "Gửi phản hồi đồng nghiệp (DPI)"),
    # docs/specs/27 §11: the Jira connection (URL, token), Jira projects, field mapping, the
    # DPI task source and "sync now". No built-in set holds it: admins, or a set granting it.
    _p(
        "jira.admin",
        "Tích hợp Jira",
        "Cấu hình kết nối Jira (URL, token), dự án Jira, quy đổi trường, nguồn task DPI",
    ),
    # §14: the Task Jira screen had no right of its own. Reading covers the dự án one sees (as
    # tasks.view does); changing an issue's status on Jira and linking other people's commits
    # was the dự án manager's: "project" = the dự án one manages, "all" = every dự án one sees.
    _p("jira.view", "Tích hợp Jira", "Xem Task Jira đã đồng bộ của các dự án mình xem được"),
    _p(
        "jira.sync",
        "Tích hợp Jira",
        "Chuyển trạng thái issue trên Jira, liên kết / gỡ commit của người khác với issue",
        "project all",
    ),
    # docs/specs/29: Tài liệu dự án. Reading covers the dự án one sees; editing: the dự án one
    # manages (project) or every dự án one sees (all).
    _p("docs.view", "Tài liệu dự án", "Xem tài liệu dự án"),
    _p(
        "docs.edit",
        "Tài liệu dự án",
        "Thêm, sửa, tải phiên bản mới tài liệu dự án",
        "project all",
    ),
    # §14: taking a document out of everyone's list (and bringing it back) is its own right.
    _p("docs.archive", "Tài liệu dự án", "Lưu trữ / khôi phục tài liệu dự án", "project all"),
    # docs/specs/35 §2: DocStudio. QA imports and generates; Lead / BA approve; admin sets up.
    _p(
        "docstudio.use",
        "DocStudio",
        "Import nghiệp vụ, sinh BRD / SRS / test case / script automation, sửa bản nháp",
        "project all",
    ),
    _p(
        "docstudio.approve",
        "DocStudio",
        "Duyệt nghiệp vụ vào kho, rollback kho, duyệt tài liệu, đưa test case vào Testcase, tạo MR",
        "project all",
    ),
    _p("docstudio.config", "DocStudio", "Cấu hình mẫu BRD / SRS và repo automation"),
    # docs/specs/30 §2 (user 2026-11-12: "bổ sung module testcase vào bộ quyền"), roles as in
    # TestRail: who designs cases, who runs tests, who leads the testing.
    _p("tests.view", "Testcase", "Xem testcase, test run, test plan, milestone"),
    _p(
        "tests.edit",
        "Testcase",
        "Thiết kế testcase: thêm, sửa, nhập, thư mục, bước dùng chung, AI sinh / rà soát",
        "team project all",
        managed_team=True,
    ),
    # §15.9 (G7): deleting and approving are their own rights.
    _p(
        "tests.delete",
        "Testcase",
        "Xoá testcase, bộ testcase, thư mục",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.approve",
        "Testcase",
        "Duyệt / từ chối testcase khi dự án bật quy trình duyệt",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.run",
        "Testcase",
        "Ghi kết quả test (Passed / Failed / Blocked / Retest) cho mọi test của dự án "
        "(team: test giao cho người trong team mình lead / manage)",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.manage",
        "Testcase",
        "Tạo, sửa, đóng, xoá test run / test plan, milestone, cấu hình; phân tích MR bằng AI",
        "team project all",
        managed_team=True,
    ),
    # §14: files leave the system, so exporting is a right apart from reading. "project" = the
    # dự án one manages, "all" = every dự án one sees.
    _p(
        "tests.export",
        "Testcase",
        "Xuất testcase, test run, báo cáo test, truy vết, nhật ký thay đổi (Excel / CSV)",
        "project all",
    ),
    # docs/specs/31 §4.1: CodePulse's own task tracker (Task), its rights split as Jira's
    # permission scheme (user 2026-11-16: "phân quyền cho menu này, giống phân quyền jira").
    # own = tasks one reported or is assigned; project = tasks of a dự án one manages; all =
    # tasks of every dự án one sees. tasks.manage over a dự án holds every task right there.
    _p("tasks.view", "Task", "Xem task (Browse): menu Task, bảng, backlog, báo cáo, theo dõi"),
    _p("tasks.create", "Task", "Tạo task (Create issues)"),
    _p(
        "tasks.edit",
        "Task",
        "Sửa task (Edit issues): tiêu đề, mô tả, trường, sprint, AI soạn",
        "own team project all",
        managed_team=True,
    ),
    _p(
        "tasks.assign",
        "Task",
        "Giao task / đổi người làm (Assign issues)",
        "own team project all",
        managed_team=True,
    ),
    _p(
        "tasks.transition",
        "Task",
        "Chuyển trạng thái, kéo thả trên bảng (Transition issues)",
        "own team project all",
        managed_team=True,
    ),
    _p(
        "tasks.delete",
        "Task",
        "Xoá task (Delete issues; own: task mình tạo)",
        "own team project all",
        managed_team=True,
    ),
    _p("tasks.comment", "Task", "Bình luận (Add comments)"),
    _p("tasks.attach", "Task", "Đính kèm file, ảnh, dán ảnh chụp màn hình (Create attachments)"),
    # §14: other people's hours are personal data: sensitive from "team" up.
    _p(
        "tasks.worklog",
        "Task",
        "Ghi giờ làm (Work on issues)",
        "own team project all",
        managed_team=True,
        sensitive_from="team",
    ),
    _p(
        "tasks.link",
        "Task",
        "Liên kết task, commit, MR, tạo branch (Link issues)",
        "own team project all",
        managed_team=True,
    ),
    _p(
        "tasks.moderate",
        "Task",
        "Sửa / xoá bình luận, file, giờ làm của người khác (Edit / delete all …)",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tasks.sprint",
        "Task",
        "Lập, bắt đầu, đóng sprint (Manage sprints)",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tasks.manage",
        "Task",
        "Quản trị Task của dự án (Administer projects): bật Task, trạng thái, luật git, "
        "phiên bản, trường tuỳ biến; giữ mọi quyền Task ở dự án đó",
        "team project all",
        managed_team=True,
    ),
    _p("tasks.export", "Task", "Xuất danh sách task ra CSV", "project all"),
    # 2026-12-18 audit: deleting someone else's saved template was admins' only by role.
    _p("tasks.templates", "Task", "Quản lý thư viện mẫu Task (xoá mẫu đã lưu của người khác)"),
    _p("knowledge.view", "Tiền đề review", "Xem Tiền đề review của repo"),
    _p(
        "knowledge.edit",
        "Tiền đề review",
        "Làm mới, duyệt, sửa Tiền đề review và hồ sơ dự án",
        "project all",
    ),
    _p("knowledge.shared", "Tiền đề review", "Repo .claude dùng chung và làm mới hồ sơ dự án"),
    # docs/specs/22 §5: making the sets is an admin's; giving them to a dự án is its manager's.
    _p("criteria.manage", "Bộ tiêu chí", "Tạo, sửa, nhân bản, lưu trữ bộ tiêu chí"),
    _p("criteria.assign", "Bộ tiêu chí", "Gán bộ tiêu chí cho dự án, tính lại điểm", "project all"),
    # docs/specs/22 §11: the sets of one dự án, made by its Lead / Manager dự án; no other dự án
    # sees or uses them. The shared sets stay criteria.manage's.
    _p(
        "project.criteria",
        "Bộ tiêu chí",
        "Tạo, sửa, nhân bản, lưu trữ bộ tiêu chí riêng của dự án",
        "project all",
    ),
    _p("gitlab_members.import", "Người & Team", "Tra cứu, nhập người từ GitLab"),
    _p("telegram.self", "Telegram", "Liên kết Telegram của mình"),
    _p("assistant.use", "Trợ lý", "Dùng trợ lý Stetho"),
    # docs/specs/28: Stetho's knowledge base (documents, saved answers, web lookup). No built-in
    # set holds it: admins, or a set an admin grants it in.
    _p(
        "assistant.train",
        "Trợ lý",
        "Dạy Stetho: nhập tài liệu (file, link), lưu câu trả lời làm tri thức, bật tra web",
    ),
    # docs/specs/21 §10: setting a dự án up without being admin. "project" = every dự án one
    # manages (a Lead / Manager dự án always holds a manage grant); "all" = every dự án one sees.
    _p(
        "project.setup",
        "Quản trị dự án",
        "Thêm repo, cấu hình repo, repo .claude, file quy tắc, quy tắc review của dự án",
        "project all",
    ),
    # docs/specs/21 §13: the dự án's own permission sets, and ticking rights for its people,
    # within what one holds there. "project" = the dự án one is Manager dự án of; "all" = every
    # dự án one sees.
    _p(
        "project.permissions",
        "Quản trị dự án",
        "Phân quyền trong dự án: bộ quyền riêng của dự án, đặt quyền cho người trong dự án",
        "project all",
        True,
    ),
    # §14: who sees the dự án and who its Leads are, on the dự án one sets up. "project" = the
    # dự án one is Manager dự án of (what the Manager always did, now a right an admin can take
    # away or give); "all" = every dự án one sets up. Other managers and Managers stay the
    # admins' to name.
    _p(
        "project.members",
        "Quản trị dự án",
        "Thêm, bớt người xem dự án và Lead dự án (không tạo tài khoản, không cấp quyền manage)",
        "project all",
    ),
    # docs/specs/32: Phản ánh & Đề xuất. Everyone sends; only admins (or a set an admin grants
    # it in) read every report, triage and export them.
    _p("feedback.submit", "Phản ánh & Đề xuất", "Gửi phản ánh, đề xuất; xem phản ánh của mình"),
    _p(
        "feedback.manage",
        "Phản ánh & Đề xuất",
        "Xem mọi phản ánh, phân loại, đổi trạng thái, export cho agent code",
    ),
    # docs/specs/33: who is online, away or offline and for how long. own = one's own times (so
    # everyone sees what is recorded about them); team = the people one leads or manages; all =
    # everyone. Monitoring only: never a part of DPI or of any score.
    _p(
        "presence.view",
        "Trạng thái online",
        "Xem trạng thái online / vắng / offline và thời lượng từng người",
        "own team project all",
        True,
        managed_team=True,
    ),
    # §14: the audit log had no reader but the database. "project" = the rows of the dự án one
    # manages; "all" = every row, the system-wide ones (permission sets, accounts) included.
    _p(
        "audit.view",
        "Quản trị",
        "Xem audit log: thay đổi cấu hình, phân quyền, lượt xem dữ liệu cá nhân",
        "project all",
        True,
    ),
    _p("admin.connections", "Quản trị", "Kết nối GitLab"),
    _p(
        "admin.projects",
        "Quản trị",
        "Dự án và repo: tạo, gom, theo dõi, sync, webhook, cấp quyền dự án",
    ),
    _p("admin.people", "Quản trị", "Người, team, tài khoản Git", sensitive=True),
    _p("admin.llm", "Quản trị", "LLM, token, chi phí"),
    _p("admin.review_settings", "Quản trị", "Cấu hình review"),
    _p("admin.insights", "Quản trị", "Đồng bộ Insights, cấu trúc repo bằng AI"),
    _p("admin.notifications", "Quản trị", "Webhook, bot Telegram"),
    _p("admin.commands", "Quản trị", "Chạy command .claude"),
    _p("admin.purge", "Quản trị", "Xoá dữ liệu"),
    _p("admin.permissions", "Quản trị", "Tạo, sửa, gán bộ quyền", sensitive=True),
    # 2026-12-18 audit: the admin screens that were still admin-by-role. Targets stay guarded:
    # never an admin, a Quản lý tổng or a holder of admin.* (§8.8); "sign everyone out" stays
    # the admins'.
    _p(
        "admin.access",
        "Quản trị",
        "Token và phiên đăng nhập của người khác: xem, thu hồi, buộc đăng xuất",
        sensitive=True,
    ),
    # Sensitive: the open transactions show query text, which may hold literal values.
    _p(
        "admin.system",
        "Quản trị",
        "Hệ thống: transaction DB đang mở, truy vấn chậm",
        sensitive=True,
    ),
    _p("usage.view", "Quản trị", "Thống kê sử dụng (ẩn danh)"),
)
BY_KEY: dict[str, Permission] = {p.key: p for p in CATALOG}

# docs/specs/31 §21.5 (R1b): the permissions held over a whole dự án, not over one person's work.
# Their "team" scope reaches the dự án where someone of a team one leads (or manages: catalog
# `managed_team`) holds a project grant, among the dự án one sees; "project" reaches those too
# (merging sets keeps the widest scope, which must not lose the team's dự án) and the dự án one
# manages; "all" every dự án one sees. `Principal.covers_project` checks them.
PROJECT_TEAM_KEYS: frozenset[str] = frozenset(
    {
        "tests.edit",
        "tests.approve",
        "tests.manage",
        "tests.delete",
        "tasks.sprint",
        "tasks.manage",
    }
)


# docs/specs/21 §13: what a dự án's own set may hold. Rights over the work done in one dự án
# (its reviews, findings, disputes, tasks, tests, documents, criteria, and the people working in
# it), each held over the whole dự án; checked in one place (`Principal.holds_in` and the helpers
# built on it). Never the system-wide rights (admin.*, criteria.manage, the shared .claude repo,
# Stetho, Telegram, feedback), never a flag (it would hold in every dự án), never the right to
# set the dự án up or to hand out rights in it (those stay the admin's to give).
PROJECT_ASSIGNABLE: frozenset[str] = frozenset(
    {
        "evaluation.view",
        "report.member",
        "review.view",
        "review.request",
        "review.rerun",
        "review.author",
        "finding.close_decide",
        "finding.lower_far",
        "dispute.decide",
        "dispute.ai_check",
        "dpi.view",
        "dpi.assess",
        "dpi.defects",
        "docs.edit",
        "docs.archive",
        "docstudio.use",
        "docstudio.approve",
        "jira.sync",
        "tests.export",
        "tasks.export",
        "tests.edit",
        "tests.delete",
        "tests.approve",
        "tests.run",
        "tests.manage",
        "tasks.edit",
        "tasks.assign",
        "tasks.transition",
        "tasks.delete",
        "tasks.worklog",
        "tasks.link",
        "tasks.moderate",
        "tasks.sprint",
        "tasks.manage",
        "knowledge.edit",
        "criteria.assign",
        "project.criteria",
    }
)
# The one scope a dự án's set holds a right at: the whole of that dự án.
PROJECT_SCOPE = "project"


@dataclass(frozen=True)
class BuiltinSet:
    auto_role: AutoRole
    name: str
    description: str
    items: dict[str, str]  # key -> scope, or FLAG


# docs/specs/21 §4 "Mặc định": the behaviour before spec 21, one set per role.
BUILTIN_SETS: tuple[BuiltinSet, ...] = (
    BuiltinSet(
        "member",
        "Thành viên",
        "Mọi người đang hoạt động: việc của chính mình.",
        {
            "overview.view": FLAG,
            "evaluation.view": "own",
            "report.member": "own",
            "report.mcp": "own",
            "report.export": FLAG,
            "metrics.person": "own",
            "review.view": "own",
            "review.request": "own",
            "metrics.team": "own",
            "finding.close_request": "own",
            "dispute.raise": "own",
            "evidence.view": "own",
            "evidence.edit_self": "own",
            "dpi.view": "own",
            "dpi.self": "own",
            "dpi.dispute": "own",
            "knowledge.view": FLAG,
            "telegram.self": FLAG,
            "docs.view": FLAG,
            "tests.view": FLAG,
            "tasks.view": FLAG,
            "tasks.create": FLAG,
            "tasks.edit": "own",
            "tasks.assign": "own",
            "tasks.transition": "own",
            "tasks.comment": FLAG,
            "tasks.attach": FLAG,
            "tasks.worklog": "own",
            "tasks.link": "own",
            "feedback.submit": FLAG,
            "presence.view": "own",
            # §14: what everyone could do before these were rights of their own.
            "jira.view": FLAG,
            "mcp.self": FLAG,
            "tasks.export": "all",
            "tests.export": "all",
            # 2026-12-18: everyone could always send peer feedback.
            "dpi.peer": FLAG,
        },
    ),
    BuiltinSet(
        "lead",
        "Lead",
        "Lead của một team: thấy và duyệt việc của người trong team mình.",
        {
            "insights.view": FLAG,
            "members.view": FLAG,
            "evaluation.view": "team",
            "report.member": "team",
            "report.mcp": "team",
            "report.export": FLAG,
            "metrics.person": "team",
            "metrics.team": "team",
            "review.view": "team",
            "finding.close_decide": "team",
            "dispute.decide": "team",
            "dispute.ai_check": "team",
            "evidence.view": "team",
            "evidence.lead": "team",
            "dpi.view": "team",
            "dpi.assess": "team",
            "dpi.defects": "team",
            # docs/specs/31 §20.0 (R1): the tasks of the people one leads or manages.
            "tasks.edit": "team",
            "tasks.assign": "team",
            "tasks.transition": "team",
            "tasks.worklog": "team",
            "tasks.link": "team",
            "tasks.moderate": "team",
            "tests.run": "team",
            "presence.view": "team",
        },
    ),
    BuiltinSet(
        "manager",
        "Manager",
        "Manager của team (và team con): chỉ số tổng hợp của team, duyệt yêu cầu đóng finding.",
        {
            "insights.view": FLAG,
            "members.view": FLAG,
            "metrics.team": "team",
            "finding.close_decide": "team",
            "finding.lower_far": "team",
            "assistant.use": FLAG,
            "dpi.distribution": "team",
            "presence.view": "team",
        },
    ),
    BuiltinSet(
        "project_manager",
        "Quản lý dự án",
        "Có quyền manage ở dự án: thấy và xử lý việc của mọi người trong dự án đó.",
        {
            "insights.view": FLAG,
            "members.view": FLAG,
            "evaluation.view": "project",
            "report.member": "project",
            "report.mcp": "project",
            "report.export": FLAG,
            "review.view": "project",
            "review.request": "project",
            "review.rerun": "project",
            "review.author": "project",
            "knowledge.edit": "project",
            "criteria.assign": "project",
            "dpi.view": "project",
            "dpi.defects": "project",
            "jira.sync": "project",
            "docs.archive": "project",
            "docs.view": FLAG,
            "docs.edit": "project",
            "docstudio.use": "project",
            "docstudio.approve": "project",
            "tests.view": FLAG,
            "tests.edit": "project",
            "tests.delete": "project",
            "tests.approve": "project",
            "tests.run": "project",
            "tests.manage": "project",
            "tasks.view": FLAG,
            "tasks.create": FLAG,
            "tasks.edit": "project",
            "tasks.assign": "project",
            "tasks.transition": "project",
            "tasks.delete": "project",
            "tasks.comment": FLAG,
            "tasks.attach": FLAG,
            "tasks.worklog": "project",
            "tasks.link": "project",
            "tasks.moderate": "project",
            "tasks.sprint": "project",
            "tasks.manage": "project",
        },
    ),
    BuiltinSet(
        "manage_all",
        "Quản lý tổng",
        "Quản lý mọi dự án (không phải admin: không vào màn Quản trị).",
        {
            "insights.view": FLAG,
            "members.view": FLAG,
            "evaluation.view": "all",
            "report.member": "all",
            "report.mcp": "all",
            "report.export": FLAG,
            "review.view": "all",
            "review.request": "all",
            "review.rerun": "all",
            "review.author": "all",
            "knowledge.edit": "all",
            "criteria.assign": "all",
            "dpi.view": "all",
            "dpi.distribution": "all",
            "dpi.calibrate": "all",
            "dpi.defects": "all",
            "jira.sync": "all",
            "docs.archive": "all",
            "docs.view": FLAG,
            "docs.edit": "all",
            "docstudio.use": "all",
            "docstudio.approve": "all",
            "tests.view": FLAG,
            "tests.edit": "all",
            "tests.delete": "all",
            "tests.approve": "all",
            "tests.run": "all",
            "tests.manage": "all",
            "tasks.view": FLAG,
            "tasks.create": FLAG,
            "tasks.edit": "all",
            "tasks.assign": "all",
            "tasks.transition": "all",
            "tasks.delete": "all",
            "tasks.comment": FLAG,
            "tasks.attach": FLAG,
            "tasks.worklog": "all",
            "tasks.link": "all",
            "tasks.moderate": "all",
            "tasks.sprint": "all",
            "tasks.manage": "all",
        },
    ),
    # docs/specs/21 §10: the Lead / Manager of a dự án (project_grants.admin_role) sets it up.
    BuiltinSet(
        "project_admin",
        "Quản trị dự án",
        "Lead / Manager của một dự án: thêm repo, cấu hình repo, repo .claude, file quy tắc và "
        "quy tắc review của dự án đó.",
        {
            "project.setup": "project",
            "project.criteria": "project",
            "project.permissions": "project",
            "project.members": "project",
        },
    ),
    # docs/specs/31 §21.0 (R2): users.is_tester, or a current member of a team with is_qa.
    BuiltinSet(
        "tester",
        "Tester",
        "Người có cờ tester hoặc ở team QA: viết và chạy testcase, báo bug thành task.",
        {
            "overview.view": FLAG,
            "tests.view": FLAG,
            "tests.edit": "all",
            "tests.run": "all",
            "tasks.view": FLAG,
            "tasks.create": FLAG,
            "tasks.edit": "own",
            "tasks.assign": "own",
            "tasks.transition": "own",
            "tasks.comment": FLAG,
            "tasks.attach": FLAG,
            "tasks.worklog": "own",
            "tasks.link": "own",
            "docs.view": FLAG,
            "docstudio.use": "all",
        },
    ),
)


def valid_item(key: str, scope: str) -> bool:
    perm = BY_KEY.get(key)
    if perm is None:
        return False
    return scope == FLAG if perm.is_flag else scope in perm.scopes


def merge(items: list[tuple[str, str]]) -> dict[str, str]:
    """The union of set items: each permission at its widest scope; unknown or invalid items
    (a permission removed from the catalog) are dropped."""
    out: dict[str, str] = {}
    for key, scope in items:
        if not valid_item(key, scope):
            continue
        if key not in out or RANK[scope] > RANK[out[key]]:
            out[key] = scope
    return out


def everything() -> dict[str, str]:
    """An admin's permissions: all of them, at their widest."""
    return {p.key: FLAG if p.is_flag else p.scopes[-1] for p in CATALOG}
