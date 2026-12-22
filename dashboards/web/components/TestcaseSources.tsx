"use client";

import Link from "next/link";
import { useState } from "react";

import { Icon } from "@/components/icons";
import { errorText } from "@/components/TestcaseParts";
import { Alert, Loading, Pill } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { relative } from "@/lib/format";
import type { CaseDetail } from "@/lib/testcases";
import {
  type DocSection,
  type StudioDoc,
  type StudioPicks,
  type StudioSources,
  SOURCE_KIND_LABEL,
  coveredByParent,
  fold,
  scopeChars,
  toggleScope,
} from "@/lib/testcaseSources";

/*
 * Where AI test cases come from (docs/specs/30 §16): choosing DocStudio documents and business
 * items as sources, and, on a case, the sources it was written from with a flag when one changed.
 */

const thousands = (n: number) => n.toLocaleString("vi-VN");

/** The sections of a document, to send a part of it (needed when it is longer than one source). */
function Sections({ doc, picked, limit, onChange }: { doc: StudioDoc; picked: string[]; limit: number; onChange: (paths: string[]) => void }) {
  const sections = useApi<DocSection[]>(`/testcases/ai/studio/${doc.id}/sections`);
  if (!sections.data) return <Loading error={sections.error} rows={2} />;
  if (!sections.data.length) return <p className="small muted">Tài liệu không chia mục.</p>;
  const size = sections.data.filter((s) => picked.includes(s.path)).reduce((n, s) => n + s.chars, 0);
  return (
    <>
      <ul className="tc-doc-pick">
        {sections.data.map((s, i) => (
          <li key={`${s.path}-${i}`}>
            <label className="inline-check">
              <input
                type="checkbox"
                checked={picked.includes(s.path)}
                onChange={(e) => onChange(e.target.checked ? [...picked, s.path] : picked.filter((p) => p !== s.path))}
              />
              {s.title} <span className="small muted">{thousands(s.chars)} ký tự</span>
            </label>
          </li>
        ))}
      </ul>
      <p className={`small ${size > limit ? "warn" : "muted"}`}>
        {picked.length ? `Đang chọn ${thousands(size)} ký tự` : "Chưa chọn mục nào: dùng cả tài liệu"}
        {size > limit ? `, AI chỉ đọc ${thousands(limit)} ký tự đầu` : ""}.
      </p>
    </>
  );
}

