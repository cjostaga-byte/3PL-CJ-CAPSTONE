import React, { useEffect, useState, Suspense } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Toaster, toast } from 'react-hot-toast';
import { useAuth } from '@/hooks/useAuth';
import {
  authAPI,
  employeeAPI,
  hubAPI,
  dashboardAPI,
  predictionsAPI,
} from '@/api/apiService';
import { QUERY_KEYS } from '@/constants/api';
import { useAuthStore } from '@/context/authStore';
import {
  restoreQueryClientSnapshot,
  saveQueryClientSnapshot,
  scheduleIdleTask,
  useOfflineStore,
} from '@/utils/offlineCache';

// Components
import { Layout } from '@/components/common';
import { SkeletonDashboard } from '@/components/Skeleton';
import { ThemeProvider } from '@/context/ThemeContext';
import BottomNavigation from '@/components/BottomNavigation';
import { LiveLocationTracker } from '@/components/LiveLocationTracker';
import { OfflineBanner } from '@/components/OfflineBanner';
import { SystemChatbot } from '@/components/SystemChatbot';

// Styles
import '@/styles/globals.css';

// Lazy load Pages to dramatically improve initial page load speed
const LoginScreen = React.lazy(() => import('@/pages/auth/LoginScreen').then(m => ({ default: m.LoginScreen })));
const AdminDashboard = React.lazy(() => import('@/pages/admin/AdminDashboard').then(m => ({ default: m.AdminDashboard })));
const AdminEmployeesPage = React.lazy(() => import('@/pages/admin/AdminEmployeesPage').then(m => ({ default: m.AdminEmployeesPage })));
const AdminHubsPage = React.lazy(() => import('@/pages/admin/AdminHubsPage').then(m => ({ default: m.AdminHubsPage })));
const AccessControlPage = React.lazy(() => import('@/pages/admin/AccessControlPage').then(m => ({ default: m.AccessControlPage })));
const AttendancePage = React.lazy(() => import('@/pages/admin/AttendancePage').then(m => ({ default: m.AttendancePage })));
const AdminEmployeeAttendanceHistoryPage = React.lazy(() => import('@/pages/admin/AdminEmployeeAttendanceHistoryPage').then(m => ({ default: m.AdminEmployeeAttendanceHistoryPage })));
const PayslipPage = React.lazy(() => import('@/pages/admin/PayslipPage').then(m => ({ default: m.PayslipPage })));
const AdminEmployeePayslipHistoryPage = React.lazy(() => import('@/pages/admin/AdminEmployeePayslipHistoryPage').then(m => ({ default: m.AdminEmployeePayslipHistoryPage })));
const ActivityLogsPage = React.lazy(() => import('@/pages/admin/ActivityLogsPage').then(m => ({ default: m.ActivityLogsPage })));
const SecurityAlertsPage = React.lazy(() => import('@/pages/admin/SecurityAlertsPage').then(m => ({ default: m.SecurityAlertsPage })));
const PredictionsPage = React.lazy(() => import('@/pages/admin/PredictionsPage').then(m => ({ default: m.PredictionsPage })));
const DecisionSupportPage = React.lazy(() => import('@/pages/admin/DecisionSupportPage').then(m => ({ default: m.DecisionSupportPage })));
const AdminPaymentAccountsPage = React.lazy(() => import('@/pages/admin/AdminPaymentAccountsPage').then(m => ({ default: m.AdminPaymentAccountsPage })));
const ApplicationRequestsPanel = React.lazy(() => import('@/components/ApplicationRequestsPanel').then(m => ({ default: m.ApplicationRequestsPanel })));

