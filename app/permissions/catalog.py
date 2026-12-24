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
    _p(
        "review.rerun",
        "Review",
        "Chạy lại review lỗi, bị bỏ qua hoặc bị treo (tốn ngân sách LLM)",
        "project all",
    ),
    # §18 (2026-12-21): split off review.rerun.
    _p(
        "review.new_round",
        "Review",
        "Review lại review đã xong thành vòng mới: kết quả cũ bị thay, điểm có thể đổi (tốn LLM)",
        "project all",
    ),
    _p(
        "review.oversize",
        "Review",
        "Review thay đổi vượt giới hạn số dòng (tốn nhiều ngân sách LLM)",
        "project all",
    ),
    _p("review.author", "Review", "Gắn tác giả cho review", "project all"),
    _p("finding.close_request", "Đóng finding", "Gửi yêu cầu đóng finding của mình", "own"),
    _p(
        "finding.close_decide",
        "Đóng finding",
        "Từ chối / xác nhận yêu cầu đóng; đóng finding đã xác định không phải lỗi",
        "team project all",
        managed_team=True,
    ),
    # §18 (2026-12-21): split off finding.close_decide.
    _p(
        "finding.close_check",
        "Đóng finding",
        "Chạy AI review kiểm tra yêu cầu đóng (tốn ngân sách LLM)",
        "team project all",
        managed_team=True,
    ),
    _p(
        "finding.close_override",
        "Đóng finding",
        "Vẫn đóng finding khi AI kiểm tra kết luận chưa đạt (ghi lý do)",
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
        "Viết nhận xét, thêm bằng chứng, mục tiêu trong hồ sơ của người khác",
        "team project all",
        True,
    ),
    # §18 (2026-12-21): split off evidence.lead.
    _p(
        "evidence.close",
        "Hồ sơ tháng",
        "Trả lại, chốt (đã xem) và chia sẻ hồ sơ cho người được đánh giá",
        "team project all",
        True,
    ),
    _p(
        "evidence.ai_draft",
        "Hồ sơ tháng",
        "Nhờ AI nháp nhận xét hồ sơ (tốn LLM)",
        "team project all",
        True,
    ),
    # docs/specs/25 §7: the monthly DPI scorecard and its cycle.
    _p("dpi.view", "DPI", "Xem scorecard DPI", "own team project all", True),
    _p("dpi.self", "DPI", "Tự khai, gửi bước tự đánh giá", "own"),
    _p("dpi.dispute", "DPI", "Khiếu nại một chỉ số DPI của mình", "own"),
    _p(
        "dpi.assess",
        "DPI",
        "Chấm 30 điểm quản lý, duyệt tự khai, xác nhận comment review",
        "team project all",
        True,
    ),
    # §18 (2026-12-21): split off dpi.assess.
    _p("dpi.suggest", "DPI", "Nhờ AI gợi ý điểm quản lý (tốn LLM)", "team project all", True),
    _p(
        "dpi.finalize",
        "DPI",
        "Chốt kỳ đánh giá sau 1:1 (kèm kế hoạch tháng sau)",
        "team project all",
        True,
    ),
    _p("dpi.distribution", "DPI", "Xem phân phối điểm DPI (không theo từng người)", "team all"),
    _p("dpi.calibrate", "DPI", "Hiệu chỉnh điểm DPI từng người", "team project all", True),
    _p("dpi.final_view", "DPI", "Xem scorecard DPI đã chốt (HR)", sensitive=True),
    _p("dpi.defects", "DPI", "Xác nhận RCA lỗi production", "team project all"),
    _p("dpi.admin", "DPI", "Cấu hình rubric, profile, level, cờ chạy thử, nguồn task"),
    # §18 (2026-12-21): split off dpi.admin.
    _p("dpi.run", "DPI", "Chạy tính DPI tháng, chạy lại dữ liệu DPI"),
    _p("dpi.lock", "DPI", "Khoá scorecard đã chốt (không mở lại được)"),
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
        "Sửa nội dung, thông tin tài liệu; khôi phục phiên bản; chia sẻ cho dự án khác",
        "project all",
    ),
    # §18: the parts of the old docs.edit with a risk of their own.
    _p("docs.create", "Tài liệu dự án", "Thêm tài liệu mới (soạn hoặc tải file)", "project all"),
    _p("docs.version", "Tài liệu dự án", "Tải file làm phiên bản mới của tài liệu", "project all"),
    _p("docs.ai", "Tài liệu dự án", "Tổng hợp tài liệu từ link bằng AI", "project all"),
    # §14: taking a document out of everyone's list (and bringing it back) is its own right.
    _p("docs.archive", "Tài liệu dự án", "Lưu trữ / khôi phục tài liệu dự án", "project all"),
    # §18.3.8: deleting also needs docs.edit there, as before the split.
    _p(
        "docs.delete",
        "Tài liệu dự án",
        "Xoá hẳn tài liệu (cần cả quyền sửa tài liệu)",
        "project all",
    ),
    # docs/specs/35 §2: DocStudio. QA imports and generates; Lead / BA approve; admin sets up.
    _p("docstudio.view", "DocStudio", "Xem kho nghiệp vụ và tài liệu đã sinh"),
    _p(
        "docstudio.use",
        "DocStudio",
        "Đưa nguồn vào kho (AI đọc, tách mục); chọn mục, gửi duyệt",
        "project all",
    ),
    # §18.3.7: every content made in DocStudio has its own rights to add, change and delete it.
    _p("docstudio.node_add", "DocStudio", "Thêm module, chức năng vào cây", "project all"),
    _p("docstudio.node_edit", "DocStudio", "Đổi tên module, chức năng trong cây", "project all"),
    _p("docstudio.node_delete", "DocStudio", "Xoá module, chức năng khỏi cây", "project all"),
    _p("docstudio.source_add", "DocStudio", "Thêm nguồn", "project all"),
    _p(
        "docstudio.source_edit",
        "DocStudio",
        "Sửa nguồn: thay bản mới, đọc lại, chuyển nơi gắn, theo dõi",
        "project all",
    ),
    _p("docstudio.source_delete", "DocStudio", "Xoá nguồn", "project all"),
    _p("docstudio.import_delete", "DocStudio", "Huỷ bản import của mình", "project all"),
    _p(
        "docstudio.kb_add",
        "DocStudio",
        "Thêm quy tắc vào kho nghiệp vụ bằng tay (không qua duyệt)",
        "project all",
    ),
    _p("docstudio.kb_edit", "DocStudio", "Sửa mục trong kho nghiệp vụ", "project all"),
    _p("docstudio.kb_delete", "DocStudio", "Xoá mục khỏi kho nghiệp vụ", "project all"),
    _p("docstudio.generate", "DocStudio", "Sinh BRD / SRS / biên bản nghiệm thu", "project all"),
    _p(
        "docstudio.generate_tests",
        "DocStudio",
        "Sinh bộ test case và script automation",
        "project all",
    ),
    _p("docstudio.draft", "DocStudio", "Sửa, góp ý bản nháp tài liệu", "project all"),
    _p(
        "docstudio.doc_delete",
        "DocStudio",
        "Xoá tài liệu đã sinh (bản đã duyệt cần thêm quyền duyệt tài liệu)",
        "project all",
    ),
    _p("docstudio.comment_moderate", "DocStudio", "Xoá góp ý của người khác", "project all"),
    _p(
        "docstudio.approve",
        "DocStudio",
        "Duyệt / trả lại nghiệp vụ vào kho; sửa bản import của người khác",
        "project all",
    ),
    _p(
        "docstudio.doc_approve",
        "DocStudio",
        "Duyệt tài liệu đã sinh",
        "project all",
    ),
    _p("docstudio.rollback", "DocStudio", "Rollback kho nghiệp vụ về phiên bản cũ", "project all"),
    _p(
        "docstudio.push_tests",
        "DocStudio",
        "Đưa bộ test case đã duyệt vào Testcase",
        "project all",
    ),
    _p("docstudio.mr", "DocStudio", "Tạo merge request script automation", "project all"),
    _p("docstudio.config", "DocStudio", "Cấu hình mẫu BRD / SRS và repo automation"),
    # docs/specs/30 §2 (user 2026-11-12: "bổ sung module testcase vào bộ quyền"), roles as in
    # TestRail: who designs cases, who runs tests, who leads the testing.
    _p("tests.view", "Testcase", "Xem testcase, test run, test plan, milestone"),
    _p(
        "tests.edit",
        "Testcase",
        "Thêm, sửa testcase",
        "team project all",
        managed_team=True,
    ),
    # §18: the parts of the old tests.edit with a risk of their own, read as tests.edit is.
    _p(
        "tests.import",
        "Testcase",
        "Nhập testcase từ Excel / CSV / file .feature",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.sections",
        "Testcase",
        "Tạo, sửa, chuyển thư mục testcase",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.shared_steps",
        "Testcase",
        "Thêm, sửa bước dùng chung",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.ai",
        "Testcase",
        "AI sinh / rà soát testcase",
        "team project all",
        managed_team=True,
    ),
    # §15.9 (G7): deleting and approving are their own rights.
    _p(
        "tests.delete",
        "Testcase",
        "Xoá testcase",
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
        "Tạo, sửa, đóng test run / test plan; nhập kết quả CI",
        "team project all",
        managed_team=True,
    ),
    # §18: the parts of the old tests.manage with a risk of their own, read as tests.manage is.
    _p(
        "tests.run_delete",
        "Testcase",
        "Xoá test run",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.milestones",
        "Testcase",
        "Thêm, sửa milestone",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.config",
        "Testcase",
        "Cấu hình module của dự án: trường tuỳ biến, trạng thái kết quả, cấu hình môi trường, "
        "cài đặt dự án",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.mr_ai",
        "Testcase",
        "Phân tích ảnh hưởng của merge request bằng AI",
        "team project all",
        managed_team=True,
    ),
    # §18.3.8: one right per content, and deleting apart from adding and editing.
    _p(
        "tests.suites",
        "Testcase",
        "Thêm, sửa, lưu trữ bộ testcase; chia sẻ bộ cho dự án khác",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.suite_delete",
        "Testcase",
        "Xoá bộ testcase (bộ còn testcase: cần thêm quyền xoá testcase)",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.section_delete",
        "Testcase",
        "Xoá thư mục testcase (còn testcase: cần thêm quyền xoá testcase)",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.shared_step_delete",
        "Testcase",
        "Xoá bước dùng chung",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.plan_delete",
        "Testcase",
        "Xoá test plan (plan còn run: cần thêm quyền xoá test run)",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.milestone_delete",
        "Testcase",
        "Xoá milestone",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.baselines",
        "Testcase",
        "Tạo baseline, sửa tên và mô tả baseline",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.baseline_delete",
        "Testcase",
        "Xoá baseline",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tests.schedules",
        "Testcase",
        "Lịch gửi báo cáo test: thêm, sửa, xoá, gửi ngay",
        "team project all",
        managed_team=True,
    ),
    # §14: files leave the system, so exporting is a right apart from reading. "project" = the
    # dự án one manages, "all" = every dự án one sees.
    _p(
        "tests.export",
        "Testcase",
        "Xuất testcase, test run, báo cáo test (Excel / CSV)",
        "project all",
    ),
    _p(
        "tests.export_audit",
        "Testcase",
        "Xuất truy vết và nhật ký thay đổi testcase",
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
        "Quản lý mọi task của dự án: giữ mọi quyền trên task ở đó (sửa, giao, xoá, nội dung của "
        "người khác, gỡ liên kết git tự động), lập sprint, xem Tình trạng bật Task",
        "team project all",
        managed_team=True,
    ),
    # §18 (2026-12-21): split off tasks.manage, the dự án's setup one part at a time.
    _p(
        "tasks.config",
        "Task",
        "Cấu hình Task của dự án: bật Task, mã và loại, trạng thái, ưu tiên, luật git, trường "
        "tuỳ biến, DoD, áp / lưu mẫu",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tasks.versions",
        "Task",
        "Phiên bản: tạo, sửa, phát hành",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tasks.automation",
        "Task",
        "Quy tắc tự động (automation): lưu, chạy thử",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tasks.import",
        "Task",
        "Nhập issue từ Jira; ngừng dùng Jira cho dự án",
        "team project all",
        managed_team=True,
    ),
    # §18.3.8: deleting apart from adding and editing.
    _p(
        "tasks.sprint_delete",
        "Task",
        "Xoá sprint chưa bắt đầu",
        "team project all",
        managed_team=True,
    ),
    _p(
        "tasks.version_delete",
        "Task",
        "Xoá phiên bản",
        "team project all",
        managed_team=True,
    ),
    _p("tasks.export", "Task", "Xuất danh sách task ra CSV", "project all"),
    # 2026-12-18 audit: deleting someone else's saved template was admins' only by role.
    _p("tasks.templates", "Task", "Quản lý thư viện mẫu Task (sửa, xoá mẫu đã lưu của người khác)"),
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
    _p(
        "feedback.delete",
        "Phản ánh & Đề xuất",
        "Xoá phản ánh đã xử lý; của người khác (cần quyền xem mọi phản ánh)",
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

# docs/specs/21 §18: each right split off an older one, and the one it came from. Whoever held
# the older right at a scope holds the new one at the same scope (migration 20261221), so the
# split changes nobody's rights; a set that grants the older right later should grant these too
# to keep today's meaning (the admin screen offers them together).
SPLIT_FROM: dict[str, str] = {
    "tests.import": "tests.edit",
    "tests.sections": "tests.edit",
    "tests.shared_steps": "tests.edit",
    "tests.ai": "tests.edit",
    "tests.run_delete": "tests.manage",
    "tests.milestones": "tests.manage",
    "tests.config": "tests.manage",
    "tests.mr_ai": "tests.manage",
    "tests.export_audit": "tests.export",
    "docs.create": "docs.edit",
    "docs.version": "docs.edit",
    "docs.ai": "docs.edit",
    "docstudio.view": "docs.view",
    "docstudio.generate": "docstudio.use",
    "docstudio.generate_tests": "docstudio.use",
    "docstudio.draft": "docstudio.use",
    "docstudio.doc_approve": "docstudio.approve",
    "docstudio.rollback": "docstudio.approve",
    "docstudio.push_tests": "docstudio.approve",
    "docstudio.mr": "docstudio.approve",
    # Task (migration e8f0a2c4b6d1).
    "tasks.config": "tasks.manage",
    "tasks.versions": "tasks.manage",
    "tasks.automation": "tasks.manage",
    "tasks.import": "tasks.manage",
    # Review (migration fc9bc693eb89).
    "review.new_round": "review.rerun",
    "review.oversize": "review.rerun",
    # Đóng finding (migration feac6c2bf144).
    "finding.close_check": "finding.close_decide",
    "finding.close_override": "finding.close_decide",
    # DPI (migration ffe32e6aeef5).
    "dpi.suggest": "dpi.assess",
    "dpi.finalize": "dpi.assess",
    "dpi.run": "dpi.admin",
    "dpi.lock": "dpi.admin",
    # Hồ sơ tháng (migration ffebf49b0943).
    "evidence.close": "evidence.lead",
    "evidence.ai_draft": "evidence.lead",
    # DocStudio, one right per content and action (migration b70ec6b7c618). The last two come
    # off rights that were split themselves.
    "docstudio.node_add": "docstudio.use",
    "docstudio.node_edit": "docstudio.use",
    "docstudio.node_delete": "docstudio.use",
    "docstudio.source_add": "docstudio.use",
    "docstudio.source_edit": "docstudio.use",
    "docstudio.source_delete": "docstudio.use",
    "docstudio.import_delete": "docstudio.use",
    "docstudio.kb_add": "docstudio.approve",  # §18.3.9
    "docstudio.kb_edit": "docstudio.approve",
    "docstudio.kb_delete": "docstudio.approve",
    "docstudio.doc_delete": "docstudio.draft",
    "docstudio.comment_moderate": "docstudio.doc_approve",
    # Every other module: one right per content, deleting apart (migration c4a7e19d52f8). Some
    # come off rights that were split themselves.
    "tests.suites": "tests.edit",
    "tests.suite_delete": "tests.delete",
    "tests.section_delete": "tests.delete",
    "tests.shared_step_delete": "tests.shared_steps",
    "tests.plan_delete": "tests.run_delete",
    "tests.milestone_delete": "tests.milestones",
    "tests.baselines": "tests.manage",
    "tests.baseline_delete": "tests.manage",
    "tests.schedules": "tests.manage",
    "tasks.sprint_delete": "tasks.sprint",
    "tasks.version_delete": "tasks.versions",
    "docs.delete": "docs.archive",
    "feedback.delete": "feedback.manage",
}


def split_root(key: str) -> str:
    """The right before any split that `key` was once part of (itself when never split)."""
    while key in SPLIT_FROM:
        key = SPLIT_FROM[key]
    return key


# §18.6: what granting a right costs beyond the data it shows, for the admin screen.
LLM = "llm"  # each use spends the month's LLM budget
IRREVERSIBLE = "irreversible"  # what it removes cannot be brought back
NOTES: dict[str, tuple[str, ...]] = {
    "tests.ai": (LLM,),
    "tests.mr_ai": (LLM,),
    "docs.ai": (LLM,),
    "docstudio.use": (LLM,),
    "docstudio.generate": (LLM,),
    "docstudio.generate_tests": (LLM,),
    "dispute.ai_check": (LLM,),
    "review.request": (LLM,),
    "review.rerun": (LLM,),
    "review.new_round": (LLM,),
    "review.oversize": (LLM,),
    "finding.close_check": (LLM,),
    "dpi.suggest": (LLM,),
    "evidence.ai_draft": (LLM,),
    "dpi.lock": (IRREVERSIBLE,),
    "assistant.use": (LLM,),
    "tests.delete": (IRREVERSIBLE,),
    "tests.run_delete": (IRREVERSIBLE,),
    "tasks.delete": (IRREVERSIBLE,),
    "admin.purge": (IRREVERSIBLE,),
    "docstudio.rollback": (IRREVERSIBLE,),
    "docstudio.comment_moderate": (IRREVERSIBLE,),
    "tests.suite_delete": (IRREVERSIBLE,),
    "tests.section_delete": (IRREVERSIBLE,),
    "tests.shared_step_delete": (IRREVERSIBLE,),
    "tests.plan_delete": (IRREVERSIBLE,),
    "tests.milestone_delete": (IRREVERSIBLE,),
    "tests.baseline_delete": (IRREVERSIBLE,),
    "tasks.sprint_delete": (IRREVERSIBLE,),
    "tasks.version_delete": (IRREVERSIBLE,),
    "docs.delete": (IRREVERSIBLE,),
    "feedback.delete": (IRREVERSIBLE,),
}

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
        # §18: split off tests.edit / tests.manage, read the same way.
        "tests.import",
        "tests.sections",
        "tests.shared_steps",
        "tests.ai",
        "tests.run_delete",
        "tests.milestones",
        "tests.config",
        "tests.mr_ai",
        "tasks.config",
        "tasks.versions",
        "tasks.automation",
        "tasks.import",
        "tests.suites",
        "tests.suite_delete",
        "tests.section_delete",
        "tests.shared_step_delete",
        "tests.plan_delete",
        "tests.milestone_delete",
        "tests.baselines",
        "tests.baseline_delete",
        "tests.schedules",
        "tasks.sprint_delete",
        "tasks.version_delete",
    }
)

