import type { Language, TranslationKey } from "../i18n";
import { t } from "../i18n";

export type Tab = "home" | "explore" | "create" | "contests" | "profile";

const tabs: { id: Tab; label: TranslationKey; icon: "home" | "search" | "plus" | "trophy" | "profile" }[] = [
  { id: "home", label: "tabHome", icon: "home" },
  { id: "explore", label: "tabExplore", icon: "search" },
  { id: "create", label: "tabCreate", icon: "plus" },
  { id: "contests", label: "tabContests", icon: "trophy" },
  { id: "profile", label: "tabProfile", icon: "profile" },
];

function NavIcon({ icon }: { icon: (typeof tabs)[number]["icon"] }) {
  if (icon === "plus") {
    return <span className="create-nav-icon" aria-hidden="true">+</span>;
  }
  return (
    <svg aria-hidden="true" className="nav-icon" viewBox="0 0 24 24" fill="none">
      {icon === "home" && <path d="M3.5 10.5 12 3l8.5 7.5v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2v-8Z" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round"/>}
      {icon === "search" && <><circle cx="10.5" cy="10.5" r="6" stroke="currentColor" strokeWidth="1.8"/><path d="m15 15 5 5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"/></>}
      {icon === "trophy" && <><path d="M8 4h8v4a4 4 0 0 1-8 0V4Z" stroke="currentColor" strokeWidth="1.8"/><path d="M8 6H4v1.5A3.5 3.5 0 0 0 7.5 11M16 6h4v1.5a3.5 3.5 0 0 1-3.5 3.5M12 12v5M8.5 20h7M10 17h4" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"/></>}
      {icon === "profile" && <><circle cx="12" cy="8" r="3.5" stroke="currentColor" strokeWidth="1.8"/><path d="M5 20c.7-4 3-6 7-6s6.3 2 7 6" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"/></>}
    </svg>
  );
}

interface BottomNavigationProps {
  activeTab: Tab;
  language: Language;
  onChange: (tab: Tab) => void;
}

export function BottomNavigation({
  activeTab,
  language,
  onChange,
}: BottomNavigationProps) {
  return (
    <nav
      aria-label={t(language, "mainNavigation")}
      className="bottom-navigation fixed inset-x-0 bottom-0 z-20 pb-[env(safe-area-inset-bottom)]"
    >
      <ul className="mx-auto grid max-w-xl grid-cols-5">
        {tabs.map((tab) => (
          <li key={tab.id}>
            <button
              aria-current={activeTab === tab.id ? "page" : undefined}
              aria-label={t(language, tab.label)}
              className="nav-item flex min-h-[68px] w-full flex-col items-center justify-center gap-1 px-1 aria-[current=page]:nav-active"
              onClick={() => onChange(tab.id)}
              type="button"
            >
              <NavIcon icon={tab.icon} />
              <span>{t(language, tab.label)}</span>
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}