const HrDashboardPage = React.lazy(() => import('@/pages/hr/HrDashboardPage'));
const HrEmployeesPage = React.lazy(() => import('@/pages/hr/HrEmployeesPage'));
const HrEmployeeRequestPage = React.lazy(() => import('@/pages/hr/HrEmployeeRequestPage'));
const HrEditRequestPage = React.lazy(() => import('@/pages/hr/HrEditRequestPage'));
const HrLeaveRequestPage = React.lazy(() => import('@/pages/hr/HrLeaveRequestPage'));
const HrApplicationRequestPage = React.lazy(() => import('@/pages/hr/HrApplicationRequestPage'));
const HrHubsPage = React.lazy(() => import('@/pages/hr/HrHubsPage'));
const HrAccessControlPage = React.lazy(() => import('@/pages/hr/HrAccessControlPage'));
const HrAttendancePage = React.lazy(() => import('@/pages/hr/HrAttendancePage'));
const HrPayslipPage = React.lazy(() => import('@/pages/hr/HrPayslipPage'));
const HrActivityLogsPage = React.lazy(() => import('@/pages/hr/HrActivityLogsPage'));
const HrSecurityAlertsPage = React.lazy(() => import('@/pages/hr/HrSecurityAlertsPage'));

const EmployeeDashboard = React.lazy(() => import('@/pages/employee/EmployeeDashboard').then(m => ({ default: m.EmployeeDashboard })));
const AttendanceHistoryScreen = React.lazy(() => import('@/pages/employee/AttendanceHistoryScreen').then(m => ({ default: m.AttendanceHistoryScreen })));
const EmployeeProfileDetailPage = React.lazy(() => import('@/pages/employee/EmployeeProfileDetailPage').then(m => ({ default: m.EmployeeProfileDetailPage })));
const EditRequestsPanel = React.lazy(() => import('@/components/EditRequestsManagementPanel').then(m => ({ default: m.EditRequestsPanel })));
const LeaveRequestsPanel = React.lazy(() => import('@/components/LeaveRequestsPanel').then(m => ({ default: m.LeaveRequestsPanel })));
const EmployeeLeaveRequestForm = React.lazy(() => import('@/components/EmployeeLeaveRequestForm').then(m => ({ default: m.EmployeeLeaveRequestForm })));
const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (failureCount) =>
        typeof navigator !== 'undefined' && !navigator.onLine ? false : failureCount < 1,
      refetchOnWindowFocus: false,
      staleTime: 5 * 60 * 1000, // 5 minutes fresh
      gcTime: 7 * 24 * 60 * 60 * 1000, // Keep cached data for offline persistence
      networkMode: 'offlineFirst',
    },
  },
});

interface ProtectedRouteProps {
  children: React.ReactNode;
  requiredRole?: string[];
}

const ProtectedRoute = ({ children, requiredRole }: ProtectedRouteProps) => {
  const { isAuthenticated, user, employee } = useAuth();

  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }

  // Get role from user object first, then fall back to employee object
  const userRole = user?.role || employee?.role;

  if (requiredRole && userRole && !requiredRole.includes(userRole)) {
    // Redirect to appropriate dashboard based on actual role
    if (userRole === 'Admin') {
      return <Navigate to="/admin" replace />;
    } else if (userRole === 'HR') {
      return <Navigate to="/hr" replace />;
    } else if (userRole === 'Employee') {
      return <Navigate to="/employee" replace />;
    }
    return <Navigate to="/login" replace />;
  }

  return <>{children}</>;
};

interface DashboardLayoutProps {
  children: React.ReactNode;
}

const DashboardLayout = ({ children }: DashboardLayoutProps) => {
  const { user, employee } = useAuth();
  const userRole = user?.role || employee?.role;
  return (
    <Layout>
      {children}
      {(userRole === 'Admin' || userRole === 'HR') && <BottomNavigation />}
      <SystemChatbot />
    </Layout>
  );
};


function AuthenticatedHomeRedirect() {
  const { user, employee } = useAuth();
  if (!user && !employee) return <Navigate to="/login" replace />;
  
  // Get role from user object first, then fall back to employee object
  const userRole = user?.role || employee?.role;
  
  if (userRole === 'HR') return <Navigate to="/hr" replace />;
  if (userRole === 'Employee') return <Navigate to="/employee" replace />;
  return <Navigate to="/admin" replace />;
}

