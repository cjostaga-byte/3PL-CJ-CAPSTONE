import { useEffect, useRef } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useAuth } from '@/hooks/useAuth';
import { useUpdateLiveLocation } from '@/hooks/useQueries';
import { QUERY_KEYS } from '@/constants/api';
import { isWithinPhilippines } from '@/utils/mapMarkers';

export const LiveLocationTracker = () => {
  const { isAuthenticated, employee } = useAuth();
  const queryClient = useQueryClient();
  const updateLocationMutation = useUpdateLiveLocation();
  const lastSentRef = useRef<{ lat: number; lng: number; time: number } | null>(null);

  useEffect(() => {
    if (!isAuthenticated || !navigator.geolocation) return;

    let watchId: number | null = null;
    let intervalId: ReturnType<typeof setInterval> | null = null;
    let permStatus: PermissionStatus | null = null;
    let gestureAttached = false;
    let disposed = false;

    const sendLocation = (latitude: number, longitude: number) => {
      // Do not send if offline, tab is hidden in background, or outside valid Philippines bounds
      if (typeof navigator !== 'undefined' && !navigator.onLine) return;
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
          onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: QUERY_KEYS.LIVE_LOCATIONS });
          },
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
            { enableHighAccuracy: false, maximumAge: 10000, timeout: 10000 }
          );
        },
        { enableHighAccuracy: true, maximumAge: 0, timeout: 12000 }
      );
    };

    const startTracking = () => {
      if (disposed || watchId !== null) return;
      fetchAccuratePosition();

      watchId = navigator.geolocation.watchPosition(
        (pos) => {
          sendLocation(pos.coords.latitude, pos.coords.longitude);
        },
        () => {},
        { enableHighAccuracy: true, maximumAge: 15000, timeout: 15000 }
      );

      intervalId = setInterval(() => {
        if (typeof document !== 'undefined' && document.hidden) return;
        fetchAccuratePosition();
      }, 60000);
    };

    const onFirstGesture = () => {
      gestureAttached = false;
      window.removeEventListener('pointerdown', onFirstGesture);
      window.removeEventListener('keydown', onFirstGesture);
      startTracking();
    };

    const attachGestureTrigger = () => {
      if (gestureAttached || disposed) return;
      gestureAttached = true;
      window.addEventListener('pointerdown', onFirstGesture, { once: true, passive: true });
      window.addEventListener('keydown', onFirstGesture, { once: true, passive: true });
    };

    if (navigator.permissions?.query) {
      navigator.permissions
        .query({ name: 'geolocation' })
        .then((status) => {
          if (disposed) return;
          permStatus = status;
          if (status.state === 'granted') {
            startTracking();
          } else if (status.state === 'prompt') {
            attachGestureTrigger();
          }
          status.onchange = () => {
            if (!disposed && status.state === 'granted') {
              startTracking();
            }
          };
        })
        .catch(() => {
          attachGestureTrigger();
        });
    } else {
      attachGestureTrigger();
    }

    return () => {
      disposed = true;
      if (gestureAttached) {
        window.removeEventListener('pointerdown', onFirstGesture);
        window.removeEventListener('keydown', onFirstGesture);
      }
      if (watchId !== null) navigator.geolocation.clearWatch(watchId);
      if (intervalId !== null) clearInterval(intervalId);
      if (permStatus) permStatus.onchange = null;
    };
  }, [isAuthenticated, employee?.id]);

  return null;
};

export default LiveLocationTracker;
