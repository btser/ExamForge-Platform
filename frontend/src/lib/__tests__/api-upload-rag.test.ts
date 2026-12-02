import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "@/lib/api";

function response(detail: unknown): Response {
  return new Response(JSON.stringify({ detail }), {
    status: 400, headers: { "Content-Type": "application/json" },
  });
}

describe("upload classification API errors", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("limits large preview validation errors to three examples", async () => {
    const errors = Array.from({ length: 100 }, (_, index) => `invalid field ${index + 1}`);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response({
      message: "Dữ liệu preview không hợp lệ", errors,
    })));

    await expect(api.classifyUploadJob("job-1", [], "Toán", 10)).rejects.toThrow(
      /Dữ liệu preview không hợp lệ\ninvalid field 1\ninvalid field 2\ninvalid field 3\n… và các lỗi khác/,
    );
    const fetchMock = vi.mocked(fetch);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [, init] = fetchMock.mock.calls[0];
    expect(init?.method).toBe("POST");
  });

  it("retains all errors when the list is small", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response({
      message: "Invalid preview", errors: ["first", "second"],
    })));

    await expect(api.classifyUploadJob("job-1", [], "Toán", 10)).rejects.toThrow(
      "Invalid preview\nfirst\nsecond",
    );
  });
});