function AppRoutes() {
  const { isAuthenticated } = useAuth();

  return (
    <Suspense fallback={<div className="min-h-screen bg-gray-50 dark:bg-gray-900 p-6"><SkeletonDashboard /></div>}>
    <Routes>
      {/* Auth Routes */}
      <Route
        path="/login"
        element={<LoginScreen />}
      />

      {/* Admin Routes */}
      <Route
        path="/admin/*"
        element={
          <ProtectedRoute requiredRole={['Admin']}>
            <DashboardLayout>
              <Routes>
                <Route path="" element={<AdminDashboard />} />
                <Route path="employees" element={<AdminEmployeesPage />} />
                <Route path="employees/:id" element={<EmployeeProfileDetailPage />} />
                <Route path="hubs" element={<AdminHubsPage />} />
                <Route path="access-control" element={<AccessControlPage />} />
                <Route path="attendance" element={<AttendancePage />} />
                <Route path="attendance/employee/:id" element={<AdminEmployeeAttendanceHistoryPage />} />
                <Route path="payslip" element={<PayslipPage />} />
                <Route path="payslip/employee/:id" element={<AdminEmployeePayslipHistoryPage />} />
                <Route path="edit-requests" element={<EditRequestsPanel />} />
                <Route path="leave-requests" element={<LeaveRequestsPanel />} />
                <Route path="activity-logs" element={<ActivityLogsPage />} />
                <Route path="security-alerts" element={<SecurityAlertsPage />} />
                <Route path="predictions" element={<PredictionsPage />} />
                <Route path="decision-support" element={<DecisionSupportPage />} />
                <Route path="payment-accounts" element={<AdminPaymentAccountsPage />} />
                <Route path="application-requests" element={<ApplicationRequestsPanel />} />
              </Routes>
              </DashboardLayout>
          </ProtectedRoute>
        }
      />

      {/* HR Routes */}
      <Route
        path="/hr/*"
        element={
          <ProtectedRoute requiredRole={['HR']}>
            <DashboardLayout>
              <Routes>
                <Route path="" element={<HrDashboardPage />} />
                <Route path="edit-requests" element={<HrEmployeeRequestPage />} />
                <Route path="employees" element={<HrEmployeesPage />} />
                <Route path="employees/:id" element={<EmployeeProfileDetailPage />} />
                <Route path="hubs" element={<HrHubsPage />} />
                <Route path="access-control" element={<HrAccessControlPage />} />
                <Route path="attendance" element={<HrAttendancePage />} />
                <Route path="attendance/employee/:id" element={<AdminEmployeeAttendanceHistoryPage />} />
                <Route path="payslip" element={<HrPayslipPage />} />
                <Route path="payslip/employee/:id" element={<AdminEmployeePayslipHistoryPage />} />
                <Route path="leave-requests" element={<HrLeaveRequestPage />} />
                <Route path="activity-logs" element={<HrActivityLogsPage />} />
                <Route path="security-alerts" element={<HrSecurityAlertsPage />} />
                <Route path="edit-requests/:id" element={<HrEditRequestPage />} />
                <Route path="predictions" element={<PredictionsPage />} />
                <Route path="decision-support" element={<DecisionSupportPage />} />
                <Route path="payment-accounts" element={<AdminPaymentAccountsPage />} />
                <Route path="application-requests" element={<HrApplicationRequestPage />} />
              </Routes>
            </DashboardLayout>
          </ProtectedRoute>
        }
      />

      {/* Employee Routes */}
      <Route
        path="/employee/*"
        element={
          <ProtectedRoute requiredRole={['Employee']}>
            <DashboardLayout>
              <Routes>
                <Route path="" element={<EmployeeDashboard />} />
                <Route path="attendance" element={<AttendanceHistoryScreen />} />
                <Route path="leave-requests" element={<EmployeeLeaveRequestForm />} />
                <Route path="profile/:id" element={<EmployeeProfileDetailPage />} />
              </Routes>
            </DashboardLayout>
          </ProtectedRoute>
        }
      />

      {/* Default route */}
      <Route
        path="/"
        element={isAuthenticated ? <AuthenticatedHomeRedirect /> : <Navigate to="/login" replace />}
      />

      {/* 404 */}
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
    </Suspense>
  );
}

