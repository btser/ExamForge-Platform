import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import UploadPage from "@/app/questions/upload/page";
import api from "@/lib/api";

const mocks = vi.hoisted(() => ({
  replace: vi.fn(), push: vi.fn(),
  getSubjects: vi.fn(), uploadTex: vi.fn(), getUploadJob: vi.fn(),
  classifyUploadJob: vi.fn(), confirmUpload: vi.fn(), confirmUploadAsContest: vi.fn(), cancelUploadJob: vi.fn(),
  toastError: vi.fn(), toastSuccess: vi.fn(),
}));

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: mocks.replace, push: mocks.push }) }));
vi.mock("@/lib/auth-context", () => ({ useAuth: () => ({
  user: { user_id: 7, role: "teacher", name: "Teacher" }, isLoading: false,
}) }));
vi.mock("@/lib/api", () => ({ default: mocks }));
vi.mock("@/lib/toastStore", () => ({ toast: { error: mocks.toastError, success: mocks.toastSuccess } }));
vi.mock("@/components/Sidebar", () => ({ default: () => null }));
vi.mock("@/components/PageHeader", () => ({ default: ({ title }: { title: string }) => <h1>{title}</h1> }));
vi.mock("@/components/LatexRenderer", () => ({ default: () => <div>Question preview</div> }));
vi.mock("@/components/AdaptiveOptionGrid", () => ({ default: () => null }));
vi.mock("@/components/TrueFalseOptionList", () => ({ default: () => null }));
vi.mock("@/components/ShortAnswerDisplay", () => ({ default: () => null }));
vi.mock("@/components/QuestionEditor", () => ({ QuestionEditor: () => null }));
vi.mock("@/components/QuestionCardRail", () => ({ default: () => null }));
vi.mock("@/components/MessageBar", () => ({ default: () => null }));
vi.mock("@/components/icons", () => ({ Icon: () => null }));

const curriculum = {
  "Toán": { "12": { "Chương 1": ["Bài 1"], "Chương 2": ["Bài 2"] } },
  "Hóa Học": { "12": { "Chương H": ["Bài H"] } },
};
const parsed = {
  table_question: {
    public_id: "question-1", parent_id: null, question_type: "mc", grade: 12,
    content: { type: "doc", content: [{ type: "text", text: "Question text" }] },
    solution: { type: "text", text: "Answer" }, chapter: "", lesson: "", complexity: 2,
  },
  table_details: { target_table: "q_choice_details", records: [
    { content: { type: "text", text: "Choice A" }, is_correct: true },
    { content: { type: "text", text: "Choice B" }, is_correct: false },
  ] },
  table_images: [],
};

async function parsePreview() {
  mocks.getSubjects.mockResolvedValue(curriculum);
  mocks.uploadTex.mockResolvedValue({ job_id: "job-ui", status: "done", data: [structuredClone(parsed)] });
  const file = new File(["sample"], "exam.tex", { type: "text/plain" });
  // File input is intentionally hidden; query by type instead of depending on presentation styling.
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [file] } });
  await userEvent.click(screen.getByRole("button", { name: /Trích xuất và Xem trước/ }));
  await screen.findByRole("button", { name: "Phân loại" });
}

