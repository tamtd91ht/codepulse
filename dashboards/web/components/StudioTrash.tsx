"use client";

/** "Thùng rác" of DocStudio (docs/specs/38 §9): what was deleted in the last 30 days. Items of the
 * knowledge come back through the person's change set, documents and sources at once. */

import { useState } from "react";
import { mutate as mutateGlobal } from "swr";

import { Alert, Drawer, EmptyState, Loading } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";
import { DOC_KIND, KIND_LABEL, type DocKind, type ItemKind, type StudioProject } from "@/lib/docstudio";
import type { Changeset } from "@/lib/docstudioChanges";
import { dateTime } from "@/lib/format";

interface TrashItem {
  key: string;
  kind: ItemKind;
  code: string | null;
  title: string;
  version: number;
  inside: number;
  at: string;
  by: string | null;
}
interface TrashRow {
  id: number;
  kind: string;
  title: string;
  at: string;
  by: string | null;
}
interface Trash {
  days: number;
  more: boolean;
  items: TrashItem[];
  docs: TrashRow[];
  sources: TrashRow[];
  can_items: boolean;
  can_docs: boolean;
  can_sources: boolean;
}
interface Line {
  id: string;
  what: string;
  title: string;
  at: string;
  by: string | null;
  more?: string;
}

const errorText = (e: unknown) => `Lỗi: ${e instanceof ApiError ? e.message : String(e)}`;

