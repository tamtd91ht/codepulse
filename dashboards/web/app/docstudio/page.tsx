"use client";

/**
 * DocStudio (docs/specs/35): the dự án's business knowledge (versions, compare, rollback),
 * imports reviewed item by item, BRD / SRS / test cases / automation scripts generated from it,
 * traceability, and the admin's templates and automation repos.
 */

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { mutate as mutateGlobal } from "swr";

import { ConfirmHost, ask } from "@/components/Confirm";
import { Modal } from "@/components/CriteriaParts";
import { DocMarkdown } from "@/components/DocMarkdown";
import { askItems, askRollback, forgetChoice } from "@/components/StudioDelete";
import { StudioDocEditor } from "@/components/StudioDocEditor";
import { ItemBody } from "@/components/StudioOriginal";
import { GenerateDocs, type GeneratePreset } from "@/components/DocStudioGenerate";
import { ApprovedLibrary } from "@/components/DocStudioLibrary";
import { DeletePicked, SourceLibrary, refreshSources } from "@/components/DocStudioSources";
import { Icon, IconButton } from "@/components/icons";
import { EditItem, ItemTree } from "@/components/StudioItems";
import { WorkLine, useStudioWork } from "@/components/StudioWork";
import { Alert, Card, Drawer, EmptyState, Loading, Message, PageHeader, Pill, Segmented } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";
import {
  CATEGORY,
  DOC_KIND,
  DOC_STATUS,
  DOC_WRITTEN,
  FRAMEWORKS,
  IMPORT_STATUS,
  KIND_LABEL,
  LABEL,
  PRIORITY,
  RESOLUTION,
  depth,
  treeOrder,
  type Compare,
  type DocBrief,
  type DocComment,
  type DocDetail,
  type DocKind,
  type ImportBrief,
  type ImportDetail,
  type Kb,
  type KbItem,
  type KbVersion,
  type Label,
  type Proposal,
  type Repo,
  type Resolution,
  type StudioCase,
  type StudioProject,
  type StudioProjects,
  type Target,
  type Template,
  type Trace,
  type TraceCell,
  confirmed,
  generateRight,
  itemsUnder,
  studioHolds,
} from "@/lib/docstudio";
import { type SourceTree, placeName } from "@/lib/docstudioSources";
import { unfinished } from "@/lib/docstudioWork";
import { dateTime } from "@/lib/format";

type Tab = "kb" | "imports" | "docs" | "trace" | "config";

const errorText = (e: unknown) => `Lỗi: ${e instanceof ApiError ? e.message : String(e)}`;
/** Poll while something runs; module-level so SWR does not restart its timer on each render. */
const pollImports = (latest?: ImportBrief[]) => (latest?.some((i) => unfinished(i.status)) ? 4000 : 0);
const pollImport = (latest?: ImportDetail) => (latest && unfinished(latest.status) ? 3000 : 0);
const pollDocs = (latest?: DocBrief[]) => (latest?.some((d) => unfinished(d.status)) ? 4000 : 0);
const pollDoc = (latest?: DocDetail) => (latest && unfinished(latest.status) ? 4000 : 0);
/** After the knowledge moves to a new version, the dự án list shows it. */
const refreshProjects = () => mutateGlobal("/docstudio/projects");

/** A screenshot uploaded for the next import, with a local preview. */
type Shot = { id: number; name: string; size: number; preview: string };

export default function DocStudioPage() {
  // useSearchParams needs a Suspense boundary in Next 16.
  return (
    <Suspense fallback={<Loading rows={4} />}>
      <DocStudio />
    </Suspense>
  );
}

function DocStudio() {
  const params = useSearchParams();
  const router = useRouter();
  const linkedProject = Number(params.get("project")) || null;
  const linkedDoc = Number(params.get("doc")) || null;
  const linkedItem = params.get("item");
  const linkedSource = Number(params.get("source")) || null;
  const projects = useApi<StudioProjects>("/docstudio/projects");
  const [projectId, setProjectId] = useState<number | null>(linkedProject);
  const [tab, setTab] = useState<Tab>(linkedDoc ? "docs" : linkedSource || params.get("tab") === "imports" ? "imports" : "kb");
  const list = projects.data?.projects ?? [];
  useEffect(() => {
    // The first dự án when none is chosen, or when the chosen one is no longer listed.
    if (list.length && !list.some((p) => p.id === projectId)) setProjectId(list[0].id);
  }, [projectId, list]);
  // A notification opened while already here only changes the address.
  useEffect(() => {
    if (!linkedSource) return;
    if (linkedProject) setProjectId(linkedProject);
    setTab("imports");
  }, [linkedSource, linkedProject]);
  const project = list.find((p) => p.id === projectId) ?? null;
  // From the library of Kho nghiệp vụ: a document to open, or a format and a function to make.
  // Each is for the dự án it came from and is used once: coming back to the tab, or choosing
  // another dự án, starts from what the person did last, not from the library's last press.
  const [openDoc, setOpenDoc] = useState<{ project: number; id: number } | null>(null);
  const [preset, setPreset] = useState<GeneratePreset | null>(null);
  const tabs: { value: Tab; label: string }[] = [
    { value: "kb", label: "Kho nghiệp vụ" },
    { value: "imports", label: "Import" },
    { value: "docs", label: "Sinh tài liệu" },
    { value: "trace", label: "Truy vết" },
    ...(projects.data?.can_config ? [{ value: "config" as Tab, label: "Cấu hình" }] : []),
  ];

  return (
    <>
      <ConfirmHost scope={`${projectId}-${tab}`} />
      <PageHeader
        title="DocStudio"
        eyebrow="Nghiệp vụ & tài liệu"
        subtitle="Kho nghiệp vụ có phiên bản; sinh BRD, SRS, test case, script automation từ kho, có duyệt và truy vết."
        actions={
          list.length > 0 ? (
            <label className="adm-field">
              <span className="small muted">Dự án</span>
              <select value={projectId ?? ""} onChange={(e) => setProjectId(Number(e.target.value))}>
                {list.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                    {p.version ? ` (v${p.version})` : ""}
                  </option>
                ))}
              </select>
            </label>
          ) : null
        }
      />
      {projects.error || !projects.data ? (
        <Loading error={projects.error} />
      ) : !project ? (
        <EmptyState icon="folder" title="Chưa có dự án nào bạn dùng được DocStudio">
          Cần quyền xem tài liệu hoặc quyền DocStudio ở một dự án.
        </EmptyState>
      ) : (
        <>
          <div className="toolbar studio-tabs">
            <Segmented label="Mục DocStudio" value={tab} onChange={setTab} options={tabs} />
            <span className="spacer" />
            <span className="small muted">
              {project.can_approve ? "Bạn duyệt được" : project.can_use ? "Bạn import / sinh được" : "Chỉ xem"}
              {/* docs/specs/21 §19: a hidden button says why, one click away. */}
              {(project.rights ? project.rights.length === 0 : !project.can_use && !project.can_approve) && (
                <>
                  {" · "}
                  <Link href={`/me/permissions?check=docstudio.use&project=${project.id}`}>Vì sao?</Link>
                </>
              )}
            </span>
          </div>
          {/* Keyed by dự án: drawers, picks and forms never carry over to another one. */}
          <div key={project.id}>
            {tab === "kb" && (
              <KbArea
                project={project}
                initialItem={project.id === linkedProject ? linkedItem : null}
                onOpen={(id) => {
                  setOpenDoc({ project: project.id, id });
                  setTab("docs");
                }}
                onGenerate={(kind, key) => {
                  setPreset({ kind, key, at: Date.now(), project: project.id });
                  setTab("docs");
                }}
              />
            )}
            {tab === "imports" && (
              <ImportsTab
                project={project}
                initialSource={project.id === linkedProject ? linkedSource : null}
                onSourceClosed={() => {
                  if (linkedSource) router.replace(`/docstudio?project=${project.id}&tab=imports`, { scroll: false });
                }}
              />
            )}
            {tab === "docs" && (
              <DocsTab
                project={project}
                initialDoc={openDoc?.project === project.id ? openDoc.id : project.id === linkedProject ? linkedDoc : null}
                preset={preset?.project === project.id ? preset : null}
                onTaken={(what) => (what === "doc" ? setOpenDoc(null) : setPreset(null))}
              />
            )}
            {tab === "trace" && <TraceTab project={project} />}
            {tab === "config" && <ConfigTab project={project} />}
          </div>
        </>
      )}
    </>
  );
}

/* ---------------- Kho nghiệp vụ ---------------- */

