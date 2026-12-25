"use client";

import Link from "next/link";
import { Fragment, type ReactNode, useEffect, useRef, useState } from "react";

import { AddRepoFields } from "@/components/AddRepoFields";
import { type SubTab, SubPanel, SubTabs } from "@/components/AdminTabs";
import { ClaudeRepoEditor } from "@/components/ClaudeRepoEditor";
import { FindingPolicy } from "@/components/FindingPolicy";
import { ReviewContext } from "@/components/ReviewContext";
import { Icon, IconButton } from "@/components/icons";
import { ProjectCriteria } from "@/components/ProjectCriteria";
import { ProjectGrants } from "@/components/ProjectGrants";
import { ProjectPermissions } from "@/components/ProjectPermissions";
import { BulkBranch, type RepoActions, repoName, RepoTable, UNASSIGNED } from "@/components/RepoTable";
import { RuleFilesPanel } from "@/components/RuleFiles";
import { Drawer, EmptyState, Pill, Segmented } from "@/components/ui";
import { useApi } from "@/lib/api";
import { date } from "@/lib/format";
import type { BusinessProject, Connection, Me, NotificationWebhook, Project, TelegramBot } from "@/lib/types";

/** The tile key: a dự án id, or "none" for repos without one. */
export type TileKey = number | typeof UNASSIGNED;

export interface TileStats {
  repos: number;
  tracked: number;
  review: number;
  lastSync: string | null;
}

export function statsOf(items: Project[]): TileStats {
  const synced = items.map((p) => p.last_synced_at).filter((s): s is string => !!s).sort();
  return {
    repos: items.length,
    tracked: items.filter((p) => p.tracked).length,
    review: items.filter((p) => p.tracked && p.review_enabled).length,
    lastSync: synced.length ? synced[synced.length - 1] : null,
  };
}

/** One tile per dự án (plus one for unassigned repos): the basics, click for the drawer. */
export function ProjectTiles({
  projects,
  repos,
  onOpen,
}: {
  projects: BusinessProject[];
  repos: Project[];
  onOpen: (key: TileKey) => void;
}) {
  const unassigned = repos.filter((p) => p.business_project_id === null);
  if (projects.length === 0 && unassigned.length === 0) {
    return (
      <EmptyState icon="folder" title="Chưa có dự án hay repo nào">
        Tạo dự án bên dưới, rồi thêm repo hoặc cả group GitLab vào dự án đó.
      </EmptyState>
    );
  }
  return (
    <div className="tiles">
      {projects.map((b) => (
        <Tile
          key={b.id}
          name={b.name}
          description={b.description}
          stats={statsOf(repos.filter((p) => p.business_project_id === b.id))}
          onOpen={() => onOpen(b.id)}
        />
      ))}
      {unassigned.length > 0 && (
        <Tile
          ghost
          name="Chưa gán dự án"
          description="Repo chưa thuộc dự án nào"
          stats={statsOf(unassigned)}
          onOpen={() => onOpen(UNASSIGNED)}
        />
      )}
    </div>
  );
}

function Tile({
  name,
  description,
  stats,
  ghost,
  onOpen,
}: {
  name: string;
  description: string | null;
  stats: TileStats;
  ghost?: boolean;
  onOpen: () => void;
}) {
  const untracked = stats.repos - stats.tracked;
  return (
    <button type="button" className={`tile card${ghost ? " ghost" : ""}`} onClick={onOpen} aria-haspopup="dialog">
      <div className="head">
        <span className="name">{name}</span>
        <Icon name="chevronRight" size={16} className="muted" />
      </div>
      {description && <div className="desc muted">{description}</div>}
      <div className="big">
        {stats.repos}
        <span className="unit">repo</span>
      </div>
      <div className="meta">
        {stats.repos === 0 ? (
          <span className="muted">Chưa có repo</span>
        ) : (
          <>
            <Pill tone={stats.tracked === 0 ? undefined : stats.review === stats.tracked ? "good" : stats.review ? "warn" : "bad"}>
              {stats.review}/{stats.tracked} review
            </Pill>
            {untracked > 0 && <Pill>{untracked} đã bỏ theo dõi</Pill>}
          </>
        )}
      </div>
      <div className="muted small">Sync gần nhất: {date(stats.lastSync)}</div>
    </button>
  );
}

