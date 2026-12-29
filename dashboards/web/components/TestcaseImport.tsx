"use client";

import { type DragEvent, useEffect, useMemo, useRef, useState } from "react";

import { Modal } from "@/components/CriteriaParts";
import { Icon } from "@/components/icons";
import { errorText } from "@/components/TestcaseParts";
import { Alert, Pill } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { CASE_TYPES, PRIORITIES, PRIORITY_LABEL, type Section, type Suite, TYPE_LABEL } from "@/lib/testcases";
import {
  DELIMITERS,
  DUPLICATES,
  type Duplicates,
  ENCODINGS,
  type ImportDone,
  type MappingFile,
  type Preview,
  type ReadFile,
  type Shape,
  actionText,
  applyMappingFile,
  assign,
  byColumn,
  locked,
  parseMappingFile,
  reportCsv,
  shapeOf,
  tally,
  toMappingFile,
  unmatched,
} from "@/lib/testimport";

const STEPS = ["Tải file", "Định dạng file", "Ghép cột", "Xem trước & Import"];
const ACTION_TONE = { new: "good", update: "info", same: undefined, skip: undefined, error: "bad" } as const;

/** Save text the page made (a mapping, a report) as a file. */
function saveBlob(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** POST /testcases/export and save what comes back (docs/specs/30b §11.6). */
export async function exportCases(body: Record<string, unknown>): Promise<void> {
  const response = await fetch("/api/v1/testcases/export", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      detail = String((await response.json()).detail ?? detail);
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  const named = /filename\*=UTF-8''([^;]+)/.exec(response.headers.get("Content-Disposition") ?? "");
  saveBlob(named ? decodeURIComponent(named[1]) : "testcase.csv", await response.blob());
}

/**
 * Import from a file in four steps (docs/specs/30b §11): the file and where it goes, how it is
 * read, which column is which field, then what would happen to each case. Nothing is written
 * before "Import" on the last step.
 */
export function ImportWizard({
  projectId,
  suites,
  initialSuite,
  initialSection,
  initialUrl,
  onClose,
  onImported,
  onSee,
  onOld,
}: {
  projectId: number;
  suites: Suite[];
  initialSuite: number | null;
  initialSection: number | null;
  initialUrl?: string;
  onClose: () => void;
  /** The board reads its lists again (an import, or its undo). */
  onImported: () => void;
  /** "Xem các ca vừa import": the suite it went into. */
  onSee: (done: ImportDone) => void;
  /** The older dialog: several tabs at once. */
  onOld: () => void;
}) {
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Step 1.
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState(initialUrl ?? "");
  const [suiteId, setSuiteId] = useState<string>(initialSuite ? String(initialSuite) : suites[0] ? String(suites[0].id) : "new");
  const [suiteName, setSuiteName] = useState("");
  const [target, setTarget] = useState<string>(initialSection ? String(initialSection) : "");
  const [saved, setSaved] = useState<MappingFile | null>(null);
  const [savedName, setSavedName] = useState("");
  const [over, setOver] = useState(false);
  // Step 2.
  const [read, setRead] = useState<ReadFile | null>(null);
  const [tab, setTab] = useState(0);
  const [encoding, setEncoding] = useState("");
  const [delimiter, setDelimiter] = useState("");
  const [header, setHeader] = useState(0);
  const [shape, setShape] = useState<Shape>("steps");
  // Step 3.
  const [mapping, setMapping] = useState<Record<string, number>>({});
  const [duplicates, setDuplicates] = useState<Duplicates>("update");
  const [words, setWords] = useState<Record<string, Record<string, string>>>({});
  const [seenWords, setSeenWords] = useState<Record<string, string[]>>({});
  // Step 4.
  const [preview, setPreview] = useState<Preview | null>(null);
  const [loading, setLoading] = useState(false);
  const [skipped, setSkipped] = useState<Set<number>>(new Set());
  const [onlyErrors, setOnlyErrors] = useState(false);
  const [status, setStatus] = useState<"draft" | "approved">("draft");
  const [done, setDone] = useState<ImportDone | null>(null);
  const [undone, setUndone] = useState<string | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  // Import can be pressed only once step 4 has been on screen a moment (a double click on "Tiếp").
  const [armed, setArmed] = useState(false);
  const asked = useRef(0);
  // What was last read: going back to step 1 and on again does not read it anew.
  const readOf = useRef<File | string | null>(null);

  const sections = useApi<Section[]>(suiteId !== "new" ? `/testcases/sections?suite_id=${suiteId}` : null);
  const sheet = read?.sheets[tab];
  const headerCells = useMemo(() => (sheet && header >= 0 ? (sheet.rows[header] ?? []) : []), [sheet, header]);
  const width = useMemo(() => Math.max(0, ...(sheet?.rows.slice(0, 20).map((r) => r.length) ?? [0])), [sheet]);
  const columns = useMemo(() => Array.from({ length: width }, (_, i) => i), [width]);
  const fields = useMemo(() => read?.fields ?? {}, [read]);
  const found = shapeOf(sheet?.mapping ?? {});
  const fieldOf = useMemo(() => byColumn(mapping), [mapping]);
  const loose = useMemo(() => unmatched(headerCells, mapping, sheet?.left_out ?? []), [headerCells, mapping, sheet]);
  const maxMb = Math.round((read?.max_bytes ?? 10 * 1024 * 1024) / (1024 * 1024));
  const maxRows = read?.max_rows ?? 2000;

  /** A sheet was read: what was found for it, with the saved mapping laid over. */
  const take = (got: ReadFile, at: number, keepShape?: Shape) => {
    const s = got.sheets[at];
    if (!s) return;
    const head = s.header_row >= 0 ? (s.rows[s.header_row] ?? []) : [];
    const next = saved ? applyMappingFile(saved, head, s.mapping, Object.keys(got.fields)) : s.mapping;
    setRead(got);
    setTab(at);
    setHeader(s.header_row);
    setMapping(next);
    setShape(keepShape ?? saved?.shape ?? shapeOf(next));
    setEncoding(s.encoding ?? "");
    setDelimiter(s.delimiter ?? "");
    asked.current += 1;
    setLoading(false);
    setPreview(null);
    setPreviewError(null);
    setSeenWords(Object.fromEntries(Object.entries(saved?.words ?? {}).map(([k, v]) => [k, Object.keys(v)])));
    setSkipped(new Set());
  };

  const readSource = async (how?: { encoding?: string; delimiter?: string }) => {
    setBusy(true);
    setError(null);
    try {
      if (file) {
        const q = new URLSearchParams({ business_project_id: String(projectId), filename: file.name });
        if (how?.encoding) q.set("encoding", how.encoding);
        if (how?.delimiter) q.set("delimiter", how.delimiter);
        take(await api.postRaw<ReadFile>(`/testcases/import/read-file?${q}`, file), 0, how ? shape : undefined);
      } else {
        take(await api.post<ReadFile>("/testcases/import/read", { business_project_id: projectId, url: url.trim() }), 0);
      }
      readOf.current = file ?? url.trim();
      return true;
    } catch (e) {
      setError(errorText(e));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const body = (skip: Set<number> = skipped) => ({
    business_project_id: projectId,
    file_name: file?.name ?? read?.title ?? null,
    source_url: file ? null : read?.source_url ?? null,
    sheet: {
      name: sheet?.name ?? "Sheet1",
      header_row: header,
      mapping,
      rows: sheet?.rows ?? [],
      ...(suiteId === "new" ? { suite_name: suiteName.trim() || read?.title || sheet?.name } : { suite_id: Number(suiteId) }),
      ...(target && suiteId !== "new" ? { section_id: Number(target) } : {}),
      template: shape,
      duplicates,
      words,
      skip_rows: [...skip],
      status,
    },
  });

  // Steps 3 and 4 show what the server says of the sheet as it is now mapped: asked again
  // (after a short wait) whenever what it depends on changes. Nothing is written.
  const wantsPreview = step >= 2 && !done && !!sheet && "title" in mapping;
  useEffect(() => {
    if (!wantsPreview) return void setLoading(false);
    const mine = ++asked.current;
    setLoading(true);
    const t = setTimeout(async () => {
      try {
        const got = await api.post<Preview>("/testcases/import/preview", body(new Set()));
        if (mine !== asked.current) return;
        setPreview(got);
        setPreviewError(null);
        setSeenWords((had) => {
          const next = { ...had };
          for (const [kind, list] of Object.entries(got.unknown)) next[kind] = [...new Set([...(had[kind] ?? []), ...list])];
          return next;
        });
        const rows = new Set(got.rows.map((r) => r.row));
        setSkipped((had) => new Set([...had].filter((r) => rows.has(r))));
      } catch (e) {
        if (mine === asked.current) {
          setPreview(null);
          setPreviewError(errorText(e));
        }
      } finally {
        if (mine === asked.current) setLoading(false);
      }
    }, 250);
    return () => {
      clearTimeout(t);
      asked.current += 1;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wantsPreview, sheet, header, mapping, shape, duplicates, words, suiteId, suiteName, target, retry]);
  useEffect(() => {
    setArmed(false);
    if (step !== 3) return;
    const t = setTimeout(() => setArmed(true), 400);
    return () => clearTimeout(t);
  }, [step]);
  // The section chosen is one of the suite chosen; "Đã duyệt" only for who may approve.
  useEffect(() => {
    if (target && sections.data && !sections.data.some((s) => String(s.id) === target)) setTarget("");
  }, [target, sections.data]);
  useEffect(() => {
    if (preview && !preview.can_approve && status !== "draft") setStatus("draft");
  }, [preview, status]);

  const next = async () => {
    setError(null);
    if (step === 0) {
      if (!file && !url.trim()) return setError("Chọn file để import, hoặc dán link Google Sheet.");
      if (suiteId === "new" && target) setTarget("");
      if (read && readOf.current === (file ?? url.trim())) return setStep(1);
      if (await readSource()) setStep(1);
      return;
    }
    if (step === 1) {
      if (!sheet || sheet.rows.length <= header + 1) return setError("Không có dòng dữ liệu nào dưới dòng tiêu đề.");
      return setStep(2);
    }
    if (step === 2) {
      if (!("title" in mapping)) return setError("Chưa có cột nào được ghép vào Tiêu đề (bắt buộc).");
      if (!target && !("section" in mapping) && suiteId !== "new" && (sections.data?.length ?? 0) > 0)
        return setError("File không có cột Section: chọn một section ở “Import vào” (bước 1), hoặc ghép một cột vào Section.");
      return setStep(3);
    }
  };

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      const got = await api.post<ImportDone>("/testcases/import/run", body());
      setDone(got);
      onImported();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const undo = async () => {
    if (!done?.op_id) return;
    setBusy(true);
    setError(null);
    try {
      const got = await api.post<{ restored: number; deleted: number; skipped: { key: string; reason: string }[] }>(`/testcases/bulk-ops/${done.op_id}/undo`);
      const left = got.skipped.length ? ` Giữ lại ${got.skipped.length} ca (${got.skipped.slice(0, 3).map((s) => `${s.key}: ${s.reason}`).join("; ")}${got.skipped.length > 3 ? "…" : ""}).` : "";
      setUndone(`Đã hoàn tác: gỡ ${got.deleted} ca mới, trả ${got.restored} ca về bản trước.${left}`);
      onImported();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const loadSaved = async (f: File) => {
    const got = parseMappingFile(await f.text());
    if (!got) return setError("File cấu hình không đúng: cần file .json đã lưu từ bước Ghép cột.");
    const allowed: Record<string, readonly string[]> = { priority: PRIORITIES, type: CASE_TYPES };
    got.words = Object.fromEntries(Object.entries(got.words).map(([k, v]) => [k, Object.fromEntries(Object.entries(v).filter(([, to]) => allowed[k]?.includes(to)))]));
    setError(null);
    setSaved(got);
    setSavedName(f.name);
    setDuplicates(got.duplicates);
    setWords(got.words);
  };
  const saveMapping = () => {
    const sectionPath = target ? (sections.data?.find((s) => String(s.id) === target)?.path ?? "") : "";
    const out = toMappingFile(headerCells, mapping, { shape, duplicates, target: sectionPath, words });
    saveBlob("testcase-mapping.json", new Blob([JSON.stringify(out, null, 2)], { type: "application/json" }));
  };
  const drop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    const f = e.dataTransfer.files?.[0];
    if (f) {
      setFile(f);
      setUrl("");
    }
  };

  const rows = preview?.rows ?? [];
  const lock = preview ? locked(rows, skipped) : "Đang đọc…";
  const sums = tally(rows, skipped);
  const errorRows = rows.filter((r) => r.action === "error");
  const shown = onlyErrors ? errorRows : rows;
  const sample = sheet ? sheet.rows.slice(header + 1, header + 6) : [];
  const wordKinds = (["priority", "type"] as const).filter((k) => k in mapping && (seenWords[k]?.length ?? 0) > 0);
  const tick = (row: number, on: boolean) => {
    const nextSet = new Set(skipped);
    if (on) nextSet.delete(row);
    else nextSet.add(row);
    setSkipped(nextSet);
  };
  const leave = () => {
    if (busy) return;
    if (!done && (step > 0 || file || url.trim() || saved) && !window.confirm("Bỏ lần import đang làm dở? Chưa có gì được ghi vào hệ thống.")) return;
    onClose();
  };

  const title = (
    <span className="tci-title">
      Import testcase từ file
      {!done && (
        <span className="small muted">
          {" "}
          · Bước {step + 1}/4: {STEPS[step]}
        </span>
      )}
    </span>
  );

  return (
    <Modal
      title={title}
      onClose={leave}
      busy={busy}
      width={1120}
      footer={
        done ? (
          <>
            <button className="ghost" onClick={onClose} disabled={busy}>
              Đóng
            </button>
            {!undone && (
              <button className="primary" onClick={() => onSee(done)} disabled={busy}>
                Xem các ca vừa import
              </button>
            )}
          </>
        ) : (
          <>
            <button className="ghost" onClick={leave} disabled={busy}>
              Huỷ
            </button>
            {step > 0 && (
              <button onClick={() => (setError(null), setStep(step - 1))} disabled={busy}>
                Quay lại
              </button>
            )}
            {step < 3 ? (
              <button key="next" className="primary" onClick={() => void next()} disabled={busy}>
                {busy ? "Đang đọc…" : "Tiếp"}
              </button>
            ) : (
              <button key="run" className="primary" onClick={() => void run()} disabled={busy || loading || !armed || !!lock} title={lock ?? undefined}>
                {busy ? "Đang import…" : `Import ${sums.new + sums.update + sums.same} ca`}
              </button>
            )}
          </>
        )
      }
    >
      {!done && (
        <ol className="tci-steps" aria-label="Các bước import">
          {STEPS.map((name, i) => (
            <li key={name} className={i === step ? "on" : i < step ? "past" : ""} aria-current={i === step ? "step" : undefined}>
              <span className="tci-step-n">{i < step ? <Icon name="check" size={12} /> : i + 1}</span>
              {name}
            </li>
          ))}
        </ol>
      )}
      {error && <Alert tone="error">{error}</Alert>}
      {previewError && !done && step >= 2 && (
        <Alert tone="error">
          Không xem trước được: {previewError}{" "}
          <button className="link sm" onClick={() => setRetry((n) => n + 1)}>
            Thử lại
          </button>
        </Alert>
      )}

      {done ? (
        <div className="tci-done">
          <Alert tone={undone ? "info" : "success"}>
            {undone ??
              `Đã import vào bộ “${done.name}”: ${done.created} ca mới, ${done.updated} ca cập nhật${done.unchanged ? `, ${done.unchanged} ca giữ nguyên` : ""}${done.sections ? `, tạo ${done.sections} section` : ""}${done.skipped ? `; ${done.skipped} dòng không import` : ""}.`}
          </Alert>
          <div className="tci-row">
            <button className="sm" onClick={() => saveBlob("bao-cao-import.csv", new Blob([reportCsv(rows, skipped)], { type: "text/csv;charset=utf-8" }))}>
              <Icon name="download" size={14} /> Tải báo cáo (.csv)
            </button>
            {done.op_id && !undone && (
              <button className="sm" onClick={() => void undo()} disabled={busy}>
                {busy ? "Đang hoàn tác…" : "Hoàn tác lần import"}
              </button>
            )}
          </div>
          {!undone && (
            <p className="small muted">
              Hoàn tác được trong 24 giờ (ở đây, hoặc ở “Sửa hàng loạt gần đây”): ca mới bị gỡ, ca đã cập nhật về bản trước. Ca đã sửa sau khi import, đã có kết quả hoặc đã nằm trong một test run thì được giữ lại.
            </p>
          )}
        </div>
      ) : step === 0 ? (
        <div className="adm-form">
          <div className={`tci-drop${over ? " over" : ""}`} onDragOver={(e) => (e.preventDefault(), setOver(true))} onDragLeave={() => setOver(false)} onDrop={drop}>
            <label className="tc-file">
              <Icon name="upload" size={16} />
              <span>{file ? `${file.name} · ${(file.size / 1024).toFixed(0)} KB` : "Kéo thả file vào đây, hoặc bấm để chọn (.csv, .xlsx)"}</span>
              <input
                type="file"
                accept=".csv,.xlsx,.tsv,.txt"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) {
                    setFile(f);
                    setUrl("");
                  }
                  e.target.value = "";
                }}
              />
            </label>
            <p className="small muted">
              Tối đa {maxMb} MB, {maxRows.toLocaleString("vi-VN")} dòng, 30 cột một sheet. Tải file mẫu OMICX:{" "}
              <a className="link" href="/api/v1/testcases/import/template?format=omicx-steps" download>
                dạng Steps
              </a>{" "}
              ·{" "}
              <a className="link" href="/api/v1/testcases/import/template?format=omicx-text" download>
                dạng Text
              </a>
            </p>
          </div>
          <label className="adm-field">
            <span className="small muted">hoặc link Google Sheet (chia sẻ “Bất kỳ ai có đường liên kết đều xem được”)</span>
            <input
              value={url}
              onChange={(e) => {
                setUrl(e.target.value);
                if (e.target.value.trim()) setFile(null);
              }}
              placeholder="https://docs.google.com/spreadsheets/d/…"
            />
          </label>
          <div className="tci-grid">
            <label className="adm-field">
              <span className="small muted">Bộ đích</span>
              <select
                value={suiteId}
                onChange={(e) => {
                  setSuiteId(e.target.value);
                  setTarget("");
                }}
              >
                {suites.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
                <option value="new">＋ Tạo bộ mới</option>
              </select>
            </label>
            {suiteId === "new" ? (
              <label className="adm-field">
                <span className="small muted">Tên bộ mới (bỏ trống: lấy tên file)</span>
                <input value={suiteName} onChange={(e) => setSuiteName(e.target.value)} maxLength={120} />
              </label>
            ) : (
              <label className="adm-field">
                <span className="small muted">Import vào</span>
                <select value={target} onChange={(e) => setTarget(e.target.value)}>
                  <option value="">Theo cột Section trong file (tự tạo section còn thiếu)</option>
                  {(sections.data ?? []).map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.path} ({s.cases} ca)
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
          <div className="tci-row">
            <label className="tc-file sm">
              <Icon name="upload" size={14} />
              <span>{saved ? `Cấu hình: ${savedName}` : "Nạp cấu hình ghép cột đã lưu (.json)"}</span>
              <input
                type="file"
                accept=".json,application/json"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void loadSaved(f);
                  e.target.value = "";
                }}
              />
            </label>
            {saved && (
              <button className="link sm" onClick={() => (setSaved(null), setSavedName(""))}>
                Bỏ cấu hình
              </button>
            )}
            <span className="tci-grow" />
            <button className="link sm" onClick={onOld}>
              Nhập nhiều sheet một lần (cách cũ)
            </button>
          </div>
        </div>
      ) : step === 1 && sheet ? (
        <div className="adm-form">
          <div className="tci-grid three">
            {(read?.sheets.length ?? 0) > 1 && (
              <label className="adm-field">
                <span className="small muted">Sheet</span>
                <select value={tab} onChange={(e) => read && take(read, Number(e.target.value))}>
                  {read?.sheets.map((s, i) => (
                    <option key={s.name} value={i}>
                      {s.name} ({s.total} dòng)
                    </option>
                  ))}
                </select>
              </label>
            )}
            {sheet.encoding && (
              <>
                <label className="adm-field">
                  <span className="small muted">Bảng mã</span>
                  <select value={encoding} disabled={busy} onChange={(e) => void readSource({ encoding: e.target.value, delimiter })}>
                    {ENCODINGS.map(([v, l]) => (
                      <option key={v} value={v}>
                        {l}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="adm-field">
                  <span className="small muted">Dấu phân cách</span>
                  <select value={delimiter} disabled={busy} onChange={(e) => void readSource({ encoding, delimiter: e.target.value })}>
                    {DELIMITERS.map(([v, l]) => (
                      <option key={v} value={v}>
                        {l}
                      </option>
                    ))}
                  </select>
                </label>
              </>
            )}
            <label className="adm-field">
              <span className="small muted">Dòng tiêu đề (dữ liệu bắt đầu ngay dòng sau)</span>
              <select
                value={header}
                onChange={(e) => {
                  const at = Number(e.target.value);
                  setHeader(at);
                  if (saved && at >= 0) setMapping(applyMappingFile(saved, sheet.rows[at] ?? [], mapping, Object.keys(fields)));
                }}
              >
                <option value={-1}>Không có dòng tiêu đề</option>
                {sheet.rows.slice(0, 10).map((r, i) => (
                  <option key={i} value={i}>
                    Dòng {i + 1}: {r.filter(Boolean).slice(0, 4).join(" | ").slice(0, 60)}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <fieldset className="tci-shapes">
            <legend className="small muted">Kiểu bố trí và template đích</legend>
            {(
              [
                ["steps", "Test Case (Steps): mỗi dòng một bước", "Dòng đầu của ca mang Title và các cột chung; mỗi bước tiếp theo là một dòng chỉ có Steps (Step) / Steps (Expected Result)."],
                ["text", "Test Case (Text): mỗi dòng một ca", "Các bước nằm trong một ô Steps, tách bằng xuống dòng; kết quả trong ô Expected Result."],
              ] as const
            ).map(([value, name, about]) => (
              <label key={value} className={`tci-shape${shape === value ? " on" : ""}`}>
                <input type="radio" name="tci-shape" checked={shape === value} onChange={() => setShape(value)} />
                <span>
                  <strong>{name}</strong> {found === value && <Pill tone="info">Nhận diện từ file</Pill>}
                  <span className="small muted tci-block">{about}</span>
                </span>
              </label>
            ))}
            {shape !== found && (
              <p className="small tci-warn">
                <Icon name="alert" size={12} /> File có vẻ ở dạng {found === "steps" ? "Steps" : "Text"}.{" "}
                {shape === "text" ? "Nhập dạng Text thì các dòng bước nối tiếp bị bỏ; số dòng bị bỏ hiện ở bước 4." : "Nhập dạng Steps thì ô Steps được tách thành từng bước theo số thứ tự."}
              </p>
            )}
          </fieldset>
          <p className="small muted">5 dòng đầu sau khi tách ({sheet.total} dòng dữ liệu). Chữ có dấu hiện sai, hoặc mọi thứ dồn vào một cột: đổi bảng mã hoặc dấu phân cách ở trên.</p>
          <div className="table-wrap tci-sample">
            <table>
              <thead>
                <tr>
                  {columns.map((i) => (
                    <th key={i} scope="col">
                      {headerCells[i] || `Cột ${i + 1}`}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {sample.map((r, n) => (
                  <tr key={n}>
                    {columns.map((i) => (
                      <td key={i} className="small">
                        {(r[i] ?? "").slice(0, 120)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : step === 2 && sheet ? (
        <div className="adm-form">
          <p className="small muted">
            Cột được ghép theo tên. {loose.length > 0 ? <strong className="tci-warn">{loose.length} cột chưa ghép (tô vàng): chọn trường, hoặc để “Không dùng”.</strong> : "Mọi cột đã được ghép hoặc là cột hệ thống biết và bỏ qua."}
          </p>
          <div className="table-wrap tci-map">
            <table>
              <thead>
                <tr>
                  <th scope="col">Cột trong file</th>
                  <th scope="col">Ví dụ</th>
                  <th scope="col">Trường của CodePulse</th>
                </tr>
              </thead>
              <tbody>
                {columns.map((i) => {
                  const known = (sheet.left_out ?? []).includes(i);
                  return (
                    <tr key={i} className={loose.includes(i) ? "loose" : ""}>
                      <td>{headerCells[i] || <span className="muted">Cột {i + 1}</span>}</td>
                      <td className="small muted">{(sample.find((r) => (r[i] ?? "").trim())?.[i] ?? "").slice(0, 80)}</td>
                      <td>
                        <select value={fieldOf[i] ?? ""} onChange={(e) => setMapping(assign(mapping, i, e.target.value))} aria-label={`Trường cho cột ${headerCells[i] || i + 1}`}>
                          <option value="">{known ? "— Không dùng (cột hệ thống bỏ qua) —" : "— Không dùng —"}</option>
                          {Object.entries(fields).map(([key, label]) => (
                            <option key={key} value={key}>
                              {label}
                              {key === "title" ? " *" : ""}
                            </option>
                          ))}
                        </select>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {wordKinds.map((kind) => (
            <fieldset key={kind} className="tci-words">
              <legend className="small muted">Giá trị {kind === "priority" ? "Ưu tiên" : "Type"} trong file chưa có trong hệ thống: chọn giá trị tương ứng</legend>
              {seenWords[kind].map((word) => (
                <label key={word} className="filter">
                  <span className="small">“{word}”</span>
                  <select value={words[kind]?.[word] ?? ""} onChange={(e) => {
                      const of = { ...(words[kind] ?? {}) };
                      if (e.target.value) of[word] = e.target.value;
                      else delete of[word];
                      setWords({ ...words, [kind]: of });
                    }}>
                    <option value="">{kind === "priority" ? "Trung bình (mặc định)" : "Other (mặc định)"}</option>
                    {(kind === "priority" ? PRIORITIES.map((p) => [p, PRIORITY_LABEL[p]] as const) : CASE_TYPES.map((t) => [t, TYPE_LABEL[t]] as const)).map(([v, l]) => (
                      <option key={v} value={v}>
                        {l}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
            </fieldset>
          ))}
          <div className="tci-grid">
            <label className="adm-field">
              <span className="small muted">Ca trùng (cùng mã C… hoặc mã gốc; không có mã thì cùng tiêu đề trong cùng section)</span>
              <select value={duplicates} onChange={(e) => setDuplicates(e.target.value as Duplicates)}>
                {DUPLICATES.map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
            </label>
            <div className="adm-field tci-end">
              <button className="sm" onClick={saveMapping}>
                <Icon name="download" size={14} /> Lưu cấu hình ghép cột (.json)
              </button>
            </div>
          </div>
        </div>
      ) : step === 3 ? (
        <div className="adm-form">
          {!preview ? (
            previewError ? null : (
              <p className="loading-line" role="status">
                <span className="spinner" aria-hidden="true" /> Đang xem trước…
              </p>
            )
          ) : (
            <>
              <p className="tci-sum" role="status">
                Vào bộ <strong>“{preview.suite}”</strong>: <strong>{rows.length}</strong> ca từ {sheet?.total ?? 0} dòng · <span className="good">{sums.new} mới</span> · {sums.update} cập nhật
                {sums.same ? ` · ${sums.same} giữ nguyên` : ""} · {sums.skip} bỏ qua · <span className={sums.error ? "bad" : ""}>{sums.error} lỗi</span>
                {preview.new_sections.length > 0 && (
                  <span title={preview.new_sections.join("\n")}> · {preview.new_sections.length} section sẽ tạo</span>
                )}
                {preview.dropped_steps > 0 && ` · bỏ ${preview.dropped_steps} dòng bước (nhập dạng Text)`}
                {loading && <span className="small muted"> · đang cập nhật…</span>}
              </p>
              {lock && (
                <Alert tone="warning">
                  {lock}{" "}
                  {errorRows.some((r) => !skipped.has(r.row)) && (
                    <button className="link sm" onClick={() => setSkipped(new Set([...skipped, ...errorRows.map((r) => r.row)]))}>
                      Bỏ chọn {errorRows.length} ca lỗi
                    </button>
                  )}
                </Alert>
              )}
              <div className="tci-row">
                <label className="inline-check">
                  <input type="checkbox" checked={onlyErrors} onChange={(e) => setOnlyErrors(e.target.checked)} /> Chỉ hiện ca lỗi ({errorRows.length})
                </label>
                <span className="tci-grow" />
                {preview.can_approve && (
                  <label className="filter">
                    <span className="small muted">Ca mới ở trạng thái</span>
                    <select value={status} onChange={(e) => setStatus(e.target.value as "draft" | "approved")}>
                      <option value="draft">Nháp</option>
                      <option value="approved">Đã duyệt</option>
                    </select>
                  </label>
                )}
              </div>
              <div className="table-wrap tci-preview">
                <table>
                  <thead>
                    <tr>
                      <th scope="col" className="tc-check">
                        <input
                          type="checkbox"
                          aria-label="Chọn tất cả"
                          checked={shown.length > 0 && shown.every((r) => !skipped.has(r.row))}
                          onChange={(e) => {
                            const nextSet = new Set(skipped);
                            for (const r of shown) {
                              if (e.target.checked) nextSet.delete(r.row);
                              else nextSet.add(r.row);
                            }
                            setSkipped(nextSet);
                          }}
                        />
                      </th>
                      <th scope="col">Dòng</th>
                      <th scope="col">Tiêu đề</th>
                      <th scope="col">Section</th>
                      <th scope="col">Sẽ làm gì</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map((r) => (
                      <tr key={r.row} className={skipped.has(r.row) ? "off" : ""}>
                        <td className="tc-check">
                          <input type="checkbox" aria-label={`Import dòng ${r.row}`} checked={!skipped.has(r.row)} onChange={(e) => tick(r.row, e.target.checked)} />
                        </td>
                        <td className="small muted">{r.row}</td>
                        <td>
                          {r.title || <span className="muted">(không có tiêu đề)</span>}
                          <span className="small muted tci-block">
                            {[r.type ? (TYPE_LABEL[r.type as keyof typeof TYPE_LABEL] ?? r.type) : null, r.priority ? (PRIORITY_LABEL[r.priority as keyof typeof PRIORITY_LABEL] ?? r.priority) : null, r.steps ? `${r.steps} bước` : null]
                              .filter(Boolean)
                              .join(" · ")}
                          </span>
                        </td>
                        <td className="small">{r.section || <span className="muted">gốc của bộ</span>}</td>
                        <td>
                          <Pill tone={ACTION_TONE[r.action]}>{actionText(r)}</Pill>
                        </td>
                      </tr>
                    ))}
                    {!shown.length && (
                      <tr>
                        <td colSpan={5} className="small muted">
                          {onlyErrors ? "Không có ca lỗi." : "File không có ca nào."}
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
              <p className="small muted">Chưa có gì được ghi. Bấm Import thì mọi ca được chọn vào hệ thống trong một lần: lỗi giữa chừng thì không ghi gì.</p>
            </>
          )}
        </div>
      ) : null}
    </Modal>
  );
}
