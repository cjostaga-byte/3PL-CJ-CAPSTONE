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
import {
  Compass,
  RefreshCw,
  ArrowRightLeft,
  ShieldAlert,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Users,
  Sliders,
  CalendarClock,
  Sparkles,
  ExternalLink,
  UserCheck,
  TrendingUp,
} from 'lucide-react';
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

interface ReallocationMove {
  fromHub: string;
  toHub: string;
  workers: number;
  donorSurplusBefore: number;
  recipientDeficitBefore: number;
  recipientRisk: string;
}

interface ActionItem {
  id: string;
  priority: 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'INFO';
  category: string;
  title: string;
  rationale: string;
  actionLabel: string;
  targetPath: string;
}

const PRIORITY_STYLES: Record<ActionItem['priority'], string> = {
  CRITICAL:
    'bg-red-100 text-red-700 border-red-200 dark:bg-red-900/40 dark:text-red-300 dark:border-red-800',
  HIGH: 'bg-orange-100 text-orange-700 border-orange-200 dark:bg-orange-900/40 dark:text-orange-300 dark:border-orange-800',
  MEDIUM:
    'bg-amber-100 text-amber-700 border-amber-200 dark:bg-amber-900/40 dark:text-amber-300 dark:border-amber-800',
  INFO: 'bg-emerald-100 text-emerald-700 border-emerald-200 dark:bg-emerald-900/40 dark:text-emerald-300 dark:border-emerald-800',
};

const HUB_RISK_BADGE: Record<string, string> = {
  Critical: 'bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300',
  High: 'bg-orange-100 text-orange-700 dark:bg-orange-900/40 dark:text-orange-300',
  Medium: 'bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300',
  Balanced: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300',
};

