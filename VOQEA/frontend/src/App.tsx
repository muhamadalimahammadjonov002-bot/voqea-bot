import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import WebApp from "@twa-dev/sdk";

import {
  addReaction,
  getStory,
  isUnauthorizedError,
  listStories,
  setBookmark,
  type ReactionKind,
  type Story,
  type StoryCategory,
} from "./api";
import { BottomNavigation, type Tab } from "./components/BottomNavigation";
import { Toast, type ToastMessage } from "./components/Toast";
import { getTelegramLanguage } from "./telegram";
import { t, type Language, type TranslationKey } from "./i18n";
import { ContestScreen } from "./screens/ContestScreen";
import { CreateScreen } from "./screens/CreateScreen";
import { ProfileScreen } from "./screens/ProfileScreen";

const screenTitles: Record<Tab, TranslationKey> = {
  home: "homeTitle",
  explore: "exploreTitle",
  create: "createTitle",
  contests: "contestsTitle",
  profile: "profileTitle",
};

const categories: { value: StoryCategory | undefined; label: TranslationKey }[] = [
  { value: undefined, label: "categoryAll" },
  { value: "real", label: "categoryReal" },
  { value: "history", label: "categoryHistory" },
  { value: "funny", label: "categoryFunny" },
  { value: "fiction", label: "categoryFiction" },
];

const reactionLabels: Record<ReactionKind, TranslationKey> = {
  like: "reactionLike",
  laugh: "reactionLaugh",
  wow: "reactionWow",
  sad: "reactionSad",
};

function StoryCard({
  story,
  language,
  onOpen,
}: {
  story: Story;
  language: Language;
  onOpen: (story: Story) => void;
}) {
  const categoryLabel =
    story.category === "history"
      ? "categoryHistory"
      : story.category === "funny"
        ? "categoryFunny"
        : story.category === "fiction"
          ? "categoryFiction"
          : "categoryReal";

  return (
    <button
      className="story-card w-full rounded-[24px] p-5 text-left"
      onClick={() => onOpen(story)}
      type="button"
    >
      <span className="story-category">
        {t(language, categoryLabel)}
      </span>
      <span className="story-title mt-3 block">
        {story.title ?? t(language, "storyAnonymous")}
      </span>
      <span className="story-body mt-2 line-clamp-3 block whitespace-pre-wrap">
        {story.body}
      </span>
      <span className="story-author mt-4 flex items-center gap-2">
        <span className="author-avatar" aria-hidden="true">
          {(story.anonymous
            ? "V"
            : story.author_username?.replace("@", "").slice(0, 1) || "V"
          ).toUpperCase()}
        </span>
        <span>
          {story.anonymous
            ? t(language, "storyAnonymous")
            : story.author_username ?? t(language, "storyAnonymous")}
        </span>
      </span>
      <span className="story-actions mt-4 flex items-center justify-between">
        <span>♡ {Object.values(story.reactions).reduce((total, count) => total + count, 0)}</span>
        <span>{t(language, "storyOpen")} →</span>
      </span>
    </button>
  );
}

