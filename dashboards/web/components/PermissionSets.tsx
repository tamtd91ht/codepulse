"use client";

import { type FormEvent, type ReactNode, useEffect, useMemo, useRef, useState } from "react";

import { type SubNav, SubPanel, type SubTab, SubTabs, pickSub } from "@/components/AdminTabs";
import { Icon, IconButton } from "@/components/icons";
import { Alert, Card, Drawer, EmptyState, Loading, Message, Pill } from "@/components/ui";
import { navItems } from "@/components/navItems";
import { ProfilePermissions } from "@/components/ProfilePermissions";
import { ApiError, adminTabs, api, sensitiveAt, useApi } from "@/lib/api";
import type { CatalogPermission, Me, Person, PermissionCatalog, PermissionItem, PermissionSetRow, UserPermissions } from "@/lib/types";

const RANK: Record<string, number> = { own: 1, team: 2, project: 3, all: 4, flag: 4 };
const ROLE_LABEL: Record<string, string> = {
  member: "mọi người",
  lead: "Lead",
  manager: "Manager",
  project_manager: "Quản lý dự án",
  manage_all: "Quản lý tổng",
};

type Draft = Record<string, string>;

/** docs/specs/21 §18.6: the actions a "Thao tác" level leaves out (decide, configure, remove,
 * hand out, administer): the last word of the key. */
const NOT_OPERATE = new Set([
  "approve", "doc_approve", "decide", "close_decide", "close_override", "close_manual", "lower_far", "config", "rollback", "permissions",
  "purge", "calibrate", "moderate", "templates", "delete", "run_delete", "archive", "export_audit", "members", "setup",
  "system", "access", "commands", "admin", "push_tests", "mr", "manage", "sprint", "criteria", "people", "projects",
]);
type Level = "view" | "operate" | "full";
const LEVEL_LABEL: Record<Level, string> = { view: "Chỉ xem", operate: "Thao tác", full: "Toàn quyền" };
const action = (key: string) => key.slice(key.indexOf(".") + 1);
const isView = (key: string) => /(^|_)view$/.test(action(key));
/** The permissions of a group a level holds; each at its widest scope (narrow it after). */
function levelDraft(perms: CatalogPermission[], level: Level): Draft {
  const on = (p: CatalogPermission) =>
    level === "full" || isView(p.key) || (level === "operate" && !NOT_OPERATE.has(action(p.key)) && !(p.notes ?? []).includes("irreversible"));
  return Object.fromEntries(perms.map((p) => [p.key, on(p) ? (p.flag ? "flag" : p.scopes[p.scopes.length - 1]) : ""]));
}
const NOTE_LABEL: Record<string, { text: string; title: string }> = {
  llm: { text: "Tốn LLM", title: "Mỗi lần dùng tốn ngân sách LLM của tháng" },
  irreversible: { text: "Không khôi phục", title: "Thứ bị xoá / ghi đè không lấy lại được" },
};

/** §18.6: the "project" scope reaches only the dự án one manages; with a view grant it reaches
 * nothing. Said wherever a set at that scope meets someone who manages no dự án. */
const PROJECT_SCOPE_FIX =
  "Muốn họ dùng được ở mọi dự án họ xem được: chọn Tất cả. Chỉ ở một dự án: dùng bộ quyền riêng của dự án đó (Quản trị dự án).";
const nameList = (names: string[]) => `${names.slice(0, 5).join(", ")}${names.length > 5 ? ` và ${names.length - 5} người khác` : ""}`;

/** What the rights `keys`, held at "project", are worth to people who manage no dự án: nothing
 * for a right whose narrowest scope is "project" (DocStudio, documents); one's own work and
 * one's team's for a right that also has those scopes. Empty: nothing to say. */
function projectScopeNotes(keys: string[], byKey: Record<string, CatalogPermission>, idle: string[]): string[] {
  if (!keys.length || !idle.length) return [];
  const none = keys.filter((k) => byKey[k]?.scopes[0] === "project");
  const narrow = keys.length - none.length;
  const who = `${nameList(idle)} không quản lý dự án nào (chỉ có quyền xem)`;
  return [
    ...(none.length ? [`${none.length} quyền ở phạm vi Dự án mình quản lý chưa có hiệu lực với họ: ${who}.`] : []),
    ...(narrow ? [`${narrow} quyền ở phạm vi Dự án mình quản lý chỉ tới việc của chính họ và team họ lead: ${who}.`] : []),
  ];
}

/** §18.6: what to look at again before saving a set. `project`: the rights the save puts at
 * "project" (wider or narrower than before); `idle`: the people given the set who manage no
 * dự án. */
