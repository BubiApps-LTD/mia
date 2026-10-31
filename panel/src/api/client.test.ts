// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it, vi } from "vitest";

import { createApiClient, CSRF_HEADER } from "@/api/client";

describe("panel API client", () => {
  it("calls the typed endpoint on the same origin and returns the parsed body", async () => {
    const fetchStub = vi.fn((input: RequestInfo | URL) => {
      // openapi-fetch hands fetch one prepared Request.
      const request = input instanceof Request ? input : new Request(input);
      expect(request.method).toBe("GET");
      expect(new URL(request.url).pathname).toBe("/api/system");
      expect(request.credentials).toBe("same-origin");
      return Promise.resolve(
        new Response(JSON.stringify({ name: "MIA", version: "0.0.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    });
    const client = createApiClient({ baseUrl: "http://panel.test", fetch: fetchStub });

    const { data, error } = await client.GET("/api/system");

    expect(fetchStub).toHaveBeenCalledOnce();
    expect(error).toBeUndefined();
    expect(data).toEqual({ name: "MIA", version: "0.0.0" });
  });

  it("returns the error body instead of throwing on a non-2xx answer", async () => {
    const fetchStub = vi.fn(() =>
      Promise.resolve(
        new Response(JSON.stringify({ detail: "Not Found" }), {
          status: 404,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    const client = createApiClient({ baseUrl: "http://panel.test", fetch: fetchStub });

    const { data, error, response } = await client.GET("/api/system");

    expect(response.status).toBe(404);
    expect(data).toBeUndefined();
    expect(error).toEqual({ detail: "Not Found" });
  });

  it("sends the CSRF token on state-changing requests only", async () => {
    const seen: Request[] = [];
    const fetchStub = vi.fn((input: RequestInfo | URL) => {
      seen.push(input instanceof Request ? input : new Request(input));
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    const client = createApiClient({
      baseUrl: "http://panel.test",
      fetch: fetchStub,
      csrfToken: () => "abc",
    });

    await client.GET("/api/auth/sessions");
    await client.POST("/api/auth/logout");

    expect(seen.map((r) => [r.method, r.headers.get(CSRF_HEADER)])).toEqual([
      ["GET", null],
      ["POST", "abc"],
    ]);
  });
});
