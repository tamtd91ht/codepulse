"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { type ReactNode, useEffect, useRef, useState } from "react";

import { CommandPalette } from "@/components/CommandPalette";
import { Icon, type IconName, IconButton } from "@/components/icons";
import { InboxProvider, NotificationBell } from "@/components/Inbox";
import { ReviewActivity } from "@/components/ReviewActivity";
import { Stetho } from "@/components/Stetho";
import { stethoHome } from "@/components/StethoTabs";
import { REVIEW_MENU, underReviewMenu } from "@/components/ReviewTabs";
import { RAIL_KEY, ThemeToggle } from "@/components/theme";
import { UserMenu } from "@/components/UserMenu";
import { openPalette, toggleShortcutHelp } from "@/components/tasks/shortcutEvents";
import { adminTabs, can, managesAnyProject, setupProjects, useApi } from "@/lib/api";
import { PresenceBeacon } from "@/lib/presence";
import type { Me } from "@/lib/types";
import { UsageTracker } from "@/lib/usage";

const NARROW = "(max-width: 1023px)";

type Item = { href: string; label: string; icon: IconName };

/**
 * Sidebar + content shell. On phones and tablets the sidebar is a drawer behind a top bar; on
 * desktops it can collapse to an icon rail (remembered per browser).
 */
