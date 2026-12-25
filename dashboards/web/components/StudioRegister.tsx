"use client";

/** A document there is already, put into the library to be approved, and where it hangs there
 * (docs/specs/38 §11). */

import { useState } from "react";

import { Modal } from "@/components/CriteriaParts";
import { Message } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";
import { DOC_KIND, type DocDetail } from "@/lib/docstudio";
import { type UploadKind, guessKind, titleOf } from "@/lib/docstudioLibrary";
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
export function RegisterDocument({
  projectId,
  source,
  at,
  onClose,
  onDone,
}: {
  projectId: number;
  source: { id: number; name: string };
  at: string | null;
  onClose: () => void;
  onDone: (doc: DocDetail) => void;
}) {
  const [kind, setKind] = useState<UploadKind>(guessKind(source.name));
  const [title, setTitle] = useState(titleOf(source.name));
  const [scope, setScope] = useState<string[]>(at ? [at] : []);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function save(submit: boolean) {
    setBusy(true);
    setMessage(null);
    try {
      onDone(await api.post<DocDetail>(`/docstudio/sources/${source.id}/document`, { kind, title: title.trim() || null, scope, submit }));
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
        <p className="small muted">File được giữ nguyên. Tài liệu hiện trong kho sau khi được duyệt.</p>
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
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function save() {
    setBusy(true);
    try {
      onDone(await api.patch<DocDetail>(`/docstudio/docs/${doc.id}/place`, { scope }));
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
