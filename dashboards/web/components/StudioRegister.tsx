"use client";

/** A document there is already, put into the library to be approved, and where it hangs there
 * (docs/specs/38 §11). */

import { useState } from "react";

import { Modal } from "@/components/CriteriaParts";
import { Message } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";
import { DOC_KIND, type DocDetail } from "@/lib/docstudio";
import { type UploadKind, guessKind, proposed, titleOf } from "@/lib/docstudioLibrary";
import type { SourceTree } from "@/lib/docstudioSources";

const KINDS: UploadKind[] = ["brd", "srs", "testcases", "acceptance"];
const said = (e: unknown) => (e instanceof ApiError ? e.message : String(e));

export function KindField({ value, onChange, none }: { value: UploadKind | ""; onChange: (v: UploadKind | "") => void; none?: string }) {
  return (
    <label className="adm-field">
      <span className="small muted">Loại tài liệu</span>
      <select value={value} onChange={(e) => onChange(e.target.value as UploadKind | "")}>
        {none && <option value="">{none}</option>}
        {KINDS.map((k) => (
          <option key={k} value={k}>
            {DOC_KIND[k]}
          </option>
        ))}
      </select>
    </label>
  );
}

/** A place deleted from the tree since is let go: the server would refuse it. */
const standing = (tree: SourceTree | undefined, keys: string[]) => (tree ? keys.filter((k) => tree.nodes.some((n) => n.key === k)) : keys);

function Places({ projectId, picked, onPick }: { projectId: number; picked: string[]; onPick: (keys: string[]) => void }) {
  const tree = useApi<SourceTree>(`/docstudio/${projectId}/tree`);
  if (!tree.data) return <p className="small muted">{tree.error ? "Không đọc được cây chức năng." : "Đang đọc cây chức năng…"}</p>;
  if (!tree.data.nodes.length) return <p className="small muted">Dự án chưa có module nào. Tài liệu sẽ nằm ở Chưa phân loại.</p>;
  return (
    <fieldset className="studio-places">
      <legend className="small muted">Thuộc module / chức năng (bỏ trống: Chưa phân loại)</legend>
      {tree.data.nodes.map((n) => (
        <label key={n.id} className={`inline-check${n.parent_id === null ? "" : " inner"}`}>
          <input type="checkbox" checked={picked.includes(n.key)} onChange={(e) => onPick(e.target.checked ? [...picked, n.key] : picked.filter((k) => k !== n.key))} />{" "}
          {n.parent_id === null ? <strong>{n.name}</strong> : n.name}
        </label>
      ))}
    </fieldset>
  );
}

/** `at`: the key of the place the source is at. */
export function RegisterDocument({ before, ...rest }: RegisterProps & { before?: number | null }) {
  const old = useApi<DocDetail>(before ? `/docstudio/docs/${before}` : null);
  if (before && !old.data && !old.error)
    return (
      <Modal title="Thêm vào kho tài liệu" onClose={rest.onClose}>
        <p className="small muted">Đang đọc bản đã duyệt…</p>
      </Modal>
    );
  return <RegisterForm {...rest} old={old.data ?? null} />;
}

interface RegisterProps {
  projectId: number;
  source: { id: number; name: string };
  at: string | null;
  onClose: () => void;
  onDone: (doc: DocDetail) => void;
}

/** `old`: the approved document this newer file is to replace. */
function RegisterForm({
  projectId,
  source,
  at,
  old,
  onClose,
  onDone,
}: RegisterProps & { old: DocDetail | null }) {
  const [kind, setKind] = useState<UploadKind>(old ? (old.kind as UploadKind) : guessKind(source.name));
  const [title, setTitle] = useState(old?.title ?? titleOf(source.name));
  const [scope, setScope] = useState<string[]>(old ? old.scope : at ? [at] : []);
  const tree = useApi<SourceTree>(`/docstudio/${projectId}/tree`);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function save(submit: boolean) {
    setBusy(true);
    setMessage(null);
    try {
      onDone(await api.post<DocDetail>(`/docstudio/sources/${source.id}/document`, { kind, title: title.trim() || null, scope: standing(tree.data, scope), submit }));
    } catch (e) {
      setMessage(said(e));
      setBusy(false);
    }
  }

  return (
    <Modal title="Thêm vào kho tài liệu" onClose={onClose} busy={busy}
      footer={
        <>
          <button type="button" className="ghost" disabled={busy} onClick={onClose}>
            Đóng
          </button>
          <button type="button" disabled={busy} onClick={() => void save(false)}>
            Lưu nháp
          </button>
          <button type="button" className="primary" disabled={busy} onClick={() => void save(true)}>
            Gửi duyệt
          </button>
        </>
      }
    >
      <div className="stack">
        <Message text={message} onClose={() => setMessage(null)} />
        <p className="small muted">
          File được giữ nguyên. Tài liệu hiện trong kho sau khi được duyệt{old && old.kind === kind ? `, thay cho #${old.id}` : ""}.
        </p>
        <KindField value={kind} onChange={(v) => v && setKind(v)} />
        <label className="adm-field">
          <span className="small muted">Tên tài liệu</span>
          <input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <Places projectId={projectId} picked={scope} onPick={setScope} />
      </div>
    </Modal>
  );
}

