import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import api from "@/lib/api";
import { useUploadRag } from "@/hooks/useUploadRag";
import type { UploadDraft } from "@/lib/upload-rag";

vi.mock("@/lib/api", () => ({ default: {
  classifyUploadJob: vi.fn(), getUploadJob: vi.fn(),
} }));

const scope = { subject: "Toán", grade: 12 };
const curriculum = { Toán: { "12": { "Chương 1": ["Bài 1"] } } };
const draft = (id: string, text = `Question ${id}`): UploadDraft => ({
  table_question: { public_id: id, parent_id: null, question_type: "mc", grade: 12,
    content: { type: "text", text }, solution: { type: "text", text: "answer" }, chapter: "", lesson: "" },
  table_details: { target_table: "q_choice_details", records: [{ content: { type: "text", text: "Option" }, is_correct: true }] },
  table_images: [],
});
const answer = (id: string, token = "run-1") => ({
  draft_id: id, query_hash: `hash-${id}`, outcome: "suggested", run_token: token,
  suggestion: { subject: "Toán", grade: 12, chapter: "Chương 1", lesson: "Bài 1" },
});

function options(preview = [draft("q1")]) {
  return { jobId: "job-1", preview, scope, curriculum,
    onApply: vi.fn(), onError: vi.fn() };
}

describe("useUploadRag", () => {
  beforeEach(() => vi.clearAllMocks());

  it("does not classify on mount; button action sends the complete preview and applies done results", async () => {
    const initial = options([draft("q1"), draft("q2")]);
    vi.mocked(api.classifyUploadJob).mockResolvedValue({ job_id: "job-1", rag_status: "pending", rag_run_token: "run-1" });
    vi.mocked(api.getUploadJob).mockResolvedValue({ rag_status: "done", rag_run_token: "run-1",
      suggestions: [answer("q1"), answer("q2")] } as never);
    const { result } = renderHook((props) => useUploadRag(props), { initialProps: initial });

    expect(api.classifyUploadJob).not.toHaveBeenCalled();
    expect(api.getUploadJob).not.toHaveBeenCalled();
    await act(async () => { await result.current.classify(); });

    expect(api.classifyUploadJob).toHaveBeenCalledTimes(1);
    const [jobId, payload, subject, grade, signal] = vi.mocked(api.classifyUploadJob).mock.calls[0];
    expect([jobId, subject, grade]).toEqual(["job-1", "Toán", 12]);
    expect(payload).toEqual(initial.preview);
    expect(payload).not.toBe(initial.preview);
    expect(signal).toBeInstanceOf(AbortSignal);
    expect(initial.onApply.mock.calls[0][0].map((item: UploadDraft) => item.table_question.chapter)).toEqual(["Chương 1", "Chương 1"]);
  });

  it("skips a result for a question edited after the request snapshot", async () => {
    const initial = options([draft("q1")]);
    vi.mocked(api.classifyUploadJob).mockResolvedValue({ job_id: "job-1", rag_status: "pending", rag_run_token: "run-1" });
    let resolveJob!: (value: unknown) => void;
    vi.mocked(api.getUploadJob).mockImplementation(() => new Promise((resolve) => { resolveJob = resolve; }) as never);
    const { result, rerender } = renderHook((props) => useUploadRag(props), { initialProps: initial });
    let operation!: Promise<void>;
    act(() => { operation = result.current.classify(); });
    await act(async () => { await Promise.resolve(); });

    const edited = [draft("q1", "Question changed while retrieval ran")];
    const next = { ...initial, preview: edited };
    rerender(next);
    act(() => { result.current.observePreview(edited); });
    await act(async () => {
      resolveJob({ rag_status: "done", rag_run_token: "run-1", suggestions: [answer("q1")] });
      await operation;
    });
    expect(next.onApply.mock.calls[0][0][0].table_question.content).toEqual(edited[0].table_question.content);
    expect(next.onApply.mock.calls[0][0][0].table_question.chapter).toBe("");
  });

  it("aborts polling when scope changes and ignores the old scope response", async () => {
    const initial = options();
    vi.mocked(api.classifyUploadJob).mockResolvedValue({ job_id: "job-1", rag_status: "pending", rag_run_token: "run-1" });
    let resolveJob!: (value: unknown) => void;
    vi.mocked(api.getUploadJob).mockImplementation(() => new Promise((resolve) => { resolveJob = resolve; }) as never);
    const { result, rerender } = renderHook((props) => useUploadRag(props), { initialProps: initial });
    let operation!: Promise<void>;
    act(() => { operation = result.current.classify(); });
    await act(async () => { await Promise.resolve(); });
    const signal = vi.mocked(api.classifyUploadJob).mock.calls[0][4]!;

    act(() => { result.current.changeScope({ subject: "Hóa Học", grade: 12 }); });
    expect(signal.aborted).toBe(true);
    rerender({ ...initial, scope: { subject: "Hóa Học", grade: 12 } });
    await act(async () => {
      resolveJob({ rag_status: "done", rag_run_token: "run-1", suggestions: [answer("q1")] });
      await operation;
    });
    expect(initial.onApply).not.toHaveBeenCalled();
  });

  it("aborts pending API requests on unmount", async () => {
    const initial = options();
    let requestSignal: AbortSignal | undefined;
    vi.mocked(api.classifyUploadJob).mockImplementation((_job, _data, _subject, _grade, signal) => {
      requestSignal = signal;
      return new Promise((_, reject) => signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")))) as never;
    });
    const { result, unmount } = renderHook((props) => useUploadRag(props), { initialProps: initial });
    act(() => { void result.current.classify(); });
    await act(async () => { await Promise.resolve(); });
    expect(requestSignal?.aborted).toBe(false);
    unmount();
    expect(requestSignal?.aborted).toBe(true);
  });

  it("blocks duplicate classify clicks while one request is active", async () => {
    const initial = options();
    vi.mocked(api.classifyUploadJob).mockImplementation((_job, _data, _subject, _grade, signal) =>
      new Promise((_, reject) => signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")))) as never,
    );
    const { result } = renderHook((props) => useUploadRag(props), { initialProps: initial });
    let first!: Promise<void>;
    act(() => { first = result.current.classify(); });
    await act(async () => { await Promise.resolve(); });
    expect(result.current.running).toBe(true);
    await act(async () => { await result.current.classify(); });
    expect(api.classifyUploadJob).toHaveBeenCalledTimes(1);
    act(() => { result.current.stop(); });
    await act(async () => { await first; });
    expect(result.current.running).toBe(false);
  });
});
