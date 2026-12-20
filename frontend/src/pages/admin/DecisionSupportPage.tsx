import React, { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { Sidebar } from '@/components/Sidebar';
import AdminMobileProfile from '@/components/AdminMobileProfile';
import { SkeletonModelDetail } from '@/components/Skeleton';
import {
  useGetPredictionsOverview,
  useGetLeaveRequests,
  useApproveLeaveRequest,
  useRejectLeaveRequest,
} from '@/hooks/useQueries';
import { predictionsAPI } from '@/api/apiService';
import { QUERY_KEYS } from '@/constants/api';
import { useAuth } from '@/hooks/useAuth';
import { useToast } from '@/hooks/useToast';
import { normalizeApiResponse } from '@/utils/apiResponseHandler';
import { RefreshCw, AlertCircle, Search } from 'lucide-react';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
} from 'recharts';

type DecisionTab = 'reallocation' | 'leave_matrix' | 'retention' | 'simulator';

const BRAND_ACCENT = '#8B0000';

interface ReallocationMove {
  fromHub: string;
  toHub: string;
  workers: number;
  donorSurplusBefore: number;
  recipientDeficitBefore: number;
  recipientRisk: string;
}

const getRetentionPlaybook = (emp: any): { tag: string; intervention: string } => {
  const ot = Number(emp.overtime_hours || 0);
  const att = Number(emp.attendance_rate ?? 100);
  const tenure = Number(emp.tenure_years ?? 1);
  const factor = String(emp.primary_factor || '').toLowerCase();

  if (ot >= 20 || factor.includes('overtime')) {
    return {
      tag: 'High Overtime',
      intervention: 'Cap overtime below 15 hrs/cutoff and assign OCW relief coverage.',
    };
  }
  if (att < 85 || factor.includes('absence') || factor.includes('attendance') || factor.includes('late')) {
    return {
      tag: 'Attendance Drift',
      intervention: 'Hold 1-on-1 check-in with Hub Lead and review shift schedule.',
    };
  }
  if (tenure < 0.6 || factor.includes('tenure') || factor.includes('new hire')) {
    return {
      tag: 'Early Tenure',
      intervention: 'Pair with senior rider mentor and run 30-day onboarding check-in.',
    };
  }
  return {
    tag: 'Watchlist',
    intervention: 'Conduct supervisor check-in and review route load balance.',
  };
};

