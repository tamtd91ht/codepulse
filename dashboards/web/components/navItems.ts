/* The sidebar's menus for one person (AppShell), also what Admin › Phân quyền › "Xem thử như người
 * này" lists (docs/specs/21 §18.6): one function, so the preview is the real menu. */

import type { IconName } from "@/components/icons";
import { REVIEW_MENU } from "@/components/ReviewTabs";
import { stethoHome } from "@/components/StethoTabs";
import { adminTabs, can, setupProjects } from "@/lib/api";
import type { Me } from "@/lib/types";

export type NavItem = { href: string; label: string; icon: IconName };
type Item = NavItem;

export function navItems(me: Me | undefined): { primary: NavItem[]; secondary: NavItem[] } {
  const isAdmin = !!me?.is_admin;
  const primary: Item[] = me
    ? [
        // docs/specs/21 §16: menus follow catalog rights, never roles.
        ...(can(me, "overview.view") ? [{ href: "/overview", label: "Tổng quan", icon: "activity" } as Item] : []),
        // Luồng làm việc: whoever holds insights.view.
        ...(can(me, "insights.view") ? [{ href: "/insights", label: "Luồng làm việc", icon: "trendUp" } as Item] : []),
        { href: "/teams", label: "Team", icon: "members" },
        // Per-person evaluation: whoever holds members.view; a member without it sees only
        // themselves, on "Của tôi".
        ...(can(me, "members.view") ? [{ href: "/members", label: "Thành viên", icon: "pulse" } as Item] : []),
        // Báo cáo thành viên (docs/specs/23 §9): whoever holds report.member (a member: their own).
        ...(can(me, "report.member") ? [{ href: "/members/report", label: "Báo cáo thành viên", icon: "book" } as Item] : []),
        // Tích hợp MCP (docs/specs/26 §13.2): whoever holds report.mcp (a member: their own).
        ...(can(me, "report.mcp") ? [{ href: "/mcp-report", label: "Tích hợp MCP", icon: "terminal" } as Item] : []),
        // Trạng thái online (docs/specs/33): whoever holds presence.view (a member: their own times).
        ...(can(me, "presence.view") ? [{ href: "/presence", label: "Trạng thái online", icon: "signal" } as Item] : []),
        { href: `/members/${me.id}`, label: "Của tôi", icon: "user" },
        // One menu, tabs Kết quả review | Yêu cầu review | Critical Board | Đóng finding | Khiếu nại
        // (components/ReviewTabs); the link opens the first tab.
        ...(can(me, "review.view") ? [{ href: "/reviews", label: REVIEW_MENU, icon: "review" } as Item] : []),
        // Task Jira (docs/specs/27 §18): once Jira is connected.
        ...(me.jira_tasks ? [{ href: "/jira", label: "Task Jira", icon: "flag" } as Item] : []),
        // Tài liệu dự án (docs/specs/29): everyone holding docs.view (every member by default).
        ...(can(me, "docs.view") ? [{ href: "/docs", label: "Tài liệu dự án", icon: "file" } as Item] : []),
        // DocStudio (docs/specs/35): readers of documents and whoever works in DocStudio.
        // docs/specs/21 §18: docstudio.view, or any DocStudio right.
        ...(Object.keys(me?.permissions ?? {}).some((k) => k.startsWith("docstudio.")) || Object.values(me?.project_permissions ?? {}).some((ks) => ks.some((k) => k.startsWith("docstudio."))) || me?.is_admin
          ? [{ href: "/docstudio", label: "DocStudio", icon: "book" } as Item]
          : []),
        // docs/specs/30: the test cases use the documents' permissions.
        ...(can(me, "tests.view") ? [{ href: "/testcases", label: "Testcase", icon: "clipboardCheck" } as Item] : []),
        // Task (docs/specs/31 §13): whoever holds tasks.view (every member by default).
        ...(can(me, "tasks.view") ? [{ href: "/tasks", label: "Task", icon: "board" } as Item] : []),
        // DPI hàng tháng (docs/specs/25): everyone with a scorecard, the managers' distribution, HR.
        ...(can(me, "dpi.view") || can(me, "dpi.distribution") || can(me, "dpi.final_view") || can(me, "jira.admin")
          ? [{ href: "/dpi", label: "DPI hàng tháng", icon: "trendUp" } as Item]
          : []),
      ]
    : [];
  // docs/specs/21 §10: null = every dự án (a delegated admin.projects), else the ones set up.
  const setup = setupProjects(me);
  const secondary: Item[] = [
    // docs/specs/21 §5: whoever holds the right behind at least one Admin tab (lib/api adminTabs).
    ...(adminTabs(me).length > 0 ? [{ href: "/admin", label: "Admin", icon: "settings" } as Item] : []),
    // docs/specs/21 §10: the Lead / Manager of a dự án sets it up here (admins use Admin).
    // Holding project.setup is enough to see the menu: with no dự án covered yet, the page
    // says which grant is missing instead of the menu silently not being there.
    ...(me && !isAdmin && (setup === null || setup.length > 0 || can(me, "project.setup"))
      ? [{ href: "/project-admin", label: "Quản trị dự án", icon: "folder" } as Item]
      : []),
    // docs/specs/21 §14: the audit log, for whoever holds audit.view (an admin included).
    ...(can(me, "audit.view") ? [{ href: "/audit-log", label: "Audit log", icon: "history" } as Item] : []),
    // Stetho (docs/specs/28): one menu, tabs Tri thức | Lịch sử inside (components/StethoTabs);
    // the link opens the first tab one may see.
    ...(me && stethoHome(me) ? [{ href: stethoHome(me) as string, label: "Stetho", icon: "stethoscope" } as Item] : []),
    // Phản ánh & Đề xuất (docs/specs/32): everyone sends (feedback.submit); managers triage.
    ...(can(me, "feedback.submit") || can(me, "feedback.manage")
      ? [{ href: "/feedback", label: "Phản ánh & Đề xuất", icon: "message" } as Item]
      : []),
    { href: "/guide", label: "Hướng dẫn", icon: "book" },
  ];
  return { primary, secondary };
}
