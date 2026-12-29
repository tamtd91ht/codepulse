"use client";

import { type MutableRefObject, useDeferredValue, useEffect, useMemo, useRef, useState } from "react";

import { CiBadge, CiImportModal, CiResult, FlakyPill } from "@/components/CiImport";
import { BugCount, BugPills, JiraBugPanel, RetestPill, StepBugButton } from "@/components/JiraBug";
import { Modal } from "@/components/CriteriaParts";
import { Icon, IconButton } from "@/components/icons";
import { MoreMenu } from "@/components/MoreMenu";
import { CustomFieldsEditor, customSummary, defaultValues, pickValues, useFields } from "@/components/TestFields";
import { GherkinView } from "@/components/TestcaseBdd";
import { CreatePlanModal } from "@/components/TestPlans";
import { ExploratorySession } from "@/components/TestSession";
import {
  ConfirmModal,
  MilestoneSelect,
  PersonSelect,
  RunRow,
  SelectionPicker,
  StatusBar,
  StatusButtons,
  StatusPill,
  initialPick,
  selectionOf,
  splitKeys,
  useSetupLists,
  useStatuses,
} from "@/components/TestRunParts";
import { CasePicker, CommentModal, RerunModal, RunDonut } from "@/components/TestRunPick";
import { liveSession, needsComment, nextPending, runKey, workload } from "@/lib/testpick";
import { Alert, Card, Drawer, EmptyState, Loading, Segmented } from "@/components/ui";
import { api, qs, useApi, useCanIn } from "@/lib/api";
import { dateTimeMin } from "@/lib/format";
import {
  type CaseType,
  type CustomValues,
  PRIORITY_LABEL,
  type Priority,
  type TestField,
  TYPE_LABEL,
  applicableFields,
  customProblems,
  isEmptyValue,
  paramPairs,
  type Baseline,
} from "@/lib/testcases";
import {
  RESULT_STATUSES,
  SOURCE_LABEL,
  STATUS_KEYS,
  TEST_STATUS_LABEL,
  attachmentUrl,
  durationText,
  errorText,
  refsText,
  sessionElapsed,
  statusClass,
  type Attachment,
  type Counts,
  type PlanOut,
  type ResultStatus,
  type RunOut,
  type Selection,
  type StatusDef,
  type StepView,
  type TestDetail,
  type TestList,
  type TestOut,
  type TestStatus,
} from "@/lib/testruns";
import type { Me } from "@/lib/types";

/*
 * Test run (docs/specs/30 §13.6, API §14.3): runs and plans of a dự án, one run's tests grouped by
 * thư mục with quick and bulk results, and a drawer to execute one test (steps, result per step,
 * history), moving to the next test without closing.
 */

const priorityText = (p: string | null) => (p ? (PRIORITY_LABEL[p as Priority] ?? p) : "—");

function two(x: number) {
  return String(x).padStart(2, "0");
}

function defaultRunName(initial?: CreateRunProps["initial"]): string {
  const d = new Date();
  if (initial?.regression) return `Regression ${initial.regression.days} ngày (${two(d.getDate())}/${two(d.getMonth() + 1)})`;
  return `Test run ${two(d.getDate())}/${two(d.getMonth() + 1)}/${d.getFullYear()}`;
}

/* ---------------- Create / edit a run ---------------- */

type CreateRunProps = {
  projectId: number;
  initial?: { suite_id?: number; case_ids?: number[]; section_ids?: number[]; regression?: { days: number; target_branch?: string }; baseline_id?: number };
  onClose: () => void;
  onCreated: (runId: number) => void;
};

export function CreateRunModal({ projectId, initial, onClose, onCreated }: CreateRunProps) {
  const { milestones, people } = useSetupLists(projectId);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [milestone, setMilestone] = useState<number | null>(null);
  const [assignee, setAssignee] = useState<number | null>(null);
  const [refs, setRefs] = useState("");
  const [pick, setPick] = useState(() => initialPick(initial as Selection | undefined));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // §15.13 G9: tests taken from a baseline (frozen content) instead of the live cases.
  const preset = !!initial?.case_ids?.length || !!initial?.regression;
  const [source, setSource] = useState<"suite" | "baseline">(initial?.baseline_id ? "baseline" : "suite");
  const [baselineId, setBaselineId] = useState<number | null>(initial?.baseline_id ?? null);
  const baselines = useApi<Baseline[]>(source === "baseline" ? `/testcases/baselines?business_project_id=${projectId}` : null);
  const baseline = baselines.data?.find((b) => b.id === baselineId) ?? null;
  const fromBaseline = source === "baseline" && !preset;
  useEffect(() => {
    if (baseline) setPick((p) => ({ ...p, mode: p.mode === "preset" ? "all" : p.mode, suite: baseline.suite_id, sections: p.suite === baseline.suite_id ? p.sections : [] }));
  }, [baseline]);
  // docs/specs/30b §12.2: without a preset or a baseline the cases are ticked one by one.
  const byTick = !preset && !fromBaseline;
  const [ticked, setTicked] = useState<Set<number>>(new Set());
  const atSuite = initial?.suite_id ?? null;
  const atSection = initial?.section_ids?.[0] ?? null;
  const opensAt = useMemo(() => (atSuite ? { suite: atSuite, section: atSection } : undefined), [atSuite, atSection]);
  const selection = byTick
    ? ticked.size
      ? ({ case_ids: [...ticked] } as Selection)
      : null
    : fromBaseline && !baseline
      ? null
      : selectionOf(pick, initial as Selection | undefined);

  const submit = async () => {
    if (!selection) return;
    setBusy(true);
    setError(null);
    try {
      const run = await api.post<RunOut>("/testcases/runs", {
        business_project_id: projectId,
        name: name.trim() || undefined,
        description: description.trim() || undefined,
        milestone_id: milestone ?? undefined,
        assigned_to: assignee ?? undefined,
        refs: splitKeys(refs),
        selection,
        ...(fromBaseline && baseline ? { baseline_id: baseline.id } : {}),
      });
      onCreated(run.id);
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  };

  return (
    <Modal
      title="Tạo test run"
      onClose={onClose}
      busy={busy}
      width={byTick ? 1040 : 640}
      footer={
        <>
          <button type="button" onClick={onClose} disabled={busy}>
            Huỷ
          </button>
          <button type="button" className="primary" onClick={() => void submit()} disabled={busy || !selection}>
            {busy ? "Đang tạo…" : byTick && ticked.size ? `Tạo test run (${ticked.size} ca)` : "Tạo test run"}
          </button>
        </>
      }
    >
      <div className="adm-form">
        {error && <Alert tone="error">{error}</Alert>}
        <label className="adm-field">
          <span className="small muted">Tên</span>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder={defaultRunName(initial)} />
        </label>
        <label className="adm-field">
          <span className="small muted">Mô tả</span>
          <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
        </label>
        <div className="tr-form-row">
          <label className="adm-field">
            <span className="small muted">Milestone</span>
            <MilestoneSelect value={milestone} onChange={setMilestone} milestones={milestones.data} />
          </label>
          <label className="adm-field">
            <span className="small muted">Giao cho</span>
            <PersonSelect value={assignee} onChange={setAssignee} people={people.data} />
          </label>
        </div>
        <label className="adm-field">
          <span className="small muted">Mã Jira (References)</span>
          <input value={refs} onChange={(e) => setRefs(e.target.value)} placeholder="ABC-12, ABC-15" />
        </label>
        {!preset && (
          <div className="adm-field">
            <span className="small muted">Nguồn testcase</span>
            <Segmented
              label="Nguồn testcase"
              value={source}
              onChange={setSource}
              options={[
                { value: "suite", label: "Testcase hiện tại" },
                { value: "baseline", label: "Từ baseline" },
              ]}
            />
          </div>
        )}
        {fromBaseline && (
          <label className="adm-field">
            <span className="small muted">Baseline</span>
            <select value={baselineId ?? ""} onChange={(e) => setBaselineId(e.target.value ? Number(e.target.value) : null)} disabled={!baselines.data}>
              <option value="">{baselines.data ? (baselines.data.length ? "Chọn baseline…" : "Dự án chưa có baseline") : baselines.error ? "Không tải được baseline" : "Đang tải…"}</option>
              {(baselines.data ?? []).map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name} · {b.suite_name ?? `bộ #${b.suite_id}`} ({b.case_count} testcase)
                </option>
              ))}
            </select>
            {baselines.error && <span className="small bad">Lỗi: {baselines.error.message}</span>}
            <span className="small muted">Nội dung test lấy từ bản chụp của baseline và không đổi theo testcase hiện tại, kể cả khi run đang mở.</span>
          </label>
        )}
        {!preset && (
          // Kept mounted while "Từ baseline" is looked at: coming back finds the ticks as they were.
          <div className="adm-field" hidden={!byTick}>
            <span className="small muted">Testcase của run: tick từng ca, cả section hoặc cả bộ. Tập ca được chốt lúc tạo; ca thêm vào bộ sau đó không tự vào run.</span>
            <CasePicker projectId={projectId} picked={ticked} onChange={setTicked} initial={opensAt} />
          </div>
        )}
        {!byTick && (!fromBaseline || baseline) && (
          <SelectionPicker projectId={projectId} pick={pick} onChange={setPick} initial={initial as Selection | undefined} fixedSuite={fromBaseline ? baseline?.suite_id : undefined} />
        )}
      </div>
    </Modal>
  );
}

