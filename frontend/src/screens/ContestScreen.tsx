import { useEffect, useState } from "react";

import {
  getActiveContest,
  getContestLeaderboard,
  isUnauthorizedError,
  type Contest,
  type LeaderboardEntry,
} from "../api";
import type { Language, TranslationKey } from "../i18n";
import { t } from "../i18n";

function formatTashkentDate(value: string): string {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "Asia/Tashkent",
  }).format(new Date(value));
}

export function ContestScreen({
  language,
  onCreate,
}: {
  language: Language;
  onCreate: () => void;
}) {
  const [contest, setContest] = useState<Contest | null>(null);
  const [entries, setEntries] = useState<LeaderboardEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<TranslationKey | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    void getActiveContest()
      .then(async (currentContest) => {
        if (!active) return;
        setContest(currentContest);
        if (!currentContest) {
          setEntries([]);
          return;
        }
        const leaderboard = await getContestLeaderboard(currentContest.id);
        if (active) setEntries(leaderboard);
      })
      .catch((cause: unknown) => {
        if (active) {
          setError(isUnauthorizedError(cause) ? "signInRequired" : "contestUnavailable");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [reloadToken]);

  if (loading) {
    return (
      <p aria-live="polite" className="py-12 text-center text-slate-500">
        {t(language, "loading")}
      </p>
    );
  }
  if (error) {
    return (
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
    );
  }
  if (!contest) {
    return (
      <section className="rounded-2xl bg-white p-6 text-center dark:bg-slate-900">
        <p>
          {t(language, "emptyContests")}
        </p>
        <button
          className="mt-4 block min-h-11 w-full rounded-xl bg-sky-700 px-5 font-semibold text-white"
          onClick={onCreate}
          type="button"
        >
          {t(language, "createFirst")}
        </button>
      </section>
    );
  }

  return (
    <section className="space-y-4">
      <div className="rounded-2xl bg-white p-5 shadow-sm dark:bg-slate-900">
        <h2 className="text-xl font-bold">{contest.title}</h2>
        {contest.ends_at && (
          <p className="mt-2 text-sm text-slate-500">
            {t(language, "contestEnds")}: {formatTashkentDate(contest.ends_at)}
          </p>
        )}
      </div>
      <div className="rounded-2xl bg-white p-5 shadow-sm dark:bg-slate-900">
        <h3 className="text-lg font-semibold">{t(language, "contestLeaderboard")}</h3>
        {entries.length === 0 ? (
          <p className="py-6 text-center text-slate-500">
            {t(language, "noLeaderboard")}
          </p>
        ) : (
          <ol className="mt-3 divide-y divide-slate-200 dark:divide-slate-700">
            {entries.map((entry, index) => (
              <li
                className="flex min-h-14 items-center justify-between gap-4 py-2"
                key={entry.story_id}
              >
                <span className="min-w-0">
                  <span className="mr-3 font-semibold">{index + 1}.</span>
                  {entry.title ?? t(language, "storyAnonymous")}
                </span>
                <span className="shrink-0 text-sm text-slate-500">{entry.score}</span>
              </li>
            ))}
          </ol>
        )}
      </div>
    </section>
  );
}
