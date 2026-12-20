import axios, { AxiosInstance, AxiosError, AxiosResponse } from 'axios';
import { API_BASE_URL, API_ENDPOINTS } from '@/constants/api';
import {
  getCachedApiResponse,
  isCacheableGetConfig,
  saveCachedApiResponse,
  scheduleIdleTask,
  useOfflineStore,
} from '@/utils/offlineCache';

// ? Create axios instance (NOW EXPORTED PROPERLY)
export const apiClient: AxiosInstance = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
  timeout: 30000,
});

// ? Request interceptor (attach token)
apiClient.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('access_token');

    // Check if this is a login request
    const reqUrl = String(config.url ?? '');
    const isLoginCall = /\/login\/?$/i.test(reqUrl) || reqUrl.includes('/login/');

    if (token && !isLoginCall) {
      (config.headers as any) = config.headers || {};
      (config.headers as any).Authorization = `Bearer ${token}`;
    }

    // If sending FormData, remove any explicit Content-Type so the browser/axios
    // can set the correct multipart boundary automatically.
    if (config.data instanceof FormData) {
      (config.headers as any) = config.headers || {};
      if ((config.headers as any)['Content-Type']) {
        delete (config.headers as any)['Content-Type'];
      }
    }

    // Serve last saved GET responses immediately when offline instead of timing out,
    // and fail mutations immediately with a clear offline message.
    if (typeof navigator !== 'undefined' && !navigator.onLine) {
      if (isCacheableGetConfig(config)) {
        config.adapter = async (reqConfig): Promise<AxiosResponse> => {
          const cached = await getCachedApiResponse(reqConfig);
          if (cached) {
            useOfflineStore.getState().markUsingCachedData(cached.savedAt);
            return {
              data: cached.data,
              status: 200,
              statusText: 'OK (Offline Cache)',
              headers: { 'x-offline-cache': '1' },
              config: reqConfig,
            };
          }
          throw new AxiosError(
            'You are currently offline and no saved data was found for this view.',
            'ERR_NETWORK',
            reqConfig
          );
        };
      } else {
        config.adapter = async (reqConfig) => {
          throw new AxiosError(
            'You are currently offline. Please reconnect to save changes.',
            'ERR_NETWORK',
            reqConfig,
            undefined,
            {
              status: 503,
              statusText: 'Offline',
              headers: {},
              config: reqConfig,
              data: { detail: 'You are currently offline. Please reconnect to save changes.' },
            } as AxiosResponse
          );
        };
      }
    }

    return config;
  },
  (error) => Promise.reject(error)
);

// ? Response interceptor (cache GET responses & handle offline/auth errors)
apiClient.interceptors.response.use(
  (response) => {
    if (
      isCacheableGetConfig(response.config) &&
      !response.headers?.['x-offline-cache']
    ) {
      const cfg = response.config;
      const payload = response.data;
      scheduleIdleTask(() => {
        void saveCachedApiResponse(cfg, payload);
      }, 1500);
      useOfflineStore.getState().markLiveSyncSuccess();
    }
    return response;
  },
  async (error: AxiosError) => {
    const reqUrl = String(error.config?.url ?? '');
    const isLoginCall = /\/login\/?$/i.test(reqUrl) || reqUrl.includes('/login/');

    if (error.response?.status === 401 && !isLoginCall) {
      // Clear auth data on 401 response
      localStorage.removeItem('access_token');
      localStorage.removeItem('currentUser');
      localStorage.removeItem('currentEmployee');
      localStorage.removeItem('auth-store');

      // Redirect to login if not already there
      if (window.location.pathname !== '/login') {
        window.location.href = '/login';
      }
      return Promise.reject(error);
    }

    // Fallback to last saved IndexedDB data if the network/server is unreachable
    if (!error.response && error.config && isCacheableGetConfig(error.config)) {
      const cached = await getCachedApiResponse(error.config);
      if (cached) {
        useOfflineStore.getState().markUsingCachedData(cached.savedAt);
        return {
          data: cached.data,
          status: 200,
          statusText: 'OK (Offline Cache)',
          headers: { 'x-offline-cache': '1' },
          config: error.config,
        };
      }
    }

    return Promise.reject(error);
  }
);

/* =========================
   AUTH API
========================= */
export const authAPI = {
  login: async (username: string, password: string) => {
    const response = await apiClient.post(API_ENDPOINTS.LOGIN, {
      username,
      password,
    });
    return response.data;
  },

  getCurrentUser: async () => {
    const response = await apiClient.get(API_ENDPOINTS.CURRENT_USER);
    return response.data;
  },

  logout: async () => {
    await apiClient.post(API_ENDPOINTS.LOGOUT);
  },
};

