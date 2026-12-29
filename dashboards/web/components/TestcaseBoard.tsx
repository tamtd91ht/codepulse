"use client";

import { type DragEvent, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import useSWRInfinite from "swr/infinite";

import { Modal } from "@/components/CriteriaParts";
import { Icon, IconButton, type IconName } from "@/components/icons";
import { MoreMenu } from "@/components/MoreMenu";
import { AiModal, RunDrawer, RunsCard, askDuplicates } from "@/components/TestcaseAi";
import {
  BULK_EDIT_LABEL,
  type BulkEditKind,
  BulkEditModal,
  BulkOpsModal,
  ColumnChooser,
  FieldFilter,
  ReplaceModal,
  type UndoNote,
  UndoNotice,
  bulkNote,
  useFieldColumns,
} from "@/components/TestcaseBulk";
import { FeatureImportModal, askConvert, featureExportHref } from "@/components/TestcaseBdd";
import { BulkSelect, CoverageStrip, DeleteCases, DeleteSuite, Select } from "@/components/TestcaseCases";
import { GenerateFromIssue, askLinks } from "@/components/TestcaseLinks";
import { useFields, usePeople } from "@/components/TestFields";
import { CaseDrawer, ExportMenu, ImportModal, PriorityPill, ShareModal, StatusPill, SuiteModal, errorText } from "@/components/TestcaseParts";
import { ImportWizard, exportCases } from "@/components/TestcaseImport";
import { CASE_DRAG_TYPE, SectionOptions, SectionTree } from "@/components/TestcaseSections";
import { BoardColumns, BoardTree, ProgressBar } from "@/components/TestcaseTree";
import { StatusPill as ResultPill, useStatuses } from "@/components/TestRunParts";
import { CommentModal } from "@/components/TestRunPick";
import { needsComment } from "@/lib/testpick";
import { CreateRunModal } from "@/components/TestRuns";
import { shortcutBlocked } from "@/components/tasks/shortcutEvents";
import { EmptyState, Loading, Message, Pill } from "@/components/ui";
import { useUndo } from "@/components/UndoToast";
import { type ApiError, api, useApi, useCanIn } from "@/lib/api";
import {
  type BoardWhere,
  type CaseOrigin,
  type CaseSort,
  type ColumnKey,
  COLUMNS,
  type FilterKey,
  NO_WHERE,
  ORIGINS,
  ORIGIN_LABEL,
  SORTS,
  SORT_LABEL,
  type TcTree,
  activeFilters,
  clearFilters,
  fitColumns,
  listQuery,
  neighbour,
  readColumns,
  readWhere,
  tallyOf,
  writeWhere,
} from "@/lib/testboard";
import { RESULT_STATUSES, type ResultStatus, type RunOut, STATUS_KEYS, type TestProjectSettings, statusName } from "@/lib/testruns";
import {
  AI_ACTIVE,
  type AiRun,
  type BulkOut,
  CASE_TYPES,
  CONVERT_LABEL,
  type ConvertDirection,
  TEMPLATE_LABEL,
  type CaseList,
  type CaseMilestone,
  type ImportResult,
  KIND_LABEL,
  PRIORITIES,
  PRIORITY_LABEL,
  type RunList,
  STATUS_LABEL,
  STATUSES,
  type Section,
  type Stats,
  type Suite,
  type TcProject,
  type TestCase,
  TYPE_LABEL,
  caseKey,
  fieldText,
  holds,
} from "@/lib/testcases";

/*
 * Tab "Testcase" of /testcases (docs/specs/30b, phản ánh #14): one tree of suites and sections on
 * the left; the cases of the place chosen, grouped by section with a progress bar by result; the
 * result of a case is that of its test (the last one in any run, or in the run chosen above the
 * list). Cases are archived, never deleted from here; what is seen is kept in the URL.
 */

type RunInitial = { suite_id?: number; case_ids?: number[]; section_ids?: number[] };
type Group = { key: string; suiteId: number; sectionId: number | null; label: string; cases: TestCase[] };
const COLS_KEY = "cp:testcases:cols";
const PAGE = 500;

const FILTER_LABEL: Record<FilterKey, string> = {
  q: "Tìm",
  type: "Type",
  priority: "Ưu tiên",
  status: "Trạng thái",
  kind: "Cách chạy",
  milestone_id: "Milestone",
  tag: "Nhãn",
  origin: "Nguồn",
  result: "Kết quả",
  assigned_to: "Giao cho",
  problem: "Thiếu bước / kết quả",
};

function stored(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function CasesTab({
  project,
  projects,
  suiteId,
  onSuite,
  onChanged,
}: {
  project: TcProject;
  projects: TcProject[];
  suiteId: number | null;
  onSuite: (id: number | null) => void;
  onChanged: () => void;
}) {
  const [archivedSuites, setArchivedSuites] = useState(false);
  const suites = useApi<Suite[]>(`/testcases/suites?business_project_id=${project.id}${archivedSuites ? "&archived=true" : ""}`, { keepPreviousData: true });
  const suite = suites.data?.find((s) => s.id === suiteId) ?? null;

  // What is seen: read from the URL once, written back on every change (docs/specs/30b §7).
  const [where, setWhere] = useState<BoardWhere>(() => (typeof window === "undefined" ? NO_WHERE : readWhere(window.location.search)));
  const [term, setTerm] = useState(where.q);
  const patch = (next: Partial<BoardWhere>) => setWhere((w) => ({ ...w, ...next }));
  useEffect(() => {
    const t = setTimeout(() => setWhere((w) => (w.q === term ? w : { ...w, q: term })), 300);
    return () => clearTimeout(t);
  }, [term]);
  useEffect(() => {
    const next = writeWhere(window.location.search, where);
    if (next !== window.location.search.replace(/^\?/, "")) window.history.replaceState(null, "", `${window.location.pathname}${next ? `?${next}` : ""}`);
  }, [where, suiteId]);
  // The suite in the URL is gone (deleted, or a stale link): back to every suite.
  useEffect(() => {
    if (suiteId !== null && suites.data && !suites.data.some((x) => x.id === suiteId)) onSuite(null);
  }, [suiteId, suites.data, onSuite]);
  // §15.8: one custom field filter (f.<key>=<value>) and the custom columns shown.
  const [fieldFilter, setFieldFilter] = useState<{ key: string; value: string }>({ key: "", value: "" });
  const [columnKeys, setColumnKeys] = useFieldColumns(project.id);
  const [cols, setCols] = useState<ColumnKey[]>(() => COLUMNS.filter((c) => c.on).map((c) => c.key));
  useEffect(() => setCols(readColumns(stored(COLS_KEY))), []);
  const keepCols = (next: ColumnKey[]) => {
    setCols(next);
    try {
      window.localStorage.setItem(COLS_KEY, next.join(","));
    } catch {
      /* per-viewer convenience only */
    }
  };

  const fieldQuery = fieldFilter.key && fieldFilter.value !== "" ? `&${new URLSearchParams({ [`f.${fieldFilter.key}`]: fieldFilter.value })}` : "";
  // The list comes 500 cases at a time; "Tải thêm" asks for the next 500 (docs/specs/30b §7.4).
  const listBase = `/testcases?${listQuery(project.id, suiteId, where, PAGE)}${fieldQuery}`;
  const cases = useSWRInfinite<CaseList, ApiError>(
    (index, previous: CaseList | null) => (index > 0 && (!previous || previous.items.length < PAGE) ? null : `${listBase}&offset=${index * PAGE}`),
    (path: string) => api.get<CaseList>(path),
    { keepPreviousData: true, revalidateFirstPage: false, shouldRetryOnError: (e: ApiError) => !e.status || e.status >= 500 },
  );
  const tree = useApi<TcTree>(`/testcases/tree?business_project_id=${project.id}${where.run ? `&run_id=${where.run}` : ""}${where.archived ? "&archived=true" : ""}`, {
    keepPreviousData: true,
  });
  const sections = useApi<Section[]>(suite ? `/testcases/sections?suite_id=${suite.id}` : null);
  const milestones = useApi<CaseMilestone[]>(`/testcases/milestones?business_project_id=${project.id}`);
  const stats = useApi<Stats>(`/testcases/stats?business_project_id=${project.id}`);
  const openRuns = useApi<RunOut[]>(`/testcases/runs?business_project_id=${project.id}&state=open`);
  const { defs: statuses } = useStatuses(project.id);
  // docs/specs/21 §18: AI on cases is tests.ai, importing tests.import, folders tests.sections.
  const canAi = holds(project, "tests.ai");
  const canImport = holds(project, "tests.import");
  const canSections = holds(project, "tests.sections");
  const canSuites = holds(project, "tests.suites");
  const runs = useApi<RunList>(canAi ? `/testcases/ai?business_project_id=${project.id}` : null, {
    refreshInterval: (latest) => (latest?.runs.some((r) => AI_ACTIVE.includes(r.status)) ? 4000 : 0),
  });
  // The run looked at is gone or closed: back to the last result of each case.
  useEffect(() => {
    if (where.run && openRuns.data && !openRuns.data.some((r) => r.id === where.run)) setWhere((w) => ({ ...w, run: null }));
  }, [where.run, openRuns.data]);

  const fields = useFields(project.id, "case");
  const liveFields = useMemo(() => [...(fields.data ?? [])].filter((f) => !f.archived_at).sort((a, b) => a.position - b.position), [fields.data]);
  // Fields of this suite only, when one is chosen.
  const suiteFields = useMemo(() => liveFields.filter((f) => !suiteId || !f.suite_ids.length || f.suite_ids.includes(suiteId)), [liveFields, suiteId]);
  const shownFields = suiteFields.filter((f) => columnKeys.includes(f.key));
  const people = usePeople(project.id, true);
  const settings = useApi<TestProjectSettings>(`/testcases/project-settings?business_project_id=${project.id}`);
  const approvalOn = !!settings.data?.require_approval;
  // §15.9: tests.delete / tests.approve (older servers: tests.edit / tests.manage).
  const canDelete = project.can_delete ?? project.can_edit;
  const canApprove = project.can_approve ?? project.can_manage;

  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [modal, setModal] = useState<null | "suite" | "rename" | "share" | "import" | "import-old" | "generate" | "audit" | "delete" | "replace" | "bulkops" | "feature">(null);
  const [newCase, setNewCase] = useState<{ sectionId: number | null } | null>(null);
  const [bulkEdit, setBulkEdit] = useState<BulkEditKind | null>(null);
  const [note, setNote] = useState<UndoNote | null>(null);
  const [run, setRun] = useState<number | null>(null);
  const [testRun, setTestRun] = useState<RunInitial | null>(null);
  // Cases asked to be deleted for good (archived ones only): confirmed in a modal.
  const [deleting, setDeleting] = useState<TestCase[] | null>(null);
  const [archiving, setArchiving] = useState<TestCase[] | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Failed / Blocked asked from this tab: the comment is asked first (30b §12.3).
  const [why, setWhy] = useState<ResultStatus | null>(null);
  const [whyError, setWhyError] = useState<string | null>(null);
  const [dropOver, setDropOver] = useState<string | null>(null);
  const [folded, setFolded] = useState<Set<string>>(new Set());
  const [adding, setAdding] = useState<{ key: string; suiteId: number; sectionId: number | null } | null>(null);
  const [addTitle, setAddTitle] = useState("");
  const [subOf, setSubOf] = useState<{ suiteId: number; parentId: number | null; label: string } | null>(null);
  const [undoEl, offerUndo] = useUndo();
  const [editSignal, setEditSignal] = useState(0);
  const addingNow = useRef(false);
  const searchBox = useRef<HTMLInputElement>(null);

  const refresh = async () => {
    await Promise.all([cases.mutate(), suites.mutate(), stats.mutate(), sections.mutate(), tree.mutate()]);
    onChanged();
  };
  const fail = (e: unknown) => {
    setNote(null);
    setMessage(`Lỗi: ${errorText(e)}`);
  };

  /** The place looked at: a suite, one of its sections, or everything. */
  const pick = (nextSuite: number | null, section: number | null) => {
    if (nextSuite !== suiteId) onSuite(nextSuite);
    patch({ section, open: null });
    setPicked(new Set());
    setAdding(null);
  };

  // After a bulk change: "Đã sửa N testcase · Hoàn tác" when the server gives a batch (§15.10).
  const bulkDone = (got: BulkOut, text: string) => {
    if (got.batch_id != null) {
      setMessage(null);
      setNote(bulkNote(got, text));
    } else {
      setNote(null);
      setMessage(`${text}.`);
    }
    setPicked(new Set());
    void refresh();
  };

  const bulk = async (body: Record<string, unknown>, ids: number[] = [...picked], done?: (n: number) => string) => {
    if (!ids.length) return;
    setBusy(true);
    try {
      const got = await api.post<BulkOut>("/testcases/bulk", { ids, ...body });
      bulkDone(got, done ? done(got.changed).replace(/\.$/, "") : `Đã sửa ${got.changed} testcase`);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  /** "Lưu trữ" / "Khôi phục" (30b §4): nothing is deleted, and it can be taken back at once. */
  const setArchived = async (ids: number[], on: boolean) => {
    if (!ids.length) return;
    setBusy(true);
    try {
      const got = await api.post<{ changed: number }>("/testcases/archive", { ids, archived: on });
      setPicked(new Set());
      if (where.open && ids.includes(where.open)) patch({ open: null });
      await refresh();
      offerUndo({
        text: on ? `Đã lưu trữ ${got.changed} ca` : `Đã khôi phục ${got.changed} ca`,
        undo: async () => {
          await api.post("/testcases/archive", { ids, archived: !on });
          await refresh();
        },
      });
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  const sectionName = (id: number | null) => (id === null ? "gốc của bộ" : `“${sections.data?.find((s) => s.id === id)?.path ?? ""}”`);
  const moveCases = (ids: number[], target: number | null) =>
    void bulk({ action: "section", section_id: target }, ids, (n) => `Đã chuyển ${n} testcase vào ${sectionName(target)}.`);

  const archiveSuite = async (s: Suite, value: boolean) => {
    try {
      await api.patch(`/testcases/suites/${s.id}`, { archived: value });
      setMessage(value ? `Đã lưu trữ bộ “${s.name}”.` : `Đã đưa bộ “${s.name}” trở lại.`);
      onSuite(null);
      await refresh();
    } catch (e) {
      fail(e);
    }
  };

  const imported = (results: ImportResult[]) => {
    const parts = results.map(
      (r) =>
        `“${r.name}”: thêm ${r.created}, cập nhật ${r.updated}${r.unchanged ? `, giữ nguyên ${r.unchanged}` : ""}${r.skipped ? `, bỏ qua ${r.skipped} dòng không có tiêu đề` : ""}${r.missing ? `, ${r.missing} testcase không còn trong sheet (vẫn giữ)` : ""}`,
    );
    setMessage(`Đã nhập. ${parts.join("; ")}.`);
    if (results.length === 1) pick(results[0].suite_id, null);
    void refresh();
  };

  const asked = (r: AiRun) => {
    void runs.mutate();
    setRun(r.id);
  };
  // §15.2 G2: AI link suggestions over the suite (or the chosen section), reviewed in the run.
  const suggestLinks = async (id: number) => {
    try {
      asked(await askLinks(project.id, id, where.section ?? null));
    } catch (e) {
      fail(e);
    }
  };
  // §15.10: the AI groups duplicate cases of the suite; the run drawer applies them.
  const findDuplicates = async (id: number) => {
    try {
      asked(await askDuplicates(project.id, id));
    } catch (e) {
      fail(e);
    }
  };
  const [fromIssue, setFromIssue] = useState<{ key: string; title: string | null } | null>(null);

  const list = cases.data?.[0];
  const all = useMemo(() => {
    // A case that moved between two pages while they loaded is listed once.
    const seen = new Set<number>();
    return (cases.data ?? []).flatMap((p) => p.items).filter((c) => (seen.has(c.id) ? false : (seen.add(c.id), true)));
  }, [cases.data]);
  const loadingMore = cases.isValidating && cases.size > (cases.data?.length ?? 0);
  // More to load: the last page came full (the total of the first page may be out of date).
  const hasMore = (cases.data?.at(-1)?.items.length ?? 0) >= PAGE;
  // The columns that fit while the detail is read beside the list (30b §7.4): the less
  // important ones step aside instead of the table scrolling sideways.
  const tableBox = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(99);
  const paneOpen = where.open !== null;
  const hasRows = all.length > 0;
  useEffect(() => {
    const el = tableBox.current;
    if (!el || !paneOpen || typeof ResizeObserver === "undefined") return void setRoom(99);
    const measure = () => setRoom(Math.max(1, Math.floor((el.clientWidth - 380) / 104)));
    measure();
    const seen = new ResizeObserver(measure);
    seen.observe(el);
    return () => seen.disconnect();
  }, [paneOpen, hasRows]);
  // §15.12: the AI rewrites the ticked cases as BDD or as steps (proposals reviewed in the run drawer).
  const convert = async (direction: ConvertDirection) => {
    const chosen = all.filter((c) => picked.has(c.id));
    const suiteIds = [...new Set(chosen.map((c) => c.suite_id))];
    if (suiteIds.length !== 1) {
      setNote(null);
      setMessage("Lỗi: chọn các testcase cùng một bộ để chuyển dạng bằng AI.");
      return;
    }
    setBusy(true);
    try {
      asked(await askConvert(project.id, suiteIds[0], chosen.map((c) => c.id), direction));
      setPicked(new Set());
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  // A tick is on a case that is listed: what a filter hides is not acted on.
  useEffect(() => {
    setPicked((had) => {
      if (!had.size) return had;
      const here = new Set(all.map((c) => c.id));
      const kept = [...had].filter((id) => here.has(id));
      return kept.length === had.size ? had : new Set(kept);
    });
  }, [all]);
  const canEdit = project.can_edit;
  const suiteList = suites.data ?? [];
  const sectionList = sections.data;
  const chips = activeFilters(where);
  const filtering = chips.length > 0 || term.trim() !== "" || (!!fieldFilter.key && fieldFilter.value !== "");
  const mayExport = useCanIn("tests.export", project.id);
  const exportHref = (fmt: string) => `/api/v1/testcases/export?business_project_id=${project.id}${suite ? `&suite_id=${suite.id}` : ""}&format=${fmt}`;
  // The OMICX sheet (30b §11.6): the ticked cases, else what a filter leaves, else the place.
  const exportScope = picked.size
    ? { ids: [...picked] }
    : filtering
      ? { ids: all.map((c) => c.id) }
      : where.archived
        ? { ids: all.map((c) => c.id) }
        : { ...(suite ? { suite_id: suite.id } : {}), ...(suite && where.section ? { section_id: where.section } : {}) };
  const omicxNote = picked.size
    ? `Mẫu OMICX · ${picked.size} ca đã chọn`
    : filtering
      ? `Mẫu OMICX · ${all.length} ca đang hiện${list && all.length < list.total ? ` (chưa tải hết ${list.total})` : ""}`
      : `Mẫu OMICX · ${where.section && suite ? "section đang xem" : suite ? "bộ đang xem" : "mọi bộ"}`;
  const omicx = (
    [
      ["CSV, dạng Steps", "omicx", "steps"],
      ["CSV, dạng Text", "omicx", "text"],
      ["Excel, dạng Steps", "omicx-xlsx", "steps"],
      ["Excel, dạng Text", "omicx-xlsx", "text"],
    ] as const
  ).map(([label, format, shape]) => ({
    label,
    run: () => void exportCases({ business_project_id: project.id, ...exportScope, format, shape }).catch(fail),
  }));
  const treeSuite = tree.data?.suites.find((s) => s.id === suiteId);
  const chosenSection = where.section !== null ? treeSuite?.sections.find((s) => s.id === where.section) : undefined;
  const milestoneName = (id: number | null | undefined) => {
    const m = id ? milestones.data?.find((x) => x.id === id) : undefined;
    return m ? m.name : id ? `M${id}` : null;
  };
  const inRun = where.run !== null;
  const runLooked = inRun ? openRuns.data?.find((r) => r.id === where.run) : undefined;
  const suiteOf = (id: number) => suiteList.find((s) => s.id === id);
  const writable = (id: number) => {
    const s = suiteOf(id);
    return !!s && s.can_edit && !s.archived && !where.archived;
  };

  // One heading a section (in the order of the tree) followed by its cases, whenever the list is
  // in the order of the sections. Empty sections show while nothing is filtered, to add to them.
  const groups = useMemo<Group[] | null>(() => {
    if (where.sort !== "section" || !tree.data) return null;
    const meta = new Map<number, { path: string }>();
    for (const s of tree.data.suites) for (const x of s.sections) meta.set(x.id, { path: x.path });
    const names = new Map(tree.data.suites.map((s) => [s.id, s.name]));
    const many = suiteId === null && tree.data.suites.length > 1;
    const by = new Map<string, Group>();
    const out: Group[] = [];
    const group = (sId: number, sectionId: number | null, fallback?: string | null) => {
      const key = `${sId}:${sectionId ?? 0}`;
      let g = by.get(key);
      if (!g) {
        const path = sectionId === null ? "Chưa thuộc section nào" : (meta.get(sectionId)?.path ?? fallback ?? "Section khác");
        g = { key, suiteId: sId, sectionId, label: many ? `${names.get(sId) ?? ""} › ${path}` : path, cases: [] };
        by.set(key, g);
        out.push(g);
      }
      return g;
    };
    // The server lists a suite's loose cases, then its sections in reading order. With one
    // suite chosen and nothing filtered, its sections all show, the empty ones too.
    if (treeSuite && !filtering && !where.archived) {
      if (all.some((c) => (c.section_id ?? null) === null)) group(treeSuite.id, null);
      const under = new Set<number>();
      for (const x of treeSuite.sections) {
        if (!chosenSection || x.id === chosenSection.id || (x.parent_id !== null && under.has(x.parent_id))) {
          under.add(x.id);
          group(treeSuite.id, x.id);
        }
      }
    }
    for (const c of all) group(c.suite_id, c.section_id ?? null, c.section).cases.push(c);
    return out;
  }, [where.sort, where.archived, tree.data, treeSuite, chosenSection, suiteId, filtering, all]);

  // The cases in the order they are read on screen (folded sections left out).
  const shownIds = useMemo(
    () => (groups ? groups.filter((g) => !folded.has(g.key)).flatMap((g) => g.cases.map((c) => c.id)) : all.map((c) => c.id)),
    [groups, folded, all],
  );
  const step = (by: 1 | -1) => {
    const next = neighbour(shownIds, where.open, by);
    if (next !== null && next !== where.open) patch({ open: next });
    return next;
  };
  const openCase = where.open !== null ? all.find((c) => c.id === where.open) : undefined;
  /** A result for the open case, in the run looked at (30b §5); "passed" goes on to the next. */
  const record = async (status: string, comment?: string) => {
    const test = openCase?.result;
    if (!inRun || !test || busy) return;
    if (needsComment(status) && !comment) {
      setWhyError(null);
      setWhy(status as ResultStatus);
      return;
    }
    setBusy(true);
    try {
      const at = where.open;
      const next = neighbour(shownIds, at, 1);
      await api.post(`/testcases/tests/${test.test_id}/results`, { status, ...(comment ? { comment } : {}) });
      setWhy(null);
      await Promise.all([cases.mutate(), tree.mutate()]);
      // On to the next, unless the reader moved meanwhile.
      if (status === "passed" && next !== null) setWhere((w) => (w.open === at ? { ...w, open: next } : w));
    } catch (e) {
      if (comment) setWhyError(e instanceof Error ? e.message : String(e));
      else fail(e);
    } finally {
      setBusy(false);
    }
  };
  // Single keys while nothing is typed into (docs/specs/30b §7): J / K, Esc, N, E, X, "/", and
  // P / F / B / R / S for a result when a run is looked at.
  const keys = useRef<(e: KeyboardEvent) => void>(() => {});
  keys.current = (e) => {
    if (shortcutBlocked(e)) return;
    const k = e.key.toLowerCase();
    const moving = k === "j" || k === "k" || k === "arrowdown" || k === "arrowup";
    if (e.repeat && !moving) return;
    // Handled here: the app-wide keys (N makes a task) do not also run.
    const done = () => {
      e.preventDefault();
      e.stopImmediatePropagation();
    };
    // In the pane the arrows scroll what is read.
    const inPane = e.target instanceof Element && !!e.target.closest(".tc-detail");
    if (inPane && (k === "arrowdown" || k === "arrowup")) return;
    // The arrows move between cases only once one is open: before that they scroll the page.
    if (k === "j" || (k === "arrowdown" && where.open !== null)) return void (step(1), done());
    if (k === "k" || (k === "arrowup" && where.open !== null)) return void (step(-1), done());
    if (k === "escape" && where.open !== null) return void (patch({ open: null }), done());
    if (k === "/") return void (searchBox.current?.focus(), done());
    if (k === "n" && suite?.can_edit && !suite.archived && !where.archived) return void (setNewCase({ sectionId: where.section }), done());
    if (where.open === null) return;
    if (k === "e" && canEdit && !where.archived) return void (setEditSignal((n) => n + 1), done());
    if (k === "x" && canEdit && openCase) return void (tick([where.open], !picked.has(where.open)), done());
    const status = Object.entries(STATUS_KEYS).find(([, key]) => key.toLowerCase() === k)?.[0];
    if (status && inRun && project.can_run && openCase?.result) return void (void record(status), done());
  };
  useEffect(() => {
    const on = (e: KeyboardEvent) => keys.current(e);
    window.addEventListener("keydown", on, true);
    return () => window.removeEventListener("keydown", on, true);
  }, []);
  // The row of the open case stays in view while moving with the keys.
  useEffect(() => {
    if (where.open !== null) document.querySelector(".tc-case-row.current")?.scrollIntoView({ block: "nearest" });
  }, [where.open]);

  const holds_ = useMemo(() => {
    const out = new Map<number, number>();
    for (const x of treeSuite?.sections ?? []) out.set(x.id, x.cases);
    return out;
  }, [treeSuite]);

  const dragCases = (c: TestCase) => (e: DragEvent) => {
    const ids = picked.has(c.id) ? [...picked] : [c.id];
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData(CASE_DRAG_TYPE, JSON.stringify(ids));
    e.dataTransfer.setData("text/plain", ids.length > 1 ? `${ids.length} testcase` : `${caseKey(c)} ${c.title}`);
  };
  const dropOn = (key: string, target: number | null) => ({
    onDragOver: (e: DragEvent) => {
      if (!canEdit || ![...e.dataTransfer.types].includes(CASE_DRAG_TYPE)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      setDropOver(key);
    },
    onDragLeave: () => setDropOver((o) => (o === key ? null : o)),
    onDrop: (e: DragEvent) => {
      e.preventDefault();
      setDropOver(null);
      try {
        const ids = (JSON.parse(e.dataTransfer.getData(CASE_DRAG_TYPE)) as number[]).filter((n) => typeof n === "number");
        if (ids.length) moveCases(ids, target);
      } catch {
        /* not a drag of case rows */
      }
    },
    "data-over": dropOver === key ? "" : undefined,
  });

  const menu: { icon: IconName; label: string; danger?: boolean; run: () => void }[] = suite
    ? [
        ...(suite.total && project.can_manage ? [{ icon: "clipboardCheck" as const, label: "Tạo test run cho bộ", run: () => setTestRun({ suite_id: suite.id }) }] : []),
        ...(suite.can_edit_suite ? [{ icon: "edit" as const, label: "Đổi tên bộ", run: () => setModal("rename") }] : []),
        ...(suite.can_edit_suite ? [{ icon: "link" as const, label: "Dự án dùng chung", run: () => setModal("share") }] : []),
        ...(suite.can_edit && canImport && suite.source_url ? [{ icon: "sync" as const, label: "Nhập lại từ Google Sheet", run: () => setModal("import-old") }] : []),
        ...(suite.can_edit && canAi && suite.total ? [{ icon: "sparkle" as const, label: "Rà soát bằng AI", run: () => setModal("audit") }] : []),
        ...(suite.can_edit && canAi && suite.total ? [{ icon: "link" as const, label: "Gợi ý Jira / vùng code bằng AI", run: () => void suggestLinks(suite.id) }] : []),
        ...(suite.can_edit && canAi && suite.total > 1 ? [{ icon: "sparkle" as const, label: "Tìm trùng lặp bằng AI", run: () => void findDuplicates(suite.id) }] : []),
        ...(suite.can_edit && !suite.archived && suite.total ? [{ icon: "search" as const, label: "Tìm & thay", run: () => setModal("replace") }] : []),
        ...(suite.can_edit && canImport && !suite.archived ? [{ icon: "upload" as const, label: "Nhập .feature", run: () => setModal("feature") }] : []),
        ...(suite.total && mayExport
          ? [
              {
                icon: "download" as const,
                label: where.section ? "Xuất .feature (section đang xem)" : "Xuất .feature",
                run: () => {
                  window.location.href = featureExportHref(suite.id, where.section);
                },
              },
            ]
          : []),
        ...(suite.can_edit_suite ? [{ icon: "folder" as const, label: suite.archived ? "Đưa bộ trở lại" : "Lưu trữ bộ", run: () => void archiveSuite(suite, !suite.archived) }] : []),
        ...(suite.can_delete ? [{ icon: "remove" as const, label: "Xoá bộ", danger: true, run: () => setModal("delete") }] : []),
      ]
    : [];
  if (canEdit) menu.push({ icon: "history" as const, label: "Lịch sử thao tác hàng loạt", run: () => setModal("bulkops") });

  const tick = (ids: number[], on: boolean) => {
    const next = new Set(picked);
    for (const id of ids) {
      if (on) next.add(id);
      else next.delete(id);
    }
    setPicked(next);
  };
  const seenCols = useMemo(() => fitColumns(cols, room), [cols, room]);
  const labelsShown = seenCols.includes("labels");
  const cell = (c: TestCase, key: ColumnKey): ReactNode => {
    switch (key) {
      case "result":
        return c.result ? (
          <ResultPill status={c.result.status} statuses={statuses} title={`${c.result.run_key ?? ""} · ${c.result.run_name}`} />
        ) : inRun ? (
          <span className="muted" title="Ca không thuộc test run đang xem">
            –
          </span>
        ) : (
          <ResultPill status="untested" statuses={statuses} />
        );
      case "labels":
        return (
          <span className="tc-labels">
            <span className={`tag tc-origin tc-origin-${c.origin ?? c.source}`}>{ORIGIN_LABEL[(c.origin ?? c.source) as CaseOrigin]}</span>
            {c.tags.slice(0, 3).map((t) => (
              <span key={t} className="tag">
                {t}
              </span>
            ))}
            {c.tags.length > 3 && (
              <span className="tag" title={c.tags.slice(3).join(", ")}>
                +{c.tags.length - 3}
              </span>
            )}
          </span>
        );
      case "type":
        return c.type ? TYPE_LABEL[c.type] : "—";
      case "priority":
        return <PriorityPill value={c.priority} />;
      case "assignee":
        return c.assignee?.name ?? <span className="muted">Chưa giao</span>;
      case "status":
        return <StatusPill value={c.status} />;
      case "estimate":
        return c.estimate ?? <span className="muted">—</span>;
      case "refs":
        return (c.refs ?? []).join(", ") || <span className="muted">—</span>;
      case "jira":
        return c.jira_keys.join(", ") || <span className="muted">—</span>;
      case "kind":
        return KIND_LABEL[c.kind];
      case "updated":
        return c.updated_at ? new Date(c.updated_at).toLocaleDateString("vi-VN") : "—";
    }
  };
  const colCount = 2 + (canEdit ? 1 : 0) + seenCols.length + shownFields.length + (canEdit ? 1 : 0);
  const row = (c: TestCase) => (
    <tr
      key={c.id}
      className={`tc-case-row${c.status === "obsolete" ? " muted" : ""}${picked.has(c.id) ? " picked" : ""}${where.open === c.id ? " current" : ""}`}
      draggable={writable(c.suite_id) && !!suite}
      onDragStart={dragCases(c)}
      aria-current={where.open === c.id ? "true" : undefined}
    >
      {canEdit && (
        <td className="tc-check">
          <input type="checkbox" aria-label={`Chọn ${caseKey(c)}`} checked={picked.has(c.id)} onChange={(e) => tick([c.id], e.target.checked)} />
        </td>
      )}
      <td className="num tc-code-cell">
        <span className="tc-key">{caseKey(c)}</span>
      </td>
      <td>
        <button className="link tc-row-title" title={c.title} onClick={() => patch({ open: c.id })}>
          {c.title}
        </button>
        <div className="small muted tc-row-sub">
          {c.status !== "approved" && <StatusPill value={c.status} />}
          {!groups && !suiteId && <span>{suiteOf(c.suite_id)?.name}</span>}
          {!groups && c.section && (
            <span className="tc-row-section">
              <Icon name="folder" size={12} /> {c.section}
            </span>
          )}
          {c.milestone_id ? <span>{milestoneName(c.milestone_id)}</span> : null}
          {(c.template === "bdd" || c.template === "exploratory") && <span className="tag">{c.template === "bdd" ? "BDD" : TEMPLATE_LABEL.exploratory}</span>}
          {(c.params?.columns?.length ?? 0) > 0 && <span className="tag">{c.params?.rows?.length ?? 0} dòng tham số</span>}
          {!labelsShown &&
            c.tags.map((t) => (
              <span key={t} className="tag">
                {t}
              </span>
            ))}
          {c.needs_check && (
            <span className="warn" title="Tài liệu nguồn đã thay đổi sau khi testcase được viết">
              <Icon name="alert" size={12} /> Cần rà soát
            </span>
          )}
          {c.problems.length > 0 && (
            <span className="warn" title={c.problems.join(", ")}>
              <Icon name="alert" size={12} /> {c.problems.join(", ")}
            </span>
          )}
        </div>
      </td>
      {seenCols.map((k) => (
        <td key={k} className="small tc-nowrap">
          {cell(c, k)}
        </td>
      ))}
      {shownFields.map((f) => (
        <td key={f.key} className="small tc-field-cell">
          {fieldText(f, c.custom?.[f.key], people.data)}
        </td>
      ))}
      {canEdit && (
        <td className="tc-row-actions">
          {!suiteOf(c.suite_id)?.can_edit ? null : where.archived ? (
            <>
              <IconButton icon="history" label={`Khôi phục ${caseKey(c)}`} className="tip-left" disabled={busy} onClick={() => void setArchived([c.id], false)} />
              {canDelete && <IconButton icon="remove" tone="danger" label={`Xoá vĩnh viễn ${caseKey(c)}`} className="tip-left" onClick={() => setDeleting([c])} />}
            </>
          ) : (
            <IconButton icon="folder" label={`Lưu trữ ${caseKey(c)}`} className="tip-left" disabled={busy} onClick={() => void setArchived([c.id], true)} />
          )}
        </td>
      )}
    </tr>
  );

  /** Enter keeps the line open for the next title; Esc leaves. A case made here is a draft. */
  const quickAdd = async () => {
    const title = addTitle.trim();
    if (!adding || !title || addingNow.current) return;
    addingNow.current = true;
    setAddTitle("");
    try {
      await api.post("/testcases", { suite_id: adding.suiteId, section_id: adding.sectionId, title });
      void refresh();
    } catch (e) {
      setAddTitle(title);
      fail(e);
    } finally {
      addingNow.current = false;
    }
  };

  const chipText = (key: FilterKey, value: string): string => {
    if (key === "problem") return FILTER_LABEL.problem;
    const shown =
      key === "type"
        ? TYPE_LABEL[value as keyof typeof TYPE_LABEL]
        : key === "priority"
          ? PRIORITY_LABEL[value as keyof typeof PRIORITY_LABEL]
          : key === "status"
            ? STATUS_LABEL[value as keyof typeof STATUS_LABEL]
            : key === "kind"
              ? KIND_LABEL[value as keyof typeof KIND_LABEL]
              : key === "origin"
                ? ORIGIN_LABEL[value as CaseOrigin]
                : key === "result"
                  ? statusName(value, statuses)
                  : key === "assigned_to"
                    ? value === "0"
                      ? "Chưa giao"
                      : people.data?.find((p) => String(p.id) === value)?.name
                    : key === "milestone_id"
                      ? milestoneName(Number(value))
                      : value;
    return `${FILTER_LABEL[key]}: ${shown ?? value}`;
  };
  const scopeName = chosenSection ? chosenSection.path : suite ? suite.name : "Tất cả bộ";

  return (
    <div className="tc-shell">
      <aside className="card tc-nav" aria-label="Bộ testcase và section">
        <div className="tc-nav-head">
          <strong>Bộ testcase</strong>
          {(canSuites || canImport) && (
            <span className="tc-nav-actions">
              {canImport && !where.archived && (
                <button className="icon-btn" aria-label="Import từ file hoặc Google Sheet" data-tip="Import từ file hoặc Google Sheet" onClick={() => setModal("import")}>
                  <Icon name="upload" size={16} />
                </button>
              )}
              {canSuites && (
                <button className="icon-btn" aria-label="Thêm bộ testcase" data-tip="Thêm bộ testcase" onClick={() => setModal("suite")}>
                  <Icon name="plus" size={16} />
                </button>
              )}
            </span>
          )}
        </div>
        {archivedSuites ? (
          !suites.data ? (
            <Loading error={suites.error} rows={4} />
          ) : (
            <ul className="tc-suites">
              {suiteList.map((s) => (
                <li key={s.id}>
                  <button className={s.id === suiteId ? "active" : undefined} aria-current={s.id === suiteId ? "true" : undefined} onClick={() => pick(s.id, null)} title={s.name}>
                    <span className="tc-suite-name">{s.name}</span>
                    <span className="small muted">{s.total - s.obsolete}</span>
                  </button>
                </li>
              ))}
              {!suiteList.length && <li className="small muted tc-empty-nav">Không có bộ nào đã lưu trữ.</li>}
            </ul>
          )
        ) : (
          <BoardTree
            projectId={project.id}
            tree={tree.data}
            error={tree.error}
            onRetry={() => void tree.mutate()}
            suiteId={suiteId}
            sectionId={where.section}
            onPick={pick}
            statuses={statuses}
            empty={canEdit ? "Chưa có bộ nào: import từ file hoặc tạo bộ mới." : "Chưa có bộ testcase nào."}
          >
            {suite && !where.archived && (
              <SectionTree
                suite={suite}
                sections={sectionList}
                error={sections.error}
                selected={where.section}
                onSelect={(id) => pick(suite.id, id)}
                canEdit={suite.can_edit && !suite.archived}
                canSections={suite.can_edit && canSections && !suite.archived}
                canDelete={suite.can_delete_sections && !suite.archived}
                // A section holding cases is not deleted from here: its cases would go for good (30b §4).
                canDeleteCases={false}
                onChanged={() => refresh()}
                onMoveCases={moveCases}
                onCreateRun={project.can_manage ? (id) => setTestRun({ suite_id: suite.id, section_ids: [id] }) : undefined}
                onMessage={setMessage}
              />
            )}
          </BoardTree>
        )}
        <div className="tc-nav-foot">
          {tree.data && !archivedSuites && (
            <p className="small muted">
              {tree.data.total} ca {where.archived ? "đã lưu trữ" : "đang dùng"}
              {!where.archived && tree.data.docstudio ? ` · ${tree.data.docstudio} từ DocStudio` : ""}
            </p>
          )}
          <label className="inline-check small">
            <input
              type="checkbox"
              checked={where.archived}
              disabled={archivedSuites}
              onChange={(e) => {
                patch({ archived: e.target.checked, open: null });
                setPicked(new Set());
                setAdding(null);
              }}
            />
            Hiện ca đã lưu trữ{tree.data && !where.archived && tree.data.archived ? ` (${tree.data.archived})` : ""}
          </label>
          <label className="inline-check small">
            <input
              type="checkbox"
              checked={archivedSuites}
              onChange={(e) => {
                setArchivedSuites(e.target.checked);
                patch({ archived: false });
                pick(null, null);
              }}
            />
            Bộ đã lưu trữ
          </label>
        </div>
      </aside>

      <section className="tc-main">
        <Message text={message} onClose={() => setMessage(null)} />
        <UndoNotice note={note} onClose={() => setNote(null)} onUndone={() => void refresh()} />
        <CoverageStrip stats={stats.data} error={stats.error} onGenerate={canAi && suiteList.some((s) => s.can_edit) ? setFromIssue : undefined} />

        <div className="tc-head">
          <div className="tc-title">
            <h2>{where.archived ? `Ca đã lưu trữ · ${scopeName}` : scopeName}</h2>
            {suite?.shared && <Pill icon="link">Dùng chung {suite.projects.length} dự án</Pill>}
            {suite && suite.business_project_id !== project.id && <span className="small muted">từ dự án {suite.home_name}</span>}
            {suite?.source_url && (
              <a className="link sm" href={suite.source_url} target="_blank" rel="noreferrer">
                Google Sheet{suite.source_sheet ? ` · ${suite.source_sheet}` : ""}
              </a>
            )}
          </div>
          <div className="tc-actions">
            <BoardColumns value={cols} onChange={keepCols} />
            <ColumnChooser fields={suiteFields} value={columnKeys} onChange={setColumnKeys} />
            {mayExport && <ExportMenu href={exportHref} more={omicx} note={omicxNote} />}
            {suite?.can_edit && canAi && !where.archived && (
              <button className="sm" onClick={() => setModal("generate")}>
                <Icon name="sparkle" size={14} /> Sinh bằng AI
              </button>
            )}
            {suite?.can_edit && !suite.archived && !where.archived && (
              <button className="primary sm" onClick={() => setNewCase({ sectionId: where.section })}>
                <Icon name="plus" size={14} /> Thêm ca
              </button>
            )}
            <MoreMenu items={menu} />
          </div>
        </div>
        {!suite && canEdit && suiteList.length > 0 && !where.archived && (
          <p className="small muted">Chọn một bộ trên cây để thêm ca, sắp lại section, sinh bằng AI hoặc rà soát.</p>
        )}

        <div className="toolbar filters">
          <label className="filter">
            <span className="small muted">Xem kết quả theo</span>
            <select value={where.run ?? ""} onChange={(e) => patch({ run: e.target.value ? Number(e.target.value) : null, result: "" })}>
              <option value="">Kết quả gần nhất</option>
              {(openRuns.data ?? []).map((r) => (
                <option key={r.id} value={r.id}>
                  {r.key} · {r.name}
                </option>
              ))}
            </select>
          </label>
          <label className="filter">
            <span className="small muted">Sắp xếp</span>
            <select value={where.sort} onChange={(e) => patch({ sort: e.target.value as CaseSort })}>
              {SORTS.map((s) => (
                <option key={s} value={s}>
                  {SORT_LABEL[s]}
                </option>
              ))}
            </select>
          </label>
          <label className="filter search">
            <span className="small muted">Tìm</span>
            <input
              ref={searchBox}
              value={term}
              onChange={(e) => setTerm(e.target.value)}
              onKeyDown={(e) => {
                // "C123" then Enter: straight to that case, when it is listed.
                const code = /^c(\d{1,12})$/i.exec(term.trim());
                const hit = e.key === "Enter" && code ? all.find((c) => c.id === Number(code[1])) : undefined;
                if (hit) patch({ open: hit.id });
              }}
              placeholder="C123, tiêu đề, bước, mã quy tắc, nhãn… (không dấu cũng được)" />
          </label>
          <Select label="Type" value={where.type} onChange={(v) => patch({ type: v })} options={CASE_TYPES.map((t) => [t, TYPE_LABEL[t]])} all="Mọi type" />
          <Select label="Ưu tiên" value={where.priority} onChange={(v) => patch({ priority: v })} options={PRIORITIES.map((p) => [p, PRIORITY_LABEL[p]])} all="Mọi mức" />
          <Select
            label="Kết quả"
            value={where.result}
            onChange={(v) => patch({ result: v })}
            options={[...statuses.filter((s) => !s.archived && s.key !== "untested").map((s): [string, string] => [s.key, s.name]), ["untested", "Untested"]]}
            all="Mọi kết quả"
          />
          <Select label="Nguồn" value={where.origin} onChange={(v) => patch({ origin: v })} options={ORIGINS.map((o) => [o, ORIGIN_LABEL[o]])} all="Mọi nguồn" />
          <Select label="Trạng thái" value={where.status} onChange={(v) => patch({ status: v })} options={STATUSES.map((s) => [s, STATUS_LABEL[s]])} all="Còn dùng" />
          <Select label="Cách chạy" value={where.kind} onChange={(v) => patch({ kind: v })} options={[["manual", KIND_LABEL.manual], ["automated", KIND_LABEL.automated]]} all="Mọi cách" />
          <Select
            label="Giao cho"
            value={where.assigned_to}
            onChange={(v) => patch({ assigned_to: v })}
            options={[["0", "Chưa giao"], ...(people.data ?? []).map((p): [string, string] => [String(p.id), p.name])]}
            all="Mọi người"
          />
          {(milestones.data?.length ?? 0) > 0 && (
            <Select
              label="Milestone"
              value={where.milestone_id}
              onChange={(v) => patch({ milestone_id: v })}
              options={(milestones.data ?? []).map((m) => [String(m.id), `${m.key} · ${m.name}`])}
              all="Mọi milestone"
            />
          )}
          {(list?.tags.length ?? 0) > 0 && <Select label="Nhãn" value={where.tag} onChange={(v) => patch({ tag: v })} options={(list?.tags ?? []).map((t) => [t, t])} all="Mọi nhãn" />}
          <FieldFilter fields={suiteFields} people={people.data} value={fieldFilter} onChange={setFieldFilter} />
          <label className="inline-check small tc-problem">
            <input type="checkbox" checked={where.problem} onChange={(e) => patch({ problem: e.target.checked })} />
            Thiếu bước / kết quả
          </label>
        </div>
        {(chips.length > 0 || inRun) && (
          <div className="tc-chips" aria-label="Bộ lọc đang bật">
            {inRun && (
              <span className="tc-chip">
                Kết quả theo {runLooked ? `${runLooked.key} · ${runLooked.name}` : "test run"}
                <button type="button" className="tc-chip-x" aria-label="Về kết quả gần nhất" onClick={() => patch({ run: null, result: "" })}>
                  <Icon name="close" size={12} />
                </button>
              </span>
            )}
            {chips.map(([key, value]) => (
              <span key={key} className="tc-chip">
                {chipText(key, value)}
                <button
                  type="button"
                  className="tc-chip-x"
                  aria-label={`Bỏ lọc ${FILTER_LABEL[key]}`}
                  onClick={() => {
                    if (key === "q") setTerm("");
                    patch(key === "problem" ? { problem: false } : { [key]: "" });
                  }}
                >
                  <Icon name="close" size={12} />
                </button>
              </span>
            ))}
            {chips.length > 0 && (
              <button
                className="ghost sm"
                onClick={() => {
                  setTerm("");
                  setWhere((w) => clearFilters(w));
                  setFieldFilter({ key: "", value: "" });
                }}
              >
                Xoá hết lọc
              </button>
            )}
            {list && <span className="small muted">{list.total} ca khớp</span>}
          </div>
        )}

        {picked.size > 0 && (
          <div className="tc-bulk" role="region" aria-label="Thao tác hàng loạt">
            <strong>Đã chọn {picked.size} ca</strong>
            {where.archived ? (
              <>
                <button className="sm" disabled={busy} onClick={() => void setArchived([...picked], false)}>
                  <Icon name="history" size={14} /> Khôi phục
                </button>
                {canDelete && (
                  <button className="ghost sm tc-danger" disabled={busy} onClick={() => setDeleting(all.filter((c) => picked.has(c.id)))}>
                    <Icon name="remove" size={14} /> Xoá vĩnh viễn
                  </button>
                )}
              </>
            ) : (
              <>
                <button className="sm" disabled={busy} onClick={() => setBulkEdit("tags")}>
                  <Icon name="plus" size={14} /> Gắn nhãn
                </button>
                <BulkSelect
                  label="Giao cho"
                  busy={busy}
                  onPick={(v) => void bulk({ action: "assign", assigned_to: v === "none" ? null : Number(v) }, undefined, (n) => `Đã giao ${n} ca`)}
                >
                  <option value="none">Bỏ giao</option>
                  {(people.data ?? []).map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </BulkSelect>
                {suite && sectionList && (
                  <BulkSelect label="Chuyển section" busy={busy} onPick={(v) => moveCases([...picked], v === "root" ? null : Number(v))}>
                    <option value="root">Gốc của bộ</option>
                    <SectionOptions sections={sectionList} root={null} />
                  </BulkSelect>
                )}
                <button className="ghost sm" disabled={busy} onClick={() => setArchiving(all.filter((c) => picked.has(c.id)))}>
                  <Icon name="folder" size={14} /> Lưu trữ
                </button>
                {project.can_manage && (
                  <button className="ghost sm" disabled={busy} onClick={() => setTestRun({ suite_id: suite?.id, case_ids: [...picked] })}>
                    <Icon name="clipboardCheck" size={14} /> Tạo test run
                  </button>
                )}
                {(canApprove || !approvalOn) && (
                  <button className="ghost sm" disabled={busy} onClick={() => void bulk({ action: "status", status: "approved" }, undefined, (n) => `Đã duyệt ${n} testcase`)}>
                    <Icon name="check" size={14} /> Duyệt
                  </button>
                )}
                <BulkSelect label="Đổi trạng thái" busy={busy} onPick={(v) => void bulk({ action: "status", status: v }, undefined, (n) => `Đã chuyển ${n} testcase sang “${STATUS_LABEL[v as keyof typeof STATUS_LABEL]}”`)}>
                  {STATUSES.filter((s) => s !== "approved" || canApprove || !approvalOn).map((s) => (
                    <option key={s} value={s}>
                      {STATUS_LABEL[s]}
                    </option>
                  ))}
                </BulkSelect>
                <BulkSelect label="Đổi type" busy={busy} onPick={(v) => void bulk({ action: "type", type: v })}>
                  {CASE_TYPES.map((t) => (
                    <option key={t} value={t}>
                      {TYPE_LABEL[t]}
                    </option>
                  ))}
                </BulkSelect>
                <BulkSelect label="Đổi ưu tiên" busy={busy} onPick={(v) => void bulk({ action: "priority", priority: v })}>
                  {PRIORITIES.map((p) => (
                    <option key={p} value={p}>
                      {PRIORITY_LABEL[p]}
                    </option>
                  ))}
                </BulkSelect>
                <BulkSelect label="Đổi cách chạy" busy={busy} onPick={(v) => void bulk({ action: "kind", kind: v }, undefined, (n) => `Đã đổi cách chạy của ${n} testcase`)}>
                  <option value="manual">{KIND_LABEL.manual}</option>
                  <option value="automated">{KIND_LABEL.automated}</option>
                </BulkSelect>
                {milestones.data && (
                  <BulkSelect label="Gắn milestone" busy={busy} onPick={(v) => void bulk({ action: "milestone", milestone_id: v === "none" ? null : Number(v) })}>
                    <option value="none">Bỏ milestone</option>
                    {milestones.data
                      .filter((m) => !m.completed_at)
                      .map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.key} · {m.name}
                        </option>
                      ))}
                  </BulkSelect>
                )}
                <BulkSelect label="Chuyển sang bộ" busy={busy} onPick={(v) => void bulk({ action: "move", suite_id: Number(v) })}>
                  {suiteList
                    .filter((s) => s.can_edit)
                    .map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                </BulkSelect>
                <BulkSelect label="AI chuyển dạng" busy={busy} onPick={(v) => void convert(v as ConvertDirection)}>
                  {(Object.keys(CONVERT_LABEL) as ConvertDirection[]).map((d) => (
                    <option key={d} value={d}>
                      {CONVERT_LABEL[d]}
                    </option>
                  ))}
                </BulkSelect>
                <BulkSelect label="Sửa thêm" busy={busy} onPick={(v) => setBulkEdit(v as BulkEditKind)}>
                  {(Object.keys(BULK_EDIT_LABEL) as BulkEditKind[]).map((k) => (
                    <option key={k} value={k}>
                      {BULK_EDIT_LABEL[k]}
                    </option>
                  ))}
                </BulkSelect>
              </>
            )}
            <button className="ghost sm" disabled={busy} onClick={() => setPicked(new Set())}>
              Bỏ chọn
            </button>
          </div>
        )}

        {!list ? (
          <Loading error={cases.error} rows={8} />
        ) : !all.length && !(groups && groups.length) ? (
          <EmptyState
            icon="clipboardCheck"
            title={filtering ? "Không có ca nào khớp bộ lọc" : where.archived ? "Không có ca nào đã lưu trữ" : chosenSection ? "Section chưa có ca" : "Chưa có testcase"}
          >
            {filtering
              ? "Bỏ bớt điều kiện lọc ở trên để xem lại."
              : canEdit && !where.archived
                ? suite
                  ? "Thêm ca đầu tiên, import từ file, hoặc sinh bằng AI."
                  : "Import từ file (nút ⇪ trên cây) hoặc tạo một bộ testcase."
                : undefined}
          </EmptyState>
        ) : (
          <>
            {cases.error && (
              <p className="small bad tc-list-error" role="alert">
                Không tải được danh sách với điều kiện đang chọn ({errorText(cases.error)}); bên dưới là danh sách trước đó.
                <button className="link sm" onClick={() => void cases.mutate()}>
                  Thử lại
                </button>
              </p>
            )}
            <div className="table-wrap" ref={tableBox}>
              <table className={`tc-table${cases.error || cases.isLoading ? " stale" : ""}`}>
                <thead>
                  <tr>
                    {canEdit && (
                      <th className="tc-check">
                        <input
                          type="checkbox"
                          aria-label="Chọn tất cả ca đang hiện"
                          checked={all.length > 0 && all.every((c) => picked.has(c.id))}
                          onChange={(e) => setPicked(e.target.checked ? new Set(all.map((c) => c.id)) : new Set())}
                        />
                      </th>
                    )}
                    <th scope="col">Mã</th>
                    <th scope="col">Tiêu đề</th>
                    {seenCols.map((k) => (
                      <th key={k} scope="col">
                        {COLUMNS.find((c) => c.key === k)?.label}
                      </th>
                    ))}
                    {shownFields.map((f) => (
                      <th key={f.key} scope="col">
                        {f.name}
                      </th>
                    ))}
                    {canEdit && <th className="tc-row-actions" aria-label="Thao tác" />}
                  </tr>
                </thead>
                {groups ? (
                  groups.map((g) => {
                    const shut = folded.has(g.key);
                    const mayAdd = writable(g.suiteId);
                    return (
                      <tbody key={g.key} className="tc-group">
                        <tr className="tc-group-row" {...(mayAdd && suite ? dropOn(g.key, g.sectionId) : {})}>
                          <th colSpan={colCount} scope="rowgroup">
                            <span className="tc-group-head">
                              {canEdit && g.cases.length > 0 && (
                                <input
                                  type="checkbox"
                                  aria-label={`Chọn cả section ${g.label}`}
                                  checked={g.cases.every((c) => picked.has(c.id))}
                                  onChange={(e) => tick(g.cases.map((c) => c.id), e.target.checked)}
                                />
                              )}
                              <button
                                type="button"
                                className="tc-group-toggle"
                                aria-expanded={!shut}
                                onClick={() => {
                                  const next = new Set(folded);
                                  if (shut) next.delete(g.key);
                                  else next.add(g.key);
                                  setFolded(next);
                                }}
                              >
                                <Icon name={shut ? "chevronRight" : "chevronDown"} size={14} />
                                <span className="tc-group-label">{g.label}</span>
                              </button>
                              <span className="small muted">{g.cases.length}</span>
                              <ProgressBar tally={tallyOf(g.cases, inRun)} statuses={statuses} />
                            </span>
                          </th>
                        </tr>
                        {!shut && g.cases.map(row)}
                        {!shut && !g.cases.length && adding?.key !== g.key && (
                          <tr className="tc-group-empty">
                            <td colSpan={colCount} className="small muted">
                              {g.sectionId !== null && (holds_.get(g.sectionId) ?? 0) > 0
                                ? "Ca của section này chưa được tải (danh sách dài hơn 500 ca): chọn section trên cây để xem."
                                : "Section trống, chưa có ca."}
                            </td>
                          </tr>
                        )}
                        {!shut && mayAdd && adding?.key === g.key && (
                          <tr className="tc-quick-row">
                            <td colSpan={colCount}>
                              <input
                                autoFocus
                                value={addTitle}
                                maxLength={500}
                                aria-label={`Tiêu đề ca mới trong ${g.label}`}
                                placeholder="Tiêu đề ca mới. Enter để lưu và nhập tiếp, Esc để thôi"
                                onChange={(e) => setAddTitle(e.target.value)}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter" && !e.nativeEvent.isComposing) void quickAdd();
                                  if (e.key === "Escape") setAdding(null);
                                }}
                              />
                            </td>
                          </tr>
                        )}
                        {!shut && mayAdd && adding?.key !== g.key && (
                          <tr className="tc-group-foot">
                            <td colSpan={colCount} className="small">
                              <button
                                className="link sm"
                                onClick={() => {
                                  setAddTitle("");
                                  setAdding({ key: g.key, suiteId: g.suiteId, sectionId: g.sectionId });
                                }}
                              >
                                Thêm ca
                              </button>
                              {canSections && (
                                <>
                                  <span className="muted"> | </span>
                                  <button className="link sm" onClick={() => setSubOf({ suiteId: g.suiteId, parentId: g.sectionId, label: g.label })}>
                                    Thêm section con
                                  </button>
                                </>
                              )}
                            </td>
                          </tr>
                        )}
                      </tbody>
                    );
                  })
                ) : (
                  <tbody>{all.map(row)}</tbody>
                )}
              </table>
            </div>
            <p className="small muted tc-foot">
              {all.length < list.total ? `Hiển thị ${all.length}/${list.total} ca; thanh tiến độ của section tính trên các ca đang hiện. ` : `${list.total} ca. `}
              {hasMore && (
                <button className="link sm" disabled={loadingMore} onClick={() => void cases.setSize((cases.data?.length ?? 0) + 1)}>
                  {loadingMore ? "Đang tải…" : `Tải thêm ${Math.max(1, Math.min(PAGE, list.total - all.length))} ca`}
                </button>
              )}{" "}
              {seenCols.length < cols.length && `${cols.length - seenCols.length} cột tạm ẩn khi đang mở chi tiết. `}
              {!inRun && !where.archived && "Kết quả là kết quả gần nhất của ca trên mọi test run; chọn một test run ở “Xem kết quả theo” để ghi kết quả."}
            </p>
          </>
        )}

        {canAi && runs.data && <RunsCard runs={runs.data.runs} onOpen={setRun} />}
      </section>

      {undoEl}
      {(where.open !== null || newCase) && (
        <CaseDrawer
          key={newCase ? "new" : where.open}
          caseId={newCase ? null : where.open}
          suite={suite}
          projectId={project.id}
          sectionId={newCase ? newCase.sectionId : where.section}
          approvalOn={approvalOn}
          canApprove={canApprove}
          onClose={() => {
            if (newCase) setNewCase(null);
            else patch({ open: null });
          }}
          onSaved={() => void refresh()}
          pane
          editSignal={editSignal}
          onArchive={(c) => void setArchived([c.id], true)}
          onDuplicated={where.archived ? undefined : (c) => patch({ open: c.id })}
          paneHead={
            <>
              <IconButton icon="chevronUp" label="Ca trước (K)" className="tip-left" disabled={shownIds.indexOf(where.open ?? -1) <= 0} onClick={() => step(-1)} />
              <IconButton
                icon="chevronDown"
                label="Ca sau (J)"
                className="tip-left"
                disabled={shownIds.indexOf(where.open ?? -1) < 0 || shownIds.indexOf(where.open ?? -1) >= shownIds.length - 1}
                onClick={() => step(1)}
              />
            </>
          }
          paneFoot={
            where.archived ? undefined : (
              <ResultBar
                inRun={inRun}
                runName={runLooked ? `${runLooked.key} · ${runLooked.name}` : null}
                result={openCase?.result ?? null}
                listed={!!openCase}
                mayRecord={project.can_run}
                busy={busy}
                statuses={statuses}
                onRecord={(st) => void record(st)}
              />
            )
          }
        />
      )}
      {archiving && (
        <Modal
          title={`Lưu trữ ${archiving.length} ca?`}
          onClose={() => setArchiving(null)}
          width={460}
          footer={
            <>
              <button type="button" className="ghost" onClick={() => setArchiving(null)}>
                Đóng
              </button>
              <button
                type="button"
                className="primary ink"
                onClick={() => {
                  const ids = archiving.map((c) => c.id);
                  setArchiving(null);
                  void setArchived(ids, true);
                }}
              >
                Lưu trữ {archiving.length} ca
              </button>
            </>
          }
        >
          <p>Ca không bị xoá: mã, nội dung và lịch sử kết quả giữ nguyên, khôi phục được ở “Hiện ca đã lưu trữ”.</p>
          <p className="small muted">Ca đã lưu trữ không còn trong danh sách, số đếm và không chọn được vào test run mới.</p>
        </Modal>
      )}
      {subOf && (
        <SubsectionModal
          at={subOf}
          onClose={() => setSubOf(null)}
          onDone={(name) => {
            setSubOf(null);
            setMessage(`Đã thêm section “${name}”.`);
            void refresh();
          }}
        />
      )}
      {bulkEdit && (
        <BulkEditModal
          kind={bulkEdit}
          ids={[...picked]}
          suites={suiteList.filter((s) => s.can_edit && !s.archived)}
          fields={suiteFields}
          people={people.data}
          currentSuite={suite?.id ?? null}
          onClose={() => setBulkEdit(null)}
          onDone={bulkDone}
        />
      )}
      {modal === "replace" && suite && (
        <ReplaceModal
          suite={suite}
          sections={sectionList}
          initialSection={where.section}
          onClose={() => setModal(null)}
          onApplied={(got) => bulkDone(got, `Đã thay trong ${got.changed} testcase`)}
        />
      )}
      {modal === "feature" && suite && (
        <FeatureImportModal suite={suite} sections={sectionList} initialSection={where.section} onClose={() => setModal(null)} onDone={() => void refresh()} />
      )}
      {modal === "bulkops" && <BulkOpsModal projectId={project.id} onClose={() => setModal(null)} onUndone={() => void refresh()} />}
      {testRun && (
        <CreateRunModal
          projectId={project.id}
          initial={testRun}
          onClose={() => setTestRun(null)}
          onCreated={(runId) => window.location.assign(`/testcases?project=${project.id}&tab=runs&run=${runId}`)}
        />
      )}
      {run !== null && <RunDrawer runId={run} suites={suiteList.filter((s) => s.can_edit)} onClose={() => setRun(null)} onChanged={() => void Promise.all([runs.mutate(), refresh()])} />}
      {(modal === "suite" || modal === "rename") && (
        <SuiteModal
          projectId={project.id}
          suite={modal === "rename" ? suite : null}
          onClose={() => setModal(null)}
          onSaved={(s) => {
            pick(s.id, null);
            void refresh();
          }}
        />
      )}
      {modal === "share" && suite && <ShareModal suite={suite} projects={projects} onClose={() => setModal(null)} onSaved={() => void refresh()} />}
      {why && openCase && (
        <CommentModal
          title={`Ghi ${statusName(why)} cho ${openCase.key ?? `C${openCase.id}`}`}
          status={why}
          busy={busy}
          error={whyError}
          onClose={() => setWhy(null)}
          onSave={(comment) => void record(why, comment)}
        />
      )}
      {modal === "import" && (
        <ImportWizard
          projectId={project.id}
          suites={suiteList.filter((s) => s.can_edit && !s.archived)}
          initialSuite={suite && suite.can_edit && !suite.archived ? suite.id : null}
          initialSection={suite && suite.can_edit && !suite.archived ? where.section : null}
          onClose={() => setModal(null)}
          onImported={() => void refresh()}
          onSee={(done) => {
            setModal(null);
            pick(done.suite_id, null);
          }}
          onOld={() => setModal("import-old")}
        />
      )}
      {modal === "import-old" && (
        <ImportModal projectId={project.id} suites={suiteList.filter((s) => s.can_edit)} initialUrl={suite?.source_url ?? undefined} onClose={() => setModal(null)} onDone={imported} />
      )}
      {(modal === "generate" || modal === "audit") && suite && (
        <AiModal kind={modal} projectId={project.id} suite={suite} limits={runs.data} onClose={() => setModal(null)} onAsked={asked} />
      )}
      {fromIssue && (
        <GenerateFromIssue
          projectId={project.id}
          issueKey={fromIssue.key}
          issueTitle={fromIssue.title}
          suites={suiteList.filter((s) => s.can_edit)}
          initialSuite={suite?.can_edit ? suite.id : null}
          onClose={() => setFromIssue(null)}
          onAsked={asked}
        />
      )}
      {deleting && (
        <DeleteCases
          cases={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={(n) => {
            setMessage(`Đã xoá vĩnh viễn ${n} testcase.`);
            setPicked(new Set());
            if (where.open !== null && deleting.some((c) => c.id === where.open)) patch({ open: null });
            void refresh();
          }}
        />
      )}
      {modal === "delete" && suite && (
        <DeleteSuite
          suite={suite}
          onClose={() => setModal(null)}
          onDeleted={() => {
            setMessage(`Đã xoá bộ “${suite.name}”.`);
            pick(null, null);
            void refresh();
          }}
        />
      )}
    </div>
  );
}

/** The foot of the detail pane: the result of the case where it is looked at, and the buttons that
 *  record one. They work only with a test run chosen in "Xem kết quả theo": a result belongs to a
 *  test of a run, never to the case itself. */
function ResultBar({
  inRun,
  runName,
  result,
  listed,
  mayRecord,
  busy,
  statuses,
  onRecord,
}: {
  /** The case is among those listed: its result is known. */
  listed: boolean;
  inRun: boolean;
  runName: string | null;
  result: TestCase["result"] | null;
  mayRecord: boolean;
  busy: boolean;
  statuses: Parameters<typeof statusName>[1];
  onRecord: (status: string) => void;
}) {
  const hint = !listed
    ? "Ca không nằm trong danh sách đang lọc: bỏ lọc để xem và ghi kết quả."
    : !inRun
    ? "Chọn một test run ở “Xem kết quả theo” để ghi kết quả."
    : !result
      ? "Ca này không thuộc test run đang xem."
      : !mayRecord
        ? "Bạn chưa có quyền ghi kết quả test."
        : null;
  return (
    <div className="tc-result-bar">
      <span className="small tc-result-now">
        {result ? (
          <>
            <ResultPill status={result.status} statuses={statuses} />{" "}
            <span className="muted">
              {result.test_key} · {inRun ? (runName ?? result.run_name) : `${result.run_key} · ${result.run_name}`}
            </span>
          </>
        ) : (
          <span className="muted">{!listed ? "Kết quả: không rõ" : inRun ? "Không có trong test run này" : "Chưa có kết quả ở test run nào"}</span>
        )}
      </span>
      <span className="tc-result-actions" title={hint ?? undefined}>
        {RESULT_STATUSES.filter((s) => s !== "skipped").map((s) => (
          <button key={s} type="button" className="sm" disabled={!!hint || busy} onClick={() => onRecord(s)}>
            {s === "passed" ? "Passed & tiếp" : statusName(s, statuses)} <kbd>{STATUS_KEYS[s]}</kbd>
          </button>
        ))}
      </span>
      {hint && <span className="small muted tc-result-hint">{hint}</span>}
    </div>
  );
}

/** "Thêm section con": a name, under the section the link was in (or at the suite's root). */
function SubsectionModal({ at, onClose, onDone }: { at: { suiteId: number; parentId: number | null; label: string }; onClose: () => void; onDone: (name: string) => void }) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    const value = name.trim();
    if (!value) {
      setError("Nhập tên section.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.post("/testcases/sections", { suite_id: at.suiteId, parent_id: at.parentId, name: value });
      onDone(value);
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Thêm section con"
      onClose={onClose}
      busy={busy}
      width={440}
      footer={
        <>
          <button type="button" className="ghost" onClick={onClose} disabled={busy}>
            Đóng
          </button>
          <button type="button" className="primary" onClick={() => void save()} disabled={busy}>
            {busy ? "Đang thêm…" : "Thêm section"}
          </button>
        </>
      }
    >
      <p className="small muted">Nằm dưới: {at.label}</p>
      <label className="adm-field">
        <span className="small muted">Tên section *</span>
        <input
          autoFocus
          value={name}
          maxLength={200}
          placeholder="Ví dụ: 05.1 - Đổi mật khẩu"
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") void save();
          }}
        />
      </label>
      {error && (
        <p className="small bad" role="alert">
          {error}
        </p>
      )}
    </Modal>
  );
}
