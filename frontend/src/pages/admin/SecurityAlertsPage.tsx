import { useState, useMemo } from 'react';
import { Card, Badge, EmptyState } from '@/components/common';
import { SkeletonTable, Skeleton } from '@/components/Skeleton';
import { Modal } from '@/components/Modal';
import { AlertTriangle, Search, Filter, Clock, Shield, CheckCircle, XCircle, Eye } from 'lucide-react';
import { useGetSecurityAlerts } from '@/hooks/useQueries';
import { normalizeApiResponse } from '@/utils/apiResponseHandler';
import { formatDistanceToNow } from 'date-fns';
import { Sidebar } from '@/components/Sidebar';
import AdminMobileProfile from '@/components/AdminMobileProfile';

const ITEMS_PER_PAGE = 10;

const BLOCKED_DETAIL_KEYS = new Set([
  'ip',
  'ip_address',
  'client_ip',
  'remote_addr',
  'x_forwarded_for',
  'forwarded_for',
  'source_ip',
  'host_ip',
]);

function sanitizeAlertDetails(details: unknown): Record<string, unknown> {
  if (!details || typeof details !== 'object' || Array.isArray(details)) return {};
  const cleaned: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(details as Record<string, unknown>)) {
    if (BLOCKED_DETAIL_KEYS.has(key.trim().toLowerCase())) continue;
    cleaned[key] = value;
  }
  return cleaned;
}