function saveWarnings(
  description: string,
  draft: Draft,
  byKey: Record<string, CatalogPermission>,
  project: string[] = [],
  idle: string[] = [],
): string[] {
  const out: string[] = [];
  const notes = projectScopeNotes(project, byKey, idle);
  if (notes.length) out.push(`${notes.join(" ")} ${PROJECT_SCOPE_FIX}`);
  const all = Object.keys(draft).filter((k) => draft[k] === "all");
  if (all.length && /của mình|chính mình|được giao|dự án của|dự án mình/i.test(description))
    out.push(`Mô tả nói phạm vi hẹp ("${description.trim()}") nhưng ${all.length} quyền đang ở phạm vi Tất cả: ${all.slice(0, 5).map((k) => byKey[k]?.label ?? k).join("; ")}${all.length > 5 ? "…" : ""}.`);
  const admin = Object.keys(draft).filter((k) => draft[k] && k.startsWith("admin."));
  if (admin.length) out.push(`Bộ có quyền quản trị (${admin.join(", ")}): người giữ bộ vào được màn Admin${admin.includes("admin.permissions") ? ", và tự cấp quyền cho người khác" : ""}.`);
  const llm = Object.keys(draft).filter((k) => draft[k] && (byKey[k]?.notes ?? []).includes("llm"));
  if (llm.length) out.push(`${llm.length} quyền tốn ngân sách LLM: ${llm.map((k) => byKey[k]?.label ?? k).join("; ")}.`);
  return out;
}
const toDraft = (items: PermissionItem[]): Draft => Object.fromEntries(items.map((i) => [i.permission, i.scope]));
const toItems = (draft: Draft): PermissionItem[] =>
  Object.entries(draft)
    .filter(([, scope]) => scope)
    .map(([permission, scope]) => ({ permission, scope }));
/** What `next` grants beyond `prev`: added, or at a wider scope. */
const widened = (prev: Draft, next: Draft) => Object.keys(next).filter((k) => next[k] && (!prev[k] || RANK[next[k]] > RANK[prev[k]]));
const personName = (p: { full_name: string | null; email?: string | null; primary_email?: string | null }) =>
  p.full_name ?? p.email ?? p.primary_email ?? "?";

function useCatalog() {
  const catalog = useApi<PermissionCatalog>("/admin/permissions/catalog");
  const byKey = useMemo(() => {
    const out: Record<string, CatalogPermission & { group: string }> = {};
    for (const g of catalog.data?.groups ?? []) for (const p of g.permissions) out[p.key] = { ...p, group: g.name };
    return out;
  }, [catalog.data]);
  const scopeLabel = (scope: string) =>
    scope === "flag" ? "Có" : (catalog.data?.scopes.find((s) => s.key === scope)?.label ?? scope);
  return { catalog, byKey, scopeLabel };
}

