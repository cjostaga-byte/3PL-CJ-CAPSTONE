import { useEffect, useState } from 'react';
import { WifiOff, X } from 'lucide-react';
import { useOfflineStore } from '@/utils/offlineCache';

function formatSavedTime(ts: number | null): string | null {
  if (!ts) return null;
  try {
    return new Intl.DateTimeFormat(undefined, {
      month: 'short',
      day: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
    }).format(new Date(ts));
  } catch {
    return null;
  }
}

export const OfflineBanner = () => {
  const isOnline = useOfflineStore((s) => s.isOnline);
  const isUsingCachedData = useOfflineStore((s) => s.isUsingCachedData);
  const lastSyncedAt = useOfflineStore((s) => s.lastSyncedAt);
  const [dismissed, setDismissed] = useState(false);

  const showOffline = !isOnline || isUsingCachedData;

  useEffect(() => {
    if (!showOffline) {
      setDismissed(false);
    }
  }, [showOffline]);

  if (!showOffline || dismissed) return null;

  const savedLabel = formatSavedTime(lastSyncedAt);

  return (
    <div
      role="status"
      aria-live="polite"
      className="fixed top-3 left-1/2 -translate-x-1/2 z-[100] max-w-[92vw] pointer-events-auto"
    >
      <div className="flex items-center gap-2 rounded-full border border-amber-300 bg-amber-50/95 px-3.5 py-1.5 text-xs font-medium text-amber-900 shadow-lg backdrop-blur dark:border-amber-700/70 dark:bg-amber-950/90 dark:text-amber-100">
        <WifiOff size={14} className="shrink-0 text-amber-600 dark:text-amber-400" />
        <span className="truncate">
          {!isOnline ? 'Offline mode' : 'Server unreachable'} — showing last saved data
          {savedLabel ? ` (${savedLabel})` : ''}
        </span>
        <button
          type="button"
          onClick={() => setDismissed(true)}
          aria-label="Dismiss offline notice"
          className="ml-1 rounded-full p-0.5 text-amber-700 hover:bg-amber-200/70 dark:text-amber-300 dark:hover:bg-amber-800/60"
        >
          <X size={13} />
        </button>
      </div>
    </div>
  );
};
