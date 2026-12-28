"use client";

/** "Kho nghiệp vụ" of DocStudio as the mockup lays it out (docs/specs/35 §12.2): the approved
 * documents under the module or function they were made for, what each function still lacks
 * ("＋" chooses it in Sinh tài liệu), and a quick look at one document beside the tree. */

import { useMemo, useState } from "react";

import { OriginalText } from "@/components/StudioOriginal";
import { PlaceDocument, RegisterDocument, RegisterMany } from "@/components/StudioRegister";
import { DocMarkdown } from "@/components/DocMarkdown";
import { EmptyKnowledge } from "@/components/StudioEmpty";
import { Icon, type IconName } from "@/components/icons";
import { Alert, Card, Loading, Message, Pill } from "@/components/ui";
import { useApi } from "@/lib/api";
import { DOC_KIND, type DocBrief, type DocDetail, type DocKind, type Kb, type KbItem, type StudioProject, generateRight, studioHolds, treeOrder } from "@/lib/docstudio";
import { covers as isAbout, unplaced, wholeKnowledge } from "@/lib/docstudioLibrary";
import type { SourceTree } from "@/lib/docstudioSources";
import { dateTime } from "@/lib/format";

const KINDS: DocKind[] = ["brd", "srs", "testcases", "acceptance", "automation"];
const SHORT: Record<DocKind, string> = { brd: "BRD", srs: "SRS", testcases: "TC", automation: "Auto", acceptance: "BB" };
const ICON: Record<DocKind, IconName> = { brd: "file", srs: "code", testcases: "check", automation: "terminal", acceptance: "file" };
const EXPORTS: Record<DocKind, string[]> = { brd: ["docx", "md"], srs: ["docx", "md"], testcases: ["xlsx", "csv"], automation: [], acceptance: ["docx", "md"] };
/** What "＋" offers: a script is made from a test case set, not from a function. */
const ADDABLE: DocKind[] = ["brd", "srs", "testcases", "acceptance"];

const top = (key: string) => key.split("/")[0];
const parentKey = (key: string) => (key.includes("/") ? key.slice(0, key.lastIndexOf("/")) : null);

/** Where a document hangs in the tree: a module, a function, or for a rule its function. */
function attachKeys(doc: DocBrief, kinds: ReadonlyMap<string, KbItem["kind"]>): string[] {
  const out = new Set<string>();
  for (const key of doc.scope) {
    let at: string | null = key;
    while (at && kinds.get(at) !== "module" && kinds.get(at) !== "function") at = parentKey(at);
    if (at) out.add(at);
  }
  return [...out];
}

/** Approved into the knowledge, and no document yet. */
interface ApprovedSource {
  id: number;
  name: string;
  key: string | null;
  kb_version: number | null;
}

