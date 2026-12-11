"use client";
import {
  createContext,
  useCallback,
  useContext,
  useState,
  useSyncExternalStore,
  useEffect,
  useRef,
} from "react";

import { apiService } from "@/services/api";
import { URLs } from "@/lib/urls";
import { DEFAULT_MAXIMUM_STOCKS, parseMaximumStocks } from "@/lib/portfolioParameters";
const DashboardOwner = createContext<number | null>(null);
const changed = "credx-dashboard-preference";
const memory = new Map<string, string>();

const WritePreference = createContext<(field: string, value: unknown) => void>(
  () => {},
);
export function DashboardPreferences({
  owner,
  children,
}: {
  owner: number;
  children: React.ReactNode;
}) {
  const touched = useRef(new Set<string>());
  const queue = useRef(new Map<string, unknown>());
  const running = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const active = useRef(true);
  const flush = useCallback(async function flushQueue() {
    if (running.current || !active.current) return;
    running.current = true;
    try {
      while (queue.current.size && active.current) {
        const [field, value] = queue.current.entries().next().value!;
        queue.current.delete(field);
        try {
          await apiService.put(URLs.dashboard.preferences(), { field, value });
        } catch {
          if (!queue.current.has(field)) queue.current.set(field, value);
          if (active.current) timer.current = setTimeout(flushQueue, 15000);
          break;
        }
      }
    } finally {
      running.current = false;
    }
  }, []);
  const save = useCallback(
    (field: string, value: unknown) => {
      touched.current.add(field);
      queue.current.set(field, value);
      clearTimeout(timer.current);
      timer.current = setTimeout(
        () => void flush(),
        field === "archiveSearch" ? 400 : 0,
      );
    },
    [flush],
  );
  useEffect(() => {
    active.current = true;
    let cancelled = false;
    apiService
      .get<Record<string, unknown>>(URLs.dashboard.preferences(), {
        cache: "no-store",
      })
      .then((values) => {
        if (cancelled) return;
        for (const [field, value] of Object.entries(values)) {
          if (touched.current.has(field)) continue;
          const key = `credx:dashboard:preferences:v1:${owner}:${field}`;
          const raw = JSON.stringify(value);
          memory.set(key, raw);
          try {
            localStorage.setItem(key, raw);
          } catch {
            /* in-memory fallback */
          }
        }
        window.dispatchEvent(new Event(changed));
      })
      .catch(() => {
        /* Local choices remain usable offline. */
      });
    return () => {
      cancelled = true;
      active.current = false;
      clearTimeout(timer.current);
    };
  }, [owner]);
  return (
    <DashboardOwner.Provider value={owner}>
      <WritePreference.Provider value={save}>
        {children}
      </WritePreference.Provider>
    </DashboardOwner.Provider>
  );
}

/** Only presentation settings are stored, scoped to the signed-in account. */
export function useDashboardPreference<T extends string | number | boolean>(
  field: string,
  initial: T,
  choices?: readonly T[],
): [T, (next: T) => void] {
  const owner = useContext(DashboardOwner);
  const persist = useContext(WritePreference);
  const key = `credx:dashboard:preferences:v1:${owner}:${field}`;
  const [fallback, setFallback] = useState(initial);
  const read = useCallback(() => {
    if (owner === null) return fallback;
    try {
      const raw = localStorage.getItem(key) ?? memory.get(key);
      if (!raw) return initial;
      const value = JSON.parse(raw);
      return typeof value === typeof initial &&
        (!choices || choices.includes(value))
        ? (value as T)
        : initial;
    } catch {
      return fallback;
    }
  }, [key, initial, choices, owner, fallback]);
  const subscribe = useCallback((notify: () => void) => {
    window.addEventListener(changed, notify);
    window.addEventListener("storage", notify);
    return () => {
      window.removeEventListener(changed, notify);
      window.removeEventListener("storage", notify);
    };
  }, []);
  const value = useSyncExternalStore(subscribe, read, () => initial);
  const latest = useRef(read);
  useEffect(() => {
    latest.current = read;
  }, [read]);
  const save = useCallback(
    (next: T) => {
      if (latest.current() === next) return;
      setFallback(next);
      if (owner === null) return;
      const raw = JSON.stringify(next);
      memory.set(key, raw);
      try {
        localStorage.setItem(key, raw);
      } catch {
        /* Private browsing can disable storage. */
      }
      persist(field, next);
      window.dispatchEvent(new Event(changed));
    },
    [key, owner, persist, field],
  );
  return [value, save];
}

export function useMaximumStocksPreference(market: "india" | "us") {
  const [saved, setMaximumStocks] = useDashboardPreference<number>(`${market}MaximumStocks`, DEFAULT_MAXIMUM_STOCKS);
  const maximumStocks = parseMaximumStocks(String(saved)) ?? DEFAULT_MAXIMUM_STOCKS;
  return [maximumStocks, setMaximumStocks] as const;
}