const getRetentionPlaybook = (emp: any): { tag: string; intervention: string } => {
  const ot = Number(emp.overtime_hours || 0);
  const att = Number(emp.attendance_rate ?? 100);
  const tenure = Number(emp.tenure_years ?? 1);
  const factor = String(emp.primary_factor || '').toLowerCase();

  if (ot >= 20 || factor.includes('overtime')) {
    return {
      tag: 'Workload Burnout',
      intervention: 'Cap overtime below 15 hrs/cutoff, split heavy delivery zones, and assign relief OCW coverage.',
    };
  }
  if (att < 85 || factor.includes('absence') || factor.includes('attendance') || factor.includes('late')) {
    return {
      tag: 'Attendance Drift',
      intervention: 'Schedule 1-on-1 check-in with Hub Lead, verify commute/schedule blockers, and offer shift adjustment.',
    };
  }
  if (tenure < 0.6 || factor.includes('tenure') || factor.includes('new hire')) {
    return {
      tag: 'Early-Tenure Risk',
      intervention: 'Pair with senior hub mentor, review payout expectations, and conduct 30-day onboarding pulse check.',
    };
  }
  return {
    tag: 'Proactive Retention',
    intervention: 'Conduct supervisor check-in and review route load & incentive eligibility.',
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
      toast.success('Decision support data refreshed');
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

  // Map employee_id -> predicted profile (hub, risk_level, probability)
  const employeePredMap = useMemo(() => {
    const map = new Map<number, any>();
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

  // Enrich pending leaves with hub staffing decision guidance
  const enrichedPendingLeaves = useMemo(() => {
    return pendingLeaves.map((lv: any) => {
      const empId = typeof lv.employee === 'object' ? lv.employee?.id : lv.employee;
      const empPred = empId ? employeePredMap.get(Number(empId)) : undefined;
      const hubName =
        lv.hub_name || empPred?.hub || (typeof lv.employee === 'object' ? lv.employee?.hub_name : null) || 'Unassigned';
      const hubRisk = hubRiskByName.get(hubName.toString().trim().toLowerCase());
      const hubLevel = hubRisk?.risk_level || hubRisk?.status || 'Balanced';
      const hubGap = Number(hubRisk?.staffing_gap ?? 0);

      let recommendation: 'Hold / Defer' | 'Approve w/ Backfill' | 'Safe to Approve' = 'Safe to Approve';
      let badgeClass = 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300';
      let rationale = `${hubName} is within its 90% coverage target (${hubGap >= 0 ? `+${hubGap}` : hubGap} gap).`;

      if (hubLevel === 'Critical' || hubLevel === 'High') {
        recommendation = 'Hold / Defer';
        badgeClass = 'bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300';
        rationale = `${hubName} is rated ${hubLevel} (${hubGap} worker gap). Defer non-urgent leave or assign OCW replacement first.`;
      } else if (hubLevel === 'Medium') {
        recommendation = 'Approve w/ Backfill';
        badgeClass = 'bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300';
        rationale = `${hubName} has a tight ${hubGap} worker gap. Approve only if standby shift coverage is confirmed.`;
      }

      return {
        ...lv,
        hubName,
        hubLevel,
        hubGap,
        recommendation,
        badgeClass,
        rationale,
        empRisk: empPred?.risk_level || null,
      };
    });
  }, [pendingLeaves, employeePredMap, hubRiskByName]);

  // Prioritized Action Queue
  const actionQueue: ActionItem[] = useMemo(() => {
    const items: ActionItem[] = [];
    const criticalHubs = hubRecords.filter((h) => h.risk_level === 'Critical');
    const highHubs = hubRecords.filter((h) => h.risk_level === 'High');

    if (criticalHubs.length > 0) {
      const worst = criticalHubs[0];
      items.push({
        id: 'crit-hubs',
        priority: 'CRITICAL',
        category: 'Shift Coverage',
        title: `Immediate Dispatch Needed in ${criticalHubs.length} Critical Hub${criticalHubs.length > 1 ? 's' : ''}`,
        rationale: `${worst.hub_name} is short by ${Math.abs(worst.staffing_gap)} workers (${worst.coverage_pct}% of target). Reassign standby riders or activate OCW shifts immediately.`,
        actionLabel: 'View Delivery Centers',
        targetPath: `${basePath}/hubs`,
      });
    }

    if (reallocationPlan.totalMoved > 0) {
      items.push({
        id: 'rebalance',
        priority: 'HIGH',
        category: 'Cross-Hub Reallocation',
        title: `Reallocate ${reallocationPlan.totalMoved} Standby Staff Across ${reallocationPlan.moves.length} Route${reallocationPlan.moves.length > 1 ? 's' : ''}`,
        rationale: `Top transfer: move ${reallocationPlan.moves[0].workers} worker(s) from ${reallocationPlan.moves[0].fromHub} to ${reallocationPlan.moves[0].toHub} to eliminate acute shortages without extra payroll cost.`,
        actionLabel: 'Inspect Predictions',
        targetPath: `${basePath}/predictions`,
      });
    }

    if (reallocationPlan.uncoveredShortage > 0) {
      items.push({
        id: 'ocw-hire',
        priority: 'HIGH',
        category: 'OCW / Hiring Trigger',
        title: `Activate ${reallocationPlan.uncoveredShortage} On-Call (OCW) / New Hire Slot${reallocationPlan.uncoveredShortage > 1 ? 's' : ''}`,
        rationale: `Even after cross-hub rebalancing, the network retains a net deficit of ${reallocationPlan.uncoveredShortage} staff over the ${horizonDays}-day window.`,
        actionLabel: 'Check Applications',
        targetPath: `${basePath}/application-requests`,
      });
    }

    const riskyPendingLeaves = enrichedPendingLeaves.filter((l) => l.recommendation === 'Hold / Defer');
    if (riskyPendingLeaves.length > 0) {
      items.push({
        id: 'leave-hold',
        priority: 'MEDIUM',
        category: 'Leave Governance',
        title: `Review ${riskyPendingLeaves.length} Pending Leave Request${riskyPendingLeaves.length > 1 ? 's' : ''} in Deficit Hubs`,
        rationale: `Approving leaves in Critical/High hubs without backfill will widen delivery delays during peak demand.`,
        actionLabel: 'Open Leave Requests',
        targetPath: `${basePath}/leave-requests`,
      });
    }

    const highRiskCount = Number(attrition?.high_risk_count || 0);
    if (highRiskCount > 0) {
      items.push({
        id: 'retention',
        priority: 'MEDIUM',
        category: 'Attrition Prevention',
        title: `Launch Retention Check-ins for ${highRiskCount} High-Risk Employee${highRiskCount > 1 ? 's' : ''}`,
        rationale: `Top attrition drivers include overtime workload and attendance drift. Early 1-on-1 intervention protects rider capacity.`,
        actionLabel: 'Open Employees',
        targetPath: `${basePath}/employees`,
      });
    }

    if (items.length === 0) {
      items.push({
        id: 'healthy',
        priority: 'INFO',
        category: 'Network Status',
        title: 'All Delivery Centers Meet 90% Shift Coverage Target',
        rationale: `No critical staffing deficits or uncovered shortages detected for the next ${horizonDays} days.`,
        actionLabel: 'View Dashboard',
        targetPath: basePath,
      });
    }

    return items;
  }, [hubRecords, reallocationPlan, enrichedPendingLeaves, attrition, horizonDays, basePath]);

  // High & Medium attrition employees for Retention Advisor
  const retentionCandidates = useMemo(() => {
    return (attrition?.employee_predictions || [])
      .filter((e: any) => e.risk_level === 'High' || e.risk_level === 'Medium')
      .slice(0, 20);
  }, [attrition]);

  // What-If Simulator calculations
  const simulation = useMemo(() => {
    const scopedHubs =
      simHubName === 'ALL'
        ? hubRecords
        : hubRecords.filter((h) => (h.hub_name || h.hub) === simHubName);

    const active = scopedHubs.reduce((s, h) => s + Number(h.current_active || 0), 0);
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

    // Approximate OCW payroll cost over the selected horizon (~₱650/day per OCW rider)
    const estimatedOcwCost = extraOcwRiders * horizonDays * 650;

    const chartData = [
      {
        metric: 'Available Staff',
        Baseline: baseAvailable,
        Simulated: simAvailable,
      },
      {
        metric: 'Required (90%)',
        Baseline: required,
        Simulated: required,
      },
      {
        metric: 'Projected Leaves',
        Baseline: baseLeaves,
        Simulated: Math.max(0, baseLeaves - savedLeaves),
      },
      {
        metric: 'Projected Attrition',
        Baseline: baseAttrition,
        Simulated: Math.max(0, baseAttrition - savedAttrition),
      },
    ];

    return {
      active,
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
        toast.success('Leave request rejected');
      }
    } catch {
      toast.error(`Failed to ${decision} leave request`);
    } finally {
      setProcessingLeaveId(null);
    }
  };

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

        {/* Desktop Header */}
        <header className="hidden md:flex bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 px-6 lg:px-8 py-4 items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-[#8B0000]/10 dark:bg-red-500/15 flex items-center justify-center text-[#8B0000] dark:text-red-400">
              <Compass className="w-5 h-5" />
            </div>
            <div>
              <h1 className="text-xl lg:text-2xl font-bold text-slate-900 dark:text-white tracking-tight">
                Workforce Decision Support
              </h1>
              <p className="text-xs lg:text-sm text-slate-500 dark:text-slate-400">
                Actionable staffing reallocation, leave impact governance, retention playbooks &amp; what-if simulation
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <div className="inline-flex rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-100 dark:bg-slate-800 p-1">
              {[7, 14, 30].map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setHorizonDays(d)}
                  className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-all ${
                    horizonDays === d
                      ? 'bg-[#8B0000] text-white shadow-sm'
                      : 'text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white'
                  }`}
                >
                  {d} Days
                </button>
              ))}
            </div>

            <button
              type="button"
              onClick={handleForceRefresh}
              disabled={isFetching || isRefreshing}
              className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-xs font-semibold text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${(isFetching || isRefreshing) ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          </div>
        </header>

        {/* Mobile Horizon Controls */}
        <div className="md:hidden px-4 pt-3 flex items-center justify-between gap-2">
          <div className="inline-flex rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-1">
            {[7, 14, 30].map((d) => (
              <button
                key={d}
                type="button"
                onClick={() => setHorizonDays(d)}
                className={`px-2.5 py-1 text-xs font-semibold rounded-md ${
                  horizonDays === d
                    ? 'bg-[#8B0000] text-white'
                    : 'text-slate-600 dark:text-slate-300'
                }`}
              >
                {d}d
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={handleForceRefresh}
            disabled={isFetching || isRefreshing}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs font-semibold"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${(isFetching || isRefreshing) ? 'animate-spin' : ''}`} />
            Sync
          </button>
        </div>

        <main className="flex-1 p-4 md:p-6 lg:p-8 pb-28 lg:pb-10 space-y-6">
          {isLoading ? (
            <SkeletonModelDetail />
          ) : isError ? (
            <div className="bg-white dark:bg-slate-900 border border-red-200 dark:border-red-900/50 rounded-2xl p-8 text-center space-y-3">
              <AlertTriangle className="w-10 h-10 text-red-500 mx-auto" />
              <h2 className="text-lg font-bold">Unable to load workforce decision models</h2>
              <p className="text-sm text-slate-500 dark:text-slate-400">
                Please verify your connection and retry to generate staffing and retention recommendations.
              </p>
              <button
                type="button"
                onClick={() => refetch()}
                className="px-4 py-2 rounded-lg bg-[#8B0000] text-white text-sm font-semibold hover:bg-red-800"
              >
                Retry
              </button>
            </div>
          ) : (
            <>
              {/* Executive KPI Strip */}
              <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-4 shadow-sm">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                      Network Readiness
                    </span>
                    <TrendingUp className="w-4 h-4 text-emerald-500" />
                  </div>
                  <div className="mt-2 flex items-baseline gap-2">
                    <span className="text-2xl font-bold text-slate-900 dark:text-white">
                      {staffingRisk?.coverage_pct ?? 100}%
                    </span>
                    <span className="text-xs text-slate-500 dark:text-slate-400">
                      of 90% shift target
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                    {staffingRisk?.total_estimated_available ?? 0} available vs {staffingRisk?.total_required_workers ?? 0} required
                  </p>
                </div>

                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-4 shadow-sm">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                      Hubs Needing Action
                    </span>
                    <ShieldAlert className="w-4 h-4 text-red-500" />
                  </div>
                  <div className="mt-2 flex items-baseline gap-2">
                    <span className="text-2xl font-bold text-slate-900 dark:text-white">
                      {criticalAndHighHubsCount}
                    </span>
                    <span className="text-xs text-slate-500 dark:text-slate-400">
                      Critical / High deficit
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                    {reallocationPlan.totalMoved} staff can be shifted from surplus hubs
                  </p>
                </div>

                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-4 shadow-sm">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                      Pending Leave Impact
                    </span>
                    <CalendarClock className="w-4 h-4 text-amber-500" />
                  </div>
                  <div className="mt-2 flex items-baseline gap-2">
                    <span className="text-2xl font-bold text-slate-900 dark:text-white">
                      {pendingLeaves.length}
                    </span>
                    <span className="text-xs text-slate-500 dark:text-slate-400">
                      ({holdLeavesCount} in shortage hubs)
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                    Forecasted {leaveDemand?.predicted_leave_requests ?? 0} total leaves in {horizonDays}d
                  </p>
                </div>

                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-4 shadow-sm">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                      Retention Priority
                    </span>
                    <Users className="w-4 h-4 text-purple-500" />
                  </div>
                  <div className="mt-2 flex items-baseline gap-2">
                    <span className="text-2xl font-bold text-slate-900 dark:text-white">
                      {attrition?.high_risk_count ?? 0}
                    </span>
                    <span className="text-xs text-slate-500 dark:text-slate-400">
                      High-risk (+{attrition?.medium_risk_count ?? 0} watch)
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                    Active workforce analyzed: {attrition?.total_analyzed ?? 0}
                  </p>
                </div>
              </div>

              {/* Navigation Pills for Decision Modules */}
              <div className="flex flex-wrap gap-2 border-b border-slate-200 dark:border-slate-800 pb-3">
                {[
                  { id: 'reallocation' as DecisionTab, label: 'Action Queue & Reallocation', icon: ArrowRightLeft },
                  { id: 'leave_matrix' as DecisionTab, label: `Leave Decision Matrix (${pendingLeaves.length})`, icon: CalendarClock },
                  { id: 'retention' as DecisionTab, label: `Retention Advisor (${retentionCandidates.length})`, icon: UserCheck },
                  { id: 'simulator' as DecisionTab, label: 'What-If Simulator', icon: Sliders },
                ].map((tab) => {
                  const Icon = tab.icon;
                  const active = activeTab === tab.id;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setActiveTab(tab.id)}
                      className={`inline-flex items-center gap-2 px-4 py-2 rounded-xl text-xs sm:text-sm font-semibold transition-all ${
                        active
                          ? 'bg-[#8B0000] dark:bg-red-600 text-white shadow-sm'
                          : 'bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800'
                      }`}
                    >
                      <Icon className="w-4 h-4" />
                      {tab.label}
                    </button>
                  );
                })}
              </div>

              {/* TAB 1: ACTION QUEUE & REALLOCATION */}
              {activeTab === 'reallocation' && (
                <div className="space-y-6">
                  {/* Prioritized Decision Cards */}
                  <section className="space-y-3">
                    <div className="flex items-center justify-between">
                      <h2 className="text-base font-bold text-slate-900 dark:text-white flex items-center gap-2">
                        <Sparkles className="w-4 h-4 text-[#8B0000] dark:text-red-400" />
                        Prioritized Workforce Decisions ({horizonDays}-Day Window)
                      </h2>
                      <button
                        type="button"
                        onClick={() => navigate(`${basePath}/predictions`)}
                        className="text-xs font-semibold text-[#8B0000] dark:text-red-400 hover:underline inline-flex items-center gap-1"
                      >
                        Open Model Details <ExternalLink className="w-3.5 h-3.5" />
                      </button>
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      {actionQueue.map((item) => (
                        <div
                          key={item.id}
                          className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-4 flex flex-col justify-between gap-3 shadow-sm"
                        >
                          <div className="space-y-2">
                            <div className="flex items-center justify-between gap-2">
                              <span
                                className={`text-[10px] font-bold px-2.5 py-0.5 rounded-full border ${PRIORITY_STYLES[item.priority]}`}
                              >
                                {item.priority}
                              </span>
                              <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
                                {item.category}
                              </span>
                            </div>
                            <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                              {item.title}
                            </h3>
                            <p className="text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
                              {item.rationale}
                            </p>
                          </div>

                          <div className="pt-2 border-t border-slate-100 dark:border-slate-800 flex justify-end">
                            <button
                              type="button"
                              onClick={() => navigate(item.targetPath)}
                              className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#8B0000] dark:text-red-400 hover:underline"
                            >
                              {item.actionLabel} <ExternalLink className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </section>

                  {/* Recommended Cross-Hub Transfers */}
                  <section className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm space-y-4">
                    <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                      <div>
                        <h2 className="text-base font-bold text-slate-900 dark:text-white">
                          Suggested Standby Rider &amp; Staff Reallocation
                        </h2>
                        <p className="text-xs text-slate-500 dark:text-slate-400">
                          Automatically pairs delivery centers with buffer capacity (+gap) to centers below the 90% coverage target (-gap).
                        </p>
                      </div>
                      {reallocationPlan.uncoveredShortage > 0 && (
                        <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300">
                          Uncovered Deficit: {reallocationPlan.uncoveredShortage} OCW needed
                        </span>
                      )}
                    </div>

                    {reallocationPlan.moves.length === 0 ? (
                      <div className="rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-700 p-4 text-xs text-slate-600 dark:text-slate-300 flex items-center gap-2">
                        <CheckCircle2 className="w-4 h-4 text-emerald-500 shrink-0" />
                        {hubRecords.some((h) => Number(h.staffing_gap) < 0)
                          ? 'No surplus hubs currently have buffer workers to transfer. Activate OCW standby riders or use the What-If Simulator.'
                          : 'No hub shortages detected — all delivery centers meet or exceed their 90% shift coverage target.'}
                      </div>
                    ) : (
                      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                        {reallocationPlan.moves.map((move, idx) => (
                          <div
                            key={`${move.fromHub}-${move.toHub}-${idx}`}
                            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/50 p-3.5 space-y-2"
                          >
                            <div className="flex items-center justify-between">
                              <span className="text-xs font-bold text-[#8B0000] dark:text-red-400">
                                Shift {move.workers} Worker{move.workers > 1 ? 's' : ''}
                              </span>
                              <span
                                className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${
                                  HUB_RISK_BADGE[move.recipientRisk] || HUB_RISK_BADGE.Medium
                                }`}
                              >
                                Target: {move.recipientRisk}
                              </span>
                            </div>
                            <div className="text-xs space-y-1">
                              <div className="flex justify-between">
                                <span className="text-slate-500 dark:text-slate-400">From (Surplus):</span>
                                <span className="font-semibold text-slate-900 dark:text-white">
                                  {move.fromHub} (+{move.donorSurplusBefore})
                                </span>
                              </div>
                              <div className="flex justify-between">
                                <span className="text-slate-500 dark:text-slate-400">To (Deficit):</span>
                                <span className="font-semibold text-slate-900 dark:text-white">
                                  {move.toHub} (-{move.recipientDeficitBefore})
                                </span>
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {/* Hub Decision Table */}
                    <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
                      <table className="w-full text-xs text-left">
                        <thead className="bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 uppercase">
                          <tr>
                            <th className="px-3 py-2.5">Delivery Center</th>
                            <th className="px-3 py-2.5 text-right">Active</th>
                            <th className="px-3 py-2.5 text-right">Req (90%)</th>
                            <th className="px-3 py-2.5 text-right">Avail</th>
                            <th className="px-3 py-2.5 text-right">Net Gap</th>
                            <th className="px-3 py-2.5">Tier</th>
                            <th className="px-3 py-2.5">Recommended Operational Response</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                          {hubRecords.map((h) => (
                            <tr key={h.hub_id || h.hub_name} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                              <td className="px-3 py-2.5 font-semibold text-slate-900 dark:text-white">
                                {h.hub_name || h.hub}
                              </td>
                              <td className="px-3 py-2.5 text-right">{h.current_active}</td>
                              <td className="px-3 py-2.5 text-right">{h.required_workers}</td>
                              <td className="px-3 py-2.5 text-right">{h.estimated_available}</td>
                              <td
                                className={`px-3 py-2.5 text-right font-bold ${
                                  Number(h.staffing_gap) < 0
                                    ? 'text-red-600 dark:text-red-400'
                                    : 'text-emerald-600 dark:text-emerald-400'
                                }`}
                              >
                                {Number(h.staffing_gap) > 0 ? `+${h.staffing_gap}` : h.staffing_gap}
                              </td>
                              <td className="px-3 py-2.5">
                                <span
                                  className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                                    HUB_RISK_BADGE[h.risk_level] || HUB_RISK_BADGE.Balanced
                                  }`}
                                >
                                  {h.risk_level}
                                </span>
                              </td>
                              <td className="px-3 py-2.5 text-slate-600 dark:text-slate-300">
                                {h.recommended_action}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                </div>
              )}

              {/* TAB 2: LEAVE DECISION MATRIX */}
              {activeTab === 'leave_matrix' && (
                <section className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm space-y-4">
                  <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                    <div>
                      <h2 className="text-base font-bold text-slate-900 dark:text-white">
                        Pending Leave Requests — Staffing Impact Guidance
                      </h2>
                      <p className="text-xs text-slate-500 dark:text-slate-400">
                        Evaluates each pending leave request against its delivery center&apos;s predicted staffing gap so HR and Admin can approve safely or defer during shortages.
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => navigate(`${basePath}/leave-requests`)}
                      className="text-xs font-semibold text-[#8B0000] dark:text-red-400 hover:underline inline-flex items-center gap-1"
                    >
                      Manage All Leave Requests <ExternalLink className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  {leavesLoading ? (
                    <p className="text-xs text-slate-500 py-6 text-center">Loading pending leave requests...</p>
                  ) : enrichedPendingLeaves.length === 0 ? (
                    <div className="rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-700 p-6 text-center text-xs text-slate-500 dark:text-slate-400">
                      No pending leave requests awaiting decision right now.
                    </div>
                  ) : (
                    <div className="space-y-3">
                      {enrichedPendingLeaves.map((lv: any) => (
                        <div
                          key={lv.id}
                          className="rounded-xl border border-slate-200 dark:border-slate-700 p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4 bg-slate-50/70 dark:bg-slate-800/40"
                        >
                          <div className="space-y-1.5 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-sm font-bold text-slate-900 dark:text-white">
                                {lv.employee_name || 'Employee'}
                              </span>
                              <span className="text-[11px] font-semibold px-2 py-0.5 rounded-md bg-slate-200 dark:bg-slate-700 text-slate-700 dark:text-slate-200">
                                {lv.leave_type}
                              </span>
                              <span className={`text-[11px] font-bold px-2.5 py-0.5 rounded-full ${lv.badgeClass}`}>
                                {lv.recommendation}
                              </span>
                            </div>
                            <p className="text-xs text-slate-500 dark:text-slate-400">
                              Dates: <strong className="text-slate-700 dark:text-slate-200">{lv.start_date}</strong> to{' '}
                              <strong className="text-slate-700 dark:text-slate-200">{lv.end_date}</strong> &bull; Hub:{' '}
                              <strong className="text-slate-700 dark:text-slate-200">{lv.hubName}</strong> ({lv.hubLevel})
                            </p>
                            <p className="text-xs text-slate-600 dark:text-slate-300">{lv.rationale}</p>
                            {lv.reason && (
                              <p className="text-[11px] italic text-slate-500 dark:text-slate-400">
                                Reason: &ldquo;{lv.reason}&rdquo;
                              </p>
                            )}
                          </div>

                          <div className="flex items-center gap-2 shrink-0">
                            <button
                              type="button"
                              disabled={processingLeaveId === lv.id}
                              onClick={() => handleLeaveDecision(lv.id, 'approve')}
                              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold disabled:opacity-50"
                            >
                              <CheckCircle2 className="w-3.5 h-3.5" /> Approve
                            </button>
                            <button
                              type="button"
                              disabled={processingLeaveId === lv.id}
                              onClick={() => handleLeaveDecision(lv.id, 'reject')}
                              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-red-600 hover:bg-red-700 text-white text-xs font-semibold disabled:opacity-50"
                            >
                              <XCircle className="w-3.5 h-3.5" /> Defer / Reject
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </section>
              )}

              {/* TAB 3: RETENTION ADVISOR */}
              {activeTab === 'retention' && (
                <section className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm space-y-4">
                  <div>
                    <h2 className="text-base font-bold text-slate-900 dark:text-white">
                      Retention &amp; Workload Intervention Playbook
                    </h2>
                    <p className="text-xs text-slate-500 dark:text-slate-400">
                      Recommended supervisor actions for Active riders and warehouse staff flagged as High or Medium attrition risk.
                    </p>
                  </div>

                  {retentionCandidates.length === 0 ? (
                    <div className="rounded-xl bg-emerald-50 dark:bg-emerald-900/20 border border-emerald-200 dark:border-emerald-800 p-6 text-center text-xs text-emerald-700 dark:text-emerald-300">
                      All evaluated active employees are currently in the Low Risk tier.
                    </div>
                  ) : (
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      {retentionCandidates.map((emp: any) => {
                        const playbook = getRetentionPlaybook(emp);
                        return (
                          <div
                            key={emp.employee_id}
                            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50/70 dark:bg-slate-800/40 p-4 flex flex-col justify-between gap-3"
                          >
                            <div className="space-y-1.5">
                              <div className="flex items-center justify-between gap-2">
                                <div>
                                  <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                                    {emp.name}
                                  </h3>
                                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                                    {emp.role} &bull; {emp.hub}
                                  </p>
                                </div>
                                <span
                                  className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold ${
                                    emp.risk_level === 'High'
                                      ? 'bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300'
                                      : 'bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300'
                                  }`}
                                >
                                  {emp.resignation_probability_pct}% ({emp.risk_level})
                                </span>
                              </div>

                              <div className="flex flex-wrap gap-2 text-[11px] text-slate-600 dark:text-slate-300 pt-1">
                                <span className="px-2 py-0.5 rounded bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                                  Tag: <strong>{playbook.tag}</strong>
                                </span>
                                <span className="px-2 py-0.5 rounded bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                                  OT: {emp.overtime_hours}h
                                </span>
                                <span className="px-2 py-0.5 rounded bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                                  Att: {emp.attendance_rate}%
                                </span>
                              </div>

                              <p className="text-xs text-slate-700 dark:text-slate-200 pt-1">
                                <strong>Recommended Action:</strong> {playbook.intervention}
                              </p>
                            </div>

                            <div className="flex justify-end pt-2 border-t border-slate-200/70 dark:border-slate-700/70">
                              <button
                                type="button"
                                onClick={() => navigate(`${basePath}/employees/${emp.employee_id}`)}
                                className="inline-flex items-center gap-1 text-xs font-semibold text-[#8B0000] dark:text-red-400 hover:underline"
                              >
                                View Profile <ExternalLink className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </section>
              )}

              {/* TAB 4: WHAT-IF SIMULATOR */}
              {activeTab === 'simulator' && (
                <section className="grid grid-cols-1 lg:grid-cols-12 gap-6">
                  {/* Controls */}
                  <div className="lg:col-span-5 bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm space-y-5">
                    <div>
                      <h2 className="text-base font-bold text-slate-900 dark:text-white">
                        Workforce &ldquo;What-If&rdquo; Scenario Simulator
                      </h2>
                      <p className="text-xs text-slate-500 dark:text-slate-400">
                        Test hiring/OCW dispatch, leave deferrals, and retention programs before applying them.
                      </p>
                    </div>

                    <div className="space-y-1.5">
                      <label className="text-xs font-semibold text-slate-600 dark:text-slate-300">
                        Scope (Network or Specific Hub)
                      </label>
                      <select
                        value={simHubName}
                        onChange={(e) => setSimHubName(e.target.value)}
                        aria-label="Simulation scope hub"
                        className="w-full h-10 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 px-3 text-xs font-medium"
                      >
                        <option value="ALL">All Delivery Centers (Network-wide)</option>
                        {hubRecords.map((h) => (
                          <option key={h.hub_id || h.hub_name} value={h.hub_name || h.hub}>
                            {h.hub_name || h.hub} ({h.risk_level})
                          </option>
                        ))}
                      </select>
                    </div>

                    <div className="space-y-1.5">
                      <div className="flex justify-between text-xs">
                        <span className="font-semibold text-slate-700 dark:text-slate-300">
                          Add Standby / OCW Workers
                        </span>
                        <span className="font-bold text-[#8B0000] dark:text-red-400">
                          +{extraOcwRiders} staff
                        </span>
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

                    <div className="space-y-1.5">
                      <div className="flex justify-between text-xs">
                        <span className="font-semibold text-slate-700 dark:text-slate-300">
                          Defer Non-Urgent Leaves
                        </span>
                        <span className="font-bold text-[#8B0000] dark:text-red-400">
                          {leaveHoldPct}% (+{simulation.savedLeaves} staff)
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

                    <div className="space-y-1.5">
                      <div className="flex justify-between text-xs">
                        <span className="font-semibold text-slate-700 dark:text-slate-300">
                          Retention Intervention Impact
                        </span>
                        <span className="font-bold text-[#8B0000] dark:text-red-400">
                          {retentionGainPct}% (+{simulation.savedAttrition} retained)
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

                    <div className="rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 p-3.5 text-xs space-y-1">
                      <div className="flex justify-between">
                        <span className="text-slate-500 dark:text-slate-400">
                          Est. OCW Dispatch Cost ({horizonDays}d):
                        </span>
                        <span className="font-bold text-slate-900 dark:text-white">
                          &#8369;{simulation.estimatedOcwCost.toLocaleString()}
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-500 dark:text-slate-400">
                        Calculated at &#8369;650/day standby rider rate across the {horizonDays}-day planning horizon.
                      </p>
                    </div>
                  </div>

                  {/* Output Comparison */}
                  <div className="lg:col-span-7 bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm space-y-5">
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                      <div className="rounded-xl border border-slate-200 dark:border-slate-700 p-3">
                        <p className="text-[11px] text-slate-500 dark:text-slate-400 font-semibold uppercase">
                          Coverage %
                        </p>
                        <div className="mt-1 flex items-baseline gap-2">
                          <span className="text-lg font-bold text-slate-400 line-through">
                            {simulation.baseCoverage}%
                          </span>
                          <span className="text-xl font-bold text-emerald-600 dark:text-emerald-400">
                            {simulation.simCoverage}%
                          </span>
                        </div>
                      </div>

                      <div className="rounded-xl border border-slate-200 dark:border-slate-700 p-3">
                        <p className="text-[11px] text-slate-500 dark:text-slate-400 font-semibold uppercase">
                          Net Staffing Gap
                        </p>
                        <div className="mt-1 flex items-baseline gap-2">
                          <span className="text-lg font-bold text-slate-400 line-through">
                            {simulation.baseGap > 0 ? `+${simulation.baseGap}` : simulation.baseGap}
                          </span>
                          <span
                            className={`text-xl font-bold ${
                              simulation.simGap < 0
                                ? 'text-red-600 dark:text-red-400'
                                : 'text-emerald-600 dark:text-emerald-400'
                            }`}
                          >
                            {simulation.simGap > 0 ? `+${simulation.simGap}` : simulation.simGap}
                          </span>
                        </div>
                      </div>

                      <div className="rounded-xl border border-slate-200 dark:border-slate-700 p-3">
                        <p className="text-[11px] text-slate-500 dark:text-slate-400 font-semibold uppercase">
                          Available vs Target
                        </p>
                        <div className="mt-1 text-xl font-bold text-slate-900 dark:text-white">
                          {simulation.simAvailable} / {simulation.required}
                        </div>
                      </div>
                    </div>

                    <div className="h-[270px] w-full">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={simulation.chartData} margin={{ top: 10, right: 16, left: 0, bottom: 5 }}>
                          <CartesianGrid strokeDasharray="3 3" opacity={0.2} />
                          <XAxis dataKey="metric" tick={{ fontSize: 11 }} />
                          <YAxis tick={{ fontSize: 11 }} />
                          <Tooltip />
                          <Legend />
                          <Bar dataKey="Baseline" fill="#94a3b8" radius={[6, 6, 0, 0]} />
                          <Bar dataKey="Simulated" fill="#8B0000" radius={[6, 6, 0, 0]} />
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                </section>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
};

export default DecisionSupportPage;