type Status = "tracked" | "untracked" | "all";

/** The parts of a dự án, one tab each, instead of one long page to scroll. */
type ProjectTab = "repos" | "access" | "permissions" | "criteria" | "rules" | "claude";
const PROJECT_TAB_KEY = "codepulse.admin.project.tab";
const PROJECT_TABS: ProjectTab[] = ["repos", "access", "permissions", "criteria", "rules", "claude"];

/** Per-viewer convenience: the tab last used comes back for the next dự án opened. */
function loadProjectTab(): ProjectTab {
  try {
    const saved = window.localStorage.getItem(PROJECT_TAB_KEY);
    return PROJECT_TABS.find((t) => t === saved) ?? "repos";
  } catch {
    return "repos";
  }
}

/** Everything about one dự án: repos (with the same controls as the list), bots, webhooks. */
export function ProjectDrawer({
  tile,
  projects,
  repos,
  actions,
  projectOptions,
  onRename,
  onDelete,
  onSaveRules,
  connections = [],
  onAddRepos,
  onClose,
  busy,
  notice,
  startEditing = false,
  limited = false,
  staff = false,
}: {
  tile: TileKey;
  projects: BusinessProject[];
  repos: Project[];
  actions: RepoActions;
  projectOptions: ReactNode;
  onRename: (b: BusinessProject, name: string, description: string | null) => Promise<boolean>;
  onDelete: (b: BusinessProject) => Promise<boolean>;
  onSaveRules: (b: BusinessProject, rules: string) => Promise<boolean>;
  /** GitLab connections, for adding repos by link or ID from the drawer. */
  connections?: Connection[];
  /** Adds the repos pasted into the drawer's form to this dự án; true when all went in. */
  onAddRepos?: (fields: FormData, b: BusinessProject) => Promise<boolean>;
  onClose: () => void;
  busy: boolean;
  /** The page's action banner, rendered inside the drawer so it is not hidden behind it. */
  notice?: ReactNode;
  /** Open with the rename form showing (the list view's edit button). */
  startEditing?: boolean;
  /**
   * docs/specs/21 §10: opened by the dự án's Lead / Manager, not admin.projects: no rename or
   * delete, no Telegram bot / webhook stats (Admin screens), the repo table without the
   * admin-only actions.
   */
  limited?: boolean;
  /** With `limited`: the dự án's Manager, who decides who sees it (else the access list is read-only). */
  staff?: boolean;
}) {
  const project = tile === UNASSIGNED ? null : (projects.find((b) => b.id === tile) ?? null);
  const items = repos
    .filter((p) => (project ? p.business_project_id === project.id : p.business_project_id === null))
    .sort((a, b) => a.path_with_namespace.localeCompare(b.path_with_namespace));
  const stats = statsOf(items);
  const [status, setStatus] = useState<Status>("tracked");
  const [editing, setEditing] = useState(startEditing);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  // A dự án without repos opens with the form showing: adding them is the next step.
  const [addingRepo, setAddingRepo] = useState(false);
  const [tab, setTabState] = useState<ProjectTab>("repos");
  useEffect(() => setTabState(loadProjectTab()), []);
  const setTab = (next: ProjectTab) => {
    setTabState(next);
    try {
      window.localStorage.setItem(PROJECT_TAB_KEY, next);
    } catch {
      /* ignore */
    }
  };
  const nameInput = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!editing) return;
    // After the Drawer's own mount focus (close button), which runs after this child effect.
    const t = setTimeout(() => nameInput.current?.focus(), 0);
    return () => clearTimeout(t);
  }, [editing]);
  const { data: me } = useApi<Me>("/auth/me");
  // docs/specs/21 §13: whoever hands out rights in this dự án (its Manager dự án, admin).
  const permits =
    !!project && !!me && (me.is_admin || me.permit_projects === null || (me.permit_projects ?? []).includes(project.id));
  const bots = useApi<TelegramBot[]>(project && !limited ? "/telegram/bots" : null);
  const hooks = useApi<NotificationWebhook[]>(project && !limited ? "/webhooks" : null);
  const bot = (bots.data ?? []).find((b) => b.business_project_id === project?.id && b.project_id === null);
  const projectHooks = (hooks.data ?? []).filter(
    (h) => h.business_project_id === project?.id || items.some((p) => p.id === h.project_id),
  );
  const shown = items.filter((p) => status === "all" || (status === "tracked") === p.tracked);
  const addable = repos
    .filter((p) => project && p.business_project_id !== project.id)
    .sort((a, b) => a.path_with_namespace.localeCompare(b.path_with_namespace));
  const title = project ? project.name : "Chưa gán dự án";
  const withRules = items.filter((p) => p.review_rules || p.review_rules_paths).length;
  const tabs: SubTab<ProjectTab>[] = project
    ? [
        { key: "repos", label: "Repo", count: stats.repos, hint: "Repo của dự án: nhánh review, sync, webhook, theo dõi" },
        { key: "access", label: "Quyền truy cập", hint: "Ai được xem / quản lý dự án này" },
        ...(permits
          ? [{ key: "permissions" as const, label: "Phân quyền", hint: "Quyền của từng người và bộ quyền, chỉ trong dự án này" }]
          : []),
        { key: "criteria", label: "Tiêu chí chấm", hint: "Bộ tiêu chí chấm điểm review của dự án" },
        {
          key: "rules",
          label: "Quy tắc review",
          hint: "Quy tắc của dự án và của từng repo, đọc cùng diff khi review",
          ...(withRules || project.review_rules ? { count: withRules + (project.review_rules ? 1 : 0) } : {}),
        },
        { key: "claude", label: "Repo .claude", hint: "Repo .claude dùng chung cho command và review" },
      ]
    : [];
  // The unassigned tile has repos only: no tab row.
  const current: ProjectTab = project ? (tab === "permissions" && !permits ? "repos" : tab) : "repos";
  const chosen = shown.filter((p) => picked.has(p.id));
  const pick = (ids: number[], on: boolean) =>
    setPicked((prev) => {
      const next = new Set(prev);
      for (const id of ids) {
        if (on) next.add(id);
        else next.delete(id);
      }
      return next;
    });

  const headActions = project ? (
    <>
      <Link className="button" href={`/projects/${project.id}`}>
        <Icon name="activity" size={14} /> Dashboard
      </Link>
      {!limited && (
      <>
      <IconButton icon="edit" label="Đổi tên / mô tả dự án" aria-pressed={editing} onClick={() => setEditing(!editing)} />
      <IconButton
        icon="remove"
        label="Xoá dự án (repo và lịch sử vẫn giữ)"
        tone="danger"
        disabled={busy}
        onClick={() => {
          if (window.confirm(`Xoá dự án "${project.name}"? Repo và lịch sử review vẫn giữ.`))
            void onDelete(project).then((ok) => ok && onClose());
        }}
      />
      </>
      )}
    </>
  ) : null;

  return (
    <Drawer title={title} onClose={onClose} width="wide" actions={headActions}>
      {notice}
      <div className="drawer-section">
        {project && editing ? (
          <form
            className="rename-form"
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              void onRename(project, String(f.get("name") ?? ""), String(f.get("description") ?? "") || null).then(
                (ok) => ok && setEditing(false),
              );
            }}
          >
            <label>
              <span className="muted small">Tên dự án</span>
              <input ref={nameInput} name="name" defaultValue={project.name} required maxLength={100} />
            </label>
            <label className="grow">
              <span className="muted small">Mô tả</span>
              <input
                name="description"
                defaultValue={project.description ?? ""}
                placeholder="Mô tả ngắn (tuỳ chọn)"
                maxLength={500}
              />
            </label>
            <div className="rename-actions">
              <button className="primary" type="submit" disabled={busy}>
                Lưu
              </button>
              <button type="button" onClick={() => setEditing(false)}>
                Huỷ
              </button>
            </div>
          </form>
        ) : (
          <div className="drawer-title-row">
            <div style={{ minWidth: 0 }}>
              {project?.description ? <p className="muted" style={{ margin: 0 }}>{project.description}</p> : null}
              {!project && (
                <p className="muted" style={{ margin: 0 }}>
                  Gán các repo này vào một dự án để có dashboard, bot và webhook theo dự án.
                </p>
              )}
            </div>
          </div>
        )}
        <div className="grid kpis drawer-kpis">
          <Stat label="Repo" value={stats.repos} hint={stats.tracked < stats.repos ? `${stats.repos - stats.tracked} đã bỏ theo dõi` : "đang theo dõi hết"} />
          <Stat label="Bật review" value={stats.review} hint={`trên ${stats.tracked} repo đang theo dõi`} />
          <Stat label="Sync gần nhất" value={date(stats.lastSync)} />
          {project && !limited && (
            <>
              <Stat
                label="Bot Telegram"
                value={bots.error ? "—" : bots.data ? (bot ? `@${bot.bot_username ?? bot.name}` : "Chưa có") : "…"}
                hint={bots.error ? <span className="error">{bots.error.message}</span> : <a href="#telegram">Cấu hình</a>}
              />
              <Stat
                label="Webhook thông báo"
                value={hooks.error ? "—" : hooks.data ? projectHooks.length : "…"}
                hint={hooks.error ? <span className="error">{hooks.error.message}</span> : <a href="#webhooks">Cấu hình</a>}
              />
            </>
          )}
        </div>
      </div>

      {project && (
        <div className="project-tabs">
          <SubTabs id="bp-tabs" label={`Phần của dự án ${project.name}`} variant="mini" tabs={tabs} value={current} onChange={setTab} />
        </div>
      )}

      {current === "repos" && (
        <SubPanel id="bp-tabs" tab="repos">
          <div className="toolbar" style={{ marginTop: 0 }}>
            <Segmented
              label="Trạng thái repo"
              value={status}
              onChange={setStatus}
              options={[
                { value: "tracked", label: `Đang theo dõi (${stats.tracked})` },
                { value: "untracked", label: `Đã bỏ (${stats.repos - stats.tracked})` },
                { value: "all", label: `Tất cả (${stats.repos})` },
              ]}
            />
            <span className="spacer" />
            {project && onAddRepos && (
              <button
                type="button"
                className="sm"
                aria-expanded={addingRepo || items.length === 0}
                onClick={() => setAddingRepo(!(addingRepo || items.length === 0))}
              >
                <Icon name="plus" size={14} /> Thêm repo từ GitLab
              </button>
            )}
            {project && addable.length > 0 && (
              <select
                value=""
                aria-label="Thêm repo có sẵn vào dự án"
                onChange={(e) =>
                  e.target.value &&
                  void actions.assign([Number(e.target.value)], String(project.id), `Đã thêm repo vào ${project.name}.`)
                }
              >
                <option value="">Thêm repo có sẵn…</option>
                {addable.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.path_with_namespace}
                  </option>
                ))}
              </select>
            )}
          </div>
          {project && onAddRepos && (addingRepo || items.length === 0) && (
            <form
              className="adm-form card"
              style={{ marginBottom: 12 }}
              aria-label={`Thêm repo GitLab vào ${project.name}`}
              onSubmit={(e) => {
                e.preventDefault();
                const form = e.currentTarget;
                void onAddRepos(new FormData(form), project).then((ok) => {
                  if (!ok) return;
                  form.reset();
                  setAddingRepo(false);
                });
              }}
            >
              <AddRepoFields connections={connections} autoFocus={items.length > 0} />
              <div className="adm-form-foot">
                {items.length > 0 && (
                  <button type="button" className="ghost" onClick={() => setAddingRepo(false)}>
                    Huỷ
                  </button>
                )}
                <button className="primary" type="submit" disabled={busy || connections.length === 0}>
                  Thêm vào {project.name}
                </button>
              </div>
            </form>
          )}
          {chosen.length > 0 && (
            <div className="bulk-bar" role="region" aria-label="Thao tác với repo đã chọn">
              <strong>Đã chọn {chosen.length} repo</strong>
              <BulkBranch
                items={chosen}
                onApply={(branch) =>
                  actions.setBranchMany(chosen, branch).then((ok) => {
                    if (ok) setPicked(new Set());
                    return ok;
                  })
                }
              />
              <IconButton
                icon="untrack"
                label="Bỏ theo dõi các repo đã chọn"
                onClick={() => void actions.setTracking(chosen, false).then(() => setPicked(new Set()))}
              />
              <IconButton
                icon="track"
                label="Theo dõi lại các repo đã chọn"
                onClick={() => void actions.setTracking(chosen, true).then(() => setPicked(new Set()))}
              />
              <span className="spacer" />
              <IconButton icon="close" label="Bỏ chọn" onClick={() => setPicked(new Set())} />
            </div>
          )}
          {shown.length === 0 ? (
            <p className="muted" style={{ padding: "8px 0" }}>
              {items.length === 0
                ? project && onAddRepos
                  ? "Dự án chưa có repo: dán link GitLab hoặc project ID ở trên, hoặc chọn một repo có sẵn."
                  : "Dự án chưa có repo: thêm repo có sẵn ở trên, hoặc thêm repo / cả group GitLab ở cuối trang."
                : "Không có repo ở trạng thái này."}
            </p>
          ) : (
            <RepoTable
              sections={[{ key: "all", label: null, items: shown, expanded: true }]}
              actions={actions}
              projectOptions={projectOptions}
              fullPath
              showProject={!project}
              limited={limited}
              selectable
              selected={picked}
              onSelect={pick}
            />
          )}
          {items.length > 0 && (
            <p className="muted small">
              {items.length} repo: {items.slice(0, 6).map(repoName).join(", ")}
              {items.length > 6 ? ` và ${items.length - 6} repo khác` : ""}.
            </p>
          )}
        </SubPanel>
      )}

      {project && current === "access" && (
        <SubPanel id="bp-tabs" tab="access">
          <ProjectGrants
            key={project.id}
            project={project}
            busy={busy}
            mode={!limited ? "admin" : staff ? "staff" : "readonly"}
          />
        </SubPanel>
      )}
      {project && current === "permissions" && (
        <SubPanel id="bp-tabs" tab="permissions">
          <ProjectPermissions key={project.id} projectId={project.id} projectName={project.name} />
        </SubPanel>
      )}
      {project && current === "criteria" && (
        <SubPanel id="bp-tabs" tab="criteria">
          <ProjectCriteria key={project.id} projectId={project.id} projectName={project.name} />
        </SubPanel>
      )}
      {project && current === "rules" && (
        <SubPanel id="bp-tabs" tab="rules">
          <RulesEditor key={project.id} project={project} repos={items} actions={actions} onSaveRules={onSaveRules} busy={busy} />
        </SubPanel>
      )}
      {project && current === "claude" && (
        <SubPanel id="bp-tabs" tab="claude">
          <ClaudeRepoEditor key={project.id} project={project} busy={busy} />
        </SubPanel>
      )}
    </Drawer>
  );
}

