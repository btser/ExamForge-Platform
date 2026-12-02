"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import api from "@/lib/api";
import { applyRagSuggestions, canonical, createRagTracking, observeRagDrafts,
  snapshotRag, supportsRag, type Curriculum, type RagScope, type UploadDraft,
} from "@/lib/upload-rag";

type Options = {
  jobId: string | null;
  preview: UploadDraft[];
  scope: RagScope;
  curriculum: Curriculum;
  onApply: (items: UploadDraft[]) => void;
  onError: (message: string) => void;
};

function pause(signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const abort = () => { clearTimeout(timer); reject(new DOMException("Aborted", "AbortError")); };
    const timer = setTimeout(() => { signal.removeEventListener("abort", abort); resolve(); }, 1000);
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, { once: true });
  });
}

export function useUploadRag(options: Options) {
  const current = useRef(options);
  useLayoutEffect(() => { current.current = options; });
  const tracking = useRef(createRagTracking(options.scope));
  const job = useRef(options.jobId);
  const generation = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const busy = useRef(false);
  const [running, setRunning] = useState(false);

  const stop = () => {
    generation.current++;
    controller.current?.abort();
    controller.current = null;
    busy.current = false;
    setRunning(false);
  };

  const observePreview = (items: UploadDraft[]) => {
    current.current = { ...current.current, preview: items };
    observeRagDrafts(tracking.current, items, current.current.scope);
  };

  const changeScope = (scope: RagScope) => {
    if (canonical(scope) !== canonical(current.current.scope)) stop();
    current.current = { ...current.current, scope };
    observeRagDrafts(tracking.current, current.current.preview, scope);
  };

  useEffect(() => {
    if (job.current !== options.jobId) {
      job.current = options.jobId;
      stop();
      tracking.current = createRagTracking(options.scope);
    }
    observeRagDrafts(tracking.current, options.preview, options.scope);
    // Snapshot edits are also recorded synchronously by page event handlers.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [options.jobId, options.preview, options.scope.subject, options.scope.grade]);

  useEffect(() => () => {
    generation.current++;
    controller.current?.abort();
  }, []);

  const classify = async () => {
    if (busy.current) return;
    const input = current.current;
    if (!input.jobId || !input.preview.length) return;
    if (!supportsRag(input.scope)) {
      input.onError("RAG chưa hỗ trợ môn và lớp đang chọn."); return;
    }
    if (input.preview.some((item) => Number(item.table_question.grade || input.scope.grade) !== input.scope.grade)) {
      input.onError("Vui lòng đồng bộ lớp của các câu bằng ô Lớp ở phần thông tin chung trước khi phân loại."); return;
    }
    observeRagDrafts(tracking.current, input.preview, input.scope);
    const snapshot = snapshotRag(tracking.current);
    const items = JSON.parse(JSON.stringify(input.preview)) as UploadDraft[];
    const turn = ++generation.current;
    const abort = new AbortController();
    controller.current = abort;
    busy.current = true;
    setRunning(true);
    try {
      const started = await api.classifyUploadJob(input.jobId, items, input.scope.subject, input.scope.grade, abort.signal);
      if (turn !== generation.current) return;
      tracking.current.lastRunScope = { ...input.scope };
      tracking.current.lastRunToken = started.rag_run_token;
      while (!abort.signal.aborted && turn === generation.current) {
        const result = await api.getUploadJob(input.jobId, abort.signal);
        if (turn !== generation.current || current.current.jobId !== input.jobId) return;
        if (result.rag_run_token !== started.rag_run_token) {
          throw new Error("Lượt phân loại đã được thay thế. Bạn có thể bấm Phân loại để thử lại.");
        }
        if (["pending", "running"].includes(result.rag_status)) {
          await pause(abort.signal); continue;
        }
        if (result.rag_status === "done") {
          const latest = current.current;
          observeRagDrafts(tracking.current, latest.preview, latest.scope);
          const next = applyRagSuggestions(latest.preview, tracking.current, snapshot,
            result.suggestions || [], latest.curriculum, started.rag_run_token);
          current.current = { ...latest, preview: next };
          latest.onApply(next);
        } else {
          throw new Error(result.rag_error || "Không thể phân loại. Bạn vẫn có thể chọn chương/bài thủ công.");
        }
        return;
      }
    } catch (error) {
      if (!abort.signal.aborted && turn === generation.current) {
        current.current.onError(error instanceof Error ? error.message : "Không thể phân loại câu hỏi.");
      }
    } finally {
      if (turn === generation.current) {
        busy.current = false;
        controller.current = null;
        setRunning(false);
      }
    }
  };

  return { running, classify, stop, observePreview, changeScope, tracking };
}
