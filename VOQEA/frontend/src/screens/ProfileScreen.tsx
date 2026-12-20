import { useCallback, useEffect, useState } from "react";

import {
  deleteUserData,
  exportUserData,
  getFollowers,
  getFollowing,
  getMyBookmarks,
  getMyStories,
  getProfile,
  isUnauthorizedError,
  updateProfile,
  type Story,
  type UserProfile,
  type UserSummary,
} from "../api";
import type { ToastMessage } from "../components/Toast";
import type { Language, TranslationKey } from "../i18n";
import { t } from "../i18n";

type StoryFilter = "all" | "pending" | "approved" | "rejected" | "bookmarks";
type PeopleFilter = "none" | "followers" | "following";

const storyFilters: { value: StoryFilter; label: TranslationKey }[] = [
  { value: "all", label: "myStories" },
  { value: "pending", label: "statusPending" },
  { value: "approved", label: "statusApproved" },
  { value: "rejected", label: "statusRejected" },
  { value: "bookmarks", label: "myBookmarks" },
];

export function ProfileScreen({
  language,
  onOpenStory,
  onCreate,
  onToast,
  onDeleted,
}: {
  language: Language;
  onOpenStory: (story: Story) => void;
  onCreate: () => void;
  onToast: (message: ToastMessage) => void;
  onDeleted: () => void;
}) {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [profileName, setProfileName] = useState("");
  const [stories, setStories] = useState<Story[]>([]);
  const [bookmarks, setBookmarks] = useState<Story[]>([]);
  const [people, setPeople] = useState<UserSummary[]>([]);
  const [filter, setFilter] = useState<StoryFilter>("all");
  const [peopleFilter, setPeopleFilter] = useState<PeopleFilter>("none");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<TranslationKey | null>(null);
  const [busy, setBusy] = useState(false);

  const loadProfile = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [currentProfile, ownStories, savedStories] = await Promise.all([
        getProfile(),
        getMyStories(),
        getMyBookmarks(),
      ]);
      setProfile(currentProfile);
      setProfileName(currentProfile.display_name ?? "");
      setStories(ownStories);
      setBookmarks(savedStories);
    } catch (cause) {
      setError(isUnauthorizedError(cause) ? "signInRequired" : "emptyProfile");
    } finally {
      setLoading(false);
    }
  }, []);

  const saveProfile = async () => {
    setBusy(true);
    try {
      const updatedProfile = await updateProfile(profileName.trim() || null);
      setProfile(updatedProfile);
      setProfileName(updatedProfile.display_name ?? "");
      onToast({ text: t(language, "profileSaved"), tone: "success" });
    } catch (cause) {
      onToast({
        text: t(
          language,
          isUnauthorizedError(cause) ? "signInRequired" : "profileSaveError",
        ),
        tone: "error",
      });
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    void loadProfile();
  }, [loadProfile]);

  const selectPeople = async (target: Exclude<PeopleFilter, "none">) => {
    setPeopleFilter(target);
    setPeople([]);
    try {
      setPeople(target === "followers" ? await getFollowers() : await getFollowing());
    } catch {
      onToast({ text: t(language, "actionError"), tone: "error" });
      setPeopleFilter("none");
    }
  };

  const downloadExport = async () => {
    setBusy(true);
    try {
      const exported = await exportUserData();
      const file = new Blob([JSON.stringify(exported, null, 2)], {
        type: "application/json",
      });
      const url = URL.createObjectURL(file);
      const link = document.createElement("a");
      link.href = url;
      link.download = "voqea-my-data.json";
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
    } catch (cause) {
      onToast({
        text: t(language, isUnauthorizedError(cause) ? "signInRequired" : "exportError"),
        tone: "error",
      });
    } finally {
      setBusy(false);
    }
  };

  const removeData = async () => {
    if (!window.confirm(t(language, "confirmDeleteData"))) return;
    setBusy(true);
    try {
      await deleteUserData();
      onToast({ text: t(language, "deletedData"), tone: "success" });
      onDeleted();
    } catch (cause) {
      onToast({
        text: t(language, isUnauthorizedError(cause) ? "signInRequired" : "deleteDataError"),
        tone: "error",
      });
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <p aria-live="polite" className="py-12 text-center text-slate-500">
        {t(language, "loading")}
      </p>
    );
  }
  if (error || !profile) {
    return (
      <section className="rounded-2xl bg-white p-5 text-center dark:bg-slate-900">
        <p role="alert">{t(language, error ?? "emptyProfile")}</p>
        <button
          className="mt-4 min-h-11 rounded-xl bg-sky-700 px-5 font-semibold text-white"
          onClick={() => void loadProfile()}
          type="button"
        >
          {t(language, "retry")}
        </button>
      </section>
    );
  }

  const filteredStories =
    filter === "bookmarks"
      ? bookmarks
      : stories.filter((story) => filter === "all" || story.status === filter);

  return (
    <section className="space-y-4">
      <div className="rounded-2xl bg-white p-5 shadow-sm dark:bg-slate-900">
        <h2 className="text-xl font-bold">
          {profile.display_name ||
            (profile.username ? `@${profile.username}` : t(language, "profileTitle"))}
        </h2>
        <form
          className="mt-4 flex flex-col gap-2 sm:flex-row"
          onSubmit={(event) => {
            event.preventDefault();
            void saveProfile();
          }}
        >
          <label className="flex-1 space-y-2">
            <span className="font-semibold">{t(language, "profileNameLabel")}</span>
            <input
              autoComplete="nickname"
              className="min-h-12 w-full rounded-xl border border-slate-300 bg-transparent px-3 dark:border-slate-700"
              maxLength={120}
              onChange={(event) => setProfileName(event.target.value)}
              value={profileName}
            />
          </label>
          <button
            className="min-h-12 self-end rounded-xl bg-sky-700 px-5 font-semibold text-white disabled:opacity-60"
            disabled={busy}
            type="submit"
          >
            {t(language, "saveProfile")}
          </button>
        </form>
        <h3 className="mb-3 mt-5 font-semibold">{t(language, "profileOverview")}</h3>
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          {[
            [t(language, "stories"), profile.story_count],
            [t(language, "approvedStories"), profile.approved_count],
            [t(language, "pendingStories"), profile.pending_count],
            [t(language, "rejectedStories"), profile.rejected_count],
            [t(language, "reactions"), profile.reactions_received],
          ].map(([label, count]) => (
            <div className="rounded-xl bg-slate-100 p-3 dark:bg-slate-800" key={label}>
              <dt className="text-xs text-slate-500">{label}</dt>
              <dd className="mt-1 text-lg font-bold">{count}</dd>
            </div>
          ))}
          <div className="flex flex-col justify-center gap-1">
            <button
              className="min-h-11 text-left text-sm underline"
              onClick={() => void selectPeople("followers")}
              type="button"
            >
              {t(language, "followers")}: {profile.followers_count}
            </button>
            <button
              className="min-h-11 text-left text-sm underline"
              onClick={() => void selectPeople("following")}
              type="button"
            >
              {t(language, "following")}: {profile.following_count}
            </button>
          </div>
        </dl>
        {peopleFilter !== "none" && (
          <div className="mt-4 border-t border-slate-200 pt-3 dark:border-slate-700">
            <h3 className="font-semibold">
              {peopleFilter === "followers"
                ? t(language, "followers")
                : t(language, "following")}
            </h3>
            {people.length === 0 ? (
              <p className="py-3 text-sm text-slate-500">{t(language, "emptyProfile")}</p>
            ) : (
              <ul>
                {people.map((person) => (
                  <li className="py-2" key={person.id}>
                    {person.username ? `@${person.username}` : t(language, "storyAnonymous")}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>

      <div className="rounded-2xl bg-white p-4 shadow-sm dark:bg-slate-900">
        <div className="flex gap-2 overflow-x-auto pb-2">
          {storyFilters.map(({ value, label }) => (
            <button
              aria-pressed={filter === value}
              className="min-h-11 shrink-0 rounded-full bg-slate-100 px-4 text-sm aria-pressed:bg-sky-700 aria-pressed:text-white dark:bg-slate-800"
              key={value}
              onClick={() => setFilter(value)}
              type="button"
            >
              {t(language, label)}
            </button>
          ))}
        </div>
        {filteredStories.length === 0 ? (
          <div className="py-6 text-center">
            <p className="text-slate-500">
              {filter === "all" ? t(language, "noProfileStories") : t(language, "emptyStories")}
            </p>
            {filter === "all" && (
              <button
                className="mt-4 min-h-11 rounded-xl bg-sky-700 px-5 font-semibold text-white"
                onClick={onCreate}
                type="button"
              >
                {t(language, "createFirst")}
              </button>
            )}
          </div>
        ) : (
          <ul className="divide-y divide-slate-200 dark:divide-slate-700">
            {filteredStories.map((story) => (
              <li key={story.id}>
                <button
                  className="min-h-14 w-full py-3 text-left"
                  onClick={() => onOpenStory(story)}
                  type="button"
                >
                  <span className="block font-semibold">
                    {story.title ?? t(language, "storyAnonymous")}
                  </span>
                  <span className="text-xs text-slate-500">
                    {t(
                      language,
                      story.status === "pending"
                        ? "statusPending"
                        : story.status === "approved"
                          ? "statusApproved"
                          : "statusRejected",
                    )}
                    {story.reject_reason ? ` · ${story.reject_reason}` : ""}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <button
          className="min-h-12 rounded-xl bg-sky-700 px-4 font-semibold text-white disabled:opacity-60"
          disabled={busy}
          onClick={() => void downloadExport()}
          type="button"
        >
          {t(language, "exportData")}
        </button>
        <button
          className="min-h-12 rounded-xl border border-red-600 px-4 font-semibold text-red-700 disabled:opacity-60 dark:text-red-300"
          disabled={busy}
          onClick={() => void removeData()}
          type="button"
        >
          {t(language, "deleteData")}
        </button>
      </div>
    </section>
  );
}
