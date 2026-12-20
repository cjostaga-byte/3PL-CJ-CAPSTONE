import { z } from 'zod';

const LOCAL_API_URL = 'http://127.0.0.1:8000/api';
const DEPLOYED_API_URL = 'https://threepl-cj-capstone.onrender.com/api';

function getRuntimeDefaultApiUrl(): string {
  if (typeof window !== 'undefined') {
    const host = window.location.hostname;
    if (host === 'localhost' || host === '127.0.0.1') {
      return LOCAL_API_URL;
    }
  }
  return DEPLOYED_API_URL;
}

const nonEmptyString = z.string().trim().min(1);

const envSchema = z.object({
  VITE_API_URL: z
    .string()
    .trim()
    .optional()
    .transform((raw) => {
      const value = raw && raw.length > 0 ? raw : getRuntimeDefaultApiUrl();
      const trimmed = value.replace(/\/$/, '');
      try {
        const u = new URL(trimmed);
        const path = u.pathname.replace(/\/$/, '') || '/';
        return path === '/' ? `${u.origin}/api` : trimmed;
      } catch {
        return trimmed;
      }
    }),
  VITE_OPENWEATHER_API_KEY: z.string().trim().default(''),
  VITE_OPENWEATHER_API_KEY_FALLBACK: z.string().trim().default(''),
  VITE_OPENWEATHER_BASE_URL: nonEmptyString.default(
    'https://api.openweathermap.org/data/2.5/weather'
  ),
  VITE_OSRM_BASE_URL: nonEmptyString.default(
    'https://router.project-osrm.org/route/v1'
  ),
  VITE_OSM_TILE_URL: nonEmptyString.default(
    'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png'
  ),
});

export type AppEnv = z.infer<typeof envSchema>;

const parsed = envSchema.safeParse(import.meta.env);

export const env: AppEnv = parsed.success ? parsed.data : envSchema.parse({});