/** "run an action, show its outcome", as the other Admin tabs do. */
function useRun() {
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function run(action: () => Promise<unknown>, done: string): Promise<boolean> {
    setBusy(true);
    try {
      await action();
      setMessage(done);
      return true;
    } catch (e) {
      setMessage(`Lỗi: ${e instanceof ApiError ? e.message : String(e)}`);
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { message, setMessage, busy, run };
}

type Sub = "sets" | "preview";

/** Admin › Phân quyền (docs/specs/21 phase C): the permission sets and one person's effective rights. */
export function PermissionsAdmin({ nav }: { nav: SubNav }) {
  const sets = useApi<PermissionSetRow[]>("/admin/permission-sets");
  const tabs: SubTab<Sub>[] = [
    { key: "sets", label: "Bộ quyền", count: sets.data?.length, hint: "Tạo, sửa, nhân bản và gán bộ quyền" },
    { key: "preview", label: "Quyền hiệu lực", hint: "Xem trước một người có quyền gì, từ bộ nào" },
  ];
  const sub = pickSub(nav, tabs, "sets");
  return (
    <>
      <SubTabs id="perm" label="Phân quyền" tabs={tabs} value={sub} onChange={nav.onSub} />
      <SubPanel id="perm" tab={sub}>
        {sub === "sets" && <SetsView />}
        {sub === "preview" && <EffectiveView />}
      </SubPanel>
    </>
  );
}

function SetsView() {
  const sets = useApi<PermissionSetRow[]>("/admin/permission-sets");
  const { catalog, byKey, scopeLabel } = useCatalog();
  const [selected, setSelected] = useState<number | null>(null);
  const [creating, setCreating] = useState<{ from?: PermissionSetRow } | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  const { message, setMessage, busy, run } = useRun();
  const everySet = sets.data ?? [];
  const archivedCount = everySet.filter((s) => s.archived).length;
  // docs/specs/21 §14: archived sets stay out of the list until asked for.
  const rows = showArchived ? everySet : everySet.filter((s) => !s.archived);
  const current = rows.find((s) => s.id === selected) ?? rows[0];

  if (!sets.data || !catalog.data) return <Loading error={sets.error ?? catalog.error} rows={4} />;

  const create = (name: string, description: string) =>
    run(async () => {
      const made = await api.post<PermissionSetRow>("/admin/permission-sets", {
        name,
        description: description || null,
        ...(creating?.from ? { from_set_id: creating.from.id } : { items: [] }),
      });
      await sets.mutate();
      setSelected(made.id);
      setCreating(null);
    }, creating?.from ? `Đã nhân bản thành "${name}".` : `Đã tạo bộ quyền "${name}".`);

  return (
    <>
      <Message text={message} onClose={() => setMessage(null)} />
      {creating && (
        <NameDialog
          title={creating.from ? `Nhân bản "${creating.from.name}"` : "Tạo bộ quyền"}
          initial={creating.from ? `${creating.from.name} (bản sao)` : ""}
          busy={busy}
          onSave={create}
          onCancel={() => setCreating(null)}
        />
      )}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 16, alignItems: "flex-start" }}>
        <div style={{ flex: "1 1 240px", maxWidth: "100%", minWidth: 0 }}>
          <Card
            title="Bộ quyền"
            collapsible={false}
            flush
            actions={
              <button type="button" className="sm" onClick={() => setCreating({})}>
                <Icon name="plus" size={14} />
                Tạo bộ
              </button>
            }
          >
            <div role="listbox" data-inline aria-label="Bộ quyền" style={{ display: "grid", gap: 4, padding: 8 }}>
              {rows.map((s) => {
                const on = current?.id === s.id;
                return (
                  <button
                    key={s.id}
                    type="button"
                    role="option"
                    aria-selected={on}
                    onClick={() => setSelected(s.id)}
                    style={{
                      display: "grid",
                      gap: 4,
                      textAlign: "left",
                      padding: "8px 10px",
                      borderRadius: 8,
                      border: `1px solid ${on ? "var(--primary)" : "transparent"}`,
                      background: on ? "var(--primary-soft)" : "transparent",
                      color: "var(--text)",
                      height: "auto",
                      justifyContent: "stretch",
                    }}
                  >
                    <span style={{ display: "flex", justifyContent: "space-between", gap: 8, alignItems: "center" }}>
                      <strong style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{s.name}</strong>
                      <span className="muted small nowrap">
                        {s.member_count.toLocaleString("vi-VN")} người · {s.items.length} quyền
                      </span>
                    </span>
                    {s.auto_role ? (
                      <span className="small muted">Bộ có sẵn · gợi ý cho {ROLE_LABEL[s.auto_role] ?? s.auto_role}</span>
                    ) : (
                      <span className="small muted">{s.archived ? "Tự tạo · Đã lưu trữ" : "Tự tạo"}</span>
                    )}
                  </button>
                );
              })}
              {archivedCount > 0 && (
                <label className="small muted" style={{ display: "flex", gap: 6, alignItems: "center", padding: "6px 10px" }}>
                  <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
                  Hiện {archivedCount.toLocaleString("vi-VN")} bộ đã lưu trữ
                </label>
              )}
            </div>
          </Card>
          <Unassigned sets={everySet} catalog={catalog.data} />
        </div>
        <div style={{ flex: "3 1 520px", maxWidth: "100%", minWidth: 0 }}>
          {current ? (
            <SetEditor
              key={current.id}
              set={current}
              catalog={catalog.data}
              byKey={byKey}
              scopeLabel={scopeLabel}
              onSaved={async () => {
                await sets.mutate();
              }}
              onClone={() => setCreating({ from: current })}
              onDeleted={async () => {
                setSelected(null);
                await sets.mutate();
              }}
              notify={setMessage}
            />
          ) : (
            <EmptyState icon="settings" title="Chưa có bộ quyền nào" />
          )}
        </div>
      </div>
    </>
  );
}