export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const onLogin = pathname === "/login";
  const { data: me } = useApi<Me>(onLogin ? null : "/auth/me", {
    redirect: !pathname.startsWith("/guide"),
  });
  const [rail, setRail] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const [narrow, setNarrow] = useState(false);
  const asideRef = useRef<HTMLElement>(null);
  const menuRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    // The boot script already applied data-rail before paint; the state only mirrors it.
    setRail(document.documentElement.hasAttribute("data-rail"));
    const media = window.matchMedia(NARROW);
    const sync = () => {
      setNarrow(media.matches);
      if (!media.matches) setDrawer(false);
    };
    sync();
    media.addEventListener("change", sync);
    return () => media.removeEventListener("change", sync);
  }, []);
  // Route changes close the drawer; the dependency is the route itself.
  useEffect(() => {
    setDrawer(false);
  }, [pathname]);
  // Open drawer: lock scroll, move focus in, Escape closes; closing returns focus to the menu button.
  useEffect(() => {
    if (!drawer) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setDrawer(false);
    window.addEventListener("keydown", onKey);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    asideRef.current?.querySelector<HTMLElement>("a, button")?.focus();
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = previousOverflow;
      menuRef.current?.focus();
    };
  }, [drawer]);

  if (onLogin) return <>{children}</>;

  const isAdmin = !!me?.is_admin;
  // Stetho, the AI assistant: whoever holds assistant.use (docs/specs/28; an admin included).
  const assistant = can(me, "assistant.use");
  const managesProject = managesAnyProject(me);
  const role = !me
    ? ""
    : isAdmin
      ? "Admin"
      : me.manage_all
        ? "Quản lý tổng"
        : me.lead_teams.length
        ? "Lead"
        : me.managed_teams.length || managesProject
          ? "Manager"
          : "Thành viên";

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

  const toggleRail = () => {
    const next = !rail;
    setRail(next);
    document.documentElement.toggleAttribute("data-rail", next);
    try {
      localStorage.setItem(RAIL_KEY, next ? "rail" : "full");
    } catch {
      /* per-viewer convenience only */
    }
  };

  const navLink = (item: Item) => {
    const under = (href: string) => pathname === href || pathname.startsWith(`${href}/`);
    // Stetho and Review & Finding are each one menu for all of their tabs.
    if (item.label === "Stetho" || item.label === REVIEW_MENU) {
      const on = item.label === "Stetho" ? under("/stetho") : underReviewMenu(pathname);
      return (
        <Link
          key={item.href}
          href={item.href}
          className={`nav-link${on ? " active" : ""}`}
          aria-current={on ? "page" : undefined}
          title={rail ? item.label : undefined}
        >
          <Icon name={item.icon} size={18} />
          <span className="label">{item.label}</span>
        </Link>
      );
    }
    // The most specific item wins: /members/report is "Báo cáo thành viên", not "Thành viên".
    const active =
      pathname === item.href ||
      (item.href !== "/members" &&
        under(item.href) &&
        !primary.some((other) => other.href.length > item.href.length && under(other.href)));
    // Phản ánh opens with the page one was on, which suggests the area (docs/specs/32 §4).
    const target =
      item.href === "/feedback" && !under("/feedback") && pathname !== "/" ? `/feedback?from=${encodeURIComponent(pathname)}` : item.href;
    return (
      <Link
        key={item.href}
        href={target}
        className={`nav-link${active ? " active" : ""}`}
        aria-current={active ? "page" : undefined}
        title={rail ? item.label : undefined}
      >
        <Icon name={item.icon} size={18} />
        <span className="label">{item.label}</span>
      </Link>
    );
  };

  return (
    <InboxProvider enabled={!!me}>
    <div className={`shell${rail ? " rail" : ""}${drawer ? " drawer-open" : ""}${assistant ? " has-stetho" : ""}`}>
      <a href="#main" className="skip-link">
        Bỏ qua điều hướng
      </a>

      <aside id="sidebar" className="sidebar" aria-label="Điều hướng chính" ref={asideRef} inert={narrow && !drawer}>
        <div className="sidebar-head">
          <Link href="/" className="brand" aria-label="CodePulse, trang chính">
            <span className="brand-mark">
              {/* The project logo (also the browser tab icon, app/icon.svg). */}
              <img src="/icon.svg" alt="" width={30} height={30} />
            </span>
            <span className="brand-text">CodePulse</span>
          </Link>
          <span style={{ flex: 1 }} />
          <IconButton
            icon="close"
            label="Đóng menu"
            onClick={() => setDrawer(false)}
            style={{ display: drawer ? undefined : "none" }}
          />
        </div>

        <nav className="sidebar-nav">
          {primary.length > 0 && <div className="nav-section">Theo dõi</div>}
          {primary.map(navLink)}
          <div className="nav-section">Khác</div>
          {secondary.map(navLink)}
          {!me && (
            <Link href="/login" className="nav-link">
              <Icon name="logout" size={18} />
              <span className="label">Đăng nhập</span>
            </Link>
          )}
        </nav>

        <div className="sidebar-foot">
          <div className="sidebar-actions">
            <IconButton
              icon="panelLeft"
              label={rail ? "Mở rộng thanh bên" : "Thu gọn thanh bên"}
              onClick={toggleRail}
              className={`rail-toggle${rail ? " tip-right" : ""}`}
            />
          </div>
        </div>
      </aside>
      {drawer && <div className="drawer-backdrop" onClick={() => setDrawer(false)} aria-hidden="true" />}

      <div style={{ minWidth: 0 }}>
        <header className="topbar">
          <IconButton
            icon="menu"
            label="Mở menu"
            className="topbar-menu"
            onClick={() => setDrawer(true)}
            aria-expanded={drawer}
            aria-controls="sidebar"
            ref={menuRef}
          />
          <Link href="/" className="brand topbar-brand">
            <span className="brand-mark">
              {/* The project logo (also the browser tab icon, app/icon.svg). */}
              <img src="/icon.svg" alt="" width={30} height={30} />
            </span>
            <span className="brand-text">CodePulse</span>
          </Link>
          <span className="spacer" />
          {/* Global actions sit top right on every width (omicx-ui app shell). */}
          <div className="topbar-actions">
            {/* docs/specs/31 §20.2: the palette and the shortcuts, visible (not only by keyboard). */}
            {me && (
              <button type="button" className="qk-find" onClick={() => openPalette("all")} aria-keyshortcuts="Control+K" title="Tìm task, chạy lệnh (Ctrl+K)">
                <Icon name="search" size={16} />
                <span className="qk-find-text">Tìm / lệnh</span>
                <kbd className="qk-find-kbd">Ctrl K</kbd>
              </button>
            )}
            {me && (
              <button type="button" className="icon-btn qk-help-btn" onClick={toggleShortcutHelp} aria-label="Phím tắt (?)" data-tip="Phím tắt (?)" aria-keyshortcuts="?">
                <span aria-hidden="true">?</span>
              </button>
            )}
            {me && <NotificationBell />}
            <ThemeToggle />
            {me && <UserMenu me={me} role={role} />}
          </div>
        </header>

        <main id="main" tabIndex={-1}>
          <div className="page">{children}</div>
          {/* docs/specs/11: scores are a coaching signal, stated on the dashboard. */}
          <footer className="notice">
            Điểm là tín hiệu coaching, không phải căn cứ duy nhất để đánh giá hiệu suất. Mỗi người xem được toàn bộ dữ
            liệu về mình và có thể khiếu nại (dispute) từng finding.
          </footer>
        </main>
      </div>
      {me && <CommandPalette me={me} />}
      {/* docs/specs/31 §21.2: anonymous usage (role, event, surface only). */}
      {me && <UsageTracker />}
      {/* docs/specs/33: this tab's presence socket (online / away), one per tab. */}
      {me && <PresenceBeacon />}
      {me && <ReviewActivity />}
      {assistant && <Stetho />}
    </div>
    </InboxProvider>
  );
}
