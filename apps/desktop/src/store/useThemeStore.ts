import { create } from "zustand";

export type Theme = "dark" | "light" | "contrast";
export const THEMES: readonly Theme[] = ["dark", "light", "contrast"];
export const THEME_LABEL: Record<Theme, string> = {
  dark: "Dark",
  light: "Light",
  contrast: "High contrast",
};
const KEY = "sivart.theme";

function read(): Theme {
  try {
    const v = localStorage.getItem(KEY);
    return THEMES.find((t) => t === v) ?? "dark";
  } catch {
    return "dark"; // storage can be blocked; the theme just will not persist
  }
}

export function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
}

interface ThemeState {
  theme: Theme;
  setTheme: (theme: Theme) => void;
  cycle: () => void;
}

export const useThemeStore = create<ThemeState>((set, get) => ({
  theme: read(),
  setTheme: (theme) => {
    applyTheme(theme);
    try {
      localStorage.setItem(KEY, theme);
    } catch {
      // not persisted
    }
    set({ theme });
  },
  cycle: () => {
    const next = THEMES[(THEMES.indexOf(get().theme) + 1) % THEMES.length] ?? "dark";
    get().setTheme(next);
  },
}));

/** Monaco theme names for each app theme. */
export const monacoTheme = (t: Theme): string => (t === "light" ? "vs" : t === "contrast" ? "hc-black" : "vs-dark");