export function StudioPicker({ projectId, picks, onChange }: { projectId: number; picks: StudioPicks; onChange: (p: StudioPicks) => void }) {
  const studio = useApi<StudioSources>(`/testcases/ai/studio?business_project_id=${projectId}`);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const data = studio.data;
  if (!data) {
    return (
      <fieldset className="tc-fieldset">
        <legend className="small muted">DocStudio</legend>
        <Loading error={studio.error} rows={2} />
      </fieldset>
    );
  }
  if (!data.allowed) {
    return (
      <fieldset className="tc-fieldset">
        <legend className="small muted">DocStudio</legend>
        <span className="small muted">
          Bạn chưa có quyền xem DocStudio ở dự án này. <Link href={`/me/permissions?check=docstudio.view&project=${projectId}`}>Vì sao?</Link>
        </span>
      </fieldset>
    );
  }
  const find = fold(q.trim());
  const docs = data.docs.filter((d) => !find || fold(`${d.kind} ${d.title}`).includes(find));
  const items = data.items.filter((i) => !find || fold(i.title).includes(find));
  const setDoc = (id: number, sections: string[] | null) => {
    const next = { ...picks.docs };
    if (sections) next[id] = sections;
    else delete next[id];
    onChange({ ...picks, docs: next });
  };
  const size = scopeChars(data.items, picks.scope);
  const drafts = data.docs.some((d) => d.id in picks.docs && d.status === "draft");
  return (
    <fieldset className="tc-fieldset">
      <legend className="small muted">DocStudio</legend>
      {!data.docs.length && !data.items.length ? (
        <span className="small muted">
          Dự án chưa có BRD, SRS hay kho nghiệp vụ. <Link href={`/docstudio?project=${projectId}`}>Mở DocStudio</Link>
        </span>
      ) : (
        <>
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Tìm BRD, SRS, module, chức năng" aria-label="Tìm nguồn trong DocStudio" />
          {docs.length > 0 && (
            <>
              <p className="small muted">BRD / SRS (mỗi tài liệu là một nguồn)</p>
              <ul className="tc-doc-pick">
                {docs.map((d) => {
                  const on = d.id in picks.docs;
                  const long = d.chars > data.source_chars;
                  return (
                    <li key={d.id}>
                      <label className="inline-check">
                        <input type="checkbox" checked={on} onChange={(e) => setDoc(d.id, e.target.checked ? [] : null)} />
                        <span>{d.title}</span> <Pill>{d.kind.toUpperCase()}</Pill>{" "}
                        <Pill tone={d.status === "approved" ? "good" : "warn"}>{d.status === "approved" ? "Đã duyệt" : "Nháp"}</Pill>
                        {d.stale && <Pill tone="warn">Cần sinh lại</Pill>}
                      </label>
                      {on && (
                        <>
                          {" "}
                          <button type="button" className="link sm" aria-expanded={open === d.id} onClick={() => setOpen(open === d.id ? null : d.id)}>
                            {picks.docs[d.id].length ? `${picks.docs[d.id].length} mục` : "Chọn mục"}
                          </button>
                          {long && !picks.docs[d.id].length && (
                            <div className="small warn">
                              Dài {thousands(d.chars)} ký tự, AI chỉ đọc {thousands(data.source_chars)} ký tự đầu: nên chọn mục.
                            </div>
                          )}
                          {open === d.id && <Sections doc={d} picked={picks.docs[d.id]} limit={data.source_chars} onChange={(s) => setDoc(d.id, s)} />}
                        </>
                      )}
                    </li>
                  );
                })}
              </ul>
            </>
          )}
          {items.length > 0 && (
            <>
              <p className="small muted">Kho nghiệp vụ v{data.version}: module / chức năng đã duyệt (tính chung là một nguồn)</p>
              <ul className="tc-doc-pick">
                {items.map((i) => {
                  const covered = coveredByParent(i.key, picks.scope);
                  return (
                    <li key={i.key} style={{ paddingLeft: i.kind === "function" ? 20 : 0 }}>
                      <label className="inline-check">
                        <input
                          type="checkbox"
                          disabled={covered}
                          checked={covered || picks.scope.includes(i.key)}
                          onChange={(e) => onChange({ ...picks, scope: toggleScope(picks.scope, i.key, e.target.checked) })}
                        />
                        {i.title}
                      </label>
                    </li>
                  );
                })}
              </ul>
              {size > data.source_chars && (
                <p className="small warn">
                  Phạm vi dài {thousands(size)} ký tự, AI chỉ đọc {thousands(data.source_chars)} ký tự đầu: nên chọn ít chức năng hơn.
                </p>
              )}
            </>
          )}
          {!docs.length && !items.length && <p className="small muted">Không có nguồn khớp “{q}”.</p>}
          {drafts && <p className="small warn">Có tài liệu còn Nháp: nội dung chưa được duyệt, testcase sinh ra có thể phải sửa lại.</p>}
        </>
      )}
    </fieldset>
  );
}

/** On a case: what it was written from; asks for a second look when a source changed. */
export function CaseSources({ detail, onChanged }: { detail: CaseDetail; onChanged: (c: CaseDetail) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sources = detail.sources ?? [];
  if (!sources.length) return null;
  const open = sources.filter((s) => s.needs_check);
  const done = async () => {
    setBusy(true);
    setError(null);
    try {
      onChanged(await api.post<CaseDetail>(`/testcases/${detail.id}/sources/checked`, { seen: Object.fromEntries(sources.map((s) => [s.id, s.seen])) }));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <dt>Tài liệu nguồn</dt>
      <dd>
        {error && <Alert tone="error">{error}</Alert>}
        {open.length > 0 && (
          <Alert tone="warning">
            Nguồn đã thay đổi sau khi testcase được viết. Xem lại nội dung, sửa nếu cần.{" "}
            {detail.can_edit && (
              <button type="button" className="link sm" onClick={() => void done()} disabled={busy}>
                Đã rà soát
              </button>
            )}
          </Alert>
        )}
        <ul className="tc-sources">
          {sources.map((s) => (
            <li key={s.id}>
              <span className="small muted">{SOURCE_KIND_LABEL[s.kind]}:</span>{" "}
              {s.href ? <Link href={s.href}>{s.title}</Link> : (s.title ?? <span className="muted">bạn không có quyền xem</span>)}
              {s.sections.length > 0 && <span className="small muted"> · {s.sections.join("; ")}</span>}{" "}
              {s.state === "changed" && <Pill tone="warn">Đã thay đổi</Pill>}
              {s.state === "removed" && <Pill tone="warn">Không còn</Pill>}
              {!s.certain && (
                <span className="small muted" title="AI không ghi testcase dựa vào nguồn nào trong các nguồn đã chọn">
                  {" "}
                  (nguồn chung của lần sinh)
                </span>
              )}
              {s.checked_at && !s.needs_check && (
                <span className="small muted">
                  {" "}
                  <Icon name="check" size={12} /> rà soát {relative(s.checked_at)}
                  {s.checked_by ? ` bởi ${s.checked_by.name}` : ""}
                </span>
              )}
            </li>
          ))}
        </ul>
      </dd>
    </>
  );
}
