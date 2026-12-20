import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createStory, type Story } from "../api";
import { CreateScreen } from "./CreateScreen";

vi.mock("@twa-dev/sdk", () => {
  const chain = vi.fn().mockReturnThis();
  return {
    default: {
      MainButton: {
        disable: chain,
        enable: chain,
        hide: chain,
        hideProgress: chain,
        offClick: chain,
        onClick: chain,
        setText: chain,
        show: chain,
        showProgress: chain,
      },
    },
  };
});

vi.mock("../api", () => ({
  createStory: vi.fn(),
  isUnauthorizedError: vi.fn(() => false),
  updateStory: vi.fn(),
}));

const createdStory: Story = {
  id: 11,
  title: "A saved draft",
  body: "A story to review.",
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

describe("CreateScreen", () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.mocked(createStory).mockReset();
  });

  it("submits a validated story and preserves the pending status", async () => {
    vi.mocked(createStory).mockResolvedValue(createdStory);
    const onSuccess = vi.fn();
    const onToast = vi.fn();
    render(
      <CreateScreen language="en" onSuccess={onSuccess} onToast={onToast} />,
    );

    fireEvent.change(screen.getByRole("textbox", { name: /Title/ }), {
      target: { value: "A saved draft" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: /Author name/ }), {
      target: { value: "My pen name" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: /Story/ }), {
      target: { value: "A story to review." },
    });
    fireEvent.submit(screen.getByRole("button", { name: "Submit for review" }).closest("form")!);

    await waitFor(() => {
      expect(createStory).toHaveBeenCalledWith({
        title: "A saved draft",
        author_name: "My pen name",
        body: "A story to review.",
        category: "real",
        language: "en",
        anonymous: false,
      });
    });
    expect(onSuccess).toHaveBeenCalledWith(createdStory);
    expect(onToast).toHaveBeenCalledWith({
      text: "Your story was submitted for review.",
      tone: "success",
    });
  });

  it("keeps the user's text when the API rejects submission", async () => {
    vi.mocked(createStory).mockRejectedValue(new Error("network failure"));
    const onToast = vi.fn();
    render(<CreateScreen language="en" onSuccess={vi.fn()} onToast={onToast} />);

    fireEvent.change(screen.getByRole("textbox", { name: /Title/ }), {
      target: { value: "Keep this title" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: /Story/ }), {
      target: { value: "Keep this story." },
    });
    fireEvent.submit(screen.getByRole("button", { name: "Submit for review" }).closest("form")!);

    await waitFor(() =>
      expect(onToast).toHaveBeenCalledWith({
        text: "Could not submit the story. Your text is still in the form.",
        tone: "error",
      }),
    );
    expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue("Keep this title");
    expect(screen.getByRole("textbox", { name: /Story/ })).toHaveValue("Keep this story.");
  });
});
