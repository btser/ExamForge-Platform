/** Import-only RAG state. This metadata never becomes part of a question row. */
export type UploadDraft = {
  table_question: Record<string, unknown>;
  table_details: { target_table: string; records: Record<string, unknown>[] };
  table_images: {
    id?: number | string;
    storage_path: string;
    url?: string;
    img_type?: string;
    width?: number | null;
    raw_code?: string | null;
    [key: string]: unknown;
  }[];
};

export type RagScope = { subject: string; grade: number };
export type Curriculum = Record<string, Record<string, Record<string, string[]>>>;
export type RagSuggestion = {
  draft_id: string;
  query_hash: string;
  outcome: string;
  reused?: boolean;
  run_token?: string;
  source_run_token?: string;
  suggestion?: { subject: string; grade: number; chapter: string; lesson: string } | null;
};
export type RagJob = {
  rag_status: string;
  rag_run_token?: string;
  rag_error?: string | null;
  suggestions?: RagSuggestion[];
};

type Baseline = {
  content: string;
  query: string;
  labels: string;
  queryHash: string;
  runToken: string;
};
export type TrackedDraft = {
  content: string;
  query: string;
  labels: string;
  contentRevision: number;
  queryRevision: number;
  classificationRevision: number;
  baseline?: Baseline;
};
export type RagTracking = {
  scope: RagScope;
  scopeRevision: number;
  questionSetRevision: number;
  questionSet: string;
  questions: Record<string, TrackedDraft>;
  lastRunScope?: RagScope;
  lastRunToken?: string;
};
export type RunSnapshot = {
  scope: RagScope;
  questions: Record<string, TrackedDraft>;
};

// Exact canonical strings avoid hash collisions in client-side change detection.
// Backend query_hash remains authoritative for caching retrieval results.
export function canonical(value: unknown): string {
  if (value === undefined) return "null";
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  const object = value as Record<string, unknown>;
  return `{${Object.keys(object).sort().filter((key) => object[key] !== undefined)
    .map((key) => `${JSON.stringify(key)}:${canonical(object[key])}`).join(",")}}`;
}

export function createRagTracking(scope: RagScope): RagTracking {
  return { scope: { ...scope }, scopeRevision: 0, questionSetRevision: 0,
    questionSet: "", questions: Object.create(null) as Record<string, TrackedDraft> };
}

export function supportsRag(scope: RagScope): boolean {
  const subject = scope.subject.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  return [10, 11, 12].includes(scope.grade) &&
    (["toan", "vat li", "vat ly", "hoa hoc"].includes(subject) ||
      (subject === "sinh hoc" && scope.grade === 11));
}

function labelKey(item: UploadDraft): string {
  return canonical([item.table_question.chapter || "", item.table_question.lesson || ""]);
}

function queryText(node: unknown): string {
  if (node == null) return "";
  if (typeof node === "string") return node.trim();
  if (Array.isArray(node)) return node.map(queryText).filter(Boolean).join("\n");
  if (typeof node !== "object") return "";
  const value = node as Record<string, unknown>;
  if (["image", "image_inline"].includes(String(value.type))) return "";
  if (value.type === "hard_break") return "\n";
  if (["math", "math_block"].includes(String(value.type))) return value.tex ? `$${String(value.tex).trim()}$` : "";
  if (["text", "code_block"].includes(String(value.type))) return String(value.text || "").trim();
  if (value.type === "paragraph") return (Array.isArray(value.content) ? value.content : [])
    .map(queryText).filter(Boolean).join(" ");
  if (value.type === "table") return (Array.isArray(value.rows) ? value.rows : [])
    .map((row) => Array.isArray(row) ? row.map(queryText).join(" | ") : queryText(row)).join("\n");
  return ["content", "items", "rows", "columns"].filter((key) => key in value)
    .map((key) => queryText(value[key])).filter(Boolean).join("\n");
}

function imageReferences(node: unknown, refs = new Set<string>()): Set<string> {
  if (Array.isArray(node)) node.forEach((child) => imageReferences(child, refs));
  else if (node && typeof node === "object") {
    const value = node as Record<string, unknown>;
    if (["image", "image_inline"].includes(String(value.type)) && value.figure_id != null) {
      refs.add(String(value.figure_id));
    }
    for (const key of ["content", "items", "rows", "columns"]) imageReferences(value[key], refs);
  }
  return refs;
}

function retrievalMaterial(item: UploadDraft) {
  const q = item.table_question;
  const trees = [q.content];
  if (["mc", "tf", "choice", "truefalse"].includes(String(q.question_type))) {
    trees.push(...(item.table_details?.records || []).map((record) => record.content));
  }
  const refs = imageReferences(trees);
  return { type: q.question_type, text: trees.map(queryText).filter(Boolean).join("\n"),
    imageRefs: [...refs].sort(), images: (item.table_images || [])
      .filter((image) => refs.has(String(image.id ?? image.figure_id ?? "")))
      .map((image) => Object.fromEntries(Object.entries(image).filter(([key]) =>
        ["id", "figure_id", "storage_path", "raw_code", "img_type", "sha256", "fingerprint", "content_sha256"].includes(key))))
      .sort((a, b) => canonical(a).localeCompare(canonical(b))) };
}