export function ApprovedLibrary({
  project,
  onOpen,
  onGenerate,
  onHistory,
}: {
  project: StudioProject;
  onOpen: (id: number) => void;
  /** Sinh tài liệu, with this format and this function already chosen. */
  onGenerate: (kind: DocKind, key: string) => void;
  onHistory: () => void;
}) {
  const kb = useApi<Kb>(`/docstudio/${project.id}/kb`);
  // Only the approved ones are asked for: the newest hundred of them, whatever was drafted since.
  const docs = useApi<DocBrief[]>(`/docstudio/${project.id}/docs?status=approved`);
  const [q, setQ] = useState("");
  const [type, setType] = useState<DocKind | "all">("all");
  const [hideEmpty, setHideEmpty] = useState(false);
  const [folded, setFolded] = useState<ReadonlySet<string>>(new Set());
  const [picked, setPicked] = useState<number | null>(null);
  // A module or function of the source tree is a place too, before the knowledge has it.
  const places = useApi<SourceTree>(`/docstudio/${project.id}/tree`);
  const sources = useApi<ApprovedSource[]>(`/docstudio/${project.id}/library/sources`);
  const [adding, setAdding] = useState<ApprovedSource | null>(null);
  const [addingAll, setAddingAll] = useState<ApprovedSource[] | null>(null);
  const [placing, setPlacing] = useState<DocBrief | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const mayDraft = studioHolds(project, "docstudio.draft");
  const mayPlace = mayDraft || studioHolds(project, "docstudio.doc_approve");
  const detail = useApi<DocDetail>(picked ? `/docstudio/docs/${picked}` : null);

  const items = kb.data?.items;
  const nodes = places.data?.nodes;
  const tree = useMemo(() => {
    const held = new Set((items ?? []).map((i) => i.key));
    const more = (nodes ?? [])
      .filter((n) => !held.has(n.key))
      .map((n) => ({ key: n.key, kind: n.kind, title: n.name, body: "", code: null, parent: parentKey(n.key) }) as unknown as KbItem);
    const ordered = treeOrder([...(items ?? []), ...more]);
    const kinds = new Map(ordered.map((i) => [i.key, i.kind] as const));
    const modules = ordered.filter((i) => i.kind === "module");
    const functions = ordered.filter((i) => i.kind === "function");
    const counts = new Map<string, number>();
    for (const i of ordered) {
      if (i.kind !== "rule") continue;
      // Counted at every item above it, once for the knowledge.
      for (let up = parentKey(i.key); up; up = parentKey(up)) counts.set(up, (counts.get(up) ?? 0) + 1);
    }
    const rules = (key: string) => counts.get(key) ?? 0;
    // A function whose first key is no module still has a place to be seen.
    const stray = functions.filter((f) => kinds.get(top(f.key)) !== "module");
    return { kinds, modules, functions, rules, stray };
  }, [items, nodes]);

  if (kb.error || docs.error) return <Loading error={kb.error ?? docs.error} />;
  if (!kb.data || !docs.data) return <Loading rows={6} />;

  const approved = docs.data.filter((d) => d.status === "approved");
  const whole = approved.filter(wholeKnowledge); // made from the whole knowledge
  const placed = new Map(approved.map((d) => [d.id, attachKeys(d, tree.kinds)] as const));
  const docsAt = (key: string) => approved.filter((d) => placed.get(d.id)?.includes(key));
  // As Sinh tài liệu and the API count it: a document made for one rule hangs at its function
  // but does not cover the function.
  const covers = (d: DocBrief, fn: KbItem) => isAbout(d, fn.key);
  /** Made for items the knowledge no longer has, or has outside its tree: listed last. */
  const adrift = approved.filter((d) => !d.imported && d.scope.length > 0 && !placed.get(d.id)?.length);
  const loose = approved.filter((d) => unplaced(d, placed.get(d.id) ?? []));
  const term = q.trim().toLowerCase();
  const okType = (d: DocBrief) => type === "all" || d.kind === type;
  const docMatch = (d: DocBrief) => okType(d) && (!term || d.title.toLowerCase().includes(term));
  const fnMatch = (f: KbItem) => !term || f.title.toLowerCase().includes(term);
  const srcMatch = (s: ApprovedSource) => type === "all" && (!term || s.name.toLowerCase().includes(term));
  const waiting = (sources.data ?? []).filter(srcMatch);
  const srcAt = (key: string) => waiting.filter((s) => s.key === key);
  // Before the tree is read nothing is known to hang nowhere.
  const srcLoose = places.data ? waiting.filter((s) => !s.key || !tree.kinds.has(s.key)) : [];
  // Uploaded and hung at a module: documents of the library, standing for no function (38 §12).
  const atModule = approved.filter((d) => d.imported && d.scope.length > 0 && d.scope.every((k) => tree.kinds.get(k) === "module")).length;
  const withDoc = tree.functions.filter((f) => approved.some((d) => covers(d, f))).length;
  const count = (k: DocKind | "all") => approved.filter((d) => k === "all" || d.kind === k).length;
  const isOpen = (key: string) => Boolean(term) || !folded.has(key);
  const fold = (key: string) =>
    setFolded((now) => {
      const next = new Set(now);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  function docRow(d: DocBrief, level: number) {
    const many = placed.get(d.id)?.length ?? 0;
    return (
      <li key={`d${d.id}-${level}`} className={`lib-row lib-doc${picked === d.id ? " picked" : ""}`}>
        <button type="button" className="lib-main" style={{ paddingLeft: level * 20 + 28 }} onClick={() => setPicked(d.id)}>
          <Icon name={ICON[d.kind]} size={16} />
          <span className="lib-doc-text">
            <span className="lib-doc-title">{d.title}</span>
            <span className="small muted">
              {DOC_KIND[d.kind]}
              {d.imported ? " · tải lên" : ""}
              {d.base_version ? ` · kho v${d.base_version}` : ""}
              {d.approved_by ? ` · duyệt bởi ${d.approved_by}` : ""}
              {d.approved_at ? ` · ${dateTime(d.approved_at)}` : ""}
              {many > 1 ? ` · gộp ${many} mục` : ""}
              {d.cases !== null ? ` · ${d.cases} test case${d.suite_id ? " · đã vào Testcase" : " · chưa vào Testcase"}` : ""}
              {d.files !== null ? ` · ${d.files} file${d.mr_url ? " · đã có MR" : ""}` : ""}
            </span>
          </span>
        </button>
        <span className="lib-side">
          {d.stale && (
            <Pill tone="warn" title={`Mục đã đổi: ${d.stale_keys.join(", ")}`}>
              Cần sinh lại
            </Pill>
          )}
          <Pill tone="good">Đã duyệt</Pill>
        </span>
      </li>
    );
  }

  function sourceRow(s: ApprovedSource, level: number) {
    return (
      <li key={`s${s.id}`} className="lib-row lib-doc">
        <span className="lib-main" style={{ paddingLeft: level * 20 + 28 }}>
          <Icon name="file" size={16} />
          <span className="lib-doc-text">
            <span className="lib-doc-title">{s.name}</span>
            <span className="small muted">Nguồn đã duyệt vào kho nghiệp vụ{s.kb_version ? ` v${s.kb_version}` : ""} · chưa là tài liệu</span>
          </span>
        </span>
        <span className="lib-side">
          {mayDraft && (
            <button type="button" className="ghost sm" onClick={() => setAdding(s)}>
              Thêm vào kho tài liệu
            </button>
          )}
        </span>
      </li>
    );
  }

  const rows: React.ReactNode[] = [];
  const wholeShown = whole.filter(docMatch);
  if (wholeShown.length) {
    rows.push(
      <li key="whole" className="lib-row">
        <span className="lib-main">
          <Pill tone="primary">Toàn bộ kho</Pill>
          <span className="small muted">{wholeShown.length} tài liệu sinh từ mọi module</span>
        </span>
      </li>,
      ...wholeShown.map((d) => docRow(d, 0)),
    );
  }
  const OTHER = "~other";
  const groups = [...tree.modules.map((m) => ({ key: m.key, title: m.title, real: true })), ...(tree.stray.length ? [{ key: OTHER, title: "Chức năng ngoài module", real: false }] : [])];
  for (const m of groups) {
    const fns = m.real ? tree.functions.filter((f) => top(f.key) === m.key) : tree.stray;
    const mDocs = docsAt(m.key).filter(docMatch);
    const blocks = fns
      .map((f) => ({ f, ds: term && fnMatch(f) ? docsAt(f.key).filter(okType) : docsAt(f.key).filter(docMatch) }))
      .filter(({ f, ds }) => ds.length > 0 || srcAt(f.key).length > 0 || (!hideEmpty && (type === "all" ? fnMatch(f) : !term)));
    if (!mDocs.length && !srcAt(m.key).length && !blocks.length && (hideEmpty || term)) continue;
    const total = new Set([...mDocs, ...blocks.flatMap((b) => b.ds)].map((d) => d.id)).size;
    const open = isOpen(m.key);
    rows.push(
      <li key={m.key} className="lib-row">
        <button type="button" className="lib-main" aria-expanded={open} onClick={() => fold(m.key)}>
          <span className="lib-fold" aria-hidden>
            {open ? "▾" : "▸"}
          </span>
          {m.real && <Pill tone="primary">Module</Pill>}
          <strong>{m.title}</strong>
          <span className="small muted">
            {fns.length} chức năng · {total} tài liệu
          </span>
        </button>
      </li>,
    );
    if (!open) continue;
    mDocs.forEach((d) => rows.push(docRow(d, 1)));
    srcAt(m.key).forEach((s) => rows.push(sourceRow(s, 1)));
    for (const { f, ds } of blocks) {
      const fOpen = Boolean(term) || type !== "all" || !folded.has(f.key);
      rows.push(
        <li key={f.key} className="lib-row">
          <button type="button" className="lib-main" style={{ paddingLeft: 28 }} aria-expanded={ds.length ? fOpen : undefined} onClick={() => fold(f.key)}>
            <span className="lib-fold" aria-hidden>
              {ds.length ? (fOpen ? "▾" : "▸") : ""}
            </span>
            <Pill>Chức năng</Pill>
            <span>{f.title}</span>
            <span className="small muted">
              {tree.rules(f.key)} quy tắc · {ds.length ? `${ds.length} tài liệu` : "chưa có tài liệu đã duyệt"}
            </span>
          </button>
          <span className="lib-side">
            {ADDABLE.map((k) =>
              approved.some((d) => d.kind === k && covers(d, f)) ? (
                <Pill key={k} tone="good" title={`Đã có ${DOC_KIND[k]} được duyệt`}>
                  {SHORT[k]}
                </Pill>
              ) : studioHolds(project, generateRight(k)) ? (
                <button key={k} type="button" className="ghost sm lib-add" title={`Chưa có ${DOC_KIND[k]} – bấm để sinh`} aria-label={`Sinh ${DOC_KIND[k]} cho ${f.title}`} onClick={() => onGenerate(k, f.key)}>
                  ＋{SHORT[k]}
                </button>
              ) : null,
            )}
          </span>
        </li>,
      );
      if (fOpen) ds.forEach((d) => rows.push(docRow(d, 2)));
      if (fOpen) srcAt(f.key).forEach((s) => rows.push(sourceRow(s, 2)));
    }
  }

  const adriftShown = adrift.filter(docMatch);
  if (adriftShown.length) {
    rows.push(
      <li key="adrift" className="lib-row">
        <span className="lib-main">
          <Pill tone="warn">Mục không còn trong kho</Pill>
          <span className="small muted">{adriftShown.length} tài liệu sinh từ mục đã đổi tên, đã xoá hoặc nằm ngoài cây</span>
        </span>
      </li>,
      ...adriftShown.map((d) => docRow(d, 0)),
    );
  }

  const looseShown = places.data || places.error ? loose.filter(docMatch) : [];
  if (looseShown.length || srcLoose.length) {
    rows.push(
      <li key="loose" className="lib-row">
        <span className="lib-main">
          <Pill tone="warn">Chưa phân loại</Pill>
          <span className="small muted">{looseShown.length + srcLoose.length} tài liệu chưa gán chức năng</span>
        </span>
      </li>,
      ...looseShown.map((d) => docRow(d, 0)),
      ...srcLoose.map((s) => sourceRow(s, 0)),
    );
  }

  const chosen = approved.find((d) => d.id === picked);
  return (
    <>
      <div className="lib-bar card">
        <Icon name="book" size={18} />
        <div className="lib-bar-text">
          <span>
            <strong>Kho tài liệu đã duyệt</strong>{" "}
            <span className="muted">
              {kb.data.version
                ? `— kho nghiệp vụ v${kb.data.version}${kb.data.created_by ? ` · ${kb.data.created_by}` : ""}${kb.data.created_at ? ` cập nhật lúc ${dateTime(kb.data.created_at)}` : ""}`
                : "— chưa có kho"}
            </span>
          </span>
          <span className="small muted">
            {approved.length} tài liệu đã duyệt · {withDoc}/{tree.functions.length} chức năng có tài liệu · {tree.modules.length} module
            {atModule > 0 && ` · ${atModule} tài liệu cấp module (không tính là phủ từng chức năng)`}
          </span>
        </div>
        <button type="button" className="ghost sm" onClick={onHistory}>
          <Icon name="history" size={14} /> Lịch sử phiên bản
        </button>
      </div>

      <Message text={said} onClose={() => setSaid(null)} />
      {(sources.error || places.error) && (
        <Alert tone="warning">
          Chưa đọc được hết cây chức năng và nguồn đã duyệt.{" "}
          <button
            type="button"
            className="link-btn"
            onClick={() => {
              void sources.mutate();
              void places.mutate();
            }}
          >
            Thử lại
          </button>
        </Alert>
      )}
      {adding && (
        <RegisterDocument
          projectId={project.id}
          source={adding}
          at={adding.key}
          onClose={() => setAdding(null)}
          onDone={(d) => {
            setAdding(null);
            setSaid(d.status === "review" ? "Đã gửi duyệt; tài liệu hiện ở đây khi được duyệt." : "Đã lưu nháp ở tab Sinh tài liệu.");
            void sources.mutate();
            void docs.mutate();
          }}
        />
      )}
      {addingAll && (
        <RegisterMany
          sources={addingAll}
          onClose={() => setAddingAll(null)}
          onDone={(sent, failed) => {
            setAddingAll(null);
            setSaid(`Đã gửi duyệt ${sent} tài liệu; chúng hiện ở đây khi được duyệt.${failed.length ? ` Chưa thêm được: ${failed.join("; ")}` : ""}`);
            void sources.mutate();
            void docs.mutate();
          }}
        />
      )}
      {mayDraft && (sources.data?.length ?? 0) > 1 && (
        <Alert tone="info">
          {sources.data?.length} file đã duyệt vào kho nghiệp vụ nhưng chưa là tài liệu của kho này.{" "}
          <button type="button" className="link-btn" onClick={() => setAddingAll(sources.data ?? [])}>
            Thêm tất cả vào kho tài liệu
          </button>
        </Alert>
      )}
      {placing && (
        <PlaceDocument
          projectId={project.id}
          doc={placing}
          onClose={() => setPlacing(null)}
          onDone={() => {
            setPlacing(null);
            void docs.mutate();
          }}
        />
      )}
      <div className="lib-grid">
        <Card collapsible={false}>
          <div className="lib-tools">
            <input type="search" value={q} placeholder="Tìm tài liệu hoặc chức năng…" aria-label="Tìm tài liệu hoặc chức năng" onChange={(e) => setQ(e.target.value)} />
            <div className="filter-chips">
              {(["all", ...KINDS] as const)
                .filter((k) => k !== "automation" || count(k) > 0)
                .map((k) => (
                  <button
                    key={k}
                    type="button"
                    className={`fchip${type === k ? " active" : ""}`}
                    aria-pressed={type === k}
                    onClick={() => {
                      setType(k);
                      setPicked(null);
                    }}
                  >
                    {k === "all" ? "Tất cả" : DOC_KIND[k]} <span className="n">{count(k)}</span>
                  </button>
                ))}
            </div>
          </div>
          <div className="lib-tools">
            <label className="inline-check small">
              <input type="checkbox" checked={hideEmpty} onChange={(e) => setHideEmpty(e.target.checked)} /> Ẩn chức năng chưa có tài liệu
            </label>
            <span className="row-actions">
              <button type="button" className="ghost sm" onClick={() => setFolded(new Set())}>
                Mở hết
              </button>
              <button type="button" className="ghost sm" onClick={() => setFolded(new Set([...tree.modules, ...tree.functions].map((i) => i.key)))}>
                Thu gọn
              </button>
            </span>
          </div>
          <div className="lib-head small muted">
            <span>Module / Chức năng / Tài liệu</span>
            <span>Đã có (bấm ＋ để sinh)</span>
          </div>
          {tree.functions.length === 0 && tree.modules.length === 0 && !approved.length ? (
            <EmptyKnowledge project={project}>Thêm nguồn và duyệt vào kho; tài liệu đã duyệt sẽ hiện theo từng chức năng ở đây.</EmptyKnowledge>
          ) : rows.length ? (
            <ul className="lib-tree">{rows}</ul>
          ) : (
            <p className="muted small lib-none">Không có tài liệu phù hợp bộ lọc.</p>
          )}
          {docs.data.length >= 100 && <p className="small muted">Chỉ xét 100 tài liệu đã duyệt mới nhất của dự án.</p>}
        </Card>

        <Card collapsible={false} className="lib-aside">
          {chosen ? (
            <div className="stack">
              <div className="lib-aside-head">
                <div>
                  <span className="small muted">{DOC_KIND[chosen.kind]}</span>
                  <h3>{chosen.title}</h3>
                  <div className="small muted">
                    {chosen.imported ? "Tải lên · " : chosen.base_version ? `Kho v${chosen.base_version} · ` : ""}
                    duyệt bởi {chosen.approved_by ?? "—"}
                    {chosen.approved_at ? ` · ${dateTime(chosen.approved_at)}` : ""}
                  </div>
                </div>
                <button type="button" className="ghost sm" aria-label="Đóng xem nhanh" onClick={() => setPicked(null)}>
                  <Icon name="close" size={14} />
                </button>
              </div>
              <div className="lib-preview">
                {detail.error ? (
                  <Alert tone="error">Không tải được tài liệu: {detail.error.message}</Alert>
                ) : !detail.data || detail.data.id !== chosen.id ? (
                  <Loading rows={4} />
                ) : detail.data.upload ? (
                  <OriginalText versionId={detail.data.upload.version_id} instead={detail.data.body ?? ""} />
                ) : detail.data.body ? (
                  <DocMarkdown text={detail.data.body} />
                ) : detail.data.result?.cases?.length ? (
                  <ol className="small">
                    {detail.data.result.cases.map((c) => (
                      <li key={c.id}>
                        {c.title} <span className="muted">· {c.steps.length} bước</span>
                      </li>
                    ))}
                  </ol>
                ) : detail.data.result?.files?.length ? (
                  <ul className="small mono">
                    {detail.data.result.files.map((f) => (
                      <li key={f.path}>{f.path}</li>
                    ))}
                  </ul>
                ) : (
                  <p className="small muted">Tài liệu không có nội dung xem nhanh.</p>
                )}
              </div>
              <div className="row-actions">
                <button type="button" className="primary ink sm" onClick={() => onOpen(chosen.id)}>
                  <Icon name="expand" size={14} /> Mở đầy đủ
                </button>
                {chosen.imported && mayPlace && (
                  <button type="button" className="sm" onClick={() => setPlacing(chosen)}>
                    Gán chức năng
                  </button>
                )}
                {!chosen.imported && EXPORTS[chosen.kind].map((f) => (
                  <a key={f} className="button sm" href={`/api/v1/docstudio/docs/${chosen.id}/export?format=${f}`}>
                    <Icon name="download" size={14} /> {f.toUpperCase()}
                  </a>
                ))}
                {chosen.suite_id && (
                  <a className="button sm" href={`/testcases?suite=${chosen.suite_id}`}>
                    <Icon name="external" size={14} /> Mở trong Testcase
                  </a>
                )}
              </div>
            </div>
          ) : (
            <div className="stack">
              <div>
                <h3>Tổng quan</h3>
                <p className="small muted">Chọn một tài liệu ở cây bên trái để xem nhanh. Bấm nhãn ＋ trên từng chức năng để sinh loại tài liệu còn thiếu.</p>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Loại</th>
                      <th>Tài liệu</th>
                      <th>Chức năng đã phủ</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ADDABLE.map((k) => {
                      const covered = tree.functions.filter((f) => approved.some((d) => d.kind === k && covers(d, f))).length;
                      const all = tree.functions.length;
                      const pct = all ? Math.round((covered * 100) / all) : 0;
                      return (
                        <tr key={k}>
                          <td>
                            <button type="button" className="ghost sm" title={`Chỉ xem ${DOC_KIND[k]}`} onClick={() => setType(k)}>
                              <Icon name={ICON[k]} size={14} /> {DOC_KIND[k]}
                            </button>
                          </td>
                          <td>{count(k)}</td>
                          <td>
                            {covered}/{all}
                            <div className="ci-progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} aria-label={`${DOC_KIND[k]}: chức năng đã phủ`}>
                              <span style={{ width: `${pct}%` }} />
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <p className="small muted">
                Chỉ hiển thị tài liệu ở trạng thái <strong>Đã duyệt</strong>. Bản nháp nằm ở tab Sinh tài liệu.
              </p>
            </div>
          )}
        </Card>
      </div>
    </>
  );
}
