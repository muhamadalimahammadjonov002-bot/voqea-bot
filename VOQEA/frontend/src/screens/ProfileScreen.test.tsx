import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  getFollowers,
  getFollowing,
  getMyBookmarks,
  getMyStories,
  getProfile,
  updateProfile,
  type Story,
} from "../api";
import { ProfileScreen } from "./ProfileScreen";

vi.mock("../api", () => ({
  deleteUserData: vi.fn(),
  exportUserData: vi.fn(),
  getFollowers: vi.fn(),
  getFollowing: vi.fn(),
  getMyBookmarks: vi.fn(),
  getMyStories: vi.fn(),
  getProfile: vi.fn(),
  updateProfile: vi.fn(),
  isUnauthorizedError: vi.fn(() => false),
}));

const story: Story = {
  id: 8,
  title: "My pending story",
  body: "A story awaiting review.",
  category: "real",
  language: "en",
  anonymous: false,
  status: "pending",
  reject_reason: null,
  views: 0,
  created_at: "2025-01-01T00:00:00Z",
  author_username: "ali",
  reactions: { like: 0, laugh: 0, wow: 0, sad: 0 },
};

describe("ProfileScreen", () => {
  beforeEach(() => {
    vi.mocked(getProfile).mockReset();
    vi.mocked(getMyStories).mockReset();
    vi.mocked(getMyBookmarks).mockReset();
    vi.mocked(getFollowers).mockReset();
    vi.mocked(getFollowing).mockReset();
    vi.mocked(updateProfile).mockReset();
  });

  it("shows account stats, story status, and follower lists", async () => {
    vi.mocked(getProfile).mockResolvedValue({
      id: 4,
      username: "ali",
      display_name: null,
      language: "en",
      story_count: 1,
      approved_count: 0,
      pending_count: 1,
      rejected_count: 0,
      followers_count: 1,
      following_count: 0,
      reactions_received: 0,
    });
    vi.mocked(getMyStories).mockResolvedValue([story]);
    vi.mocked(getMyBookmarks).mockResolvedValue([]);
    vi.mocked(getFollowers).mockResolvedValue([
      { id: 5, username: "reader", language: "en" },
    ]);

    const onOpenStory = vi.fn();
    render(
      <ProfileScreen
        language="en"
        onCreate={vi.fn()}
        onDeleted={vi.fn()}
        onOpenStory={onOpenStory}
        onToast={vi.fn()}
      />,
    );

    expect(await screen.findByText("@ali")).toBeVisible();
    expect(screen.getByText("My pending story")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /Followers: 1/ }));
    expect(await screen.findByText("@reader")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /My pending story/ }));
    expect(onOpenStory).toHaveBeenCalledWith(story);
  });

  it("saves the editable profile display name", async () => {
    const profile = {
      id: 4,
      username: "ali",
      display_name: null,
      language: "en" as const,
      story_count: 0,
      approved_count: 0,
      pending_count: 0,
      rejected_count: 0,
      followers_count: 0,
      following_count: 0,
      reactions_received: 0,
    };
    vi.mocked(getProfile).mockResolvedValue(profile);
    vi.mocked(getMyStories).mockResolvedValue([]);
    vi.mocked(getMyBookmarks).mockResolvedValue([]);
    vi.mocked(updateProfile).mockResolvedValue({
      ...profile,
      display_name: "Pen name",
    });
    const onToast = vi.fn();

    render(
      <ProfileScreen
        language="en"
        onCreate={vi.fn()}
        onDeleted={vi.fn()}
        onOpenStory={vi.fn()}
        onToast={onToast}
      />,
    );
    fireEvent.change(await screen.findByRole("textbox", { name: "Profile name" }), {
      target: { value: "Pen name" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save profile" }));

    await waitFor(() => {
      expect(updateProfile).toHaveBeenCalledWith("Pen name");
      expect(onToast).toHaveBeenCalledWith({
        text: "Profile saved.",
        tone: "success",
      });
    });
  });
});
