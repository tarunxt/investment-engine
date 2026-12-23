"use client";

import { createContext, useContext } from "react";

// undefined means the authenticated profile has not reported its write policy.
export const ThemeProfileWritableContext = createContext<boolean | undefined>(undefined);

export function useThemeProfileWritable() {
  return useContext(ThemeProfileWritableContext);
}