/** One item of the knowledge corrected by hand; saving makes a new version (§3.1). */
/** A rule typed straight into the knowledge: no AI, no approval, a new version (§3.1). */
function AddRule({
  projectId,
  onClose,
  onAdded,
  onConflict,
}: {
  projectId: number;
  onClose: () => void;
  onAdded: (text: string) => void;
  /** Somebody else changed the knowledge or the tree: look again. */
  onConflict: () => void;
}) {
  const tree = useApi<SourceTree>(`/docstudio/${projectId}/tree`);
  const [place, setPlace] = useState("");
  const [code, setCode] = useState("");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const nodes = tree.data?.nodes ?? [];
  // A place deleted meanwhile is no longer chosen.
  const chosen = place === "common" || nodes.some((n) => String(n.id) === place) ? place : "";

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const out = await api.post<KbVersion>(`/docstudio/${projectId}/kb/items`, {
        node_id: chosen === "common" ? null : Number(chosen),
        code: code.trim() || null,
        title: title.trim(),
        body: body.trim(),
      });
      onAdded(`Đã thêm “${title.trim()}” ở phiên bản ${out.number}.`);
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
      if (err instanceof ApiError && err.status === 409) onConflict();
    }
  }

  return (
    <Modal
      title="Thêm quy tắc"
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button type="button" className="ghost" disabled={busy} onClick={onClose}>
            Đóng
          </button>
          <button type="submit" form="studio-add-rule" className="primary" disabled={busy || !chosen || !title.trim()}>
            {busy ? "Đang thêm…" : "Thêm vào kho"}
          </button>
        </>
      }
    >
      {!tree.data ? (
        <Loading error={tree.error} rows={4} />
      ) : (
        <form id="studio-add-rule" className="stack" onSubmit={save}>
          {error && <Alert tone="error">{error}</Alert>}
          <label className="adm-field">
            <span className="small muted">Áp dụng cho *</span>
            <select value={chosen} disabled={busy} onChange={(e) => setPlace(e.target.value)}>
              <option value="">Chọn module hoặc chức năng</option>
              <option value="common">Chung toàn dự án</option>
              {nodes.map((n) => (
                <option key={n.id} value={n.id}>
                  {placeName("node", n.id, nodes)}
                  {n.kind === "module" ? " (mọi chức năng)" : ""}
                </option>
              ))}
            </select>
            <span className="small muted">Chưa có module hoặc chức năng cần dùng? Thêm ở cây trong tab Import.</span>
          </label>
          <label className="adm-field">
            <span className="small muted">Mã (không bắt buộc)</span>
            <input value={code} maxLength={20} placeholder="R1, AC-2" disabled={busy} onChange={(e) => setCode(e.target.value)} />
          </label>
          <label className="adm-field">
            <span className="small muted">Tên *</span>
            <input value={title} maxLength={300} placeholder="Khoá tài khoản" disabled={busy} onChange={(e) => setTitle(e.target.value)} />
          </label>
          <label className="adm-field">
            <span className="small muted">Nội dung</span>
            <textarea
              rows={6}
              value={body}
              maxLength={8000}
              placeholder="Sai mật khẩu 5 lần liên tiếp thì khoá 15 phút."
              disabled={busy}
              onChange={(e) => setBody(e.target.value)}
            />
          </label>
          <p className="small muted">Quy tắc vào kho ngay ở một phiên bản mới, không qua AI và không chờ duyệt.</p>
        </form>
      )}
    </Modal>
  );
}

/** The approved documents by function (the mockup's Kho nghiệp vụ), and beside them what the
 * app keeps of the knowledge itself: its items, edits by hand, versions and rollback. */
function KbArea({
  project,
  initialItem,
  onOpen,
  onGenerate,
}: {
  project: StudioProject;
  initialItem: string | null;
  onOpen: (id: number) => void;
  onGenerate: (kind: DocKind, key: string) => void;
}) {
  const [view, setView] = useState<"docs" | "items">(initialItem ? "items" : "docs");
  return (
    <>
      <div className="toolbar">
        <Segmented
          label="Xem kho"
          value={view}
          onChange={setView}
          options={[
            { value: "docs", label: "Tài liệu đã duyệt" },
            { value: "items", label: "Mục nghiệp vụ & lịch sử" },
          ]}
        />
      </div>
      {view === "docs" ? (
        <ApprovedLibrary project={project} onOpen={onOpen} onGenerate={onGenerate} onHistory={() => setView("items")} />
      ) : (
        <KbTab project={project} initialItem={initialItem} />
      )}
    </>
  );
}

