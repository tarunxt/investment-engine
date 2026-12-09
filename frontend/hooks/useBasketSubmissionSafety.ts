'use client';
import { useCallback, useEffect, useState } from 'react';
import { basketAttemptKey, priorKiteOrderDay, UNCERTAIN_BASKET_MESSAGE, type BasketAttempt } from '@/lib/basketSubmissionSafety';

export function useBasketSubmissionSafety(owner: number | null) {
  const [version, setVersion] = useState(0);
  const [readyOwner, setReadyOwner] = useState<number | null>(null);
  const [reason, setReason] = useState<string | null>(null);
  const [attempt, setAttempt] = useState<BasketAttempt | null>(null);
  useEffect(() => {
    if (owner === null) return;
    const read = () => {
      try {
        const key = basketAttemptKey(owner), text = localStorage.getItem(key);
        let current: BasketAttempt | null = null;
        if (text) {
          // Retain the lock while removing legacy trading details on hydration.
          try {
            const saved = JSON.parse(text);
            if (saved && typeof saved.startedAt === 'string' && Number.isFinite(Date.parse(saved.startedAt))) {
              current = {
                startedAt: saved.startedAt,
                state: saved.state === 'reconciled' && Number.isFinite(saved.reconciledAt) ? 'reconciled'
                  : saved.state === 'in_flight' ? 'in_flight' : 'uncertain',
                ...(typeof saved.tag === 'string' && /^cx[0-9a-f]{18}$/.test(saved.tag) ? {tag: saved.tag} : {}),
                ...(Number.isFinite(saved.reconciledAt) ? {reconciledAt: saved.reconciledAt} : {}),
              };
              if ('listings' in saved) localStorage.setItem(key, JSON.stringify(current));
            }
          } catch { /* A malformed record still blocks submission. */ }
        }
        setAttempt(current);
        setReason(text && current?.state !== 'reconciled' ? UNCERTAIN_BASKET_MESSAGE : null);
      }
      catch { setAttempt(null); setReason('Order attempt storage is unavailable. Submission is blocked to preserve retry safety.'); }
      setReadyOwner(owner);
    };
    read();
    const changed = (event: StorageEvent) => { if (event.key === null || event.key === basketAttemptKey(owner)) read(); };
    window.addEventListener('storage', changed);
    return () => window.removeEventListener('storage', changed);
  }, [owner, version]);
  const blockedReason = owner === null || readyOwner !== owner ? 'Loading order attempt safety state.' : reason;
  const begin = async (snapshotCapturedAt?: string | null) => {
    if (owner === null || readyOwner !== owner) throw new Error('Order attempt safety state is unavailable.');
    if (!navigator.locks) {
      setReason('Browser order attempt locking is unavailable. Submission is blocked.');
      throw new Error('Browser order attempt locking is unavailable. Submission is blocked.');
    }
    return navigator.locks.request(basketAttemptKey(owner), { ifAvailable: true }, lock => {
      try {
        if (!lock) throw new Error('Another tab is recording an order attempt.');
        const stored = localStorage.getItem(basketAttemptKey(owner));
        if (stored) {
          const previous = JSON.parse(stored);
          if (previous?.state !== 'reconciled' || !Number.isFinite(previous.reconciledAt)
            || !(Date.parse(snapshotCapturedAt ?? '') > previous.reconciledAt)) {
            throw new Error(UNCERTAIN_BASKET_MESSAGE);
          }
        }
        const tag = 'cx' + Array.from(crypto.getRandomValues(new Uint8Array(9)), byte => byte.toString(16).padStart(2, '0')).join('');
        const attempt: BasketAttempt = { startedAt: new Date().toISOString(), state: 'in_flight', tag };
        localStorage.setItem(basketAttemptKey(owner), JSON.stringify(attempt));
        setAttempt(attempt);
        setReason(UNCERTAIN_BASKET_MESSAGE);
        return tag;
      } catch (error) { setReason(error instanceof Error ? error.message : UNCERTAIN_BASKET_MESSAGE); throw error; }
    });
  };
  const complete = useCallback(async (tag: string, filled = false) => {
    if (owner === null || !navigator.locks) return false;
    const key = basketAttemptKey(owner);
    return navigator.locks.request(key, {}, () => {
      const stored = localStorage.getItem(key);
      if (!stored) return false;
      const current: BasketAttempt = JSON.parse(stored);
      if (current.tag !== tag || current.state === 'reconciled') return false;
      const settled: BasketAttempt | null = filled
        ? {startedAt: current.startedAt, tag, state: 'reconciled', reconciledAt: Date.now()} : null;
      if (settled) localStorage.setItem(key, JSON.stringify(settled));
      else localStorage.removeItem(key);
      setAttempt(settled);
      setReason(null);
      setVersion(value => value + 1);
      return true;
    });
  }, [owner]);
  const completeLegacyReview = useCallback(async (startedAt: string, checkedAt: number) => {
    if (owner === null || !navigator.locks || checkedAt > Date.now() || !priorKiteOrderDay(startedAt, checkedAt)) return false;
    const key = basketAttemptKey(owner);
    return navigator.locks.request(key, {}, () => {
      const stored = localStorage.getItem(key);
      if (!stored) return false;
      const current = JSON.parse(stored);
      if (current?.startedAt !== startedAt || Object.hasOwn(current, 'tag') ||
          !['in_flight', 'uncertain'].includes(current.state)) return false;
      const settled: BasketAttempt = { startedAt, state: 'reconciled', reconciledAt: checkedAt };
      localStorage.setItem(key, JSON.stringify(settled));
      setAttempt(settled);
      setReason(null);
      return true;
    });
  }, [owner]);
  const uncertain = (tag: string) => {
    if (owner === null) return;
    try {
      const text = localStorage.getItem(basketAttemptKey(owner));
      if (text) {
        const current = JSON.parse(text);
        if (current.tag !== tag || current.state === 'reconciled') return;
        const next: BasketAttempt = { startedAt: current.startedAt, state: 'uncertain', tag };
        localStorage.setItem(basketAttemptKey(owner), JSON.stringify(next));
        setAttempt(next);
        setReason(UNCERTAIN_BASKET_MESSAGE);
      }
    } catch { setReason(UNCERTAIN_BASKET_MESSAGE); }
  };
  return { blockedReason, attempt: owner !== null && readyOwner === owner ? attempt : null, begin, complete, completeLegacyReview, uncertain };
}
