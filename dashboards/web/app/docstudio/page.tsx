"use client";

/**
 * DocStudio (docs/specs/35): the dự án's business knowledge (versions, compare, rollback),
 * imports reviewed item by item, BRD / SRS / test cases / automation scripts generated from it,
 * traceability, and the admin's templates and automation repos.
 */

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { type MouseEvent, type RefObject, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { RegisterDocument } from "@/components/StudioRegister";
import { mutate as mutateGlobal } from "swr";

import { ConfirmHost, ask } from "@/components/Confirm";
import { DocMarkdown } from "@/components/DocMarkdown";
import { forgetChoice } from "@/components/StudioDelete";
import { ApprovalConfig, ApproverPick } from "@/components/StudioApproval";
import { CaseAssist, OpenQuestions } from "@/components/StudioAssist";
import { type CaseEditor, StudioCases } from "@/components/StudioCases";
import { CaseTemplateForm } from "@/components/StudioCaseTemplate";
import { StudioDocEditor } from "@/components/StudioDocEditor";
import { StudioDocList } from "@/components/StudioDocList";
import { type Choice, ImportImpact, MoveMany, ProposalRow, usePlaces } from "@/components/StudioPreview";
import { GenerateDocs, type GeneratePreset } from "@/components/DocStudioGenerate";
import { ApprovedLibrary } from "@/components/DocStudioLibrary";
import { DeletePicked, SourceLibrary, refreshSources } from "@/components/DocStudioSources";
import { Icon, IconButton } from "@/components/icons";
import { Knowledge } from "@/components/StudioKnowledge";
import { StudioOverview } from "@/components/StudioOverview";
import { OriginalText } from "@/components/StudioOriginal";
import { PlaceDocument } from "@/components/StudioRegister";
import { TrashDrawer } from "@/components/StudioTrash";
import { StudioTrace } from "@/components/StudioTrace";
import { WorkLine, useStudioWork } from "@/components/StudioWork";
import { Alert, Card, Drawer, EmptyState, Loading, Message, PageHeader, Pill, Segmented } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";
import {
  DOC_KIND,
  DOC_STATUS,
  DOC_WRITTEN,
  FRAMEWORKS,
  IMPORT_STATUS,
  KIND_LABEL,
  LABEL,
  type DocBrief,
  type DocComment,
  type DocDetail,
  type DocKind,
  type ImportBrief,
  type ImportDetail,
  type Label,
  type Proposal,
  type Repo,
  type Resolution,
  type StudioProject,
  type StudioProjects,
  type Target,
  type Template,
  confirmed,
  generateRight,
  studioHolds,
} from "@/lib/docstudio";
import type { ChangesetBrief } from "@/lib/docstudioChanges";
import { type SourceTree, placeName } from "@/lib/docstudioSources";
import { readCaseTemplate } from "@/lib/docstudioMake";
import type { Goto, TraceFilter } from "@/lib/docstudioTrace";
import { unfinished } from "@/lib/docstudioWork";
import { dateTime } from "@/lib/format";

type Tab = "overview" | "kb" | "imports" | "docs" | "trace" | "config";
const TABS: string[] = ["overview", "kb", "imports", "docs", "trace", "config"];
/** The tab an address opens on. */
function tabOf(at: { get: (name: string) => string | null }): Tab {
  if (at.get("doc")) return "docs";
  if (at.get("source") || at.get("import")) return "imports";
  const named = at.get("tab") ?? "";
  return TABS.includes(named) ? (named as Tab) : at.get("item") ? "kb" : "overview";
}
/** The documents behind a number of the overview. */
/** Goes on only when nothing typed is lost, or the person agrees; false when they stay. */
type Leave = (then: () => void) => Promise<boolean>;
type DocPick = { ids: number[]; label: string };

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
  const address = useSearchParams().toString();
  const router = useRouter();
  // The address this page shows. It follows the real one once the open document agrees: Back
  // does not take away what was typed and not saved.
  const [query, setQuery] = useState(address);
  const params = useMemo(() => new URLSearchParams(query), [query]);
  const guard = useRef<Leave | null>(null);
  const latest = useRef(address);
  useEffect(() => {
    latest.current = address;
    if (address === query) return;
    if (!guard.current) return setQuery(address);
    void guard.current(() => setQuery(latest.current)).then((left) => {
      if (!left) router.push(`/docstudio?${query}`, { scroll: false });
    });
    // Only when the address moves.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [address]);
  // The address whose link was followed already: coming back to its tab does not open it again.
  const [spent, setSpent] = useState<string | null>(null);
  useEffect(() => setSpent((was) => (was === query ? was : null)), [query]);
  const linked = spent === query ? new URLSearchParams() : params;
  const linkedProject = Number(params.get("project")) || null;
  const linkedDoc = Number(linked.get("doc")) || null;
  const linkedItem = linked.get("item");
  const linkedSource = Number(linked.get("source")) || null;
  const linkedImport = Number(linked.get("import")) || null;
  const linkedChangeset = Number(linked.get("changeset")) || null;
  const linkedItems = linked.get("tab") === "kb" && (linked.get("view") === "items" || linkedItem !== null);
  const projects = useApi<StudioProjects>("/docstudio/projects");
  const [projectId, setProjectId] = useState<number | null>(linkedProject);
  const [tab, setTab] = useState<Tab>(() => tabOf(params));
  const list = projects.data?.projects ?? [];
  useEffect(() => {
    // The first dự án when none is chosen, or when the chosen one is no longer listed.
    if (list.length && !list.some((p) => p.id === projectId)) setProjectId(list[0].id);
  }, [projectId, list]);
  // The browser's Back, or a notification opened while already here, only changes the address.
  useEffect(() => {
    const now = new URLSearchParams(query);
    const its = Number(now.get("project"));
    if (its) setProjectId(its);
    setTab(tabOf(now));
  }, [query]);
  const project = list.find((p) => p.id === projectId) ?? null;
  // From the library of Kho nghiệp vụ: a format and a function to make. It is for the dự án it
  // came from and is used once: coming back to the tab, or choosing
  // another dự án, starts from what the person did last, not from the library's last press.
  const [preset, setPreset] = useState<GeneratePreset | null>(null);
  const [picked, setPicked] = useState<(DocPick & { project: number }) | null>(null);
  const [trash, setTrash] = useState(false);
  const [traced, setTraced] = useState<Partial<TraceFilter> | null>(null);
  const moved = useRef(false);
  /** The document was opened from the list: its address has the list's behind it. */
  const opened = useRef(false);
  useEffect(() => {
    if (!linkedDoc) opened.current = false;
  }, [linkedDoc]);
  useEffect(() => {
    // What was pressed is gone with its tab: the keyboard goes on from the new one.
    if (moved.current) document.querySelector<HTMLElement>('.studio-tabs [aria-pressed="true"]')?.focus();
    moved.current = false;
  }, [tab]);
  function show(next: Tab, of: number | null, how: "push" | "replace") {
    setSpent(query);
    setTab(next);
    router[how](`/docstudio?${of ? `project=${of}&` : ""}tab=${next}`, { scroll: false });
  }
  /** The address holds the open document: it can be sent to somebody, and Back closes it. */
  function openDoc(id: number, of: number, how: "push" | "replace" = "push") {
    setSpent(null);
    setProjectId(of);
    setTab("docs");
    router[how](`/docstudio?project=${of}&tab=docs&doc=${id}`, { scroll: false });
  }
  /** From the overview or the matrix to what a number or a line stands for. */
  function go(to: Goto) {
    if (to.to === "import" || to.to === "changeset") {
      const where = to.to === "import" ? `tab=imports&import=${to.id}` : `tab=kb&view=items&changeset=${to.id}`;
      setSpent(null);
      setProjectId(to.project);
      setTab(to.to === "import" ? "imports" : "kb");
      router.push(`/docstudio?project=${to.project}&${where}`, { scroll: false });
      return;
    }
    if (to.to === "doc") {
      setPicked(null);
      return openDoc(to.id, to.project);
    }
    setPicked(to.to === "docs" && projectId ? { ...to, project: projectId } : null);
    setTraced(to.to === "trace" ? to.filter : null);
    if (to.to === "make" && project) setPreset({ kind: to.kind, key: to.key, at: Date.now(), project: project.id });
    moved.current = true;
    show(to.to === "trace" ? "trace" : "docs", projectId, "push");
  }
  /** Chosen by hand, a tab or another dự án starts without what the overview asked of it. */
  function choose(next: Tab, of = projectId) {
    setPicked(null);
    setTraced(null);
    setProjectId(of);
    show(next, of, "replace");
  }
  const tabs: { value: Tab; label: string }[] = [
    { value: "overview", label: "Tổng quan" },
    { value: "kb", label: "Kho nghiệp vụ" },
    { value: "imports", label: "Import" },
    { value: "docs", label: "Sinh tài liệu" },
    { value: "trace", label: "Truy vết" },
    ...(projects.data?.can_config ? [{ value: "config" as Tab, label: "Cấu hình" }] : []),
  ];

  return (
    <>
      <ConfirmHost scope={`${projectId}-${tab}-${linkedDoc}`} />
      <PageHeader
        title="DocStudio"
        eyebrow="Nghiệp vụ & tài liệu"
        subtitle="Kho nghiệp vụ có phiên bản; sinh BRD, SRS, test case, script automation từ kho, có duyệt và truy vết."
        actions={
          list.length > 0 ? (
            <label className="adm-field">
              <span className="small muted">Dự án</span>
              <select value={projectId ?? ""} onChange={(e) => choose(tab, Number(e.target.value))}>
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
          {trash && <TrashDrawer key={project.id} project={project} onClose={() => setTrash(false)} />}
          <div className="toolbar studio-tabs">
            <Segmented label="Mục DocStudio" value={tab} onChange={(next) => choose(next)} options={tabs} />
            <span className="spacer" />
            <button type="button" className="ghost sm" onClick={() => setTrash(true)}>
              <Icon name="remove" size={14} /> Thùng rác
            </button>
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
            {tab === "overview" && <StudioOverview project={project} onGo={go} />}
            {tab === "kb" && (
              <KbArea
                // Another link opened while here starts from what it points at.
                key={`${linkedItems}-${linkedItem}-${linkedChangeset}`}
                project={project}
                initialItem={project.id === linkedProject ? linkedItem : null}
                initialChangeset={project.id === linkedProject ? linkedChangeset : null}
                items={project.id === linkedProject && linkedItems}
                onOpen={(id) => {
                  go({ to: "doc", id, project: project.id });
                }}
                onGenerate={(kind, key) => {
                  go({ to: "make", kind, key });
                }}
              />
            )}
            {tab === "imports" && (
              <ImportsTab
                key={linkedImport}
                project={project}
                initialImport={project.id === linkedProject ? linkedImport : null}
                onImportClosed={() => {
                  if (linkedImport) router.replace(`/docstudio?project=${project.id}&tab=imports`, { scroll: false });
                }}
                initialSource={project.id === linkedProject ? linkedSource : null}
                onSourceClosed={() => {
                  if (linkedSource) router.replace(`/docstudio?project=${project.id}&tab=imports`, { scroll: false });
                }}
              />
            )}
            {tab === "docs" && (
              <DocsTab
                project={project}
                canConfig={Boolean(projects.data.can_config)}
                open={project.id === linkedProject ? linkedDoc : null}
                guard={guard}
                onOpen={(id, how) => {
                  if (how !== "replace") opened.current = true;
                  openDoc(id, project.id, how);
                }}
                preset={preset?.project === project.id ? preset : null}
                picked={picked?.project === project.id ? picked : null}
                onUnpick={() => setPicked(null)}
                onDocClosed={() => {
                  // Opened from this list: back to it, so that Back is not pressed twice for it.
                  if (!opened.current) return show("docs", project.id, "replace");
                  opened.current = false;
                  setSpent(query);
                  router.back();
                }}
                onTaken={() => setPreset(null)}
              />
            )}
            {tab === "trace" && <StudioTrace project={project} initial={traced} onGo={go} />}
            {tab === "config" && <ConfigTab project={project} />}
          </div>
        </>
      )}
    </>
  );
}

/** The approved documents by function (the mockup's Kho nghiệp vụ), and beside them what the
 * app keeps of the knowledge itself: its items, edits by hand, versions and rollback. */
function KbArea({
  project,
  initialItem,
  initialChangeset,
  items,
  onOpen,
  onGenerate,
}: {
  project: StudioProject;
  initialItem: string | null;
  initialChangeset: number | null;
  /** Opens on the items instead of the approved documents. */
  items: boolean;
  onOpen: (id: number) => void;
  onGenerate: (kind: DocKind, key: string) => void;
}) {
  const [view, setView] = useState<"docs" | "items">(items || initialItem ? "items" : "docs");
  const sent = useApi<ChangesetBrief[]>(`/docstudio/${project.id}/changesets`);
  const waiting = (sent.data ?? []).filter((c) => c.can_decide && !c.mine).length;
  return (
    <>
      <div className="toolbar">
        <Segmented
          label="Xem kho"
          value={view}
          onChange={setView}
          options={[
            { value: "docs", label: "Tài liệu đã duyệt" },
            { value: "items", label: waiting ? `Mục nghiệp vụ (${waiting} chờ duyệt)` : "Mục nghiệp vụ & lịch sử" },
          ]}
        />
      </div>
      {view === "docs" ? (
        <ApprovedLibrary project={project} onOpen={onOpen} onGenerate={onGenerate} onHistory={() => setView("items")} />
      ) : (
        <Knowledge project={project} initialItem={initialItem} initialChangeset={initialChangeset} />
      )}
    </>
  );
}

/* ---------------- Import ---------------- */

/* ---------------- Import: the source library (§10) and what was sent from it ---------------- */

const importText = (i: ImportBrief) => i.summary ?? i.sources.map((s) => s.name ?? s.url).join(", ");

const IMPORTS_PAGE = 100;
const IMPORTS_PAGES = 5; // the server gives at most 500
const DISCARD_MAX = 100; // in one request
type ImportShow = "all" | "ready" | "review" | "applied" | "failed" | "gone";
const SHOWS: Record<ImportShow, { text: string; fits: (i: ImportBrief) => boolean }> = {
  all: { text: "Tất cả", fits: () => true },
  ready: { text: "Xem trước", fits: (i) => i.status === "ready" },
  review: { text: "Chờ duyệt", fits: (i) => i.status === "review" },
  applied: { text: "Đã vào kho", fits: (i) => i.status === "applied" },
  failed: { text: "Lỗi", fits: (i) => i.status === "failed" },
  gone: { text: "Đã huỷ", fits: () => true },
};

function ImportsTab({
  project,
  initialImport,
  onImportClosed,
  initialSource,
  onSourceClosed,
}: {
  project: StudioProject;
  initialImport: number | null;
  onImportClosed: () => void;
  initialSource: number | null;
  onSourceClosed: () => void;
}) {
  // docs/specs/38 §6: older ones are asked for with the newest, so every row on show is kept up to
  // date; the dropped ones only when chosen.
  const [show, setShow] = useState<ImportShow>("all");
  const [person, setPerson] = useState("");
  const [pages, setPages] = useState(1);
  const path = `/docstudio/${project.id}/imports?limit=${IMPORTS_PAGE * pages}`;
  const list = useApi<ImportBrief[]>(path, { refreshInterval: pollImports, keepPreviousData: true });
  const dropped = useApi<ImportBrief[]>(show === "gone" ? `${path}&gone=true` : null, { keepPreviousData: show === "gone" });
  const from = show === "gone" ? dropped : list;
  const loaded = from.data ?? [];
  const people = [...new Set([...loaded.map((i) => i.requested_by), person].filter((n): n is string => Boolean(n)))].sort((a, b) => a.localeCompare(b, "vi"));
  const rows = loaded.filter((i) => SHOWS[show].fits(i) && (!person || i.requested_by === person));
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
          <p>{places.length} nơi, mỗi nơi một lần import để xem trước.</p>
          <p className="small muted">
            Không dùng AI: tài liệu được tách theo tiêu đề và mã quy tắc, giữ nguyên chữ và ảnh; code ở lại. Bạn xem trước rồi mới gửi duyệt. Muốn AI
            tách mục thì đưa vào kho từng nơi với ô “Dùng AI tách mục”.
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
  const [open, setOpen] = useState<number | null>(initialImport);
  const workOf = useStudioWork(project.id, Boolean(list.data?.some((i) => unfinished(i.status))));
  const [ticked, setTicked] = useState<ReadonlySet<number>>(new Set());
  const [message, setMessage] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  // Only what can still be dropped is ticked, whatever happened since.
  const free = rows.filter((i) => i.can_discard).slice(0, DISCARD_MAX);
  const freeIds = new Set(free.map((i) => i.id));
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
        subtitle="Xem trước và sửa kết quả tách, rồi gửi duyệt; mỗi lần duyệt tạo một phiên bản kho mới."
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
        <div className="toolbar studio-options">
          <Segmented label="Lọc lần import" value={show} onChange={setShow} options={(Object.keys(SHOWS) as ImportShow[]).map((v) => ({ value: v, label: SHOWS[v].text }))} />
          {(people.length > 1 || person !== "") && (
            <select aria-label="Lọc theo người gửi" value={person} onChange={(e) => setPerson(e.target.value)}>
              <option value="">Mọi người gửi</option>
              {people.map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          )}
        </div>
        {from.error || !from.data ? (
          <Loading error={from.error} />
        ) : rows.length === 0 && (show !== "all" || person !== "") ? (
          <p className="muted">Không có lần import nào khớp bộ lọc.</p>
        ) : rows.length === 0 ? (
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
                {rows.map((i) => (
                  <tr key={i.id} className="clickable" onClick={() => setOpen(i.id)}>
                    <td onClick={(e) => e.stopPropagation()}>
                      <span className={free.length > 0 ? "studio-pick" : undefined}>
                        {free.length > 0 && (
                          <input
                            type="checkbox"
                            checked={picked.has(i.id)}
                            disabled={!freeIds.has(i.id)}
                            aria-label={`Chọn import #${i.id}`}
                            title={freeIds.has(i.id) ? undefined : i.can_discard ? `Mỗi lần xoá tối đa ${DISCARD_MAX} import` : "Bạn không có quyền xoá import này"}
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
        {from.data && loaded.length >= IMPORTS_PAGE * pages && pages < IMPORTS_PAGES && (
          <button type="button" className="ghost sm" disabled={from.isValidating} onClick={() => setPages(pages + 1)}>
            Tải các lần cũ hơn
          </button>
        )}
      </Card>
      </div>
      {open !== null && (
        <ImportDrawer
          key={open}
          id={open}
          project={project}
          onClose={() => {
            setOpen(null);
            void list.mutate(); // picked and corrected meanwhile
            onImportClosed();
          }}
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

const NO_ITEMS: Proposal[] = [];
const UNSAVED = "Lưu hoặc đóng mục đang sửa trước";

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
  // Everything written here goes in turn: each answer is the import as it is after the one before.
  const chain = useRef<Promise<unknown>>(Promise.resolve());
  const [waiting, setWaiting] = useState(0);
  const busy = waiting > 0;
  const { mutate } = row;
  const save = useCallback(
    (call: () => Promise<ImportDetail>): Promise<void> => {
      setWaiting((n) => n + 1);
      const done = chain.current.then(async () => {
        await mutate(await call(), { revalidate: false });
      });
      chain.current = done.catch(() => undefined);
      return done.finally(() => setWaiting((n) => n - 1));
    },
    [mutate],
  );
  // The button pressed may be gone with the answer: the keyboard stays in the drawer.
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!busy && document.activeElement === document.body) body.current?.closest(".side-drawer")?.querySelector<HTMLElement>(".side-drawer-head button:last-child")?.focus({ preventScroll: true });
  }, [busy]);
  // The rows with a form open: they stay on show, and nothing is sent over what is typed in them.
  const [editing, setEditing] = useState<ReadonlySet<number>>(new Set());
  const onEditing = useCallback((item: number, on: boolean) => {
    setEditing((now) => {
      const next = new Set(now);
      if (on) next.add(item);
      else next.delete(item);
      return next;
    });
  }, []);
  const [message, setMessage] = useState<string | null>(null);
  const note = useRef<HTMLInputElement>(null);
  const said = () => note.current?.value.trim() || null;
  const [filter, setFilter] = useState<"all" | "held" | Label>("all");
  const [registering, setRegistering] = useState<ImportDetail["documents"][number] | null>(null);
  const data = row.data;
  const uploads = data?.documents ?? []; // absent from an answer of the API before 38 §12
  const active = Boolean(data && unfinished(data.status));
  const workOf = useStudioWork(project.id, active);

  /** Whether it was done. */
  async function act(path: string, body?: unknown, done?: string): Promise<boolean> {
    try {
      const url = `/docstudio/imports/${id}/${path}`;
      await save(() => api.post<ImportDetail>(path === "discard" ? confirmed(url) : url, body));
      onChanged();
      if (path === "approve") {
        void refreshProjects();
        // The documents approved with it are in the library at once (docs/specs/38 §12).
        void mutateGlobal(`/docstudio/${project.id}/docs?status=approved`);
        void mutateGlobal(`/docstudio/${project.id}/library/sources`);
      }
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
    }
  }

  const choose = useCallback(
    async (items: ({ id: number } & Choice)[]) => {
      try {
        await save(() => api.patch<ImportDetail>(`/docstudio/imports/${id}/items`, { items }));
      } catch (e) {
        setMessage(errorText(e));
      }
    },
    [id, save],
  );
  const chooseOne = useCallback((item: number, c: Choice) => void choose([{ id: item, ...c }]), [choose]);

  const items = data?.items ?? NO_ITEMS;
  const places = usePlaces(project.id, items);
  const [moving, setMoving] = useState(false);
  const stuck = items.filter((i) => i.held && i.decision === "approve" && i.stage !== "applied").length;
  const fits = (i: Proposal) => filter === "all" || (filter === "held" ? Boolean(i.held) : i.label === filter);
  const shown = items.filter((i) => fits(i) || editing.has(i.id));
  const typing = editing.size > 0;
  const toMove = shown.filter((i) => fits(i) && i.kind === "rule" && i.label !== "gone" && i.decision === "approve" && i.stage !== "applied").map((i) => i.id);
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
    act(path, { note: said(), modules: chosen }, path === "approve" ? `Đã duyệt ${chosen.length} gói vào kho.` : `Đã trả lại ${chosen.length} gói.`).then(() => setPicks(new Set()));
  return (
    <Drawer
      title={`Import #${id}`}
      onClose={onClose}
      width="wide"
      actions={
        data && (
          <>
            {data.status === "ready" && data.can_edit && (
              <button type="button" className="primary sm" disabled={busy || typing || !data.counts.approve || stuck > 0} title={typing ? UNSAVED : stuck ? "Còn mục phải tách hoặc bỏ chọn" : undefined} onClick={() => act("submit", undefined, "Đã gửi duyệt.")}>
                Gửi duyệt ({data.counts.approve})
              </button>
            )}
            {data.can_decide && (
              <button type="button" className="primary sm" disabled={busy || typing} title={typing ? UNSAVED : undefined} onClick={() => act("approve", { note: said() }, "Đã duyệt vào kho.")}>
                {open.length < packages.length ? `Duyệt ${open.length} gói còn lại` : "Duyệt vào kho"}
              </button>
            )}
            {data.can_decide && (
              <button type="button" className="sm" disabled={busy} onClick={() => act("return", { note: said() }, "Đã trả lại người import.")}>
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
        <div className="stack" ref={body}>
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
          {data.can_edit && stuck > 0 && (
            <Alert tone="error">
              {stuck} mục là cả một file hoặc quá dài nên chưa gửi duyệt được. Tách mục, bỏ chọn, hoặc huỷ import rồi đưa vào kho lại với “Dùng AI tách mục”.{" "}
              <button type="button" className="sm" onClick={() => setFilter("held")}>
                Xem các mục này
              </button>
            </Alert>
          )}
          {data.summary && <p>{data.summary}</p>}
          {(data.status === "ready" || data.status === "review") && <ImportImpact projectId={project.id} items={items} />}
          {data.can_decide && (
            <label className="adm-field">
              <span className="small muted">Ghi chú khi duyệt / trả lại</span>
              <input ref={note} maxLength={1000} />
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
                  <button type="button" className="sm" disabled={busy || typing || !chosen.length} title={typing ? UNSAVED : undefined} onClick={() => void settle("approve")}>
                    Duyệt gói đã chọn ({chosen.length})
                  </button>
                  <button type="button" className="sm" disabled={busy || !chosen.length} onClick={() => void settle("return")}>
                    Trả lại gói đã chọn
                  </button>
                </div>
              )}
            </section>
          )}
          {uploads.length > 0 && data.status !== "discarded" && data.status !== "failed" && (
            <section aria-label="Tài liệu thành phẩm">
              <h3>Tài liệu thành phẩm ({uploads.filter((s) => s.documents.length).length}/{uploads.length})</h3>
              <p className="small muted">
                File là BRD, SRS, test case hay biên bản thì đưa vào kho tài liệu ở đây. Tài liệu đang chờ duyệt được duyệt cùng lúc khi lần import này được duyệt vào kho, nếu người duyệt có quyền duyệt tài liệu và không phải người tải file lên; nếu không thì tiếp tục chờ người duyệt tài liệu.
              </p>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>File</th>
                      <th>Trong kho tài liệu</th>
                      <th aria-label="Thao tác" />
                    </tr>
                  </thead>
                  <tbody>
                    {uploads.map((s) => (
                      <tr key={s.source_id}>
                        <td>{s.name}</td>
                        <td>
                          {s.documents.length ? (
                            s.documents.map((d) => (
                              <Pill key={d.id} tone={DOC_STATUS[d.status]?.tone}>
                                {DOC_KIND[d.kind]} #{d.id} · {DOC_STATUS[d.status]?.text ?? d.status}
                              </Pill>
                            ))
                          ) : s.standing ? (
                            <span className="small muted">Đã có bản duyệt #{s.standing}; bản mới của file sẽ thay nó khi được duyệt</span>
                          ) : (
                            <span className="small muted">Chỉ là nguồn nghiệp vụ</span>
                          )}
                        </td>
                        <td>
                          {!s.documents.length && !s.standing && s.current && studioHolds(project, "docstudio.draft") && (
                            <button type="button" className="ghost sm" disabled={busy} aria-label={`Thêm ${s.name} vào kho tài liệu`} onClick={() => setRegistering(s)}>
                              Thêm vào kho tài liệu
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {registering && (
                <RegisterDocument
                  projectId={project.id}
                  source={{ id: registering.source_id, name: registering.name }}
                  at={registering.key}
                  onClose={() => setRegistering(null)}
                  onDone={() => {
                    setRegistering(null);
                    void row.mutate();
                    void refreshSources(project.id);
                    void mutateGlobal(`/docstudio/${project.id}/library/sources`);
                  }}
                />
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
                    ...(["new", "changed", "duplicate", "conflict", "gone"] as Label[]).map((l) => ({
                      value: l,
                      label: `${LABEL[l].text} (${data.counts[l] ?? 0})`,
                    })),
                    ...(items.some((i) => i.held) || filter === "held" ? [{ value: "held" as const, label: `Phải tách (${items.filter((i) => i.held).length})` }] : []),
                  ]}
                />
                <span className="spacer" />
                {data.can_edit && (
                  <>
                    <button type="button" className="ghost sm" disabled={busy || !toMove.length} onClick={() => setMoving(true)}>
                      Chuyển mục đã chọn ({toMove.length})
                    </button>
                    <button type="button" className="ghost sm" disabled={busy} onClick={() => choose(shown.filter((i) => i.stage !== "applied" && (i.label !== "gone" || filter === "gone")).map((i) => ({ id: i.id, decision: "approve" })))}>
                      Chọn hết
                    </button>
                    <button type="button" className="ghost sm" disabled={busy} onClick={() => choose(shown.filter((i) => i.stage !== "applied").map((i) => ({ id: i.id, decision: "skip" })))}>
                      Bỏ qua hết
                    </button>
                  </>
                )}
              </div>
              {moving && data.can_edit && toMove.length > 0 && <MoveMany importId={id} ids={toMove} places={places} save={save} onClose={() => setMoving(false)} />}
              {shown.length === 0 && (
                <p className="muted">
                  {filter === "held" ? "Không còn mục nào phải tách." : "Không có mục nào với nhãn này."}{" "}
                  <button type="button" className="ghost sm" onClick={() => setFilter("all")}>
                    Xem tất cả
                  </button>
                </p>
              )}
              {shown.map((item) => (
                <ProposalRow
                  key={`${item.id}-${item.hash}`}
                  importId={id}
                  item={item}
                  places={places}
                  byAi={data.ai}
                  later={data.items.length > 3}
                  editable={data.can_edit && item.stage !== "applied"}
                  busy={busy}
                  onChoose={chooseOne}
                  onEditing={onEditing}
                  save={save}
                />
              ))}
            </>
          )}
        </div>
      )}
    </Drawer>
  );
}

/* ---------------- Tài liệu ---------------- */

/** The newest documents the list is asked for (app/api/routers/docstudio.py LIST_MAX). */
const DOCS_MAX = 500;

function DocsTab({
  project,
  canConfig,
  open,
  guard,
  onOpen,
  preset,
  picked,
  onUnpick,
  onDocClosed,
  onTaken,
}: {
  project: StudioProject;
  canConfig: boolean;
  open: number | null;
  guard: RefObject<Leave | null>;
  /** `replace`: instead of the one that is open. */
  onOpen: (id: number, how?: "replace") => void;
  preset: GeneratePreset | null;
  picked: DocPick | null;
  onUnpick: () => void;
  onDocClosed: () => void;
  /** The preset has been used. */
  onTaken: () => void;
}) {
  const [note, setNote] = useState<string | null>(null);
  const listAt = useRef<HTMLDivElement>(null);
  const docs = useApi<DocBrief[]>(`/docstudio/${project.id}/docs?limit=${DOCS_MAX}`, { refreshInterval: pollDocs });
  const workOf = useStudioWork(project.id, Boolean(docs.data?.some((d) => unfinished(d.status))));
  // However old they are: the list above holds the newest only.
  const those = useApi<DocBrief[]>(picked ? `/docstudio/${project.id}/docs?ids=${picked.ids.join(",")}` : null, { refreshInterval: pollDocs });
  const listed = picked ? those : docs;
  const reload = () => Promise.all([docs.mutate(), picked ? those.mutate() : null]);
  return (
    <>
      {(studioHolds(project, "docstudio.generate") || studioHolds(project, "docstudio.generate_tests")) && (
        <GenerateDocs
          project={project}
          canConfig={canConfig}
          docs={docs.data ?? []}
          docsMax={DOCS_MAX}
          preset={preset}
          onPresetTaken={onTaken}
          onMade={(ids) => {
            docs.mutate();
            // One document opens at once; several are found in the list below.
            if (ids.length === 1) return onOpen(ids[0]);
            setNote(`Đã tạo ${ids.length} tài liệu; mở từng tài liệu ở bảng bên dưới.`);
            listAt.current?.scrollIntoView({ block: "start" });
          }}
        />
      )}
      <div ref={listAt} className="studio-doclist">
        <Message text={note} onClose={() => setNote(null)} />
        <StudioDocList
          project={project}
          docs={listed.data}
          error={listed.error}
          cap={picked ? null : DOCS_MAX}
          pick={picked && { label: picked.label, count: picked.ids.length, onClear: onUnpick }}
          workOf={workOf}
          onOpen={onOpen}
          onChanged={reload}
        />
      </div>
      {open !== null && <DocDrawer key={open} id={open} projectId={project.id} onClose={onDocClosed} onChanged={() => void reload()} guard={guard} onOpen={(id) => onOpen(id, "replace")} />}
    </>
  );
}

function Blockers({ list }: { list: DocDetail["blockers"] }) {
  return (
    <ul className="studio-blockers">
      {list.map((b) => (
        <li key={b.code}>{b.text[0].toUpperCase() + b.text.slice(1)}</li>
      ))}
    </ul>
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
  guard,
  onOpen,
}: {
  id: number;
  projectId: number;
  /** Asked before the page leaves this document by its address. */
  guard: RefObject<Leave | null>;
  onClose: () => void;
  onChanged: () => void;
  onOpen: (id: number) => void;
}) {
  const doc = useApi<DocDetail>(`/docstudio/docs/${id}`, { refreshInterval: pollDoc });
  const active = Boolean(doc.data && unfinished(doc.data.status));
  const workOf = useStudioWork(projectId, active);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [placing, setPlacing] = useState(false);
  const [editing, setEditing] = useState(false);
  const cases = useRef<CaseEditor | null>(null);
  /** Being sent: what is typed now would not be part of it. */
  const [sending, setSending] = useState(false);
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
      if (e instanceof ApiError && e.status === 409) void doc.mutate(); // what it is now
      return null;
    } finally {
      setBusy(false);
    }
  }

  /** What is typed goes into the file. */
  const download = async (e: MouseEvent<HTMLAnchorElement>) => {
    if (!cases.current) return;
    e.preventDefault();
    const url = e.currentTarget.href;
    if (await settled()) window.location.assign(url);
  };

  /** Cases still being typed are saved first: what is sent is what is seen. */
  const settled = async () => {
    if (!cases.current || (await cases.current.flush())) return true;
    setMessage("Lỗi: còn thay đổi chưa lưu được trong bộ test case. Sửa test case được nêu rồi thử lại.");
    return false;
  };

  /** For the panels that change the document beside the editor. */
  const shared = (d: DocDetail) => ({
    doc: d,
    settled,
    change: async (call: (hash: string) => Promise<DocDetail>) => {
      if (sending) return false;
      setSending(true);
      try {
        if (!(await settled())) return false;
        const editor = cases.current;
        const made = () => call(editor?.base() ?? d.content_hash);
        await doc.mutate(await (editor ? editor.alone(made) : made()), { revalidate: false });
        return true;
      } finally {
        setSending(false);
      }
    },
    reload: () => void doc.mutate(),
  });

  /** Out of this document: saved first, and asked when something cannot be. */
  const free = useRef(false);
  const leave: Leave = async (then) => {
    if (free.current) {
      then();
      return true;
    }
    const editor = cases.current;
    const unsaved = editor && !(await editor.flush());
    const body = (
      <p>
        {unsaved ? "Bộ test case còn thay đổi chưa lưu được, ví dụ test case chưa có tiêu đề hoặc chưa gắn quy tắc." : "Còn nhận xét hoặc góp ý đã gõ nhưng chưa gửi."} Rời đi thì mất phần đó.
      </p>
    );
    if (unsaved || editor?.remark() || comment.trim()) {
      if (!(await ask({ title: "Rời đi khi chưa lưu hết?", action: "Rời đi và bỏ", body }))) return false;
      editor?.discard();
    }
    free.current = true; // the address follows, and is not asked about again
    onChanged();
    then();
    return true;
  };
  useEffect(() => {
    guard.current = leave;
    return () => {
      guard.current = null;
    };
  });
  const go = (to: number) => void leave(() => onOpen(to));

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
    if (out.missing.length) said.push(`${out.missing.length} test case không còn trong bộ vẫn được giữ trong Testcase.`);
    if (out.conflicts.length) said.push(`${out.conflicts.length} test case đã bị sửa tay trong Testcase nên được giữ nguyên: ${out.conflicts.slice(0, 5).join("; ")}${out.conflicts.length > 5 ? "…" : ""}`);
    setMessage(said.join(" "));
    if (!out.conflicts.length) return;
    const over = await ask({
      title: `Ghi đè ${out.conflicts.length} test case đã sửa tay?`,
      action: `Ghi đè ${out.conflicts.length} test case`,
      body: <p>Các test case này đã bị sửa tay trong Testcase nên đang được giữ nguyên. Ghi đè bằng nội dung của bộ đã duyệt? Bản cũ vẫn còn trong lịch sử của từng ca.</p>,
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
      onClose={() => void leave(onClose)}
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
                className="primary sm"
                disabled={busy}
                onClick={async () => {
                  if (!(await settled())) return;
                  let approver: number | null = null;
                  const sure = await ask({
                    title: "Gửi duyệt?",
                    action: "Gửi duyệt",
                    danger: false,
                    body: <ApproverPick projectId={projectId} docId={id} onPick={(who) => (approver = who)} />,
                  });
                  if (!sure) return;
                  setSending(true);
                  // Typed on while the dialog was opening is part of it too.
                  if (await settled()) await post("submit", { approver_id: approver, content_hash: cases.current?.base() ?? d.content_hash }, "Đã gửi và báo cho người duyệt; rút lại nếu cần sửa tiếp.");
                  setSending(false);
                }}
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
                title="Bản đã duyệt vẫn dùng cho tới khi bản sửa đổi được duyệt"
                onClick={async () => {
                  const out = await run(() => api.post<DocDetail>(`/docstudio/docs/${id}/clone`, {}));
                  if (out) onOpen(out.id);
                }}
              >
                Mở bản sửa đổi
              </button>
            )}
            {d.can_approve && (
              <button
                type="button"
                className="primary sm"
                disabled={busy}
                onClick={async () => {
                  let reason: string | null = null;
                  if (d.blockers.length) {
                    const why = await ask({
                      title: "Vẫn duyệt khi chưa xử lý hết?",
                      action: "Duyệt kèm lý do",
                      body: <Blockers list={d.blockers} />,
                      input: { label: "Lý do bỏ qua (được ghi vào nhật ký)", min: 3, max: 1000, multiline: true },
                    });
                    if (!why) return;
                    reason = why.text;
                  }
                  void post("approve", { content_hash: d.content_hash, reason }, "Đã duyệt tài liệu.");
                }}
              >
                Duyệt tài liệu
              </button>
            )}
            {d.can_place && (
              <button type="button" className="sm" disabled={busy} onClick={() => setPlacing(true)}>
                Gán chức năng
              </button>
            )}
            {(d.imported ? [] : exportsFor[d.kind]).map((f) =>
              DOC_WRITTEN.includes(d.status) ? (
                <a key={f} className="button sm" onClick={download} href={`/api/v1/docstudio/docs/${id}/export?format=${f}`}>
                  <Icon name="download" size={14} /> {f.toUpperCase()}
                </a>
              ) : null,
            )}
            {d.kind === "testcases" &&
              !d.imported &&
              DOC_WRITTEN.includes(d.status) &&
              (["text", "steps"] as const).map((t) => (
                <a
                  key={t}
                  className="button sm"
                  onClick={download}
                  title={t === "text" ? "Mỗi test case một dòng: bước gộp trong cột Steps, kết quả trong cột Expected Result" : "Mỗi bước một dòng ở Steps (Step) / Steps (Expected Result)"}
                  href={`/api/v1/docstudio/docs/${id}/export?format=xlsx&template=${t}`}
                >
                  <Icon name="download" size={14} /> Mẫu {t === "text" ? "Text" : "Steps"}
                  {d.case_form === t ? " ✓" : ""}
                </a>
              ))}
            {d.can_sync && (
              <button type="button" className="sm" disabled={busy} title="Đưa bộ đã duyệt hiện tại đè lên các test case nó đã tạo trong Testcase; test case bị sửa tay được giữ nguyên" onClick={() => void sync(false)}>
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
                  if (!(await settled())) return;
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
                        {d.suite_id ? " Các test case đã đưa sang Testcase vẫn giữ nguyên." : ""}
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
      {!d ? (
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
              Đang chờ {d.approver ?? "người duyệt"} duyệt{d.submitted_by ? ` · ${d.submitted_by} gửi${d.submitted_at ? ` lúc ${dateTime(d.submitted_at)}` : ""}` : ""}. Muốn sửa thì rút lại trước.
              {d.own && !d.can_approve ? " Bạn tạo, sửa hoặc gửi tài liệu này nên cần người khác duyệt." : ""}
            </p>
          )}
          {d.replaced_by && (
            <Alert tone="info">
              Tài liệu này đã có bản mới được duyệt.{" "}
              <button type="button" className="ghost sm" onClick={() => go(d.replaced_by!)}>
                Mở bản mới
              </button>
            </Alert>
          )}
          {d.revision_of && d.status !== "approved" && (
            <p className="small muted">
              Bản sửa đổi của tài liệu #{d.revision_of}; bản đó vẫn dùng cho tới khi bản này được duyệt.{" "}
              <button type="button" className="ghost sm" onClick={() => go(d.revision_of!)}>
                Xem bản đang dùng
              </button>
            </p>
          )}
          {d.blockers.length > 0 && (
            <Alert tone="warning">
              Cần xử lý trước khi duyệt:
              <Blockers list={d.blockers} />
            </Alert>
          )}
          {d.override_note && <Alert tone="info">Được duyệt khi còn việc chưa xử lý. Lý do: {d.override_note}</Alert>}
          <div className="toolbar">
            <Pill tone={DOC_STATUS[d.status]?.tone}>{DOC_STATUS[d.status]?.text ?? d.status}</Pill>
            {d.stale && (
              <Pill tone="warn" icon="alert">
                Cần sinh lại
              </Pill>
            )}
            <span className="small muted">
              {d.imported ? `Tải lên${d.upload ? ` · bản ${d.upload.number}` : ""}` : `Kho v${d.base_version ?? "—"}`}
              {d.approved_by ? ` · duyệt bởi ${d.approved_by} ${d.approved_at ? dateTime(d.approved_at) : ""}` : ""}
            </span>
          </div>
          {active && <WorkLine found={workOf("doc", id)} />}
          {d.error && <Alert tone="error">{d.error}</Alert>}
          {d.stale && (
            <Alert tone="warning">
              Mục nghiệp vụ tài liệu dựa vào đã đổi hoặc bị bỏ khỏi kho: <span className="mono">{d.stale_keys.join(", ")}</span>. Bấm Sinh lại để
              viết theo kho hiện hành{d.can_edit ? ", hoặc sửa tay rồi xác nhận." : "."}{" "}
              {d.can_edit && (
                <button
                  type="button"
                  className="sm"
                  disabled={busy}
                  onClick={async () => {
                    if (!(await settled())) return;
                    const sure = await ask({
                      title: "Tài liệu đã đúng với kho hiện hành?",
                      action: "Xác nhận đã đối chiếu",
                      danger: false,
                      body: <p>Bạn đã xem các mục vừa đổi và tài liệu vẫn đúng, hoặc đã sửa cho đúng. Nhãn Cần sinh lại sẽ được gỡ; việc xác nhận được ghi vào nhật ký.</p>,
                    });
                    if (sure) void post("checked", { content_hash: cases.current?.base() ?? d.content_hash }, "Đã xác nhận tài liệu đúng với kho hiện hành.");
                  }}
                >
                  Đã đối chiếu với kho
                </button>
              )}
            </Alert>
          )}
          {["draft", "review", "returned"].includes(d.status) && d.kind !== "automation" && !d.imported && <OpenQuestions {...shared(d)} />}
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
          {d.upload?.newer && !d.replaced_by && (
            <Alert tone="info">
              Nguồn đã có bản mới hơn.{" "}
              <Link href={`/docstudio?project=${projectId}&tab=imports&source=${d.upload.source_id}`}>Mở nguồn ở tab Import</Link> rồi bấm Thêm vào kho tài liệu để thay bản này.
            </Alert>
          )}
          {d.kind === "testcases" && !d.imported && !d.suite_id && !d.replaced_by && d.status !== "approved" && (
            <p className="small muted">Duyệt xong, bộ này đưa được vào menu Testcase để chạy test run.</p>
          )}
          {d.suite_id && (
            <Alert tone="success">
              Đã đưa {d.case_ids.length} test case vào Testcase: <a href={`/testcases?suite=${d.suite_id}`}>mở bộ testcase</a>.
            </Alert>
          )}

          {d.upload ? <OriginalText versionId={d.upload.version_id} instead={d.body ?? ""} /> : d.body !== null && <DocMarkdown text={d.body} />}
          {placing && (
            <PlaceDocument
              projectId={projectId}
              doc={d}
              onClose={() => setPlacing(false)}
              onDone={(out) => {
                setPlacing(false);
                void doc.mutate(out, { revalidate: false });
                onChanged();
              }}
            />
          )}

          {d.kind === "testcases" && !d.imported && d.result?.cases && (
            <>
              {d.can_edit && <CaseAssist {...shared(d)} />}
              <div inert={sending}>
              <StudioCases
                doc={d}
                editor={cases}
                onSaved={(out) => {
                  void doc.mutate(out, { revalidate: false });
                  if (out.status !== d.status) onChanged();
                }}
              />
              </div>
            </>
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

/* ---------------- Cấu hình ---------------- */

const PLACES: { place: string; text: string }[] = [
  { place: "{{tieu_de}}", text: "tên biên bản" },
  { place: "{{du_an}}", text: "tên dự án" },
  { place: "{{ngay}}", text: "ngày lập" },
  { place: "{{thong_tin_chung}}", text: "bảng thông tin chung" },
  { place: "{{pham_vi}}", text: "bảng chức năng nghiệm thu (bắt buộc)" },
  { place: "{{ket_qua_kiem_thu}}", text: "bảng kết quả chạy test (bắt buộc)" },
];

function TemplateEditor({ project, kind }: { project: StudioProject; kind: Template["kind"] }) {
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

  const cases = kind === "testcases" && tpl.data ? readCaseTemplate(text ?? tpl.data.body) : null;
  const sourceText = { project: "mẫu riêng của dự án", shared: "mẫu chung", default: "mẫu mặc định" };
  return (
    <Card title={`Mẫu ${DOC_KIND[kind]}`} id={`studio-template-${kind}`}>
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
            <span className="small muted">
              Đang dùng: {sourceText[tpl.data.source]}.
              {(kind === "brd" || kind === "srs") && " Các tiêu đề `##` là khung bắt buộc của bản sinh."}
            </span>
            {cases ? (
              <CaseTemplateForm value={cases} onChange={(next) => setText(JSON.stringify(next))} />
            ) : (
              <textarea rows={16} className="mono" value={text ?? tpl.data.body} onChange={(e) => setText(e.target.value)} aria-label={`Mẫu ${DOC_KIND[kind]}`} />
            )}
            {kind === "acceptance" && (
              <details>
                <summary className="small">Chỗ hệ thống tự điền</summary>
                <ul className="small">
                  {PLACES.map((p) => (
                    <li key={p.place}>
                      <code>{p.place}</code> {p.text}
                    </li>
                  ))}
                </ul>
              </details>
            )}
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
  /** What was looked at, and what was found. */
  const [checked, setChecked] = useState<{ name: string; said: { ok: boolean; text: string }[] } | null>(null);
  async function check(name: string, of: Pick<Target, "project_id" | "target_branch" | "command"> & { command_source: string }) {
    setBusy(true);
    setChecked(null);
    try {
      const { project_id, target_branch, command, command_source } = of;
      setChecked({ name, said: await api.post("/docstudio/targets/check", { business_project_id: project.id, project_id, target_branch, command, command_source }) });
    } catch (e) {
      setMessage(errorText(e));
    } finally {
      setBusy(false);
    }
  }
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
                      <button type="button" className="ghost sm" disabled={busy} onClick={() => void check(t.name, t)}>
                        Kiểm tra
                      </button>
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
            <input value={form.folder} onChange={(e) => set("folder", e.target.value)} placeholder={FRAMEWORKS.find((f) => f.value === form.framework)?.folder} />
          </label>
        </div>
        <div role="status">
          {busy && !checked && <span className="small muted">Đang xử lý…</span>}
          {checked && (
            <Alert tone={checked.said.every((c) => c.ok) ? "success" : "warning"}>
              <strong>{checked.name}: {checked.said.every((c) => c.ok) ? "dùng được" : "chưa dùng được"}</strong>
              <ul>
                {checked.said.map((c) => (
                  <li key={c.text}>
                    {c.ok ? "✓" : "✗"} {c.text}
                  </li>
                ))}
              </ul>
            </Alert>
          )}
        </div>
        <div className="toolbar">
          <button
            type="button"
            className="ghost sm"
            disabled={busy || !form.project_id || !form.command.trim() || !form.target_branch.trim()}
            onClick={() => void check(form.name.trim() || "Repo mới", form)}
          >
            Kiểm tra kết nối repo
          </button>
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
      <ApprovalConfig projectId={project.id} />
      <Targets project={project} />
      <div className="grid two">
        <TemplateEditor project={project} kind="brd" />
        <TemplateEditor project={project} kind="srs" />
        <TemplateEditor project={project} kind="testcases" />
        <TemplateEditor project={project} kind="acceptance" />
      </div>
    </>
  );
}
