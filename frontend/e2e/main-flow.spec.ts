import { expect, test } from "@playwright/test";

test("main flow loads and opens a story", async ({ page }) => {
  await page.route("**/api/v1/stories*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [
          {
            id: 8,
            title: "A story from the city",
            body: "Rain fell over the old town.",
            category: "real",
            language: "en",
            anonymous: false,
            status: "approved",
            reject_reason: null,
            views: 2,
            created_at: "2025-01-01T00:00:00Z",
            author_username: "ali",
            reactions: { like: 1, laugh: 0, wow: 0, sad: 0 },
          },
        ],
        next_cursor: null,
      }),
    });
  });

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Yangi hikoyalar" })).toBeVisible();
  await page.getByRole("button", { name: /A story from the city/ }).click();
  await expect(page.getByText("Rain fell over the old town.")).toBeVisible();
  await page.getByRole("button", { name: "Orqaga" }).click();
  await page.getByRole("button", { name: "Yozish" }).click();
  await expect(page.getByRole("heading", { name: "Hikoya yozish" })).toBeVisible();
});
