/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Full API base, e.g. `https://xxx.onrender.com/api`, or `/api` to use Vercel rewrites. */
  readonly VITE_API_URL?: string;
  readonly VITE_OPENWEATHER_API_KEY?: string;
  readonly VITE_OPENWEATHER_API_KEY_FALLBACK?: string;
  readonly VITE_OPENWEATHER_BASE_URL?: string;
  readonly VITE_OSRM_BASE_URL?: string;
  readonly VITE_OSM_TILE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
