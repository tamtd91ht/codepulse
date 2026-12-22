"use client";

/**
 * DocStudio (docs/specs/35): the dự án's business knowledge (versions, compare, rollback),
 * imports reviewed item by item, BRD / SRS / test cases / automation scripts generated from it,
 * traceability, and the admin's templates and automation repos.
 */

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { mutate as mutateGlobal } from "swr";

import { DocMarkdown } from "@/components/DocMarkdown";
import { Icon, IconButton } from "@/components/icons";
import { Alert, Card, Drawer, EmptyState, Loading, Message, PageHeader, Pill, Segmented } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";
import {
  CATEGORY,
  DOC_KIND,
  DOC_STATUS,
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
  generateRight,
  studioHolds,
} from "@/lib/docstudio";
import { dateTime } from "@/lib/format";

type Tab = "kb" | "imports" | "docs" | "trace" | "config";

const errorText = (e: unknown) => `Lỗi: ${e instanceof ApiError ? e.message : String(e)}`;
/** Poll while something runs; module-level so SWR does not restart its timer on each render. */
const pollImports = (latest?: ImportBrief[]) => (latest?.some((i) => i.running) ? 4000 : 0);
const pollImport = (latest?: ImportDetail) => (latest?.running ? 3000 : 0);
const pollDocs = (latest?: DocBrief[]) => (latest?.some((d) => d.running) ? 4000 : 0);
const pollDoc = (latest?: DocDetail) => (latest?.running ? 4000 : 0);
/** After the knowledge moves to a new version, the dự án list shows it. */
const refreshProjects = () => mutateGlobal("/docstudio/projects");
const SOURCE_CHARS = 60_000; // one source, as the server takes it (synthesis.SOURCE_CHARS)
const MAX_SOURCES = 5;
const MAX_IMAGES = 5; // screenshots, counted apart from the other sources (as the server does)
const IMAGE_MAX_MB = 5;
const isImage = (f: File) => f.type.startsWith("image/") || /\.(png|jpe?g|webp|gif)$/i.test(f.name);
const sizeText = (bytes: number) => (bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`);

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
  const linkedProject = Number(params.get("project")) || null;
  const linkedDoc = Number(params.get("doc")) || null;
  const linkedItem = params.get("item");
  const projects = useApi<StudioProjects>("/docstudio/projects");
  const [projectId, setProjectId] = useState<number | null>(linkedProject);
  const [tab, setTab] = useState<Tab>(linkedDoc ? "docs" : "kb");
  const list = projects.data?.projects ?? [];
  useEffect(() => {
    // The first dự án when none is chosen, or when the chosen one is no longer listed.
    if (list.length && !list.some((p) => p.id === projectId)) setProjectId(list[0].id);
  }, [projectId, list]);
  const project = list.find((p) => p.id === projectId) ?? null;
  const tabs: { value: Tab; label: string }[] = [
    { value: "kb", label: "Kho nghiệp vụ" },
    { value: "imports", label: "Import" },
    { value: "docs", label: "Tài liệu" },
    { value: "trace", label: "Truy vết" },
    ...(projects.data?.can_config ? [{ value: "config" as Tab, label: "Cấu hình" }] : []),
  ];

  return (
    <>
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
          <div className="toolbar">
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
            {tab === "kb" && <KbTab project={project} initialItem={project.id === linkedProject ? linkedItem : null} />}
            {tab === "imports" && <ImportsTab project={project} />}
            {tab === "docs" && <DocsTab project={project} initialDoc={project.id === linkedProject ? linkedDoc : null} />}
            {tab === "trace" && <TraceTab project={project} />}
            {tab === "config" && <ConfigTab project={project} />}
          </div>
        </>
      )}
    </>
  );
}

/* ---------------- Kho nghiệp vụ ---------------- */

function ItemTree({ items, searching }: { items: KbItem[]; searching: boolean }) {
  if (!items.length) return <p className="muted small">{searching ? "Không có mục khớp." : "Kho trống."}</p>;
  return (
    <ul className="studio-tree">
      {treeOrder(items).map((item) => (
        <li key={item.key} style={{ paddingLeft: depth(item.key) * 20 }}>
          <details>
            <summary>
              <Pill tone={item.kind === "rule" ? "primary" : undefined}>{KIND_LABEL[item.kind]}</Pill>{" "}
              {item.code && <strong>{item.code} · </strong>}
              {item.title} <span className="mono small muted">{item.key}</span>
            </summary>
            {item.body && <div className="studio-body">{item.body}</div>}
            {(item.source.name || item.source.where) && (
              <div className="small muted">
                Nguồn: {item.source.name}
                {item.source.where ? ` · ${item.source.where}` : ""}
              </div>
            )}
          </details>
        </li>
      ))}
    </ul>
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

  async function rollback(version: number) {
    if (!window.confirm(`Quay kho về phiên bản ${version}? Một phiên bản mới sẽ được tạo, lịch sử giữ nguyên.`)) return;
    setBusy(true);
    try {
      const out = await api.post<KbVersion>(`/docstudio/${project.id}/kb/rollback`, { version });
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
    <div className="grid two">
      <Card
        title={kb.data?.version ? `Phiên bản ${kb.data.version}${kb.data.version === kb.data.current ? " (hiện hành)" : ""}` : "Kho nghiệp vụ"}
        subtitle={kb.data?.note ?? undefined}
        actions={<input type="search" placeholder="Tìm mục" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Tìm mục nghiệp vụ" />}
        collapsible={false}
      >
        <Message text={message} onClose={() => setMessage(null)} />
        {kb.error || !kb.data ? (
          <Loading error={kb.error} rows={6} />
        ) : kb.data.items.length === 0 ? (
          <EmptyState icon="book" title="Kho nghiệp vụ trống">
            Vào mục Import, đưa tài liệu nghiệp vụ (BRD, đặc tả, biên bản) để AI tách mục; mục chỉ vào kho khi được duyệt.
          </EmptyState>
        ) : (
          <ItemTree items={items} searching={!!q.trim()} />
        )}
      </Card>
      <Card title="Lịch sử phiên bản" collapsible={false}>
        {versions.error || !versions.data ? (
          <Loading error={versions.error} />
        ) : versions.data.length === 0 ? (
          <p className="muted small">Chưa có phiên bản nào.</p>
        ) : (
          <div className="table-wrap">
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
                        <div className="studio-body muted">{c.before?.body}</div>
                        <div className="studio-body">{c.after?.body}</div>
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

interface Source {
  name: string;
  kind: string;
  size: number;
  text: string;
  truncated: boolean;
}

function NewImport({ project, onMade }: { project: StudioProject; onMade: (id: number) => void }) {
  const [files, setFiles] = useState<Source[]>([]);
  const [shots, setShots] = useState<Shot[]>([]);
  const [urls, setUrls] = useState("");
  const [paste, setPaste] = useState("");
  const [instruction, setInstruction] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const urlList = urls
    .split(/\s+/)
    .map((u) => u.trim())
    .filter(Boolean);
  const count = files.length + urlList.length + (paste.trim() ? 1 : 0);

  // Previews are local blob URLs: freed when the form goes away.
  const previews = useRef<string[]>([]);
  useEffect(() => () => previews.current.forEach((u) => URL.revokeObjectURL(u)), []);
  const free = (url: string) => {
    URL.revokeObjectURL(url);
    previews.current = previews.current.filter((u) => u !== url);
  };
  // The latest count, for uploads started before the previous ones are listed.
  const shotCount = useRef(0);
  shotCount.current = shots.length;

  /** Screenshots go to the image store, other files are read to text on the server. */
  async function addFiles(picked: File[]) {
    if (!picked.length) return;
    setBusy(true);
    setMessage(null);
    const notes: string[] = [];
    const images = picked.filter(isImage);
    const room = Math.max(0, MAX_IMAGES - shotCount.current);
    if (images.length > room) notes.push(`Tối đa ${MAX_IMAGES} ảnh mỗi lần: bỏ qua ${images.length - room} ảnh.`);
    for (const f of images.slice(0, room)) {
      if (f.size > IMAGE_MAX_MB * 1024 * 1024) {
        notes.push(`${f.name}: ảnh lớn hơn ${IMAGE_MAX_MB} MB.`);
        continue;
      }
      try {
        // A pasted screenshot has no useful name ("image.png"): the server names it.
        const name = /^image\.\w+$/i.test(f.name) ? "" : f.name;
        const out = await api.postRaw<{ id: number; name: string; size: number }>(
          `/docstudio/${project.id}/images?filename=${encodeURIComponent(name)}`,
          f,
        );
        const preview = URL.createObjectURL(f);
        previews.current.push(preview);
        shotCount.current += 1;
        setShots((prev) => [...prev, { id: out.id, name: out.name, size: out.size, preview }]);
      } catch (e) {
        notes.push(`${f.name}: ${errorText(e)}`);
      }
    }
    const others = picked.filter((f) => !isImage(f));
    const left = Math.max(0, MAX_SOURCES - count);
    if (others.length > left) notes.push(`Tối đa ${MAX_SOURCES} nguồn mỗi lần: bỏ qua ${others.length - left} file.`);
    for (const f of others.slice(0, left)) {
      try {
        const out = await api.postRaw<Source>(`/docstudio/${project.id}/extract?filename=${encodeURIComponent(f.name)}`, f);
        setFiles((prev) => [...prev, { ...out, name: out.name.slice(0, 200) }]);
      } catch (e) {
        notes.push(`${f.name}: ${errorText(e)}`);
      }
    }
    setBusy(false);
    if (notes.length) setMessage(notes.join(" "));
  }

  async function dropShot(id: number) {
    const gone = shots.find((x) => x.id === id);
    if (gone) free(gone.preview);
    setShots((prev) => prev.filter((x) => x.id !== id));
    try {
      await api.delete(`/docstudio/images/${id}`);
    } catch {
      /* already gone: unsent screenshots are cleaned up after a day anyway */
    }
  }

  function onPaste(e: React.ClipboardEvent) {
    const images = Array.from(e.clipboardData.files).filter(isImage);
    if (!images.length) return; // text goes where it was typed
    e.preventDefault();
    if (busy) {
      setMessage("Đợi ảnh trước tải xong rồi dán tiếp.");
      return;
    }
    void addFiles(images);
  }

  function onDrop(e: React.DragEvent) {
    if (!e.dataTransfer.files.length) return;
    e.preventDefault();
    if (!busy) void addFiles(Array.from(e.dataTransfer.files));
  }

  async function start() {
    setBusy(true);
    setMessage(null);
    const sources = [...files];
    if (paste.trim()) sources.push({ name: "Văn bản dán", kind: "paste", size: paste.length, text: paste.trim().slice(0, SOURCE_CHARS), truncated: false });
    try {
      const out = await api.post<ImportDetail>(`/docstudio/${project.id}/imports`, {
        files: sources,
        urls: urlList,
        image_ids: shots.map((x) => x.id),
        instruction: instruction.trim() || null,
      });
      setFiles([]);
      shots.forEach((x) => free(x.preview));
      setShots([]);
      setUrls("");
      setPaste("");
      setInstruction("");
      onMade(out.id);
    } catch (e) {
      setMessage(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const empty = count === 0 && shots.length === 0;
  const tooMany = count > MAX_SOURCES;
  return (
    <Card
      title="Import nghiệp vụ mới"
      subtitle="Tối đa 5 nguồn (file docx, pdf, xlsx, md, txt; link; văn bản dán) và 5 ảnh chụp màn hình."
      id="studio-new-import"
    >
      <div className="stack" onPaste={onPaste} onDragOver={(e) => e.preventDefault()} onDrop={onDrop}>
        <Message text={message} onClose={() => setMessage(null)} />
        <label className="adm-field">
          <span className="small muted">File hoặc ảnh chụp (có thể kéo thả, hoặc dán ảnh bằng Ctrl+V vào khung này)</span>
          <input
            type="file"
            multiple
            disabled={busy || (count >= MAX_SOURCES && shots.length >= MAX_IMAGES)}
            onChange={(e) => {
              const input = e.target;
              void addFiles(Array.from(input.files ?? [])).finally(() => {
                input.value = ""; // the same file can be chosen again after removing it
              });
            }}
          />
        </label>
        {shots.length > 0 && (
          <ul className="docs-src-shots" aria-label="Ảnh chụp màn hình nguồn">
            {shots.map((x) => (
              <li key={x.id}>
                {/* eslint-disable-next-line @next/next/no-img-element -- a local preview (blob URL) */}
                <img src={x.preview} alt={x.name} />
                <span className="small docs-src-shot-name" title={x.name}>
                  {x.name}
                </span>
                <span className="small muted">{sizeText(x.size)}</span>
                <IconButton icon="close" label={`Bỏ ${x.name}`} size={14} onClick={() => void dropShot(x.id)} disabled={busy} />
              </li>
            ))}
          </ul>
        )}
        {files.length > 0 && (
          <ul className="small">
            {files.map((f, i) => (
              <li key={`${f.name}-${i}`}>
                <Icon name="file" size={12} /> {f.name} ({f.text.length.toLocaleString("vi-VN")} ký tự{f.truncated ? ", đã cắt bớt" : ""}){" "}
                <IconButton icon="close" label={`Bỏ ${f.name}`} size={12} onClick={() => setFiles(files.filter((_, j) => j !== i))} />
              </li>
            ))}
          </ul>
        )}
        <label className="adm-field">
          <span className="small muted">Link (mỗi dòng một link: wiki, GitLab, trang công khai)</span>
          <textarea rows={2} value={urls} onChange={(e) => setUrls(e.target.value)} />
        </label>
        <label className="adm-field">
          <span className="small muted">Văn bản dán (biên bản họp, mô tả nghiệp vụ…)</span>
          <textarea rows={4} value={paste} maxLength={SOURCE_CHARS} onChange={(e) => setPaste(e.target.value)} />
        </label>
        <label className="adm-field">
          <span className="small muted">Ghi chú cho AI (tuỳ chọn)</span>
          <input value={instruction} maxLength={1000} onChange={(e) => setInstruction(e.target.value)} placeholder="Vd. chỉ lấy module Thanh toán" />
        </label>
        <div>
          <button type="button" className="primary" disabled={busy || empty || tooMany} onClick={start}>
            {busy ? "Đang gửi…" : "Bắt đầu import"}
          </button>
          {tooMany && <span className="small muted"> Tối đa {MAX_SOURCES} nguồn (file, link, văn bản dán) mỗi lần.</span>}
        </div>
      </div>
    </Card>
  );
}

function ImportsTab({ project }: { project: StudioProject }) {
  const list = useApi<ImportBrief[]>(`/docstudio/${project.id}/imports`, { refreshInterval: pollImports });
  const [open, setOpen] = useState<number | null>(null);
  return (
    <>
      {project.can_use && (
        <NewImport
          project={project}
          onMade={(id) => {
            setOpen(id);
            list.mutate();
          }}
        />
      )}
      <Card title="Các lần import" collapsible={false}>
        {list.error || !list.data ? (
          <Loading error={list.error} />
        ) : list.data.length === 0 ? (
          <EmptyState icon="upload" title="Chưa có lần import nào">
            {project.can_use ? "Thêm nguồn ở trên để bắt đầu." : "Người có quyền DocStudio sẽ import nghiệp vụ ở đây."}
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>#</th>
                  <th>Trạng thái</th>
                  <th>Nội dung</th>
                  <th>Mục</th>
                  <th>Người gửi</th>
                </tr>
              </thead>
              <tbody>
                {list.data.map((i) => (
                  <tr key={i.id} className="clickable" onClick={() => setOpen(i.id)}>
                    <td>
                      <button type="button" className="ghost sm" onClick={() => setOpen(i.id)}>
                        #{i.id}
                      </button>
                    </td>
                    <td>
                      <Pill tone={IMPORT_STATUS[i.status]?.tone}>{IMPORT_STATUS[i.status]?.text ?? i.status}</Pill>
                      {i.applied_version && <span className="small muted"> → v{i.applied_version}</span>}
                    </td>
                    <td className="small">
                      {i.summary ?? i.sources.map((s) => s.name ?? s.url).join(", ")}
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
      {open !== null && <ImportDrawer key={open} id={open} project={project} onClose={() => setOpen(null)} onChanged={() => list.mutate()} />}
    </>
  );
}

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

  async function act(path: string, body?: unknown, done?: string) {
    setBusy(true);
    try {
      const out = await api.post<ImportDetail>(`/docstudio/imports/${id}/${path}`, body);
      await row.mutate(out, { revalidate: false });
      onChanged();
      if (path === "approve") void refreshProjects();
      if (done) setMessage(done);
    } catch (e) {
      setMessage(errorText(e));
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
                Duyệt vào kho
              </button>
            )}
            {data.can_decide && (
              <button type="button" className="sm" disabled={busy} onClick={() => act("return", { note: note.trim() || null }, "Đã trả lại người import.")}>
                Trả lại
              </button>
            )}
            {project.can_use && (data.status === "failed" || (!data.running && ["queued", "fetching", "writing"].includes(data.status))) && (
              <button type="button" className="sm" disabled={busy} onClick={() => act("retry")}>
                Chạy lại
              </button>
            )}
            {(project.can_use || project.can_approve) && !["applied", "discarded"].includes(data.status) && (
              <button type="button" className="ghost sm" disabled={busy} onClick={() => act("discard", undefined, "Đã bỏ import.")}>
                Bỏ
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
            <span className="small muted">
              Dựa trên kho v{data.base_version ?? 0}
              {data.current_version !== data.base_version ? ` · kho hiện là v${data.current_version ?? 0} (nhãn được tính lại khi duyệt)` : ""}
            </span>
          </div>
          {data.running && <Loading>AI đang đọc nguồn và tách mục nghiệp vụ…</Loading>}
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
          {data.items.length > 0 && (
            <>
              <div className="toolbar">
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
                    <button type="button" className="ghost sm" disabled={busy} onClick={() => choose(shown.map((i) => ({ id: i.id, decision: "approve" })))}>
                      Chọn hết
                    </button>
                    <button type="button" className="ghost sm" disabled={busy} onClick={() => choose(shown.map((i) => ({ id: i.id, decision: "skip" })))}>
                      Bỏ qua hết
                    </button>
                  </>
                )}
              </div>
              {shown.map((item) => (
                <ProposalRow key={item.id} item={item} editable={data.can_edit} busy={busy} onChoose={(c) => choose([{ id: item.id, ...c }])} />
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
  editable,
  busy,
  onChoose,
}: {
  item: Proposal;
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
      {item.reason && <div className="small muted">AI: {item.reason}</div>}
      <div className={item.existing ? "grid two" : undefined}>
        {item.existing && (
          <div>
            <div className="small muted">Mục trong kho</div>
            <div className="studio-body muted">{item.existing.body}</div>
          </div>
        )}
        <div>
          {item.existing && <div className="small muted">Bản mới</div>}
          <div className="studio-body">{item.body}</div>
          {item.source.name && (
            <div className="small muted">
              Nguồn: {item.source.name}
              {item.source.where ? ` · ${item.source.where}` : ""}
            </div>
          )}
        </div>
      </div>
      {item.label === "conflict" && (
        <div className="stack">
          {editable ? (
            <Segmented
              label="Xử lý mâu thuẫn"
              value={item.resolution ?? ("" as Resolution)}
              onChange={(r) => onChoose({ resolution: r, ...(r === "edited" ? { body } : {}) })}
              options={(Object.keys(RESOLUTION) as Resolution[]).map((r) => ({ value: r, label: RESOLUTION[r] }))}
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

function NewDoc({ project, docs, onMade }: { project: StudioProject; docs: DocBrief[]; onMade: (id: number) => void }) {
  const kb = useApi<Kb>(`/docstudio/${project.id}/kb`);
  const targets = useApi<Target[]>(`/docstudio/targets?business_project_id=${project.id}`);
  // docs/specs/21 §18: only the kinds this person may generate.
  const kinds = (Object.keys(DOC_KIND) as DocKind[]).filter((k) => studioHolds(project, generateRight(k)));
  const [kind, setKind] = useState<DocKind>(kinds[0] ?? "brd");
  const [scope, setScope] = useState<string[]>([]);
  const [parent, setParent] = useState<number | null>(null);
  const [target, setTarget] = useState<number | null>(null);
  const [instruction, setInstruction] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const scopes = treeOrder((kb.data?.items ?? []).filter((i) => i.kind !== "rule"));
  const parents = docs.filter((d) =>
    kind === "srs"
      ? d.kind === "brd" && ["draft", "approved"].includes(d.status)
      : kind === "testcases"
        ? ["brd", "srs"].includes(d.kind) && ["draft", "approved"].includes(d.status)
        : kind === "automation"
          ? d.kind === "testcases" && d.status === "approved"
          : false,
  );

  async function make() {
    setBusy(true);
    setMessage(null);
    try {
      const out = await api.post<DocDetail>(`/docstudio/${project.id}/docs`, {
        kind,
        scope,
        parent_id: parent,
        target_id: kind === "automation" ? target : null,
        instruction: instruction.trim() || null,
      });
      setScope([]);
      setInstruction("");
      onMade(out.id);
    } catch (e) {
      setMessage(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Sinh tài liệu" subtitle="Từ kho nghiệp vụ hiện hành; bản sinh ra là nháp, cần người duyệt." id="studio-new-doc">
      <div className="stack">
        <Message text={message} onClose={() => setMessage(null)} />
        {kb.error && <Alert tone="error">Không tải được kho nghiệp vụ: {kb.error.message}</Alert>}
        {targets.error && kind === "automation" && <Alert tone="error">Không tải được repo automation: {targets.error.message}</Alert>}
        <Segmented
          label="Loại tài liệu"
          value={kind}
          onChange={(k) => {
            setKind(k);
            setParent(null);
          }}
          options={kinds.map((k) => ({ value: k, label: DOC_KIND[k] }))}
        />
        {kind !== "automation" && (
          <label className="adm-field">
            <span className="small muted">Phạm vi (module / chức năng; bỏ trống = toàn bộ kho)</span>
            <select
              multiple
              size={Math.min(8, Math.max(3, scopes.length))}
              value={scope}
              onChange={(e) => setScope(Array.from(e.target.selectedOptions).map((o) => o.value))}
            >
              {scopes.map((i) => (
                <option key={i.key} value={i.key}>
                  {"  ".repeat(depth(i.key))}
                  {i.title}
                </option>
              ))}
            </select>
          </label>
        )}
        {kind !== "brd" && (
          <label className="adm-field">
            <span className="small muted">
              {kind === "automation" ? "Bộ test case đã duyệt" : kind === "srs" ? "Từ BRD (tuỳ chọn)" : "Kèm BRD / SRS làm ngữ cảnh (tuỳ chọn)"}
            </span>
            <select value={parent ?? ""} onChange={(e) => setParent(e.target.value ? Number(e.target.value) : null)}>
              <option value="">{kind === "automation" ? "Chọn…" : "Không"}</option>
              {parents.map((d) => (
                <option key={d.id} value={d.id}>
                  #{d.id} {d.title}
                </option>
              ))}
            </select>
          </label>
        )}
        {kind === "automation" && (
          <label className="adm-field">
            <span className="small muted">Repo automation</span>
            <select value={target ?? ""} onChange={(e) => setTarget(e.target.value ? Number(e.target.value) : null)}>
              <option value="">Chọn…</option>
              {(targets.data ?? []).map((t) => (
                <option key={t.id} value={t.id} disabled={!t.usable}>
                  {t.name} · {t.framework_label} · {t.repo}
                  {t.blocked ? ` (${t.blocked})` : ""}
                </option>
              ))}
            </select>
            {targets.data && targets.data.length === 0 && (
              <span className="small muted">Chưa có repo automation; admin cấu hình ở mục Cấu hình.</span>
            )}
          </label>
        )}
        <label className="adm-field">
          <span className="small muted">Yêu cầu thêm (tuỳ chọn)</span>
          <input value={instruction} maxLength={1000} onChange={(e) => setInstruction(e.target.value)} />
        </label>
        <div>
          <button
            type="button"
            className="primary"
            disabled={busy || !kb.data?.items.length || (kind === "automation" && (!parent || !target))}
            onClick={make}
          >
            {busy ? "Đang gửi…" : `Sinh ${DOC_KIND[kind]}`}
          </button>
          {kb.data && !kb.data.items.length && <span className="small muted"> Kho trống: import nghiệp vụ trước.</span>}
        </div>
      </div>
    </Card>
  );
}

function DocsTab({ project, initialDoc }: { project: StudioProject; initialDoc: number | null }) {
  const docs = useApi<DocBrief[]>(`/docstudio/${project.id}/docs`, { refreshInterval: pollDocs });
  const [open, setOpen] = useState<number | null>(initialDoc);
  return (
    <>
      {(studioHolds(project, "docstudio.generate") || studioHolds(project, "docstudio.generate_tests")) && (
        <NewDoc
          project={project}
          docs={docs.data ?? []}
          onMade={(id) => {
            setOpen(id);
            docs.mutate();
          }}
        />
      )}
      <Card title="Tài liệu" collapsible={false}>
        {docs.error || !docs.data ? (
          <Loading error={docs.error} />
        ) : docs.data.length === 0 ? (
          <EmptyState icon="file" title="Chưa có tài liệu nào">
            {project.can_use ? "Chọn loại và phạm vi ở trên để sinh." : "Tài liệu sinh từ kho sẽ hiện ở đây."}
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Tài liệu</th>
                  <th>Trạng thái</th>
                  <th>Kho</th>
                  <th>Người tạo</th>
                </tr>
              </thead>
              <tbody>
                {docs.data.map((d) => (
                  <tr key={d.id} className="clickable" onClick={() => setOpen(d.id)}>
                    <td>
                      <Pill>{DOC_KIND[d.kind]}</Pill>{" "}
                      <button type="button" className="ghost sm" onClick={() => setOpen(d.id)}>
                        {d.title}
                      </button>
                      <div className="small muted">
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
                    </td>
                    <td className="small">{d.base_version ? `v${d.base_version}` : "—"}</td>
                    <td className="small">
                      {d.requested_by ?? "—"}
                      <div className="muted">{dateTime(d.requested_at)}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {open !== null && (
        <DocDrawer key={open} id={open} onClose={() => setOpen(null)} onChanged={() => docs.mutate()} onOpen={setOpen} />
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

function DocDrawer({
  id,
  onClose,
  onChanged,
  onOpen,
}: {
  id: number;
  onClose: () => void;
  onChanged: () => void;
  onOpen: (id: number) => void;
}) {
  const doc = useApi<DocDetail>(`/docstudio/docs/${id}`, { refreshInterval: pollDoc });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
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
      setEditing(null);
      return out;
    }, done);

  const post = (path: string, body?: unknown, done?: string) =>
    run(async () => {
      const out = await api.post<DocDetail>(`/docstudio/docs/${id}/${path}`, body);
      await doc.mutate(out, { revalidate: false });
      return out;
    }, done);

  const exportsFor: Record<DocKind, string[]> = { brd: ["docx", "md"], srs: ["docx", "md"], testcases: ["xlsx", "csv"], automation: [] };
  return (
    <Drawer
      title={d ? `${DOC_KIND[d.kind]}: ${d.title}` : `Tài liệu #${id}`}
      onClose={onClose}
      width="wide"
      actions={
        d && (
          <>
            {d.can_approve && editing === null && (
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
              ["draft", "approved"].includes(d.status) ? (
                <a key={f} className="button sm" href={`/api/v1/docstudio/docs/${id}/export?format=${f}`}>
                  <Icon name="download" size={14} /> {f.toUpperCase()}
                </a>
              ) : null,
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
                  const out = await run(() => api.post<DocDetail>(`/docstudio/docs/${id}/regenerate`), "Đang sinh lại từ kho hiện hành.");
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
                  if (!window.confirm("Bỏ tài liệu này?")) return;
                  const done = await run(async () => {
                    await api.delete(`/docstudio/docs/${id}`);
                    return true;
                  });
                  if (done) onClose();
                }}
              >
                Bỏ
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
          {d.running && <Loading>{d.kind === "automation" ? "Command đang viết script trên repo…" : "AI đang viết tài liệu…"}</Loading>}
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

          {(d.kind === "brd" || d.kind === "srs") && d.body !== null && (
            editing !== null ? (
              <div className="stack">
                <textarea rows={24} value={editing} onChange={(e) => setEditing(e.target.value)} aria-label="Nội dung tài liệu (Markdown)" className="mono" />
                <div className="toolbar">
                  <button type="button" className="sm" disabled={busy || !editing.trim()} onClick={() => save({ body: editing })}>
                    Lưu
                  </button>
                  <button type="button" className="ghost sm" onClick={() => setEditing(null)}>
                    Huỷ
                  </button>
                </div>
              </div>
            ) : (
              <>
                {d.can_edit && (
                  <div>
                    <button type="button" className="sm" onClick={() => setEditing(d.body ?? "")}>
                      <Icon name="edit" size={14} /> Sửa
                    </button>
                  </div>
                )}
                <DocMarkdown text={d.body} />
              </>
            )
          )}

          {d.kind === "testcases" && d.result?.cases && (
            <CasesTable
              cases={d.result.cases}
              busy={busy}
              onDrop={
                d.can_edit && d.result.cases.length > 1
                  ? (caseId) => {
                      const note = d.status === "approved" ? " Bộ test case sẽ về nháp và cần duyệt lại." : "";
                      if (!window.confirm(`Bỏ TC-${caseId}?${note}`)) return;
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
                <div key={c.id} className="small">
                  <strong>{c.user ?? "—"}</strong> <span className="muted">{dateTime(c.created_at)}</span>
                  <div style={{ whiteSpace: "pre-wrap" }}>{c.body}</div>
                </div>
              ))}
              {(d.can_edit || d.can_approve) && (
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
        ? await api.delete<Template>(path)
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
      <div className="stack">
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
                <button type="button" className="ghost sm" disabled={busy} onClick={() => save(true)}>
                  Bỏ mẫu này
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
    if (!window.confirm(`Xoá repo automation ${t.name}?`)) return;
    try {
      await api.delete(`/docstudio/targets/${t.id}`);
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