export const DecisionSupportPage: React.FC = () => {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const toast = useToast();
  const { isHR } = useAuth();
  const basePath = isHR ? '/hr' : '/admin';

  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [horizonDays, setHorizonDays] = useState<number>(14);
  const [activeTab, setActiveTab] = useState<DecisionTab>('reallocation');
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [retentionSearch, setRetentionSearch] = useState('');

  // What-If Simulator controls
  const [simHubName, setSimHubName] = useState<string>('ALL');
  const [extraOcwRiders, setExtraOcwRiders] = useState<number>(4);
  const [leaveHoldPct, setLeaveHoldPct] = useState<number>(25);
  const [retentionGainPct, setRetentionGainPct] = useState<number>(20);

  const { data: overviewData, isLoading, isError, isFetching, refetch } =
    useGetPredictionsOverview(horizonDays);
  const { data: pendingLeavesRaw, isLoading: leavesLoading } = useGetLeaveRequests({
    status: 'pending',
  });
  const approveLeaveMutation = useApproveLeaveRequest();
  const rejectLeaveMutation = useRejectLeaveRequest();

  const [processingLeaveId, setProcessingLeaveId] = useState<number | null>(null);

  const handleForceRefresh = async () => {
    setIsRefreshing(true);
    try {
      const fresh = await predictionsAPI.getOverview(horizonDays, true);
      queryClient.setQueryData(QUERY_KEYS.PREDICTIONS_OVERVIEW(horizonDays), fresh);
      toast.success('Decision support data updated');
    } catch {
      await refetch();
    } finally {
      setIsRefreshing(false);
    }
  };

  const attrition = overviewData?.attrition;
  const leaveDemand = overviewData?.leave_demand;
  const staffingRisk = overviewData?.staffing_risk;

  const hubRecords: any[] = useMemo(
    () => staffingRisk?.hub_records || [],
    [staffingRisk]
  );

  const pendingLeaves: any[] = useMemo(
    () => normalizeApiResponse(pendingLeavesRaw) || [],
    [pendingLeavesRaw]
  );

  const employeePredMap = useMemo(() => {
    const map = new Map<number, any>();
    (attrition?.active_employees || []).forEach((e: any) => {
      if (e.employee_id != null) map.set(Number(e.employee_id), e);
    });
    (attrition?.employee_predictions || []).forEach((e: any) => {
      if (e.employee_id != null) map.set(Number(e.employee_id), e);
    });
    return map;
  }, [attrition]);

  const hubRiskByName = useMemo(() => {
    const map = new Map<string, any>();
    hubRecords.forEach((h: any) => {
      const key = (h.hub_name || h.hub || '').toString().trim().toLowerCase();
      if (key) map.set(key, h);
    });
    return map;
  }, [hubRecords]);

  // Greedy cross-hub reallocation planner
  const reallocationPlan = useMemo(() => {
    const donors = hubRecords
      .filter((h) => Number(h.staffing_gap) > 0)
      .map((h) => ({
        hubName: h.hub_name || h.hub,
        surplus: Number(h.staffing_gap),
      }))
      .sort((a, b) => b.surplus - a.surplus);

    const recipients = hubRecords
      .filter((h) => Number(h.staffing_gap) < 0)
      .map((h) => ({
        hubName: h.hub_name || h.hub,
        deficit: Math.abs(Number(h.staffing_gap)),
        risk: h.risk_level || h.status || 'Medium',
      }))
      .sort((a, b) => b.deficit - a.deficit);

    const moves: ReallocationMove[] = [];
    let dIdx = 0;
    let rIdx = 0;
    const donorRemaining = donors.map((d) => ({ ...d }));
    const recipientRemaining = recipients.map((r) => ({ ...r }));

    while (dIdx < donorRemaining.length && rIdx < recipientRemaining.length) {
      const donor = donorRemaining[dIdx];
      const rec = recipientRemaining[rIdx];
      const shiftQty = Math.min(donor.surplus, rec.deficit);
      if (shiftQty > 0) {
        moves.push({
          fromHub: donor.hubName,
          toHub: rec.hubName,
          workers: shiftQty,
          donorSurplusBefore: donor.surplus,
          recipientDeficitBefore: rec.deficit,
          recipientRisk: rec.risk,
        });
        donor.surplus -= shiftQty;
        rec.deficit -= shiftQty;
      }
      if (donor.surplus <= 0) dIdx += 1;
      if (rec.deficit <= 0) rIdx += 1;
    }

    const uncoveredShortage = recipientRemaining.reduce((acc, r) => acc + r.deficit, 0);
    const totalMoved = moves.reduce((acc, m) => acc + m.workers, 0);
    return { moves, uncoveredShortage, totalMoved };
  }, [hubRecords]);

  // Enrich pending leaves with hub staffing recommendation
  const enrichedPendingLeaves = useMemo(() => {
    return pendingLeaves.map((lv: any) => {
      const empId = typeof lv.employee === 'object' ? lv.employee?.id : lv.employee;
      const empPred = empId ? employeePredMap.get(Number(empId)) : undefined;
      const hubName =
        lv.hub_name ||
        empPred?.hub ||
        (typeof lv.employee === 'object' ? lv.employee?.hub_name : null) ||
        'Unassigned';
      const hubRisk = hubRiskByName.get(hubName.toString().trim().toLowerCase());
      const hubLevel = hubRisk?.risk_level || hubRisk?.status || 'Balanced';
      const hubGap = Number(hubRisk?.staffing_gap ?? 0);

      let recommendation: 'Hold / Defer' | 'Approve w/ Backfill' | 'Safe to Approve' =
        'Safe to Approve';
      let reasonNote = `Hub meets 90% coverage target (${hubGap >= 0 ? `+${hubGap}` : hubGap} gap).`;

      if (hubLevel === 'Critical' || hubLevel === 'High') {
        recommendation = 'Hold / Defer';
        reasonNote = `${hubName} is ${hubLevel} (${hubGap} gap). Assign OCW backup or defer.`;
      } else if (hubLevel === 'Medium') {
        recommendation = 'Approve w/ Backfill';
        reasonNote = `${hubName} is tight (${hubGap} gap). Confirm standby shift first.`;
      }

      return {
        ...lv,
        hubName,
        hubLevel,
        hubGap,
        recommendation,
        reasonNote,
      };
    });
  }, [pendingLeaves, employeePredMap, hubRiskByName]);

  // Plain-English Decision Takeaways (same pattern as PredictionsPage Key Takeaways)
  const decisionTakeaways: string[] = useMemo(() => {
    const lines: string[] = [];
    const criticalHubs = hubRecords.filter((h) => h.risk_level === 'Critical');
    const highHubs = hubRecords.filter((h) => h.risk_level === 'High');

    if (criticalHubs.length > 0 || highHubs.length > 0) {
      lines.push(
        `${criticalHubs.length + highHubs.length} hub(s) fall below safe coverage (${criticalHubs.length} Critical, ${highHubs.length} High). Prioritize ${hubRecords[0]?.hub_name || 'top deficit hubs'} first.`
      );
    } else {
      lines.push(
        `All delivery hubs meet the 90% shift coverage target over the next ${horizonDays} days.`
      );
    }

    if (reallocationPlan.totalMoved > 0) {
      const top = reallocationPlan.moves[0];
      lines.push(
        `Reallocate ${reallocationPlan.totalMoved} standby staff from surplus hubs (top move: ${top.workers} from ${top.fromHub} to ${top.toHub}).`
      );
    }

    if (reallocationPlan.uncoveredShortage > 0) {
      lines.push(
        `After internal transfers, ${reallocationPlan.uncoveredShortage} additional on-call (OCW) worker(s) are needed to cover remaining deficits.`
      );
    }

    const riskyLeaves = enrichedPendingLeaves.filter(
      (l) => l.recommendation === 'Hold / Defer'
    ).length;
    if (riskyLeaves > 0) {
      lines.push(
        `${riskyLeaves} pending leave request(s) fall inside shortage hubs — review in the Leave Decisions tab before approving.`
      );
    }

    if (Number(attrition?.high_risk_count || 0) > 0) {
      lines.push(
        `${attrition.high_risk_count} active employee(s) are High attrition risk — schedule supervisor check-ins via Retention Actions.`
      );
    }

    return lines;
  }, [hubRecords, horizonDays, reallocationPlan, enrichedPendingLeaves, attrition]);

  const retentionCandidates = useMemo(() => {
    const q = retentionSearch.trim().toLowerCase();
    return (attrition?.employee_predictions || [])
      .filter((e: any) => e.risk_level === 'High' || e.risk_level === 'Medium')
      .filter(
        (e: any) =>
          !q ||
          (e.name || '').toLowerCase().includes(q) ||
          (e.hub || '').toLowerCase().includes(q) ||
          (e.role || '').toLowerCase().includes(q)
      )
      .slice(0, 25);
  }, [attrition, retentionSearch]);

  // What-If Simulator calculations
  const simulation = useMemo(() => {
    const scopedHubs =
      simHubName === 'ALL'
        ? hubRecords
        : hubRecords.filter((h) => (h.hub_name || h.hub) === simHubName);

    const required = scopedHubs.reduce((s, h) => s + Number(h.required_workers || 0), 0);
    const baseLeaves = scopedHubs.reduce((s, h) => s + Number(h.predicted_leave || 0), 0);
    const baseAttrition = scopedHubs.reduce((s, h) => s + Number(h.predicted_attrition || 0), 0);
    const baseAvailable = scopedHubs.reduce((s, h) => s + Number(h.estimated_available || 0), 0);
    const baseGap = baseAvailable - required;
    const baseCoverage = required > 0 ? Math.round((baseAvailable / required) * 1000) / 10 : 100;

    const savedLeaves = Math.round(baseLeaves * (leaveHoldPct / 100));
    const savedAttrition = Math.round(baseAttrition * (retentionGainPct / 100));
    const simAvailable = Math.max(0, baseAvailable + extraOcwRiders + savedLeaves + savedAttrition);
    const simGap = simAvailable - required;
    const simCoverage = required > 0 ? Math.round((simAvailable / required) * 1000) / 10 : 100;
    const estimatedOcwCost = extraOcwRiders * horizonDays * 650;

    const chartData = [
      { metric: 'Available', Baseline: baseAvailable, Simulated: simAvailable },
      { metric: 'Required (90%)', Baseline: required, Simulated: required },
      { metric: 'Leaves', Baseline: baseLeaves, Simulated: Math.max(0, baseLeaves - savedLeaves) },
      {
        metric: 'Attrition',
        Baseline: baseAttrition,
        Simulated: Math.max(0, baseAttrition - savedAttrition),
      },
    ];

    return {
      required,
      baseAvailable,
      simAvailable,
      baseGap,
      simGap,
      baseCoverage,
      simCoverage,
      savedLeaves,
      savedAttrition,
      estimatedOcwCost,
      chartData,
    };
  }, [hubRecords, simHubName, extraOcwRiders, leaveHoldPct, retentionGainPct, horizonDays]);

  const handleLeaveDecision = async (id: number, decision: 'approve' | 'reject') => {
    setProcessingLeaveId(id);
    try {
      if (decision === 'approve') {
        await approveLeaveMutation.mutateAsync({ id });
        toast.success('Leave request approved');
      } else {
        await rejectLeaveMutation.mutateAsync({
          id,
          notes: 'Deferred via Decision Support due to hub coverage shortage.',
        });
        toast.success('Leave request deferred');
      }
    } catch {
      toast.error(`Failed to ${decision} leave request`);
    } finally {
      setProcessingLeaveId(null);
    }
  };

  const activeBusy = isFetching || isRefreshing;
  const criticalAndHighHubsCount = hubRecords.filter(
    (h) => h.risk_level === 'Critical' || h.risk_level === 'High'
  ).length;
  const holdLeavesCount = enrichedPendingLeaves.filter(
    (l) => l.recommendation === 'Hold / Defer'
  ).length;

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100 font-sans">
      <Sidebar open={sidebarOpen} onToggle={() => setSidebarOpen(!sidebarOpen)} />

      <div className="lg:ml-64 flex flex-col min-h-screen">
        <AdminMobileProfile />

        {/* Desktop Header — matches PredictionsPage */}
        <header className="hidden md:flex bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 px-6 lg:px-8 py-4 items-center justify-between gap-4">
          <div>
            <h1 className="text-xl lg:text-2xl font-bold text-slate-900 dark:text-white tracking-tight">
              Workforce Decision Support
            </h1>
            <p className="text-xs sm:text-sm text-slate-500 dark:text-slate-400 mt-0.5">
              Staffing reallocation, leave approval impact, retention actions, and scenario planning
            </p>
          </div>

          <button
            type="button"
            onClick={handleForceRefresh}
            disabled={activeBusy}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700 text-xs font-medium text-slate-700 dark:text-slate-200 transition-colors disabled:opacity-50"
            title="Refresh decision data"
          >
            <RefreshCw size={14} className={activeBusy ? 'animate-spin' : ''} />
            <span>{activeBusy ? 'Updating...' : 'Refresh'}</span>
          </button>
        </header>

        {/* Clean Sticky Tab Bar & Horizon Selector — matches PredictionsPage */}
        <div className="sticky top-0 z-20 bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 px-4 sm:px-6 lg:px-8">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <nav className="flex items-center gap-6 overflow-x-auto no-scrollbar" aria-label="Decision support sections">
              {(
                [
                  { id: 'reallocation', label: 'Staffing & Reallocation' },
                  { id: 'leave_matrix', label: `Leave Decisions (${pendingLeaves.length})` },
                  { id: 'retention', label: `Retention Actions (${retentionCandidates.length})` },
                  { id: 'simulator', label: 'What-If Simulator' },
                ] as { id: DecisionTab; label: string }[]
              ).map((tab) => {
                const isActive = activeTab === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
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

            <div className="flex items-center gap-2 py-2 sm:py-0 shrink-0">
              <span className="text-xs text-slate-500 dark:text-slate-400">Forecast period:</span>
              <div className="inline-flex rounded-md border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 p-0.5">
                {[7, 14, 30].map((d) => (
                  <button
                    key={d}
                    type="button"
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
          </div>
        </div>

        <main className="flex-1 w-full max-w-none px-4 sm:px-6 lg:px-8 py-5 sm:py-6 space-y-5 pb-28 lg:pb-10">
          {isLoading ? (
            <SkeletonModelDetail />
          ) : isError ? (
            <div className="p-8 text-center bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl space-y-3">
              <AlertCircle className="mx-auto text-slate-500" size={32} />
              <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                Unable to load decision support data
              </h2>
              <p className="text-xs sm:text-sm text-slate-500 dark:text-slate-400 max-w-md mx-auto">
                Could not reach the prediction service. Please check your connection and try again.
              </p>
              <button
                type="button"
                onClick={handleForceRefresh}
                className="px-4 py-2 bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 rounded-lg text-xs font-medium hover:opacity-90 transition"
              >
                Retry
              </button>
            </div>
          ) : (
            <>
              {/* Flat KPI Row — matches PredictionsPage */}
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
                      Network Coverage
                    </span>
                    <span
                      className={`w-2 h-2 rounded-full ${
                        Number(staffingRisk?.coverage_pct ?? 100) >= 90 ? 'bg-emerald-600' : 'bg-[#8B0000]'
                      }`}
                    />
                  </div>
                  <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                    {staffingRisk?.coverage_pct ?? 100}%
                  </div>
                  <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                    {staffingRisk?.total_estimated_available ?? 0} avail vs {staffingRisk?.total_required_workers ?? 0} required
                  </div>
                </div>

                <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
                      Hubs Needing Action
                    </span>
                    <span className="w-2 h-2 rounded-full bg-[#8B0000]" />
                  </div>
                  <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                    {criticalAndHighHubsCount}
                  </div>
                  <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                    {reallocationPlan.totalMoved} standby staff transferable
                  </div>
                </div>

                <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
                      Pending Leaves
                    </span>
                    <span className="w-2 h-2 rounded-full bg-amber-500" />
                  </div>
                  <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                    {pendingLeaves.length}
                  </div>
                  <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                    {holdLeavesCount} in shortage hubs ({leaveDemand?.predicted_leave_requests ?? 0} forecast)
                  </div>
                </div>

                <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
                      Retention Priority
                    </span>
                    <span className="w-2 h-2 rounded-full bg-amber-500" />
                  </div>
                  <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1.5 tabular-nums">
                    {attrition?.high_risk_count ?? 0}
                  </div>
                  <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                    High risk (+{attrition?.medium_risk_count ?? 0} medium watchlist)
                  </div>
                </div>
              </div>

              {/* TAB 1: STAFFING & REALLOCATION */}
              {activeTab === 'reallocation' && (
                <div className="space-y-5">
                  {/* Recommended Decisions Strip — matches PredictionsPage Key Takeaways */}
                  {decisionTakeaways.length > 0 && (
                    <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 border-l-[3px] border-l-[#8B0000] rounded-lg px-4 py-3.5 sm:px-5">
                      <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-2">
                        Recommended Decisions ({horizonDays}-Day Plan)
                      </h2>
                      <ul className="space-y-1.5 text-sm text-slate-700 dark:text-slate-300">
                        {decisionTakeaways.map((line, i) => (
                          <li key={i} className="flex items-start gap-2">
                            <span className="mt-1.5 w-1.5 h-1.5 rounded-full bg-slate-400 shrink-0" />
                            <span>{line}</span>
                          </li>
                        ))}
                      </ul>
                    </section>
                  )}

                  {/* Reallocation Plan Table */}
                  <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg overflow-hidden">
                    <div className="p-4 sm:p-5 border-b border-slate-200 dark:border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                      <div>
                        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                          Suggested Cross-Hub Staff Reallocation
                        </h2>
                        <p className="text-xs text-slate-500 dark:text-slate-400">
                          Balances surplus delivery centers (+gap) against centers below 90% coverage (-gap)
                        </p>
                      </div>
                      {reallocationPlan.uncoveredShortage > 0 && (
                        <span className="text-xs font-medium text-[#8B0000] dark:text-red-400">
                          Remaining deficit: {reallocationPlan.uncoveredShortage} OCW needed
                        </span>
                      )}
                    </div>

                    {reallocationPlan.moves.length === 0 ? (
                      <div className="p-5 text-xs sm:text-sm text-slate-500 dark:text-slate-400">
                        {hubRecords.some((h) => Number(h.staffing_gap) < 0)
                          ? 'No surplus hubs currently have buffer workers to transfer. Activate OCW riders or test options in the What-If Simulator.'
                          : 'No cross-hub transfers needed — all hubs meet their 90% shift coverage target.'}
                      </div>
                    ) : (
                      <div className="overflow-x-auto">
                        <table className="w-full text-xs sm:text-sm text-left">
                          <thead>
                            <tr className="bg-slate-50 dark:bg-slate-950/60 text-slate-500 dark:text-slate-400 text-xs font-medium border-b border-slate-200 dark:border-slate-800">
                              <th className="py-3 px-4">From (Surplus Hub)</th>
                              <th className="py-3 px-4">To (Deficit Hub)</th>
                              <th className="py-3 px-4 text-right">Transfer Staff</th>
                              <th className="py-3 px-4">Target Priority</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                            {reallocationPlan.moves.map((m, idx) => (
                              <tr key={`${m.fromHub}-${m.toHub}-${idx}`} className="hover:bg-slate-50/80 dark:hover:bg-slate-800/40">
                                <td className="py-3 px-4 font-medium text-slate-900 dark:text-white">
                                  {m.fromHub}{' '}
                                  <span className="text-xs text-emerald-600 dark:text-emerald-400">
                                    (+{m.donorSurplusBefore})
                                  </span>
                                </td>
                                <td className="py-3 px-4 font-medium text-slate-900 dark:text-white">
                                  {m.toHub}{' '}
                                  <span className="text-xs text-[#8B0000] dark:text-red-400">
                                    (-{m.recipientDeficitBefore})
                                  </span>
                                </td>
                                <td className="py-3 px-4 text-right font-semibold tabular-nums">
                                  {m.workers}
                                </td>
                                <td className="py-3 px-4">
                                  <span className="px-2 py-0.5 rounded text-[11px] font-medium bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
                                    {m.recipientRisk}
                                  </span>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>

                  {/* Hub Decision Table */}
                  <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg overflow-hidden">
                    <div className="p-4 sm:p-5 border-b border-slate-200 dark:border-slate-800">
                      <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                        Hub Action Matrix
                      </h2>
                      <p className="text-xs text-slate-500 dark:text-slate-400">
                        Recommended operational response per delivery center
                      </p>
                    </div>

                    <div className="overflow-x-auto">
                      <table className="w-full text-xs sm:text-sm text-left min-w-[740px]">
                        <thead>
                          <tr className="bg-slate-50 dark:bg-slate-950/60 text-slate-500 dark:text-slate-400 text-xs font-medium border-b border-slate-200 dark:border-slate-800">
                            <th className="py-3 px-4">Delivery Hub</th>
                            <th className="py-3 px-3 text-right">Active</th>
                            <th className="py-3 px-3 text-right">Req (90%)</th>
                            <th className="py-3 px-3 text-right">Avail</th>
                            <th className="py-3 px-3 text-right">Net Gap</th>
                            <th className="py-3 px-4">Status</th>
                            <th className="py-3 px-4">Recommended Response</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                          {hubRecords.map((h) => {
                            const gap = Number(h.staffing_gap || 0);
                            const isCrit = h.risk_level === 'Critical';
                            const isHigh = h.risk_level === 'High';
                            const isMed = h.risk_level === 'Medium';
                            return (
                              <tr key={h.hub_id || h.hub_name} className="hover:bg-slate-50/80 dark:hover:bg-slate-800/40">
                                <td className="py-3 px-4 font-medium text-slate-900 dark:text-white">
                                  {h.hub_name || h.hub}
                                </td>
                                <td className="py-3 px-3 text-right tabular-nums">{h.current_active}</td>
                                <td className="py-3 px-3 text-right tabular-nums">{h.required_workers}</td>
                                <td className="py-3 px-3 text-right tabular-nums">{h.estimated_available}</td>
                                <td
                                  className={`py-3 px-3 text-right tabular-nums font-semibold ${
                                    gap < 0 ? 'text-[#8B0000] dark:text-red-400' : 'text-emerald-600 dark:text-emerald-400'
                                  }`}
                                >
                                  {gap > 0 ? `+${gap}` : gap}
                                </td>
                                <td className="py-3 px-4">
                                  <span
                                    className={`inline-flex px-2 py-0.5 rounded text-[11px] font-medium ${
                                      isCrit || isHigh
                                        ? 'bg-red-50 text-[#8B0000] dark:bg-red-950/50 dark:text-red-300'
                                        : isMed
                                        ? 'bg-amber-50 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300'
                                        : 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300'
                                    }`}
                                  >
                                    {h.risk_level}
                                  </span>
                                </td>
                                <td className="py-3 px-4 text-slate-600 dark:text-slate-300">
                                  {h.recommended_action}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
              )}

              {/* TAB 2: LEAVE DECISIONS */}
              {activeTab === 'leave_matrix' && (
                <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg overflow-hidden">
                  <div className="p-4 sm:p-5 border-b border-slate-200 dark:border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                    <div>
                      <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                        Pending Leave Impact Matrix
                      </h2>
                      <p className="text-xs text-slate-500 dark:text-slate-400">
                        Approve or defer pending leaves based on each hub&apos;s predicted staffing coverage
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => navigate(`${basePath}/leave-requests`)}
                      className="text-xs font-medium text-[#8B0000] dark:text-red-400 hover:underline self-start sm:self-auto"
                    >
                      Open Leave Requests &rarr;
                    </button>
                  </div>

                  {leavesLoading ? (
                    <div className="p-8 text-center text-xs text-slate-500">Loading pending leaves...</div>
                  ) : enrichedPendingLeaves.length === 0 ? (
                    <div className="p-8 text-center text-xs sm:text-sm text-slate-500">
                      No pending leave requests awaiting decision.
                    </div>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="w-full text-xs sm:text-sm text-left min-w-[760px]">
                        <thead>
                          <tr className="bg-slate-50 dark:bg-slate-950/60 text-slate-500 dark:text-slate-400 text-xs font-medium border-b border-slate-200 dark:border-slate-800">
                            <th className="py-3 px-4">Employee</th>
                            <th className="py-3 px-4">Hub &amp; Dates</th>
                            <th className="py-3 px-4">Leave Type</th>
                            <th className="py-3 px-4">Decision Advice</th>
                            <th className="py-3 px-4">Impact Note</th>
                            <th className="py-3 px-4 text-right">Actions</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                          {enrichedPendingLeaves.map((lv: any) => {
                            const isHold = lv.recommendation === 'Hold / Defer';
                            const isBackfill = lv.recommendation === 'Approve w/ Backfill';
                            return (
                              <tr key={lv.id} className="hover:bg-slate-50/80 dark:hover:bg-slate-800/40">
                                <td className="py-3 px-4 font-medium text-slate-900 dark:text-white">
                                  {lv.employee_name || 'Employee'}
                                </td>
                                <td className="py-3 px-4">
                                  <div className="text-slate-800 dark:text-slate-200">{lv.hubName}</div>
                                  <div className="text-[11px] text-slate-500">
                                    {lv.start_date} to {lv.end_date}
                                  </div>
                                </td>
                                <td className="py-3 px-4 text-slate-600 dark:text-slate-300">
                                  {lv.leave_type}
                                </td>
                                <td className="py-3 px-4 whitespace-nowrap">
                                  <span
                                    className={`inline-flex px-2 py-0.5 rounded text-[11px] font-medium ${
                                      isHold
                                        ? 'bg-red-50 text-[#8B0000] dark:bg-red-950/50 dark:text-red-300'
                                        : isBackfill
                                        ? 'bg-amber-50 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300'
                                        : 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300'
                                    }`}
                                  >
                                    {lv.recommendation}
                                  </span>
                                </td>
                                <td className="py-3 px-4 text-slate-600 dark:text-slate-300 text-xs">
                                  {lv.reasonNote}
                                </td>
                                <td className="py-3 px-4 text-right whitespace-nowrap space-x-2">
                                  <button
                                    type="button"
                                    disabled={processingLeaveId === lv.id}
                                    onClick={() => handleLeaveDecision(lv.id, 'approve')}
                                    className="px-2.5 py-1 rounded border border-emerald-200 dark:border-emerald-800 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-50 dark:hover:bg-emerald-950/40 text-xs font-medium disabled:opacity-50"
                                  >
                                    Approve
                                  </button>
                                  <button
                                    type="button"
                                    disabled={processingLeaveId === lv.id}
                                    onClick={() => handleLeaveDecision(lv.id, 'reject')}
                                    className="px-2.5 py-1 rounded border border-red-200 dark:border-red-800 text-[#8B0000] dark:text-red-300 hover:bg-red-50 dark:hover:bg-red-950/40 text-xs font-medium disabled:opacity-50"
                                  >
                                    Defer
                                  </button>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}

              {/* TAB 3: RETENTION ACTIONS */}
              {activeTab === 'retention' && (
                <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg overflow-hidden">
                  <div className="p-4 sm:p-5 border-b border-slate-200 dark:border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                    <div>
                      <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                        Employee Retention Action Plan
                      </h2>
                      <p className="text-xs text-slate-500 dark:text-slate-400">
                        Recommended interventions for High and Medium attrition-risk staff
                      </p>
                    </div>

                    <div className="relative min-w-[210px]">
                      <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                      <input
                        type="text"
                        placeholder="Search name, hub, role..."
                        value={retentionSearch}
                        onChange={(e) => setRetentionSearch(e.target.value)}
                        className="w-full pl-8 pr-3 py-1.5 text-xs rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100 focus:outline-none focus:ring-1 focus:ring-slate-400"
                      />
                    </div>
                  </div>

                  <div className="overflow-x-auto">
                    <table className="w-full text-xs sm:text-sm text-left min-w-[760px]">
                      <thead>
                        <tr className="bg-slate-50 dark:bg-slate-950/60 text-slate-500 dark:text-slate-400 text-xs font-medium border-b border-slate-200 dark:border-slate-800">
                          <th className="py-3 px-4">Employee</th>
                          <th className="py-3 px-4">Hub &amp; Role</th>
                          <th className="py-3 px-3 text-right">Risk Score</th>
                          <th className="py-3 px-4">Driver</th>
                          <th className="py-3 px-4">Recommended Action</th>
                          <th className="py-3 px-4 text-right">Profile</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                        {retentionCandidates.length === 0 ? (
                          <tr>
                            <td colSpan={6} className="py-10 text-center text-sm text-slate-500">
                              No predicted High or Medium risk employees yet. Click Predict on employees in Workforce Predictions to evaluate retention risk.
                            </td>
                          </tr>
                        ) : (
                          retentionCandidates.map((emp: any) => {
                            const playbook = getRetentionPlaybook(emp);
                            const isHigh = emp.risk_level === 'High';
                            return (
                              <tr key={emp.employee_id} className="hover:bg-slate-50/80 dark:hover:bg-slate-800/40">
                                <td className="py-3 px-4">
                                  <div className="font-medium text-slate-900 dark:text-white">{emp.name}</div>
                                  <div className="text-[11px] text-slate-400 font-mono">{emp.code}</div>
                                </td>
                                <td className="py-3 px-4">
                                  <div className="text-slate-800 dark:text-slate-200">{emp.hub}</div>
                                  <div className="text-xs text-slate-500">{emp.role}</div>
                                </td>
                                <td className="py-3 px-3 text-right whitespace-nowrap tabular-nums">
                                  <span
                                    className={`inline-flex px-2 py-0.5 rounded text-[11px] font-semibold ${
                                      isHigh
                                        ? 'bg-red-50 text-[#8B0000] dark:bg-red-950/50 dark:text-red-300'
                                        : 'bg-amber-50 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300'
                                    }`}
                                  >
                                    {emp.resignation_probability_pct}% ({emp.risk_level})
                                  </span>
                                </td>
                                <td className="py-3 px-4 text-xs text-slate-600 dark:text-slate-300 whitespace-nowrap">
                                  {playbook.tag}
                                </td>
                                <td className="py-3 px-4 text-xs text-slate-600 dark:text-slate-300">
                                  {playbook.intervention}
                                </td>
                                <td className="py-3 px-4 text-right whitespace-nowrap">
                                  <button
                                    type="button"
                                    onClick={() => navigate(`${basePath}/employees/${emp.employee_id}`)}
                                    className="text-xs font-medium text-[#8B0000] dark:text-red-400 hover:underline"
                                  >
                                    Inspect &rarr;
                                  </button>
                                </td>
                              </tr>
                            );
                          })
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* TAB 4: WHAT-IF SIMULATOR */}
              {activeTab === 'simulator' && (
                <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
                  <div className="lg:col-span-5 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5 space-y-4">
                    <div>
                      <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                        Scenario Parameters
                      </h2>
                      <p className="text-xs text-slate-500 dark:text-slate-400">
                        Adjust OCW hiring, leave holds, and retention gains
                      </p>
                    </div>

                    <div className="space-y-1">
                      <label className="text-xs font-medium text-slate-600 dark:text-slate-300">
                        Scope
                      </label>
                      <select
                        value={simHubName}
                        onChange={(e) => setSimHubName(e.target.value)}
                        aria-label="Simulation scope hub"
                        className="w-full py-2 px-2.5 text-xs rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100"
                      >
                        <option value="ALL">All Delivery Hubs</option>
                        {hubRecords.map((h) => (
                          <option key={h.hub_id || h.hub_name} value={h.hub_name || h.hub}>
                            {h.hub_name || h.hub} ({h.risk_level})
                          </option>
                        ))}
                      </select>
                    </div>

                    <div className="space-y-1">
                      <div className="flex justify-between text-xs">
                        <span className="text-slate-600 dark:text-slate-300">Add OCW / Standby Workers</span>
                        <span className="font-semibold text-slate-900 dark:text-white">+{extraOcwRiders}</span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={25}
                        step={1}
                        value={extraOcwRiders}
                        onChange={(e) => setExtraOcwRiders(Number(e.target.value))}
                        aria-label="Add standby OCW workers"
                        className="w-full accent-[#8B0000]"
                      />
                    </div>

                    <div className="space-y-1">
                      <div className="flex justify-between text-xs">
                        <span className="text-slate-600 dark:text-slate-300">Defer Non-Urgent Leaves</span>
                        <span className="font-semibold text-slate-900 dark:text-white">
                          {leaveHoldPct}% (+{simulation.savedLeaves})
                        </span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={100}
                        step={5}
                        value={leaveHoldPct}
                        onChange={(e) => setLeaveHoldPct(Number(e.target.value))}
                        aria-label="Defer non-urgent leaves percentage"
                        className="w-full accent-[#8B0000]"
                      />
                    </div>

                    <div className="space-y-1">
                      <div className="flex justify-between text-xs">
                        <span className="text-slate-600 dark:text-slate-300">Attrition Reduction</span>
                        <span className="font-semibold text-slate-900 dark:text-white">
                          {retentionGainPct}% (+{simulation.savedAttrition})
                        </span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={60}
                        step={5}
                        value={retentionGainPct}
                        onChange={(e) => setRetentionGainPct(Number(e.target.value))}
                        aria-label="Retention intervention impact percentage"
                        className="w-full accent-[#8B0000]"
                      />
                    </div>

                    <div className="pt-3 border-t border-slate-200 dark:border-slate-800 flex justify-between text-xs">
                      <span className="text-slate-500 dark:text-slate-400">
                        Est. OCW Cost ({horizonDays}d @ &#8369;650/day)
                      </span>
                      <span className="font-semibold text-slate-900 dark:text-white tabular-nums">
                        &#8369;{simulation.estimatedOcwCost.toLocaleString()}
                      </span>
                    </div>
                  </div>

                  <div className="lg:col-span-7 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg p-4 sm:p-5 space-y-4">
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                      <div className="border border-slate-200 dark:border-slate-800 rounded-md p-3">
                        <div className="text-xs text-slate-500 dark:text-slate-400">Projected Coverage</div>
                        <div className="mt-1 text-lg font-bold tabular-nums">
                          <span className="text-slate-400 line-through mr-2 text-sm">{simulation.baseCoverage}%</span>
                          <span className="text-emerald-600 dark:text-emerald-400">{simulation.simCoverage}%</span>
                        </div>
                      </div>

                      <div className="border border-slate-200 dark:border-slate-800 rounded-md p-3">
                        <div className="text-xs text-slate-500 dark:text-slate-400">Net Staffing Gap</div>
                        <div className="mt-1 text-lg font-bold tabular-nums">
                          <span className="text-slate-400 line-through mr-2 text-sm">
                            {simulation.baseGap > 0 ? `+${simulation.baseGap}` : simulation.baseGap}
                          </span>
                          <span className={simulation.simGap < 0 ? 'text-[#8B0000] dark:text-red-400' : 'text-emerald-600 dark:text-emerald-400'}>
                            {simulation.simGap > 0 ? `+${simulation.simGap}` : simulation.simGap}
                          </span>
                        </div>
                      </div>

                      <div className="border border-slate-200 dark:border-slate-800 rounded-md p-3">
                        <div className="text-xs text-slate-500 dark:text-slate-400">Available / Target</div>
                        <div className="mt-1 text-lg font-bold tabular-nums text-slate-900 dark:text-white">
                          {simulation.simAvailable} / {simulation.required}
                        </div>
                      </div>
                    </div>

                    <div className="h-60 w-full">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={simulation.chartData} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" opacity={0.4} />
                          <XAxis dataKey="metric" tick={{ fontSize: 11, fill: '#64748B' }} />
                          <YAxis tick={{ fontSize: 11, fill: '#64748B' }} />
                          <Tooltip contentStyle={{ borderRadius: 8, fontSize: 12, borderColor: '#E2E8F0' }} />
                          <Legend wrapperStyle={{ fontSize: 11 }} />
                          <Bar dataKey="Baseline" fill="#94A3B8" radius={[4, 4, 0, 0]} />
                          <Bar dataKey="Simulated" fill={BRAND_ACCENT} radius={[4, 4, 0, 0]} />
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                </div>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
};

export default DecisionSupportPage;
