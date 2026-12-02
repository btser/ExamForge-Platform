import { describe, expect, it } from "vitest";
import {
  applyRagSuggestions, createRagTracking, observeRagDrafts, ragChanges,
  snapshotRag, type UploadDraft,
} from "@/lib/upload-rag";

function draft(id: string, overrides: Record<string, unknown> = {}): UploadDraft {
  return {
    table_question: {
      public_id: id, parent_id: null, question_type: "mc", grade: 12,
      content: { type: "doc", content: [{ type: "text", text: `Question ${id}` }] },
      solution: { type: "doc", content: [{ type: "text", text: "gold answer" }] },
      chapter: "", lesson: "", complexity: 2,
      ...overrides,
    },
    table_details: { target_table: "q_choice_details", records: [
      { content: { type: "text", text: "Option A" }, is_correct: true },
      { content: { type: "text", text: "Option B" }, is_correct: false },
    ] },
    table_images: [{ id: "img-1", storage_path: "preview/img-1.png", width: 120, url: "/image" }],
  };
}

const scope = { subject: "Toán", grade: 12 };
const curriculum = { Toán: { "12": { "Chương 1": ["Bài 1"] } } };
const suggestion = (id: string, extra = {}) => ({
  draft_id: id, query_hash: `hash-${id}`, outcome: "suggested",
  suggestion: { subject: "Toán", grade: 12, chapter: "Chương 1", lesson: "Bài 1" },
  ...extra,
});

function addBaseline(state: ReturnType<typeof createRagTracking>) {
  for (const entry of Object.values(state.questions)) {
    entry.baseline = { content: entry.content, query: entry.query, labels: entry.labels,
      queryHash: "baseline-hash", runToken: "baseline-run" };
  }
}