export function TrashDrawer({ project, onClose }: { project: StudioProject; onClose: () => void }) {
  const base = `/docstudio/${project.id}`;
  const trash = useApi<Trash>(`${base}/trash`);
  const mine = useApi<Changeset | null>(`${base}/changeset`);
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ tone: "success" | "error"; text: string } | null>(null);
  const d = trash.data;

  const groups: { title: string; can: boolean; why: string; lines: Line[] }[] = d
    ? [
        {
          title: "Mục nghiệp vụ",
          can: d.can_items && mine.data !== undefined && mine.data?.status !== "review",
          why: mine.error ? `Không đọc được bản thay đổi của bạn: ${mine.error.message}` : d.can_items && mine.data === undefined ? "Đang tải bản thay đổi của bạn…" : d.can_items ? "Bản thay đổi của bạn đang chờ duyệt: đợi duyệt xong rồi khôi phục." : "Bạn chưa có quyền soạn thay đổi kho.",
          lines: d.items.map((i) => ({
            id: `item:${i.version}:${i.key}`,
            what: KIND_LABEL[i.kind],
            title: i.code ? `${i.code} · ${i.title}` : i.title,
            at: i.at,
            by: i.by,
            more: i.inside ? `kèm ${i.inside} mục bên trong` : undefined,
          })),
        },
        {
          title: "Tài liệu",
          can: d.can_docs,
          why: "Bạn chưa có quyền xoá tài liệu nên không khôi phục được.",
          lines: d.docs.map((x) => ({ id: `doc:${x.id}`, what: DOC_KIND[x.kind as DocKind] ?? x.kind, title: `#${x.id} ${x.title}`, at: x.at, by: x.by })),
        },
        {
          title: "Nguồn import",
          can: d.can_sources,
          why: "Bạn chưa có quyền xoá nguồn nên không khôi phục được.",
          lines: d.sources.map((x) => ({ id: `source:${x.id}`, what: "Nguồn", title: x.title, at: x.at, by: x.by })),
        },
      ]
    : [];
  const total = groups.reduce((n, g) => n + g.lines.length, 0);
  const chosen = groups.filter((g) => g.can).flatMap((g) => g.lines.filter((l) => picked.has(l.id)).map((l) => l.id));

  const toggle = (ids: string[], on: boolean) => {
    const next = new Set(picked);
    for (const id of ids) {
      if (on) next.add(id);
      else next.delete(id);
    }
    setPicked(next);
  };

  async function restore() {
    setBusy(true);
    setSaid(null);
    const of = (kind: string) => chosen.filter((id) => id.startsWith(`${kind}:`)).map((id) => id.slice(kind.length + 1));
    const [docs, sources, items] = [of("doc").map(Number), of("source").map(Number), of("item")];
    const done: string[] = [];
    try {
      if (docs.length || sources.length) {
        await api.post(`${base}/trash/restore`, { docs, sources });
        if (docs.length) done.push(`${docs.length} tài liệu về trạng thái Nháp`);
        if (sources.length) done.push(`${sources.length} nguồn`);
      }
      // One step a version: each holds the items as they were when they went.
      const byVersion = new Map<number, string[]>();
      for (const id of items) {
        const cut = id.indexOf(":");
        const version = Number(id.slice(0, cut));
        byVersion.set(version, [...(byVersion.get(version) ?? []), id.slice(cut + 1)]);
      }
      let draft = mine.data ?? null;
      for (const [version, keys] of [...byVersion].sort((a, b) => b[0] - a[0])) {
        draft = await api.post<Changeset>(`${base}/changeset/steps`, { id: draft?.id ?? null, rev: draft?.rev ?? 0, op: "restore", version, keys });
        await mine.mutate(draft, { revalidate: false });
      }
      if (items.length) done.push(`${items.length} mục nghiệp vụ vào bản thay đổi của bạn, gửi duyệt ở tab Kho nghiệp vụ để vào kho`);
      setSaid({ tone: "success", text: `Đã khôi phục ${done.join("; ")}.` });
      setPicked(new Set());
    } catch (e) {
      setSaid({ tone: "error", text: `${done.length ? `Đã khôi phục ${done.join("; ")}. Phần còn lại chưa xong. ` : ""}${errorText(e)}` });
    } finally {
      setBusy(false);
      void mutateGlobal((key) => typeof key === "string" && key.startsWith(`${base}/`));
    }
  }

  return (
    <Drawer
      title="Thùng rác"
      onClose={onClose}
      actions={
        chosen.length > 0 && (
          <button type="button" className="primary sm" disabled={busy} onClick={() => void restore()}>
            Khôi phục {chosen.length} mục
          </button>
        )
      }
    >
      <div className="stack">
        {said && <Alert tone={said.tone}>{said.text}</Alert>}
        {!d ? (
          <Loading error={trash.error} rows={5} />
        ) : total === 0 ? (
          <EmptyState icon="checkCircle" title="Thùng rác trống">
            Mục, tài liệu và nguồn đã xoá nằm ở đây {d.days} ngày.
          </EmptyState>
        ) : (
          <>
            <p className="small muted">Những gì đã xoá trong {d.days} ngày qua. Tài liệu khôi phục về trạng thái Nháp, kể cả khi trước đó đã duyệt.{d.more ? " Danh sách quá dài nên có những mục xoá đã lâu không hiện ở đây." : ""}</p>
            {groups
              .filter((g) => g.lines.length > 0)
              .map((g) => {
                const ids = g.lines.map((l) => l.id);
                const all = ids.every((id) => picked.has(id));
                return (
                  <section key={g.title} className="stack">
                    <label className="studio-check">
                      <input type="checkbox" disabled={!g.can || busy} checked={g.can && all} onChange={() => toggle(ids, !all)} aria-label={`Chọn tất cả ${g.title.toLowerCase()}`} />
                      <strong>
                        {g.title} ({g.lines.length})
                      </strong>
                    </label>
                    {!g.can && <p className="small muted">{g.why}</p>}
                    <ul className="studio-rows">
                      {g.lines.map((l) => (
                        <li key={l.id} className="studio-row">
                          <input type="checkbox" disabled={!g.can || busy} checked={g.can && picked.has(l.id)} onChange={(e) => toggle([l.id], e.target.checked)} aria-label={`Chọn ${l.title}`} />
                          <div className="studio-row-main">
                            <span className="small muted">{l.what}</span> {l.title}
                            <p className="small muted">
                              Xoá {dateTime(l.at)}
                              {l.by ? ` bởi ${l.by}` : ""}
                              {l.more ? ` · ${l.more}` : ""}
                            </p>
                          </div>
                        </li>
                      ))}
                    </ul>
                  </section>
                );
              })}
          </>
        )}
      </div>
    </Drawer>
  );
}
