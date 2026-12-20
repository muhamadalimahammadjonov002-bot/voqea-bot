import WebApp from "@twa-dev/sdk";

import { getLanguage, type Language } from "./i18n";

export function getTelegramLanguage(): Language {
  return getLanguage(WebApp.initDataUnsafe.user?.language_code);
}

export function initializeTelegram(): void {
  WebApp.ready();
  WebApp.expand();
  const root = document.documentElement;
  const {
    bg_color: background,
    text_color: foreground,
    secondary_bg_color: secondaryBackground,
    hint_color: hint,
    link_color: link,
    button_color: button,
    button_text_color: buttonText,
  } = WebApp.themeParams;
  const themeColors: Record<string, string | undefined> = {
    "--tg-bg": background,
    "--tg-fg": foreground,
    "--tg-secondary-bg": secondaryBackground,
    "--tg-hint": hint,
    "--tg-link": link,
    "--tg-button": button,
    "--tg-button-text": buttonText,
  };
  for (const [name, value] of Object.entries(themeColors)) {
    if (value) root.style.setProperty(name, value);
  }
  root.classList.toggle("dark", WebApp.colorScheme === "dark");
  root.style.colorScheme = WebApp.colorScheme;
  document
    .querySelector<HTMLMetaElement>('meta[name="theme-color"]')
    ?.setAttribute("content", background || "#f8fafc");
}
