import type { AxiosRequestConfig } from 'axios';
import { QueryClient, dehydrate, hydrate, type DehydratedState } from '@tanstack/react-query';
import { create } from 'zustand';

const DB_NAME = 'manpolink-offline-cache';
const DB_VERSION = 1;
const API_STORE = 'api_responses';
const QUERY_STORE = 'query_cache';
const LAST_SYNCED_PREFIX = 'manpolink_last_synced_';

interface CachedApiRecord {
  key: string;
  userScope: string;
  data?: unknown;
  compressed?: ArrayBuffer;
  encoding?: 'gzip';
  savedAt: number;
}

interface QuerySnapshotRecord {
  userScope: string;
  dehydratedState?: DehydratedState;
  compressed?: ArrayBuffer;
  encoding?: 'gzip';
  savedAt: number;
}

export function scheduleIdleTask(fn: () => void, timeoutMs = 2000): () => void {
  if (typeof window !== 'undefined' && typeof (window as Window & { requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number }).requestIdleCallback === 'function') {
    const idleId = (window as Window & { requestIdleCallback: (cb: () => void, opts?: { timeout: number }) => number; cancelIdleCallback?: (id: number) => void }).requestIdleCallback(fn, { timeout: timeoutMs });
    return () => {
      (window as Window & { cancelIdleCallback?: (id: number) => void }).cancelIdleCallback?.(idleId);
    };
  }
  const timerId = setTimeout(fn, 80);
  return () => clearTimeout(timerId);
}

async function gzipCompressJson(value: unknown): Promise<ArrayBuffer | null> {
  if (typeof CompressionStream === 'undefined' || typeof Blob === 'undefined') return null;
  try {
    const jsonStr = JSON.stringify(value);
    const stream = new Blob([jsonStr]).stream().pipeThrough(new CompressionStream('gzip'));
    return await new Response(stream).arrayBuffer();
  } catch {
    return null;
  }
}

async function gzipDecompressJson<T = unknown>(buffer: ArrayBuffer): Promise<T | null> {
  if (typeof DecompressionStream === 'undefined' || typeof Blob === 'undefined') return null;
  try {
    const stream = new Blob([buffer]).stream().pipeThrough(new DecompressionStream('gzip'));
    const text = await new Response(stream).text();
    return JSON.parse(text) as T;
  } catch {
    return null;
  }
}

export function getUserCacheScope(): string {
  if (typeof window === 'undefined') return 'anon';
  try {
    const rawUser = localStorage.getItem('currentUser');
    if (rawUser) {
      const parsed = JSON.parse(rawUser) as { id?: number | string; username?: string };
      if (parsed?.id != null) return `user:${parsed.id}`;
      if (parsed?.username) return `user:${parsed.username}`;
    }
    const rawAuth = localStorage.getItem('auth-store');
    if (rawAuth) {
      const parsed = JSON.parse(rawAuth) as {
        state?: { user?: { id?: number | string; username?: string } | null };
      };
      const u = parsed?.state?.user;
      if (u?.id != null) return `user:${u.id}`;
      if (u?.username) return `user:${u.username}`;
    }
  } catch {
    // ignore storage/parse errors
  }
  return 'anon';
}

function readStoredLastSynced(scope: string): number | null {
  if (typeof window === 'undefined') return null;
  try {
    const raw = localStorage.getItem(`${LAST_SYNCED_PREFIX}${scope}`);
    if (!raw) return null;
    const num = Number(raw);
    return Number.isFinite(num) ? num : null;
  } catch {
    return null;
  }
}

function writeStoredLastSynced(scope: string, timestamp: number): void {
  if (typeof window === 'undefined') return;
  try {
    localStorage.setItem(`${LAST_SYNCED_PREFIX}${scope}`, String(timestamp));
  } catch {
    // ignore storage errors
  }
}

interface OfflineState {
  isOnline: boolean;
  isUsingCachedData: boolean;
  lastSyncedAt: number | null;
  setOnline: (online: boolean) => void;
  markLiveSyncSuccess: (timestamp?: number) => void;
  markUsingCachedData: (timestamp?: number | null) => void;
  refreshLastSyncedFromStorage: () => void;
}

