import { describe, expect, it } from "vitest";

import { dictionaries, getLanguage, t, uz } from "./i18n";

describe("translations", () => {
  it("uses the same keys in every supported language", () => {
    const expected = Object.keys(uz).sort();
    expect(Object.keys(dictionaries.ru).sort()).toEqual(expected);
    expect(Object.keys(dictionaries.en).sort()).toEqual(expected);
  });

  it("selects Telegram language with an Uzbek fallback", () => {
    expect(getLanguage("ru-RU")).toBe("ru");
    expect(getLanguage("en_US")).toBe("en");
    expect(getLanguage("fr")).toBe("uz");
    expect(t("uz", "tabHome")).toBe("Bosh sahifa");
  });
});