function FeedScreen({
  language,
  tab,
  onOpen,
  onCreate,
}: {
  language: Language;
  tab: "home" | "explore";
  onOpen: (story: Story) => void;
  onCreate: () => void;
}) {
  const [sort, setSort] = useState<"new" | "popular" | "following">("new");
  const [category, setCategory] = useState<StoryCategory>();
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [stories, setStories] = useState<Story[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<TranslationKey | null>(null);
  const [pageError, setPageError] = useState<TranslationKey | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const feedSort = tab === "home" ? sort : "new";
  const feedSearch = tab === "explore" ? search : "";

  useEffect(() => {
    const timeout = window.setTimeout(() => setSearch(searchInput.trim()), 250);
    return () => window.clearTimeout(timeout);
  }, [searchInput]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setPageError(null);
    setCursor(null);
    setStories([]);
    void listStories({
      sort: feedSort,
      category,
      search: feedSearch || undefined,
    })
      .then((page) => {
        if (!active) return;
        setStories(page.items);
        setCursor(page.next_cursor);
      })
      .catch((cause: unknown) => {
        if (active) {
          setError(isUnauthorizedError(cause) ? "signInRequired" : "loadError");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [category, feedSearch, feedSort, reloadToken]);

  const loadMore = useCallback(async () => {
    if (!cursor || loadingMore) return;
    setLoadingMore(true);
    setPageError(null);
    try {
      const page = await listStories({
        sort: feedSort,
        category,
        search: feedSearch || undefined,
        cursor,
      });
      setStories((current) => {
        const knownIds = new Set(current.map((story) => story.id));
        return [...current, ...page.items.filter((story) => !knownIds.has(story.id))];
      });
      setCursor(page.next_cursor);
    } catch (cause) {
      setPageError(isUnauthorizedError(cause) ? "signInRequired" : "loadError");
    } finally {
      setLoadingMore(false);
    }
  }, [category, cursor, feedSearch, feedSort, loadingMore]);

  useEffect(() => {
    if (!cursor || !sentinelRef.current || loadingMore || error || pageError) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) void loadMore();
    });
    observer.observe(sentinelRef.current);
    return () => observer.disconnect();
  }, [cursor, error, loadMore, loadingMore, pageError]);

  return (
    <section className="space-y-4">
      {tab === "home" ? (
        <>
          <button
            aria-label={t(language, "createTitle")}
            className="composer-card flex w-full items-center gap-3"
            onClick={onCreate}
            type="button"
          >
            <span className="composer-avatar" aria-hidden="true">V</span>
            <span className="composer-placeholder">
              {t(language, "createFirst")}
            </span>
            <span className="composer-add" aria-hidden="true">+</span>
          </button>
          <div aria-label={t(language, "homeTitle")} className="feed-tabs flex gap-2" role="group">
            {(
              [
                ["new", "feedNew"],
                ["popular", "feedPopular"],
                ["following", "feedFollowing"],
              ] as const
            ).map(([value, label]) => (
              <button
                aria-pressed={sort === value}
                className="feed-tab min-h-11 rounded-full px-4 text-sm font-extrabold"
                key={value}
                onClick={() => setSort(value)}
                type="button"
              >
                {t(language, label)}
              </button>
            ))}
          </div>
        </>
      ) : (
        <>
          <label className="block">
            <span className="sr-only">{t(language, "searchPlaceholder")}</span>
            <input
              className="min-h-12 w-full rounded-xl border border-slate-300 bg-white px-4 dark:border-slate-700 dark:bg-slate-900"
              onChange={(event) => setSearchInput(event.target.value)}
              placeholder={t(language, "searchPlaceholder")}
              type="search"
              value={searchInput}
            />
          </label>
          <div
            aria-label={t(language, "categoryLabel")}
            className="flex gap-2 overflow-x-auto pb-1"
            role="group"
          >
            {categories.map(({ value, label }) => (
              <button
                aria-pressed={category === value}
                className="min-h-11 shrink-0 rounded-full bg-white px-4 text-sm aria-pressed:bg-sky-700 aria-pressed:text-white dark:bg-slate-900"
                key={value ?? "all"}
                onClick={() => setCategory(value)}
                type="button"
              >
                {t(language, label)}
              </button>
            ))}
          </div>
        </>
      )}

      {loading ? (
        <div aria-label={t(language, "loading")} className="space-y-3" role="status">
          {[0, 1, 2].map((item) => (
            <div
              aria-hidden="true"
              className="h-32 animate-pulse rounded-2xl bg-slate-200 dark:bg-slate-800"
              key={item}
            />
          ))}
        </div>
      ) : error ? (
        <section className="rounded-2xl bg-white p-5 text-center dark:bg-slate-900">
          <p role="alert">{t(language, error)}</p>
          <button
            className="mt-4 min-h-11 rounded-xl bg-sky-700 px-5 font-semibold text-white"
            onClick={() => setReloadToken((current) => current + 1)}
            type="button"
          >
            {t(language, "retry")}
          </button>
        </section>
      ) : stories.length === 0 ? (
        <section className="rounded-2xl bg-white p-6 text-center dark:bg-slate-900">
          <p>
            {tab === "explore" && search
              ? t(language, "noSearchResults")
              : t(language, "emptyStories")}
          </p>
          <button
            className="mt-4 min-h-11 rounded-xl bg-sky-700 px-5 font-semibold text-white"
            onClick={onCreate}
            type="button"
          >
            {t(language, "createFirst")}
          </button>
        </section>
      ) : (
        <>
          {stories.map((story) => (
            <StoryCard
              key={story.id}
              language={language}
              onOpen={onOpen}
              story={story}
            />
          ))}
          {pageError && (
            <section className="text-center" role="alert">
              <p>{t(language, pageError)}</p>
              <button
                className="min-h-11 px-4 underline"
                onClick={() => void loadMore()}
                type="button"
              >
                {t(language, "retry")}
              </button>
            </section>
          )}
          {cursor && (
            <div className="py-2 text-center" ref={sentinelRef}>
              <button
                className="min-h-11 rounded-xl px-5 text-sky-700 dark:text-sky-300"
                disabled={loadingMore}
                onClick={() => void loadMore()}
                type="button"
              >
                {loadingMore ? t(language, "loading") : t(language, "loadMore")}
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function StoryDetail({
  story,
  language,
  canEdit,
  onBack,
  onEdit,
  onToast,
}: {
  story: Story;
  language: Language;
  canEdit: boolean;
  onBack: () => void;
  onEdit: () => void;
  onToast: (message: ToastMessage) => void;
}) {
  const [counts, setCounts] = useState(story.reactions);
  const [reacted, setReacted] = useState(false);
  const [bookmarked, setBookmarked] = useState(false);
  const [busy, setBusy] = useState(false);

  const react = async (kind: ReactionKind) => {
    if (busy || reacted) return;
    setBusy(true);
    try {
      await addReaction(story.id, kind);
      setReacted(true);
      setCounts((current) => ({ ...current, [kind]: (current[kind] ?? 0) + 1 }));
    } catch (cause) {
      onToast({
        text: t(language, isUnauthorizedError(cause) ? "signInRequired" : "actionError"),
        tone: "error",
      });
    } finally {
      setBusy(false);
    }
  };

  const toggleBookmark = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await setBookmark(story.id, !bookmarked);
      setBookmarked((current) => !current);
    } catch (cause) {
      onToast({
        text: t(language, isUnauthorizedError(cause) ? "signInRequired" : "actionError"),
        tone: "error",
      });
    } finally {
      setBusy(false);
    }
  };

  const share = async () => {
    const url = new URL(window.location.href);
    url.searchParams.set("story", String(story.id));
    const shareUrl = url.toString();
    try {
      if (navigator.share) {
        await navigator.share({
          title: story.title ?? t(language, "storyAnonymous"),
          text: story.body ?? "",
          url: shareUrl,
        });
      } else if (navigator.clipboard) {
        await navigator.clipboard.writeText(shareUrl);
        onToast({ text: t(language, "shareStory"), tone: "success" });
      } else {
        WebApp.openTelegramLink(
          `https://t.me/share/url?url=${encodeURIComponent(shareUrl)}&text=${encodeURIComponent(story.title ?? "")}`,
        );
      }
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      onToast({ text: t(language, "shareError"), tone: "error" });
    }
  };

  return (
    <section aria-label={t(language, "storyOpen")} className="space-y-4">
      <button
        className="min-h-11 rounded-xl px-3 text-sm font-semibold text-sky-700 dark:text-sky-300"
        onClick={onBack}
        type="button"
      >
        {t(language, "storyBack")}
      </button>
      <article className="rounded-2xl bg-white p-5 shadow-sm dark:bg-slate-900">
        <div className="flex items-start justify-between gap-3">
          <h2 className="text-xl font-bold">{story.title ?? t(language, "storyAnonymous")}</h2>
          <button
            aria-label={t(language, "shareStory")}
            className="min-h-11 min-w-11 rounded-xl text-sky-700 dark:text-sky-300"
            onClick={() => void share()}
            type="button"
          >
            ↗
          </button>
        </div>
        <p className="mt-2 text-sm text-slate-500">
          {story.anonymous
            ? t(language, "storyAnonymous")
            : story.author_username ?? t(language, "storyAnonymous")}
        </p>
        <p className="mt-5 whitespace-pre-wrap leading-7">{story.body}</p>

        <div className="mt-5 flex flex-wrap gap-2 border-t border-slate-200 pt-4 dark:border-slate-700">
          <button
            aria-pressed={bookmarked}
            className="min-h-11 rounded-xl bg-slate-100 px-4 text-sm aria-pressed:bg-sky-100 dark:bg-slate-800"
            disabled={busy || story.status !== "approved"}
            onClick={() => void toggleBookmark()}
            type="button"
          >
            {t(language, bookmarked ? "unbookmarkStory" : "bookmarkStory")}
          </button>
          <button
            className="min-h-11 rounded-xl bg-slate-100 px-4 text-sm dark:bg-slate-800"
            onClick={() => void share()}
            type="button"
          >
            {t(language, "shareStory")}
          </button>
          {canEdit && story.status !== "approved" && (
            <button
              className="min-h-11 rounded-xl bg-slate-100 px-4 text-sm dark:bg-slate-800"
              onClick={onEdit}
              type="button"
            >
              {t(language, "editStory")}
            </button>
          )}
        </div>
      </article>
      {story.status === "approved" && (
        <section className="rounded-2xl bg-white p-5 shadow-sm dark:bg-slate-900">
          <h3 className="font-semibold">{t(language, "reactions")}</h3>
          <div className="mt-3 grid grid-cols-2 gap-2">
            {(
              [
                ["like", "♥"],
                ["laugh", "☺"],
                ["wow", "✦"],
                ["sad", "☹"],
              ] as const
            ).map(([kind, icon]) => (
              <button
                aria-label={`${t(language, reactionLabels[kind])}: ${counts[kind] ?? 0}`}
                className="min-h-12 rounded-xl bg-slate-100 px-3 text-sm disabled:opacity-60 dark:bg-slate-800"
                disabled={busy || reacted}
                key={kind}
                onClick={() => void react(kind)}
                type="button"
              >
                <span aria-hidden="true">{icon} </span>
                {t(language, reactionLabels[kind])} · {counts[kind] ?? 0}
              </button>
            ))}
          </div>
        </section>
      )}
    </section>
  );
}

export default function App() {
  const [language] = useState(getTelegramLanguage);
  const [activeTab, setActiveTab] = useState<Tab>("home");
  const [selectedStory, setSelectedStory] = useState<Story | null>(null);
  const [selectedStoryIsOwn, setSelectedStoryIsOwn] = useState(false);
  const [editingStory, setEditingStory] = useState<Story | undefined>();
  const [storyLoading, setStoryLoading] = useState(false);
  const [storyLoadError, setStoryLoadError] = useState<TranslationKey | null>(null);
  const [toast, setToast] = useState<ToastMessage | null>(null);

  const showToast = useCallback((message: ToastMessage) => setToast(message), []);

  useEffect(() => {
    if (!toast) return;
    const timeout = window.setTimeout(() => setToast(null), 4_000);
    return () => window.clearTimeout(timeout);
  }, [toast]);

  useEffect(() => {
    const storyId = Number(new URLSearchParams(window.location.search).get("story"));
    if (!Number.isSafeInteger(storyId) || storyId < 1) return;
    let active = true;
    setStoryLoading(true);
    void getStory(storyId)
      .then((story) => {
        if (active) setSelectedStory(story);
      })
      .catch((cause: unknown) => {
        if (active) {
          setStoryLoadError(isUnauthorizedError(cause) ? "signInRequired" : "loadError");
        }
      })
      .finally(() => {
        if (active) setStoryLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const openStory = useCallback((story: Story, own = false) => {
    setStoryLoadError(null);
    setSelectedStory(story);
    setSelectedStoryIsOwn(own);
    const url = new URL(window.location.href);
    url.searchParams.set("story", String(story.id));
    window.history.pushState(null, "", url);
  }, []);

  const closeStory = useCallback(() => {
    setSelectedStory(null);
    setSelectedStoryIsOwn(false);
    const url = new URL(window.location.href);
    url.searchParams.delete("story");
    window.history.replaceState(null, "", url);
  }, []);

  const openCreate = useCallback(() => {
    closeStory();
    setEditingStory(undefined);
    setActiveTab("create");
  }, [closeStory]);

  const editSelectedStory = useCallback(() => {
    if (!selectedStory) return;
    setEditingStory(selectedStory);
    closeStory();
    setActiveTab("create");
  }, [closeStory, selectedStory]);

  const storyTitle = useMemo(
    () =>
      selectedStory
        ? selectedStory.title ?? t(language, "storyAnonymous")
        : t(language, screenTitles[activeTab]),
    [activeTab, language, selectedStory],
  );

  return (
    <div className="min-h-dvh pb-24 text-slate-950 dark:text-slate-50">
      <header className="premium-header sticky top-0 z-10 px-4 py-4">
        <div className="mx-auto max-w-xl">
          <div className="flex items-center gap-3">
            <img
              className="brand-mark"
              src="/assets/voqea-logo-square.jpg"
              alt="VOQEA"
            />
            <div className="min-w-0">
              <p className="brand-name">{t(language, "appName")}</p>
              <h1 className="header-title truncate">{storyTitle}</h1>
            </div>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-xl space-y-4 px-4 py-5">
        {selectedStory ? (
          <StoryDetail
            canEdit={selectedStoryIsOwn}
            key={selectedStory.id}
            language={language}
            onBack={closeStory}
            onEdit={editSelectedStory}
            onToast={showToast}
            story={selectedStory}
          />
        ) : storyLoading ? (
          <p aria-live="polite" className="py-12 text-center text-slate-500">
            {t(language, "loading")}
          </p>
        ) : storyLoadError ? (
          <section className="rounded-2xl bg-white p-6 text-center dark:bg-slate-900">
            <p role="alert">{t(language, storyLoadError)}</p>
            <button
              className="mt-4 min-h-11 rounded-xl bg-sky-700 px-5 font-semibold text-white"
              onClick={() => {
                setStoryLoadError(null);
                const id = Number(new URLSearchParams(window.location.search).get("story"));
                void getStory(id)
                  .then(setSelectedStory)
                  .catch((cause: unknown) =>
                    setStoryLoadError(
                      isUnauthorizedError(cause) ? "signInRequired" : "loadError",
                    ),
                  );
              }}
              type="button"
            >
              {t(language, "retry")}
            </button>
          </section>
        ) : activeTab === "home" || activeTab === "explore" ? (
          <FeedScreen
            key={activeTab}
            language={language}
            onCreate={openCreate}
            onOpen={(story) => openStory(story)}
            tab={activeTab}
          />
        ) : activeTab === "create" ? (
          <CreateScreen
            initialStory={editingStory}
            key={editingStory?.id ?? "new-story"}
            language={language}
            onSuccess={() => {
              setEditingStory(undefined);
              setActiveTab("home");
            }}
            onToast={showToast}
          />
        ) : activeTab === "contests" ? (
          <ContestScreen language={language} onCreate={openCreate} />
        ) : (
          <ProfileScreen
            key="profile"
            language={language}
            onCreate={openCreate}
            onDeleted={() => {
              setActiveTab("home");
              setSelectedStory(null);
            }}
            onOpenStory={(story) => openStory(story, true)}
            onToast={showToast}
          />
        )}
      </main>

      <BottomNavigation
        activeTab={activeTab}
        language={language}
        onChange={(tab) => {
          closeStory();
          setEditingStory(undefined);
          setActiveTab(tab);
        }}
      />
      <Toast
        language={language}
        message={toast}
        onDismiss={() => setToast(null)}
      />
    </div>
  );
}
