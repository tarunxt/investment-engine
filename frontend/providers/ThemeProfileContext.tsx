"use client";

import { createContext, useContext } from "react";
import type { ThemePreference } from "@/lib/theme";

export type ThemeProfileSync = {
  preference: ThemePreference;
  writable: boolean | undefined;
  saving: boolean;
  error: string | null;
  selectTheme: (theme: ThemePreference) => Promise<void>;
};

export const ThemeProfileContext = createContext<ThemeProfileSync | null>(null);

export function useThemeProfileSync() {
  const context = useContext(ThemeProfileContext);
  if (!context) throw new Error("Theme preferences require ThemeProvider");
  return context;
}
