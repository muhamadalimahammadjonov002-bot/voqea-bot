import { useCallback, useEffect, useRef, useState } from "react";
import WebApp from "@twa-dev/sdk";

import {
  createStory,
  isUnauthorizedError,
  updateStory,
  type Story,
  type StoryCategory,
  type StoryLanguage,
} from "../api";
import type { Language, TranslationKey } from "../i18n";
import { t } from "../i18n";
import type { ToastMessage } from "../components/Toast";

const draftKey = "voqea.story-draft.v1";
const categories: { value: StoryCategory; label: TranslationKey }[] = [
  { value: "real", label: "categoryReal" },
  { value: "history", label: "categoryHistory" },
  { value: "funny", label: "categoryFunny" },
  { value: "fiction", label: "categoryFiction" },
];
const languages: { value: StoryLanguage; label: TranslationKey }[] = [
  { value: "uz", label: "languageUz" },
  { value: "ru", label: "languageRu" },
  { value: "en", label: "languageEn" },
];

interface StoryDraft {
  title: string;
  author_name: string;
  body: string;
  category: StoryCategory;
  language: StoryLanguage;
  anonymous: boolean;
}

function defaultAuthorName(): string {
  const user = WebApp.initDataUnsafe?.user;
  return [user?.first_name, user?.last_name]
    .filter((name): name is string => Boolean(name))
    .join(" ")
    .slice(0, 120);
}

function readDraft(defaultLanguage: StoryLanguage): {
  draft: StoryDraft;
  error: boolean;
} {
  const authorName = defaultAuthorName();
  const emptyDraft: StoryDraft = {
    title: "",
    author_name: authorName,
    body: "",
    category: "real",
    language: defaultLanguage,
    anonymous: false,
  };
  try {
    const saved = window.localStorage.getItem(draftKey);
    if (!saved) return { draft: emptyDraft, error: false };
    const parsed: unknown = JSON.parse(saved);
    if (
      typeof parsed === "object" &&
      parsed !== null &&
      "title" in parsed &&
      typeof parsed.title === "string" &&
      (!("author_name" in parsed) || typeof parsed.author_name === "string") &&
      "body" in parsed &&
      typeof parsed.body === "string" &&
      "category" in parsed &&
      categories.some(({ value }) => value === parsed.category) &&
      "language" in parsed &&
      languages.some(({ value }) => value === parsed.language) &&
      "anonymous" in parsed &&
      typeof parsed.anonymous === "boolean"
    ) {
      return {
        draft: {
          ...(parsed as Omit<StoryDraft, "author_name">),
          author_name:
            "author_name" in parsed && typeof parsed.author_name === "string"
              ? parsed.author_name
              : authorName,
        },
        error: false,
      };
    }
    console.error("Stored VOQEA draft has an invalid shape.");
  } catch (error) {
    console.error("Could not read the stored VOQEA draft.", error);
    return { draft: emptyDraft, error: true };
  }
  try {
    window.localStorage.removeItem(draftKey);
  } catch (error) {
    console.error("Could not clear the invalid VOQEA draft.", error);
    return { draft: emptyDraft, error: true };
  }
  return { draft: emptyDraft, error: true };
}