/**
 * Team rules that go into every review prompt of the dự án (docs/specs/17): one markdown block
 * for the dự án, and per repo an optional block plus files inside the repo read at review time.
 */
function RulesEditor({
  project,
  repos,
  actions,
  onSaveRules,
  busy,
}: {
  project: BusinessProject;
  repos: Project[];
  actions: RepoActions;
  onSaveRules: (b: BusinessProject, rules: string) => Promise<boolean>;
  busy: boolean;
}) {
  const [rules, setRules] = useState(project.review_rules ?? "");
  const [repoOpen, setRepoOpen] = useState<number | null>(null);
  const dirty = rules.trim() !== (project.review_rules ?? "");
  const withRules = repos.filter((p) => p.review_rules || p.review_rules_paths).length;
  return (
    <>
      <div className="drawer-title-row" style={{ marginBottom: 8 }}>
        <div>
          <h3 style={{ margin: 0 }}>Quy tắc review</h3>
          <p className="muted small" style={{ margin: "4px 0 0" }}>
            Reviewer đọc các quy tắc này cùng diff (tenant isolation, money safety, PII, convention…). Finding vi
            phạm sẽ ghi tên quy tắc. Gõ trực tiếp (tối đa 12.000 ký tự; mỗi quy tắc một gạch đầu dòng dưới một tiêu đề)
            hoặc nhập nhiều file quy tắc có sẵn ở mục Tệp quy tắc bên dưới.
          </p>
        </div>
      </div>
      <textarea
        className="rules"
        value={rules}
        onChange={(e) => setRules(e.target.value)}
        maxLength={12000}
        placeholder={"## Tenant isolation\n- Mọi truy vấn Mongo/ES/Redis phải có tenantId lấy từ JWT\n\n## Money safety\n- Thao tác tiền phải idempotent và cập nhật atomic"}
        aria-label={`Quy tắc review của dự án ${project.name}`}
      />
      <div className="toolbar" style={{ margin: "8px 0 0" }}>
        <span className="muted small">{rules.length.toLocaleString("vi-VN")} / 12.000 ký tự</span>
        <span className="spacer" />
        {dirty && (
          <button type="button" onClick={() => setRules(project.review_rules ?? "")} disabled={busy}>
            Hoàn tác
          </button>
        )}
        <button
          className="primary"
          type="button"
          disabled={!dirty || busy}
          onClick={() => void onSaveRules(project, rules.trim()).then((ok) => ok && setRules(rules.trim()))}
        >
          Lưu quy tắc dự án
        </button>
      </div>

      <RuleFilesPanel project={project} typedChars={rules.trim().length} />

      <FindingPolicy key={`policy-${project.id}`} project={project} />

      <ReviewContext key={`context-${project.id}`} project={project} repos={repos} />

      {repos.length > 0 && (
        <>
          <h4 style={{ margin: "18px 0 6px" }}>
            Theo repo <span className="muted small">({withRules}/{repos.length} repo có quy tắc riêng)</span>
          </h4>
          <p className="muted small" style={{ margin: "0 0 8px" }}>
            Ngoài quy tắc dự án, mỗi repo có thể thêm quy tắc riêng và chỉ tới file quy tắc nằm trong repo (ví dụ{" "}
            <code>.claude/rules/critical/tenant-isolation.md</code>), đọc ở default branch; tối đa 10 file, mỗi file 6.000
            ký tự.
          </p>
          <div className="table-wrap">
            <table>
              <tbody>
                {repos.map((p) => (
                  <Fragment key={p.id}>
                    <tr>
                      <td style={{ width: "40%" }}>
                        <code>{p.path_with_namespace}</code>
                      </td>
                      <td className="muted small">
                        {p.review_rules_paths ? `${p.review_rules_paths.split(/[,\n]/).filter(Boolean).length} file` : "không có file"}
                        {p.review_rules ? ` · ${p.review_rules.length} ký tự riêng` : ""}
                        {" · hồ sơ "}
                        {p.profile_at ? date(p.profile_at) : "chưa có"}
                      </td>
                      <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                        <button
                          type="button"
                          className="sm"
                          title="Dựng lại hồ sơ dự án từ default branch (một lượt gọi LLM, chạy nền)"
                          disabled={busy}
                          onClick={() => void actions.refreshProfile(p)}
                        >
                          Làm mới hồ sơ
                        </button>{" "}
                        <button type="button" className="sm" aria-expanded={repoOpen === p.id} onClick={() => setRepoOpen(repoOpen === p.id ? null : p.id)}>
                          {repoOpen === p.id ? "Đóng" : "Sửa"}
                        </button>
                      </td>
                    </tr>
                    {repoOpen === p.id && (
                      <tr>
                        <td colSpan={3}>
                          <form
                            style={{ display: "grid", gap: 8 }}
                            onSubmit={(e) => {
                              e.preventDefault();
                              const f = new FormData(e.currentTarget);
                              void actions
                                .setRules(p, String(f.get("rules") ?? ""), String(f.get("paths") ?? ""))
                                .then((ok) => ok && setRepoOpen(null));
                            }}
                          >
                            <input
                              name="paths"
                              defaultValue={p.review_rules_paths ?? ""}
                              placeholder="File quy tắc trong repo, cách nhau dấu phẩy: .claude/rules/critical/tenant-isolation.md, docs/RULES.md"
                              aria-label={`File quy tắc của ${p.path_with_namespace}`}
                              maxLength={2000}
                            />
                            <textarea
                              name="rules"
                              className="rules"
                              style={{ minHeight: 80 }}
                              defaultValue={p.review_rules ?? ""}
                              maxLength={12000}
                              placeholder="Quy tắc riêng của repo (tuỳ chọn)"
                              aria-label={`Quy tắc riêng của ${p.path_with_namespace}`}
                            />
                            <div className="toolbar" style={{ margin: 0 }}>
                              <button className="primary sm" type="submit" disabled={busy}>
                                Lưu
                              </button>
                              <button type="button" className="sm" onClick={() => setRepoOpen(null)}>
                                Huỷ
                              </button>
                            </div>
                          </form>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  );
}

function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <div className="card kpi compact">
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      {hint && <div className="muted small">{hint}</div>}
    </div>
  );
}
