import type { Language } from "../i18n";
import { t } from "../i18n";

export interface ToastMessage {
  text: string;
  tone: "success" | "error";
}

export function Toast({
  language,
  message,
  onDismiss,
}: {
  language: Language;
  message: ToastMessage | null;
  onDismiss: () => void;
}) {
  if (!message) return null;

  return (
    <div
      className={`social-toast fixed inset-x-4 top-4 z-30 mx-auto flex max-w-xl items-center justify-between gap-4 px-4 py-3 tone-${message.tone}`}
      role={message.tone === "error" ? "alert" : "status"}
    >
      <span>{message.text}</span>
      <button
        aria-label={t(language, "toastDismiss")}
        className="min-h-11 min-w-11 rounded-lg text-lg"
        onClick={onDismiss}
        type="button"
      >
        ×
      </button>
    </div>
  );
}
