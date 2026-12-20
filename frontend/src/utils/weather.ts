import { env } from '@/env';

const WEATHER_CONDITIONS: Record<string, { label: string; icon: string }> = {
  thunderstorm: { label: 'Thunderstorm', icon: '⛈️' },
  drizzle: { label: 'Drizzle', icon: '🌦️' },
  rain: { label: 'Rainy', icon: '🌧️' },
  snow: { label: 'Snowy', icon: '❄️' },
  clear: { label: 'Clear Sky', icon: '☀️' },
  clouds: { label: 'Cloudy', icon: '⛅' },
};

const MIST_CONDITIONS = new Set([
  'mist',
  'smoke',
  'haze',
  'dust',
  'fog',
  'sand',
  'ash',
  'squall',
  'tornado',
]);

function interpretMain(condition: string): { label: string; icon: string } {
  const key = condition.toLowerCase();
  if (WEATHER_CONDITIONS[key]) return WEATHER_CONDITIONS[key];
  if (MIST_CONDITIONS.has(key)) return { label: condition, icon: '🌫️' };
  return { label: condition, icon: '🌡️' };
}

/**
 * Fetches current weather for a given latitude and longitude using OpenWeatherMap API.
 * API keys and endpoint are loaded from `.env` and validated via `env.ts`.
 */
export async function fetchWeather(lat: number, lon: number) {
  const apiKeys = [
    env.VITE_OPENWEATHER_API_KEY,
    env.VITE_OPENWEATHER_API_KEY_FALLBACK,
  ].filter((k) => k.length > 0);

  if (apiKeys.length === 0) return null;

  for (const apiKey of apiKeys) {
    try {
      const url = `${env.VITE_OPENWEATHER_BASE_URL}?lat=${lat}&lon=${lon}&appid=${apiKey}&units=metric`;
      const response = await fetch(url);
      const data = await response.json();

      if (response.ok && data?.main && data?.weather?.[0]) {
        return {
          temp: data.main.temp,
          ...interpretMain(data.weather[0].main),
        };
      }
    } catch {
      // Try next configured fallback key if available
    }
  }
  return null;
}