export const useOfflineStore = create<OfflineState>((set) => ({
  isOnline: typeof navigator !== 'undefined' ? navigator.onLine : true,
  isUsingCachedData: typeof navigator !== 'undefined' ? !navigator.onLine : false,
  lastSyncedAt: readStoredLastSynced(getUserCacheScope()),
  setOnline: (online) =>
    set((state) => ({
      isOnline: online,
      isUsingCachedData: online ? state.isUsingCachedData : true,
    })),
  markLiveSyncSuccess: (timestamp = Date.now()) => {
    const scope = getUserCacheScope();
    writeStoredLastSynced(scope, timestamp);
    set({
      isOnline: true,
      isUsingCachedData: false,
      lastSyncedAt: timestamp,
    });
  },
  markUsingCachedData: (timestamp) =>
    set((state) => ({
      isUsingCachedData: true,
      lastSyncedAt: timestamp ?? state.lastSyncedAt ?? readStoredLastSynced(getUserCacheScope()),
    })),
  refreshLastSyncedFromStorage: () =>
    set({
      lastSyncedAt: readStoredLastSynced(getUserCacheScope()),
    }),
}));

let dbPromise: Promise<IDBDatabase | null> | null = null;

function openOfflineDb(): Promise<IDBDatabase | null> {
  if (typeof window === 'undefined' || !('indexedDB' in window)) {
    return Promise.resolve(null);
  }
  if (dbPromise) return dbPromise;

  dbPromise = new Promise((resolve) => {
    try {
      const request = window.indexedDB.open(DB_NAME, DB_VERSION);

      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains(API_STORE)) {
          const apiStore = db.createObjectStore(API_STORE, { keyPath: 'key' });
          apiStore.createIndex('userScope', 'userScope', { unique: false });
        }
        if (!db.objectStoreNames.contains(QUERY_STORE)) {
          db.createObjectStore(QUERY_STORE, { keyPath: 'userScope' });
        }
      };

      request.onsuccess = () => {
        const db = request.result;
        db.onversionchange = () => {
          db.close();
          dbPromise = null;
        };
        resolve(db);
      };

      request.onerror = () => {
        dbPromise = null;
        resolve(null);
      };
    } catch {
      dbPromise = null;
      resolve(null);
    }
  });

  return dbPromise;
}

function stableSerializeParams(params: unknown): string {
  if (!params || typeof params !== 'object') return '';
  const entries = Object.entries(params as Record<string, unknown>)
    .filter(([, val]) => val !== undefined && val !== null && val !== '')
    .sort(([a], [b]) => a.localeCompare(b));
  if (entries.length === 0) return '';
  return JSON.stringify(entries);
}

export function buildApiCacheKey(config: AxiosRequestConfig): string {
  const scope = getUserCacheScope();
  const base = (config.baseURL || '').replace(/\/+$/, '');
  const rawUrl = String(config.url || '');
  const fullPath = rawUrl.startsWith('http://') || rawUrl.startsWith('https://')
    ? rawUrl
    : `${base}/${rawUrl.replace(/^\/+/, '')}`;
  const serializedParams = stableSerializeParams(config.params);
  return `${scope}::GET::${fullPath}${serializedParams ? `?${serializedParams}` : ''}`;
}

export function isCacheableGetConfig(config?: AxiosRequestConfig): boolean {
  if (!config) return false;
  const method = (config.method || 'get').toLowerCase();
  if (method !== 'get') return false;
  if (config.responseType === 'blob' || config.responseType === 'arraybuffer') return false;
  return true;
}

export async function saveCachedApiResponse(
  config: AxiosRequestConfig,
  data: unknown
): Promise<void> {
  if (!isCacheableGetConfig(config) || data === undefined) return;
  const db = await openOfflineDb();
  if (!db) return;

  const userScope = getUserCacheScope();
  const key = buildApiCacheKey(config);
  const savedAt = Date.now();
  const compressed = await gzipCompressJson(data);

  const record: CachedApiRecord = compressed
    ? { key, userScope, compressed, encoding: 'gzip', savedAt }
    : { key, userScope, data, savedAt };

  await new Promise<void>((resolve) => {
    try {
      const tx = db.transaction(API_STORE, 'readwrite');
      const store = tx.objectStore(API_STORE);
      store.put(record);
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
      tx.onabort = () => resolve();
    } catch {
      resolve();
    }
  });
}