// Heartbeat pinger & session permission sync: mark authenticated users active and refresh permissions
function Heartbeat() {
  const { isAuthenticated } = useAuth();
  const lastPermSyncRef = React.useRef<number>(0);

  useEffect(() => {
    if (!isAuthenticated) return;

    const syncUserPermissions = async (force = false) => {
      if (typeof navigator !== 'undefined' && !navigator.onLine) return;
      const now = Date.now();
      if (!force && now - lastPermSyncRef.current < 30000) return;
      lastPermSyncRef.current = now;
      try {
        const data = await authAPI.getCurrentUser();
        const store = useAuthStore.getState();
        if (data?.user) {
          store.setUser(data.user);
          localStorage.setItem('currentUser', JSON.stringify(data.user));
        }
        if (data?.employee !== undefined) {
          store.setEmployee(data.employee);
          if (data.employee) {
            localStorage.setItem('currentEmployee', JSON.stringify(data.employee));
          } else {
            localStorage.removeItem('currentEmployee');
          }
        }
      } catch {
        // ignore transient errors
      }
    };

    const send = async (skipPermSync = false) => {
      if (typeof navigator !== 'undefined' && !navigator.onLine) return;
      if (typeof document !== 'undefined' && document.hidden) return;
      try {
        await employeeAPI.heartbeat();
      } catch {
        // ignore
      }
      if (!skipPermSync) {
        await syncUserPermissions();
      }
    };

    let justLoggedIn = false;
    try {
      const ts = Number(sessionStorage.getItem('manpolink_just_logged_in_at') || '0');
      justLoggedIn = ts > 0 && Date.now() - ts < 10000;
    } catch {
      justLoggedIn = false;
    }

    if (!justLoggedIn) {
      void syncUserPermissions(true);
    }
    const initTimer = setTimeout(() => { void send(justLoggedIn); }, 2000);
    const id = setInterval(() => { void send(false); }, 45000);
    const onVisibilityChange = () => {
      if (!document.hidden) void send(false);
    };
    const onFocus = () => {
      void syncUserPermissions(false);
    };
    document.addEventListener('visibilitychange', onVisibilityChange);
    window.addEventListener('focus', onFocus);
    return () => {
      clearTimeout(initTimer);
      clearInterval(id);
      document.removeEventListener('visibilitychange', onVisibilityChange);
      window.removeEventListener('focus', onFocus);
    };
  }, [isAuthenticated]);

  return null;
}

// Idle background warm-up so navigating across Admin/HR modules feels instant
function DataWarmup() {
  const { isAuthenticated, user, employee } = useAuth();
  const role = (user?.role || employee?.role || '').toString().toLowerCase();
  const isManager = role.includes('admin') || role.includes('hr');

  useEffect(() => {
    if (!isAuthenticated || !isManager) return;
    if (typeof navigator !== 'undefined' && !navigator.onLine) return;

    const cancelIdle = scheduleIdleTask(() => {
      void queryClient.prefetchQuery({
        queryKey: [QUERY_KEYS.HUBS, undefined],
        queryFn: () => hubAPI.getHubs(),
        staleTime: 10 * 60 * 1000,
      });
      void queryClient.prefetchQuery({
        queryKey: ['employee_summary', undefined],
        queryFn: () => employeeAPI.getEmployeeSummary(),
        staleTime: 3 * 60 * 1000,
      });
      void queryClient.prefetchQuery({
        queryKey: [QUERY_KEYS.DASHBOARD_ANALYTICS, undefined],
        queryFn: () => dashboardAPI.getAnalytics(),
        staleTime: 2 * 60 * 1000,
      });
      void queryClient.prefetchQuery({
        queryKey: QUERY_KEYS.PREDICTIONS_OVERVIEW(14),
        queryFn: () => predictionsAPI.getOverview(14),
        staleTime: 10 * 60 * 1000,
      });
    }, 1500);

    return () => {
      cancelIdle();
    };
  }, [isAuthenticated, isManager]);

  return null;
}