function KbTab({ project, initialItem }: { project: StudioProject; initialItem: string | null }) {
  const [picked, setPicked] = useState<number | null>(null);
  const kb = useApi<Kb>(`/docstudio/${project.id}/kb${picked ? `?version=${picked}` : ""}`, { keepPreviousData: true });
  const versions = useApi<KbVersion[]>(`/docstudio/${project.id}/kb/versions`);
  const [q, setQ] = useState(initialItem ?? "");
  const [cmp, setCmp] = useState<{ a: number; b: number } | null>(null);
  const compared = useApi<Compare>(cmp ? `/docstudio/${project.id}/kb/compare?a=${cmp.a}&b=${cmp.b}` : null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const items = (kb.data?.items ?? []).filter(
    (i) => !q.trim() || `${i.code ?? ""} ${i.title} ${i.body} ${i.key}`.toLowerCase().includes(q.trim().toLowerCase()),
  );

  // With the version it was opened from: one saved meanwhile must not be overwritten.
  const [editing, setEditing] = useState<{ item: KbItem; version: number } | null>(null);
  const [adding, setAdding] = useState(false);
  const seen = kb.data?.version ?? 0;
  const latest = kb.data?.version != null && kb.data.version === kb.data.current;

  /** After a change by hand, or a refusal because somebody else made one. */
  async function reload() {
    setPicked(null);
    await Promise.all([mutateGlobal(`/docstudio/${project.id}/kb`), versions.mutate(), refreshProjects(), refreshSources(project.id)]).catch(
      () => undefined,
    );
  }

  async function saveItem(item: KbItem, version: number, body: { title: string; body: string }): Promise<string | null> {
    try {
      const out = await api.patch<KbVersion>(`/docstudio/${project.id}/kb/items`, { version, key: item.key, ...body });
      setMessage(`Đã lưu “${body.title}” ở phiên bản ${out.number}.`);
      setEditing(null);
      void reload();
      return null;
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        void reload();
        return "Kho vừa có phiên bản mới. Chép lại phần đã sửa, đóng và mở lại mục này.";
      }
      return errorText(e);
    }
  }

  async function removeItem(item: KbItem) {
    const inside = itemsUnder(kb.data?.items ?? [], item.key);
    const what = inside ? `“${item.title}” và ${inside} mục bên trong` : `“${item.title}”`;
    const note = <p className="small muted">Một phiên bản mới được tạo; phiên bản cũ vẫn giữ các mục này.</p>;
    try {
      if (!(await askItems(project.id, [item.key], { title: `Xoá “${item.title}” khỏi kho?`, body: note }))) return;
    } catch (e) {
      return setMessage(errorText(e));
    }
    setBusy(true);
    try {
      const out = await api.delete<KbVersion>(confirmed(`/docstudio/${project.id}/kb/items?key=${encodeURIComponent(item.key)}&version=${seen}`));
      setMessage(`Đã xoá ${what} ở phiên bản ${out.number}.`);
    } catch (e) {
      setMessage(errorText(e));
    } finally {
      await reload();
      setBusy(false);
    }
  }

  async function rollback(version: number) {
    let sure: Awaited<ReturnType<typeof askRollback>>;
    try {
      sure = await askRollback(project.id, version);
    } catch (e) {
      return setMessage(errorText(e));
    }
    if (!sure) return;
    setBusy(true);
    try {
      const out = await api.post<KbVersion>(confirmed(`/docstudio/${project.id}/kb/rollback`), { version, seen: sure.seen });
      setMessage(`Đã tạo phiên bản ${out.number} từ phiên bản ${version}.`);
      setPicked(null);
      await Promise.all([mutateGlobal(`/docstudio/${project.id}/kb`), versions.mutate(), refreshProjects()]);
    } catch (e) {
      setMessage(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid two studio-kb">
      <Card
        title={kb.data?.version ? `Phiên bản ${kb.data.version}${kb.data.version === kb.data.current ? " (hiện hành)" : ""}` : "Kho nghiệp vụ"}
        subtitle={kb.data?.note ?? undefined}
        actions={
          <>
            <input type="search" placeholder="Tìm mục" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Tìm mục nghiệp vụ" />
            {kb.data && kb.data.version === kb.data.current && studioHolds(project, "docstudio.kb_add") && (
              <button type="button" className="primary sm" onClick={() => setAdding(true)}>
                <Icon name="plus" size={14} /> Thêm quy tắc
              </button>
            )}
          </>
        }
        collapsible={false}
      >
        <Message text={message} onClose={() => setMessage(null)} />
        {adding && (
          <AddRule
            projectId={project.id}
            onClose={() => setAdding(false)}
            onConflict={() => void reload()}
            onAdded={(text) => {
              setAdding(false);
              setMessage(text);
              void reload();
            }}
          />
        )}
        {editing && (
          <EditItem item={editing.item} onClose={() => setEditing(null)} onSave={(body) => saveItem(editing.item, editing.version, body)} />
        )}
        {kb.error || !kb.data ? (
          <Loading error={kb.error} rows={6} />
        ) : kb.data.items.length === 0 ? (
          <EmptyState icon="book" title="Kho nghiệp vụ trống">
            Vào mục Import, đưa tài liệu nghiệp vụ (BRD, đặc tả, biên bản) để AI tách mục; mục chỉ vào kho khi được duyệt.{studioHolds(project, "docstudio.kb_add") ? " Hoặc bấm Thêm quy tắc để nhập tay." : ""}
          </EmptyState>
        ) : (
          <ItemTree
            items={items}
            searching={!!q.trim()}
            busy={busy}
            onEdit={latest && studioHolds(project, "docstudio.kb_edit") ? (item) => setEditing({ item, version: seen }) : undefined}
            onDelete={latest && studioHolds(project, "docstudio.kb_delete") ? (item) => void removeItem(item) : undefined}
          />
        )}
      </Card>
      <Card title="Lịch sử phiên bản" collapsible={false}>
        {versions.error || !versions.data ? (
          <Loading error={versions.error} />
        ) : versions.data.length === 0 ? (
          <p className="muted small">Chưa có phiên bản nào.</p>
        ) : (
          <div className="table-wrap studio-versions">
            <table>
              <thead>
                <tr>
                  <th>Bản</th>
                  <th>Ghi chú</th>
                  <th>Người tạo</th>
                  <th aria-label="Thao tác" />
                </tr>
              </thead>
              <tbody>
                {versions.data.map((v, i) => (
                  <tr key={v.number}>
                    <td>
                      v{v.number} <span className="small muted">({v.item_count} mục)</span>
                    </td>
                    <td className="small">
                      {v.rollback_of ? `Quay về v${v.rollback_of}. ` : ""}
                      {v.note}
                    </td>
                    <td className="small">
                      {v.created_by ?? "—"}
                      <div className="muted">{dateTime(v.created_at)}</div>
                    </td>
                    <td>
                      <div className="row-actions">
                        <button type="button" className="ghost sm" onClick={() => setPicked(i === 0 ? null : v.number)}>
                          Xem
                        </button>
                        {i + 1 < versions.data!.length && (
                          <button type="button" className="ghost sm" onClick={() => setCmp({ a: versions.data![i + 1].number, b: v.number })}>
                            So với bản trước
                          </button>
                        )}
                        {i > 0 && studioHolds(project, "docstudio.rollback") && (
                          <button type="button" className="ghost sm" disabled={busy} onClick={() => rollback(v.number)}>
                            Rollback
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {cmp && (
          <div className="stack" style={{ marginTop: 16 }}>
            <div className="toolbar">
              <strong>
                So sánh v{cmp.a} → v{cmp.b}
              </strong>
              <span className="spacer" />
              <IconButton icon="close" label="Đóng so sánh" onClick={() => setCmp(null)} />
            </div>
            {compared.error || !compared.data ? (
              <Loading error={compared.error} />
            ) : compared.data.changes.length === 0 ? (
              <p className="muted small">Hai phiên bản giống nhau.</p>
            ) : (
              <>
                <p className="small">
                  +{compared.data.added} mục mới · {compared.data.changed} mục đổi · −{compared.data.removed} mục bỏ
                </p>
                {compared.data.changes.map((c) => (
                  <div key={c.key} className="studio-change">
                    <Pill tone={c.change === "added" ? "good" : c.change === "removed" ? "bad" : "info"}>
                      {c.change === "added" ? "Thêm" : c.change === "removed" ? "Bỏ" : "Đổi"}
                    </Pill>{" "}
                    <strong>{(c.after ?? c.before)?.title}</strong> <span className="mono small muted">{c.key}</span>
                    {c.change === "changed" && (
                      <div className="grid two">
                        <div>{c.before && <ItemBody item={c.before} muted later />}</div>
                        <div>{c.after && <ItemBody item={c.after} later />}</div>
                      </div>
                    )}
                  </div>
                ))}
              </>
            )}
          </div>
        )}
      </Card>
    </div>
  );
}

/* ---------------- Import ---------------- */

/* ---------------- Import: the source library (§10) and what was sent from it ---------------- */

const importText = (i: ImportBrief) => i.summary ?? i.sources.map((s) => s.name ?? s.url).join(", ");

function ImportsTab({
  project,
  initialSource,
  onSourceClosed,
}: {
  project: StudioProject;
  initialSource: number | null;
  onSourceClosed: () => void;
}) {
  const list = useApi<ImportBrief[]>(`/docstudio/${project.id}/imports`, { refreshInterval: pollImports });
  // The tree the library above shows (one request for both): the name of where an import came
  // from, and every place with sources still to push.
  const tree = useApi<SourceTree>(`/docstudio/${project.id}/tree`);
  const nodes = tree.data?.nodes ?? [];
  const places: { place: "common" | "node"; node_id: number | null; ready: number }[] = tree.data
    ? [
        { place: "common" as const, node_id: null, ready: tree.data.common.ready },
        // A module's count holds its functions': one push a module takes them all.
        ...nodes.filter((n) => n.parent_id === null).map((n) => ({ place: "node" as const, node_id: n.id, ready: n.counts.ready })),
      ].filter((p) => p.ready > 0)
    : [];
  const waiting = places.reduce((sum, p) => sum + p.ready, 0);
  const [pushing, setPushing] = useState(false);
  async function pushAll() {
    const sure = await ask({
      title: `Đưa ${waiting} nguồn vào kho?`,
      action: `Đưa ${waiting} nguồn`,
      danger: false,
      body: (
        <>
          <p>{places.length} nơi, mỗi nơi một lần import chờ duyệt.</p>
          <p className="small muted">
            Không dùng AI: mỗi nguồn thành một mục nguyên bản, đủ chữ và ảnh; code ở lại. Muốn AI tách mục thì đưa vào kho từng nơi với ô “Dùng AI
            tách mục”.
          </p>
        </>
      ),
    });
    if (!sure) return;
    setPushing(true);
    setMessage(null);
    let sent = 0;
    let failed: string | null = null;
    for (const p of places) {
      try {
        await api.post(`/docstudio/${project.id}/push`, { place: p.place, node_id: p.node_id, ai: false });
        sent += 1;
      } catch (e) {
        // A place with only code has nothing a push without the model can take.
        if (e instanceof ApiError && e.status === 422) continue;
        failed = errorText(e);
        break;
      }
    }
    setPushing(false);
    setMessage(`${sent ? `Đã tạo ${sent} lần import chờ duyệt.` : "Không nơi nào có nguồn đưa vào được khi không dùng AI."}${failed ? ` ${failed}` : ""}`);
    void list.mutate();
    void refreshSources(project.id);
  }
  const [open, setOpen] = useState<number | null>(null);
  const workOf = useStudioWork(project.id, Boolean(list.data?.some((i) => unfinished(i.status))));
  const [ticked, setTicked] = useState<ReadonlySet<number>>(new Set());
  const [message, setMessage] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  // Only what can still be dropped is ticked, whatever happened since.
  const free = (list.data ?? []).filter((i) => i.can_discard);
  const picked = new Map(free.filter((i) => ticked.has(i.id)).map((i) => [i.id, `#${i.id} · ${importText(i)}`]));
  const pick = (id: number) => {
    const next = new Set(picked.keys());
    if (!next.delete(id)) next.add(id);
    setTicked(next);
  };
  const clear = () => {
    setTicked(new Set());
    box.current?.focus({ preventScroll: true }); // the buttons go away with the ticks
  };
  return (
    <>
      <SourceLibrary
        project={project}
        initialSource={initialSource}
        onSourceClosed={onSourceClosed}
        onImport={(id) => {
          setOpen(id);
          list.mutate();
        }}
      />
      <div className="studio-imports" ref={box} tabIndex={-1}>
      <Card
        title="Các lần import"
        collapsible={false}
        subtitle="Mỗi lần đưa vào kho là một lần import chờ duyệt; mỗi lần duyệt tạo phiên bản kho mới của dự án."
        actions={
          picked.size === 0 ? (
            studioHolds(project, "docstudio.use") &&
            waiting > 0 && (
              <button type="button" className="sm" disabled={pushing} onClick={pushAll}>
                <Icon name="upload" size={14} /> {pushing ? "Đang gửi…" : `Đưa tất cả nguồn mới vào kho (${waiting})`}
              </button>
            )
          ) : (
            <DeletePicked
              url={`/docstudio/${project.id}/imports/discard`}
              names={picked}
              verb="Xoá"
              forget={(ids, choice) => forgetChoice(project.id, { imports: ids }, choice)}
              strong={free.some((i) => ticked.has(i.id) && (i.status === "applied" || i.packages.applied > 0))}
              noun="lần import"
              note="Import chưa vào kho: nguồn của nó trở lại Chưa vào kho. Import đã vào kho: rời danh sách, các mục trong kho giữ nguyên trừ khi chọn gỡ."
              option={
                studioHolds(project, "docstudio.kb_delete") && free.some((i) => ticked.has(i.id) && (i.status === "applied" || i.packages.applied > 0))
                  ? { label: "Gỡ luôn các mục những import này đã thêm vào kho", hint: "Chỉ mục import thêm mới; mục nó sửa thì giữ. Tạo một phiên bản kho mới và nguồn trở lại Chưa vào kho.", on: false }
                  : undefined
              }
              onSettled={() => {
                void list.mutate();
                void refreshSources(project.id);
              }}
              onClear={clear}
              onDone={(text) => {
                setMessage(text);
                clear();
              }}
              onFailed={setMessage}
            />
          )
        }
      >
        <Message text={message} onClose={() => setMessage(null)} />
        {list.error || !list.data ? (
          <Loading error={list.error} />
        ) : list.data.length === 0 ? (
          <EmptyState icon="upload" title="Chưa có lần import nào">
            {project.can_use ? "Thêm nguồn vào cây ở trên rồi bấm Đưa vào kho." : "Người có quyền DocStudio sẽ import nghiệp vụ ở đây."}
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table className={picked.size ? "picking" : undefined}>
              <thead>
                <tr>
                  <th>
                    {free.length > 0 ? (
                      <span className="studio-pick">
                        <input
                          type="checkbox"
                          checked={picked.size === free.length}
                          aria-label="Chọn mọi lần import huỷ được"
                          onChange={() => (picked.size === free.length ? setTicked(new Set()) : setTicked(new Set(free.map((i) => i.id))))}
                        />
                        <span>#</span>
                      </span>
                    ) : (
                      "#"
                    )}
                  </th>
                  <th>Trạng thái</th>
                  <th>Phạm vi</th>
                  <th>Nội dung</th>
                  <th>Mục</th>
                  <th>Người gửi</th>
                </tr>
              </thead>
              <tbody>
                {list.data.map((i) => (
                  <tr key={i.id} className="clickable" onClick={() => setOpen(i.id)}>
                    <td onClick={(e) => e.stopPropagation()}>
                      <span className={free.length > 0 ? "studio-pick" : undefined}>
                        {free.length > 0 && (
                          <input
                            type="checkbox"
                            checked={picked.has(i.id)}
                            disabled={!i.can_discard}
                            aria-label={`Chọn import #${i.id}`}
                            title={i.can_discard ? undefined : "Bạn không có quyền xoá import này"}
                            onChange={() => pick(i.id)}
                          />
                        )}
                        <button type="button" className="ghost sm" onClick={() => setOpen(i.id)}>
                          #{i.id}
                        </button>
                      </span>
                    </td>
                    <td>
                      <Pill tone={IMPORT_STATUS[i.status]?.tone}>{IMPORT_STATUS[i.status]?.text ?? i.status}</Pill>
                      {i.applied_version && <span className="small muted"> → v{i.applied_version}</span>}
                      {i.packages.total > 1 && i.packages.applied + i.packages.returned > 0 && i.status !== "applied" && (
                        <div className="small muted">
                          Duyệt {i.packages.applied}/{i.packages.total} gói{i.packages.returned ? ` · trả lại ${i.packages.returned}` : ""}
                        </div>
                      )}
                    </td>
                    <td className="small">{i.place ? placeName(i.place, i.node_id, nodes) : "—"}</td>
                    <td className="small">
                      <AiPill ai={i.ai} /> {importText(i)}
                      {unfinished(i.status) && <WorkLine found={workOf("import", i.id)} compact />}
                      {i.error && <div className="muted">{i.error}</div>}
                    </td>
                    <td className="small">
                      {i.counts.total ? `${i.counts.total} mục · ${i.counts.conflict} mâu thuẫn` : "—"}
                    </td>
                    <td className="small">
                      {i.requested_by ?? "—"}
                      <div className="muted">{dateTime(i.requested_at)}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      </div>
      {open !== null && (
        <ImportDrawer
          key={open}
          id={open}
          project={project}
          onClose={() => setOpen(null)}
          onChanged={() => {
            void mutateGlobal(`/docstudio/${project.id}/kb`); // an approval made a new version
            list.mutate();
            void refreshSources(project.id);
          }}
        />
      )}
    </>
  );
}

/** Whether a model read an import: said on each, so nobody has to guess. */
const AiPill = ({ ai }: { ai: boolean }) => <Pill tone={ai ? "info" : undefined}>{ai ? "Dùng AI" : "Không dùng AI"}</Pill>;

function ImportDrawer({
  id,
  project,
  onClose,
  onChanged,
}: {
  id: number;
  project: StudioProject;
  onClose: () => void;
  onChanged: () => void;
}) {
  const row = useApi<ImportDetail>(`/docstudio/imports/${id}`, { refreshInterval: pollImport });
  // Choices go one at a time; an older answer never overwrites a newer one.
  const seq = useRef(0);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [filter, setFilter] = useState<"all" | Label>("all");
  const data = row.data;
  const active = Boolean(data && unfinished(data.status));
  const workOf = useStudioWork(project.id, active);

  /** Whether it was done. */
  async function act(path: string, body?: unknown, done?: string): Promise<boolean> {
    setBusy(true);
    try {
      const url = `/docstudio/imports/${id}/${path}`;
      const out = await api.post<ImportDetail>(path === "discard" ? confirmed(url) : url, body);
      await row.mutate(out, { revalidate: false });
      onChanged();
      if (path === "approve") void refreshProjects();
      if (path === "discard") {
        void mutateGlobal(`/docstudio/${project.id}/kb`);
        void refreshSources(project.id);
        void refreshProjects();
      }
      if (done) setMessage(done);
      return true;
    } catch (e) {
      setMessage(errorText(e));
      // Refused because something moved on: the items are shown again as they are now.
      if (e instanceof ApiError && e.status === 409) void row.mutate();
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function choose(items: { id: number; decision?: string | null; label?: Label; resolution?: Resolution | null; body?: string }[]) {
    const mine = ++seq.current;
    setBusy(true);
    try {
      const out = await api.patch<ImportDetail>(`/docstudio/imports/${id}/items`, { items });
      if (mine === seq.current) await row.mutate(out, { revalidate: false });
    } catch (e) {
      setMessage(errorText(e));
    } finally {
      if (mine === seq.current) setBusy(false);
    }
  }

  const shown = (data?.items ?? []).filter((i) => filter === "all" || i.label === filter);
  // docs/specs/35 §12.5: one package a module (the first part of an item's key), settled apart.
  const [picks, setPicks] = useState<ReadonlySet<string>>(new Set());
  const packages = useMemo(() => {
    const out = new Map<string, { key: string; title: string; total: number; approve: number; conflict: number; stages: Set<string> }>();
    for (const i of data?.items ?? []) {
      const key = i.key.split("/")[0];
      const p = out.get(key) ?? { key, title: key, total: 0, approve: 0, conflict: 0, stages: new Set<string>() };
      if (i.key === key) p.title = i.title;
      p.total += 1;
      p.approve += i.decision === "approve" ? 1 : 0;
      p.conflict += i.label === "conflict" && !i.resolution ? 1 : 0;
      p.stages.add(i.stage ?? "");
      out.set(key, p);
    }
    return [...out.values()].map((p) => ({ ...p, stage: p.stages.has("") ? "" : p.stages.has("returned") ? "returned" : "applied" }));
  }, [data?.items]);
  const open = packages.filter((p) => p.stage === "");
  const chosen = open.filter((p) => picks.has(p.key)).map((p) => p.key);
  const settle = (path: "approve" | "return") =>
    act(path, { note: note.trim() || null, modules: chosen }, path === "approve" ? `Đã duyệt ${chosen.length} gói vào kho.` : `Đã trả lại ${chosen.length} gói.`).then(() => setPicks(new Set()));
  return (
    <Drawer
      title={`Import #${id}`}
      onClose={onClose}
      width="wide"
      actions={
        data && (
          <>
            {data.status === "ready" && data.can_edit && (
              <button type="button" className="primary sm" disabled={busy || !data.counts.approve} onClick={() => act("submit", undefined, "Đã gửi duyệt.")}>
                Gửi duyệt ({data.counts.approve})
              </button>
            )}
            {data.can_decide && (
              <button type="button" className="primary sm" disabled={busy} onClick={() => act("approve", { note: note.trim() || null }, "Đã duyệt vào kho.")}>
                {open.length < packages.length ? `Duyệt ${open.length} gói còn lại` : "Duyệt vào kho"}
              </button>
            )}
            {data.can_decide && (
              <button type="button" className="sm" disabled={busy} onClick={() => act("return", { note: note.trim() || null }, "Đã trả lại người import.")}>
                Trả lại
              </button>
            )}
            {project.can_use && (data.status === "failed" || (!data.running && ["queued", "fetching", "writing"].includes(data.status))) && (
              <button type="button" className="sm" disabled={busy} onClick={async () => {
                  const why = "AI sẽ đọc và tách lại nội dung, tốn ngân sách LLM. Muốn giữ nguyên bản gốc: huỷ import này, rồi đưa nguồn vào kho mà không tick “Dùng AI tách mục”.";
                  if (data.ai && !(await ask({ title: "Chạy lại import bằng AI?", action: "Chạy lại", danger: false, body: <p>{why}</p> }))) return;
                  void act("retry");
                }}>
                Chạy lại
              </button>
            )}
            {data.can_discard && (
              <button
                type="button"
                className="ghost sm"
                disabled={busy}
                onClick={async () => {
                  // docs/specs/35 §12.9: one in the knowledge leaves the list; its items only when asked.
                  const inKb = data.status === "applied" || data.packages.applied > 0;
                  if (!inKb) {
                    const sure = await ask({ title: `Huỷ import #${data.id}?`, action: "Huỷ import", body: <p>Các nguồn của nó trở lại “Chưa vào kho”.</p> });
                    if (sure) void act("discard", undefined, "Đã huỷ import.");
                    return;
                  }
                  let choice;
                  try {
                    if (studioHolds(project, "docstudio.kb_delete"))
                      choice = await forgetChoice(project.id, { imports: [data.id] }, {
                        label: "Gỡ luôn các mục import này đã thêm vào kho",
                        hint: "Tạo một phiên bản kho mới; nguồn trở lại Chưa vào kho. Không tick thì kho giữ nguyên.",
                      });
                  } catch (e) {
                    return setMessage(errorText(e));
                  }
                  const sure = await ask({ title: `Xoá import #${data.id} khỏi danh sách?`, action: "Xoá import", strong: true, choice });
                  if (!sure) return;
                  const items = sure.choice;
                  void act("discard", { items }, items ? "Đã xoá import và gỡ các mục nó thêm vào kho." : "Đã xoá import khỏi danh sách.").then((ok) => ok && onClose());
                }}
              >
                {data.status === "applied" || data.packages.applied > 0 ? "Xoá import" : "Huỷ import"}
              </button>
            )}
          </>
        )
      }
    >
      {row.error || !data ? (
        <Loading error={row.error} rows={6} />
      ) : (
        <div className="stack">
          <Message text={message} onClose={() => setMessage(null)} />
          <div className="toolbar">
            <Pill tone={IMPORT_STATUS[data.status]?.tone}>{IMPORT_STATUS[data.status]?.text ?? data.status}</Pill>
            <AiPill ai={data.ai} />
            <span className="small muted">
              Dựa trên kho v{data.base_version ?? 0}
              {data.current_version !== data.base_version ? ` · kho hiện là v${data.current_version ?? 0} (nhãn được tính lại khi duyệt)` : ""}
            </span>
          </div>
          {active && <WorkLine found={workOf("import", id)} />}
          {data.error && <Alert tone="error">{data.error}</Alert>}
          {data.decision_note && (
            <Alert tone="info">
              {data.decided_by}: {data.decision_note}
            </Alert>
          )}
          {data.warnings.length > 0 && (
            <Alert tone="warning">
              {data.warnings.map((w) => (
                <div key={w}>{w}</div>
              ))}
            </Alert>
          )}
          {data.summary && <p>{data.summary}</p>}
          {data.can_decide && (
            <label className="adm-field">
              <span className="small muted">Ghi chú khi duyệt / trả lại</span>
              <input value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
            </label>
          )}
          {packages.length > 1 && (
            <section aria-label="Gói theo module">
              <h3>Gói theo module ({packages.length})</h3>
              <p className="small muted">Duyệt từng gói hoặc nhiều gói cùng lúc; gói chưa ổn trả lại mà không chặn các gói khác. Mỗi lần duyệt tạo một phiên bản kho.</p>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      {data.can_decide && <th aria-label="Chọn" />}
                      <th>Module</th>
                      <th>Mục</th>
                      <th>Trạng thái</th>
                    </tr>
                  </thead>
                  <tbody>
                    {packages.map((p) => (
                      <tr key={p.key}>
                        {data.can_decide && (
                          <td>
                            {p.stage === "" && (
                              <input
                                type="checkbox"
                                aria-label={`Chọn gói ${p.title}`}
                                checked={picks.has(p.key)}
                                disabled={busy}
                                onChange={() => {
                                  const next = new Set(picks);
                                  if (!next.delete(p.key)) next.add(p.key);
                                  setPicks(next);
                                }}
                              />
                            )}
                          </td>
                        )}
                        <td>{p.title}</td>
                        <td className="small">
                          {p.approve}/{p.total} mục được chọn{p.conflict ? ` · ${p.conflict} mâu thuẫn chưa xử lý` : ""}
                        </td>
                        <td>
                          <Pill tone={p.stage === "applied" ? "good" : p.stage === "returned" ? "bad" : "info"}>
                            {p.stage === "applied" ? "Đã vào kho" : p.stage === "returned" ? "Đã trả lại" : data.status === "review" ? "Chờ duyệt" : "Chưa gửi duyệt"}
                          </Pill>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {data.can_decide && (
                <div className="row-actions">
                  <button type="button" className="sm" disabled={busy || !chosen.length} onClick={() => void settle("approve")}>
                    Duyệt gói đã chọn ({chosen.length})
                  </button>
                  <button type="button" className="sm" disabled={busy || !chosen.length} onClick={() => void settle("return")}>
                    Trả lại gói đã chọn
                  </button>
                </div>
              )}
            </section>
          )}
          {data.items.length > 0 && (
            <>
              <div className="toolbar studio-options">
                <Segmented
                  label="Lọc theo nhãn"
                  value={filter}
                  onChange={setFilter}
                  options={[
                    { value: "all", label: `Tất cả (${data.counts.total})` },
                    ...(["new", "changed", "duplicate", "conflict"] as Label[]).map((l) => ({
                      value: l,
                      label: `${LABEL[l].text} (${data.counts[l] ?? 0})`,
                    })),
                  ]}
                />
                <span className="spacer" />
                {data.can_edit && (
                  <>
                    <button type="button" className="ghost sm" disabled={busy} onClick={() => choose(shown.filter((i) => i.stage !== "applied").map((i) => ({ id: i.id, decision: "approve" })))}>
                      Chọn hết
                    </button>
                    <button type="button" className="ghost sm" disabled={busy} onClick={() => choose(shown.filter((i) => i.stage !== "applied").map((i) => ({ id: i.id, decision: "skip" })))}>
                      Bỏ qua hết
                    </button>
                  </>
                )}
              </div>
              {shown.map((item) => (
                <ProposalRow key={item.id} item={item} byAi={data.ai} later={data.items.length > 3} editable={data.can_edit && item.stage !== "applied"} busy={busy} onChoose={(c) => choose([{ id: item.id, ...c }])} />
              ))}
            </>
          )}
        </div>
      )}
    </Drawer>
  );
}

function ProposalRow({
  item,
  byAi,
  later,
  editable,
  busy,
  onChoose,
}: {
  item: Proposal;
  byAi: boolean;
  /** Among many: a long original is opened when asked for. */
  later: boolean;
  editable: boolean;
  busy: boolean;
  onChoose: (c: { decision?: string | null; label?: Label; resolution?: Resolution | null; body?: string }) => void;
}) {
  const [body, setBody] = useState(item.edited_body ?? item.body);
  return (
    <div className={`studio-proposal${item.decision === "approve" ? " picked" : ""}`}>
      <div className="toolbar">
        {editable ? (
          <label className="small">
            <input
              type="checkbox"
              checked={item.decision === "approve"}
              disabled={busy}
              onChange={(e) => onChoose({ decision: e.target.checked ? "approve" : "skip" })}
            />{" "}
            Đưa vào kho
          </label>
        ) : (
          <Pill tone={item.decision === "approve" ? "good" : undefined}>{item.decision === "approve" ? "Đưa vào kho" : "Bỏ qua"}</Pill>
        )}
        <Pill tone={LABEL[item.label].tone}>{LABEL[item.label].text}</Pill>
        <Pill>{KIND_LABEL[item.kind]}</Pill>
        {item.stage === "applied" && <Pill tone="good">Gói đã vào kho</Pill>}
        {item.stage === "returned" && <Pill tone="bad">Gói bị trả lại</Pill>}
        <strong>
          {item.code ? `${item.code} · ` : ""}
          {item.title}
        </strong>
        <span className="mono small muted">{item.key}</span>
        <span className="spacer" />
        {editable && (
          <select aria-label="Đổi nhãn" value={item.label} disabled={busy} onChange={(e) => onChoose({ label: e.target.value as Label })}>
            {(Object.keys(LABEL) as Label[]).map((l) => (
              <option key={l} value={l}>
                {LABEL[l].text}
              </option>
            ))}
          </select>
        )}
      </div>
      {item.reason && <div className="small muted">{byAi ? `AI: ${item.reason}` : item.reason}</div>}
      <div className={item.existing ? "grid two" : undefined}>
        {item.existing && (
          <div>
            <div className="small muted">Mục trong kho</div>
            <ItemBody item={item.existing} muted later />
          </div>
        )}
        <div>
          {item.existing && <div className="small muted">Bản mới</div>}
          <ItemBody item={item} later={later} />
          {item.source.name && (
            <div className="small muted">
              Nguồn: {item.source.name}
              {item.source.where ? ` · ${item.source.where}` : ""}
            </div>
          )}
        </div>
      </div>
      {item.label === "conflict" && (
        <div className="stack studio-options">
          {editable ? (
            <Segmented
              label="Xử lý mâu thuẫn"
              value={item.resolution ?? ("" as Resolution)}
              onChange={(r) => onChoose({ resolution: r, ...(r === "edited" ? { body } : {}) })}
              // The words of a source longer than an item are not retyped here: what is past them would go.
              options={(Object.keys(RESOLUTION) as Resolution[]).filter((r) => r !== "edited" || !item.original || item.original.whole).map((r) => ({ value: r, label: RESOLUTION[r] }))}
            />
          ) : (
            <span className="small">Xử lý: {item.resolution ? RESOLUTION[item.resolution] : "chưa chọn"}</span>
          )}
          {item.resolution === "edited" && editable && (
            <>
              <textarea rows={4} value={body} onChange={(e) => setBody(e.target.value)} aria-label="Nội dung sửa tay" />
              <div>
                <button type="button" className="sm" onClick={() => onChoose({ resolution: "edited", body })}>
                  Lưu nội dung
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/* ---------------- Tài liệu ---------------- */

const DOC_FILTERS: { value: string; label: string }[] = [
  { value: "all", label: "Tất cả" },
  { value: "draft", label: "Nháp" },
  { value: "review", label: "Chờ duyệt" },
  { value: "approved", label: "Đã duyệt" },
];
/** "Nháp" also holds what the approver sent back: it is the drafter's to change again. */
const inFilter = (status: string, filter: string) => filter === "all" || status === filter || (filter === "draft" && status === "returned");

function DocsTab({
  project,
  initialDoc,
  preset,
  onTaken,
}: {
  project: StudioProject;
  initialDoc: number | null;
  preset: GeneratePreset | null;
  /** The document to open, or the preset, has been used. */
  onTaken: (what: "doc" | "preset") => void;
}) {
  const [filter, setFilter] = useState("all");
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => onTaken("doc"), []);
  const [note, setNote] = useState<string | null>(null);
  const docs = useApi<DocBrief[]>(`/docstudio/${project.id}/docs`, { refreshInterval: pollDocs });
  const workOf = useStudioWork(project.id, Boolean(docs.data?.some((d) => unfinished(d.status))));
  const [open, setOpen] = useState<number | null>(initialDoc);
  const shownDocs = (docs.data ?? []).filter((d) => inFilter(d.status, filter));
  return (
    <>
      {(studioHolds(project, "docstudio.generate") || studioHolds(project, "docstudio.generate_tests")) && (
        <GenerateDocs
          project={project}
          docs={docs.data ?? []}
          preset={preset}
          onPresetTaken={() => onTaken("preset")}
          onMade={(ids) => {
            docs.mutate();
            // One document opens at once; several are found in the list below.
            if (ids.length === 1) setOpen(ids[0]);
            else setNote(`Đã tạo ${ids.length} tài liệu; mở từng tài liệu ở bảng bên dưới.`);
          }}
        />
      )}
      <Message text={note} onClose={() => setNote(null)} />
      <Card
        title="Tài liệu đã sinh"
        collapsible={false}
        actions={
          <div className="filter-chips">
            {DOC_FILTERS.map((f) => (
              <button key={f.value} type="button" className={`fchip${filter === f.value ? " active" : ""}`} aria-pressed={filter === f.value} onClick={() => setFilter(f.value)}>
                {f.label} <span className="n">{(docs.data ?? []).filter((d) => inFilter(d.status, f.value)).length}</span>
              </button>
            ))}
          </div>
        }
      >
        {docs.error || !docs.data ? (
          <Loading error={docs.error} />
        ) : docs.data.length === 0 ? (
          <EmptyState icon="file" title="Chưa có tài liệu nào">
            {project.can_use ? "Chọn định dạng và chức năng ở trên để sinh." : "Tài liệu sinh từ kho sẽ hiện ở đây."}
          </EmptyState>
        ) : shownDocs.length === 0 ? (
          <p className="muted small">Không có tài liệu.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Tài liệu</th>
                  <th>Trạng thái</th>
                  <th>Kho</th>
                  <th>Người tạo</th>
                  <th aria-label="Mở" />
                </tr>
              </thead>
              <tbody>
                {shownDocs.map((d) => (
                  <tr key={d.id} className="clickable" onClick={() => setOpen(d.id)}>
                    <td>
                      <Pill>{DOC_KIND[d.kind]}</Pill>{" "}
                      <button type="button" className="ghost sm" onClick={() => setOpen(d.id)}>
                        {d.title}
                      </button>
                      <div className="small muted">
                        {d.by_ai ? "" : "Khung không dùng AI · "}
                        {d.cases !== null ? `${d.cases} ca` : ""}
                        {d.files !== null ? `${d.files} file` : ""}
                        {d.mr_url ? " · đã có MR" : ""}
                        {d.suite_id ? " · đã vào Testcase" : ""}
                      </div>
                    </td>
                    <td>
                      <Pill tone={DOC_STATUS[d.status]?.tone}>{DOC_STATUS[d.status]?.text ?? d.status}</Pill>
                      {d.stale && (
                        <Pill tone="warn" icon="alert" title={`Mục đã đổi: ${d.stale_keys.join(", ")}`}>
                          Cần sinh lại
                        </Pill>
                      )}
                      {d.error && <div className="small muted">{d.error}</div>}
                      {unfinished(d.status) && <WorkLine found={workOf("doc", d.id)} compact />}
                    </td>
                    <td className="small">{d.base_version ? `v${d.base_version}` : "—"}</td>
                    <td className="small">
                      {d.requested_by ?? "—"}
                      <div className="muted">{dateTime(d.requested_at)}</div>
                    </td>
                    <td>
                      <button type="button" className="ghost sm" onClick={() => setOpen(d.id)}>
                        Mở
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {open !== null && (
        <DocDrawer key={open} id={open} projectId={project.id} onClose={() => setOpen(null)} onChanged={() => docs.mutate()} onOpen={setOpen} />
      )}
    </>
  );
}

function CasesTable({ cases, onDrop, busy }: { cases: StudioCase[]; onDrop?: (id: number) => void; busy?: boolean }) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Mã</th>
            <th>Test case</th>
            <th>Bước → kết quả</th>
            <th>Rx / AC</th>
            {onDrop && <th aria-label="Thao tác" />}
          </tr>
        </thead>
        <tbody>
          {cases.map((c) => (
            <tr key={c.id}>
              <td className="mono small">TC-{c.id}</td>
              <td>
                <strong>{c.title}</strong>
                <div className="small muted">
                  {CATEGORY[c.category] ?? c.category} · {PRIORITY[c.priority] ?? c.priority}
                </div>
                {c.preconditions && <div className="small">Tiền điều kiện: {c.preconditions}</div>}
              </td>
              <td className="small">
                <ol>
                  {c.steps.map((s, i) => (
                    <li key={i}>
                      {s.action}
                      {s.expected && <span className="muted"> → {s.expected}</span>}
                    </li>
                  ))}
                </ol>
              </td>
              <td className="mono small">{c.refs.join(", ")}</td>
              {onDrop && (
                <td>
                  <IconButton icon="remove" label={`Bỏ TC-${c.id}`} tone="danger" disabled={busy} onClick={() => onDrop(c.id)} />
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CommentRow({
  comment: c,
  busy,
  onSave,
  onDelete,
}: {
  comment: DocComment;
  busy: boolean;
  onSave: (body: string) => Promise<unknown>;
  onDelete: () => Promise<unknown>;
}) {
  const [text, setText] = useState<string | null>(null);
  return (
    <div className="small">
      <strong>{c.user ?? "—"}</strong>{" "}
      <span className="muted">
        {dateTime(c.created_at)}
        {c.edited_at ? " · đã sửa" : ""}
      </span>
      {text === null ? (
        <div style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{c.body}</div>
      ) : (
        <textarea rows={3} value={text} maxLength={4000} disabled={busy} onChange={(e) => setText(e.target.value)} aria-label="Sửa góp ý" />
      )}
      {text !== null ? (
        <div className="row-actions">
          <button
            type="button"
            className="sm"
            disabled={busy || !text.trim() || text.trim() === c.body}
            onClick={async () => {
              if (await onSave(text.trim())) setText(null);
            }}
          >
            Lưu
          </button>
          <button type="button" className="ghost sm" disabled={busy} onClick={() => setText(null)}>
            Đóng
          </button>
        </div>
      ) : (
        (c.can_edit || c.can_delete) && (
          <div className="row-actions">
            {c.can_edit && (
              <button type="button" className="ghost sm" disabled={busy} onClick={() => setText(c.body)}>
                Sửa
              </button>
            )}
            {c.can_delete && (
              <button
                type="button"
                className="ghost sm"
                disabled={busy}
                onClick={async () => {
                  const quote = c.body.length > 160 ? `${c.body.slice(0, 160)}…` : c.body;
                  if (await ask({ title: "Xoá góp ý này?", action: "Xoá góp ý", body: <p>“{quote}” Không khôi phục được.</p> })) void onDelete();
                }}
              >
                Xoá
              </button>
            )}
          </div>
        )
      )}
    </div>
  );
}

function DocDrawer({
  id,
  projectId,
  onClose,
  onChanged,
  onOpen,
}: {
  id: number;
  projectId: number;
  onClose: () => void;
  onChanged: () => void;
  onOpen: (id: number) => void;
}) {
  const doc = useApi<DocDetail>(`/docstudio/docs/${id}`, { refreshInterval: pollDoc });
  const active = Boolean(doc.data && unfinished(doc.data.status));
  const workOf = useStudioWork(projectId, active);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [comment, setComment] = useState("");
  const [showFile, setShowFile] = useState<string | null>(null);
  const d = doc.data;

  async function run<T>(call: () => Promise<T>, done?: string): Promise<T | null> {
    setBusy(true);
    setMessage(null);
    try {
      const out = await call();
      onChanged();
      if (done) setMessage(done);
      return out;
    } catch (e) {
      setMessage(errorText(e));
      return null;
    } finally {
      setBusy(false);
    }
  }

  const save = (patch: Record<string, unknown>, done = "Đã lưu; tài liệu là bản nháp, cần duyệt lại.") =>
    run(async () => {
      const out = await api.patch<DocDetail>(`/docstudio/docs/${id}`, patch);
      await doc.mutate(out, { revalidate: false });
      return out;
    }, done);

  const post = (path: string, body?: unknown, done?: string) =>
    run(async () => {
      const out = await api.post<DocDetail>(`/docstudio/docs/${id}/${path}`, body);
      await doc.mutate(out, { revalidate: false });
      return out;
    }, done);

  /** docs/specs/35 §12.7: the approved set over the cases it made; hand-changed ones on request. */
  async function sync(overwrite: boolean): Promise<void> {
    const out = await run(async () => {
      const got = await api.post<{ doc: DocDetail; updated: number; added: number; same: number; conflicts: string[]; missing: string[] }>(`/docstudio/docs/${id}/testcases/sync`, { overwrite });
      await doc.mutate(got.doc, { revalidate: false });
      return got;
    });
    if (!out) return;
    const said = [`Đã đồng bộ: cập nhật ${out.updated}, thêm ${out.added}, không đổi ${out.same}.`];
    if (out.missing.length) said.push(`${out.missing.length} ca không còn trong bộ vẫn được giữ trong Testcase.`);
    if (out.conflicts.length) said.push(`${out.conflicts.length} ca đã bị sửa tay trong Testcase nên được giữ nguyên: ${out.conflicts.slice(0, 5).join("; ")}${out.conflicts.length > 5 ? "…" : ""}`);
    setMessage(said.join(" "));
    if (!out.conflicts.length) return;
    const over = await ask({
      title: `Ghi đè ${out.conflicts.length} ca đã sửa tay?`,
      action: `Ghi đè ${out.conflicts.length} ca`,
      body: <p>Các ca này đã bị sửa tay trong Testcase nên đang được giữ nguyên. Ghi đè bằng nội dung của bộ đã duyệt? Bản cũ vẫn còn trong lịch sử của từng ca.</p>,
    });
    if (over) await sync(true);
  }

  /** A comment changed, or deleted when `body` is null. */
  const change = (commentId: number, body: string | null) =>
    run(async () => {
      const path = `/docstudio/docs/${id}/comments/${commentId}`;
      const out = body === null ? await api.delete<DocDetail>(confirmed(path)) : await api.patch<DocDetail>(path, { body });
      await doc.mutate(out, { revalidate: false });
      return out;
    });

  const exportsFor: Record<DocKind, string[]> = { brd: ["docx", "md"], srs: ["docx", "md"], testcases: ["xlsx", "csv"], automation: [], acceptance: ["docx", "md"] };
  if (editing && d)
    return (
      <StudioDocEditor
        doc={d}
        onSaved={(out) => {
          void doc.mutate(out, { revalidate: false });
          onChanged();
        }}
        onDone={() => setEditing(false)}
      />
    );
  return (
    <Drawer
      title={d ? `${DOC_KIND[d.kind]}: ${d.title}` : `Tài liệu #${id}`}
      onClose={onClose}
      width="wide"
      actions={
        d && (
          <>
            {d.can_edit && d.body !== null && (
              <button type="button" className="sm" disabled={busy} onClick={() => setEditing(true)}>
                <Icon name="edit" size={14} /> Chỉnh sửa
              </button>
            )}
            {d.can_submit && (
              <button
                type="button"
                className={d.can_approve ? "sm" : "primary sm"}
                disabled={busy}
                onClick={() => post("submit", {}, "Đã gửi người duyệt; rút lại nếu cần sửa tiếp.")}
              >
                Gửi duyệt
              </button>
            )}
            {d.can_withdraw && (
              <button type="button" className="sm" disabled={busy} onClick={() => post("withdraw", {}, "Đã rút lại; tài liệu là bản nháp.")}>
                Rút lại để sửa
              </button>
            )}
            {d.can_return && (
              <button
                type="button"
                className="sm"
                disabled={busy}
                onClick={async () => {
                  const why = await ask({
                    title: "Trả lại tài liệu?",
                    action: "Trả lại",
                    danger: false,
                    input: { label: "Lý do trả lại (ít nhất 3 ký tự)", min: 3, max: 1000, multiline: true },
                  });
                  if (why) void post("return", { note: why.text }, "Đã trả lại cho người soạn.");
                }}
              >
                Trả lại
              </button>
            )}
            {d.can_clone && (
              <button
                type="button"
                className="ghost sm"
                disabled={busy}
                title="Bản đã duyệt giữ nguyên; bản mới là một nháp để sửa"
                onClick={async () => {
                  const out = await run(() => api.post<DocDetail>(`/docstudio/docs/${id}/clone`, {}));
                  if (out) onOpen(out.id);
                }}
              >
                Tạo bản nháp mới
              </button>
            )}
            {d.can_approve && (
              <button
                type="button"
                className="primary sm"
                disabled={busy}
                onClick={() => post("approve", { content_hash: d.content_hash }, "Đã duyệt tài liệu.")}
              >
                Duyệt
              </button>
            )}
            {exportsFor[d.kind].map((f) =>
              DOC_WRITTEN.includes(d.status) ? (
                <a key={f} className="button sm" href={`/api/v1/docstudio/docs/${id}/export?format=${f}`}>
                  <Icon name="download" size={14} /> {f.toUpperCase()}
                </a>
              ) : null,
            )}
            {d.kind === "testcases" &&
              DOC_WRITTEN.includes(d.status) &&
              (["text", "steps"] as const).map((t) => (
                <a
                  key={t}
                  className="button sm"
                  title={t === "text" ? "Mỗi ca một dòng: bước gộp trong cột Steps, kết quả trong cột Expected Result" : "Mỗi bước một dòng ở Steps (Step) / Steps (Expected Result)"}
                  href={`/api/v1/docstudio/docs/${id}/export?format=xlsx&template=${t}`}
                >
                  <Icon name="download" size={14} /> Mẫu {t === "text" ? "Text" : "Steps"}
                  {d.case_form === t ? " ✓" : ""}
                </a>
              ))}
            {d.can_sync && (
              <button type="button" className="sm" disabled={busy} title="Đưa bộ đã duyệt hiện tại đè lên các ca nó đã tạo trong Testcase; ca bị sửa tay được giữ nguyên" onClick={() => void sync(false)}>
                Đồng bộ lại sang Testcase
              </button>
            )}
            {d.can_push && (
              <button type="button" className="sm" disabled={busy} onClick={() => post("testcases", {}, "Đã đưa vào Testcase (bộ mới).")}>
                Đưa vào Testcase
              </button>
            )}
            {d.can_mr && (
              <button type="button" className="sm" disabled={busy} onClick={() => post("merge-request", undefined, "Đã tạo MR.")}>
                Tạo MR
              </button>
            )}
            {d.can_regenerate && (
              <button
                type="button"
                className="ghost sm"
                disabled={busy}
                onClick={async () => {
                  // docs/specs/35 §12: an AI document is written again by the model, which costs.
                  const why = <p>Tốn ngân sách LLM. Bản hiện tại giữ nguyên, kể cả phần đã sửa tay; bản mới là một nháp khác.</p>;
                  if (d.by_ai && !(await ask({ title: "Sinh lại bằng AI từ kho hiện hành?", action: "Sinh lại", danger: false, body: why }))) return;
                  const out = await run(() => api.post<DocDetail>(`/docstudio/docs/${id}/regenerate`), d.by_ai ? "Đang sinh lại từ kho hiện hành." : "Đã tạo lại khung từ kho hiện hành.");
                  if (out) onOpen(out.id);
                }}
              >
                Sinh lại
              </button>
            )}
            {d.can_discard && (
              <button
                type="button"
                className="ghost sm"
                disabled={busy}
                onClick={async () => {
                  const sure = await ask({
                    title: `Xoá ${DOC_KIND[d.kind]} #${d.id}?`,
                    action: "Xoá tài liệu",
                    strong: d.status === "approved",
                    body: (
                      <p>
                        “{d.title}”{d.result?.cases ? ` với ${d.result.cases.length} test case` : ""} sẽ không còn trong danh sách.
                        {d.suite_id ? " Các ca đã đưa sang Testcase vẫn giữ nguyên." : ""}
                      </p>
                    ),
                  });
                  if (!sure) return;
                  const done = await run(async () => {
                    await api.delete(confirmed(`/docstudio/docs/${id}`));
                    return true;
                  });
                  if (done) onClose();
                }}
              >
                Xoá
              </button>
            )}
          </>
        )
      }
    >
      {doc.error || !d ? (
        <Loading error={doc.error} rows={8} />
      ) : (
        <div className="stack">
          <Message text={message} onClose={() => setMessage(null)} />
          {d.status === "returned" && d.return_note && (
            <Alert tone="error">
              {d.returned_by ?? "Người duyệt"} trả lại: {d.return_note}
            </Alert>
          )}
          {d.status === "review" && (
            <p className="small muted">
              Đang chờ duyệt{d.submitted_by ? ` · ${d.submitted_by} gửi${d.submitted_at ? ` lúc ${dateTime(d.submitted_at)}` : ""}` : ""}. Muốn sửa thì rút lại trước.
            </p>
          )}
          <div className="toolbar">
            <Pill tone={DOC_STATUS[d.status]?.tone}>{DOC_STATUS[d.status]?.text ?? d.status}</Pill>
            {d.stale && (
              <Pill tone="warn" icon="alert">
                Cần sinh lại
              </Pill>
            )}
            <span className="small muted">
              Kho v{d.base_version ?? "—"}
              {d.approved_by ? ` · duyệt bởi ${d.approved_by} ${d.approved_at ? dateTime(d.approved_at) : ""}` : ""}
            </span>
          </div>
          {active && <WorkLine found={workOf("doc", id)} />}
          {d.error && <Alert tone="error">{d.error}</Alert>}
          {d.stale && (
            <Alert tone="warning">
              Mục nghiệp vụ tài liệu dựa vào đã đổi hoặc bị bỏ khỏi kho: <span className="mono">{d.stale_keys.join(", ")}</span>. Bấm Sinh lại để
              viết theo kho hiện hành.
            </Alert>
          )}
          {d.warnings.length > 0 && (
            <Alert tone="warning">
              {d.warnings.map((w) => (
                <div key={w}>{w}</div>
              ))}
            </Alert>
          )}
          {d.mr_url && (
            <Alert tone="success">
              MR:{" "}
              {/^https?:\/\//.test(d.mr_url) ? (
                <a href={d.mr_url} target="_blank" rel="noreferrer">
                  {d.mr_url}
                </a>
              ) : (
                <span className="mono">{d.mr_url}</span>
              )}{" "}
              (nhánh <span className="mono">{d.mr_branch}</span>)
            </Alert>
          )}
          {d.suite_id && (
            <Alert tone="success">
              Đã đưa {d.case_ids.length} ca vào Testcase: <a href={`/testcases?suite=${d.suite_id}`}>mở bộ testcase</a>.
            </Alert>
          )}

          {d.body !== null && <DocMarkdown text={d.body} />}

          {d.kind === "testcases" && d.result?.cases && (
            <CasesTable
              cases={d.result.cases}
              busy={busy}
              onDrop={
                d.can_edit && d.result.cases.length > 1
                  ? async (caseId) => {
                      const title = d.result?.cases?.find((c) => c.id === caseId)?.title;
                      const note = d.status === "approved" ? " Bộ test case sẽ về nháp và cần duyệt lại." : "";
                      if (!(await ask({ title: `Bỏ TC-${caseId}?`, action: "Bỏ ca", strong: d.status === "approved", body: <p>“{title}” sẽ bị bỏ khỏi bộ này.{note}</p> }))) return;
                      // From the latest copy: a drop just before is not undone.
                      const latest = doc.data?.result?.cases ?? [];
                      void save({ cases: latest.filter((c) => c.id !== caseId) });
                    }
                  : undefined
              }
            />
          )}

          {d.kind === "automation" && (
            <>
              {d.target && (
                <p className="small">
                  Repo <span className="mono">{d.target.repo}</span> · {d.target.framework_label} · thư mục{" "}
                  <span className="mono">{d.target.folder}</span> · MR về nhánh <span className="mono">{d.target.target_branch}</span>
                </p>
              )}
              {(d.result?.files ?? []).map((f) => (
                <details key={f.path} open={showFile === f.path} onToggle={(e) => (e.currentTarget.open ? setShowFile(f.path) : null)}>
                  <summary className="mono small">
                    {f.path} <span className="muted">({f.size.toLocaleString("vi-VN")} B)</span>
                  </summary>
                  <pre className="excerpt">
                    <code>{f.content}</code>
                  </pre>
                </details>
              ))}
            </>
          )}

          <Card title={`Góp ý (${d.comments.length})`} id="studio-doc-comments">
            <div className="stack">
              {d.comments.length === 0 && <p className="small muted">Chưa có góp ý.</p>}
              {d.comments.map((c) => (
                <CommentRow key={c.id} comment={c} busy={busy} onSave={(body) => change(c.id, body)} onDelete={() => change(c.id, null)} />
              ))}
              {d.can_comment && (
                <div className="toolbar">
                  <input value={comment} maxLength={4000} onChange={(e) => setComment(e.target.value)} placeholder="Góp ý cho tài liệu" aria-label="Góp ý" />
                  <button
                    type="button"
                    className="sm"
                    disabled={busy || !comment.trim()}
                    onClick={async () => {
                      if (await post("comments", { body: comment.trim() })) setComment("");
                    }}
                  >
                    Gửi
                  </button>
                </div>
              )}
            </div>
          </Card>
        </div>
      )}
    </Drawer>
  );
}

/* ---------------- Truy vết ---------------- */

function Cells({ cells }: { cells: TraceCell[] }) {
  if (!cells.length) return <span className="muted">—</span>;
  return (
    <>
      {cells.map((c) => (
        <div key={c.id} className="small">
          <Pill tone={c.stale ? "warn" : c.status === "approved" ? "good" : undefined} icon={c.stale ? "alert" : undefined} title={c.stale ? "Cần sinh lại" : DOC_STATUS[c.status]?.text}>
            #{c.id}
            {c.cases ? ` · ${c.cases} ca` : ""}
          </Pill>
        </div>
      ))}
    </>
  );
}

function TraceTab({ project }: { project: StudioProject }) {
  const trace = useApi<Trace>(`/docstudio/${project.id}/trace`);
  const [onlyGaps, setOnlyGaps] = useState(false);
  const rows = useMemo(
    () => treeOrder(trace.data?.rows ?? []).filter((r) => !onlyGaps || (r.kind === "rule" && r.testcases.length === 0)),
    [trace.data, onlyGaps],
  );
  return (
    <Card
      title="Ma trận truy vết"
      subtitle={
        trace.data
          ? `${trace.data.covered}/${trace.data.rules} quy tắc có test case · ${trace.data.stale_docs} tài liệu cần sinh lại`
          : undefined
      }
      actions={
        <label className="small">
          <input type="checkbox" checked={onlyGaps} onChange={(e) => setOnlyGaps(e.target.checked)} /> Chỉ quy tắc chưa có test case
        </label>
      }
      collapsible={false}
    >
      {trace.error || !trace.data ? (
        <Loading error={trace.error} rows={6} />
      ) : trace.data.rows.length === 0 ? (
        <EmptyState icon="link" title="Chưa có gì để truy vết">
          Kho nghiệp vụ trống.
        </EmptyState>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Mục nghiệp vụ</th>
                <th>BRD</th>
                <th>SRS</th>
                <th>Test case</th>
                <th>Automation</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.key}>
                  <td style={{ paddingLeft: 8 + depth(r.key) * 16 }}>
                    <span className="small muted">{KIND_LABEL[r.kind]}</span> {r.code && <strong>{r.code} · </strong>}
                    {r.title}
                  </td>
                  <td>
                    <Cells cells={r.brd} />
                  </td>
                  <td>
                    <Cells cells={r.srs} />
                  </td>
                  <td>
                    <Cells cells={r.testcases} />
                  </td>
                  <td>
                    <Cells cells={r.automation} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

/* ---------------- Cấu hình ---------------- */

function TemplateEditor({ project, kind }: { project: StudioProject; kind: "brd" | "srs" }) {
  const [where, setWhere] = useState<"shared" | "project">("shared");
  const path = `/docstudio/templates/${kind}${where === "project" ? `?business_project_id=${project.id}` : ""}`;
  const tpl = useApi<Template>(path);
  const [text, setText] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => setText(null), [path]);

  async function save(reset: boolean) {
    setBusy(true);
    try {
      const out = reset
        ? await api.delete<Template>(confirmed(path))
        : await api.put<Template>(`/docstudio/templates/${kind}`, {
            body: text,
            business_project_id: where === "project" ? project.id : null,
          });
      await tpl.mutate(out, { revalidate: false });
      setText(null);
      setMessage(reset ? "Đã trả về mẫu mặc định." : "Đã lưu mẫu.");
    } catch (e) {
      setMessage(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const sourceText = { project: "mẫu riêng của dự án", shared: "mẫu chung", default: "mẫu mặc định" };
  return (
    <Card title={`Mẫu ${kind.toUpperCase()}`} id={`studio-template-${kind}`}>
      <div className="stack studio-options">
        <Message text={message} onClose={() => setMessage(null)} />
        <Segmented
          label="Phạm vi mẫu"
          value={where}
          onChange={setWhere}
          options={[
            { value: "shared", label: "Mọi dự án" },
            { value: "project", label: `Riêng ${project.name}` },
          ]}
        />
        {tpl.error || !tpl.data ? (
          <Loading error={tpl.error} />
        ) : (
          <>
            <span className="small muted">Đang dùng: {sourceText[tpl.data.source]}. Các tiêu đề `##` là khung bắt buộc của bản sinh.</span>
            <textarea rows={16} className="mono" value={text ?? tpl.data.body} onChange={(e) => setText(e.target.value)} aria-label={`Mẫu ${kind}`} />
            <div className="toolbar">
              <button type="button" className="sm" disabled={busy || text === null} onClick={() => save(false)}>
                Lưu mẫu
              </button>
              {tpl.data.source === (where === "project" ? "project" : "shared") && (
                <button type="button" className="ghost sm" disabled={busy} onClick={async () => {
                    const what = where === "project" ? `mẫu riêng của ${project.name}` : "mẫu chung của mọi dự án";
                    if (await ask({ title: "Khôi phục mẫu mặc định?", action: "Khôi phục", body: <p>Bỏ {what}. Nội dung đã soạn trong mẫu này không lấy lại được.</p> })) void save(true);
                  }}>
                  Khôi phục mẫu mặc định
                </button>
              )}
            </div>
          </>
        )}
      </div>
    </Card>
  );
}

function Targets({ project }: { project: StudioProject }) {
  const targets = useApi<Target[]>(`/docstudio/targets?business_project_id=${project.id}`);
  const repos = useApi<Repo[]>(`/docstudio/${project.id}/repos`);
  const blank = { project_id: 0, name: "", framework: "playwright_ts", command: "", command_source: "shared", target_branch: "", folder: "" };
  const [form, setForm] = useState(blank);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof blank, v: string | number) => setForm({ ...form, [k]: v });

  async function add() {
    setBusy(true);
    try {
      await api.post<Target>("/docstudio/targets", { ...form, business_project_id: project.id });
      setForm(blank);
      setMessage("Đã thêm repo automation.");
      await targets.mutate();
    } catch (e) {
      setMessage(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  async function remove(t: Target) {
    if (!(await ask({ title: `Xoá repo automation “${t.name}”?`, action: "Xoá repo", body: <p>Không sinh script vào repo này được nữa. Repo và script đã có giữ nguyên.</p> }))) return;
    try {
      await api.delete(confirmed(`/docstudio/targets/${t.id}`));
      await targets.mutate();
    } catch (e) {
      setMessage(errorText(e));
    }
  }

  return (
    <Card title="Repo automation" subtitle="Repo nhận script, command .claude viết script, nhánh đích của MR." id="studio-targets">
      <div className="stack">
        <Message text={message} onClose={() => setMessage(null)} />
        {targets.error || !targets.data ? (
          <Loading error={targets.error} />
        ) : targets.data.length === 0 ? (
          <p className="small muted">Chưa có repo automation nào.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Tên</th>
                  <th>Repo</th>
                  <th>Command</th>
                  <th>Nhánh / thư mục</th>
                  <th aria-label="Thao tác" />
                </tr>
              </thead>
              <tbody>
                {targets.data.map((t) => (
                  <tr key={t.id}>
                    <td>
                      {t.name}
                      <div className="small muted">{t.framework_label}</div>
                    </td>
                    <td className="small">
                      <span className="mono">{t.repo}</span>
                      {t.blocked && <div className="muted">{t.blocked}</div>}
                    </td>
                    <td className="mono small">
                      /{t.command} <span className="muted">({t.command_source === "shared" ? ".claude chung" : ".claude của repo"})</span>
                    </td>
                    <td className="mono small">
                      {t.target_branch} · {t.folder}
                    </td>
                    <td>
                      <IconButton icon="remove" label={`Xoá ${t.name}`} tone="danger" onClick={() => remove(t)} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="grid three">
          <label className="adm-field">
            <span className="small muted">Tên</span>
            <input value={form.name} onChange={(e) => set("name", e.target.value)} placeholder="E2E web" />
          </label>
          <label className="adm-field">
            <span className="small muted">Repo{repos.error ? ` (lỗi: ${repos.error.message})` : !repos.data ? " (đang tải…)" : ""}</span>
            <select
              value={form.project_id || ""}
              onChange={(e) => {
                const repo = repos.data?.find((r) => r.id === Number(e.target.value));
                setForm({ ...form, project_id: Number(e.target.value), target_branch: form.target_branch || repo?.default_branch || "" });
              }}
            >
              <option value="">Chọn…</option>
              {(repos.data ?? []).map((r) => (
                <option key={r.id} value={r.id} disabled={!r.llm_allowed}>
                  {r.path}
                  {r.llm_allowed ? "" : " (không gửi code tới LLM)"}
                </option>
              ))}
            </select>
          </label>
          <label className="adm-field">
            <span className="small muted">Framework</span>
            <select value={form.framework} onChange={(e) => set("framework", e.target.value)}>
              {FRAMEWORKS.map((f) => (
                <option key={f.value} value={f.value}>
                  {f.label}
                </option>
              ))}
            </select>
          </label>
          <label className="adm-field">
            <span className="small muted">Command (không có dấu /)</span>
            <input value={form.command} onChange={(e) => set("command", e.target.value)} placeholder="automation:generate" />
          </label>
          <label className="adm-field">
            <span className="small muted">Nguồn command</span>
            <select value={form.command_source} onChange={(e) => set("command_source", e.target.value)}>
              <option value="shared">.claude chung của dự án</option>
              <option value="repo">.claude của repo</option>
            </select>
          </label>
          <label className="adm-field">
            <span className="small muted">Nhánh đích của MR</span>
            <input value={form.target_branch} onChange={(e) => set("target_branch", e.target.value)} placeholder="main" />
          </label>
          <label className="adm-field">
            <span className="small muted">Thư mục script</span>
            <input value={form.folder} onChange={(e) => set("folder", e.target.value)} placeholder="src/test/java" />
          </label>
        </div>
        <div>
          <button
            type="button"
            className="sm"
            disabled={busy || !form.name.trim() || !form.project_id || !form.command.trim() || !form.target_branch.trim() || !form.folder.trim()}
            onClick={add}
          >
            <Icon name="plus" size={14} /> Thêm repo automation
          </button>
        </div>
      </div>
    </Card>
  );
}

function ConfigTab({ project }: { project: StudioProject }) {
  return (
    <>
      <Targets project={project} />
      <div className="grid two">
        <TemplateEditor project={project} kind="brd" />
        <TemplateEditor project={project} kind="srs" />
      </div>
    </>
  );
}