export function CreateScreen({
  language,
  initialStory,
  onToast,
  onSuccess,
}: {
  language: Language;
  initialStory?: Story;
  onToast: (message: ToastMessage) => void;
  onSuccess: (story: Story) => void;
}) {
  const [draftLoad] = useState(() =>
    initialStory
      ? {
          draft: {
            title: initialStory.title ?? "",
            author_name: initialStory.author_username ?? defaultAuthorName(),
            body: initialStory.body ?? "",
            category: initialStory.category,
            language: initialStory.language,
            anonymous: initialStory.anonymous,
          },
          error: false,
        }
      : readDraft(language),
  );
  const [draft, setDraft] = useState<StoryDraft>(draftLoad.draft);
  const [storageError, setStorageError] = useState(draftLoad.error);
  const [dirty, setDirty] = useState(false);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved">("idle");
  const [submitting, setSubmitting] = useState(false);
  const formRef = useRef<HTMLFormElement>(null);

  const submit = useCallback(async () => {
    const form = formRef.current;
    if (!form?.reportValidity() || submitting) return;
    if (!draft.title.trim()) {
      onToast({ text: t(language, "storyTitleRequired"), tone: "error" });
      return;
    }
    if (!draft.body.trim()) {
      onToast({ text: t(language, "storyBodyRequired"), tone: "error" });
      return;
    }

    setSubmitting(true);
    try {
      const story = initialStory
        ? await updateStory(initialStory.id, {
            ...draft,
            author_name: draft.anonymous ? null : draft.author_name.trim() || null,
          })
        : await createStory({
            ...draft,
            author_name: draft.anonymous ? null : draft.author_name.trim() || null,
          });
      let draftCleanupFailed = false;
      if (!initialStory) {
        try {
          window.localStorage.removeItem(draftKey);
        } catch (error) {
          console.error("Could not clear the submitted VOQEA draft.", error);
          setStorageError(true);
          draftCleanupFailed = true;
        }
      }
      setDirty(false);
      onToast({
        text: t(
          language,
          draftCleanupFailed ? "storyCreatedDraftCleanupError" : "storyCreated",
        ),
        tone: "success",
      });
      onSuccess(story);
    } catch (cause) {
      onToast({
        text: t(
          language,
          isUnauthorizedError(cause) ? "signInRequired" : "storyCreateError",
        ),
        tone: "error",
      });
    } finally {
      setSubmitting(false);
    }
  }, [draft, initialStory, language, onSuccess, onToast, submitting]);

  useEffect(() => {
    if (!dirty || initialStory) return;
    setSaveState("saving");
    const timeout = window.setTimeout(() => {
      try {
        window.localStorage.setItem(draftKey, JSON.stringify(draft));
        setDirty(false);
        setStorageError(false);
        setSaveState("saved");
      } catch (error) {
        console.error("Could not save the VOQEA story draft.", error);
        setStorageError(true);
        setSaveState("idle");
        onToast({ text: t(language, "draftStorageError"), tone: "error" });
      }
    }, 350);
    return () => window.clearTimeout(timeout);
  }, [dirty, draft, initialStory, language, onToast]);

  useEffect(() => {
    const mainButton = WebApp.MainButton;
    const submitLabel = initialStory ? "editStory" : "submitStory";
    mainButton.setText(t(language, submitLabel)).show();
    if (submitting) mainButton.showProgress();
    else mainButton.hideProgress();
    if (submitting || !draft.title.trim() || !draft.body.trim()) mainButton.disable();
    else mainButton.enable();
    mainButton.onClick(submit);
    return () => {
      mainButton.offClick(submit).hide().hideProgress();
    };
  }, [draft.body, draft.title, initialStory, language, submit, submitting]);

  const updateDraft = <K extends keyof StoryDraft>(
    key: K,
    value: StoryDraft[K],
  ) => {
    setDraft((current) => ({ ...current, [key]: value }));
    setDirty(true);
  };

  return (
    <form
      className="social-form space-y-5 rounded-[26px] p-5"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
      ref={formRef}
    >
      <label className="block space-y-2">
        <span className="font-semibold">{t(language, "titleLabel")}</span>
        <input
          autoComplete="off"
          className="min-h-12 w-full rounded-xl border border-slate-300 bg-transparent px-3 dark:border-slate-700"
          maxLength={120}
          onChange={(event) => updateDraft("title", event.target.value)}
          required
          value={draft.title}
        />
        <span className="block text-right text-xs text-slate-500">
          {draft.title.length}/120
        </span>
      </label>

      <label className="block space-y-2">
        <span className="font-semibold">{t(language, "authorNameLabel")}</span>
        <input
          autoComplete="name"
          className="min-h-12 w-full rounded-xl border border-slate-300 bg-transparent px-3 disabled:opacity-60 dark:border-slate-700"
          disabled={draft.anonymous}
          maxLength={120}
          onChange={(event) => updateDraft("author_name", event.target.value)}
          value={draft.author_name}
        />
      </label>

      <label className="block space-y-2">
        <span className="font-semibold">{t(language, "bodyLabel")}</span>
        <textarea
          className="min-h-48 w-full resize-y rounded-xl border border-slate-300 bg-transparent p-3 dark:border-slate-700"
          maxLength={20_000}
          onChange={(event) => updateDraft("body", event.target.value)}
          required
          value={draft.body}
        />
        <span className="block text-right text-xs text-slate-500">
          {20_000 - draft.body.length} {t(language, "charactersRemaining")}
        </span>
      </label>

      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block space-y-2">
          <span className="font-semibold">{t(language, "categoryLabel")}</span>
          <select
            className="min-h-12 w-full rounded-xl border border-slate-300 bg-transparent px-3 dark:border-slate-700"
            onChange={(event) =>
              updateDraft("category", event.target.value as StoryCategory)
            }
            value={draft.category}
          >
            {categories.map(({ value, label }) => (
              <option key={value} value={value}>
                {t(language, label)}
              </option>
            ))}
          </select>
        </label>

        <label className="block space-y-2">
          <span className="font-semibold">{t(language, "languageLabel")}</span>
          <select
            className="min-h-12 w-full rounded-xl border border-slate-300 bg-transparent px-3 dark:border-slate-700"
            onChange={(event) =>
              updateDraft("language", event.target.value as StoryLanguage)
            }
            value={draft.language}
          >
            {languages.map(({ value, label }) => (
              <option key={value} value={value}>
                {t(language, label)}
              </option>
            ))}
          </select>
        </label>
      </div>

      <label className="flex min-h-11 items-center gap-3">
        <input
          checked={draft.anonymous}
          className="size-5"
          onChange={(event) => updateDraft("anonymous", event.target.checked)}
          type="checkbox"
        />
        <span>{t(language, "anonymousLabel")}</span>
      </label>

      {storageError && (
        <p className="text-sm text-red-700 dark:text-red-300" role="alert">
          {t(language, "draftStorageError")}
        </p>
      )}
      {saveState !== "idle" && (
        <p aria-live="polite" className="text-sm text-slate-500">
          {t(language, saveState === "saving" ? "saveDraft" : "draftSaved")}
        </p>
      )}

      <button
        className="min-h-12 w-full rounded-xl bg-sky-700 px-5 font-semibold text-white disabled:opacity-60"
        disabled={submitting}
        type="submit"
      >
        {t(language, initialStory ? "editStory" : "submitStory")}
      </button>
    </form>
  );
}