function EditRunModal({ run, onClose, onSaved }: { run: RunOut; onClose: () => void; onSaved: () => void }) {
  const { milestones, people } = useSetupLists(run.business_project_id);
  const [name, setName] = useState(run.name);
  const [description, setDescription] = useState(run.description ?? "");
  const [milestone, setMilestone] = useState<number | null>(run.milestone_id);
  const [assignee, setAssignee] = useState<number | null>(run.assigned_to?.id ?? null);
  const [refs, setRefs] = useState(refsText(run.refs));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.patch(`/testcases/runs/${run.id}`, {
        name: name.trim() || run.name,
        description: description.trim() || null,
        milestone_id: milestone,
        assigned_to: assignee,
        refs: splitKeys(refs),
      });
      onSaved();
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  };
  return (
    <Modal
      title={`Sửa ${run.key}`}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button type="button" onClick={onClose} disabled={busy}>
            Huỷ
          </button>
          <button type="button" className="primary" onClick={() => void submit()} disabled={busy || !name.trim()}>
            Lưu
          </button>
        </>
      }
    >
      <div className="adm-form">
        {error && <Alert tone="error">{error}</Alert>}
        <label className="adm-field">
          <span className="small muted">Tên</span>
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="adm-field">
          <span className="small muted">Mô tả</span>
          <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
        </label>
        <div className="tr-form-row">
          <label className="adm-field">
            <span className="small muted">Milestone</span>
            <MilestoneSelect value={milestone} onChange={setMilestone} milestones={milestones.data} />
          </label>
          <label className="adm-field">
            <span className="small muted">Giao cho</span>
            <PersonSelect value={assignee} onChange={setAssignee} people={people.data} />
          </label>
        </div>
        <label className="adm-field">
          <span className="small muted">Mã Jira (References)</span>
          <input value={refs} onChange={(e) => setRefs(e.target.value)} />
        </label>
      </div>
    </Modal>
  );
}