/* =========================
   EMPLOYEE API
========================= */
export const employeeAPI = {
  getEmployees: async (params?: Record<string, unknown>) => {
    const cleanParams = params
      ? Object.fromEntries(
          Object.entries(params).filter(([, value]) => value !== null && value !== undefined && value !== '')
        )
      : undefined;
    const response = await apiClient.get(API_ENDPOINTS.EMPLOYEES, { params: cleanParams });
    return response.data;
  },

  getEmployee: async (id: number) => {
    const response = await apiClient.get(API_ENDPOINTS.EMPLOYEE_DETAIL(id));
    return response.data;
  },

  createEmployee: async (data: unknown) => {
    const response = await apiClient.post(API_ENDPOINTS.EMPLOYEES, data);
    return response.data;
  },

  updateEmployee: async (id: number, data: unknown) => {
    const response = await apiClient.patch(API_ENDPOINTS.EMPLOYEE_DETAIL(id), data);
    return response.data;
  },

  deleteEmployee: async (id: number) => {
    const response = await apiClient.delete(API_ENDPOINTS.EMPLOYEE_DETAIL(id));
    return response.data;
  },

  getEmployeeSummary: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(`${API_ENDPOINTS.EMPLOYEES}summary/`, { params });
    return response.data;
  },

  getOnlineEmployees: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.EMPLOYEES_ONLINE, { params });
    return response.data;
  },

  heartbeat: async () => {
    const response = await apiClient.post(API_ENDPOINTS.EMPLOYEES_HEARTBEAT);
    return response.data;
  },

  bulkToggleLogin: async (employeeIds: number[], canLogin: boolean) => {
    const response = await apiClient.post(
      `${API_ENDPOINTS.EMPLOYEES}bulk_toggle_login/`,
      {
        employee_ids: employeeIds,
        can_login: canLogin,
      }
    );
    return response.data;
  },
};

/* =========================
   HUB API
========================= */
export const hubAPI = {
  getHubs: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.HUBS, { params });
    return response.data;
  },

  getHub: async (id: number) => {
    const response = await apiClient.get(API_ENDPOINTS.HUB_DETAIL(id));
    return response.data;
  },

  createHub: async (data: unknown) => {
    const response = await apiClient.post(API_ENDPOINTS.HUBS, data);
    return response.data;
  },

  deleteHub: async (id: number) => {
    const response = await apiClient.delete(API_ENDPOINTS.HUB_DETAIL(id));
    return response.data;
  },

  updateHub: async ({ id, data }: { id: number; data: unknown }) => {
    const response = await apiClient.patch(API_ENDPOINTS.HUB_DETAIL(id), data);
    return response.data;
  },
};

/* =========================
   ATTENDANCE API
========================= */
export const attendanceAPI = {
  getAttendance: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.ATTENDANCE, { params });
    return response.data;
  },

  getAttendanceRecord: async (id: number) => {
    const response = await apiClient.get(API_ENDPOINTS.ATTENDANCE_DETAIL(id));
    return response.data;
  },

  clockIn: async (data: FormData) => {
    const response = await apiClient.post(API_ENDPOINTS.ATTENDANCE_CLOCK_IN, data);
    return response.data;
  },

  clockOut: async (data: FormData) => {
    const response = await apiClient.post(API_ENDPOINTS.ATTENDANCE_CLOCK_OUT, data);
    return response.data;
  },

  getAttendanceSummary: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.ATTENDANCE_AGGREGATE, { params });
    return response.data;
  },

  approveAttendance: async (id: number) => {
    const response = await apiClient.post(`/attendance/${id}/approve/`);
    return response.data;
  },

  disapproveAttendance: async (id: number) => {
    const response = await apiClient.post(`/attendance/${id}/disapprove/`);
    return response.data;
  },

  bulkImportAttendance: async (records: Record<string, unknown>[]) => {
    const response = await apiClient.post('/attendance/bulk-import/', { records }, {
      timeout: 120000,
    });
    return response.data;
  },
};

/* =========================
   MANUAL ATTENDANCE API
========================= */
export const manualAttendanceAPI = {
  getManualAttendance: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get('/manual-attendance/', { params });
    return response.data;
  },

  bulkImportManualAttendance: async (records: Record<string, unknown>[]) => {
    const response = await apiClient.post('/manual-attendance/bulk-import/', { records }, {
      timeout: 120000,
    });
    return response.data;
  },

  uploadPhoto: async (id: number, formData: FormData) => {
    const response = await apiClient.post(`/manual-attendance/${id}/upload-photo/`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data;
  },
};

