"use client";

import { useRef, useState } from "react";

import { Icon, IconButton } from "@/components/icons";
import { clipboardFiles, fileName } from "@/components/tasks/taskFiles";
import { Alert } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { type FeedbackFile, type FeedbackMeta, download, fileProblem, fileSize, uploadFeedbackFile } from "@/lib/feedback";

/*
 * Files of a report (docs/specs/32 §11): documents (Word, Excel, CSV, PDF, TXT) and pictures.
 * FilePicker holds the files chosen in the send form (they are uploaded once the report exists);
 * FeedbackFiles lists the files of a report, each downloadable, and lets its author add or
 * remove while the report is still new.
 */

const errorText = (e: unknown) => (e instanceof ApiError ? e.message : String(e));

/** A pasted screenshot gets a name of its own, so two of them do not look alike. */
export function namedFiles(files: File[]): File[] {
  return files.map((f, i) => {
    const name = fileName(f, i);
    return name === f.name ? f : new File([f], name, { type: f.type });
  });
}

export { clipboardFiles };

export function fileHint(meta: FeedbackMeta): string {
  return `Word, Excel, CSV, PDF, TXT hoặc ảnh · tối đa ${meta.files_max} file, mỗi file ≤ ${meta.file_max_mb} MB`;
}

/** Keeps the files that fit (kind, size, how many), and says why the others do not. */
export function takeFiles(meta: FeedbackMeta, have: number, added: File[]): { ok: File[]; problems: string[] } {
  const ok: File[] = [];
  const problems: string[] = [];
  for (const f of namedFiles(added)) {
    const problem = fileProblem(meta, f);
    if (problem) problems.push(problem);
    else if (have + ok.length >= meta.files_max) problems.push(`${f.name}: mỗi phản ánh tối đa ${meta.files_max} file`);
    else ok.push(f);
  }
  return { ok, problems };
}

function PickButton({ meta, disabled, onPick, label }: { meta: FeedbackMeta; disabled?: boolean; onPick: (files: File[]) => void; label: string }) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        ref={input}
        type="file"
        multiple
        hidden
        accept={meta.file_types.join(",")}
        onChange={(e) => {
          onPick(Array.from(e.target.files ?? []));
          e.target.value = "";
        }}
      />
      <button type="button" className="sm" disabled={disabled} onClick={() => input.current?.click()}>
        <Icon name="upload" size={13} /> {label}
      </button>
    </>
  );
}

export function FilePicker({
  meta,
  files,
  onChange,
  disabled,
}: {
  meta: FeedbackMeta;
  files: File[];
  onChange: (next: File[]) => void;
  disabled?: boolean;
}) {
  const [problems, setProblems] = useState<string[]>([]);
  const [over, setOver] = useState(false);
  const add = (added: File[]) => {
    if (!added.length) return;
    const got = takeFiles(meta, files.length, added);
    setProblems(got.problems);
    if (got.ok.length) onChange([...files, ...got.ok]);
  };
  return (
    <div
      className={`fbk-files${over ? " is-over" : ""}`}
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes("Files")) return;
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        add(Array.from(e.dataTransfer.files));
      }}
    >
      <div className="fbk-files-head">
        <span className="small muted">Đính kèm{files.length ? ` (${files.length}/${meta.files_max})` : ""}</span>
        <PickButton meta={meta} disabled={disabled || files.length >= meta.files_max} onPick={add} label="Chọn file" />
      </div>
      {files.length > 0 && (
        <ul className="fbk-file-rows">
          {files.map((f, i) => (
            <li key={`${f.name}-${i}`} className="fbk-file">
              <Icon name="file" size={14} />
              <span className="fbk-file-name" title={f.name}>
                {f.name}
              </span>
              <span className="muted small">{fileSize(f.size)}</span>
              <IconButton icon="close" label={`Bỏ ${f.name}`} disabled={disabled} onClick={() => onChange(files.filter((_, at) => at !== i))} />
            </li>
          ))}
        </ul>
      )}
      <p className="muted small fbk-files-hint">{fileHint(meta)}. Kéo thả hoặc dán ảnh chụp màn hình (Ctrl+V) vào ô mô tả cũng được.</p>
      {problems.length > 0 && <Alert tone="warning">{problems.join("; ")}</Alert>}
    </div>
  );
}

export function FeedbackFiles({
  itemId,
  meta,
  files,
  canAttach,
  onChanged,
}: {
  itemId: number;
  meta: FeedbackMeta;
  files: FeedbackFile[];
  canAttach: boolean;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  if (!files.length && !canAttach) return null;

  const add = async (added: File[]) => {
    const got = takeFiles(meta, files.length, added);
    const failed = [...got.problems];
    setBusy(true);
    for (const f of got.ok) {
      try {
        await uploadFeedbackFile(itemId, f);
      } catch (e) {
        failed.push(`${f.name}: ${errorText(e)}`);
      }
    }
    setProblems(failed);
    setBusy(false);
    onChanged();
  };
  const remove = async (file: FeedbackFile) => {
    setBusy(true);
    try {
      await api.delete(`/feedback/attachments/${file.id}`);
      setProblems([]);
    } catch (e) {
      setProblems([`${file.name}: ${errorText(e)}`]);
    }
    setBusy(false);
    onChanged();
  };
  const pictures = files.filter((f) => f.image);

  return (
    <section className="fbk-files" aria-label="File đính kèm">
      <div className="fbk-files-head">
        <span className="eyebrow">
          <Icon name="file" size={12} /> Đính kèm{files.length ? ` (${files.length})` : ""}
        </span>
        {canAttach && <PickButton meta={meta} disabled={busy} onPick={(picked) => void add(picked)} label={busy ? "Đang tải lên…" : "Thêm file"} />}
      </div>
      {pictures.length > 0 && (
        <div className="fbk-file-thumbs">
          {pictures.map((f) => (
            <a key={f.id} href={`${f.url}?inline=1`} target="_blank" rel="noreferrer" title={`Mở ${f.name}`}>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={`${f.url}?inline=1`} alt={f.name} loading="lazy" />
            </a>
          ))}
        </div>
      )}
      {files.length > 0 ? (
        <ul className="fbk-file-rows">
          {files.map((f) => (
            <li key={f.id} className="fbk-file">
              <Icon name="file" size={14} />
              <button type="button" className="fbk-file-name link" title={`Tải ${f.name}`} onClick={() => download(f.url)}>
                {f.name}
              </button>
              <span className="muted small">{fileSize(f.size)}</span>
              <IconButton icon="download" label={`Tải ${f.name}`} onClick={() => download(f.url)} />
              {f.can_delete && <IconButton icon="remove" label={`Gỡ ${f.name}`} tone="danger" disabled={busy} onClick={() => void remove(f)} />}
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted small fbk-files-hint">Chưa có file nào. {fileHint(meta)}.</p>
      )}
      {problems.length > 0 && <Alert tone="warning">{problems.join("; ")}</Alert>}
    </section>
  );
}
