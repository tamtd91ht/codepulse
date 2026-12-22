"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { SubPanel, type SubTab, SubTabs } from "@/components/AdminTabs";
import { Alert, Pill } from "@/components/ui";
import { ApiError, api, sensitiveAt, useApi } from "@/lib/api";
import { PROJECT_SCOPE_FIX, projectScopeNotes, widest } from "@/lib/projectScope";
import type { CatalogPermission, PermissionCatalog, PermissionSetRow, UserPermissions } from "@/lib/types";

const RANK: Record<string, number> = { own: 1, team: 2, project: 3, all: 4, flag: 4 };
type Own = Record<string, string>;

/**
 * One person's permissions (docs/specs/21 §9), on their profile and on Admin › Phân quyền:
 * a menu of features on the left; the feature picked shows its permissions to tick (a flag) or
 * to set at a scope. What their sets give stays shown ("đã có từ Lead"), ticks go to their own
 * set; a second tab gives and takes sets, built-in ones included: a role gives no set
 * (docs/specs/21 §16), it only suggests one. Not a long page: one feature at a time.
 */
export function ProfilePermissions({ userId, onChanged }: { userId: number; onChanged?: () => void }) {
  const held = useApi<UserPermissions>(`/admin/users/${userId}/permissions`);
  const own = useApi<Own>(`/admin/users/${userId}/own-permissions`);
  const sets = useApi<PermissionSetRow[]>("/admin/permission-sets");
  const catalog = useApi<PermissionCatalog>("/admin/permissions/catalog");
  const [draft, setDraft] = useState<Own | null>(null);
  const [chosen, setChosen] = useState<Set<number> | null>(null);
  const [group, setGroup] = useState<string | null>(null);
  const [tab, setTab] = useState<"perms" | "sets">("perms");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<{ keys: string[]; go: () => void } | null>(null);

  const byKey = useMemo(() => {
    const out: Record<string, CatalogPermission & { group: string }> = {};
    for (const g of catalog.data?.groups ?? []) for (const p of g.permissions) out[p.key] = { ...p, group: g.name };
    return out;
  }, [catalog.data]);
  const scopeLabel = (scope: string) =>
    scope === "flag" ? "Có" : (catalog.data?.scopes.find((s) => s.key === scope)?.label ?? scope);
  const given = useMemo(() => new Set((held.data?.sets ?? []).filter((s) => s.via === "given").map((s) => s.id)), [held.data]);
  // docs/specs/21 §14: an archived set is given to nobody new; one already held stays listed.
  // §16: built-in sets are given and taken here like the others.
  const custom = useMemo(
    () => (sets.data ?? []).filter((s) => !s.archived || given.has(s.id)),
    [sets.data, given],
  );
  useEffect(() => {
    if (own.data) setDraft({ ...own.data });
  }, [own.data]);
  useEffect(() => {
    if (held.data) setChosen(new Set(given));
  }, [held.data, given]);
  useEffect(() => {
    if (!group && catalog.data?.groups.length) setGroup(catalog.data.groups[0].name);
  }, [catalog.data, group]);

  const loadError = held.error ?? own.error ?? sets.error ?? catalog.error;
  if (!held.data || !own.data || !sets.data || !catalog.data || !draft || !chosen)
    return (
      <p className="small muted" role="status">
        {loadError ? `Không tải được quyền: ${loadError.message}` : "Đang tải quyền…"}
      </p>
    );
  const h = held.data;
  if (h.is_admin)
    return (
      <p className="small">
        <Pill tone="info">Admin</Pill> <span className="muted">Có mọi quyền (theo ADMIN_EMAILS), không cần cấp thêm.</span>
      </p>
    );
  if (!h.active) return <p className="small muted">Tài khoản đang tắt: không có quyền nào.</p>;

  /** What the person holds without their own set: from role sets and custom sets. */
  const personalId = h.sets.find((s) => s.via === "personal")?.id;
  const inherited = new Map<string, { scope: string; from: string }>();
  for (const p of h.permissions) {
    const src = p.sources.filter((s) => s.set_id !== personalId);
    const best = src.sort((a, b) => RANK[b.scope] - RANK[a.scope])[0];
    if (best) inherited.set(p.key, { scope: best.scope, from: best.name });
  }
  const ownBefore = own.data;
  const permDirty = JSON.stringify(Object.entries(draft).filter(([, v]) => v).sort()) !== JSON.stringify(Object.entries(ownBefore).sort());
  const setsDirty = chosen.size !== given.size || [...chosen].some((id) => !given.has(id));
  const dirty = tab === "perms" ? permDirty : setsDirty;
  const groups = catalog.data.groups;
  const current = groups.find((g) => g.name === group) ?? groups[0];
  const heldIn = (name: string) =>
    groups.find((g) => g.name === name)?.permissions.filter((p) => inherited.has(p.key) || draft[p.key]).length ?? 0;

  const run = async (go: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    setMessage(null);
    try {
      await go();
      setConfirm(null);
      setMessage(ok);
      await Promise.all([held.mutate(), own.mutate(), sets.mutate()]);
      onChanged?.();
    } catch (e) {
      setMessage(`Lỗi: ${e instanceof ApiError ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };
  const savePerms = () => {
    const items = Object.fromEntries(Object.entries(draft).filter(([, v]) => v));
    const widened = Object.keys(items).filter((k) => !ownBefore[k] || RANK[items[k]] > RANK[ownBefore[k]]);
    const sensitive = widened.filter((k) => sensitiveAt(byKey[k], items[k]));
    const go = (confirmed: boolean) =>
      void run(() => api.put(`/admin/users/${userId}/own-permissions`, { items, confirm_sensitive: confirmed }), "Đã lưu quyền riêng.");
    if (sensitive.length) setConfirm({ keys: sensitive, go: () => go(true) });
    else go(false);
  };
  const saveSets = () => {
    const added = custom.filter((s) => chosen.has(s.id) && !given.has(s.id));
    const sensitive = [
      ...new Set(
        added.flatMap((s) => s.items.filter((i) => sensitiveAt(byKey[i.permission], i.scope)).map((i) => i.permission)),
      ),
    ];
    const go = (confirmed: boolean) =>
      void run(
        () => api.put(`/admin/users/${userId}/permission-sets`, { set_ids: [...chosen], confirm_sensitive: confirmed }),
        "Đã lưu bộ quyền gán thêm.",
      );
    if (sensitive.length) setConfirm({ keys: sensitive, go: () => go(true) });
    else go(false);
  };
  const reset = () => (tab === "perms" ? setDraft({ ...ownBefore }) : setChosen(new Set(given)));

  const roleLabel = (role: string) => catalog.data?.roles.find((r) => r.key === role)?.label ?? role;
  const roles = new Set(h.roles);
  const viaTeam = new Map(h.sets.filter((s) => s.teams?.length).map((s) => [s.id, s.teams ?? []]));
  const teamOnly = h.sets.filter((s) => s.via === "team");
  const personal = h.sets.find((s) => s.via === "personal");
  // A set made for a role the person has, not given: worth a look, never given by itself.
  const missing = custom.filter((s) => s.auto_role && roles.has(s.auto_role) && !chosen.has(s.id));
  // And the other way: a role's set still held after the role went (taking it is a choice).
  const stale = custom.filter((s) => s.auto_role && s.auto_role !== "member" && !roles.has(s.auto_role) && given.has(s.id));

  // §18.6: someone who manages no dự án: what the rights at "project" are worth to them, over the
  // ticks and the sets as chosen now (unsaved ones too), each right at its widest scope.
  const heldSets = new Set([...chosen, ...h.sets.filter((s) => s.teams?.length).map((s) => s.id)]);
  const heldItems = [
    ...Object.entries(draft).map(([permission, scope]) => ({ permission, scope })),
    ...sets.data.filter((s) => heldSets.has(s.id)).flatMap((s) => s.items),
  ];
  const effective = widest(heldItems);
  // A dự án-wide right also held at "team" keeps the team's dự án (the server's `team_granted`).
  const byTeam = new Set(heldItems.filter((i) => i.scope === "team" && byKey[i.permission]?.project_only).map((i) => i.permission));
  const projectNotes = h.no_manage
    ? projectScopeNotes(
        Object.keys(effective).filter((k) => effective[k] === "project" && !byTeam.has(k)),
        byKey,
        [h.user.full_name ?? h.user.email ?? "người này"],
      )
    : [];

  const tabs: SubTab<"perms" | "sets">[] = [
    { key: "perms", label: "Quyền theo chức năng", count: h.permissions.length, hint: "Tick quyền cho riêng người này" },
    { key: "sets", label: "Bộ quyền", count: h.sets.length, hint: "Bộ gán cho người này và bộ có qua team" },
  ];

  return (
    <div style={{ display: "grid", gap: 10 }}>
      <SubTabs id={`pp-${userId}`} label="Phân quyền" variant="mini" tabs={tabs} value={tab} onChange={(t) => setTab(t)} />
      {projectNotes.length > 0 && (
        <Alert tone="warning">
          {projectNotes.join(" ")} {PROJECT_SCOPE_FIX}
        </Alert>
      )}
      <SubPanel id={`pp-${userId}`} tab={tab}>
        {tab === "perms" ? (
          <div className="perm-split">
            <nav className="perm-groups" aria-label="Nhóm chức năng">
              {groups.map((g) => {
                const n = heldIn(g.name);
                const active = g.name === current.name;
                return (
                  <button
                    key={g.name}
                    type="button"
                    className={`perm-group${active ? " active" : ""}`}
                    aria-current={active ? "true" : undefined}
                    onClick={() => setGroup(g.name)}
                  >
                    <span>{g.name}</span>
                    <span className="perm-count" aria-label={`${n} quyền đang có`}>
                      {n}/{g.permissions.length}
                    </span>
                  </button>
                );
              })}
            </nav>
            <div className="perm-panel" role="group" aria-label={`Quyền: ${current.name}`}>
              <div className="perm-panel-head small">
                <strong>{current.name}</strong>
                <span className="muted">Tick để cấp riêng cho người này; quyền đã có từ bộ được gán hiện kèm nguồn.</span>
              </div>
              <ul className="perm-rows">
                {current.permissions.map((p) => {
                  const base = inherited.get(p.key);
                  const mine = draft[p.key] ?? "";
                  const id = `pp-${userId}-${p.key}`;
                  return (
                    <li key={p.key} className="perm-row">
                      <div className="perm-row-label">
                        <label htmlFor={id}>
                          {p.label} {p.sensitive && <Pill tone="warn">Nhạy cảm</Pill>}
                        </label>
                        {base && (
                          <span className="small muted">
                            Đã có: {scopeLabel(base.scope)} · từ {base.from}
                          </span>
                        )}
                      </div>
                      {p.flag ? (
                        <input
                          id={id}
                          type="checkbox"
                          checked={Boolean(mine) || Boolean(base)}
                          disabled={busy || Boolean(base)}
                          title={base ? `Đã có từ ${base.from}` : undefined}
                          onChange={(e) => setDraft((d) => ({ ...(d ?? {}), [p.key]: e.target.checked ? "flag" : "" }))}
                        />
                      ) : (
                        <select
                          id={id}
                          className="compact"
                          value={mine}
                          disabled={busy}
                          onChange={(e) => setDraft((d) => ({ ...(d ?? {}), [p.key]: e.target.value }))}
                        >
                          <option value="">{base ? `Giữ như vai trò (${scopeLabel(base.scope)})` : "Không"}</option>
                          {p.scopes.map((sc) => (
                            <option key={sc} value={sc} disabled={base ? RANK[sc] <= RANK[base.scope] : false}>
                              {scopeLabel(sc)}
                            </option>
                          ))}
                        </select>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          </div>
        ) : (
          <div style={{ display: "grid", gap: 10 }}>
            <p className="small muted" style={{ margin: 0 }}>
              Vai trò ({h.roles.map(roleLabel).join(", ")}) chỉ quyết định phạm vi dữ liệu, không tự cấp bộ quyền nào: quyền
              chỉ đến từ các bộ gán dưới đây.
            </p>
            {missing.length > 0 && (
              <p className="small" role="note" style={{ margin: 0 }}>
                <Pill tone="warn">Gợi ý</Pill> Người này có vai trò{" "}
                {[...new Set(missing.map((s) => roleLabel(s.auto_role ?? "")))].join(", ")} nhưng chưa được gán bộ{" "}
                {missing.map((s) => s.name).join(", ")}.
              </p>
            )}
            {stale.length > 0 && (
              <p className="small" role="note" style={{ margin: 0 }}>
                <Pill tone="warn">Lưu ý</Pill> Người này vẫn giữ bộ {stale.map((s) => s.name).join(", ")} dù không còn vai trò{" "}
                {[...new Set(stale.map((s) => roleLabel(s.auto_role ?? "")))].join(", ")}. Bỏ tick nếu không cần nữa.
              </p>
            )}
            <fieldset style={{ border: 0, padding: 0, margin: 0, display: "grid", gap: 6 }}>
              <legend className="small" style={{ fontWeight: 600 }}>
                Bộ quyền gán cho người này
              </legend>
              {custom.map((s) => {
                const teams = viaTeam.get(s.id);
                return (
                  <label key={s.id} className="small" style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
                    <input
                      type="checkbox"
                      checked={chosen.has(s.id)}
                      disabled={busy}
                      onChange={() =>
                        setChosen((prev) => {
                          const next = new Set(prev);
                          if (next.has(s.id)) next.delete(s.id);
                          else next.add(s.id);
                          return next;
                        })
                      }
                    />
                    <span>
                      <strong>{s.name}</strong> <span className="muted">· {s.items.length} quyền</span>
                      {s.builtin && (
                        <>
                          {" "}
                          <Pill>Có sẵn</Pill>
                        </>
                      )}
                      {s.auto_role && roles.has(s.auto_role) && (
                        <>
                          {" "}
                          <Pill tone="info">Gợi ý cho {roleLabel(s.auto_role)}</Pill>
                        </>
                      )}
                      {s.items.some((i) => sensitiveAt(byKey[i.permission], i.scope)) && (
                        <>
                          {" "}
                          <Pill tone="warn">Nhạy cảm</Pill>
                        </>
                      )}
                      {s.description && (
                        <span className="muted" style={{ display: "block" }}>
                          {s.description}
                        </span>
                      )}
                      {teams && (
                        <span className="muted" style={{ display: "block" }}>
                          Cũng có qua team {teams.join(", ")}: bỏ tick ở đây người này vẫn giữ bộ khi còn ở team.
                        </span>
                      )}
                    </span>
                  </label>
                );
              })}
            </fieldset>
            {(teamOnly.length > 0 || personal) && (
              <div style={{ display: "grid", gap: 6 }}>
                <span className="small" style={{ fontWeight: 600 }}>
                  Có qua nơi khác
                </span>
                <ul className="small" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 4 }}>
                  {teamOnly.map((s) => (
                    <li key={s.id}>
                      <strong>{s.name}</strong>{" "}
                      <span className="muted">
                        · qua team {(s.teams ?? []).join(", ")}. Gỡ ở{" "}
                        <Link href="/admin#permissions">Admin › Phân quyền</Link> (mục Gán cho team), hoặc đưa người này ra
                        khỏi team.
                      </span>
                    </li>
                  ))}
                  {personal && (
                    <li>
                      <strong>Quyền riêng</strong>{" "}
                      <span className="muted">· bỏ tick các quyền ở tab &quot;Quyền theo chức năng&quot;.</span>
                    </li>
                  )}
                </ul>
              </div>
            )}
          </div>
        )}
      </SubPanel>

      {confirm ? (
        <div className="perm-savebar small" role="alertdialog" aria-label="Xác nhận quyền nhạy cảm">
          <span>
            Cấp quyền <strong>nhạy cảm</strong> (dữ liệu từng người): {confirm.keys.map((k) => byKey[k]?.label ?? k).join(", ")}?
          </span>
          <span style={{ display: "flex", gap: 6 }}>
            <button type="button" className="primary sm" disabled={busy} onClick={confirm.go}>
              Xác nhận cấp
            </button>
            <button type="button" className="ghost sm" disabled={busy} onClick={() => setConfirm(null)}>
              Thôi
            </button>
          </span>
        </div>
      ) : (
        dirty && (
          <div className="perm-savebar">
            <span className="small muted">Có thay đổi chưa lưu</span>
            <span style={{ display: "flex", gap: 6 }}>
              <button type="button" className="ghost sm" disabled={busy} onClick={reset}>
                Huỷ
              </button>
              <button type="button" className="primary sm" disabled={busy} onClick={tab === "perms" ? savePerms : saveSets}>
                {busy ? "Đang lưu…" : "Lưu"}
              </button>
            </span>
          </div>
        )
      )}
      {message && (
        <span className="small" role="status">
          {message}
        </span>
      )}
    </div>
  );
}