/* =========================
   PAYROLL API
========================= */
export const payrollAPI = {
  getPayroll: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.PAYROLL, { params });
    return response.data;
  },

  getPayrollRecord: async (id: number) => {
    const response = await apiClient.get(API_ENDPOINTS.PAYROLL_DETAIL(id));
    return response.data;
  },

  updatePayroll: async (id: number, data: Record<string, unknown>) => {
    const response = await apiClient.patch(API_ENDPOINTS.PAYROLL_DETAIL(id), data);
    return response.data;
  },

  createPayroll: async (data: Record<string, unknown>) => {
    const response = await apiClient.post(API_ENDPOINTS.PAYROLL, data);
    return response.data;
  },

  downloadHubPayrollCSV: async (hubId: number) => {
    const response = await apiClient.get(API_ENDPOINTS.PAYROLL_DOWNLOAD_CSV(hubId), {
      responseType: 'blob',
    });
    return response.data;
  },
};

/* =========================
   LEAVE REQUEST API
========================= */
export const leaveRequestAPI = {
  getLeaveRequests: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.LEAVE_REQUESTS, { params });
    return response.data;
  },
  approveRequest: async (id: number, data?: unknown) => {
    const response = await apiClient.patch(`${API_ENDPOINTS.LEAVE_REQUESTS}${id}/approve/`, data || {});
    return response.data;
  },
  rejectRequest: async (id: number, data?: unknown) => {
    const response = await apiClient.patch(`${API_ENDPOINTS.LEAVE_REQUESTS}${id}/reject/`, data || {});
    return response.data;
  },
  clearAll: async () => {
    const response = await apiClient.delete(`${API_ENDPOINTS.LEAVE_REQUESTS}clear_all/`);
    return response.data;
  },
};

/* =========================
   EDIT REQUEST API
========================= */
export const editRequestAPI = {
  getEditRequests: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.EDIT_REQUESTS, { params });
    return response.data;
  },

  getEditRequest: async (id: number) => {
    const response = await apiClient.get(API_ENDPOINTS.EDIT_REQUEST_DETAIL(id));
    return response.data;
  },

  approveRequest: async (id: number) => {
    const response = await apiClient.patch(API_ENDPOINTS.EDIT_REQUEST_APPROVE(id));
    return response.data;
  },

  rejectRequest: async (id: number, data?: Record<string, unknown>) => {
    const response = await apiClient.patch(API_ENDPOINTS.EDIT_REQUEST_REJECT(id), data || {});
    return response.data;
  },
  
  createEditRequest: async (formData: FormData) => {
    const response = await apiClient.post(API_ENDPOINTS.EDIT_REQUESTS, formData);
    return response.data;
  },

  clearAll: async () => {
    const response = await apiClient.delete(`${API_ENDPOINTS.EDIT_REQUESTS}clear_all/`);
    return response.data;
  },
};

/* =========================
   LIVE LOCATION API
========================= */
export const liveLocationAPI = {
  getAll: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.LIVE_LOCATIONS, { params });
    return response.data;
  },
  getLiveLocations: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.LIVE_LOCATIONS, { params });
    return response.data;
  },
  update: async (data: { latitude: number; longitude: number; employee?: number }) => {
    const response = await apiClient.post(API_ENDPOINTS.LIVE_LOCATIONS, data);
    return response.data;
  },
};

/* =========================
   STATS API
========================= */
export const statsAPI = {
  getStats: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.STATS, { params });
    return response.data;
  },
};

/* =========================
   ACTIVITY LOG API
========================= */
export const activityLogAPI = {
  getActivityLogs: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.ACTIVITY_LOGS, { params });
    return response.data;
  },

  clearAll: async () => {
    const response = await apiClient.delete(`${API_ENDPOINTS.ACTIVITY_LOGS}clear_all/`);
    return response.data;
  },
};

/* =========================
   SECURITY ALERT API
========================= */
export const securityAlertAPI = {
  getSecurityAlerts: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.SECURITY_ALERTS, { params });
    return response.data;
  },

  clearAll: async () => {
    const response = await apiClient.delete(`${API_ENDPOINTS.SECURITY_ALERTS}clear_all/`);
    return response.data;
  },
};