# §18.6: the rights over a whole dự án: at "project" they do nothing for someone who manages none
# (the others still reach one's own or one's team's work there). dpi.defects reads "project" as
# the dự án one manages too (`dpi._defect_projects`), whoever the defect is about.
PROJECT_ONLY: frozenset[str] = (
    frozenset(p.key for p in CATALOG if p.scopes[:1] == ("project",))
    | PROJECT_TEAM_KEYS
    | {"dpi.defects"}
)


# docs/specs/21 §13: what a dự án's own set may hold. Rights over the work done in one dự án
# (its reviews, findings, disputes, tasks, tests, documents, criteria, and the people working in
# it), each held over the whole dự án; checked in one place (`Principal.holds_in` and the helpers
# built on it). Never the system-wide rights (admin.*, criteria.manage, the shared .claude repo,
# Stetho, Telegram, feedback), never a flag (it would hold in every dự án), never the right to
# set the dự án up or to hand out rights in it (those stay the admin's to give).
_ASSIGNABLE_BASE: frozenset[str] = frozenset(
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
# §18: and every right split off one above (never one split off a flag, e.g. dpi.admin: a flag
# would hold in every dự án).
PROJECT_ASSIGNABLE: frozenset[str] = _ASSIGNABLE_BASE | {
    k for k in SPLIT_FROM if split_root(k) in _ASSIGNABLE_BASE
}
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
            "docstudio.view": FLAG,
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
            "finding.close_check": "team",
            "finding.close_override": "team",
            "dispute.decide": "team",
            "dispute.ai_check": "team",
            "evidence.view": "team",
            "evidence.lead": "team",
            "evidence.close": "team",
            "evidence.ai_draft": "team",
            "dpi.view": "team",
            "dpi.assess": "team",
            "dpi.suggest": "team",
            "dpi.finalize": "team",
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
            "finding.close_check": "team",
            "finding.close_override": "team",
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
            # docs/specs/21 §18.5 (user 2026-12-21): disputes and closing findings of the dự án,
            # and its exports (no longer every member's).
            "dispute.decide": "project",
            "dispute.ai_check": "project",
            "finding.close_decide": "project",
            "finding.close_check": "project",
            "finding.close_override": "project",
            "finding.close_manual": "project",
            "tasks.export": "project",
            "tests.export": "project",
            "tests.export_audit": "project",
            "insights.view": FLAG,
            "members.view": FLAG,
            "evaluation.view": "project",
            "report.member": "project",
            "report.mcp": "project",
            "report.export": FLAG,
            "review.view": "project",
            "review.request": "project",
            "review.rerun": "project",
            "review.new_round": "project",
            "review.oversize": "project",
            "review.author": "project",
            "knowledge.edit": "project",
            "criteria.assign": "project",
            "dpi.view": "project",
            "dpi.defects": "project",
            "jira.sync": "project",
            "docs.archive": "project",
            "docs.delete": "project",
            "docs.view": FLAG,
            "docstudio.view": FLAG,
            "docs.edit": "project",
            "docs.create": "project",
            "docs.version": "project",
            "docs.ai": "project",
            "docstudio.use": "project",
            "docstudio.node_add": "project",
            "docstudio.node_edit": "project",
            "docstudio.node_delete": "project",
            "docstudio.source_add": "project",
            "docstudio.source_edit": "project",
            "docstudio.source_delete": "project",
            "docstudio.import_delete": "project",
            "docstudio.generate": "project",
            "docstudio.generate_tests": "project",
            "docstudio.draft": "project",
            "docstudio.doc_delete": "project",
            "docstudio.approve": "project",
            "docstudio.kb_add": "project",
            "docstudio.kb_edit": "project",
            "docstudio.kb_delete": "project",
            "docstudio.doc_approve": "project",
            "docstudio.comment_moderate": "project",
            "docstudio.rollback": "project",
            "docstudio.push_tests": "project",
            "docstudio.mr": "project",
            "tests.view": FLAG,
            "tests.edit": "project",
            "tests.suites": "project",
            "tests.import": "project",
            "tests.sections": "project",
            "tests.shared_steps": "project",
            "tests.shared_step_delete": "project",
            "tests.ai": "project",
            "tests.delete": "project",
            "tests.section_delete": "project",
            "tests.suite_delete": "project",
            "tests.approve": "project",
            "tests.run": "project",
            "tests.manage": "project",
            "tests.schedules": "project",
            "tests.baseline_delete": "project",
            "tests.baselines": "project",
            "tests.run_delete": "project",
            "tests.plan_delete": "project",
            "tests.milestones": "project",
            "tests.milestone_delete": "project",
            "tests.config": "project",
            "tests.mr_ai": "project",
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
            "tasks.sprint_delete": "project",
            "tasks.manage": "project",
            "tasks.config": "project",
            "tasks.versions": "project",
            "tasks.version_delete": "project",
            "tasks.automation": "project",
            "tasks.import": "project",
        },
    ),
    BuiltinSet(
        "manage_all",
        "Quản lý tổng",
        "Quản lý mọi dự án (không phải admin: không vào màn Quản trị).",
        {
            # docs/specs/21 §18.5 (user 2026-12-21).
            "dispute.decide": "all",
            "dispute.ai_check": "all",
            "finding.close_decide": "all",
            "finding.close_check": "all",
            "finding.close_override": "all",
            "finding.close_manual": "all",
            "tasks.export": "all",
            "tests.export": "all",
            "tests.export_audit": "all",
            "insights.view": FLAG,
            "members.view": FLAG,
            "evaluation.view": "all",
            "report.member": "all",
            "report.mcp": "all",
            "report.export": FLAG,
            "review.view": "all",
            "review.request": "all",
            "review.rerun": "all",
            "review.new_round": "all",
            "review.oversize": "all",
            "review.author": "all",
            "knowledge.edit": "all",
            "criteria.assign": "all",
            "dpi.view": "all",
            "dpi.distribution": "all",
            "dpi.calibrate": "all",
            "dpi.defects": "all",
            "jira.sync": "all",
            "docs.archive": "all",
            "docs.delete": "all",
            "docs.view": FLAG,
            "docstudio.view": FLAG,
            "docs.edit": "all",
            "docs.create": "all",
            "docs.version": "all",
            "docs.ai": "all",
            "docstudio.use": "all",
            "docstudio.node_add": "all",
            "docstudio.node_edit": "all",
            "docstudio.node_delete": "all",
            "docstudio.source_add": "all",
            "docstudio.source_edit": "all",
            "docstudio.source_delete": "all",
            "docstudio.import_delete": "all",
            "docstudio.generate": "all",
            "docstudio.generate_tests": "all",
            "docstudio.draft": "all",
            "docstudio.doc_delete": "all",
            "docstudio.approve": "all",
            "docstudio.kb_add": "all",
            "docstudio.kb_edit": "all",
            "docstudio.kb_delete": "all",
            "docstudio.doc_approve": "all",
            "docstudio.comment_moderate": "all",
            "docstudio.rollback": "all",
            "docstudio.push_tests": "all",
            "docstudio.mr": "all",
            "tests.view": FLAG,
            "tests.edit": "all",
            "tests.suites": "all",
            "tests.import": "all",
            "tests.sections": "all",
            "tests.shared_steps": "all",
            "tests.shared_step_delete": "all",
            "tests.ai": "all",
            "tests.delete": "all",
            "tests.section_delete": "all",
            "tests.suite_delete": "all",
            "tests.approve": "all",
            "tests.run": "all",
            "tests.manage": "all",
            "tests.schedules": "all",
            "tests.baseline_delete": "all",
            "tests.baselines": "all",
            "tests.run_delete": "all",
            "tests.plan_delete": "all",
            "tests.milestones": "all",
            "tests.milestone_delete": "all",
            "tests.config": "all",
            "tests.mr_ai": "all",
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
            "tasks.sprint_delete": "all",
            "tasks.manage": "all",
            "tasks.config": "all",
            "tasks.versions": "all",
            "tasks.version_delete": "all",
            "tasks.automation": "all",
            "tasks.import": "all",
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
            # docs/specs/21 §18.5 (user 2026-12-21): runs, plans and milestones (not deleting
            # runs, not the configuration), the test reports as files, deleting one's own task.
            "tests.manage": "all",
            "tests.schedules": "all",
            "tests.baseline_delete": "all",
            "tests.baselines": "all",
            "tests.milestones": "all",
            "tests.milestone_delete": "all",
            "tests.export": "all",
            "tasks.delete": "own",
            "overview.view": FLAG,
            "tests.view": FLAG,
            "tests.edit": "all",
            "tests.suites": "all",
            "tests.import": "all",
            "tests.sections": "all",
            "tests.shared_steps": "all",
            "tests.shared_step_delete": "all",
            "tests.ai": "all",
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
            "docstudio.view": FLAG,
            "docstudio.use": "all",
            "docstudio.node_add": "all",
            "docstudio.node_edit": "all",
            "docstudio.node_delete": "all",
            "docstudio.source_add": "all",
            "docstudio.source_edit": "all",
            "docstudio.source_delete": "all",
            "docstudio.import_delete": "all",
            "docstudio.generate": "all",
            "docstudio.generate_tests": "all",
            "docstudio.draft": "all",
            "docstudio.doc_delete": "all",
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
