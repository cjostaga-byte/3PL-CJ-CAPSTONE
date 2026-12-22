import { useState, useMemo } from 'react';
import { Card, Badge, EmptyState } from '@/components/common';
import { SkeletonTable } from '@/components/Skeleton';
import { Activity, Filter, Search, Clock, User, FileText, MapPin } from 'lucide-react';
import { useGetActivityLogs } from '@/hooks/useQueries';
import { normalizeApiResponse } from '@/utils/apiResponseHandler';
import { formatDistanceToNow } from 'date-fns';
import { Sidebar } from '@/components/Sidebar';
import AdminMobileProfile from '@/components/AdminMobileProfile';

export const ActivityLogsPage = () => {
  const [searchTerm, setSearchTerm] = useState('');
  const [actionFilter, setActionFilter] = useState('');
  const [roleFilter, setRoleFilter] = useState('');
  const [currentPage, setCurrentPage] = useState(1);
  const itemsPerPage = 10;
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const queryParams = useMemo(() => {
    const p: Record<string, any> = { page: currentPage, page_size: itemsPerPage };
    if (actionFilter) p.action = actionFilter;
    if (roleFilter) p.role = roleFilter;
    return p;
  }, [currentPage, actionFilter, roleFilter]);
  const { data, isLoading } = useGetActivityLogs(queryParams);
  const activityLogs = normalizeApiResponse(data) || [];
  const serverCount = typeof data?.count === 'number' ? data.count : null;

  // Filter activities (client-side search refinement on current page)
  const filteredLogs = useMemo(() => {
    return activityLogs.filter((log: any) => {
      const matchesSearch =
        !searchTerm ||
        log.details?.toLowerCase().includes(searchTerm.toLowerCase()) ||
        log.employee_name?.toLowerCase().includes(searchTerm.toLowerCase()) ||
        log.user?.username?.toLowerCase().includes(searchTerm.toLowerCase()) ||
        log.employee?.full_name?.toLowerCase().includes(searchTerm.toLowerCase());

      const matchesAction = !actionFilter || log.action === actionFilter;
      const matchesRole = !roleFilter || log.role === roleFilter;

      return matchesSearch && matchesAction && matchesRole;
    });
  }, [activityLogs, searchTerm, actionFilter, roleFilter]);

  // Pagination (10 records per page)
  const totalCount = serverCount ?? filteredLogs.length;
  const totalPages = Math.max(1, Math.ceil(totalCount / itemsPerPage));
  const paginatedLogs = serverCount !== null ? filteredLogs : filteredLogs.slice((currentPage - 1) * itemsPerPage, currentPage * itemsPerPage);

  const uniqueActions = useMemo(() => {
    const actions = new Set(activityLogs.map((log: any) => log.action));
    return Array.from(actions).sort();
  }, [activityLogs]);

  const uniqueRoles = useMemo(() => {
    const roles = new Set(activityLogs.map((log: any) => log.role));
    return Array.from(roles).sort();
  }, [activityLogs]);

  const getActionColor = (action: string): string => {
    const actionColors: Record<string, string> = {
      'login': 'success',
      'logout': 'warning',
      'failed_login': 'error',
      'create_employee': 'info',
      'update_employee': 'warning',
      'delete_employee': 'error',
      'approve_request': 'success',
      'reject_request': 'error',
      'clock_in': 'success',
      'clock_out': 'warning',
      'reset_password': 'warning',
      'blacklist': 'error',
      'employee_deleted': 'error',
      'toggle_edit_permission': 'warning',
      'submit_edit_request': 'info',
      'submit_leave_request': 'info',
      'bulk_toggle_login': 'warning',
      'approve_payslip': 'success',
      'update_payslip': 'warning',
    };
    return actionColors[action] || 'default';
  };

  const formatAction = (action: string): string => {
    return action
      .split('_')
      .map(word => word.charAt(0).toUpperCase() + word.slice(1))
      .join(' ');
  };

  if (isLoading) {
  return (
    <div className="min-h-screen bg-gray-50 dark:bg-dark-bg">
      <Sidebar
        open={sidebarOpen}
        onToggle={() => setSidebarOpen(!sidebarOpen)}
      />

      <div className="p-4 lg:p-6 lg:ml-64 min-h-screen space-y-4">
        <SkeletonTable rows={8} cols={5} />
      </div>
    </div>
  );
}

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-dark-bg">
      {/* DESKTOP SIDEBAR ONLY */}
      <div className="hidden lg:block">
        <Sidebar
          open={sidebarOpen}
          onToggle={() => setSidebarOpen(!sidebarOpen)}
        />
      </div>

      <div className="lg:ml-64">
        <AdminMobileProfile />

        <div className="p-4 lg:p-6 space-y-6 pb-32 lg:pb-6 max-md:p-3 max-md:space-y-4 max-md:pb-32">

      {/* Header */}
      <div className="hidden md:flex items-center gap-3">
        <div className="p-3 max-md:p-2 bg-blue-100 dark:bg-blue-900/30 rounded-lg">
          <Activity size={28} className="text-blue-600 dark:text-blue-400 max-md:w-6 max-md:h-6" />
        </div>
        <div>
          <h1 className="text-3xl max-md:text-2xl font-bold">Activity Logs</h1>
          <p className="text-gray-600 dark:text-gray-400 text-sm max-md:text-xs">
            Track all user activities and system events
          </p>
        </div>
        
      </div>

      {/* Stats */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4 max-md:gap-3">
        <Card className="p-4 max-md:p-3">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-gray-600 dark:text-gray-400 text-sm max-md:text-xs">Total Activities</p>
              <p className="text-3xl max-md:text-2xl font-bold text-blue-600">{filteredLogs.length}</p>
            </div>
            <Activity size={40} className="text-blue-100 dark:text-blue-900/30 max-md:w-8 max-md:h-8" />
          </div>
        </Card>

        <Card className="p-4 max-md:p-3">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-gray-600 dark:text-gray-400 text-sm max-md:text-xs">Unique Actions</p>
              <p className="text-3xl max-md:text-2xl font-bold text-green-600">{uniqueActions.length}</p>
            </div>
            <FileText size={40} className="text-green-100 dark:text-green-900/30 max-md:w-8 max-md:h-8" />
          </div>
        </Card>

        <Card className="p-4 max-md:p-3">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-gray-600 dark:text-gray-400 text-sm max-md:text-xs">Active Roles</p>
              <p className="text-3xl max-md:text-2xl font-bold text-purple-600">{uniqueRoles.length}</p>
            </div>
            <User size={40} className="text-purple-100 dark:text-purple-900/30 max-md:w-8 max-md:h-8" />
          </div>
        </Card>
      </div>

      {/* Filters */}
      <Card className="p-4 max-md:p-3 space-y-4 max-md:space-y-3">
        <div className="flex items-center gap-2 mb-4 max-md:mb-2">
          <Filter size={20} className="text-gray-600 dark:text-gray-400 max-md:w-4 max-md:h-4" />
          <h3 className="font-semibold text-lg max-md:text-base">Filters</h3>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 max-md:gap-3">
          {/* Search */}
          <div className="relative">
            <Search size={16} className="absolute left-3 top-3 text-gray-400" />
            <input
              type="text"
              placeholder="Search by details, user, or employee..."
              value={searchTerm}
              onChange={(e) => {
                setSearchTerm(e.target.value);
                setCurrentPage(1);
              }}
              className="input-field !pl-10 w-full py-2"
            />
          </div>

          {/* Action Filter */}
          <select
            value={actionFilter}
            onChange={(e) => {
              setActionFilter(e.target.value);
              setCurrentPage(1);
            }}
            title="Filter by action"
            className="input-field"
          >
            <option value="">All Actions</option>
            {uniqueActions.map((action) => (
              <option key={action} value={action}>
                {formatAction(action)}
              </option>
            ))}
          </select>

          {/* Role Filter */}
          <select
            value={roleFilter}
            onChange={(e) => {
              setRoleFilter(e.target.value);
              setCurrentPage(1);
            }}
            title="Filter by role"
            className="input-field"
          >
            <option value="">All Roles</option>
            {uniqueRoles.map((role) => (
              <option key={role} value={role}>
                {role}
              </option>
            ))}
          </select>
        </div>
      </Card>

      {/* Activity Logs Table */}
      {paginatedLogs.length > 0 ? (
        <Card className="overflow-hidden max-md:p-0 max-md:bg-transparent max-md:border-none max-md:shadow-none">
          <div className="overflow-x-auto max-md:hidden">
            <table className="w-full">
              <thead className="bg-gray-900 dark:bg-gray-950 text-white sticky top-0">
                <tr>
                  <th className="px-6 py-4 text-left text-sm font-semibold">Timestamp</th>
                  <th className="px-6 py-4 text-left text-sm font-semibold">User</th>
                  <th className="px-6 py-4 text-left text-sm font-semibold">Role</th>
                  <th className="px-6 py-4 text-left text-sm font-semibold">Action</th>
                  <th className="px-6 py-4 text-left text-sm font-semibold">Details</th>
                  <th className="px-6 py-4 text-left text-sm font-semibold">Location</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200 dark:divide-gray-700">
                {paginatedLogs.map((log: any) => (
                  <tr
                    key={log.id}
                    className="hover:bg-gray-50 dark:hover:bg-gray-800/50 transition-colors"
                  >
                    <td className="px-6 py-4 text-sm text-gray-700 dark:text-gray-300">
                      <div className="flex items-center gap-2">
                        <Clock size={16} className="text-gray-400 flex-shrink-0" />
                        <span>
                          {new Date(log.created_at).toLocaleString()}
                          <br />
                          <span className="text-xs text-gray-500">
                            {formatDistanceToNow(new Date(log.created_at), { addSuffix: true })}
                          </span>
                        </span>
                      </div>
                    </td>
                    <td className="px-6 py-4 text-sm font-medium text-gray-900 dark:text-white">
                      {log.employee_name || log.username || log.user?.username || 'System'}
                    </td>
                    <td className="px-6 py-4 text-sm">
                      <Badge
                        variant={
                          log.role === 'Admin'
                            ? 'error'
                            : log.role === 'HR'
                            ? 'warning'
                            : 'success'
                        }
                      >
                        {log.role}
                      </Badge>
                    </td>
                    <td className="px-6 py-4 text-sm">
                      <Badge variant={getActionColor(log.action)}>
                        {formatAction(log.action)}
                      </Badge>
                    </td>
                    <td className="px-6 py-4 text-sm text-gray-700 dark:text-gray-300">
                      <span className="break-words whitespace-normal block max-w-xs">
                        {log.details}
                      </span>
                    </td>
                    <td className="px-6 py-4 text-sm text-gray-600 dark:text-gray-400">
                      <span className="inline-flex items-center gap-1.5 break-words">
                        <MapPin size={14} className="text-red-500 shrink-0" />
                        <span>{log.location || 'Unknown Location'}</span>
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* MOBILE CARDS */}
          <div className="hidden max-md:flex flex-col gap-3">
            {paginatedLogs.map((log: any) => (
              <div key={log.id} className="bg-white dark:bg-gray-800 p-4 rounded-xl border border-gray-100 dark:border-gray-700 shadow-sm flex flex-col gap-3">
                <div className="flex justify-between items-start gap-2">
                  <div className="flex flex-col gap-1 min-w-0">
                    <span className="text-xs font-bold text-gray-900 dark:text-white truncate">
                      {log.employee_name || log.username || log.user?.username || 'System'}
                    </span>
                    <Badge variant={log.role === 'Admin' ? 'error' : log.role === 'HR' ? 'warning' : 'success'} className="w-fit text-[10px]">
                      {log.role}
                    </Badge>
                  </div>
                  <div className="text-right flex flex-col items-end gap-1">
                    <span className="text-[10px] text-gray-500 whitespace-nowrap">
                      {new Date(log.created_at).toLocaleDateString()} {new Date(log.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                    </span>
                    <Badge variant={getActionColor(log.action)} className="text-[10px]">
                      {formatAction(log.action)}
                    </Badge>
                  </div>
                </div>
                
                <div className="bg-gray-50 dark:bg-gray-800/50 p-2.5 rounded-lg border border-gray-100 dark:border-gray-700/50 text-sm text-gray-700 dark:text-gray-300 break-words">
                  {log.details}
                </div>
                
                <div className="flex justify-between items-center text-[10px] text-gray-500 border-t border-gray-50 dark:border-gray-700/50 pt-2 mt-1 gap-2">
                  <span className="inline-flex items-center gap-1 min-w-0 truncate">
                    <MapPin size={11} className="text-red-500 shrink-0" />
                    <span className="truncate">{log.location || 'Unknown Location'}</span>
                  </span>
                  <span className="shrink-0">{formatDistanceToNow(new Date(log.created_at), { addSuffix: true })}</span>
                </div>
              </div>
            ))}
          </div>

          {/* Pagination */}
          {totalPages > 1 && (
            <div className="bg-gray-50 dark:bg-gray-800/50 px-6 py-4 max-md:px-3 max-md:py-3 flex items-center justify-between border-t border-gray-200 dark:border-gray-700 max-md:flex-col max-md:gap-3 max-md:bg-transparent max-md:border-none">
              <span className="text-sm max-md:text-xs text-gray-600 dark:text-gray-400">
                Showing {totalCount === 0 ? 0 : (currentPage - 1) * itemsPerPage + 1} to{' '}
                {Math.min(currentPage * itemsPerPage, totalCount)} of {totalCount}
              </span>
              <div className="flex gap-2 max-md:w-full">
                <button
                  onClick={() => setCurrentPage(Math.max(1, currentPage - 1))}
                  disabled={currentPage === 1}
                  className="px-4 py-2 max-md:flex-1 max-md:py-2 rounded bg-gray-200 dark:bg-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-300 dark:hover:bg-gray-600 disabled:opacity-50 disabled:cursor-not-allowed transition-colors font-semibold max-md:text-sm"
                >
                  Previous
                </button>
                <span className="text-sm font-medium text-gray-600 dark:text-gray-400 flex items-center px-3 py-2 max-md:px-1">
                  {currentPage} / {totalPages}
                </span>
                <button
                  onClick={() => setCurrentPage(Math.min(totalPages, currentPage + 1))}
                  disabled={currentPage === totalPages}
                  className="px-4 py-2 max-md:flex-1 max-md:py-2 rounded bg-gray-200 dark:bg-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-300 dark:hover:bg-gray-600 disabled:opacity-50 disabled:cursor-not-allowed transition-colors font-semibold max-md:text-sm"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </Card>
      ) : (
        <EmptyState
          title="No activity logs found"
          description="Try adjusting your filters or check back later for new activities"
        />
      )}
       </div>


      </div>
    </div>
  );
};