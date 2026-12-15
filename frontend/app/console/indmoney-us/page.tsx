'use client';

import { BrokerPortfolioTabs } from '@/app/console/_components/BrokerPortfolioTabs';
import { AuthContext } from '@/hooks/useAuth';
import { useCallback, useContext, useEffect, useRef, useState } from 'react';

import { IndMoneyUsSnapshotWorkspace } from './_components/IndMoneyUsSnapshotWorkspace';
import { apiService, APIError } from '@/services/api';
import type {
  IndMoneyUsPortfolioOverviewResponse,
  IndMoneyUsPortfolioSnapshotCreateRequest,
  IndMoneyUsPortfolioSnapshotDetail,
} from '@/types/api';

function normalizeError(error: unknown) {
  if (error instanceof APIError) return error.message;
  if (error instanceof Error) return error.message;
  return 'Something went wrong';
}

export default function IndMoneyUsPage() {
  const owner = useContext(AuthContext)?.user?.id;
  return <UsPortfolioPage key={owner ?? 'session'}/>;
}
function UsPortfolioPage() {
  const selectedRef = useRef<number | null>(null);
  const detailRequest = useRef(0);
  const [overview, setOverview] = useState<IndMoneyUsPortfolioOverviewResponse | null>(null);
  const [selectedSnapshot, setSelectedSnapshot] = useState<IndMoneyUsPortfolioSnapshotDetail | null>(null);
  const [selectedSnapshotId, setSelectedSnapshotId] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [selecting, setSelecting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  const applyOverview = useCallback(
    (
      nextOverview: IndMoneyUsPortfolioOverviewResponse,
      preferredSnapshot?: IndMoneyUsPortfolioSnapshotDetail | null,
    ) => {
      setOverview(nextOverview);

      const selectedSnapshotId = selectedRef.current;
      const availableIds = new Set(nextOverview.history.map((snapshot) => snapshot.id));
      if (preferredSnapshot) {
        setSelectedSnapshot(preferredSnapshot);
        selectedRef.current = preferredSnapshot.id;
        setSelectedSnapshotId(preferredSnapshot.id);
        return;
      }

      if (!selectedSnapshotId || !availableIds.has(selectedSnapshotId)) {
        setSelectedSnapshot(nextOverview.latest);
        selectedRef.current = nextOverview.latest?.id ?? null;
        setSelectedSnapshotId(selectedRef.current);
        return;
      }

      if (nextOverview.latest?.id === selectedSnapshotId) {
        setSelectedSnapshot(nextOverview.latest);
      }
    },
    [],
  );

  useEffect(() => {
    let cancelled = false;

    const loadOverview = async () => {
      try {
        const nextOverview = await apiService.indmoneyUsPortfolioOverview();
        if (cancelled) return;
        setLoadError(null);
        applyOverview(nextOverview);
      } catch (error) {
        if (cancelled) return;
        setLoadError(normalizeError(error));
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    };

    void loadOverview();

    return () => {
      cancelled = true;
    };
  }, [applyOverview]);

  useEffect(() => {
    const baseline = overview?.latest;
    if (!baseline || baseline.id !== selectedSnapshotId || saving || selecting) return;
    let active = true, busy = false;
    const tick = async () => {
      if (busy || document.hidden || window.location.hash !== "#portfolio-holdings") return;
      busy = true;
      try {
        const next = await apiService.indmoneyUsPortfolioOverview();
        if (active && next.latest && selectedRef.current === baseline.id &&
          (next.latest.id !== baseline.id || next.latest.captured_at !== baseline.captured_at)) applyOverview(next, next.latest);
      } catch { /* Keep the last verified quantities visible. */ }
      finally { busy = false; }
    };
    const timer = setInterval(() => void tick(), 60_000);
    return () => { active = false; clearInterval(timer); };
  }, [overview, selectedSnapshotId, applyOverview, saving, selecting]);

  const handleSelectSnapshot = useCallback(
    async (snapshotId: number) => {
      if (snapshotId === selectedSnapshotId && selectedSnapshot) {
        return;
      }

      const request = ++detailRequest.current;
      setSelecting(true);
      setLoadError(null);


      try {
        if (overview?.latest?.id === snapshotId && overview.latest) {
          selectedRef.current = snapshotId;
          setSelectedSnapshotId(snapshotId);
          setSelectedSnapshot(overview.latest);
          return;
        }

        const snapshot = await apiService.indmoneyUsPortfolioSnapshot(snapshotId);
        if (request !== detailRequest.current) return;
        selectedRef.current = snapshotId;
        setSelectedSnapshotId(snapshotId);
        setSelectedSnapshot(snapshot);
      } catch (error) {
        if (request === detailRequest.current) setLoadError(normalizeError(error));
      } finally {
        if (request === detailRequest.current) setSelecting(false);
      }
    },
    [overview, selectedSnapshot, selectedSnapshotId],
  );

  const handleCreateSnapshot = async (payload: IndMoneyUsPortfolioSnapshotCreateRequest) => {
    setSaving(true);
    setSaveError(null);

    try {
      const snapshot = await apiService.indmoneyUsCreatePortfolioSnapshot(payload);
      const nextOverview = await apiService.indmoneyUsPortfolioOverview();
      applyOverview(nextOverview, snapshot);
      setLoadError(null);
    } catch (error) {
      const message = normalizeError(error);
      setSaveError(message);
      throw new Error(message);
    } finally {
      setSaving(false);
    }
  };

  const handleRefreshDisplayedData = async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const nextOverview = await apiService.indmoneyUsPortfolioOverview();
      const retainedSnapshot = selectedSnapshotId && nextOverview.history.some((item) => item.id === selectedSnapshotId)
        ? nextOverview.latest?.id === selectedSnapshotId
          ? nextOverview.latest
          : await apiService.indmoneyUsPortfolioSnapshot(selectedSnapshotId)
        : null;
      applyOverview(nextOverview, retainedSnapshot);
    } catch (error) {
      setLoadError(normalizeError(error));
    } finally {
      setLoading(false);
    }
  };

  return (
    <BrokerPortfolioTabs market="indmoneyUs" strategySync={{
      latest: overview?.latest ?? null,
      running: loading || saving,
      error: loadError ?? saveError,
      action: { label: "Sync IndMoney Portfolio", href: "#broker-portfolio" },
    }}>
      <IndMoneyUsSnapshotWorkspace
        overview={overview}
        selectedSnapshot={selectedSnapshot}
        selectedSnapshotId={selectedSnapshotId}
        loading={loading}
        selecting={selecting}
        saving={saving}
        loadError={loadError}
        saveError={saveError}
        onRefresh={handleRefreshDisplayedData}
        onCreateSnapshot={handleCreateSnapshot}
        onSelectSnapshot={handleSelectSnapshot}
      />
    </BrokerPortfolioTabs>
  );
}
