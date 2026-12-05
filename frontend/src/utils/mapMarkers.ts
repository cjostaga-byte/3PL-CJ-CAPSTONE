import L from 'leaflet';

export type EmployeeMapCategory = 'admin' | 'hr' | 'sorter' | 'rider';

export const MANILA_DEFAULT: [number, number] = [14.5995, 120.9842];

export const isWithinPhilippines = (lat: number, lon: number): boolean => {
  return (
    Number.isFinite(lat) &&
    Number.isFinite(lon) &&
    lat !== 0 &&
    lon !== 0 &&
    lat >= 4.0 &&
    lat <= 22.0 &&
    lon >= 116.0 &&
    lon <= 127.5
  );
};

export const PHILIPPINES_CITY_COORDS: Record<string, [number, number]> = {
  manila: [14.5995, 120.9842],
  'quezon city': [14.676, 121.0437],
  makati: [14.5547, 121.0244],
  pasig: [14.5764, 121.0851],
  taguig: [14.5176, 121.0509],
  lucena: [13.9372, 121.6172],
  candelaria: [13.9277, 121.4233],
  sariaya: [13.9642, 121.5261],
  tiaong: [13.9565, 121.3257],
  pagbilao: [13.9722, 121.6861],
  tayabas: [14.0273, 121.5919],
  quezon: [13.9372, 121.6172],
  cebu: [10.3157, 123.8854],
  davao: [7.1907, 125.4553],
  laguna: [14.1407, 121.4692],
  batangas: [13.7565, 121.0583],
  pampanga: [15.0794, 120.62],
  cavite: [14.2456, 120.8786],
  bulacan: [14.7942, 120.8799],
  rizal: [14.6037, 121.3084],
  iloilo: [10.7202, 122.5621],
  bacolod: [10.6765, 122.9509],
  cagayan: [17.6132, 121.7269],
  palawan: [9.8349, 118.7384],
  albay: [13.1775, 123.528],
  leyte: [11.2449, 124.9912],
};

export const getHubCoordinates = (hub: any): [number, number] => {
  const lat = Number(hub?.latitude);
  const lng = Number(hub?.longitude);
  if (isWithinPhilippines(lat, lng)) {
    return [lat, lng];
  }

  const cityText = `${hub?.city || ''} ${hub?.location || ''} ${hub?.name || ''}`.toLowerCase();
  for (const [key, coords] of Object.entries(PHILIPPINES_CITY_COORDS)) {
    if (cityText.includes(key)) {
      return coords;
    }
  }

  return MANILA_DEFAULT;
};

export const getLiveLocationCoordinates = (loc: any): [number, number] | null => {
  const rawLat = loc?.latitude ?? loc?.clock_in_latitude;
  const rawLng = loc?.longitude ?? loc?.clock_in_longitude;
  if (rawLat === null || rawLat === undefined || rawLng === null || rawLng === undefined) {
    return null;
  }
  const lat = Number(rawLat);
  const lng = Number(rawLng);
  if (!isWithinPhilippines(lat, lng)) {
    return null;
  }
  return [lat, lng];
};

export const isLiveLocationOnline = (loc: any, maxAgeMinutes: number = 5): boolean => {
  if (!loc) return false;
  if (loc.is_online === false) return false;

  const status = (loc.status || '').toString().trim().toLowerCase();
  if (status === 'resign' || status === 'resigned' || status === 'blacklist' || status === 'awol') {
    return false;
  }

  if (!loc.timestamp) return false;
  const ts = new Date(loc.timestamp).getTime();
  if (!Number.isFinite(ts)) return false;

  const ageMs = Date.now() - ts;
  if (ageMs > maxAgeMinutes * 60 * 1000) return false;

  return getLiveLocationCoordinates(loc) !== null;
};

export const getEmployeeRoleCategory = (loc: any): EmployeeMapCategory => {
  const role = (loc?.role || '').toString().trim().toLowerCase();
  const pos = (loc?.position || '').toString().trim().toLowerCase();

  if (loc?.is_superuser || role === 'admin' || pos.includes('admin')) {
    return 'admin';
  }
  if (role === 'hr' || /\bhr\b/.test(pos) || pos.includes('human resource')) {
    return 'hr';
  }
  if (
    role === 'sorter' ||
    pos.includes('sorter') ||
    pos.includes('warehouse') ||
    pos.includes('checker') ||
    pos.includes('scanner') ||
    pos.includes('encoder') ||
    pos.includes('loader') ||
    pos.includes('dispatcher')
  ) {
    return 'sorter';
  }
  return 'rider';
};

const createCircleMarkerIcon = (
  bgHex: string,
  ringRgba: string,
  size: number = 14,
  borderPx: number = 2.5,
  extraShadow: string = '0 2px 8px rgba(0,0,0,0.35)'
) =>
  L.divIcon({
    className: '',
    html: `<div style="width:${size}px;height:${size}px;background:${bgHex};border-radius:999px;border:${borderPx}px solid white;box-shadow:0 0 0 3px ${ringRgba},${extraShadow};"></div>`,
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
  });

// Hubs: Green, Riders: Blue, Sorters: Orange, Admin: Red, HR: Black
export const HUB_MARKER_ICON = createCircleMarkerIcon('#10b981', 'rgba(16,185,129,.25)', 18, 3, '0 0 14px rgba(16,185,129,.85)');
export const RIDER_MARKER_ICON = createCircleMarkerIcon('#3b82f6', 'rgba(59,130,246,.35)');
export const SORTER_MARKER_ICON = createCircleMarkerIcon('#f97316', 'rgba(249,115,22,.35)');
export const ADMIN_MARKER_ICON = createCircleMarkerIcon('#ef4444', 'rgba(239,68,68,.35)');
export const HR_MARKER_ICON = createCircleMarkerIcon('#0f172a', 'rgba(15,23,42,.35)', 14, 2.5, '0 2px 8px rgba(0,0,0,0.45)');

export const getRoleMarkerVisuals = (cat: EmployeeMapCategory) => {
  switch (cat) {
    case 'admin':
      return { icon: ADMIN_MARKER_ICON, dotClass: 'bg-red-500', label: 'Admin' };
    case 'hr':
      return { icon: HR_MARKER_ICON, dotClass: 'bg-slate-900', label: 'HR' };
    case 'sorter':
      return { icon: SORTER_MARKER_ICON, dotClass: 'bg-orange-500', label: 'Sorter' };
    case 'rider':
    default:
      return { icon: RIDER_MARKER_ICON, dotClass: 'bg-blue-500', label: 'Rider' };
  }
};
