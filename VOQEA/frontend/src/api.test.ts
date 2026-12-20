import { afterEach, describe, expect, it, vi } from "vitest";

import { listStories } from "./api";

vi.mock("@twa-dev/sdk", () => ({
  default: {
    initData: "verified-init-data",
  },
}));

describe("API client", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sends Telegram initData and encodes feed filters", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ items: [], next_cursor: null }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      listStories({ sort: "popular", category: "funny", language: "en" }),
    ).resolves.toEqual({ items: [], next_cursor: null });

    const [url, options] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/stories?sort=popular&category=funny&language=en");
    expect(new Headers(options.headers).get("Authorization")).toBe(
      "tma verified-init-data",
    );
  });

  it("exposes API errors instead of returning empty success-shaped data", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: "Telegram authorization required" }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    await expect(listStories()).rejects.toMatchObject({
      message: "Telegram authorization required",
      status: 401,
    });
  });
});