/* =========================
   EMPLOYEE DOCUMENT API
========================= */
export const documentAPI = {
  getDocuments: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.EMPLOYEE_DOCUMENTS_LIST, { params });
    return response.data;
  },

  getDocument: async (id: number) => {
    const response = await apiClient.get(API_ENDPOINTS.EMPLOYEE_DOCUMENT_DETAIL(id));
    return response.data;
  },

  uploadDocument: async (employeeId: number, file: File, fileName: string, documentType?: string) => {
    const formData = new FormData();
    formData.append('employee', employeeId.toString());
    formData.append('file', file);
    formData.append('file_name', fileName);
    if (documentType) {
      formData.append('document_type', documentType);
    }
    
    const response = await apiClient.post(API_ENDPOINTS.EMPLOYEE_DOCUMENTS_LIST, formData);
    return response.data;
  },

  deleteDocument: async (id: number) => {
    const response = await apiClient.delete(API_ENDPOINTS.EMPLOYEE_DOCUMENT_DETAIL(id));
    return response.data;
  },
};

/* =========================
   ACCOUNT MANAGEMENT API
========================= */
export const accountAPI = {
  lockUnlockAccount: async (employeeId: number, action: 'lock' | 'unlock') => {
    const response = await apiClient.patch(
      API_ENDPOINTS.LOCK_UNLOCK_ACCOUNT(employeeId),
      { action }
    );
    return response.data;
  },

  resetPassword: async (employeeId: number) => {
    const response = await apiClient.post(API_ENDPOINTS.RESET_PASSWORD(employeeId));
    return response.data;
  },
};

/* =========================
   DASHBOARD API
========================= */
export const dashboardAPI = {
  getAnalytics: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.DASHBOARD_ANALYTICS, { params });
    return response.data;
  },

  getTopEmployeesByHub: async (params?: Record<string, unknown>) => {
    const response = await apiClient.get(API_ENDPOINTS.TOP_EMPLOYEES_BY_HUB, { params });
    return response.data;
  },
};

/* =========================
   PAYMENT ACCOUNTS API
========================= */
export const paymentAccountAPI = {
  getAll: async (params?: Record<string, any>) => {
    const response = await apiClient.get(API_ENDPOINTS.PAYMENT_ACCOUNTS, { params });
    return response.data;
  },

  getById: async (id: number) => {
    const response = await apiClient.get(API_ENDPOINTS.PAYMENT_ACCOUNT_DETAIL(id));
    return response.data;
  },

  create: async (formData: FormData) => {
    const response = await apiClient.post(API_ENDPOINTS.PAYMENT_ACCOUNTS, formData);
    return response.data;
  },

  update: async (id: number, formData: FormData) => {
    const response = await apiClient.patch(API_ENDPOINTS.PAYMENT_ACCOUNT_DETAIL(id), formData);
    return response.data;
  },

  delete: async (id: number) => {
    const response = await apiClient.delete(API_ENDPOINTS.PAYMENT_ACCOUNT_DETAIL(id));
    return response.data;
  },

  deleteQr: async (id: number) => {
    const response = await apiClient.delete(API_ENDPOINTS.PAYMENT_ACCOUNT_DELETE_QR(id));
    return response.data;
  },
};

/* =========================
   PREDICTIONS API
========================= */
export const predictionsAPI = {
  getOverview: async (days: number = 14, refresh: boolean = false) => {
    const params: Record<string, any> = { days };
    if (refresh) params.refresh = 'true';
    const response = await apiClient.get(API_ENDPOINTS.PREDICTIONS_OVERVIEW, { params });
    return response.data;
  },
  getAttrition: async () => {
    const response = await apiClient.get(API_ENDPOINTS.PREDICTIONS_ATTRITION);
    return response.data;
  },
  predictEmployee: async (employeeId: number) => {
    const response = await apiClient.post(API_ENDPOINTS.PREDICTIONS_ATTRITION_PREDICT, {
      employee_id: employeeId,
    });
    return response.data;
  },
  getLeaveDemand: async (days: number = 14) => {
    const response = await apiClient.get(API_ENDPOINTS.PREDICTIONS_LEAVE_DEMAND, { params: { days } });
    return response.data;
  },
  getWorkforceRisk: async (days: number = 14) => {
    const response = await apiClient.get(API_ENDPOINTS.PREDICTIONS_WORKFORCE_RISK, { params: { days } });
    return response.data;
  },
};

// ✅ ALSO KEEP DEFAULT EXPORT
export default apiClient;
