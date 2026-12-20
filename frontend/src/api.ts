import WebApp from "@twa-dev/sdk";

export type StoryCategory = "real" | "history" | "funny" | "fiction";
export type StoryLanguage = "uz" | "ru" | "en";
export type StoryStatus = "pending" | "processing" | "approved" | "rejected";
export type ReactionKind = "like" | "laugh" | "wow" | "sad";

export interface Story {
  id: number;
  title: string | null;
  body: string | null;
  category: StoryCategory;
  language: StoryLanguage;
  anonymous: boolean;
  status: StoryStatus;
  reject_reason: string | null;
  views: number;
  created_at: string;
  author_username: string | null;
  reactions: Record<ReactionKind, number>;
}

export interface StoryPage {
  items: Story[];
  next_cursor: string | null;
}

export interface StoryCreateInput {
  title: string;
  author_name: string | null;
  body: string;
  category: StoryCategory;
  language: StoryLanguage;
  anonymous: boolean;
}

export interface UserProfile {
  id: number;
  username: string | null;
  display_name: string | null;
  language: StoryLanguage;
  story_count: number;
  approved_count: number;
  pending_count: number;
  rejected_count: number;
  followers_count: number;
  following_count: number;
  reactions_received: number;
}

export interface Contest {
  id: number;
  title: string;
  status: string;
  starts_at: string | null;
  ends_at: string | null;
}

export interface LeaderboardEntry {
  story_id: number;
  title: string | null;
  author_username: string | null;
  anonymous: boolean;
  score: number;
}

export interface UserSummary {
  id: number;
  username: string | null;
  language: StoryLanguage;
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export function isUnauthorizedError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? "/api/v1";

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const initData = WebApp.initData;
  if (initData) {
    headers.set("Authorization", `tma ${initData}`);
  }
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 10_000);
  let response: Response;
  try {
    response = await fetch(`${apiBase}${path}`, {
      ...init,
      headers,
      signal: controller.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new ApiError("Request timed out", 408);
    }
    throw error;
  } finally {
    window.clearTimeout(timeout);
  }
  if (!response.ok) {
    let message = response.statusText;
    try {
      const payload: unknown = await response.json();
      if (
        typeof payload === "object" &&
        payload !== null &&
        "detail" in payload &&
        typeof payload.detail === "string"
      ) {
        message = payload.detail;
      }
    } catch {
      message = response.statusText;
    }
    throw new ApiError(message, response.status);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export function listStories(options: {
  sort?: "new" | "popular" | "following";
  category?: StoryCategory;
  language?: StoryLanguage;
  search?: string;
  cursor?: string;
  limit?: number;
} = {}): Promise<StoryPage> {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(options)) {
    if (value !== undefined && value !== "") {
      params.set(key, String(value));
    }
  }
  const query = params.size > 0 ? `?${params.toString()}` : "";
  return request<StoryPage>(`/stories${query}`);
}

export function getStory(storyId: number): Promise<Story> {
  return request<Story>(`/stories/${storyId}`);
}

export function createStory(input: StoryCreateInput): Promise<Story> {
  return request<Story>("/stories", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function updateStory(
  storyId: number,
  input: Partial<StoryCreateInput>,
): Promise<Story> {
  return request<Story>(`/stories/${storyId}`, {
    method: "PATCH",
    body: JSON.stringify(input),
  });
}

export function addReaction(
  storyId: number,
  kind: ReactionKind,
): Promise<{ story_id: number; kind: ReactionKind }> {
  return request(`/stories/${storyId}/reactions`, {
    method: "POST",
    body: JSON.stringify({ kind }),
  });
}

export function setBookmark(storyId: number, saved: boolean): Promise<void> {
  return request(`/stories/${storyId}/bookmark`, {
    method: saved ? "PUT" : "DELETE",
  });
}

export function setFollow(targetId: number, followed: boolean): Promise<void> {
  return request(`/users/${targetId}/follow`, {
    method: followed ? "POST" : "DELETE",
  });
}

export function getProfile(): Promise<UserProfile> {
  return request<UserProfile>("/users/me");
}

export function updateProfile(display_name: string | null): Promise<UserProfile> {
  return request<UserProfile>("/users/me", {
    method: "PATCH",
    body: JSON.stringify({ display_name }),
  });
}

export function getMyStories(
  status?: Exclude<StoryStatus, "processing">,
): Promise<Story[]> {
  const query = status ? `?status=${encodeURIComponent(status)}` : "";
  return request<Story[]>(`/users/me/stories${query}`);
}

export function getMyBookmarks(): Promise<Story[]> {
  return request<Story[]>("/users/me/bookmarks");
}

export function getFollowers(): Promise<UserSummary[]> {
  return request<UserSummary[]>("/users/me/followers");
}

export function getFollowing(): Promise<UserSummary[]> {
  return request<UserSummary[]>("/users/me/following");
}

export function getActiveContest(): Promise<Contest | null> {
  return request<Contest | null>("/contests/active");
}

export function getContestLeaderboard(
  contestId: number,
): Promise<LeaderboardEntry[]> {
  return request<LeaderboardEntry[]>(`/contests/${contestId}/leaderboard`);
}

export function exportUserData(): Promise<Record<string, unknown>> {
  return request<Record<string, unknown>>("/users/me/export");
}

export function deleteUserData(): Promise<void> {
  return request<void>("/users/me", { method: "DELETE" });
}