describe("upload RAG preview tracking", () => {
  it("tracks solution, answer key, labels and difficulty without making query stale", () => {
    const item = draft("q1");
    const state = createRagTracking(scope);
    observeRagDrafts(state, [item], scope);
    addBaseline(state);
    const snapshot = snapshotRag(state);
    const labelled = applyRagSuggestions([item], state, snapshot, [suggestion("q1")], curriculum, "run-1");
    observeRagDrafts(state, labelled, scope);

    const edited = structuredClone(labelled);
    edited[0].table_question.solution = { type: "text", text: "teacher-edited explanation" };
    edited[0].table_question.complexity = 4;
    edited[0].table_details.records[0].is_correct = false;
    observeRagDrafts(state, edited, scope);

    expect(ragChanges(state).content).toEqual(["q1"]);
    expect(ragChanges(state).stale).toEqual([]);
    expect(state.questions.q1.queryRevision).toBe(snapshot.questions.q1.queryRevision);
  });

  it("tracks question edits, width-only presentation changes, and ABA reverts by current value", () => {
    const item = draft("q1");
    item.table_question.content = { type: "doc", content: [{ type: "image", figure_id: "img-1" }] };
    const state = createRagTracking(scope);
    observeRagDrafts(state, [item], scope);
    addBaseline(state);
    const initialQuery = state.questions.q1.query;
    const initialRevision = state.questions.q1.queryRevision;

    const width = structuredClone(item);
    width.table_images[0].width = 480;
    observeRagDrafts(state, [width], scope);
    expect(state.questions.q1.query).toBe(initialQuery);
    expect(state.questions.q1.queryRevision).toBe(initialRevision);

    const changed = structuredClone(width);
    changed.table_question.content = { type: "text", text: "new retrieval text" };
    observeRagDrafts(state, [changed], scope);
    expect(ragChanges(state).stale).toEqual(["q1"]);
    const reverted = structuredClone(item);
    reverted.table_images[0].width = 480;
    observeRagDrafts(state, [reverted], scope);
    expect(ragChanges(state).stale).toEqual([]);
    expect(state.questions.q1.queryRevision).toBeGreaterThan(initialRevision);
  });

  it("ignores solution-only and unreferenced image changes but tracks referenced question image content", () => {
    const item = draft("q1");
    item.table_question.content = { type: "doc", content: [{ type: "image", figure_id: "question-image" }] };
    item.table_question.solution = { type: "doc", content: [{ type: "image", figure_id: "solution-image" }] };
    item.table_images = [
      { id: "question-image", storage_path: "question.png", sha256: "q-v1", width: 300 },
      { id: "solution-image", storage_path: "solution.png", sha256: "s-v1", width: 200 },
      { id: "unused-image", storage_path: "unused.png", sha256: "u-v1", width: 100 },
    ];
    const state = createRagTracking(scope);
    observeRagDrafts(state, [item], scope);
    addBaseline(state);
    const initialQuery = state.questions.q1.query;

    const solutionOnly = structuredClone(item);
    solutionOnly.table_images[1].sha256 = "solution-image-changed";
    solutionOnly.table_images[2].sha256 = "unused-image-changed";
    solutionOnly.table_question.solution = { type: "text", text: "new solution" };
    observeRagDrafts(state, [solutionOnly], scope);
    expect(state.questions.q1.query).toBe(initialQuery);
    expect(state.questions.q1.queryRevision).toBe(0);

    const questionImage = structuredClone(solutionOnly);
    questionImage.table_images[0].sha256 = "question-image-v2";
    observeRagDrafts(state, [questionImage], scope);
    expect(state.questions.q1.query).not.toBe(initialQuery);
    expect(ragChanges(state).stale).toContain("q1");
  });

  it("invalidates only children that depend on an edited parent context", () => {
    const p1 = draft("p1", { question_type: "st", content: { type: "text", text: "Context one" } });
    const c1 = draft("c1", { parent_id: "p1" });
    const p2 = draft("p2", { question_type: "st", content: { type: "text", text: "Context two" } });
    const c2 = draft("c2", { parent_id: "p2" });
    const state = createRagTracking(scope);
    observeRagDrafts(state, [p1, c1, p2, c2], scope);
    addBaseline(state);
    const oldC1 = state.questions.c1.query;
    const oldC2 = state.questions.c2.query;

    const changed = structuredClone([p1, c1, p2, c2]);
    changed[0].table_question.content = { type: "text", text: "Context one updated" };
    observeRagDrafts(state, changed, scope);

    expect(state.questions.c1.query).not.toBe(oldC1);
    expect(state.questions.c2.query).toBe(oldC2);
    expect(ragChanges(state).stale).toEqual(["p1", "c1"]);
    expect(ragChanges(state).stale).not.toContain("c2");
  });

  it("applies only current-run suggestions and protects manually changed labels from reuse", () => {
    const item = draft("q1");
    const state = createRagTracking(scope);
    observeRagDrafts(state, [item], scope);
    const firstSnapshot = snapshotRag(state);
    const applied = applyRagSuggestions([item], state, firstSnapshot,
      [suggestion("q1", { run_token: "run-1" })], curriculum, "run-1");
    expect(applied[0].table_question.chapter).toBe("Chương 1");

    const manual = structuredClone(applied);
    manual[0].table_question.chapter = "Chương do giáo viên chọn";
    manual[0].table_question.lesson = "Bài thủ công";
    observeRagDrafts(state, manual, scope);
    const sameInputSnapshot = snapshotRag(state);
    const reused = applyRagSuggestions(manual, state, sameInputSnapshot,
      [suggestion("q1", { reused: true, run_token: "run-2", source_run_token: "run-1" })],
      curriculum, "run-2");
    expect(reused[0].table_question.chapter).toBe("Chương do giáo viên chọn");
    expect(reused[0].table_question.lesson).toBe("Bài thủ công");

    const stale = applyRagSuggestions(manual, state, sameInputSnapshot,
      [suggestion("q1", { run_token: "old-token" })], curriculum, "run-2");
    expect(stale[0]).toBe(manual[0]);
  });

  it("rejects suggestions from a stale scope and unsupported curriculum label", () => {
    const item = draft("q1");
    const state = createRagTracking(scope);
    observeRagDrafts(state, [item], scope);
    const snapshot = snapshotRag(state);
    state.scope = { subject: "Hóa Học", grade: 12 };
    const staleScope = applyRagSuggestions([item], state, snapshot, [suggestion("q1")], curriculum, "run");
    expect(staleScope[0]).toBe(item);
  });
});
