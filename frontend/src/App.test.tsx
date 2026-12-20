import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { listStories, type Story } from "./api";
import App from "./App";

vi.mock("./api", () => ({
  isUnauthorizedError: vi.fn(() => false),
  listStories: vi.fn(),
}));

vi.mock("./telegram", () => ({
  getTelegramLanguage: () => "en",
}));

const story: Story = {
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
};

describe("Mini App navigation", () => {
  beforeEach(() => {
    vi.mocked(listStories).mockReset();
  });

  it("renders a story, opens its details, and switches tabs", async () => {
    vi.mocked(listStories).mockResolvedValue({
      items: [story],
      next_cursor: null,
    });
    render(<App />);

    expect(
      await screen.findByRole("button", { name: /A story from the city/ }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /A story from the city/ }));
    expect(screen.getByText(story.body ?? "")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Explore" }));
    expect(screen.getByRole("heading", { name: "Explore stories" })).toBeVisible();
  });

  it("shows a retry action when loading the feed fails", async () => {
    vi.mocked(listStories).mockRejectedValue(new Error("network failure"));
    render(<App />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Could not load stories.",
    );
    expect(screen.getByRole("button", { name: "Try again" })).toBeEnabled();
  });

  it("offers a create action for an empty feed", async () => {
    vi.mocked(listStories).mockResolvedValue({
      items: [],
      next_cursor: null,
    });
    render(<App />);

    await waitFor(() => expect(screen.getByText("No stories yet.")).toBeVisible());
    fireEvent.click(screen.getByRole("button", { name: "Write the first story" }));
    expect(screen.getByRole("heading", { name: "Create a story" })).toBeVisible();
  });
});