describe("upload page RAG action", () => {
  afterEach(() => cleanup());

  beforeEach(() => {
    vi.clearAllMocks();
    mocks.getSubjects.mockResolvedValue(curriculum);
    mocks.confirmUpload.mockResolvedValue({});
    mocks.confirmUploadAsContest.mockResolvedValue({ saved: 1, contest_id: 9 });
    mocks.cancelUploadJob.mockResolvedValue({});
    mocks.classifyUploadJob.mockResolvedValue({ job_id: "job-ui", rag_status: "pending", rag_run_token: "run-ui" });
    mocks.getUploadJob.mockResolvedValue({ rag_status: "done", rag_run_token: "run-ui", suggestions: [
      { draft_id: "question-1", query_hash: "hash", outcome: "suggested", run_token: "run-ui",
        suggestion: { subject: "Hóa Học", grade: 12, chapter: "Chương H", lesson: "Bài H" } },
    ] });
  });

  it("keeps parsing and scope selection idle until the button is pressed; shows no counters or suggestion badges", async () => {
    render(<UploadPage />);
    await parsePreview();
    expect(api.classifyUploadJob).not.toHaveBeenCalled();
    expect(screen.queryByText(/Đã phân loại|\d+\s*\/\s*\d+|%/)).toBeNull();
    expect(screen.queryByText(/Gợi ý RAG|Đề xuất RAG|RAG badge/i)).toBeNull();

    const subject = screen.getAllByRole("combobox")[0];
    await userEvent.click(subject);
    await userEvent.click(await screen.findByRole("option", { name: "Hóa Học" }));
    expect(api.classifyUploadJob).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: "Phân loại" }));
    await waitFor(() => expect(api.classifyUploadJob).toHaveBeenCalledTimes(1));
    const [jobId, data, selectedSubject, grade] = vi.mocked(api.classifyUploadJob).mock.calls[0];
    expect([jobId, selectedSubject, grade]).toEqual(["job-ui", "Hóa Học", 12]);
    expect(data).toHaveLength(1);
    expect(data[0].table_question.public_id).toBe("question-1");
    await waitFor(() => expect(api.getUploadJob).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByRole("button", { name: "Phân loại" }).getAttribute("aria-busy")).toBe("false"));
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("sends the RAG-filled labels through both existing save paths", async () => {
    const user = userEvent.setup();
    mocks.getUploadJob.mockResolvedValue({ rag_status: "done", rag_run_token: "run-ui", suggestions: [
      { draft_id: "question-1", query_hash: "hash", outcome: "suggested", run_token: "run-ui",
        suggestion: { subject: "Toán", grade: 12, chapter: "Chương 1", lesson: "Bài 1" } },
    ] });
    const { unmount } = render(<UploadPage />);
    await parsePreview();
    await user.click(screen.getByRole("button", { name: "Phân loại" }));
    await waitFor(() => expect(api.getUploadJob).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByRole("button", { name: "Phân loại" }).getAttribute("aria-busy")).toBe("false"));
    await user.click(screen.getAllByRole("button", { name: /Lưu\s*$/ })[0]);
    await waitFor(() => expect(api.confirmUpload).toHaveBeenCalledTimes(1));
    const saved = vi.mocked(api.confirmUpload).mock.calls[0][0] as { data: typeof parsed[] };
    expect(saved.data[0].table_question.chapter).toBe("Chương 1");
    expect(saved.data[0].table_question.lesson).toBe("Bài 1");
    unmount();

    vi.clearAllMocks();
    mocks.getSubjects.mockResolvedValue(curriculum);
    mocks.uploadTex.mockResolvedValue({ job_id: "job-ui-2", status: "done", data: [structuredClone(parsed)] });
    mocks.classifyUploadJob.mockResolvedValue({ job_id: "job-ui-2", rag_status: "pending", rag_run_token: "run-ui" });
    mocks.getUploadJob.mockResolvedValue({ rag_status: "done", rag_run_token: "run-ui", suggestions: [
      { draft_id: "question-1", query_hash: "hash", outcome: "suggested", run_token: "run-ui",
        suggestion: { subject: "Toán", grade: 12, chapter: "Chương 1", lesson: "Bài 1" } },
    ] });
    mocks.confirmUploadAsContest.mockResolvedValue({ saved: 1, contest_id: 9 });
    render(<UploadPage />);
    await parsePreview();
    await user.click(screen.getByRole("button", { name: "Phân loại" }));
    await waitFor(() => expect(api.getUploadJob).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByRole("button", { name: "Phân loại" }).getAttribute("aria-busy")).toBe("false"));
    await user.click(screen.getAllByRole("button", { name: /Lưu & tạo đề thi/ })[0]);
    const title = await screen.findByPlaceholderText("Nhập tên đề thi");
    await user.clear(title);
    await user.type(title, "Reviewed exam");
    await user.click(screen.getByRole("button", { name: "Tạo đề thi" }));
    await waitFor(() => expect(api.confirmUploadAsContest).toHaveBeenCalledTimes(1));
    const contest = vi.mocked(api.confirmUploadAsContest).mock.calls[0][0] as { data: typeof parsed[] };
    expect(contest.data[0].table_question.chapter).toBe("Chương 1");
    expect(contest.data[0].table_question.lesson).toBe("Bài 1");
  }, 15000);

  it("applies a common lesson together with its selected common chapter", async () => {
    const user = userEvent.setup();
    mocks.getUploadJob.mockResolvedValue({ rag_status: "done", rag_run_token: "run-ui", suggestions: [
      { draft_id: "question-1", query_hash: "hash", outcome: "suggested", run_token: "run-ui",
        suggestion: { subject: "Toán", grade: 12, chapter: "Chương 2", lesson: "Bài 2" } },
    ] });
    render(<UploadPage />);
    await parsePreview();
    await user.click(screen.getByPlaceholderText("Chương (áp dụng tất cả)"));
    await user.click(await screen.findByRole("option", { name: "Chương 1" }));
    await user.click(screen.getByRole("button", { name: "Phân loại" }));
    await waitFor(() => expect(api.getUploadJob).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByRole("button", { name: "Phân loại" }).getAttribute("aria-busy")).toBe("false"));

    await user.click(screen.getByPlaceholderText("Bài (áp dụng tất cả)"));
    await user.click(await screen.findByRole("option", { name: "Bài 1" }));
    await user.click(screen.getAllByRole("button", { name: /Lưu\s*$/ })[0]);
    await waitFor(() => expect(api.confirmUpload).toHaveBeenCalledTimes(1));
    const saved = vi.mocked(api.confirmUpload).mock.calls[0][0] as { data: typeof parsed[] };
    expect(saved.data[0].table_question.chapter).toBe("Chương 1");
    expect(saved.data[0].table_question.lesson).toBe("Bài 1");
  }, 15000);
});