/** docs/specs/38 §12: the files approved into the knowledge before, added in one go. Each is
 * listed with the kind it will get, which the person sees and changes; "Không thêm" leaves one
 * out. Each goes the way of one added alone: sent to the approver of documents, at the place the
 * source is at. */
export function RegisterMany({
  sources,
  onClose,
  onDone,
}: {
  sources: { id: number; name: string; key: string | null }[];
  onClose: () => void;
  /** `sent`: how many went to the approver; called once nothing is left to correct. */
  onDone: (sent: number) => void;
}) {
  const [rows, setRows] = useState(() => proposed(sources));
  const [failed, setFailed] = useState<ReadonlyMap<number, string>>(new Map());
  const [sent, setSent] = useState(0);
  const [at, setAt] = useState<number | null>(null);
  const busy = at !== null;
  const picked = rows.filter((r) => r.kind);

  async function save() {
    const wrong = new Map<number, string>();
    let done = 0;
    for (const [n, r] of picked.entries()) {
      setAt(n + 1);
      try {
        await api.post<DocDetail>(`/docstudio/sources/${r.id}/document`, { kind: r.kind, submit: true });
        done += 1;
      } catch (e) {
        wrong.set(r.id, said(e));
      }
    }
    if (!wrong.size) return onDone(sent + done);
    // What failed stays here with its reason, to be corrected and sent again.
    setSent(sent + done);
    setRows((now) => now.filter((r) => wrong.has(r.id) || !r.kind));
    setFailed(wrong);
    setAt(null);
  }

  return (
    <Modal title="Thêm nhiều file vào kho tài liệu" onClose={() => (sent ? onDone(sent) : onClose())} busy={busy}
      footer={
        <>
          <button type="button" className="ghost" disabled={busy} onClick={() => (sent ? onDone(sent) : onClose())}>
            Đóng
          </button>
          <button type="button" className="primary" disabled={busy || !picked.length} onClick={() => void save()}>
            {busy ? `Đang gửi ${at}/${picked.length}…` : `Gửi duyệt ${picked.length} tài liệu`}
          </button>
        </>
      }
    >
      <div className="stack">
        {failed.size > 0 && (
          <Message text={`Lỗi: chưa thêm được ${failed.size} file${sent ? `, đã gửi duyệt ${sent} file khác` : ""}. Lý do ghi ở từng dòng; sửa rồi gửi lại.`} onClose={() => setFailed(new Map())} />
        )}
        <p className="small muted">
          Xem lại loại của từng file trước khi gửi: loại chỉ được gợi ý khi tên file nói rõ, file khác để “Không thêm” cho tới khi bạn chọn. File được giữ nguyên, nằm ở module / chức năng nguồn đang gắn, và hiện trong kho sau khi người duyệt tài liệu duyệt. Kho nghiệp vụ không đổi.
        </p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>File</th>
                <th>Loại tài liệu</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td>
                    {r.name}
                    {failed.has(r.id) && <div className="small error">{failed.get(r.id)}</div>}
                  </td>
                  <td>
                    <select value={r.kind} disabled={busy} aria-label={`Loại tài liệu của ${r.name}`} onChange={(e) => setRows((now) => now.map((x) => (x.id === r.id ? { ...x, kind: e.target.value as UploadKind | "" } : x)))}>
                      <option value="">Không thêm</option>
                      {KINDS.map((k) => (
                        <option key={k} value={k}>
                          {DOC_KIND[k]}
                        </option>
                      ))}
                    </select>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </Modal>
  );
}

export function PlaceDocument({
  projectId,
  doc,
  onClose,
  onDone,
}: {
  projectId: number;
  doc: { id: number; title: string; scope: string[] };
  onClose: () => void;
  onDone: (doc: DocDetail) => void;
}) {
  const [scope, setScope] = useState(doc.scope);
  const tree = useApi<SourceTree>(`/docstudio/${projectId}/tree`);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function save() {
    setBusy(true);
    try {
      onDone(await api.patch<DocDetail>(`/docstudio/docs/${doc.id}/place`, { scope: standing(tree.data, scope) }));
    } catch (e) {
      setMessage(said(e));
      setBusy(false);
    }
  }

  return (
    <Modal title={`Gán chức năng: ${doc.title}`} onClose={onClose} busy={busy}
      footer={
        <>
          <button type="button" className="ghost" disabled={busy} onClick={onClose}>
            Đóng
          </button>
          <button type="button" className="primary" disabled={busy} onClick={() => void save()}>
            Lưu
          </button>
        </>
      }
    >
      <div className="stack">
        <Message text={message} onClose={() => setMessage(null)} />
        <Places projectId={projectId} picked={scope} onPick={setScope} />
      </div>
    </Modal>
  );
}