function OfflineCacheGate({ children }: { children: React.ReactNode }) {
  const { isAuthenticated, user } = useAuth();
  const isOfflineOnBoot = typeof navigator !== 'undefined' && !navigator.onLine;
  // When online or on the login screen, never block initial render waiting on IndexedDB decompression.
  const [hydrated, setHydrated] = useState(!isOfflineOnBoot || !isAuthenticated);

  // Hydrate persisted React Query cache from IndexedDB (blocking briefly only when offline)
  useEffect(() => {
    if (!isAuthenticated) {
      setHydrated(true);
      return;
    }
    let active = true;
    restoreQueryClientSnapshot(queryClient)
      .catch(() => null)
      .finally(() => {
        if (active) setHydrated(true);
      });
    return () => {
      active = false;
    };
  }, [isAuthenticated, user?.id]);

  // Persist successful query results to IndexedDB when idle & sync automatically when back online
  useEffect(() => {
    let saveTimer: ReturnType<typeof setTimeout> | null = null;
    let cancelIdle: (() => void) | null = null;
    const scheduleSave = () => {
      if (!isAuthenticated) return;
      if (saveTimer) clearTimeout(saveTimer);
      if (cancelIdle) {
        cancelIdle();
        cancelIdle = null;
      }
      saveTimer = setTimeout(() => {
        cancelIdle = scheduleIdleTask(() => {
          void saveQueryClientSnapshot(queryClient);
        }, 3000);
      }, 1200);
    };

    const unsubscribe = queryClient.getQueryCache().subscribe((event) => {
      if (
        (event.type === 'updated' || event.type === 'added') &&
        event.query.state.status === 'success'
      ) {
        scheduleSave();
      }
    });

    const handleFlush = () => {
      if (isAuthenticated && (typeof document === 'undefined' || document.hidden)) {
        void saveQueryClientSnapshot(queryClient);
      }
    };

    const handlePageHide = () => {
      if (isAuthenticated) {
        void saveQueryClientSnapshot(queryClient);
      }
    };

    const handleOnline = () => {
      useOfflineStore.getState().setOnline(true);
      toast.success('Back online — syncing latest data...');
      void queryClient.invalidateQueries();
    };

    const handleOffline = () => {
      useOfflineStore.getState().setOnline(false);
    };

    document.addEventListener('visibilitychange', handleFlush);
    window.addEventListener('pagehide', handlePageHide);
    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);

    return () => {
      if (saveTimer) clearTimeout(saveTimer);
      if (cancelIdle) cancelIdle();
      unsubscribe();
      document.removeEventListener('visibilitychange', handleFlush);
      window.removeEventListener('pagehide', handlePageHide);
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, [isAuthenticated]);

  if (!hydrated) {
    return (
      <div className="min-h-screen bg-gray-50 dark:bg-gray-900 p-6">
        <SkeletonDashboard />
      </div>
    );
  }

  return <>{children}</>;
}

function App() {

  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <OfflineCacheGate>
          <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
            <OfflineBanner />
            <Heartbeat />
            <DataWarmup />
            <LiveLocationTracker />
            <AppRoutes />
            {/* Toast Notifications */}
            <Toaster position="top-right" />
          </BrowserRouter>
        </OfflineCacheGate>
      </ThemeProvider>
    </QueryClientProvider>
  );
}

export default App;
