import React, { useState, useMemo } from 'react';
import { Sidebar } from '@/components/Sidebar';
import AdminMobileProfile from '@/components/AdminMobileProfile';
import { SkeletonModelDetail } from '@/components/Skeleton';
import { useGetPredictionsOverview } from '@/hooks/useQueries';
import { predictionsAPI } from '@/api/apiService';
import { useQueryClient } from '@tanstack/react-query';
import { QUERY_KEYS } from '@/constants/api';
import {
  Search,
  RefreshCw,
  X,
  AlertCircle,
  CheckCircle2,
  TrendingUp,
  ExternalLink,
  Loader2,
} from 'lucide-react';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Cell,
  Legend,
} from 'recharts';

type TabKey = 'attrition' | 'leave' | 'workforce';

const BRAND_ACCENT = '#8B0000';

const formatSignedGap = (gap: number): string => {
  if (gap > 0) return `+${gap}`;
  return `${gap}`;
};

export const PredictionsPage: React.FC = () => {
  const queryClient = useQueryClient();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<TabKey>('attrition');
  const [horizonDays, setHorizonDays] = useState<number>(14);
  const [isRefreshing, setIsRefreshing] = useState(false);

  // Attrition filters & on-demand predictions (only predicted when Predict button is clicked)
  const [searchTerm, setSearchTerm] = useState<string>('');
  const [selectedHubFilter, setSelectedHubFilter] = useState<string>('all');
  const [selectedRiskFilter, setSelectedRiskFilter] = useState<string>('all');
  const [predictedById, setPredictedById] = useState<Record<number, any>>({});
  const [predictingEmployeeId, setPredictingEmployeeId] = useState<number | null>(null);
  const [predictError, setPredictError] = useState<string | null>(null);
  const [selectedEmployeeModal, setSelectedEmployeeModal] = useState<any | null>(null);
  const [currentPage, setCurrentPage] = useState<number>(1);

  // Staffing hub filter
  const [hubStatusFilter, setHubStatusFilter] = useState<'all' | 'shortage' | 'balanced'>('all');

  const { data: overviewData, isLoading, isError, refetch, isFetching } = useGetPredictionsOverview(horizonDays);

  const handleForceRefresh = async () => {
    setIsRefreshing(true);
    setPredictError(null);
    try {
      const fresh = await predictionsAPI.getOverview(horizonDays, true);
      // Preserve only employees that the user already explicitly predicted
      const predictedIds = Object.keys(predictedById).map(Number);
      if (predictedIds.length > 0 && fresh?.attrition) {
        const refreshedResults = await Promise.all(
          predictedIds.map((id) => predictionsAPI.predictEmployee(id).catch(() => null))
        );
        const nextMap: Record<number, any> = {};
        refreshedResults.forEach((pred) => {
          if (pred && pred.employee_id != null) {
            nextMap[Number(pred.employee_id)] = pred;
          }
        });
        setPredictedById(nextMap);
        const predsList = Object.values(nextMap);
        fresh.attrition.employee_predictions = predsList;
        fresh.attrition.total_analyzed = predsList.length;
        fresh.attrition.high_risk_count = predsList.filter((e: any) => e.risk_level === 'High').length;
        fresh.attrition.medium_risk_count = predsList.filter((e: any) => e.risk_level === 'Medium').length;
        fresh.attrition.low_risk_count = predsList.filter((e: any) => e.risk_level === 'Low').length;
      }
      queryClient.setQueryData(QUERY_KEYS.PREDICTIONS_OVERVIEW(horizonDays), fresh);
    } catch {
      await refetch();
    } finally {
      setIsRefreshing(false);
    }
  };

  const handlePredictEmployee = async (emp: any) => {
    const empId = Number(emp.employee_id);
    setPredictingEmployeeId(empId);
    setPredictError(null);
    try {
      const prediction = await predictionsAPI.predictEmployee(empId);
      setPredictedById((prev) => {
        const next = { ...prev, [empId]: prediction };
        const predsList = Object.values(next);
        queryClient.setQueryData(QUERY_KEYS.PREDICTIONS_OVERVIEW(horizonDays), (oldData: any) => {
          if (!oldData?.attrition) return oldData;
          return {
            ...oldData,
            attrition: {
              ...oldData.attrition,
              employee_predictions: predsList,
              total_analyzed: predsList.length,
              high_risk_count: predsList.filter((e: any) => e.risk_level === 'High').length,
              medium_risk_count: predsList.filter((e: any) => e.risk_level === 'Medium').length,
              low_risk_count: predsList.filter((e: any) => e.risk_level === 'Low').length,
            },
          };
        });
        return next;
      });
      setSelectedEmployeeModal(prediction);
    } catch (err: any) {
      setPredictError(err?.response?.data?.error || 'Unable to predict this employee right now.');
    } finally {
      setPredictingEmployeeId(null);
    }
  };

  const attrition = overviewData?.attrition;
  const leaveDemand = overviewData?.leave_demand;
  const staffingRisk = overviewData?.staffing_risk;

  // Unpredicted active employee roster (Name & Hub only until Predict is clicked)
  const activeRoster = useMemo(() => {
    if (Array.isArray(attrition?.active_employees) && attrition.active_employees.length > 0) {
      return attrition.active_employees;
    }
    return attrition?.employee_predictions || [];
  }, [attrition]);

  // Only employees whose Predict button was clicked
  const predictedEmployeesList = useMemo(() => {
    return Object.values(predictedById).sort(
      (a: any, b: any) => Number(b.resignation_probability_pct || 0) - Number(a.resignation_probability_pct || 0)
    );
  }, [predictedById]);

  const predictedCounts = useMemo(() => {
    const high = predictedEmployeesList.filter((e: any) => e.risk_level === 'High').length;
    const medium = predictedEmployeesList.filter((e: any) => e.risk_level === 'Medium').length;
    const low = predictedEmployeesList.filter((e: any) => e.risk_level === 'Low').length;
    return {
      total: predictedEmployeesList.length,
      high,
      medium,
      low,
    };
  }, [predictedEmployeesList]);

  // Filtered active employees
  const filteredEmployees = useMemo(() => {
    const term = searchTerm.trim().toLowerCase();
    return activeRoster.filter((emp: any) => {
      const matchSearch =
        !term ||
        (emp.name || '').toLowerCase().includes(term) ||
        (emp.hub || '').toLowerCase().includes(term);
      const matchHub = selectedHubFilter === 'all' || emp.hub === selectedHubFilter;
      const pred = predictedById[Number(emp.employee_id)];
      const matchRisk =
        selectedRiskFilter === 'all' ||
        (pred && (pred.risk_level || '').toLowerCase() === selectedRiskFilter.toLowerCase());
      return matchSearch && matchHub && matchRisk;
    });
  }, [activeRoster, predictedById, searchTerm, selectedHubFilter, selectedRiskFilter]);

  React.useEffect(() => {
    setCurrentPage(1);
  }, [searchTerm, selectedHubFilter, selectedRiskFilter]);

  const pageSize = 10;
  const totalPages = Math.max(1, Math.ceil(filteredEmployees.length / pageSize));
  const paginatedEmployees = useMemo(() => {
    const start = (currentPage - 1) * pageSize;
    return filteredEmployees.slice(start, start + pageSize);
  }, [filteredEmployees, currentPage, pageSize]);

  // Unique hubs list
  const uniqueHubs = useMemo(() => {
    const hubs = new Set<string>();
    activeRoster.forEach((emp: any) => {
      if (emp.hub) hubs.add(emp.hub);
    });
    return Array.from(hubs).sort();
  }, [activeRoster]);

  // Top Turnover Drivers chart data
  const featureImportanceData = useMemo(() => {
    if (!attrition?.global_feature_importance) return [];
    return attrition.global_feature_importance.slice(0, 6).map((item: any) => ({
      label: item.label || item.feature || item.key,
      importance: Number(item.importance ?? item.importance_pct ?? 0),
    }));
  }, [attrition]);

  // Hub-level at-risk concentration chart data (ONLY from predicted/clicked employees)
  const hubRiskConcentration = useMemo(() => {
    const counts: Record<string, { hub: string; high: number; medium: number; totalFlagged: number }> = {};
    predictedEmployeesList.forEach((emp: any) => {
      if (emp.risk_level === 'High' || emp.risk_level === 'Medium') {
        const h = emp.hub || 'Unassigned';
        if (!counts[h]) counts[h] = { hub: h, high: 0, medium: 0, totalFlagged: 0 };
        if (emp.risk_level === 'High') counts[h].high += 1;
        else counts[h].medium += 1;
        counts[h].totalFlagged += 1;
      }
    });
    return Object.values(counts)
      .sort((a, b) => b.totalFlagged - a.totalFlagged)
      .slice(0, 8);
  }, [predictedEmployeesList]);

  // Leave demand chart series
  const dailyForecastData = useMemo(() => {
    if (!leaveDemand?.daily_forecasts) return [];
    return leaveDemand.daily_forecasts.map((d: any) => ({
      ...d,
      expected_leaves: Number(d.expected_leaves ?? d.predicted_leave_count ?? 0),
    }));
  }, [leaveDemand]);

  const hubLeaveData = useMemo(() => {
    if (!leaveDemand?.hub_leave_demand) return [];
    return [...leaveDemand.hub_leave_demand]
      .map((h: any) => ({
        ...h,
        hub_name: h.hub_name || h.hub || 'Delivery Center',
        predicted_leaves: Number(h.predicted_leaves ?? h.expected_leaves ?? 0),
      }))
      .sort((a, b) => b.predicted_leaves - a.predicted_leaves);
  }, [leaveDemand]);

  const roleLeaveData = useMemo(() => {
    if (!leaveDemand?.role_leave_demand) return [];
    return leaveDemand.role_leave_demand.map((r: any) => ({
      ...r,
      predicted_leaves: Number(r.predicted_leaves ?? r.expected_leaves ?? 0),
    }));
  }, [leaveDemand]);

  const peakDay = useMemo(() => {
    if (!dailyForecastData.length) return null;
    return [...dailyForecastData].sort((a, b) => b.expected_leaves - a.expected_leaves)[0];
  }, [dailyForecastData]);

  // Filtered hub coverage rows
  const filteredHubRecords = useMemo(() => {
    if (!staffingRisk?.hub_records) return [];
    return staffingRisk.hub_records.filter((r: any) => {
      if (hubStatusFilter === 'shortage') return Number(r.staffing_gap) < 0;
      if (hubStatusFilter === 'balanced') return Number(r.staffing_gap) >= 0;
      return true;
    });
  }, [staffingRisk, hubStatusFilter]);

  const hubChartData = useMemo(() => {
    if (!staffingRisk?.hub_records) return [];
    return staffingRisk.hub_records.map((r: any) => ({
      hub_name: r.hub_name || r.hub,
      available: Number(r.estimated_available ?? 0),
      required: Number(r.required_workers ?? 0),
    }));
  }, [staffingRisk]);

  // Plain-English insights computed ONLY from employees predicted so far
  const attritionInsights: string[] = useMemo(() => {
    const totalStaff = activeRoster.length;
    if (totalStaff === 0) return ['No active staff records available for evaluation.'];
    if (predictedCounts.total === 0) {
      return [
        `${totalStaff} active employees loaded. Click Predict on an employee in the table below to run Linear Regression and Random Forest prediction for that employee.`,
      ];
    }
    const lines = [
      `Predicted ${predictedCounts.total} of ${totalStaff} active employees so far: ${predictedCounts.high} High Risk, ${predictedCounts.medium} Medium Watchlist, and ${predictedCounts.low} Low Risk.`,
    ];
    if (Array.isArray(attrition?.insights) && attrition.insights.length > 1) {
      lines.push(attrition.insights[1]);
    }
    return lines;
  }, [activeRoster.length, predictedCounts, attrition]);

  const leaveInsights: string[] = useMemo(() => {
    if (Array.isArray(leaveDemand?.insights) && leaveDemand.insights.length > 0) {
      return leaveDemand.insights;
    }
    if (!leaveDemand) return [];
    const total = Number(leaveDemand.predicted_leave_requests ?? leaveDemand.total_predicted_leaves ?? 0);
    const days = Number(leaveDemand.days_ahead || horizonDays);
    return [
      `Projected ${total} leave requests over the next ${days} days (about ${(total / Math.max(1, days)).toFixed(1)} requests per day).`,
    ];
  }, [leaveDemand, horizonDays]);

  const staffingInsights: string[] = useMemo(() => {
    if (Array.isArray(staffingRisk?.insights) && staffingRisk.insights.length > 0) {
      return staffingRisk.insights;
    }
    if (!staffingRisk) return [];
    const gap = Number(staffingRisk.total_staffing_gap ?? 0);
    const avail = Number(staffingRisk.total_estimated_available ?? 0);
    const req = Number(staffingRisk.total_required_workers ?? 0);
    return [
      gap < 0
        ? `Projected network shortfall of ${Math.abs(gap)} staff (${avail} estimated available vs. ${req} required across hubs).`
        : `Projected network staffing meets demand with ${avail} available vs. ${req} required (+${gap} buffer).`,
    ];
  }, [staffingRisk]);

  const activeBusy = isFetching || isRefreshing;

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100 font-sans">
      <Sidebar open={sidebarOpen} onToggle={() => setSidebarOpen(!sidebarOpen)} />

      <div className="lg:ml-64 flex flex-col min-h-screen">
        <AdminMobileProfile />

        {/* Desktop Header */}
        <header className="hidden md:flex bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 px-6 lg:px-8 py-4 items-center justify-between gap-4">
          <div>
            <h1 className="text-xl lg:text-2xl font-bold text-slate-900 dark:text-white tracking-tight">
              Workforce Predictions
            </h1>
            <p className="text-xs sm:text-sm text-slate-500 dark:text-slate-400 mt-0.5">
              Resignation risk, upcoming leave demand, and hub staffing coverage
            </p>
          </div>

          <button
            onClick={handleForceRefresh}
            disabled={activeBusy}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700 text-xs font-medium text-slate-700 dark:text-slate-200 transition-colors disabled:opacity-50"
            title="Recompute latest predictions"
          >
            <RefreshCw size={14} className={activeBusy ? 'animate-spin' : ''} />
            <span>{activeBusy ? 'Updating...' : 'Refresh'}</span>
          </button>
        </header>

        {/* Clean Tab Bar & Horizon Selector */}
        <div className="sticky top-0 z-20 bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 px-4 sm:px-6 lg:px-8">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <nav className="flex items-center gap-6 overflow-x-auto no-scrollbar" aria-label="Prediction sections">
              {(
                [
                  { id: 'attrition', label: 'Resignation Risk' },
                  { id: 'leave', label: 'Leave Demand' },
                  { id: 'workforce', label: 'Hub Staffing Coverage' },
                ] as { id: TabKey; label: string }[]
              ).map((tab) => {
                const isActive = activeTab === tab.id;
                return (
                  <button
                    key={tab.id}
                    onClick={() => setActiveTab(tab.id)}
                    className={`shrink-0 py-3.5 text-sm font-medium border-b-2 transition-colors whitespace-nowrap ${
                      isActive
                        ? 'border-[#8B0000] text-slate-900 dark:text-white font-semibold'
                        : 'border-transparent text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200'
                    }`}
                  >
                    {tab.label}
                  </button>
                );
              })}
            </nav>

            {(activeTab === 'leave' || activeTab === 'workforce') && (
              <div className="flex items-center gap-2 py-2 sm:py-0 shrink-0">
                <span className="text-xs text-slate-500 dark:text-slate-400">Forecast period:</span>
                <div className="inline-flex rounded-md border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 p-0.5">
                  {[7, 14, 30].map((d) => (
                    <button
                      key={d}
                      onClick={() => setHorizonDays(d)}
                      className={`px-2.5 py-1 text-xs font-medium rounded transition-colors ${
                        horizonDays === d
                          ? 'bg-white dark:bg-slate-800 text-slate-900 dark:text-white shadow-xs border-b-2 border-[#8B0000]'
                          : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200'
                      }`}
                    >
                      {d} Days
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Full-width Responsive Content */}
        <main className="flex-1 w-full max-w-none px-4 sm:px-6 lg:px-8 py-5 sm:py-6 space-y-5 pb-28 lg:pb-10">
          {isLoading ? (
            <SkeletonModelDetail />
          ) : isError ? (
            <div className="p-8 text-center bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl space-y-3">
              <AlertCircle className="mx-auto text-slate-500" size={32} />
              <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                Unable to load workforce predictions
              </h2>
              <p className="text-xs sm:text-sm text-slate-500 dark:text-slate-400 max-w-md mx-auto">
                Could not reach the backend prediction service. Please check your connection and try again.
              </p>
              <button
                onClick={handleForceRefresh}
                className="px-4 py-2 bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 rounded-lg text-xs font-medium hover:opacity-90 transition"
              >
                Retry
              </button>
            </div>
          ) : (
            <>
              {/* ======================================================== */}
              {/* TAB 1: RESIGNATION RISK */}
              {/* ======================================================== */}
              {activeTab === 'attrition' && attrition && (
                <div className="space-y-5">
                  {/* KPI Cards */}
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                        Active Staff Roster
                      </div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                        {activeRoster.length}
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                        Available to predict individually
                      </div>
                    </div>

                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
                          Predicted Employees
                        </span>
                        <span className="w-2 h-2 rounded-full bg-slate-500" />
                      </div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                        {predictedCounts.total}
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                        Predicted only when Predict is clicked
                      </div>
                    </div>

                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
                          High Risk (Predicted)
                        </span>
                        <span className="w-2 h-2 rounded-full bg-[#8B0000]" title="High Priority" />
                      </div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                        {predictedCounts.high}
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                        {predictedCounts.total > 0
                          ? `${((predictedCounts.high / predictedCounts.total) * 100).toFixed(1)}% of predicted (≥60%)`
                          : 'Score ≥ 60%'}
                      </div>
                    </div>

                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
                          Medium / Low (Predicted)
                        </span>
                        <span className="w-2 h-2 rounded-full bg-emerald-600" />
                      </div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                        {predictedCounts.medium} / {predictedCounts.low}
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                        Watchlist (30%–59%) / Low (&lt;30%)
                      </div>
                    </div>
                  </div>

                  {/* Plain-English Key Takeaways */}
                  {attritionInsights.length > 0 && (
                    <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 border-l-[3px] border-l-[#8B0000] rounded-lg px-4 py-3.5 sm:px-5">
                      <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-2">
                        Key Takeaways
                      </h2>
                      <ul className="space-y-1.5 text-sm text-slate-700 dark:text-slate-300">
                        {attritionInsights.map((line, i) => (
                          <li key={i} className="flex items-start gap-2">
                            <span className="text-slate-400 mt-1.5 w-1.5 h-1.5 rounded-full bg-slate-400 shrink-0" />
                            <span>{line}</span>
                          </li>
                        ))}
                      </ul>
                    </section>
                  )}

                  {/* Charts Row: Top Drivers + Flagged Staff by Hub */}
                  <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
                    {/* Top Resignation Drivers */}
                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="mb-3">
                        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                          Top Turnover Factors
                        </h2>
                        <p className="text-xs text-slate-500 dark:text-slate-400">
                          Which employee metrics contribute most to resignation risk across your records
                        </p>
                      </div>

                      <div className="h-60">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart
                            layout="vertical"
                            data={featureImportanceData}
                            margin={{ top: 4, right: 20, left: 10, bottom: 4 }}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" opacity={0.4} horizontal={false} />
                            <XAxis
                              type="number"
                              tick={{ fontSize: 11, fill: '#64748B' }}
                              unit="%"
                              tickFormatter={(v) => `${Math.round(v)}`}
                            />
                            <YAxis
                              type="category"
                              dataKey="label"
                              tick={{ fontSize: 11, fill: '#475569' }}
                              width={150}
                            />
                            <Tooltip
                              formatter={(value: any) => [`${Number(value).toFixed(1)}% weight`, 'Influence']}
                              contentStyle={{ borderRadius: 8, fontSize: 12, borderColor: '#E2E8F0' }}
                            />
                            <Bar dataKey="importance" radius={[0, 4, 4, 0]} barSize={20}>
                              {featureImportanceData.map((_: any, index: number) => (
                                <Cell
                                  key={`drv-${index}`}
                                  fill={index === 0 ? BRAND_ACCENT : index === 1 ? '#475569' : '#94A3B8'}
                                />
                              ))}
                            </Bar>
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    </div>

                    {/* Hub Watchlist Concentration */}
                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="mb-3">
                        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                          At-Risk Staff by Delivery Hub
                        </h2>
                        <p className="text-xs text-slate-500 dark:text-slate-400">
                          Hubs with the highest number of High and Medium risk employees
                        </p>
                      </div>

                      {hubRiskConcentration.length === 0 ? (
                        <div className="h-60 flex items-center justify-center text-xs text-slate-500 text-center px-4">
                          {predictedCounts.total === 0
                            ? 'No employees predicted yet. Click Predict on an employee in the table below.'
                            : 'None of the predicted employees so far are flagged High or Medium risk.'}
                        </div>
                      ) : (
                        <div className="h-60">
                          <ResponsiveContainer width="100%" height="100%">
                            <BarChart
                              layout="vertical"
                              data={hubRiskConcentration}
                              margin={{ top: 4, right: 20, left: 10, bottom: 4 }}
                            >
                              <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" opacity={0.4} horizontal={false} />
                              <XAxis type="number" allowDecimals={false} tick={{ fontSize: 11, fill: '#64748B' }} />
                              <YAxis
                                type="category"
                                dataKey="hub"
                                tick={{ fontSize: 11, fill: '#475569' }}
                                width={165}
                                tickFormatter={(v: string) => (v.length > 24 ? `${v.slice(0, 22)}…` : v)}
                              />
                              <Tooltip
                                contentStyle={{ borderRadius: 8, fontSize: 12, borderColor: '#E2E8F0' }}
                              />
                              <Legend wrapperStyle={{ fontSize: 11 }} />
                              <Bar dataKey="high" stackId="a" fill={BRAND_ACCENT} name="High Risk" barSize={18} />
                              <Bar dataKey="medium" stackId="a" fill="#D97706" name="Medium Watchlist" radius={[0, 4, 4, 0]} barSize={18} />
                            </BarChart>
                          </ResponsiveContainer>
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Employee Risk Table (Name, Hub, Predict only — predicts on-demand when clicked) */}
                  <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg overflow-hidden">
                    <div className="p-4 sm:p-5 border-b border-slate-200 dark:border-slate-800 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
                      <div>
                        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                          Employee Resignation Risk List
                        </h2>
                        <p className="text-xs text-slate-500 dark:text-slate-400">
                          Click Predict on an employee to run Linear Regression and Random Forest prediction for that person
                        </p>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        <div className="relative flex-1 sm:flex-initial min-w-[200px]">
                          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                          <input
                            type="text"
                            placeholder="Search name or hub..."
                            value={searchTerm}
                            onChange={(e) => setSearchTerm(e.target.value)}
                            className="w-full pl-8 pr-3 py-1.5 text-xs rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100 focus:outline-none focus:ring-1 focus:ring-slate-400"
                          />
                        </div>

                        <select
                          value={selectedHubFilter}
                          onChange={(e) => setSelectedHubFilter(e.target.value)}
                          aria-label="Filter by Hub"
                          className="py-1.5 px-2.5 text-xs rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-slate-700 dark:text-slate-200 focus:outline-none"
                        >
                          <option value="all">All Hubs</option>
                          {uniqueHubs.map((h) => (
                            <option key={h} value={h}>
                              {h}
                            </option>
                          ))}
                        </select>

                        <select
                          value={selectedRiskFilter}
                          onChange={(e) => setSelectedRiskFilter(e.target.value)}
                          aria-label="Filter predicted employees by Risk Level"
                          className="py-1.5 px-2.5 text-xs rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-slate-700 dark:text-slate-200 focus:outline-none"
                        >
                          <option value="all">All Employees</option>
                          <option value="high">Predicted: High Risk</option>
                          <option value="medium">Predicted: Medium Risk</option>
                          <option value="low">Predicted: Low Risk</option>
                        </select>
                      </div>
                    </div>

                    {predictError && (
                      <div className="px-4 py-2.5 bg-red-50 dark:bg-red-950/30 border-b border-red-200 dark:border-red-900 text-xs text-red-700 dark:text-red-300 flex items-center justify-between">
                        <span>{predictError}</span>
                        <button
                          onClick={() => setPredictError(null)}
                          className="text-red-600 hover:underline ml-2"
                        >
                          Dismiss
                        </button>
                      </div>
                    )}

                    <div className="overflow-x-auto">
                      <table className="w-full text-xs sm:text-sm text-left">
                        <thead>
                          <tr className="bg-slate-50 dark:bg-slate-950/60 text-slate-500 dark:text-slate-400 text-xs font-medium border-b border-slate-200 dark:border-slate-800">
                            <th className="py-3 px-4">Name</th>
                            <th className="py-3 px-4">Hub</th>
                            <th className="py-3 px-4 text-right whitespace-nowrap">Predict</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                          {paginatedEmployees.length === 0 ? (
                            <tr>
                              <td colSpan={3} className="py-10 text-center text-sm text-slate-500">
                                No matching employees found.
                              </td>
                            </tr>
                          ) : (
                            paginatedEmployees.map((emp: any) => {
                              const empId = Number(emp.employee_id);
                              const pred = predictedById[empId];
                              const isPredicting = predictingEmployeeId === empId;
                              const isHigh = pred?.risk_level === 'High';
                              const isMed = pred?.risk_level === 'Medium';

                              return (
                                <tr
                                  key={empId}
                                  className="hover:bg-slate-50/80 dark:hover:bg-slate-800/40 transition-colors"
                                >
                                  <td className="py-3 px-4 font-medium text-slate-900 dark:text-white">
                                    {emp.name}
                                  </td>
                                  <td className="py-3 px-4 text-slate-700 dark:text-slate-300">
                                    {emp.hub || 'Unassigned'}
                                  </td>
                                  <td className="py-3 px-4 text-right whitespace-nowrap">
                                    <div className="inline-flex items-center justify-end gap-2">
                                      {pred && (
                                        <span
                                          className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-[11px] font-medium tabular-nums ${
                                            isHigh
                                              ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'
                                              : isMed
                                              ? 'bg-amber-50 text-amber-800 border border-amber-200 dark:bg-amber-950/40 dark:text-amber-300 dark:border-amber-800/60'
                                              : 'bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300'
                                          }`}
                                        >
                                          {isHigh && <span className="w-1.5 h-1.5 rounded-full bg-[#8B0000]" />}
                                          {Number(pred.resignation_probability_pct || 0).toFixed(1)}% ({pred.risk_level})
                                        </span>
                                      )}
                                      <button
                                        type="button"
                                        onClick={() => handlePredictEmployee(emp)}
                                        disabled={isPredicting}
                                        className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-md bg-[#8B0000] hover:bg-[#700000] text-white font-medium transition-colors disabled:opacity-60"
                                      >
                                        {isPredicting && <Loader2 size={12} className="animate-spin" />}
                                        <span>{isPredicting ? 'Predicting...' : 'Predict'}</span>
                                      </button>
                                    </div>
                                  </td>
                                </tr>
                              );
                            })
                          )}
                        </tbody>
                      </table>
                    </div>

                    {/* Pagination */}
                    {filteredEmployees.length > 0 && (
                      <div className="px-4 py-3 border-t border-slate-200 dark:border-slate-800 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-slate-500 dark:text-slate-400">
                        <div>
                          Showing <span className="font-medium text-slate-800 dark:text-slate-200">{(currentPage - 1) * pageSize + 1}</span>–
                          <span className="font-medium text-slate-800 dark:text-slate-200">{Math.min(currentPage * pageSize, filteredEmployees.length)}</span>{' '}
                          of <span className="font-medium text-slate-800 dark:text-slate-200">{filteredEmployees.length}</span> employees
                        </div>
                        <div className="flex items-center gap-2">
                          <button
                            onClick={() => setCurrentPage((prev) => Math.max(1, prev - 1))}
                            disabled={currentPage === 1}
                            className="px-3 py-1 rounded-md border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800 text-slate-700 dark:text-slate-200 disabled:opacity-40 disabled:cursor-not-allowed"
                          >
                            Previous
                          </button>
                          <span className="px-2 tabular-nums">
                            Page {currentPage} of {totalPages}
                          </span>
                          <button
                            onClick={() => setCurrentPage((prev) => Math.min(totalPages, prev + 1))}
                            disabled={currentPage === totalPages}
                            className="px-3 py-1 rounded-md border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800 text-slate-700 dark:text-slate-200 disabled:opacity-40 disabled:cursor-not-allowed"
                          >
                            Next
                          </button>
                        </div>
                      </div>
                    )}
                  </div>

                  {/* Verified ML Models & Formula References */}
                  {Array.isArray(attrition?.model_references) && attrition.model_references.length > 0 && (
                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5 space-y-3">
                      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                        <div>
                          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                            Verified Algorithms &amp; Formula References (Linear Regression &amp; Random Forest)
                          </h2>
                          <p className="text-xs text-slate-500 dark:text-slate-400">
                            Active primary model: <span className="font-medium text-slate-700 dark:text-slate-200">{attrition.model_name}</span>
                          </p>
                        </div>
                      </div>

                      {Array.isArray(attrition.model_evaluations) && attrition.model_evaluations.length > 0 && (
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                          {attrition.model_evaluations.map((ev: any) => (
                            <div key={ev.model_name} className="p-3 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/40 text-xs space-y-1">
                              <div className="font-semibold text-slate-900 dark:text-white flex items-center justify-between">
                                <span>{ev.model_name}</span>
                                <span className="text-[11px] font-normal text-slate-500">F1: {ev.f1_score}% · AUC: {ev.roc_auc}%</span>
                              </div>
                              <div className="text-slate-600 dark:text-slate-400 tabular-nums">
                                Accuracy: {ev.accuracy}% · Precision: {ev.precision}% · Recall: {ev.recall}% · RMSE: {ev.rmse}
                              </div>
                            </div>
                          ))}
                        </div>
                      )}

                      <div className="space-y-2">
                        {attrition.model_references.map((ref: any, idx: number) => (
                          <div key={idx} className="p-3 rounded-lg border border-slate-200 dark:border-slate-800 text-xs space-y-1">
                            <div className="font-semibold text-slate-800 dark:text-slate-200">{ref.model}</div>
                            <div className="font-mono text-[11px] text-slate-600 dark:text-slate-400 break-all">{ref.formula}</div>
                            <div className="flex flex-wrap gap-3 pt-1">
                              {ref.url && (
                                <a
                                  href={ref.url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex items-center gap-1 text-[#8B0000] dark:text-red-400 hover:underline font-medium"
                                >
                                  <span>Documentation</span>
                                  <ExternalLink size={11} />
                                </a>
                              )}
                              {ref.api_url && (
                                <a
                                  href={ref.api_url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex items-center gap-1 text-[#8B0000] dark:text-red-400 hover:underline font-medium"
                                >
                                  <span>scikit-learn API</span>
                                  <ExternalLink size={11} />
                                </a>
                              )}
                              {ref.paper_url && (
                                <a
                                  href={ref.paper_url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex items-center gap-1 text-[#8B0000] dark:text-red-400 hover:underline font-medium"
                                >
                                  <span>Breiman (2001) Paper</span>
                                  <ExternalLink size={11} />
                                </a>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}

              {/* ======================================================== */}
              {/* TAB 2: LEAVE DEMAND FORECAST */}
              {/* ======================================================== */}
              {activeTab === 'leave' && leaveDemand && (
                <div className="space-y-5">
                  {/* KPI Cards */}
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                        Forecast Window
                      </div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                        {leaveDemand.days_ahead || horizonDays} Days
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                        {leaveDemand.period_label || 'Upcoming schedule'}
                      </div>
                    </div>

                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
                          Expected Leaves
                        </span>
                        <span className="w-2 h-2 rounded-full bg-[#8B0000]" />
                      </div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                        {leaveDemand.predicted_leave_requests ?? leaveDemand.total_predicted_leaves ?? 0}
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                        Range: {leaveDemand.expected_range_label || 'Calculated from history'}
                      </div>
                    </div>

                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                        Peak Demand Date
                      </div>
                      <div className="text-xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                        {peakDay ? peakDay.date : 'N/A'}
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                        {peakDay ? `~${peakDay.expected_leaves} expected (${peakDay.day_name})` : 'No peak identified'}
                      </div>
                    </div>

                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                        Daily Average
                      </div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                        {leaveDemand.daily_average ??
                          ((leaveDemand.predicted_leave_requests ?? 0) / Math.max(1, leaveDemand.days_ahead || horizonDays)).toFixed(1)}
                        <span className="text-sm font-normal text-slate-500 ml-1">/ day</span>
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                        {typeof leaveDemand.scheduled_leave_requests === 'number'
                          ? `${leaveDemand.scheduled_leave_requests} already filed in window`
                          : `Across ${leaveDemand.active_workforce || 0} active staff`}
                      </div>
                    </div>
                  </div>

                  {/* Plain-English Key Takeaways */}
                  {leaveInsights.length > 0 && (
                    <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 border-l-[3px] border-l-[#8B0000] rounded-lg px-4 py-3.5 sm:px-5">
                      <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-2">
                        Key Takeaways
                      </h2>
                      <ul className="space-y-1.5 text-sm text-slate-700 dark:text-slate-300">
                        {leaveInsights.map((line, i) => (
                          <li key={i} className="flex items-start gap-2">
                            <span className="mt-1.5 w-1.5 h-1.5 rounded-full bg-slate-400 shrink-0" />
                            <span>{line}</span>
                          </li>
                        ))}
                      </ul>
                    </section>
                  )}

                  {/* Daily Leave Forecast Chart */}
                  <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                    <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-3 mb-3 border-b border-slate-100 dark:border-slate-800">
                      <div>
                        <h2 className="text-sm font-semibold text-slate-900 dark:text-white flex items-center gap-2">
                          <TrendingUp size={15} className="text-slate-500" />
                          Daily Leave Forecast
                        </h2>
                        <p className="text-xs text-slate-500 dark:text-slate-400">
                          Estimated daily leave requests factoring in past 90-day volume, weekdays, and Philippine holidays
                        </p>
                      </div>
                      <span className="flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-300 font-medium">
                        <span className="w-3 h-0.5 bg-[#8B0000] rounded" /> Expected Requests
                      </span>
                    </div>

                    <div className="h-64 sm:h-72">
                      <ResponsiveContainer width="100%" height="100%">
                        <AreaChart data={dailyForecastData} margin={{ top: 10, right: 16, left: -10, bottom: 0 }}>
                          <defs>
                            <linearGradient id="leaveAreaBrand" x1="0" y1="0" x2="0" y2="1">
                              <stop offset="5%" stopColor={BRAND_ACCENT} stopOpacity={0.18} />
                              <stop offset="95%" stopColor={BRAND_ACCENT} stopOpacity={0.0} />
                            </linearGradient>
                          </defs>
                          <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" opacity={0.45} />
                          <XAxis
                            dataKey="date"
                            tick={{ fontSize: 11, fill: '#64748B' }}
                            tickFormatter={(val) => {
                              const d = new Date(val);
                              return `${d.getMonth() + 1}/${d.getDate()}`;
                            }}
                          />
                          <YAxis tick={{ fontSize: 11, fill: '#64748B' }} allowDecimals />
                          <Tooltip
                            content={({ active, payload }) => {
                              if (active && payload && payload.length) {
                                const data = payload[0].payload;
                                return (
                                  <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 p-2.5 rounded-lg shadow-sm text-xs space-y-1">
                                    <div className="font-semibold text-slate-900 dark:text-white">
                                      {data.date} ({data.day_name})
                                    </div>
                                    <div className="text-slate-700 dark:text-slate-300">
                                      Expected: <span className="font-semibold">{data.expected_leaves}</span> requests
                                    </div>
                                    {data.scheduled_leaves > 0 && (
                                      <div className="text-slate-500">
                                        Already filed: {data.scheduled_leaves}
                                      </div>
                                    )}
                                    {data.holiday_proximate && (
                                      <div className="text-amber-700 dark:text-amber-400 font-medium">
                                        Near Philippine holiday
                                      </div>
                                    )}
                                  </div>
                                );
                              }
                              return null;
                            }}
                          />
                          <Area
                            type="monotone"
                            dataKey="expected_leaves"
                            stroke={BRAND_ACCENT}
                            strokeWidth={2}
                            fill="url(#leaveAreaBrand)"
                            name="Expected Requests"
                          />
                        </AreaChart>
                      </ResponsiveContainer>
                    </div>
                  </div>

                  {/* Hub & Role Breakdown Charts */}
                  <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
                    {/* By Hub (Horizontal bar chart so hub names never collide or clip) */}
                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="mb-3">
                        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                          Expected Leave Volume by Hub
                        </h2>
                        <p className="text-xs text-slate-500 dark:text-slate-400">
                          Proportional allocation based on active staff headcount per hub
                        </p>
                      </div>

                      <div style={{ height: Math.max(240, hubLeaveData.length * 30) }}>
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart
                            layout="vertical"
                            data={hubLeaveData}
                            margin={{ top: 4, right: 20, left: 10, bottom: 4 }}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" opacity={0.4} horizontal={false} />
                            <XAxis type="number" allowDecimals={false} tick={{ fontSize: 11, fill: '#64748B' }} />
                            <YAxis
                              type="category"
                              dataKey="hub_name"
                              width={165}
                              tick={{ fontSize: 11, fill: '#475569' }}
                              tickFormatter={(v: string) => (v.length > 24 ? `${v.slice(0, 22)}…` : v)}
                            />
                            <Tooltip
                              formatter={(value: any) => [`${value} requests`, 'Expected Leaves']}
                              contentStyle={{ borderRadius: 8, fontSize: 12, borderColor: '#E2E8F0' }}
                            />
                            <Bar dataKey="predicted_leaves" fill={BRAND_ACCENT} radius={[0, 4, 4, 0]} barSize={16} name="Expected Leaves" />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    </div>

                    {/* By Role */}
                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5 flex flex-col">
                      <div className="mb-3">
                        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                          Expected Leave Volume by Role Group
                        </h2>
                        <p className="text-xs text-slate-500 dark:text-slate-400">
                          Estimated leave breakdown across field delivery, warehouse ops, and support staff
                        </p>
                      </div>

                      <div className="flex-1 min-h-[240px]">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart data={roleLeaveData} margin={{ top: 10, right: 20, left: -10, bottom: 10 }}>
                            <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" opacity={0.45} vertical={false} />
                            <XAxis dataKey="role" tick={{ fontSize: 11, fill: '#475569' }} />
                            <YAxis tick={{ fontSize: 11, fill: '#64748B' }} allowDecimals={false} />
                            <Tooltip
                              content={({ active, payload }) => {
                                if (active && payload && payload.length) {
                                  const d = payload[0].payload;
                                  return (
                                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 p-2.5 rounded-lg shadow-sm text-xs space-y-1">
                                      <div className="font-semibold text-slate-900 dark:text-white">{d.role}</div>
                                      <div className="text-slate-700 dark:text-slate-300">
                                        Expected leaves: <span className="font-semibold">{d.predicted_leaves}</span>
                                      </div>
                                      {d.count !== undefined && (
                                        <div className="text-slate-500">Active staff in role: {d.count}</div>
                                      )}
                                    </div>
                                  );
                                }
                                return null;
                              }}
                            />
                            <Bar dataKey="predicted_leaves" fill="#475569" radius={[4, 4, 0, 0]} barSize={44} name="Expected Leaves" />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    </div>
                  </div>
                </div>
              )}

              {/* ======================================================== */}
              {/* TAB 3: HUB STAFFING COVERAGE */}
              {/* ======================================================== */}
              {activeTab === 'workforce' && staffingRisk && (
                <div className="space-y-5">
                  {/* KPI Cards */}
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                        Active Workforce
                      </div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                        {staffingRisk.total_active_workers}
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                        Across {staffingRisk.hub_records?.length || 0} delivery hubs
                      </div>
                    </div>

                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                        Projected Absences ({horizonDays}d)
                      </div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                        {(staffingRisk.total_predicted_leave || 0) + (staffingRisk.total_predicted_attrition || 0)}
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                        {staffingRisk.total_predicted_leave} expected leaves + {staffingRisk.total_predicted_attrition} turnover
                      </div>
                    </div>

                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                        Estimated Available
                      </div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                        {staffingRisk.total_estimated_available}
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                        Active ({staffingRisk.total_active_workers}) − Absences ({(staffingRisk.total_predicted_leave || 0) + (staffingRisk.total_predicted_attrition || 0)})
                      </div>
                    </div>

                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
                          Net Coverage Gap
                        </span>
                        <span
                          className={`w-2 h-2 rounded-full ${
                            staffingRisk.total_staffing_gap < 0 ? 'bg-[#8B0000]' : 'bg-emerald-600'
                          }`}
                        />
                      </div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                        {formatSignedGap(staffingRisk.total_staffing_gap)}
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                        {staffingRisk.total_staffing_gap < 0
                          ? `Short of ${staffingRisk.total_required_workers} needed (90% shift target)`
                          : `Surplus vs. ${staffingRisk.total_required_workers} needed (90% shift target)`}
                      </div>
                    </div>
                  </div>

                  {/* Plain-English Key Takeaways */}
                  {staffingInsights.length > 0 && (
                    <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 border-l-[3px] border-l-[#8B0000] rounded-lg px-4 py-3.5 sm:px-5">
                      <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-2">
                        Key Takeaways
                      </h2>
                      <ul className="space-y-1.5 text-sm text-slate-700 dark:text-slate-300">
                        {staffingInsights.map((line, i) => (
                          <li key={i} className="flex items-start gap-2">
                            <span className="mt-1.5 w-1.5 h-1.5 rounded-full bg-slate-400 shrink-0" />
                            <span>{line}</span>
                          </li>
                        ))}
                      </ul>
                    </section>
                  )}

                  {/* Hub Available vs Required Chart */}
                  {hubChartData.length > 0 && (
                    <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                      <div className="mb-3">
                        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                          Available vs. Required Staff by Hub
                        </h2>
                        <p className="text-xs text-slate-500 dark:text-slate-400">
                          Compares estimated available staff against the 90% operational shift coverage target
                        </p>
                      </div>

                      <div className="h-64 sm:h-72">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart data={hubChartData} margin={{ top: 8, right: 16, left: -10, bottom: 48 }}>
                            <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" opacity={0.45} vertical={false} />
                            <XAxis
                              dataKey="hub_name"
                              tick={{ fontSize: 10, fill: '#475569' }}
                              angle={-25}
                              textAnchor="end"
                              interval={0}
                              tickFormatter={(v: string) => (v.length > 20 ? `${v.slice(0, 18)}…` : v)}
                            />
                            <YAxis tick={{ fontSize: 11, fill: '#64748B' }} allowDecimals={false} />
                            <Tooltip contentStyle={{ borderRadius: 8, fontSize: 12, borderColor: '#E2E8F0' }} />
                            <Legend verticalAlign="top" height={30} wrapperStyle={{ fontSize: 11 }} />
                            <Bar dataKey="available" fill={BRAND_ACCENT} name="Estimated Available" radius={[3, 3, 0, 0]} />
                            <Bar dataKey="required" fill="#94A3B8" name="Required Target (90%)" radius={[3, 3, 0, 0]} />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    </div>
                  )}

                  {/* Hub-by-Hub Staffing Table */}
                  <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg overflow-hidden">
                    <div className="p-4 sm:p-5 border-b border-slate-200 dark:border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                      <div>
                        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                          Hub-by-Hub Staffing Breakdown
                        </h2>
                        <p className="text-xs text-slate-500 dark:text-slate-400">
                          Available = Active − Leaves − Turnover. Negative Net Gap indicates a staffing shortage.
                        </p>
                      </div>

                      <select
                        value={hubStatusFilter}
                        onChange={(e) => setHubStatusFilter(e.target.value as any)}
                        aria-label="Filter hubs by coverage status"
                        className="py-1.5 px-2.5 text-xs rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-slate-700 dark:text-slate-200 focus:outline-none self-start sm:self-auto"
                      >
                        <option value="all">All Hubs</option>
                        <option value="shortage">Shortages Only</option>
                        <option value="balanced">Balanced / Surplus</option>
                      </select>
                    </div>

                    <div className="overflow-x-auto">
                      <table className="w-full text-xs sm:text-sm text-left min-w-[760px]">
                        <thead>
                          <tr className="bg-slate-50 dark:bg-slate-950/60 text-slate-500 dark:text-slate-400 text-xs font-medium border-b border-slate-200 dark:border-slate-800">
                            <th className="py-3 px-4">Delivery Hub</th>
                            <th className="py-3 px-3 text-right whitespace-nowrap">Active</th>
                            <th className="py-3 px-3 text-right whitespace-nowrap">Leaves</th>
                            <th className="py-3 px-3 text-right whitespace-nowrap">Turnover</th>
                            <th className="py-3 px-3 text-right whitespace-nowrap">Available</th>
                            <th className="py-3 px-3 text-right whitespace-nowrap">Required</th>
                            <th className="py-3 px-4 text-center whitespace-nowrap">Net Gap</th>
                            <th className="py-3 px-4">Status & Suggested Action</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                          {filteredHubRecords.length === 0 ? (
                            <tr>
                              <td colSpan={8} className="py-10 text-center text-sm text-slate-500">
                                No hubs match the selected filter.
                              </td>
                            </tr>
                          ) : (
                            filteredHubRecords.map((record: any, idx: number) => {
                              const gap = Number(record.staffing_gap ?? 0);
                              const isShortage = gap < 0;
                              const statusLabel = record.risk_level || record.status || 'Balanced';
                              const isHighPriority = statusLabel === 'Critical' || statusLabel === 'High';
                              const isTight = statusLabel === 'Medium';

                              return (
                                <tr
                                  key={record.hub_id || idx}
                                  className="hover:bg-slate-50/80 dark:hover:bg-slate-800/40 transition-colors"
                                >
                                  <td className="py-3 px-4 font-medium text-slate-900 dark:text-white">
                                    {record.hub_name || record.hub || 'Delivery Center'}
                                  </td>
                                  <td className="py-3 px-3 text-right tabular-nums text-slate-700 dark:text-slate-300">
                                    {record.current_active ?? record.active_workers ?? 0}
                                  </td>
                                  <td className="py-3 px-3 text-right tabular-nums text-slate-600 dark:text-slate-400">
                                    {record.predicted_leave > 0 ? `−${record.predicted_leave}` : '0'}
                                  </td>
                                  <td className="py-3 px-3 text-right tabular-nums text-slate-600 dark:text-slate-400">
                                    {record.predicted_attrition > 0 ? `−${record.predicted_attrition}` : '0'}
                                  </td>
                                  <td className="py-3 px-3 text-right tabular-nums font-semibold text-slate-900 dark:text-white">
                                    {record.estimated_available}
                                  </td>
                                  <td className="py-3 px-3 text-right tabular-nums text-slate-500 dark:text-slate-400">
                                    {record.required_workers}
                                  </td>
                                  <td className="py-3 px-4 text-center whitespace-nowrap">
                                    <span
                                      className={`inline-block px-2 py-0.5 rounded font-semibold text-xs tabular-nums ${
                                        isShortage
                                          ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'
                                          : 'bg-emerald-50 text-emerald-800 border border-emerald-200 dark:bg-emerald-950/40 dark:text-emerald-300 dark:border-emerald-800/60'
                                      }`}
                                    >
                                      {formatSignedGap(gap)}
                                    </span>
                                  </td>
                                  <td className="py-3 px-4">
                                    <div className="flex items-center gap-2">
                                      <span
                                        className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-[11px] font-medium ${
                                          isHighPriority
                                            ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'
                                            : isTight
                                            ? 'bg-amber-50 text-amber-800 border border-amber-200 dark:bg-amber-950/40 dark:text-amber-300 dark:border-amber-800/60'
                                            : 'bg-emerald-50 text-emerald-800 border border-emerald-200 dark:bg-emerald-950/40 dark:text-emerald-300 dark:border-emerald-800/60'
                                        }`}
                                      >
                                        {isHighPriority && <span className="w-1.5 h-1.5 rounded-full bg-[#8B0000]" />}
                                        {statusLabel}
                                      </span>
                                    </div>
                                    <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                                      {record.action_recommendation || record.recommended_action}
                                    </div>
                                  </td>
                                </tr>
                              );
                            })
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
              )}
            </>
          )}
        </main>
      </div>

      {/* Employee Resignation Detail Modal */}
      {selectedEmployeeModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/50 backdrop-blur-xs">
          <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl max-w-lg w-full max-h-[90vh] overflow-y-auto p-5 sm:p-6 space-y-4 shadow-xl">
            <div className="flex justify-between items-start pb-3 border-b border-slate-100 dark:border-slate-800">
              <div>
                <h3 className="text-base font-bold text-slate-900 dark:text-white">
                  {selectedEmployeeModal.name}
                </h3>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                  {selectedEmployeeModal.code} · {selectedEmployeeModal.role} · {selectedEmployeeModal.hub}
                </p>
              </div>
              <button
                onClick={() => setSelectedEmployeeModal(null)}
                aria-label="Close modal"
                className="p-1 rounded-md text-slate-400 hover:text-slate-700 dark:hover:text-slate-200"
              >
                <X size={18} />
              </button>
            </div>

            <div className="p-4 rounded-lg bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-3">
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-xs text-slate-500 dark:text-slate-400">
                    Predicted Resignation Risk ({selectedEmployeeModal.selected_model || 'ML Model'})
                  </div>
                  <div className="text-2xl font-bold text-slate-900 dark:text-white tabular-nums mt-0.5">
                    {Number(selectedEmployeeModal.resignation_probability_pct || 0).toFixed(1)}%
                  </div>
                </div>
                <span
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium ${
                    selectedEmployeeModal.risk_level === 'High'
                      ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'
                      : selectedEmployeeModal.risk_level === 'Medium'
                      ? 'bg-amber-50 text-amber-800 border border-amber-200 dark:bg-amber-950/40 dark:text-amber-300 dark:border-amber-800/60'
                      : 'bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300'
                  }`}
                >
                  {selectedEmployeeModal.risk_level === 'High' && (
                    <span className="w-1.5 h-1.5 rounded-full bg-[#8B0000]" />
                  )}
                  {selectedEmployeeModal.risk_level} Risk
                </span>
              </div>

              <div className="grid grid-cols-2 gap-2 pt-2 border-t border-slate-200 dark:border-slate-700 text-xs">
                <div className="p-2 rounded bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                  <div className="text-[11px] text-slate-500">Linear Regression (OLS)</div>
                  <div className="font-semibold text-slate-900 dark:text-white tabular-nums mt-0.5">
                    {Number(selectedEmployeeModal.linear_regression_pct ?? 0).toFixed(1)}%
                  </div>
                </div>
                <div className="p-2 rounded bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                  <div className="text-[11px] text-slate-500">Random Forest</div>
                  <div className="font-semibold text-slate-900 dark:text-white tabular-nums mt-0.5">
                    {Number(selectedEmployeeModal.random_forest_pct ?? 0).toFixed(1)}%
                  </div>
                </div>
              </div>
            </div>

            <div className="grid grid-cols-3 gap-2 text-center">
              <div className="p-2.5 rounded-lg border border-slate-200 dark:border-slate-800">
                <div className="text-[11px] text-slate-500">Attendance</div>
                <div className="text-sm font-semibold text-slate-900 dark:text-white tabular-nums mt-0.5">
                  {Number(selectedEmployeeModal.attendance_rate || 0).toFixed(1)}%
                </div>
              </div>
              <div className="p-2.5 rounded-lg border border-slate-200 dark:border-slate-800">
                <div className="text-[11px] text-slate-500">Overtime</div>
                <div className="text-sm font-semibold text-slate-900 dark:text-white tabular-nums mt-0.5">
                  {Number(selectedEmployeeModal.overtime_hours || 0).toFixed(1)}h
                </div>
              </div>
              <div className="p-2.5 rounded-lg border border-slate-200 dark:border-slate-800">
                <div className="text-[11px] text-slate-500">Tenure</div>
                <div className="text-sm font-semibold text-slate-900 dark:text-white tabular-nums mt-0.5">
                  {Number(selectedEmployeeModal.tenure_years || 0).toFixed(1)} yrs
                </div>
              </div>
            </div>

            <div className="space-y-2">
              <h4 className="text-xs font-semibold text-slate-500 dark:text-slate-400 uppercase tracking-wider">
                Linear Regression OLS Contributions
              </h4>
              <div className="space-y-2">
                {selectedEmployeeModal.top_contributing_factors?.length ? (
                  selectedEmployeeModal.top_contributing_factors.map((factor: any, i: number) => {
                    const isInc = factor.direction === 'Increases Risk';
                    return (
                      <div
                        key={i}
                        className="p-3 rounded-lg border border-slate-200 dark:border-slate-800 flex justify-between items-center gap-3 text-xs"
                      >
                        <div className="flex items-center gap-2">
                          {isInc ? (
                            <AlertCircle size={14} className="text-amber-600 shrink-0" />
                          ) : (
                            <CheckCircle2 size={14} className="text-emerald-600 shrink-0" />
                          )}
                          <span className="font-medium text-slate-800 dark:text-slate-200">
                            {factor.factor}
                          </span>
                        </div>
                        <span
                          className={`font-semibold tabular-nums shrink-0 ${
                            isInc
                              ? 'text-slate-900 dark:text-white'
                              : 'text-emerald-700 dark:text-emerald-400'
                          }`}
                        >
                          {factor.contribution > 0 ? `+${factor.contribution} pts` : `${factor.contribution} pts`}
                        </span>
                      </div>
                    );
                  })
                ) : (
                  <p className="text-xs text-slate-500">No strong risk or protective drivers recorded.</p>
                )}
              </div>
            </div>

            {Array.isArray(selectedEmployeeModal.model_references) && selectedEmployeeModal.model_references.length > 0 && (
              <div className="p-3 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50/60 dark:bg-slate-950/40 space-y-1.5 text-[11px]">
                <div className="font-semibold text-slate-700 dark:text-slate-300">
                  Verified Formula References
                </div>
                <div className="flex flex-wrap gap-3">
                  {selectedEmployeeModal.model_references.map((ref: any, idx: number) => (
                    <a
                      key={idx}
                      href={ref.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 text-[#8B0000] dark:text-red-400 hover:underline font-medium"
                    >
                      <span>{ref.model}</span>
                      <ExternalLink size={10} />
                    </a>
                  ))}
                </div>
              </div>
            )}

            <div className="pt-2 border-t border-slate-100 dark:border-slate-800 flex justify-end">
              <button
                onClick={() => setSelectedEmployeeModal(null)}
                className="px-4 py-2 bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200 rounded-lg text-xs font-medium transition-colors"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default PredictionsPage;
