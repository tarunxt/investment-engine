"use client";
import { useCallback, useContext, useSyncExternalStore } from "react";
import { AuthContext } from "./useAuth";

const changed = "credx:portfolio-privacy-changed";
function subscribe(listener: () => void) {
  window.addEventListener(changed, listener);
  window.addEventListener("storage", listener);
  return () => {
    window.removeEventListener(changed, listener);
    window.removeEventListener("storage", listener);
  };
}
const temporary = new Map<string, boolean>();
export function usePortfolioValues(): [boolean, (visible: boolean) => void] {
  const owner = useContext(AuthContext)?.user?.id ?? "session";
  const key = "credx:show-portfolio-values:" + owner;
  const read = useCallback(() => {
    try { return localStorage.getItem(key) !== "hidden"; }
    catch { return temporary.get(key) ?? true; }
  }, [key]);
  const visible = useSyncExternalStore(subscribe, read, () => false);
  function setVisible(next: boolean) {
    temporary.set(key, next);
    try { localStorage.setItem(key, next ? "visible" : "hidden"); } catch { /* Storage-disabled sessions retain the in-memory preference. */ }
    window.dispatchEvent(new Event(changed));
  }
  return [visible, setVisible];
}