function formatDetailLabel(key: string): string {
  return key
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export const SecurityAlertsPage = () => {
  const [searchTerm, setSearchTerm] = useState('');
  const [severityFilter, setSeverityFilter] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [resolvedFilter, setResolvedFilter] = useState('unresolved');
  const [currentPage, setCurrentPage] = useState(1);
  const [selectedAlert, setSelectedAlert] = useState<any | null>(null);

  const queryParams = useMemo(() => {
    const p: Record<string, any> = {
      page: currentPage,
      page_size: ITEMS_PER_PAGE,
    };
    if (severityFilter) p.severity = severityFilter;
    if (typeFilter) p.alert_type = typeFilter;
    if (resolvedFilter === 'resolved') p.resolved = 'true';
    else if (resolvedFilter === 'unresolved') p.resolved = 'false';
    return p;
  }, [currentPage, severityFilter, typeFilter, resolvedFilter]);

  const { data, isLoading, isFetching } = useGetSecurityAlerts(queryParams);
  const alerts = normalizeApiResponse(data) || [];
  const serverCount = typeof data?.count === 'number' ? data.count : null;

  // Client-side search refinement across current page records
  const filteredAlerts = useMemo(() => {
    const q = searchTerm.trim().toLowerCase();
    if (!q) return alerts;
    return alerts.filter((alert: any) => {
      const details = sanitizeAlertDetails(alert.details);
      return (
        alert.message?.toLowerCase().includes(q) ||
        alert.employee_name?.toLowerCase().includes(q) ||
        alert.employee?.full_name?.toLowerCase().includes(q) ||
        String(details.username ?? '').toLowerCase().includes(q)
      );
    });
  }, [alerts, searchTerm]);

  // Pagination (10 records per page)
  const totalCount = serverCount !== null && !searchTerm.trim() ? serverCount : filteredAlerts.length;
  const totalPages = Math.max(1, Math.ceil(totalCount / ITEMS_PER_PAGE));
  const paginatedAlerts = useMemo(() => {
    if (serverCount !== null) return filteredAlerts;
    const startIdx = (currentPage - 1) * ITEMS_PER_PAGE;
    return filteredAlerts.slice(startIdx, startIdx + ITEMS_PER_PAGE);
  }, [filteredAlerts, currentPage, serverCount]);

  const uniqueTypes = useMemo(() => {
    const defaults = [
      'login_attempt',
      'failed_login',
      'suspicious_login',
      'account_locked',
      'account_disabled',
      'multiple_attempts',
      'password_reset',
    ];
    const types = new Set([...defaults, ...alerts.map((a: any) => a.alert_type).filter(Boolean)]);
    return Array.from(types).sort();
  }, [alerts]);

  const uniqueSeverities = ['critical', 'high', 'medium', 'low'];

  const getSeverityColor = (severity: string): string => {
    const colors: Record<string, string> = {
      critical: 'error',
      high: 'error',
      medium: 'warning',
      low: 'info',
    };
    return colors[severity] || 'default';
  };

  const getSeverityIcon = (severity: string) => {
    const iconClass = 'w-4 h-4 shrink-0';
    switch (severity) {
      case 'critical':
      case 'high':
        return <AlertTriangle className={`${iconClass} text-red-600`} />;
      case 'medium':
        return <AlertTriangle className={`${iconClass} text-yellow-600`} />;
      case 'low':
        return <AlertTriangle className={`${iconClass} text-blue-600`} />;
      default:
        return <Shield className={`${iconClass} text-gray-600`} />;
    }
  };

  const formatAlertType = (type: string): string => {
    if (!type) return 'Alert';
    return type
      .split('_')
      .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
      .join(' ');
  };

  const unresolvedCount = useMemo(
    () => alerts.filter((alert: any) => !alert.is_resolved).length,
    [alerts]
  );

  const criticalCount = useMemo(
    () => alerts.filter((alert: any) => alert.severity === 'critical' && !alert.is_resolved).length,
    [alerts]
  );

  const selectedDetails = useMemo(
    () => (selectedAlert ? sanitizeAlertDetails(selectedAlert.details) : {}),
    [selectedAlert]
  );

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-dark-bg">
      {/* DESKTOP SIDEBAR ONLY */}
      <div className="hidden lg:block">
        <Sidebar open={sidebarOpen} onToggle={() => setSidebarOpen(!sidebarOpen)} />
      </div>

      <div className="lg:ml-64">
        <AdminMobileProfile />

        <div className="p-4 lg:p-5 space-y-4 max-md:p-3 max-md:space-y-3 pb-32 lg:pb-6">
          {/* Header — rendered immediately even while data loads */}
          <div className="hidden md:flex items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="p-2.5 bg-red-100 dark:bg-red-900/30 rounded-lg">
                <AlertTriangle size={24} className="text-red-600 dark:text-red-400" />
              </div>
              <div>
                <h1 className="text-2xl font-bold leading-tight">Security Alerts</h1>
                <p className="text-gray-600 dark:text-gray-400 text-xs">
                  Monitor and review security events and suspicious activities
                </p>
              </div>
            </div>
            {isFetching && !isLoading && (
              <span className="text-xs text-gray-500 dark:text-gray-400 animate-pulse">
                Updating…
              </span>
            )}
          </div>

          {/* Stats */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <Card className={`p-3.5 border-l-4 ${unresolvedCount > 0 ? 'border-red-500' : 'border-green-500'}`}>
              <div className="flex items-center justify-between gap-2">
                <div>
                  <p className="text-gray-600 dark:text-gray-400 text-xs">Unresolved (Page)</p>
                  {isLoading ? (
                    <Skeleton className="h-7 w-12 mt-1" />
                  ) : (
                    <p className={`text-2xl font-bold ${unresolvedCount > 0 ? 'text-red-600' : 'text-green-600'}`}>
                      {unresolvedCount}
                    </p>
                  )}
                </div>
                <Shield size={28} className={unresolvedCount > 0 ? 'text-red-200 dark:text-red-900/60' : 'text-green-200 dark:text-green-900/60'} />
              </div>
            </Card>

            <Card className="p-3.5 border-l-4 border-purple-500">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <p className="text-gray-600 dark:text-gray-400 text-xs">Critical (Page)</p>
                  {isLoading ? (
                    <Skeleton className="h-7 w-12 mt-1" />
                  ) : (
                    <p className={`text-2xl font-bold ${criticalCount > 0 ? 'text-red-600' : 'text-gray-600 dark:text-gray-300'}`}>
                      {criticalCount}
                    </p>
                  )}
                </div>
                <AlertTriangle size={28} className="text-purple-200 dark:text-purple-900/60" />
              </div>
            </Card>

            <Card className="p-3.5 border-l-4 border-blue-500">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <p className="text-gray-600 dark:text-gray-400 text-xs">Total Matching</p>
                  {isLoading ? (
                    <Skeleton className="h-7 w-16 mt-1" />
                  ) : (
                    <p className="text-2xl font-bold text-blue-600">{totalCount}</p>
                  )}
                </div>
                <Shield size={28} className="text-blue-200 dark:text-blue-900/60" />
              </div>
            </Card>
          </div>

          {/* Responsive Filters */}
          <Card className="p-3.5 space-y-3">
            <div className="flex items-center gap-2">
              <Filter size={16} className="text-gray-600 dark:text-gray-400 shrink-0" />
              <h3 className="font-semibold text-sm">Filters</h3>
            </div>

            {/* Responsive oval pill status filters */}
            <div className="flex flex-wrap items-center gap-2">
              {[
                { key: 'unresolved', label: 'Unresolved' },
                { key: 'resolved', label: 'Resolved' },
                { key: 'all', label: 'All Alerts' },
              ].map((item) => {
                const active = resolvedFilter === item.key;
                return (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => {
                      setResolvedFilter(item.key);
                      setCurrentPage(1);
                    }}
                    className={`px-3.5 py-1.5 rounded-full text-xs font-semibold whitespace-nowrap transition-colors border ${
                      active
                        ? 'bg-red-600 text-white border-red-600 shadow-sm'
                        : 'bg-white dark:bg-gray-800 text-gray-700 dark:text-gray-300 border-gray-200 dark:border-gray-700 hover:bg-gray-100 dark:hover:bg-gray-700'
                    }`}
                  >
                    {item.label}
                  </button>
                );
              })}
            </div>

            {/* Search + Type + Severity controls */}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
              <div className="relative sm:col-span-2">
                <Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400 pointer-events-none" />
                <input
                  type="text"
                  placeholder="Search message, employee, or username..."
                  value={searchTerm}
                  onChange={(e) => {
                    setSearchTerm(e.target.value);
                    setCurrentPage(1);
                  }}
                  className="input-field !pl-9 w-full py-1.5 text-sm"
                />
              </div>

              <select
                value={typeFilter}
                onChange={(e) => {
                  setTypeFilter(e.target.value);
                  setCurrentPage(1);
                }}
                title="Filter by type"
                className="input-field py-1.5 text-sm min-w-0"
              >
                <option value="">All Types</option>
                {uniqueTypes.map((type) => (
                  <option key={type} value={type}>
                    {formatAlertType(type)}
                  </option>
                ))}
              </select>

              <select
                value={severityFilter}
                onChange={(e) => {
                  setSeverityFilter(e.target.value);
                  setCurrentPage(1);
                }}
                title="Filter by severity"
                className="input-field py-1.5 text-sm min-w-0"
              >
                <option value="">All Severities</option>
                {uniqueSeverities.map((severity) => (
                  <option key={severity} value={severity}>
                    {severity.charAt(0).toUpperCase() + severity.slice(1)}
                  </option>
                ))}
              </select>
            </div>
          </Card>

          {/* Security Alerts Table */}
          {isLoading ? (
            <SkeletonTable rows={6} cols={5} />
          ) : paginatedAlerts.length > 0 ? (
            <Card className="overflow-hidden p-0 max-md:bg-transparent max-md:border-none max-md:shadow-none">
              <div className="max-md:hidden">
                <table className="w-full table-fixed">
                  <thead className="bg-gray-900 dark:bg-gray-950 text-white">
                    <tr>
                      <th className="w-[115px] px-3 py-2.5 text-left text-xs font-semibold">Severity</th>
                      <th className="w-[140px] px-3 py-2.5 text-left text-xs font-semibold">Type</th>
                      <th className="px-3 py-2.5 text-left text-xs font-semibold">Message</th>
                      <th className="w-[155px] px-3 py-2.5 text-left text-xs font-semibold">Timestamp</th>
                      <th className="w-[105px] px-3 py-2.5 text-left text-xs font-semibold">Status</th>
                      <th className="w-[95px] px-3 py-2.5 text-center text-xs font-semibold">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-200 dark:divide-gray-700">
                    {paginatedAlerts.map((alert: any) => (
                      <tr
                        key={alert.id}
                        className={`hover:bg-gray-50 dark:hover:bg-gray-800/50 transition-colors ${
                          alert.severity === 'critical' || alert.severity === 'high'
                            ? 'bg-red-50/70 dark:bg-red-900/10'
                            : ''
                        }`}
                      >
                        <td className="px-3 py-2.5 text-xs align-top">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            {getSeverityIcon(alert.severity)}
                            <Badge variant={getSeverityColor(alert.severity)} className="text-[11px] px-2 py-0.5">
                              {alert.severity?.charAt(0).toUpperCase() + alert.severity?.slice(1)}
                            </Badge>
                          </div>
                        </td>
                        <td className="px-3 py-2.5 text-xs align-top break-words whitespace-normal">
                          <Badge variant="default" className="text-[11px] px-2 py-0.5 whitespace-normal break-words text-left">
                            {formatAlertType(alert.alert_type)}
                          </Badge>
                        </td>
                        <td className="px-3 py-2.5 text-xs text-gray-700 dark:text-gray-300 align-top">
                          <p className="break-words whitespace-normal leading-relaxed">
                            {alert.message}
                          </p>
                          {(alert.employee_name && alert.employee_name !== 'Unknown') && (
                            <p className="text-[11px] text-gray-500 dark:text-gray-400 mt-1 break-words">
                              Employee: <span className="font-medium">{alert.employee_name}</span>
                            </p>
                          )}
                        </td>
                        <td className="px-3 py-2.5 text-xs text-gray-700 dark:text-gray-300 align-top">
                          <div className="flex items-start gap-1.5">
                            <Clock size={13} className="text-gray-400 shrink-0 mt-0.5" />
                            <div className="min-w-0 break-words">
                              <div>{new Date(alert.created_at).toLocaleDateString()}</div>
                              <div className="text-[11px] text-gray-500">
                                {formatDistanceToNow(new Date(alert.created_at), { addSuffix: true })}
                              </div>
                            </div>
                          </div>
                        </td>
                        <td className="px-3 py-2.5 text-xs align-top">
                          {alert.is_resolved ? (
                            <span className="inline-flex items-center gap-1 text-green-600 font-medium">
                              <CheckCircle size={14} /> Resolved
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 text-red-600 font-medium">
                              <XCircle size={14} /> Open
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2.5 text-xs align-top text-center">
                          <button
                            type="button"
                            onClick={() => setSelectedAlert(alert)}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-blue-50 dark:bg-blue-900/30 text-blue-700 dark:text-blue-300 hover:bg-blue-100 dark:hover:bg-blue-900/50 text-[11px] font-semibold transition-colors whitespace-nowrap"
                            title="View full alert message and details"
                          >
                            <Eye size={13} />
                            View
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* MOBILE CARDS */}
              <div className="hidden max-md:flex flex-col gap-2.5">
                {paginatedAlerts.map((alert: any) => (
                  <div
                    key={alert.id}
                    className={`bg-white dark:bg-gray-800 p-3.5 rounded-xl border ${
                      alert.severity === 'critical' || alert.severity === 'high'
                        ? 'border-red-200 dark:border-red-900/50 bg-red-50/50 dark:bg-red-900/10'
                        : 'border-gray-100 dark:border-gray-700'
                    } shadow-sm flex flex-col gap-2.5`}
                  >
                    <div className="flex justify-between items-start gap-2">
                      <div className="flex flex-col gap-1 min-w-0">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          {getSeverityIcon(alert.severity)}
                          <Badge variant={getSeverityColor(alert.severity)} className="text-[10px] w-fit">
                            {alert.severity?.charAt(0).toUpperCase() + alert.severity?.slice(1)}
                          </Badge>
                        </div>
                        <span className="text-sm font-bold text-gray-900 dark:text-white break-words">
                          {formatAlertType(alert.alert_type)}
                        </span>
                      </div>
                      <div className="text-right shrink-0">
                        {alert.is_resolved ? (
                          <span className="inline-flex items-center gap-1 text-green-600 text-[11px] font-semibold">
                            <CheckCircle size={13} /> Resolved
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-red-600 text-[11px] font-semibold">
                            <XCircle size={13} /> Unresolved
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="bg-gray-50 dark:bg-gray-900/40 p-2.5 rounded-lg border border-gray-100 dark:border-gray-700/50 text-xs text-gray-700 dark:text-gray-300 break-words whitespace-normal leading-relaxed">
                      {alert.message}
                    </div>

                    <div className="flex justify-between items-center gap-2 pt-1">
                      <div className="text-[11px] text-gray-500 min-w-0 break-words">
                        {new Date(alert.created_at).toLocaleDateString()} •{' '}
                        {formatDistanceToNow(new Date(alert.created_at), { addSuffix: true })}
                      </div>
                      <button
                        type="button"
                        onClick={() => setSelectedAlert(alert)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-blue-50 dark:bg-blue-900/30 text-blue-700 dark:text-blue-300 text-xs font-semibold shrink-0"
                      >
                        <Eye size={13} />
                        View Details
                      </button>
                    </div>
                  </div>
                ))}
              </div>

              {/* Pagination (max 10 records per page) */}
              {totalCount > 0 && (
                <div className="bg-gray-50 dark:bg-gray-800/50 px-4 py-3 flex items-center justify-between border-t border-gray-200 dark:border-gray-700 max-md:flex-col max-md:gap-2.5 max-md:bg-transparent max-md:border-none">
                  <span className="text-xs text-gray-600 dark:text-gray-400">
                    Showing {(currentPage - 1) * ITEMS_PER_PAGE + 1} to{' '}
                    {Math.min(currentPage * ITEMS_PER_PAGE, totalCount)} of {totalCount}
                  </span>
                  <div className="flex items-center gap-2 max-md:w-full">
                    <button
                      type="button"
                      onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                      disabled={currentPage <= 1}
                      className="px-3 py-1.5 max-md:flex-1 rounded-lg bg-gray-200 dark:bg-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-300 dark:hover:bg-gray-600 disabled:opacity-50 disabled:cursor-not-allowed transition-colors font-semibold text-xs"
                    >
                      Previous
                    </button>
                    <span className="text-xs font-semibold text-gray-600 dark:text-gray-300 px-2 whitespace-nowrap">
                      Page {currentPage} of {totalPages}
                    </span>
                    <button
                      type="button"
                      onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                      disabled={currentPage >= totalPages}
                      className="px-3 py-1.5 max-md:flex-1 rounded-lg bg-gray-200 dark:bg-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-300 dark:hover:bg-gray-600 disabled:opacity-50 disabled:cursor-not-allowed transition-colors font-semibold text-xs"
                    >
                      Next
                    </button>
                  </div>
                </div>
              )}
            </Card>
          ) : (
            <EmptyState
              title="No security alerts found"
              description="All is secure! No alerts match your current filters."
            />
          )}
        </div>
      </div>

      {/* View Full Message / Alert Details Modal (outside-click dismissible, no IP addresses) */}
      <Modal
        isOpen={Boolean(selectedAlert)}
        onClose={() => setSelectedAlert(null)}
        title={selectedAlert ? formatAlertType(selectedAlert.alert_type) : 'Alert Details'}
        subtitle={
          selectedAlert
            ? `Severity: ${String(selectedAlert.severity || '').toUpperCase()} • ${new Date(selectedAlert.created_at).toLocaleString()}`
            : undefined
        }
        icon={<Shield size={22} className="text-red-600" />}
        size="lg"
      >
        {selectedAlert && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={getSeverityColor(selectedAlert.severity)}>
                {String(selectedAlert.severity || '').charAt(0).toUpperCase() +
                  String(selectedAlert.severity || '').slice(1)}
              </Badge>
              <Badge variant={selectedAlert.is_resolved ? 'success' : 'error'}>
                {selectedAlert.is_resolved ? 'Resolved' : 'Unresolved'}
              </Badge>
              {selectedAlert.employee_name && selectedAlert.employee_name !== 'Unknown' && (
                <Badge variant="default">Employee: {selectedAlert.employee_name}</Badge>
              )}
            </div>

            <div>
              <h4 className="text-xs font-bold uppercase tracking-wider text-gray-500 dark:text-gray-400 mb-1.5">
                Full Message
              </h4>
              <div className="p-3.5 rounded-xl bg-gray-50 dark:bg-gray-800/60 border border-gray-200 dark:border-gray-700 text-sm text-gray-800 dark:text-gray-200 break-words whitespace-pre-wrap leading-relaxed">
                {selectedAlert.message || 'No message recorded.'}
              </div>
            </div>

            {Object.keys(selectedDetails).length > 0 && (
              <div>
                <h4 className="text-xs font-bold uppercase tracking-wider text-gray-500 dark:text-gray-400 mb-1.5">
                  Additional Details
                </h4>
                <div className="divide-y divide-gray-100 dark:divide-gray-800 rounded-xl border border-gray-200 dark:border-gray-700 overflow-hidden">
                  {Object.entries(selectedDetails).map(([key, value]) => (
                    <div
                      key={key}
                      className="flex flex-col sm:flex-row sm:items-start gap-1 sm:gap-3 px-3.5 py-2.5 bg-white dark:bg-gray-900/40 text-xs"
                    >
                      <span className="font-semibold text-gray-500 dark:text-gray-400 sm:w-40 shrink-0">
                        {formatDetailLabel(key)}
                      </span>
                      <span className="text-gray-800 dark:text-gray-200 break-words whitespace-pre-wrap min-w-0">
                        {typeof value === 'object' && value !== null
                          ? JSON.stringify(value, null, 2)
                          : String(value ?? '—')}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="flex justify-end pt-2">
              <button
                type="button"
                onClick={() => setSelectedAlert(null)}
                className="px-4 py-2 rounded-xl bg-gray-900 dark:bg-gray-700 text-white text-sm font-semibold hover:bg-gray-800 dark:hover:bg-gray-600 transition-colors"
              >
                Close
              </button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
};
