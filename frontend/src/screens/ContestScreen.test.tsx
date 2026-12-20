import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { getActiveContest, getContestLeaderboard } from "../api";
import { ContestScreen } from "./ContestScreen";

vi.mock("../api", () => ({
  getActiveContest: vi.fn(),
  getContestLeaderboard: vi.fn(),
  isUnauthorizedError: vi.fn(() => false),
}));

describe("ContestScreen", () => {
  beforeEach(() => {
    vi.mocked(getActiveContest).mockReset();
    vi.mocked(getContestLeaderboard).mockReset();
  });

  it("shows a contest and its ranked stories", async () => {
    vi.mocked(getActiveContest).mockResolvedValue({
      id: 3,
      title: "Spring stories",
      status: "active",
      starts_at: "2025-03-01T00:00:00Z",
      ends_at: "2025-04-01T00:00:00Z",
    });
    vi.mocked(getContestLeaderboard).mockResolvedValue([
      {
        story_id: 8,
        title: "First place",
        author_username: "ali",
        anonymous: false,
        score: 12,
      },
    ]);

    render(<ContestScreen language="en" onCreate={vi.fn()} />);
    expect(await screen.findByText("Spring stories")).toBeVisible();
    expect(screen.getByText("First place")).toBeVisible();
    expect(screen.getByText("12")).toBeVisible();
    expect(getContestLeaderboard).toHaveBeenCalledWith(3);
  });

  it("provides a create action when no contest is active", async () => {
    vi.mocked(getActiveContest).mockResolvedValue(null);
    const onCreate = vi.fn();
    render(<ContestScreen language="en" onCreate={onCreate} />);

    expect(await screen.findByText("There are no active contests right now.")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Write the first story" }));
    expect(onCreate).toHaveBeenCalledOnce();
    expect(getContestLeaderboard).not.toHaveBeenCalled();
  });
});