function SetEditor({
  set,
  catalog,
  byKey,
  scopeLabel,
  onSaved,
  onClone,
  onDeleted,
  notify,
}: {
  set: PermissionSetRow;
  catalog: PermissionCatalog;
  byKey: Record<string, CatalogPermission & { group: string }>;
  scopeLabel: (scope: string) => string;
  onSaved: () => Promise<void>;
  onClone: () => void;
  onDeleted: () => Promise<void>;
  notify: (m: string | null) => void;
}) {
  const original = useMemo(() => toDraft(set.items), [set.items]);
  const [draft, setDraft] = useState<Draft>(original);
  const [description, setDescription] = useState(set.description ?? "");
  const [name, setName] = useState(set.name);
  const [query, setQuery] = useState("");
  const [heldOnly, setHeldOnly] = useState(false);
  const [group, setGroup] = useState<string>(catalog.groups[0]?.name ?? "");
  const [confirming, setConfirming] = useState<{ keys: string[]; go: () => void } | null>(null);
  const [assigning, setAssigning] = useState(false);
  const [assigningTeams, setAssigningTeams] = useState(false);
  const [busy, setBusy] = useState(false);

  const dirty =
    JSON.stringify(toItems(draft).sort((a, b) => a.permission.localeCompare(b.permission))) !==
      JSON.stringify(toItems(original).sort((a, b) => a.permission.localeCompare(b.permission))) ||
    description !== (set.description ?? "") ||
    name.trim() !== set.name;

  async function act(action: () => Promise<unknown>, done: string) {
    setBusy(true);
    try {
      await action();
      notify(done);
    } catch (e) {
      notify(`Lỗi: ${e instanceof ApiError ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  }

  /** Ask once for the sensitive permissions `keys` grants (at the scope given), then run
   * `go(confirmed)`. */
  function withConfirm(keys: string[], scopes: Record<string, string>, go: (confirmed: boolean) => void) {
    const sensitive = keys.filter((k) => sensitiveAt(byKey[k], scopes[k]));
    if (sensitive.length) setConfirming({ keys: sensitive, go: () => go(true) });
    else go(false);
  }

  // §18.6: the people given the set for whom a "project" right reaches no dự án, against the
  // draft's scopes, so the note follows the select being changed.
  const idleIds = new Set(set.no_manage ?? []);
  const idle = set.members.filter((m) => idleIds.has(m.id)).map(personName);
  const managedKeys = Object.keys(draft).filter((k) => draft[k] === "project");
  const projectNotes = projectScopeNotes(managedKeys, byKey, idle);

  const save = () => {
    const warnings = saveWarnings(
      description,
      Object.fromEntries(widened(original, draft).map((k) => [k, draft[k]])),
      byKey,
      // Narrowing "all" to "project" takes a working right away: said as well.
      managedKeys.filter((k) => original[k] !== "project"),
      idle,
    );
    if (warnings.length && !window.confirm(`Kiểm tra trước khi lưu "${name.trim() || set.name}":\n\n- ${warnings.join("\n- ")}\n\nVẫn lưu?`)) return;
    withConfirm(widened(original, draft), draft, (confirmed) => {
      setConfirming(null);
      void act(async () => {
        await api.patch(`/admin/permission-sets/${set.id}`, {
          ...(set.builtin ? {} : { name: name.trim() }),
          description: description.trim() || null,
          items: toItems(draft),
          confirm_sensitive: confirmed,
        });
        await onSaved();
      }, `Đã lưu bộ quyền "${name.trim() || set.name}".`);
    });
  };

  const q = query.trim().toLowerCase();
  const held = Object.values(draft).filter(Boolean).length;
  const current = catalog.groups.find((g) => g.name === group) ?? catalog.groups[0];
  // Searching looks across every feature; otherwise one feature at a time (no long page).
  const shown = (q
    ? catalog.groups.flatMap((g) =>
        g.permissions
          .filter((p) => `${p.label} ${p.key} ${g.name}`.toLowerCase().includes(q))
          .map((p) => ({ ...p, group: g.name })),
      )
    : (current?.permissions ?? []).map((p) => ({ ...p, group: current.name }))
  ).filter((p) => !heldOnly || draft[p.key]);
  const heldIn = (g: PermissionCatalog["groups"][number]) => g.permissions.filter((p) => draft[p.key]).length;
  const changedIn = (g: PermissionCatalog["groups"][number]) =>
    g.permissions.some((p) => (draft[p.key] || "") !== (original[p.key] || ""));

  return (
    <>
      {confirming && (
        <SensitiveDialog
          keys={confirming.keys}
          byKey={byKey}
          busy={busy}
          onConfirm={confirming.go}
          onCancel={() => setConfirming(null)}
        />
      )}
      {assigning && (
        <AssignDrawer
          set={set}
          busy={busy}
          onClose={() => setAssigning(false)}
          onSave={(ids) => {
            const before = new Set(set.members.map((m) => m.id));
            const added = ids.some((id) => !before.has(id));
            withConfirm(
              added ? set.items.map((i) => i.permission) : [],
              Object.fromEntries(set.items.map((i) => [i.permission, i.scope])),
              (confirmed) => {
              setConfirming(null);
              void act(async () => {
                await api.put(`/admin/permission-sets/${set.id}/users`, { user_ids: ids, confirm_sensitive: confirmed });
                await onSaved();
                setAssigning(false);
              }, `Đã cập nhật người được gán "${set.name}".`);
            });
          }}
        />
      )}
      {assigningTeams && (
        <TeamAssignDrawer
          set={set}
          busy={busy}
          onClose={() => setAssigningTeams(false)}
          onSave={(ids) => {
            const before = new Set((set.teams ?? []).map((t) => t.id));
            const added = ids.some((id) => !before.has(id));
            withConfirm(
              added ? set.items.map((i) => i.permission) : [],
              Object.fromEntries(set.items.map((i) => [i.permission, i.scope])),
              (confirmed) => {
              setConfirming(null);
              void act(async () => {
                await api.put(`/admin/permission-sets/${set.id}/teams`, { team_ids: ids, confirm_sensitive: confirmed });
                await onSaved();
                setAssigningTeams(false);
              }, `Đã cập nhật team được gán "${set.name}".`);
            });
          }}
        />
      )}
      <Card
        title={set.name}
        subtitle={
          `${set.auto_role ? `Bộ có sẵn, gợi ý cho ${ROLE_LABEL[set.auto_role] ?? set.auto_role} (vai trò không tự cấp bộ này)` : "Tự tạo"} · ${set.member_count.toLocaleString("vi-VN")} người${set.teams?.length ? ` · ${set.teams.length} team` : ""}`
        }
        collapsible={false}
        flush
        actions={
          <>
            <button type="button" className="sm ghost" onClick={onClone} disabled={busy}>
              <Icon name="copy" size={14} />
              Nhân bản
            </button>
            <button
                  type="button"
                  className="sm ghost"
                  onClick={() => setAssigning(true)}
                  disabled={busy}
                  title={set.archived ? "Bộ đã lưu trữ: chỉ gỡ được người, không gán thêm" : undefined}
                >
                  <Icon name="members" size={14} />
                  Gán người
                </button>
                <button
                  type="button"
                  className="sm ghost"
                  onClick={() => setAssigningTeams(true)}
                  disabled={busy}
                  title={set.archived ? "Bộ đã lưu trữ: chỉ gỡ được team, không gán thêm" : undefined}
                >
                  <Icon name="members" size={14} />
                  Gán cho team
                </button>
            {!set.builtin && (
              <>
                <IconButton
                  icon={set.archived ? "history" : "folder"}
                  label={
                    set.archived
                      ? "Khôi phục bộ quyền"
                      : "Lưu trữ bộ quyền: ẩn khỏi danh sách, không gán thêm; người đang có vẫn giữ quyền"
                  }
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      await api.post(`/admin/permission-sets/${set.id}/archive`, { archived: !set.archived });
                      await onSaved();
                    }, set.archived ? `Đã khôi phục bộ quyền "${set.name}".` : `Đã lưu trữ bộ quyền "${set.name}".`)
                  }
                />
                <IconButton
                  icon="remove"
                  label="Xoá bộ quyền"
                  tone="danger"
                  disabled={busy}
                  onClick={() =>
                    window.confirm(
                      `Xoá bộ quyền "${set.name}"? ${set.member_count} người được gán sẽ mất các quyền bộ này cho.`,
                    ) &&
                    void act(async () => {
                      await api.delete(`/admin/permission-sets/${set.id}`);
                      await onDeleted();
                    }, `Đã xoá bộ quyền "${set.name}".`)
                  }
                />
              </>
            )}
          </>
        }
      >
        <div className="adm-pad" style={{ display: "grid", gap: 10 }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
            {!set.builtin && (
              <label className="adm-field" style={{ flex: "1 1 200px" }}>
                <span className="small muted">Tên</span>
                <input value={name} onChange={(e) => setName(e.target.value)} maxLength={100} required />
              </label>
            )}
            <label className="adm-field" style={{ flex: "3 1 260px" }}>
              <span className="small muted">Mô tả</span>
              <input value={description} onChange={(e) => setDescription(e.target.value)} maxLength={500} />
            </label>
          </div>
          {(set.teams?.length ?? 0) > 0 && (
            <div className="chips" style={{ marginBottom: 0 }}>
              {(set.teams ?? []).map((t) => (
                <span key={t.id} className="pill" title="Mọi người đang ở team này có bộ quyền">
                  Team {t.name}
                </span>
              ))}
            </div>
          )}
          {set.members.length > 0 && (
            <div className="chips" style={{ marginBottom: 0 }}>
              {set.members.slice(0, 12).map((m) => (
                <span key={m.id} className="pill">
                  {personName(m)}
                </span>
              ))}
              {set.members.length > 12 && <span className="pill">+{set.members.length - 12}</span>}
            </div>
          )}
          {projectNotes.length > 0 && (
            <Alert tone="warning">
              {projectNotes.join(" ")} {PROJECT_SCOPE_FIX}
            </Alert>
          )}
          <div className="toolbar" style={{ margin: 0 }}>
            <input
              className="compact"
              type="search"
              placeholder="Tìm quyền"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="Tìm quyền"
            />
            <label className="inline-check small">
              <input type="checkbox" checked={heldOnly} onChange={(e) => setHeldOnly(e.target.checked)} />
              Chỉ quyền đang có ({held})
            </label>
            <span className="spacer" />
            {dirty && (
              <button type="button" className="sm ghost" onClick={() => { setDraft(original); setName(set.name); setDescription(set.description ?? ""); }} disabled={busy}>
                Hoàn tác
              </button>
            )}
            <button type="button" className="primary sm" onClick={save} disabled={busy || !dirty || (!set.builtin && !name.trim())}>
              Lưu
            </button>
          </div>
        </div>
        <div className="adm-pad" style={{ paddingTop: 0 }}>
          <div className="perm-split">
            <nav className="perm-groups" aria-label="Nhóm chức năng">
              {catalog.groups.map((g) => {
                const active = !q && g.name === current?.name;
                const changed = changedIn(g);
                return (
                  <button
                    key={g.name}
                    type="button"
                    className={`perm-group${active ? " active" : ""}`}
                    aria-current={active ? "true" : undefined}
                    onClick={() => {
                      setGroup(g.name);
                      setQuery("");
                    }}
                  >
                    <span>
                      {g.name}
                      {changed && (
                        <span className="perm-dirty" aria-label="có thay đổi chưa lưu" title="Có thay đổi chưa lưu">
                          {" "}
                          •
                        </span>
                      )}
                    </span>
                    <span className="perm-count">
                      {heldIn(g)}/{g.permissions.length}
                    </span>
                  </button>
                );
              })}
            </nav>
            <div className="perm-panel" role="group" aria-label={q ? "Kết quả tìm" : `Quyền: ${current?.name ?? ""}`}>
              <div className="perm-panel-head small" style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                <strong>{q ? `Kết quả tìm "${query.trim()}"` : current?.name}</strong>
                {!q && current && current.permissions.length > 1 && (
                  <span style={{ display: "flex", gap: 6, flexWrap: "wrap" }} role="group" aria-label="Mức nhanh cho cả nhóm">
                    {(["view", "operate", "full"] as Level[]).map((level) => (
                      <button
                        key={level}
                        type="button"
                        className="sm ghost"
                        title={
                          level === "view"
                            ? "Chỉ các quyền xem của nhóm"
                            : level === "operate"
                              ? "Xem và làm việc hằng ngày; không duyệt, xoá, cấu hình, quản trị"
                              : "Mọi quyền của nhóm"
                        }
                        onClick={() => setDraft({ ...draft, ...levelDraft(current.permissions, level) })}
                      >
                        {LEVEL_LABEL[level]}
                      </button>
                    ))}
                    <button
                      type="button"
                      className="sm ghost"
                      onClick={() => setDraft({ ...draft, ...Object.fromEntries(current.permissions.map((p) => [p.key, ""])) })}
                    >
                      Bỏ hết nhóm
                    </button>
                  </span>
                )}
              </div>
              {shown.length === 0 ? (
                <p className="muted small" style={{ margin: 0 }}>
                  {q ? "Không có quyền nào khớp." : heldOnly ? "Nhóm này chưa có quyền nào được bật." : "Nhóm này không có quyền."}
                </p>
              ) : (
                <ul className="perm-rows">
                  {shown.map((p) => {
                    const id = `set-${set.id}-${p.key}`;
                    const changed = (draft[p.key] || "") !== (original[p.key] || "");
                    return (
                      <li key={p.key} className={`perm-row${changed ? " changed" : ""}`}>
                        <div className="perm-row-label">
                          <label htmlFor={id}>
                            {p.label}{" "}
                            {p.sensitive && (
                              <Pill tone="warn" icon="alert" title="Chạm tới dữ liệu cá nhân: cần xác nhận khi cấp">
                                Nhạy cảm
                              </Pill>
                            )}
                            {(p.notes ?? []).map((n) =>
                              NOTE_LABEL[n] ? (
                                <Pill key={n} tone={n === "irreversible" ? "bad" : "info"} title={NOTE_LABEL[n].title}>
                                  {NOTE_LABEL[n].text}
                                </Pill>
                              ) : null,
                            )}
                          </label>
                          <span className="small muted">
                            {q ? `${p.group} · ` : ""}
                            <code>{p.key}</code>
                            {p.split_from && <> · tách từ “{byKey[p.split_from]?.label ?? p.split_from}”</>}
                          </span>
                        </div>
                        {p.flag ? (
                          <input
                            id={id}
                            type="checkbox"
                            checked={draft[p.key] === "flag"}
                            onChange={(e) => setDraft({ ...draft, [p.key]: e.target.checked ? "flag" : "" })}
                          />
                        ) : (
                          <select
                            id={id}
                            className="compact"
                            value={draft[p.key] ?? ""}
                            onChange={(e) => setDraft({ ...draft, [p.key]: e.target.value })}
                          >
                            <option value="">Không</option>
                            {p.scopes.map((sc) => (
                              <option key={sc} value={sc}>
                                {scopeLabel(sc)}
                              </option>
                            ))}
                          </select>
                        )}
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          </div>
        </div>
        <p className="adm-foot muted small">
          Phạm vi: Của mình ⊂ Team (người mình lead/manage) ⊂ Dự án mình quản lý (chỉ dự án mình có quyền manage, không gồm dự án
          chỉ được xem) ⊂ Tất cả (mọi dự án mình truy cập được). Quyền hiệu lực là hợp các bộ, lấy phạm vi rộng nhất. Admin luôn có mọi quyền.
        </p>
      </Card>
    </>
  );
}

/** docs/specs/21 §18.6: the rights no set that is given to someone (or a team) holds: only an
 * admin has them. A dự án's own sets and a person's ticked rights are not counted here. */
function Unassigned({ sets, catalog }: { sets: PermissionSetRow[]; catalog: PermissionCatalog }) {
  const given = new Set(sets.filter((s) => s.member_count > 0 || (s.teams?.length ?? 0) > 0).flatMap((s) => s.items.map((i) => i.permission)));
  const missing = catalog.groups.flatMap((g) => g.permissions.filter((p) => !given.has(p.key)).map((p) => ({ ...p, group: g.name })));
  if (!missing.length) return null;
  return (
    <Card title="Chưa cấp cho ai ngoài admin" subtitle="Không bộ nào đang được gán chứa các quyền này (trừ bộ của dự án và quyền tick riêng)." collapsible defaultCollapsed>
      <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
        {missing.map((p) => (
          <li key={p.key}>
            {p.label} <span className="muted">· {p.group} · <code>{p.key}</code></span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

/** docs/specs/21 §18.6 "Xem thử như người này": the menus and Admin tabs a person sees, from the
 * server's /auth/me answer for them (labels only, none of their data). */
function Preview({ userId }: { userId: number }) {
  const preview = useApi<Me>(`/admin/users/${userId}/preview`);
  if (!preview.data) return <Loading error={preview.error} rows={2} />;
  const me = preview.data;
  const { primary, secondary } = navItems(me);
  const tabs = adminTabs(me);
  return (
    <div className="stack" style={{ gap: 8 }}>
      <p className="small muted" style={{ margin: 0 }}>
        Menu người này thấy khi đăng nhập (tính ở máy chủ, giống hệt màn của họ). Nút trong từng màn hiện theo các quyền bên dưới.
      </p>
      <div className="chips" style={{ margin: 0 }}>
        {[...primary, ...secondary].map((i) => (
          <span key={i.href} className="pill">
            {i.label}
          </span>
        ))}
      </div>
      {tabs.length > 0 && (
        <p className="small" style={{ margin: 0 }}>
          Tab Admin: {tabs.join(", ")}
        </p>
      )}
    </div>
  );
}

/** Small modal shell, as ConfirmRemove: Escape and the backdrop close it unless busy. */
function Modal({ title, busy, onCancel, children }: { title: string; busy: boolean; onCancel: () => void; children: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onCancel();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onCancel]);
  return (
    <div className="modal-backdrop" onClick={() => !busy && onCancel()}>
      <div className="modal card" role="dialog" aria-modal="true" aria-labelledby="perm-modal-title" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h2 id="perm-modal-title">{title}</h2>
          <IconButton icon="close" label="Đóng" onClick={onCancel} disabled={busy} />
        </div>
        {children}
      </div>
    </div>
  );
}

function SensitiveDialog({
  keys,
  byKey,
  busy,
  onConfirm,
  onCancel,
}: {
  keys: string[];
  byKey: Record<string, CatalogPermission>;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <Modal title="Cấp quyền nhạy cảm?" busy={busy} onCancel={onCancel}>
      <p>Các quyền sau chạm tới dữ liệu cá nhân (đánh giá, hồ sơ tháng, điểm). Việc cấp được ghi audit log.</p>
      <ul className="modal-list">
        {keys.map((k) => (
          <li key={k}>
            {byKey[k]?.label ?? k} <code className="muted small">{k}</code>
          </li>
        ))}
      </ul>
      <div className="adm-form-foot">
        <button type="button" className="ghost" onClick={onCancel} disabled={busy}>
          Huỷ
        </button>
        <button type="button" className="primary" onClick={onConfirm} disabled={busy} autoFocus>
          Xác nhận cấp
        </button>
      </div>
    </Modal>
  );
}

function NameDialog({
  title,
  initial,
  busy,
  onSave,
  onCancel,
}: {
  title: string;
  initial: string;
  busy: boolean;
  onSave: (name: string, description: string) => void;
  onCancel: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => input.current?.select(), []);
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    onSave(String(f.get("name") ?? "").trim(), String(f.get("description") ?? "").trim());
  };
  return (
    <Modal title={title} busy={busy} onCancel={onCancel}>
      <form className="adm-form" onSubmit={submit}>
        <label className="adm-field">
          <span className="small muted">Tên</span>
          <input ref={input} name="name" defaultValue={initial} required maxLength={100} autoFocus />
        </label>
        <label className="adm-field">
          <span className="small muted">Mô tả (tuỳ chọn)</span>
          <input name="description" maxLength={500} />
        </label>
        <div className="adm-form-foot">
          <button type="button" className="ghost" onClick={onCancel} disabled={busy}>
            Huỷ
          </button>
          <button type="submit" className="primary" disabled={busy}>
            {initial ? "Nhân bản" : "Tạo"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function AssignDrawer({
  set,
  busy,
  onClose,
  onSave,
}: {
  set: PermissionSetRow;
  busy: boolean;
  onClose: () => void;
  onSave: (ids: number[]) => void;
}) {
  const users = useApi<Person[]>("/users");
  const [chosen, setChosen] = useState<Set<number>>(() => new Set(set.members.map((m) => m.id)));
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const people = (users.data ?? []).filter((u) => u.active !== false && !u.is_admin);
  const shown = people.filter((u) => !q || `${u.full_name ?? ""} ${u.primary_email ?? ""}`.toLowerCase().includes(q));
  const toggle = (id: number) => {
    const next = new Set(chosen);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setChosen(next);
  };
  return (
    <Drawer
      title={`Gán "${set.name}"`}
      width={480}
      onClose={onClose}
      actions={
        <button type="button" className="primary sm" disabled={busy || !users.data} onClick={() => onSave([...chosen])}>
          Lưu ({chosen.size})
        </button>
      }
    >
      {!users.data ? (
        <Loading error={users.error} />
      ) : (
        <div style={{ display: "grid", gap: 8 }}>
          <div className="toolbar" style={{ margin: 0 }}>
            <input
              className="compact"
              type="search"
              placeholder="Tìm người"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="Tìm người"
              autoFocus
            />
            <button type="button" className="sm ghost" onClick={() => setChosen(new Set([...chosen, ...shown.map((u) => u.id)]))}>
              Chọn tất cả ({shown.length})
            </button>
            <button type="button" className="sm ghost" onClick={() => setChosen(new Set())}>
              Bỏ chọn
            </button>
          </div>
          <p className="muted small" style={{ margin: 0 }}>
            Admin luôn có mọi quyền nên không cần gán.
          </p>
          <div style={{ display: "grid", gap: 2 }}>
            {shown.map((u) => (
              <label key={u.id} className="inline-check" style={{ padding: "6px 4px" }}>
                <input type="checkbox" checked={chosen.has(u.id)} onChange={() => toggle(u.id)} />
                <span>
                  {personName(u)}
                  {u.full_name && u.primary_email && <span className="muted small"> · {u.primary_email}</span>}
                </span>
              </label>
            ))}
            {shown.length === 0 && <p className="muted small">Không có ai khớp.</p>}
          </div>
        </div>
      )}
    </Drawer>
  );
}

/** Give a custom set to teams (docs/specs/21 §11): whoever is in them now holds it. */
function TeamAssignDrawer({
  set,
  busy,
  onClose,
  onSave,
}: {
  set: PermissionSetRow;
  busy: boolean;
  onClose: () => void;
  onSave: (ids: number[]) => void;
}) {
  const teams = useApi<{ id: number; name: string; parent_id?: number | null }[]>("/teams");
  const [chosen, setChosen] = useState<Set<number>>(() => new Set((set.teams ?? []).map((t) => t.id)));
  const toggle = (id: number) => {
    const next = new Set(chosen);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setChosen(next);
  };
  return (
    <Drawer
      title={`Gán "${set.name}" cho team`}
      width={420}
      onClose={onClose}
      actions={
        <button type="button" className="primary sm" disabled={busy || !teams.data} onClick={() => onSave([...chosen])}>
          Lưu ({chosen.size})
        </button>
      }
    >
      {!teams.data ? (
        <Loading error={teams.error} />
      ) : (
        <div style={{ display: "grid", gap: 8 }}>
          <p className="muted small" style={{ margin: 0 }}>
            Mọi người đang ở team được chọn có bộ quyền này; ai vào team sau tự có, ai rời team thì mất. Ví dụ: gán “Tester” cho team QA.
          </p>
          <div style={{ display: "grid", gap: 2 }}>
            {[...teams.data]
              .sort((a, b) => a.name.localeCompare(b.name))
              .map((t) => (
                <label key={t.id} className="inline-check" style={{ padding: "6px 4px" }}>
                  <input type="checkbox" checked={chosen.has(t.id)} onChange={() => toggle(t.id)} />
                  <span>{t.name}</span>
                </label>
              ))}
            {teams.data.length === 0 && <p className="muted small">Chưa có team nào.</p>}
          </div>
        </div>
      )}
    </Drawer>
  );
}

/** "Quyền hiệu lực của một người": pick a person, see each right and the set it comes from. */
function EffectiveView() {
  const users = useApi<Person[]>("/users");
  const [userId, setUserId] = useState<number | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const preview = useApi<UserPermissions>(userId ? `/admin/users/${userId}/permissions` : null);
  const { catalog, byKey, scopeLabel } = useCatalog();
  const data = preview.data;
  const held = new Map((data?.permissions ?? []).map((p) => [p.key, p]));
  const total = Object.keys(byKey).length;
  return (
    <Card
      title="Quyền của một người"
      subtitle="Chọn người, chọn nhóm chức năng rồi tick quyền; quyền từ bộ đã gán hiện kèm nguồn."
      collapsible={false}
      flush
    >
      <div className="toolbar adm-pad">
        <select
          className="compact"
          value={userId ?? ""}
          onChange={(e) => {
            setUserId(e.target.value ? Number(e.target.value) : null);
            setPreviewing(false);
          }}
          aria-label="Chọn người"
          disabled={!users.data}
        >
          <option value="">Chọn người…</option>
          {(users.data ?? [])
            .filter((u) => u.active !== false)
            .map((u) => (
              <option key={u.id} value={u.id}>
                {personName(u)}
              </option>
            ))}
        </select>
        {data && (
          <span className="chips" style={{ margin: 0 }}>
            {data.is_admin ? (
              <Pill tone="primary">Admin: mọi quyền</Pill>
            ) : (
              data.sets.map((s) => (
                <Pill key={s.id} tone={s.via === "given" ? "info" : undefined} title={s.via === "team" ? `Qua team ${s.teams?.join(", ") ?? ""}` : s.via === "personal" ? "Quyền tick riêng" : "Được gán"}>
                  {s.name}
                </Pill>
              ))
            )}
            <span className="muted small">
              {data.permissions.length}/{total} quyền
            </span>
          </span>
        )}
      </div>
      {userId && (
        <div className="adm-pad" style={{ paddingTop: 0 }}>
          {previewing ? (
            <Preview userId={userId} />
          ) : (
            <button type="button" className="sm" onClick={() => setPreviewing(true)}>
              <Icon name="user" size={14} /> Xem thử như người này
            </button>
          )}
        </div>
      )}
      {!userId ? (
        <EmptyState icon="user" title="Chọn một người để xem và tick quyền" />
      ) : (
        <div className="adm-pad">
          <ProfilePermissions key={userId} userId={userId} onChanged={() => void preview.mutate()} />
        </div>
      )}
    </Card>
  );
}