export async function getCachedApiResponse(
  config: AxiosRequestConfig
): Promise<{ data: unknown; savedAt: number } | null> {
  if (!isCacheableGetConfig(config)) return null;
  const db = await openOfflineDb();
  if (!db) return null;

  const key = buildApiCacheKey(config);
  const record = await new Promise<CachedApiRecord | undefined>((resolve) => {
    try {
      const tx = db.transaction(API_STORE, 'readonly');
      const store = tx.objectStore(API_STORE);
      const req = store.get(key);
      req.onsuccess = () => resolve(req.result as CachedApiRecord | undefined);
      req.onerror = () => resolve(undefined);
    } catch {
      resolve(undefined);
    }
  });

  if (!record) return null;
  if (record.encoding === 'gzip' && record.compressed) {
    const data = await gzipDecompressJson(record.compressed);
    return data !== null ? { data, savedAt: record.savedAt } : null;
  }
  if (record.data !== undefined) {
    return { data: record.data, savedAt: record.savedAt };
  }
  return null;
}

export async function saveQueryClientSnapshot(queryClient: QueryClient): Promise<void> {
  const db = await openOfflineDb();
  if (!db) return;

  const userScope = getUserCacheScope();
  if (userScope === 'anon') return;

  const dehydratedState = dehydrate(queryClient, {
    shouldDehydrateQuery: (query) =>
      query.state.status === 'success' && query.state.data !== undefined,
  });

  if (!dehydratedState.queries.length) return;

  const savedAt = Date.now();
  const compressed = await gzipCompressJson(dehydratedState);
  const record: QuerySnapshotRecord = compressed
    ? { userScope, compressed, encoding: 'gzip', savedAt }
    : { userScope, dehydratedState, savedAt };

  await new Promise<void>((resolve) => {
    try {
      const tx = db.transaction(QUERY_STORE, 'readwrite');
      const store = tx.objectStore(QUERY_STORE);
      store.put(record);
      tx.oncomplete = () => {
        writeStoredLastSynced(userScope, savedAt);
        useOfflineStore.getState().refreshLastSyncedFromStorage();
        resolve();
      };
      tx.onerror = () => resolve();
      tx.onabort = () => resolve();
    } catch {
      resolve();
    }
  });
}

export async function restoreQueryClientSnapshot(queryClient: QueryClient): Promise<number | null> {
  const userScope = getUserCacheScope();
  if (userScope === 'anon') return null;

  const db = await openOfflineDb();
  if (!db) return readStoredLastSynced(userScope);

  const record = await new Promise<QuerySnapshotRecord | undefined>((resolve) => {
    try {
      const tx = db.transaction(QUERY_STORE, 'readonly');
      const store = tx.objectStore(QUERY_STORE);
      const req = store.get(userScope);
      req.onsuccess = () => resolve(req.result as QuerySnapshotRecord | undefined);
      req.onerror = () => resolve(undefined);
    } catch {
      resolve(undefined);
    }
  });

  if (record) {
    const state =
      record.encoding === 'gzip' && record.compressed
        ? await gzipDecompressJson<DehydratedState>(record.compressed)
        : record.dehydratedState ?? null;

    if (state) {
      try {
        hydrate(queryClient, state);
        writeStoredLastSynced(userScope, record.savedAt);
        useOfflineStore.getState().refreshLastSyncedFromStorage();
        return record.savedAt;
      } catch {
        // ignore corrupt snapshot
      }
    }
  }

  return readStoredLastSynced(userScope);
}

export async function clearUserOfflineCache(scope = getUserCacheScope()): Promise<void> {
  if (typeof window !== 'undefined') {
    try {
      localStorage.removeItem(`${LAST_SYNCED_PREFIX}${scope}`);
    } catch {
      // ignore
    }
  }
  const db = await openOfflineDb();
  if (!db) return;

  await new Promise<void>((resolve) => {
    try {
      const tx = db.transaction([API_STORE, QUERY_STORE], 'readwrite');
      const queryStore = tx.objectStore(QUERY_STORE);
      queryStore.delete(scope);

      const apiStore = tx.objectStore(API_STORE);
      const idx = apiStore.index('userScope');
      const cursorReq = idx.openKeyCursor(IDBKeyRange.only(scope));
      cursorReq.onsuccess = () => {
        const cursor = cursorReq.result;
        if (cursor) {
          apiStore.delete(cursor.primaryKey);
          cursor.continue();
        }
      };

      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
      tx.onabort = () => resolve();
    } catch {
      resolve();
    }
  });
}