export function observeRagDrafts(
  state: RagTracking, items: UploadDraft[], scope: RagScope,
): void {
  if (canonical(state.scope) !== canonical(scope)) state.scopeRevision++;
  state.scope = { ...scope };
  const byId = new Map(items.map((item) => [String(item.table_question.public_id), item]));
  const set = canonical(items.map((item) => [String(item.table_question.public_id),
    item.table_question.parent_id || null]).sort((a, b) => String(a[0]).localeCompare(String(b[0]))));
  if (state.questionSet !== set) state.questionSetRevision++;
  state.questionSet = set;
  const queries = new Map<string, string>();
  const visiting = new Set<string>();
  const queryFor = (id: string): string => {
    if (queries.has(id)) return queries.get(id)!;
    if (visiting.has(id)) return "invalid-parent-cycle";
    if (visiting.size >= 128) return "parent-depth-exceeded";
    const item = byId.get(id);
    if (!item) return "missing-parent";
    visiting.add(id);
    const q = item.table_question;
    const parent = q.parent_id ? queryFor(String(q.parent_id)) : null;
    const query = canonical({ scope, grade: Number(q.grade || scope.grade),
      own: retrievalMaterial(item), parent });
    visiting.delete(id);
    queries.set(id, query);
    return query;
  };
  for (const [id, item] of byId) {
    const q = item.table_question;
    const content = canonical({ content: q.content, solution: q.solution,
      question_type: q.question_type, layout_type: q.layout_type,
      details: item.table_details, images: item.table_images });
    const query = queryFor(id);
    const labels = labelKey(item);
    const previous = state.questions[id];
    state.questions[id] = previous ? { ...previous, content, query, labels,
      contentRevision: previous.contentRevision + Number(previous.content !== content),
      queryRevision: previous.queryRevision + Number(previous.query !== query),
      classificationRevision: previous.classificationRevision + Number(previous.labels !== labels),
    } : { content, query, labels, contentRevision: 0, queryRevision: 0, classificationRevision: 0 };
  }
  for (const id of Object.keys(state.questions)) {
    if (!byId.has(id)) delete state.questions[id];
  }
}

export function snapshotRag(state: RagTracking): RunSnapshot {
  return { scope: { ...state.scope }, questions: Object.fromEntries(
    Object.entries(state.questions).map(([id, value]) => [id, { ...value }]),
  ) };
}

export function ragChanges(state: RagTracking) {
  const content: string[] = [], classification: string[] = [], stale: string[] = [], unclassified: string[] = [];
  for (const [id, entry] of Object.entries(state.questions)) {
    if (!entry.baseline) { unclassified.push(id); continue; }
    if (entry.content !== entry.baseline.content) content.push(id);
    if (entry.labels !== entry.baseline.labels) classification.push(id);
    if (entry.query !== entry.baseline.query) stale.push(id);
  }
  return { content, classification, stale, unclassified,
    scopeChangedSinceLastRun: !!state.lastRunScope && canonical(state.scope) !== canonical(state.lastRunScope),
    scopeRevision: state.scopeRevision, questionSetRevision: state.questionSetRevision };
}

export function applyRagSuggestions(
  items: UploadDraft[], state: RagTracking, snapshot: RunSnapshot,
  suggestions: RagSuggestion[], curriculum: Curriculum, runToken: string,
): UploadDraft[] {
  if (canonical(state.scope) !== canonical(snapshot.scope)) return items;
  const byId = new Map(suggestions.map((suggestion) => [suggestion.draft_id, suggestion]));
  return items.map((item) => {
    const id = String(item.table_question.public_id);
    const entry = state.questions[id], captured = snapshot.questions[id], result = byId.get(id);
    if (!entry || !captured || !result || result.outcome !== "suggested" || !result.suggestion) return item;
    if (result.run_token && result.run_token !== runToken) return item;
    if (entry.queryRevision !== captured.queryRevision ||
        entry.classificationRevision !== captured.classificationRevision) return item;
    const label = result.suggestion;
    if (label.subject !== state.scope.subject || label.grade !== state.scope.grade ||
        !curriculum[label.subject]?.[String(label.grade)]?.[label.chapter]?.includes(label.lesson)) return item;
    // A cached result must not undo the teacher's choice on an unchanged question.
    if (result.reused && (entry.baseline?.query === entry.query ||
        (entry.labels !== canonical(["", ""]) && (!entry.baseline || entry.labels !== entry.baseline.labels)))) return item;
    const next = { ...item, table_question: { ...item.table_question,
      chapter: label.chapter, lesson: label.lesson } };
    const labels = labelKey(next);
    state.questions[id] = { ...entry, labels, baseline: {
      content: captured.content, query: captured.query, labels,
      queryHash: result.query_hash, runToken: result.source_run_token || runToken,
    } };
    return next;
  });
}
