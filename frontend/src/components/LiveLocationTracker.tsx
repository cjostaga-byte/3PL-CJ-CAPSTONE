import { useEffect, useRef } from 'react';
import { useAuth } from '@/hooks/useAuth';
import { useUpdateLiveLocation } from '@/hooks/useQueries';
import { isWithinPhilippines } from '@/utils/mapMarkers';

export const LiveLocationTracker = () => {
  const { isAuthenticated, employee } = useAuth();
  const updateLocationMutation = useUpdateLiveLocation();
  const lastSentRef = useRef<{ lat: number; lng: number; time: number } | null>(null);

  useEffect(() => {
    if (!isAuthenticated || !navigator.geolocation) return;

    const sendLocation = (latitude: number, longitude: number) => {
      // Do not send if tab is hidden in background or outside valid Philippines bounds
      if (typeof document !== 'undefined' && document.hidden) return;
      if (!isWithinPhilippines(latitude, longitude)) return;

      const now = Date.now();
      // Throttle sends to at most once every 45 seconds unless moved > 50 meters (~0.0005 deg)
      if (lastSentRef.current) {
        const timeDiff = now - lastSentRef.current.time;
        const latDiff = Math.abs(latitude - lastSentRef.current.lat);
        const lngDiff = Math.abs(longitude - lastSentRef.current.lng);
        if (timeDiff < 45000 && latDiff < 0.0005 && lngDiff < 0.0005) {
          return;
        }
      }

      lastSentRef.current = { lat: latitude, lng: longitude, time: now };
      updateLocationMutation.mutate(
        {
          latitude,
          longitude,
          employee: typeof employee?.id === 'number' ? employee.id : undefined,
        },
        {
          onError: () => {
            // Silently swallow network / backend cold-start errors
          },
        }
      );
    };

    const fetchAccuratePosition = () => {
      navigator.geolocation.getCurrentPosition(
        (pos) => sendLocation(pos.coords.latitude, pos.coords.longitude),
        () => {
          navigator.geolocation.getCurrentPosition(
            (pos) => sendLocation(pos.coords.latitude, pos.coords.longitude),
            () => {},
            { enableHighAccuracy: false, maximumAge: 30000, timeout: 10000 }
          );
        },
        { enableHighAccuracy: true, maximumAge: 15000, timeout: 12000 }
      );
    };

    // 1. Defer initial GPS send slightly so login / initial route data fetches complete first
    const initTimer = setTimeout(fetchAccuratePosition, 2500);

    // 2. Watch position with high accuracy first
    const watchId = navigator.geolocation.watchPosition(
      (pos) => {
        sendLocation(pos.coords.latitude, pos.coords.longitude);
      },
      () => {},
      { enableHighAccuracy: true, maximumAge: 15000, timeout: 15000 }
    );

    // 3. Periodic fallback interval (every 60 seconds)
    const intervalId = setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) return;
      fetchAccuratePosition();
    }, 60000);

    return () => {
      clearTimeout(initTimer);
      navigator.geolocation.clearWatch(watchId);
      clearInterval(intervalId);
    };
  }, [isAuthenticated, employee]);

  return null;
};

export default LiveLocationTracker;