function AddCasesModal({ run, onClose, onSaved }: { run: RunOut; onClose: () => void; onSaved: () => void }) {
  const [pick, setPick] = useState(() => initialPick(null));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // A run from a baseline takes more cases of that baseline only: the older picker knows how.
  const frozen = !!run.baseline_id || run.source === "baseline";
  const [ticked, setTicked] = useState<Set<number>>(new Set());
  const inRun = useApi<TestList>(frozen ? null : `/testcases/runs/${run.id}/tests`);
  const have = useMemo(() => new Set((inRun.data?.items ?? []).flatMap((t) => (t.case_id != null ? [t.case_id] : []))), [inRun.data]);
  const fresh = [...ticked].filter((id) => !have.has(id));
  const selection = frozen ? selectionOf(pick, null) : fresh.length ? ({ case_ids: fresh } as Selection) : null;
  const submit = async () => {
    if (!selection) return;
    setBusy(true);
    setError(null);
    try {
      await api.patch(`/testcases/runs/${run.id}`, { add: selection });
      onSaved();
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  };
  return (
    <Modal
      title={`Thêm testcase vào ${run.key}`}
      onClose={onClose}
      busy={busy}
      width={frozen ? 600 : 1040}
      footer={
        <>
          <button type="button" onClick={onClose} disabled={busy}>
            Huỷ
          </button>
          <button type="button" className="primary" onClick={() => void submit()} disabled={busy || !selection}>
            Thêm
          </button>
        </>
      }
    >
      <div className="adm-form">
        {error && <Alert tone="error">{error}</Alert>}
        {frozen ? (
          <>
            <p className="small muted">Testcase đã có trong run được bỏ qua.</p>
            <SelectionPicker projectId={run.business_project_id} pick={pick} onChange={setPick} />
          </>
        ) : (
          <CasePicker projectId={run.business_project_id} picked={ticked} onChange={setTicked} exclude={have} />
        )}
      </div>
    </Modal>
  );
}

/* ---------------- Tab "Test run": runs and plans ---------------- */

export function RunsTab({
  projectId,
  canEdit,
  onOpenRun,
  onOpenPlan,
}: {
  projectId: number;
  canEdit: boolean;
  onOpenRun: (id: number) => void;
  onOpenPlan: (id: number) => void;
}) {
  const [state, setState] = useState<"open" | "completed">("open");
  const runs = useApi<RunOut[]>(`/testcases/runs?business_project_id=${projectId}&state=${state}`, { keepPreviousData: true });
  const plans = useApi<PlanOut[]>(`/testcases/plans?business_project_id=${projectId}&state=${state}`, { keepPreviousData: true });
  const [creating, setCreating] = useState<"run" | "plan" | "ci" | null>(null);
  // docs/specs/30b §12.1: find a run by name / key, milestone, assignee and when it was made.
  const { milestones, people } = useSetupLists(projectId);
  const [search, setSearch] = useState("");
  const [milestone, setMilestone] = useState<number | null>(null);
  const [assignee, setAssignee] = useState<number | null>(null);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [closing, setClosing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const needle = search.trim().toLowerCase();
  const filtered = !!(needle || milestone || assignee || from || to);
  const single = (runs.data ?? []).filter(
    (r) =>
      r.plan_id == null &&
      (!needle || `${r.key} ${r.name}`.toLowerCase().includes(needle)) &&
      (!milestone || r.milestone_id === milestone) &&
      (!assignee || r.assigned_to?.id === assignee) &&
      (!from || localDay(r.created_at) >= from) &&
      (!to || localDay(r.created_at) <= to),
  );
  const chosen = single.filter((r) => selected.has(r.id));
  const untested = chosen.reduce((sum, r) => sum + (r.counts.untested ?? 0), 0);
  const closeChosen = async () => {
    setBusy(true);
    setError(null);
    try {
      const done = await api.post<{ changed: number }>("/testcases/runs/close", { business_project_id: projectId, run_ids: chosen.map((r) => r.id) });
      setNotice(done.changed === chosen.length ? `Đã đóng ${done.changed} run.` : `Đã đóng ${done.changed} run; ${chosen.length - done.changed} run đã được đóng từ trước.`);
      setSelected(new Set());
      setClosing(false);
      void runs.mutate();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="tr-tab">
      <div className="toolbar">
        <Segmented
          label="Trạng thái"
          value={state}
          onChange={(v) => {
            setState(v);
            setSelected(new Set());
          }}
          options={[
            { value: "open", label: "Đang mở" },
            { value: "completed", label: "Đã đóng" },
          ]}
        />
        <span className="spacer" />
        {canEdit && (
          <>
            <button type="button" className="sm" onClick={() => setCreating("ci")}>
              <Icon name="upload" size={14} /> Nhập kết quả CI
            </button>
            <button type="button" className="sm" onClick={() => setCreating("plan")}>
              <Icon name="folder" size={14} /> Tạo test plan
            </button>
            <button type="button" className="sm primary" onClick={() => setCreating("run")}>
              <Icon name="plus" size={14} /> Tạo test run
            </button>
          </>
        )}
      </div>
      <div className="tr-filter-row">
        <label className="filter tr-search">
          <span className="small muted">Tìm</span>
          <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Tên hoặc mã R…" />
        </label>
        <label className="filter">
          <span className="small muted">Milestone</span>
          <MilestoneSelect value={milestone} onChange={setMilestone} milestones={milestones.data} />
        </label>
        <label className="filter">
          <span className="small muted">Người được giao</span>
          <PersonSelect value={assignee} onChange={setAssignee} people={people.data} empty="Mọi người" />
        </label>
        <label className="filter">
          <span className="small muted">Tạo từ ngày</span>
          <input type="date" value={from} max={to || undefined} onChange={(e) => setFrom(e.target.value)} />
        </label>
        <label className="filter">
          <span className="small muted">đến ngày</span>
          <input type="date" value={to} min={from || undefined} onChange={(e) => setTo(e.target.value)} />
        </label>
        {filtered && (
          <button
            type="button"
            className="sm ghost"
            onClick={() => {
              setSearch("");
              setMilestone(null);
              setAssignee(null);
              setFrom("");
              setTo("");
            }}
          >
            Xoá lọc
          </button>
        )}
      </div>
      {notice && (
        <Alert tone="success" onClose={() => setNotice(null)}>
          {notice}
        </Alert>
      )}
      {chosen.length > 0 && (
        <div className="bulk-bar" role="region" aria-label="Thao tác hàng loạt">
          <strong className="small">
            Đã chọn {chosen.length} run{selected.size > chosen.length ? ` (${selected.size - chosen.length} run khác đang bị bộ lọc ẩn, không tính)` : ""}
          </strong>
          <button type="button" className="sm" onClick={() => setClosing(true)} disabled={busy}>
            <Icon name="checkCircle" size={14} /> Đóng run
          </button>
          <span className="spacer" />
          <button type="button" className="sm ghost" onClick={() => setSelected(new Set())}>
            Bỏ chọn
          </button>
        </div>
      )}
      {!runs.data || !plans.data ? (
        <Loading error={runs.error ?? plans.error} rows={5} />
      ) : !single.length && !plans.data.length && !filtered ? (
        <EmptyState icon="clipboardCheck" title={state === "open" ? "Chưa có test run nào đang mở" : "Chưa có test run nào đã đóng"}>
          {state === "open" && canEdit
            ? "Tạo test run từ một bộ, thư mục, bộ lọc, hoặc từ danh sách Cần test lại; test plan gom nhiều run theo cấu hình."
            : undefined}
        </EmptyState>
      ) : (
        <>
          {plans.data.length > 0 && (
            <Card title={`Test plan (${plans.data.length})`} id="tr-plans">
              <ul className="tr-list">
                {plans.data.map((p) => (
                  <li key={p.id} className="tr-item">
                    <div className="tr-item-main">
                      <div className="tr-item-title">
                        <span className="tr-key">{p.key}</span>
                        <button type="button" className="link" onClick={() => onOpenPlan(p.id)}>
                          {p.name}
                        </button>
                        {p.completed_at && <span className="pill">Đã đóng</span>}
                      </div>
                      <div className="small muted tr-item-meta">
                        <span>{Array.isArray(p.runs) ? p.runs.length : p.runs} run</span>
                        {p.milestone_name && <span>Milestone: {p.milestone_name}</span>}
                        <span>Tạo {dateTimeMin(p.created_at)}</span>
                      </div>
                    </div>
                    <StatusBar counts={p.counts} compact />
                  </li>
                ))}
              </ul>
            </Card>
          )}
          <Card title={`Test run (${single.length})`} id="tr-runs" subtitle="Run thuộc plan nằm trong trang của plan">
            {single.length ? (
              <ul className="tr-list">
                {single.map((r) => (
                  <RunRow
                    key={r.id}
                    run={r}
                    onOpen={onOpenRun}
                    select={
                      canEdit && state === "open" && r.can_edit
                        ? {
                            on: selected.has(r.id),
                            set: (on) => {
                              const next = new Set(selected);
                              if (on) next.add(r.id);
                              else next.delete(r.id);
                              setSelected(next);
                            },
                          }
                        : undefined
                    }
                  />
                ))}
              </ul>
            ) : (
              <p className="small muted">{filtered ? "Không có run nào khớp bộ lọc." : "Không có run lẻ nào."}</p>
            )}
          </Card>
        </>
      )}
      {closing && (
        <ConfirmModal title={`Đóng ${chosen.length} test run?`} confirmLabel={`Đóng ${chosen.length} run`} busy={busy} error={error} onClose={() => (setClosing(false), setError(null))} onConfirm={() => void closeChosen()}>
          Run đã đóng thì không ghi thêm kết quả, không thêm / bớt testcase, và không mở lại được. Nội dung testcase được chốt như lúc đóng.
          <p>{chosen.map((r) => `${r.key} ${r.name}`).join("; ")}</p>
          {untested > 0 && (
            <p>
              <strong>Còn {untested} test chưa chạy trong các run này.</strong>
            </p>
          )}
        </ConfirmModal>
      )}
      {creating === "run" && (
        <CreateRunModal
          projectId={projectId}
          onClose={() => setCreating(null)}
          onCreated={(id) => {
            setCreating(null);
            void runs.mutate();
            onOpenRun(id);
          }}
        />
      )}
      {creating === "ci" && (
        <CiImportModal
          projectId={projectId}
          onClose={() => {
            setCreating(null);
            void runs.mutate();
          }}
          onOpenRun={(id) => {
            setCreating(null);
            void runs.mutate();
            onOpenRun(id);
          }}
        />
      )}
      {creating === "plan" && (
        <CreatePlanModal
          projectId={projectId}
          onClose={() => setCreating(null)}
          onCreated={(id) => {
            setCreating(null);
            void plans.mutate();
            onOpenPlan(id);
          }}
        />
      )}
    </div>
  );
}

/* ---------------- One run ---------------- */

type Dialog = "edit" | "add" | "close" | "delete" | "remove" | "rerun" | null;

/** "2026-12-29" of a moment, in the reader's own time zone (as the list shows it). */
function localDay(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
}

/** Rows drawn at once; a longer run shows more on demand. */
const ROWS_STEP = 300;
/** The whole list is read again this often at most; sooner when the run's counts change. */
const LIST_MS = 60_000;

/** Others record results in the same run: what they wrote shows up without a reload. */
const LIVE_MS = 10_000;

export function RunView({
  runId,
  projectId,
  onBack,
  onOpenPlan,
  onOpenRun,
}: {
  runId: number;
  projectId: number;
  onBack: () => void;
  onOpenPlan?: (id: number) => void;
  onOpenRun?: (id: number) => void;
}) {
  const { data: me } = useApi<Me>("/auth/me");
  const mayExport = useCanIn("tests.export", projectId);
  const [live, setLive] = useState(true);
  const run = useApi<RunOut>(`/testcases/runs/${runId}`, { refreshInterval: live ? LIVE_MS : 0 });
  const { people } = useSetupLists(projectId);
  const { defs: statuses } = useStatuses(projectId);
  const [status, setStatus] = useState<string>("");
  const [assignee, setAssignee] = useState<number | null>(null);
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim().toLowerCase());
  // Every test of the run, filtered here: the ring and the workload count them all.
  // The run (small) is asked every 10 s; the list only when its counts moved, or once a minute.
  const tests = useApi<TestList>(`/testcases/runs/${runId}/tests`, { keepPreviousData: true, refreshInterval: live ? LIST_MS : 0 });
  const closedAt = run.data?.completed_at;
  const runGone = run.error?.status === 404;
  useEffect(() => setLive(!closedAt && !runGone), [closedAt, runGone]);
  const countsSig = run.data ? JSON.stringify(run.data.counts) : "";
  const seenSig = useRef("");
  const ownReload = useRef(false);
  const reloadTests = tests.mutate;
  useEffect(() => {
    if (!countsSig) return;
    if (seenSig.current && seenSig.current !== countsSig && !ownReload.current) void reloadTests();
    ownReload.current = false;
    seenSig.current = countsSig;
  }, [countsSig, reloadTests]);
  // The ring counts the tests of the list shown under it, so the two never disagree.
  const listCounts = useMemo(() => {
    const items = tests.data?.items;
    if (!items) return null;
    const out: Counts = { untested: 0, passed: 0, failed: 0, blocked: 0, retest: 0, skipped: 0, total: items.length };
    for (const t of items) out[t.status] = (out[t.status] ?? 0) + 1;
    return out;
  }, [tests.data]);
  const [rows, setRows] = useState(ROWS_STEP);
  useEffect(() => setRows(ROWS_STEP), [status, assignee, q]);
  const shownTests = useMemo(
    () =>
      (tests.data?.items ?? []).filter(
        (t) =>
          (!status || (status === "needs_retest" ? !!t.needs_retest : t.status === status)) &&
          (assignee === null || t.assigned_to?.id === assignee) &&
          (!q || `${t.key} ${t.case_key ?? ""} ${t.title} ${t.section ?? ""}`.toLowerCase().includes(q)),
      ),
    [tests.data, status, assignee, q],
  );
  const loads = useMemo(() => workload(tests.data?.items ?? []), [tests.data]);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [open, setOpen] = useState<number | null>(null);
  // A status asked from the list for a test that must say why: the drawer opens with it chosen.
  const [want, setWant] = useState<ResultStatus | null>(null);
  const [bulkWant, setBulkWant] = useState<ResultStatus | null>(null);
  // Tests recorded since the list was last read: "& tiếp" never comes back to them.
  const recorded = useRef<Set<number>>(new Set());
  const stoodAt = useRef(0);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const r = run.data;
  const completed = !!r?.completed_at;

  // Grouped by thư mục, in the order the server lists them; the drawer walks the same order.
  const groups = useMemo(() => {
    const out: { section: string; items: TestOut[] }[] = [];
    for (const t of shownTests) {
      const section = t.section || "Không thư mục";
      const last = out[out.length - 1];
      const found = last?.section === section ? last : out.find((g) => g.section === section);
      if (found) found.items.push(t);
      else out.push({ section, items: [t] });
    }
    return out;
  }, [shownTests]);
  // Only the first rows are drawn; the drawer and "& tiếp" still walk every test.
  const drawn = useMemo(() => {
    let left = rows;
    const out: { section: string; items: TestOut[]; total: number }[] = [];
    for (const g of groups) {
      if (left <= 0) break;
      out.push({ section: g.section, items: g.items.length <= left ? g.items : g.items.slice(0, left), total: g.items.length });
      left -= g.items.length;
    }
    return out;
  }, [groups, rows]);
  const order = useMemo(() => groups.flatMap((g) => g.items.map((t) => t.id)), [groups]);
  const shownOrder = useMemo(() => groups.flatMap((g) => g.items.map((t) => ({ id: t.id, status: t.status }))), [groups]);

  useEffect(() => {
    // Drop selections that the filters hid.
    const shown = new Set(order);
    setSelected((s) => ([...s].every((id) => shown.has(id)) ? s : new Set([...s].filter((id) => shown.has(id)))));
    // The list is fresh again: nothing recorded is unknown to it.
    recorded.current = new Set();
  }, [order]);

  const refresh = () => {
    ownReload.current = true; // the list is read here: the counts moving need not read it again
    void tests.mutate();
    void run.mutate();
  };

  // Deleted while it was open: the screen stays (a result being typed can still be copied).
  const deleted = run.error?.status === 404;
  if (deleted && !run.data)
    return (
      <EmptyState icon="alert" title="Không tìm thấy test run">
        <button type="button" className="link" onClick={onBack}>
          Về danh sách test run
        </button>
      </EmptyState>
    );
  if (!r) return <Loading error={run.error} rows={6} />;

  // §15 G6: the server says who records any test ("chỉ người được giao" narrows it to managers).
  const recordAll = r.can_record_all ?? r.can_edit;
  const canRecord = (t: TestOut) => !completed && (recordAll || (!!me && (t.assigned_to?.id === me.id || r.assigned_to?.id === me.id)));
  const anyRecord = !completed && !deleted && (recordAll || (tests.data?.items ?? []).some(canRecord));
  const mine = !!me && assignee === me.id;
  const counts = listCounts ?? r.counts;
  const editable = r.can_edit && !completed && !deleted;

  const act = async (fn: () => Promise<unknown>, after?: () => void) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      after?.();
      refresh();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const quick = (t: TestOut, s: ResultStatus) => {
    if (needsComment(s)) {
      // Failed and Blocked say why (30b §12.3): the form opens with the status chosen.
      setWant(s);
      setOpen(t.id);
      return;
    }
    void act(() => api.post(`/testcases/tests/${t.id}/results`, { status: s }));
  };
  const bulk = (body: { status?: ResultStatus; assigned_to?: number | null; comment?: string }) => {
    if (needsComment(body.status) && !body.comment) {
      setError(null);
      setBulkWant(body.status ?? null);
      return;
    }
    void act(
      () => api.post(`/testcases/runs/${r.id}/results`, { test_ids: [...selected], ...body }),
      () => (setSelected(new Set()), setBulkWant(null)),
    );
  };

  const startHere = () => {
    const first = shownTests.find((t) => (t.status === "untested" || t.status === "retest") && canRecord(t)) ?? shownTests[0];
    if (first) setOpen(first.id);
  };

  // "Select all" takes the rows on screen the viewer may record, never tests not drawn.
  const allIds = drawn.flatMap((g) => g.items.filter(canRecord).map((t) => t.id));
  const allChecked = allIds.length > 0 && allIds.every((id) => selected.has(id));

  return (
    <div className="tr-tab">
      <div className="tr-view-head">
        <button type="button" className="ghost sm" onClick={onBack}>
          <Icon name="chevronLeft" size={14} /> Test run
        </button>
        <div className="tr-view-title">
          <span className="tr-key">{r.key}</span>
          <h2>{r.name}</h2>
          {completed && <span className="pill">Đã đóng {dateTimeMin(r.completed_at)}</span>}
        </div>
        <div className="tr-view-actions">
          {editable && (
            <>
              <IconButton icon="edit" label="Sửa run" onClick={() => setDialog("edit")} />
              <button type="button" className="sm" onClick={() => setDialog("add")}>
                <Icon name="plus" size={14} /> Thêm testcase
              </button>
            </>
          )}
          {!completed && anyRecord && (
            <button type="button" className="sm primary ink" onClick={startHere} disabled={!shownTests.length}>
              <Icon name="clipboardCheck" size={14} /> Chạy test
            </button>
          )}
          <MoreMenu
            items={[
              ...(mayExport
                ? [
                    {
                      icon: "download" as const,
                      label: "Xuất kết quả (Excel)",
                      run: () => {
                        window.location.href = `/api/v1/testcases/runs/${r.id}/export`;
                      },
                    },
                    {
                      icon: "download" as const,
                      label: "Xuất kết quả (CSV)",
                      run: () => {
                        window.location.href = `/api/v1/testcases/runs/${r.id}/export?format=csv`;
                      },
                    },
                  ]
                : []),
              ...(r.can_edit ? [{ icon: "sync" as const, label: "Chạy lại…", run: () => setDialog("rerun") }] : []),
              ...(editable ? [{ icon: "checkCircle" as const, label: "Đóng run", run: () => setDialog("close") }] : []),
              ...((r.can_delete ?? r.can_edit) ? [{ icon: "remove" as const, label: "Xoá run", danger: true, run: () => setDialog("delete") }] : []),
            ]}
          />
        </div>
      </div>
      <div className="small muted tr-item-meta tr-view-meta">
        {typeof r.source_meta?.rerun_left_out === "number" && r.source_meta.rerun_left_out > 0 && (
          <span title="Testcase đã lưu trữ, lỗi thời, đã xoá hoặc bộ không còn dùng chung">{r.source_meta.rerun_left_out} ca của run gốc không sang được</span>
        )}
        {r.plan_id && (
          <span>
            Plan:{" "}
            {onOpenPlan ? (
              <button type="button" className="link" onClick={() => onOpenPlan(r.plan_id!)}>
                {r.plan_name}
              </button>
            ) : (
              r.plan_name
            )}
          </span>
        )}
        {r.config && <span>Cấu hình: {r.config}</span>}
        {r.milestone_name && <span>Milestone: {r.milestone_name}</span>}
        {r.baseline_id ? (
          <span className="pill info" title="Nội dung test lấy từ baseline, không đổi theo testcase hiện tại">
            <Icon name="pin" size={12} /> Baseline: {r.baseline_name ?? `#${r.baseline_id}`}
          </span>
        ) : null}
        <span>{r.assigned_to ? `Giao: ${r.assigned_to.name}` : "Chưa giao"}</span>
        {refsText(r.refs) && <span>Jira: {refsText(r.refs)}</span>}
        <span>Nguồn: {SOURCE_LABEL[r.source] ?? r.source}</span>
        {typeof r.source_meta?.rerun_of === "number" && (
          <span>
            Chạy lại từ{" "}
            {onOpenRun ? (
              <button type="button" className="link" onClick={() => onOpenRun(r.source_meta!.rerun_of as number)}>
                {String(r.source_meta.rerun_of_key ?? `R${r.source_meta.rerun_of}`)}
              </button>
            ) : (
              String(r.source_meta.rerun_of_key ?? `R${r.source_meta.rerun_of}`)
            )}
          </span>
        )}
        <span>
          Tạo {dateTimeMin(r.created_at)}
          {r.created_by ? ` bởi ${r.created_by.name}` : ""}
        </span>
      </div>
      {r.description && <p className="small tr-desc">{r.description}</p>}
      <div className="card tr-summary">
        <RunDonut counts={counts} statuses={statuses} active={status} onPick={setStatus} />
        {loads.length > 0 && (loads.length > 1 || loads[0].id !== null) && (
          <ul className="trd-load small" aria-label="Khối lượng theo người được giao">
            {loads.map((l) => (
              <li key={l.id ?? 0}>
                <button type="button" className="link" disabled={l.id === null} aria-pressed={l.id !== null && assignee === l.id} onClick={() => setAssignee(assignee === l.id ? null : l.id)} title={l.id === null ? undefined : "Lọc theo người này"}>
                  {l.name}
                </button>{" "}
                <strong>
                  {l.done}/{l.total}
                </strong>{" "}
                <span className="muted">đã chạy</span>
              </li>
            ))}
          </ul>
        )}
        {(!!r.elapsed_total_s || !!r.remaining_estimate_s || r.assigned_only) && (
          <p className="small muted tr-item-meta">
            {!!r.elapsed_total_s && <span>Đã chạy {durationText(r.elapsed_total_s)}</span>}
            {!completed && !!r.remaining_estimate_s && <span>Còn lại ước tính {durationText(r.remaining_estimate_s)}</span>}
            {r.assigned_only && <span>Chỉ người được giao ghi kết quả</span>}
          </p>
        )}
      </div>
      {error && (
        <Alert tone="error" onClose={() => setError(null)}>
          {error}
        </Alert>
      )}
      {deleted && <Alert tone="error">Test run này vừa bị xoá: không ghi thêm kết quả được nữa. Nội dung đang gõ dở vẫn còn trên màn hình để chép lại.</Alert>}
      {!deleted && (run.error || tests.error) && tests.data && (
        <Alert tone="warning">
          Không tải lại được số liệu mới ({(run.error ?? tests.error)?.message}): màn hình đang hiện số liệu cũ.{" "}
          <button type="button" className="link" onClick={refresh}>
            Thử lại
          </button>
        </Alert>
      )}
      <div className="toolbar filters">
        <label className="filter">
          <span className="small muted">Trạng thái</span>
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Tất cả</option>
            {[...statuses.filter((s) => s.key !== "untested"), ...statuses.filter((s) => s.key === "untested")]
              .filter((s) => !s.archived || (counts[s.key] ?? 0) > 0)
              .map((s) => (
                <option key={s.key} value={s.key}>
                  {s.name} ({counts[s.key] ?? 0})
                </option>
              ))}
            {!r.completed_at && <option value="needs_retest">Cần retest (bug đã đóng)</option>}
          </select>
        </label>
        <label className="filter">
          <span className="small muted">Người được giao</span>
          <PersonSelect value={assignee} onChange={setAssignee} people={people.data} empty="Mọi người" />
        </label>
        {me && (
          <button type="button" className="tr-chip" aria-pressed={mine} onClick={() => setAssignee(mine ? null : me.id)}>
            Của tôi
          </button>
        )}
        <label className="filter tr-search">
          <span className="small muted">Tìm</span>
          <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Tên, mã T / C…" />
        </label>
      </div>
      {selected.size > 0 && (
        <div className="bulk-bar" role="region" aria-label="Thao tác hàng loạt">
          <strong className="small">Đã chọn {selected.size}</strong>
          <span className="small muted">Đặt trạng thái:</span>
          <StatusButtons value={null} onChange={(s) => bulk({ status: s })} disabled={busy} size="sm" statuses={statuses} />
          {me && (
            <button type="button" className="sm ghost" onClick={() => bulk({ assigned_to: me.id })} disabled={busy}>
              Giao cho tôi
            </button>
          )}
          {r.can_edit && (
            <label className="tr-inline small">
              <span className="muted">Giao cho</span>
              <select
                value=""
                disabled={busy}
                onChange={(e) => {
                  if (e.target.value === "") return;
                  bulk({ assigned_to: e.target.value === "none" ? null : Number(e.target.value) });
                }}
              >
                <option value="">Chọn…</option>
                <option value="none">Bỏ giao</option>
                {(people.data ?? []).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <span className="spacer" />
          {editable && (
            <button type="button" className="sm ghost tc-danger" onClick={() => setDialog("remove")} disabled={busy}>
              <Icon name="remove" size={14} /> Bỏ khỏi run
            </button>
          )}
          <button type="button" className="sm ghost" onClick={() => setSelected(new Set())}>
            Bỏ chọn
          </button>
        </div>
      )}
      <div className="card tr-tests-card">
        {!tests.data ? (
          <Loading error={tests.error} rows={6} />
        ) : !shownTests.length ? (
          <EmptyState icon="search" title={status || assignee || q ? "Không có test nào khớp bộ lọc" : "Run chưa có test nào"}>
            {editable && !status && !assignee && !q ? "Bấm “Thêm testcase” để đưa testcase vào run." : undefined}
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table className="tc-table tr-tests">
              <thead>
                <tr>
                  {anyRecord && (
                    <th className="tc-check">
                      <input
                        type="checkbox"
                        aria-label="Chọn tất cả test"
                        checked={allChecked}
                        onChange={(e) => setSelected(e.target.checked ? new Set(allIds) : new Set())}
                      />
                    </th>
                  )}
                  <th>Test</th>
                  <th>Testcase</th>
                  <th>Ưu tiên</th>
                  <th>Type</th>
                  <th>Giao cho</th>
                  <th>Trạng thái</th>
                  <th>Test lần cuối</th>
                  {anyRecord && <th aria-label="Ghi nhanh" />}
                </tr>
              </thead>
              <tbody>
                {drawn.map((g) => (
                  <GroupRows
                    bp={projectId}
                    key={g.section}
                    section={g.section}
                    total={g.total}
                    items={g.items}
                    cols={anyRecord ? 9 : 7}
                    anyRecord={anyRecord}
                    selected={selected}
                    onSelect={(id, on) => {
                      const next = new Set(selected);
                      if (on) next.add(id);
                      else next.delete(id);
                      setSelected(next);
                    }}
                    canRecord={canRecord}
                    onOpen={setOpen}
                    onQuick={quick}
                    busy={busy}
                    statuses={statuses}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
        {shownTests.length > rows && (
          <p className="small muted">
            Đang hiện {rows} / {shownTests.length} test.{" "}
            <button type="button" className="link" onClick={() => setRows(rows + ROWS_STEP)}>
              Hiện thêm {Math.min(ROWS_STEP, shownTests.length - rows)}
            </button>{" "}
            ·{" "}
            <button type="button" className="link" onClick={() => setRows(shownTests.length)}>
              Hiện tất cả
            </button>
          </p>
        )}
        {tests.data && shownTests.length > 0 && tests.data.items.length > shownTests.length && (
          <p className="small muted">
            Hiện {shownTests.length} / {tests.data.items.length} test.{" "}
            <button type="button" className="link" onClick={() => (setStatus(""), setAssignee(null), setSearch(""))}>
              Bỏ lọc
            </button>
          </p>
        )}
      </div>
      {open !== null && (
        <TestDrawer
          testId={open}
          order={order}
          people={people.data}
          statuses={statuses}
          onNavigate={(id) => {
            const at = shownOrder.findIndex((t) => t.id === id);
            if (at >= 0) stoodAt.current = at;
            setWant(null);
            setOpen(id);
          }}
          onClose={() => (setWant(null), setOpen(null))}
          onChanged={refresh}
          nextOf={(id) => {
            recorded.current.add(id);
            // Those the viewer may record, and not the ones just recorded.
            const may = new Set(shownTests.filter(canRecord).map((t) => t.id));
            const walk = shownOrder.filter((t) => t.id === id || (may.has(t.id) && !recorded.current.has(t.id)));
            const at = walk.findIndex((t) => t.id === id);
            if (at >= 0) stoodAt.current = at;
            // Gone from a filtered list: on from where it stood, not from the top.
            return nextPending(walk, id, stoodAt.current);
          }}
          initialStatus={want}
        />
      )}
      {bulkWant && (
        <CommentModal
          title={`Ghi ${TEST_STATUS_LABEL[bulkWant]} cho ${selected.size} test`}
          status={bulkWant}
          busy={busy}
          error={error}
          onClose={() => setBulkWant(null)}
          onSave={(comment) => bulk({ status: bulkWant, comment })}
        />
      )}
      {dialog === "rerun" && (
        <RerunModal
          run={r}
          statuses={statuses}
          onClose={() => setDialog(null)}
          onCreated={(made) => {
            setDialog(null);
            if (onOpenRun) onOpenRun(made.id);
            else onBack();
          }}
        />
      )}
      {dialog === "edit" && (
        <EditRunModal
          run={r}
          onClose={() => setDialog(null)}
          onSaved={() => {
            setDialog(null);
            refresh();
          }}
        />
      )}
      {dialog === "add" && (
        <AddCasesModal
          run={r}
          onClose={() => setDialog(null)}
          onSaved={() => {
            setDialog(null);
            refresh();
          }}
        />
      )}
      {dialog === "close" && (
        <ConfirmModal
          title={`Đóng ${r.key}?`}
          confirmLabel="Đóng run"
          busy={busy}
          error={error}
          onClose={() => setDialog(null)}
          onConfirm={() => void act(() => api.post(`/testcases/runs/${r.id}/close`), () => setDialog(null))}
        >
          Run đóng thì không ghi thêm kết quả, không thêm / bớt testcase. Nội dung testcase được chốt lại như lúc đóng: sửa testcase sau này không đổi run này.
          {r.counts.untested > 0 && (
            <p>
              <strong>Còn {r.counts.untested} test chưa test.</strong>
            </p>
          )}
        </ConfirmModal>
      )}
      {dialog === "delete" && (
        <ConfirmModal
          title={`Xoá ${r.key}?`}
          confirmLabel="Xoá run"
          danger
          busy={busy}
          error={error}
          onClose={() => setDialog(null)}
          onConfirm={() =>
            void act(
              () => api.delete(`/testcases/runs/${r.id}`),
              () => {
                setDialog(null);
                onBack();
              },
            )
          }
        >
          Xoá run “{r.name}” cùng {r.counts.total} test và mọi kết quả đã ghi. Không thể hoàn tác.
        </ConfirmModal>
      )}
      {dialog === "remove" && (
        <ConfirmModal
          title={`Bỏ ${selected.size} test khỏi run?`}
          confirmLabel="Bỏ khỏi run"
          danger
          busy={busy}
          error={error}
          onClose={() => setDialog(null)}
          onConfirm={() =>
            void act(
              // The dialog says results go with the tests: confirming it is the "force" the API asks.
              () => api.patch(`/testcases/runs/${r.id}`, { remove_test_ids: [...selected], force: true }),
              () => {
                setDialog(null);
                setSelected(new Set());
              },
            )
          }
        >
          Kết quả đã ghi của các test này bị xoá theo. Testcase gốc không đổi.
        </ConfirmModal>
      )}
    </div>
  );
}

function GroupRows({
  section,
  total,
  items,
  cols,
  anyRecord,
  selected,
  onSelect,
  canRecord,
  onOpen,
  onQuick,
  busy,
  statuses,
  bp,
}: {
  section: string;
  /** Tests of the section; `items` may be the first of them only. */
  total: number;
  items: TestOut[];
  cols: number;
  anyRecord: boolean;
  selected: Set<number>;
  onSelect: (id: number, on: boolean) => void;
  canRecord: (t: TestOut) => boolean;
  onOpen: (id: number) => void;
  onQuick: (t: TestOut, s: ResultStatus) => void;
  busy: boolean;
  statuses: StatusDef[];
  bp: number;
}) {
  return (
    <>
      <tr className="tr-group">
        <th colSpan={cols} scope="colgroup">
          <Icon name="folder" size={13} /> {section} <span className="muted">({items.length < total ? `${items.length} / ${total}` : total})</span>
        </th>
      </tr>
      {items.map((t) => {
        const rec = canRecord(t);
        return (
          <tr key={t.id}>
            {anyRecord && (
              <td className="tc-check">
                <input type="checkbox" aria-label={`Chọn ${t.key}`} checked={selected.has(t.id)} disabled={!rec} onChange={(e) => onSelect(t.id, e.target.checked)} />
              </td>
            )}
            <td className="num tc-code-cell">{t.key}</td>
            <td>
              <button type="button" className="link tc-row-title" onClick={() => onOpen(t.id)}>
                {t.title}
              </button>
              {t.param_row ? (
                <span className="prm-chip" title="Dòng tham số của testcase">
                  dòng {t.param_row}
                </span>
              ) : null}
              {t.flaky && <> <FlakyPill /></>}
              <RetestPill test={t} spaced />
              <div className="small muted">
                {t.case_key ?? "Testcase đã xoá"}
                <BugCount keys={t.defects} bp={bp} />
              </div>
            </td>
            <td className="small">{priorityText(t.priority)}</td>
            <td className="small tr-nowrap">{t.type ? (TYPE_LABEL[t.type as CaseType] ?? t.type) : "—"}</td>
            <td className="small">{t.assigned_to?.name ?? <span className="muted">—</span>}</td>
            <td>
              <StatusPill status={t.status} statuses={statuses} title={t.failed_step ? `Lỗi ở bước ${t.failed_step}` : undefined} />
              {t.failed_step ? <div className="small muted">Bước {t.failed_step}</div> : null}
            </td>
            <td className="small tc-nowrap">
              {t.tested_at ? dateTimeMin(t.tested_at) : <span className="muted">—</span>}
              <TimeVsEstimate elapsed={t.elapsed_s} estimate={t.estimate_s} />
            </td>
            {anyRecord && (
              <td>
                {rec && (
                  <div className="tr-quick" role="group" aria-label={`Ghi nhanh ${t.key}`}>
                    {RESULT_STATUSES.map((s) => (
                      <button
                        key={s}
                        type="button"
                        className={`tr-quick-btn st-${s}`}
                        aria-pressed={t.status === s}
                        aria-label={`${TEST_STATUS_LABEL[s]} cho ${t.key}`}
                        title={TEST_STATUS_LABEL[s]}
                        disabled={busy}
                        onClick={() => onQuick(t, s)}
                      >
                        {TEST_STATUS_LABEL[s][0]}
                      </button>
                    ))}
                  </div>
                )}
              </td>
            )}
          </tr>
        );
      })}
    </>
  );
}

/** "2m / ước tính 3m", in red once the run took longer than estimated (§15 G6). */
function TimeVsEstimate({ elapsed, estimate, block = true }: { elapsed?: number | null; estimate?: number | null; block?: boolean }) {
  if (!elapsed && !estimate) return null;
  const over = !!elapsed && !!estimate && elapsed > estimate;
  const text = elapsed ? `${durationText(elapsed)}${estimate ? ` / ước tính ${durationText(estimate)}` : ""}` : `Ước tính ${durationText(estimate)}`;
  const Tag = block ? "div" : "span";
  return (
    <Tag className={over ? "small tr-over" : "small muted"} title={over ? "Lâu hơn ước tính" : undefined}>
      {text}
    </Tag>
  );
}

/* ---------------- Executing one test ---------------- */

function stepsOf(d: TestDetail): StepView[] {
  return d.content.steps_view ?? d.content.steps_list ?? [];
}

function TextBlock({ label, text }: { label: string; text: string | null | undefined }) {
  if (!text) return null;
  return (
    <div className="tr-block">
      <h4>{label}</h4>
      <div className="tr-pre">{text}</div>
    </div>
  );
}

export function TestDrawer({
  testId,
  order,
  people,
  statuses,
  onNavigate,
  onClose,
  onChanged,
  nextOf,
  initialStatus,
}: {
  testId: number;
  order: number[];
  people: { id: number; name: string }[] | undefined;
  statuses?: StatusDef[];
  onNavigate: (id: number) => void;
  onClose: () => void;
  onChanged: () => void;
  /** "& tiếp" goes to the next test Untested or Retest as shown (30b §12.3); else the next one. */
  nextOf?: (id: number) => number | null;
  /** A status chosen before the drawer opened (Failed / Blocked from the list). */
  initialStatus?: ResultStatus | null;
}) {
  const [allDone, setAllDone] = useState(false);
  useEffect(() => setAllDone(false), [testId]);
  // "& tiếp" by keyboard unmounts the button that had the focus: it comes back into the drawer.
  const body = useRef<HTMLDivElement>(null);
  const shownId = useRef<number | null>(null);
  const detail = useApi<TestDetail>(`/testcases/tests/${testId}`);
  const { data: me } = useApi<Me>("/auth/me");
  // A test recorded under a status filter leaves the list: prev / next go on from where it was.
  const found = order.indexOf(testId);
  const lastAt = useRef(0);
  if (found >= 0) lastAt.current = found;
  const at = found;
  const prev = found >= 0 ? (found > 0 ? order[found - 1] : null) : (order[lastAt.current - 1] ?? null);
  const next = found >= 0 ? (found < order.length - 1 ? order[found + 1] : null) : (order[lastAt.current] ?? null);
  // The record form hands its status setter here, for the P / F / B / R / S keys.
  const pick = useRef<((s: ResultStatus) => void) | null>(null);
  const [help, setHelp] = useState(false);
  const [assigning, setAssigning] = useState(false);
  const [assignError, setAssignError] = useState<string | null>(null);

  const d = detail.data?.id === testId ? detail.data : undefined;
  const shownNow = d?.id ?? null;
  useEffect(() => {
    if (shownNow === null || shownId.current === shownNow) return;
    const first = shownId.current === null;
    shownId.current = shownNow;
    if (first) return; // the drawer places the focus when it opens
    const frame = requestAnimationFrame(() => {
      const at = document.activeElement;
      if (!at || at === document.body || !body.current?.closest("aside")?.contains(at)) body.current?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [shownNow]);
  const steps = d ? stepsOf(d) : [];
  // A BDD test runs its step lines one by one when the server sends them (§15.12).
  const stepMode = (d?.content.template === "steps" || d?.content.template === "bdd") && steps.length > 0;
  const exploratory = d?.content.template === "exploratory";
  const params = d ? paramPairs(d.params, d.content.params?.columns) : [];
  const readOnly = !d || d.run.completed || !d.can_record;
  // §15.8: the result's custom fields (archived too, for the values kept in the history).
  const resultFields = useFields(detail.data?.run.business_project_id ?? null, "result", true);
  const recordFields = useMemo(() => (d ? applicableFields(resultFields.data, d.suite_id ?? null, d.content.template) : []), [d, resultFields.data]);

  useEffect(() => {
    // Shortcuts (§15 G6) work while the focus is not in a text field.
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      // A dialog opened over the drawer keeps its keys to itself.
      const drawer = body.current?.closest("aside");
      if (drawer && el && el !== document.body && !drawer.contains(el)) return;
      const typing = !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
      const act = runKey(e, { record: !readOnly, typing }, STATUS_KEYS);
      if (!act) return;
      if (act.kind === "next" && next !== null) onNavigate(next);
      else if (act.kind === "prev" && prev !== null) onNavigate(prev);
      else if (act.kind === "help") setHelp((h) => !h);
      else if (act.kind === "status" && pick.current) pick.current(act.status as ResultStatus);
      else return;
      e.preventDefault();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [next, prev, onNavigate, readOnly]);

  const assignMe = async () => {
    if (!d || !me) return;
    setAssigning(true);
    setAssignError(null);
    try {
      await api.post(`/testcases/tests/${d.id}/results`, { assigned_to: me.id });
      void detail.mutate();
      onChanged();
    } catch (e) {
      setAssignError(errorText(e));
    } finally {
      setAssigning(false);
    }
  };
  const latest = d?.results.find((x) => x.status);

  return (
    <Drawer
      title={d ? `${d.key} · ${d.content.title || d.title}` : "Test"}
      onClose={onClose}
      width={820}
      actions={
        <>
          <span className="small muted tr-pos">{at >= 0 ? `${at + 1}/${order.length}` : ""}</span>
          <IconButton icon="chevronLeft" label="Test trước (← hoặc K)" aria-keyshortcuts="ArrowLeft K" onClick={() => prev !== null && onNavigate(prev)} disabled={prev === null} />
          <IconButton icon="chevronRight" label="Test sau (→ hoặc J)" aria-keyshortcuts="ArrowRight J" onClick={() => next !== null && onNavigate(next)} disabled={next === null} />
          <button type="button" className="ghost sm" aria-keyshortcuts="Shift+?" aria-expanded={help} onClick={() => setHelp(!help)} title="Phím tắt (?)">
            ?
          </button>
        </>
      }
    >
      {help && (
        <div className="card tr-summary" role="region" aria-label="Phím tắt">
          <dl className="tr-keys small">
            <dt>P</dt>
            <dd>Passed & tiếp: ghi Passed rồi sang test chưa chạy kế tiếp</dd>
            <dt>F / B / R / S</dt>
            <dd>Chọn Failed / Blocked / Retest / Skipped (Failed, Blocked: con trỏ vào ô nhận xét)</dd>
            <dt>Ctrl + Enter</dt>
            <dd>Lưu và sang test sau (khi đang ở ô nhập)</dd>
            <dt>J / → · K / ←</dt>
            <dd>Test sau · test trước</dd>
            <dt>?</dt>
            <dd>Hiện / ẩn danh sách phím tắt</dd>
          </dl>
          <p className="small muted">Phím tắt chỉ chạy khi con trỏ không ở trong ô nhập.</p>
        </div>
      )}
      {!d ? (
        <Loading error={detail.error} rows={8} />
      ) : (
        <div className="tr-exec" ref={body} tabIndex={-1}>
          <div className="tc-view-pills">
            <StatusPill status={d.status} statuses={statuses} title={latest?.failed_step ? `Lỗi ở bước ${latest.failed_step}` : undefined} />
            {d.content.case_key && <span className="pill">{d.content.case_key}</span>}
            {d.content.priority && <span className="pill">{priorityText(d.content.priority)}</span>}
            {d.content.type && <span className="pill">{TYPE_LABEL[d.content.type as CaseType] ?? d.content.type}</span>}
            {d.content.estimate_s || latest?.elapsed_s ? (
              <span className="pill">
                <TimeVsEstimate elapsed={latest?.elapsed_s} estimate={d.content.estimate_s} block={false} />
              </span>
            ) : null}
            {refsText(d.content.refs) && <span className="pill">{refsText(d.content.refs)}</span>}
            <span className="pill">{d.assigned_to ? `Giao: ${d.assigned_to.name}` : "Chưa giao"}</span>
            {me && !readOnly && d.assigned_to?.id !== me.id && (
              <button type="button" className="sm ghost" onClick={() => void assignMe()} disabled={assigning}>
                Giao cho tôi
              </button>
            )}
          </div>
          {assignError && (
            <Alert tone="error" onClose={() => setAssignError(null)}>
              {assignError}
            </Alert>
          )}
          {d.content.section && <p className="small muted">{d.content.section}</p>}
          {d.param_row ? (
            <div className="tr-block">
              <h4>Tham số · dòng {d.param_row}</h4>
              <dl className="prm-pairs">
                {params.map(([k, v]) => (
                  <div key={k}>
                    <dt>
                      <code>{k}</code>
                    </dt>
                    <dd>{v || <span className="muted">(trống)</span>}</dd>
                  </div>
                ))}
              </dl>
            </div>
          ) : null}
          {d.run.completed && <Alert tone="info">Run {d.run.key} đã đóng: chỉ xem, nội dung là bản chốt lúc đóng.</Alert>}
          {!d.run.completed && !d.can_record && <Alert tone="info">Bạn chỉ xem được test này (ghi kết quả cần quyền sửa hoặc được giao test).</Alert>}
          <TextBlock label="Tiền điều kiện" text={d.content.preconditions} />
          {exploratory ? (
            <ExploratorySession detail={d} readOnly={readOnly} onChanged={() => (void detail.mutate(), onChanged())} />
          ) : d.content.template === "bdd" && d.content.bdd && !stepMode ? (
            <div className="tr-block">
              <h4>Kịch bản BDD</h4>
              <GherkinView text={d.content.bdd} />
            </div>
          ) : stepMode ? null : (
            <>
              <TextBlock label="Các bước" text={d.content.steps} />
              <TextBlock label="Kết quả mong đợi" text={d.content.expected} />
            </>
          )}
          <TextBlock label="Dữ liệu test" text={d.content.test_data} />
          <TextBlock label="Ghi chú" text={d.content.notes} />
          {allDone && (
            <Alert tone="success" onClose={() => setAllDone(false)}>
              Đã chạy hết test trong phạm vi đang lọc.
            </Alert>
          )}
          <RecordForm key={d.id} detail={d} steps={stepMode ? steps : []} readOnly={readOnly} people={people} statuses={statuses} pick={pick} fields={recordFields} fieldsKnown={!!resultFields.data} initialStatus={initialStatus ?? null} onSaved={(goNext) => {
            void detail.mutate();
            onChanged();
            if (!goNext) return;
            const target = nextOf ? nextOf(d.id) : next;
            if (target !== null) onNavigate(target);
            else if (nextOf) setAllDone(true);
          }} hasNext={nextOf ? true : next !== null} />
          <JiraBugPanel detail={d} onChanged={() => (void detail.mutate(), onChanged())} />
          <History detail={d} statuses={statuses} fields={resultFields.data} people={people} onChanged={() => (void detail.mutate(), onChanged())} />
        </div>
      )}
    </Drawer>
  );
}

function RecordForm({
  detail,
  steps,
  readOnly,
  people,
  statuses,
  pick,
  onSaved,
  hasNext,
  fields,
  fieldsKnown,
  initialStatus,
}: {
  detail: TestDetail;
  steps: StepView[];
  readOnly: boolean;
  people: { id: number; name: string }[] | undefined;
  statuses?: StatusDef[];
  pick?: MutableRefObject<((s: ResultStatus) => void) | null>;
  onSaved: (goNext: boolean) => void;
  hasNext: boolean;
  /** §15.8: result fields that apply to this test. */
  fields: TestField[];
  /** The fields came back (an older server has none: `custom` is not sent). */
  fieldsKnown: boolean;
  initialStatus?: ResultStatus | null;
}) {
  const [status, setStatus] = useState<ResultStatus | null>(initialStatus ?? null);
  const commentBox = useRef<HTMLTextAreaElement>(null);
  const passNext = useRef<() => void>(() => {});
  useEffect(() => {
    // After the drawer has placed its own focus.
    if (!needsComment(initialStatus)) return;
    const frame = requestAnimationFrame(() => commentBox.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, [initialStatus]);
  const [custom, setCustom] = useState<CustomValues>({});
  const [customTouched, setCustomTouched] = useState(false);
  const [invalid, setInvalid] = useState<Set<string>>(new Set());
  // Each field's default, once the fields are known (and again after each save).
  const seededFor = useRef<string>("");
  useEffect(() => {
    const sig = fields.map((f) => f.key).join(",");
    if (seededFor.current === sig) return;
    seededFor.current = sig;
    setCustom((cur) => ({ ...defaultValues(fields), ...cur }));
  }, [fields]);
  const [files, setFiles] = useState<Attachment[]>([]);
  const [uploading, setUploading] = useState(0);
  const [over, setOver] = useState(false);
  const picker = useRef<HTMLInputElement>(null);

  useEffect(() => {
    // The drawer's P / F / B / R / S keys set the status (toggling like the buttons).
    if (!pick) return;
    pick.current = (s) => {
      // P runs on: Passed, saved, next test. The others are chosen; two of them say why.
      if (s === "passed") return passNext.current();
      setStatus((cur) => (cur === s ? null : s));
      if (needsComment(s)) commentBox.current?.focus();
    };
    return () => {
      pick.current = null;
    };
  }, [pick]);

  // §15 G6: pictures dropped, picked or pasted, and PDF / log / zip files, uploaded at once.
  const addFiles = async (list: File[]) => {
    const wanted = list.filter((f) => f.size > 0);
    if (!wanted.length) return;
    setError(null);
    setUploading((n) => n + wanted.length);
    await Promise.all(
      wanted.map(async (file) => {
        try {
          if (file.size > 10 * 1024 * 1024) throw new Error(`${file.name || "tệp"} lớn hơn 10 MB`);
          const name = file.name && !/^image\.\w+$/i.test(file.name) ? file.name : `anh-dan-${Date.now()}.${file.type.split("/")[1] || "png"}`;
          const got = await api.postRaw<Attachment>(
            `/testcases/attachments?business_project_id=${detail.run.business_project_id ?? ""}&filename=${encodeURIComponent(name)}`,
            file,
          );
          setFiles((cur) => (cur.some((x) => x.id === got.id) ? cur : [...cur, got]));
        } catch (e) {
          setError(e instanceof Error ? e.message : String(e));
        } finally {
          setUploading((n) => n - 1);
        }
      }),
    );
  };
  const [comment, setComment] = useState("");
  const [version, setVersion] = useState(() => detail.results?.find((x) => x.version)?.version ?? "");
  const [elapsed, setElapsed] = useState("");
  const [defects, setDefects] = useState("");
  const [assign, setAssign] = useState<number | null>(detail.assigned_to?.id ?? null);
  const [stepStatus, setStepStatus] = useState<(TestStatus | "")[]>(() => steps.map(() => ""));
  const [actual, setActual] = useState<string[]>(() => steps.map(() => ""));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // §15.12: an exploratory session's notes (and its time) go into the result.
  // Read through liveSession: "no session" comes as null, nothing or a bare {}.
  const ses = liveSession(detail.session);
  const sessionNotes = ses ? ses.notes.length - ses.taken : 0;
  const [shownAt] = useState(() => Date.now());
  const sessionTime = sessionElapsed(ses, shownAt);
  const assignChanged = assign !== (detail.assigned_to?.id ?? null);
  const stepsTouched = stepStatus.some(Boolean) || actual.some((a) => a.trim());
  const ready = (!!status || !!comment.trim() || assignChanged || stepsTouched || files.length > 0 || customTouched) && !uploading;

  // A failed step usually fails the test: suggest it when nothing is chosen yet.
  const setStep = (i: number, s: TestStatus | "") => {
    const nextSteps = stepStatus.map((x, j) => (j === i ? s : x));
    setStepStatus(nextSteps);
    if (!status) {
      if (nextSteps.includes("failed")) setStatus("failed");
      else if (nextSteps.includes("blocked")) setStatus("blocked");
    }
    // Step n recorded: go straight on to step n+1 (user 2026-11-12).
    if (s) {
      const following = document.querySelector<HTMLSelectElement>(`select[data-step="${i + 1}"]`);
      following?.focus();
    }
  };

  const chosen = status;
  useEffect(() => {
    passNext.current = () => {
      if (!busy && !uploading) void save(true, "passed");
    };
  });
  const save = async (goNext: boolean, forced?: ResultStatus) => {
    const status = forced ?? chosen;
    if (needsComment(status) && !comment.trim()) {
      setError(`Chưa lưu: ${TEST_STATUS_LABEL[status as ResultStatus]} cần nhận xét (sai ở đâu, hoặc vì sao không chạy được).`);
      commentBox.current?.focus();
      return;
    }
    // §15.8: required result fields only when a status is chosen; formats always.
    const missing = status ? fields.filter((f) => f.required && f.type !== "checkbox" && isEmptyValue(custom[f.key])) : [];
    const wrong = customProblems(
      fields.map((f) => ({ ...f, required: false })),
      custom,
    );
    if (missing.length || wrong.length) {
      setInvalid(new Set([...missing.map((f) => f.key), ...fields.filter((f) => wrong.some((w) => w.includes(`“${f.name}”`))).map((f) => f.key)]));
      setError(`Chưa lưu: ${[...missing.map((f) => `“${f.name}” là bắt buộc khi có trạng thái`), ...wrong].join("; ")}.`);
      return;
    }
    setInvalid(new Set());
    const sendCustom = fieldsKnown && fields.length > 0 && (!!status || customTouched);
    setBusy(true);
    setError(null);
    try {
      await api.post<TestDetail>(`/testcases/tests/${detail.id}/results`, {
        ...(status ? { status } : {}),
        ...(comment.trim() ? { comment: comment.trim() } : {}),
        ...(version.trim() ? { version: version.trim() } : {}),
        ...(elapsed.trim() ? { elapsed: elapsed.trim() } : {}),
        ...(defects.trim() ? { defects: splitKeys(defects) } : {}),
        ...(assignChanged ? { assigned_to: assign } : {}),
        ...(steps.length && stepsTouched ? { step_results: steps.map((_, i) => ({ status: stepStatus[i] || "untested", actual: actual[i].trim() || null })) } : {}),
        ...(files.length ? { attachment_ids: files.map((f) => f.id) } : {}),
        ...(sendCustom ? { custom: pickValues(fields, custom) } : {}),
      });
      setCustom(defaultValues(fields));
      setCustomTouched(false);
      setStatus(null);
      setFiles([]);
      setComment("");
      setElapsed("");
      setDefects("");
      setStepStatus(steps.map(() => ""));
      setActual(steps.map(() => ""));
      onSaved(goNext);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {steps.length > 0 && (
        <div className="tr-block">
          <h4>Các bước</h4>
          <div className="table-wrap">
            <table className="tc-table tr-steps">
              <thead>
                <tr>
                  <th className="num">#</th>
                  <th>Bước</th>
                  <th>Kết quả mong đợi</th>
                  {!readOnly && <th>Kết quả thực tế</th>}
                </tr>
              </thead>
              <tbody>
                {steps.map((s, i) => (
                  <tr key={i}>
                    <td className="num">{i + 1}</td>
                    <td>
                      {s.shared_title && <div className="small muted">Bước dùng chung: {s.shared_title}</div>}
                      {s.shared != null && s.content == null ? <span className="muted">Bước dùng chung SS{s.shared}</span> : <div className="tr-pre">{s.content}</div>}
                    </td>
                    <td>
                      <div className="tr-pre">{s.expected || <span className="muted">—</span>}</div>
                    </td>
                    {!readOnly && (
                      <td className="tr-step-rec">
                        <select data-step={i} aria-label={`Trạng thái bước ${i + 1}`} className={stepStatus[i] ? `tr-sel st-${stepStatus[i]}` : undefined} value={stepStatus[i]} onChange={(e) => setStep(i, e.target.value as TestStatus | "")}>
                          <option value="">—</option>
                          {RESULT_STATUSES.map((st) => (
                            <option key={st} value={st}>
                              {TEST_STATUS_LABEL[st]}
                            </option>
                          ))}
                        </select>
                        {stepStatus[i] === "failed" && stepStatus.indexOf("failed") === i && <span className="small tr-over">Bước lỗi đầu tiên: kết quả sẽ là Failed</span>}
                        <textarea
                          rows={1}
                          aria-label={`Kết quả thực tế bước ${i + 1}`}
                          placeholder="Thực tế…"
                          value={actual[i]}
                          onChange={(e) => setActual(actual.map((x, j) => (j === i ? e.target.value : x)))}
                        />
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {!readOnly && (
        <section
          className="tr-record"
          aria-label="Ghi kết quả"
          onKeyDown={(e) => {
            // Ctrl/⌘ + Enter: save and go on to the next test.
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && ready && !busy) {
              e.preventDefault();
              void save(hasNext);
            }
          }}
        >
          <h4>Ghi kết quả</h4>
          {error && (
            <Alert tone="error" onClose={() => setError(null)}>
              {error}
            </Alert>
          )}
          <StatusButtons value={status} onChange={(s) => setStatus(status === s ? null : s)} disabled={busy} statuses={statuses} shortcuts />
          {sessionNotes > 0 && (
            <p className="small ses-attach-hint">
              <Icon name="info" size={12} /> {sessionNotes} ghi chú của phiên khám phá sẽ được đính vào kết quả này
              {sessionTime ? `; để trống “Thời gian chạy” thì lấy thời gian phiên (${durationText(sessionTime)})` : ""}.
            </p>
          )}
          <label className="adm-field">
            <span className="small muted">Nhận xét{needsComment(status) ? " (bắt buộc với Failed và Blocked)" : ""}</span>
            <textarea
              ref={commentBox}
              rows={3}
              aria-required={needsComment(status)}
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              onPaste={(e) => {
                // A screenshot pasted into the comment becomes an attachment.
                const shots = Array.from(e.clipboardData.files).filter((f) => f.type.startsWith("image/"));
                if (shots.length) {
                  e.preventDefault();
                  void addFiles(shots);
                }
              }}
              placeholder="Mô tả lỗi, bước tái hiện, ghi chú… (dán ảnh chụp màn hình vào đây)"
            />
          </label>
          <div className="tr-attach">
            <div
              className={`tr-drop${over ? " over" : ""}`}
              onDragOver={(e) => {
                e.preventDefault();
                setOver(true);
              }}
              onDragLeave={() => setOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setOver(false);
                void addFiles(Array.from(e.dataTransfer.files));
              }}
            >
              <Icon name="upload" size={14} />
              <span className="small">Kéo thả, dán ảnh hoặc</span>
              <button type="button" className="sm ghost" onClick={() => picker.current?.click()} disabled={busy}>
                Chọn tệp
              </button>
              <span className="small muted">Ảnh, PDF, .txt, .log, .zip; tối đa 10 MB</span>
              {uploading > 0 && <span className="small">Đang tải {uploading} tệp…</span>}
              <input
                ref={picker}
                type="file"
                hidden
                multiple
                accept="image/png,image/jpeg,image/webp,image/gif,.pdf,.txt,.log,.zip"
                onChange={(e) => {
                  void addFiles(Array.from(e.target.files ?? []));
                  e.target.value = "";
                }}
              />
            </div>
            {files.length > 0 && <Attachments items={files} onRemove={(id) => setFiles(files.filter((f) => f.id !== id))} />}
          </div>
          <div className="tr-form-row four">
            <label className="adm-field">
              <span className="small muted">Phiên bản / build</span>
              <input value={version} onChange={(e) => setVersion(e.target.value)} placeholder="1.4.2" />
            </label>
            <label className="adm-field">
              <span className="small muted">Thời gian chạy</span>
              <input
                value={elapsed}
                onChange={(e) => setElapsed(e.target.value)}
                placeholder={sessionTime ? `${durationText(sessionTime)} (phiên)` : "1m 30s"}
                title={sessionTime ? "Để trống: lấy thời gian của phiên khám phá" : undefined}
              />
            </label>
            <label className="adm-field">
              <span className="small muted">Bug (mã Jira)</span>
              <input value={defects} onChange={(e) => setDefects(e.target.value)} placeholder="ABC-123" />
            </label>
            <label className="adm-field">
              <span className="small muted">Giao cho</span>
              <PersonSelect value={assign} onChange={setAssign} people={people} />
            </label>
          </div>
          <CustomFieldsEditor
            fields={fields}
            values={custom}
            onChange={(v) => {
              setCustom(v);
              setCustomTouched(true);
            }}
            people={people}
            invalid={invalid}
            legend={fields.some((f) => f.required) ? "Trường của kết quả (* bắt buộc khi chọn trạng thái)" : "Trường của kết quả"}
          />
          <div className="adm-form-foot">
            <span className="small muted tr-save-hint">{hasNext ? "Lưu xong tự mở test kế tiếp · Ctrl+Enter" : "Test cuối của danh sách · Ctrl+Enter"}</span>
            {hasNext && (
              <button type="button" className="ghost" onClick={() => void save(false)} disabled={busy || !ready}>
                Chỉ lưu
              </button>
            )}
            <button type="button" onClick={() => void save(true, "passed")} disabled={busy || !!uploading} aria-keyshortcuts="P" title="Ghi Passed rồi sang test chưa chạy kế tiếp (phím P)">
              <Icon name="check" size={14} /> Passed & tiếp
            </button>
            {/* Saving moves on to the next test (user 2026-11-12): no closing and reopening. */}
            <button type="button" className="primary" onClick={() => void save(hasNext)} disabled={busy || !ready}>
              {busy ? "Đang lưu…" : hasNext ? "Lưu & sang test sau" : "Lưu kết quả"}
            </button>
          </div>
        </section>
      )}
    </>
  );
}

/** Uploaded files of a result: pictures as thumbnails (click opens), others as links. */
function Attachments({ items, onRemove }: { items: Attachment[]; onRemove?: (id: number) => void }) {
  const mine = items.filter((a): a is Attachment & { id: number } => typeof a.id === "number");
  if (!mine.length) return null;
  return (
    <ul className="tr-thumbs" aria-label="Tệp đính kèm">
      {mine.map((a) => {
        const url = attachmentUrl(a.id);
        const image = (a.mime ?? "").startsWith("image/");
        return (
          <li key={a.id}>
            <a href={url} target="_blank" rel="noopener noreferrer" title={a.name}>
              {image ? (
                <img src={url} alt={a.name ?? "Ảnh đính kèm"} loading="lazy" />
              ) : (
                <span className="small">
                  <Icon name="download" size={13} /> {a.name}
                </span>
              )}
            </a>
            {onRemove && <IconButton icon="close" size={13} label={`Bỏ ${a.name ?? "tệp"}`} onClick={() => onRemove(a.id)} />}
          </li>
        );
      })}
    </ul>
  );
}

function History({
  detail,
  statuses,
  fields,
  people,
  onChanged,
}: {
  detail: TestDetail;
  statuses?: StatusDef[];
  fields?: TestField[];
  people?: { id: number; name: string }[];
  /** After a bug was made from a failed step (docs/specs/31 §20.3). */
  onChanged?: () => void;
}) {
  const results = [...(detail.results ?? [])].sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""));
  return (
    <div className="tr-block">
      <h4>Lịch sử kết quả ({results.length})</h4>
      {!results.length ? (
        <p className="small muted">Chưa có kết quả nào.</p>
      ) : (
        <ol className="tr-history">
          {results.map((x) => (
            <li key={x.id}>
              <span className={`tr-dot ${statusClass(x.status ?? "untested", statuses)}`} aria-hidden="true" />
              <div>
                <div className="small">
                  {x.status ? <StatusPill status={x.status} statuses={statuses} /> : <span className="pill">Cập nhật</span>}{" "}
                  {x.failed_step ? <strong className="tr-over">Lỗi ở bước {x.failed_step}</strong> : null} {x.source === "ci" && <CiBadge />}{" "}
                  <strong>{x.created_by?.name ?? "—"}</strong>{" "}
                  <span className="muted">{dateTimeMin(x.created_at)}</span>
                  {x.version && <span className="muted"> · bản {x.version}</span>}
                  {(x.elapsed || x.elapsed_s) && <span className="muted"> · {x.elapsed ?? durationText(x.elapsed_s)}</span>}
                  {x.assigned_to && <span className="muted"> · giao {x.assigned_to.name}</span>}
                </div>
                {x.comment && <div className="tr-pre small">{x.comment}</div>}
                {customSummary(fields, x.custom, people) && <div className="small tr-custom">{customSummary(fields, x.custom, people)}</div>}
                {x.source !== "ci" && <Attachments items={x.attachments ?? []} />}
                <CiResult result={x} />
                {x.defects.length > 0 && <div className="small">Bug: <BugPills keys={x.defects} bp={detail.run.business_project_id} /></div>}
                {x.step_results && x.step_results.some((s) => s.status !== "untested" || s.actual) && (
                  <ul className="tr-step-hist small">
                    {x.step_results.map((s, i) =>
                      s.status !== "untested" || s.actual ? (
                        <li key={i}>
                          Bước {i + 1}: <StatusPill status={s.status} /> {s.actual}
                          {s.status === "failed" && onChanged && <StepBugButton detail={detail} resultId={x.id} step={i} onChanged={onChanged} />}
                        </li>
                      ) : null,
                    )}
                  </ul>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
