import React, { useMemo, useRef, useState, useEffect } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { useAuth } from '@/hooks/useAuth';
import { QUERY_KEYS } from '@/constants/api';
import {
  Bot,
  MessageSquare,
  Send,
  X,
  ArrowRight,
  RotateCcw,
  Sparkles,
} from 'lucide-react';

interface ChatAction {
  label: string;
  path: string;
  state?: Record<string, unknown>;
}

interface ChatMessage {
  id: string;
  sender: 'bot' | 'user';
  text: string;
  actions?: ChatAction[];
  timestamp: string;
}

interface KnowledgeEntry {
  id: string;
  keywords: string[];
  roles: Array<'admin' | 'hr' | 'employee'>;
  title: string;
  answer: (ctx: { role: 'admin' | 'hr' | 'employee'; basePath: string }) => string;
  action: (ctx: { role: 'admin' | 'hr' | 'employee'; basePath: string }) => ChatAction;
}

const KNOWLEDGE_BASE: KnowledgeEntry[] = [
  {
    id: 'decision-support',
    keywords: [
      'decision support',
      'decision',
      'reallocate',
      'reallocation',
      'what if',
      'what-if',
      'simulator',
      'retention',
      'playbook',
      'standby',
      'action queue',
    ],
    roles: ['admin', 'hr'],
    title: 'Decision Support',
    answer: () =>
      'You can open **Decision Support** from the left Sidebar (or the mobile menu launcher). It provides a Prioritized Action Queue, Cross-Hub Standby Reallocation suggestions, a Pending Leave Impact Matrix, Retention Playbooks, and an interactive What-If Scenario Simulator.',
    action: ({ basePath }) => ({
      label: 'Open Decision Support',
      path: `${basePath}/decision-support`,
    }),
  },
  {
    id: 'predictions',
    keywords: [
      'prediction',
      'predictions',
      'attrition',
      'resign',
      'leave demand',
      'staffing risk',
      'forecast',
      'machine learning',
      'ml',
      'ai',
    ],
    roles: ['admin', 'hr'],
    title: 'Workforce Predictions',
    answer: () =>
      'Go to **Predictions** in the Sidebar to inspect the 3 predictive models: **Attrition Risk** (per-employee scores & drivers), **Leave Demand** (7/14/30-day daily & hub forecasts), and **Staffing Risk** (90% shift coverage gaps by delivery center).',
    action: ({ basePath }) => ({
      label: 'Go to Predictions',
      path: `${basePath}/predictions`,
    }),
  },
  {
    id: 'attendance',
    keywords: [
      'attendance',
      'clock in',
      'clock out',
      'dtr',
      'time in',
      'time out',
      'late',
      'absent',
      'manual attendance',
      'import',
    ],
    roles: ['admin', 'hr', 'employee'],
    title: 'Attendance & DTR',
    answer: ({ role }) =>
      role === 'employee'
        ? 'You can view your daily clock-in/out logs and attendance analytics under the **Attendance** tab in your Employee Dashboard, or open your full Attendance History page.'
        : 'Open **Attendance** in the left Sidebar to view daily Automatic and Manual clock-in/out records, inspect clock-in photos, approve attendance, or bulk-import manual DTR sheets.',
    action: ({ role, basePath }) =>
      role === 'employee'
        ? { label: 'View My Attendance', path: '/employee/attendance' }
        : { label: 'Go to Attendance', path: `${basePath}/attendance` },
  },
  {
    id: 'payroll',
    keywords: [
      'payroll',
      'payslip',
      'salary',
      'pay',
      'deduction',
      'sss',
      'philhealth',
      'pagibig',
      'overtime',
      'net pay',
      'csv',
    ],
    roles: ['admin', 'hr', 'employee'],
    title: 'Payroll & Payslips',
    answer: ({ role }) =>
      role === 'employee'
        ? 'You can view and download your payslips in the **Payslip** section of your Employee Dashboard.'
        : 'Open **Payroll** in the left Sidebar to review cutoff payslips grouped by Delivery Center, inspect earnings & government deductions, edit records, or export hub payroll CSVs.',
    action: ({ role, basePath }) =>
      role === 'employee'
        ? { label: 'Open My Payslips', path: '/employee', state: { activeSection: 'payroll' } }
        : { label: 'Go to Payroll', path: `${basePath}/payslip` },
  },
  {
    id: 'leave-requests',
    keywords: ['leave', 'vacation', 'sick leave', 'time off', 'approve leave', 'file leave'],
    roles: ['admin', 'hr', 'employee'],
    title: 'Leave Requests',
    answer: ({ role }) =>
      role === 'employee'
        ? 'Go to the **Leave Request** section in your Employee Dashboard to submit a new leave request with attachments or check your leave history.'
        : 'In the left Sidebar, expand **Employee Request → Leave Request** to approve or reject pending employee leave requests.',
    action: ({ role, basePath }) =>
      role === 'employee'
        ? { label: 'Open Leave Request', path: '/employee', state: { activeSection: 'leave' } }
        : { label: 'Go to Leave Requests', path: `${basePath}/leave-requests` },
  },
  {
    id: 'edit-requests',
    keywords: ['edit request', 'info request', 'change info', 'update profile', 'modify'],
    roles: ['admin', 'hr', 'employee'],
    title: 'Information Edit Requests',
    answer: ({ role }) =>
      role === 'employee'
        ? 'Go to the **Information** section in your Employee Dashboard to view your profile or submit an information edit request.'
        : 'Expand **Employee Request → Information Edit Request** in the Sidebar to review and approve/reject employee profile change requests.',
    action: ({ role, basePath }) =>
      role === 'employee'
        ? { label: 'Open My Information', path: '/employee', state: { activeSection: 'information' } }
        : { label: 'Go to Edit Requests', path: `${basePath}/edit-requests` },
  },
  {
    id: 'applications',
    keywords: ['application', 'applicant', 'recruit', 'hiring', 'candidate', 'job'],
    roles: ['admin', 'hr'],
    title: 'Application Requests',
    answer: () =>
      'Expand **Employee Request → Application Request** in the Sidebar to review submitted job applications and onboard approved applicants.',
    action: ({ basePath }) => ({
      label: 'Go to Application Requests',
      path: `${basePath}/application-requests`,
    }),
  },
  {
    id: 'hubs',
    keywords: [
      'delivery center',
      'hub',
      'hubs',
      'map',
      'location',
      'live location',
      'route',
      'weather',
      'gps',
      'rider location',
    ],
    roles: ['admin', 'hr'],
    title: 'Delivery Centers & Map',
    answer: () =>
      'Open **Delivery Centers** in the Sidebar to manage hubs, inspect hub employee counts, view live rider/sorter GPS locations, check hub weather, and compute travel routes.',
    action: ({ basePath }) => ({
      label: 'Go to Delivery Centers',
      path: `${basePath}/hubs`,
    }),
  },
  {
    id: 'employees',
    keywords: ['employee', 'employees', 'staff', 'rider', 'sorter', 'add employee', 'online now', 'resigned'],
    roles: ['admin', 'hr'],
    title: 'Employees',
    answer: () =>
      'Go to **Employees** in the Sidebar to search Current or Resigned staff, see who is **Online Now**, view detailed profiles, or add a new employee.',
    action: ({ basePath }) => ({
      label: 'Go to Employees',
      path: `${basePath}/employees`,
    }),
  },
  {
    id: 'access-control',
    keywords: ['access control', 'permission', 'lock', 'unlock', 'password', 'reset password', 'login access'],
    roles: ['admin', 'hr'],
    title: 'Access Control',
    answer: () =>
      'Open **Access Control** in the Sidebar to lock/unlock employee accounts, reset passwords, toggle login/edit permissions, and configure HR hub permissions.',
    action: ({ basePath }) => ({
      label: 'Go to Access Control',
      path: `${basePath}/access-control`,
    }),
  },
  {
    id: 'payment-accounts',
    keywords: ['payment account', 'gcash', 'maya', 'bank', 'qr', 'disbursement', 'payout'],
    roles: ['admin', 'hr', 'employee'],
    title: 'Payment Accounts',
    answer: ({ role }) =>
      role === 'employee'
        ? 'You can manage your GCash, Maya, or bank payout details in the **Payment Account** section of your Employee Dashboard.'
        : 'Open **Payment Account** in the Sidebar to view and manage employee disbursement accounts (GCash, Maya, Bank) and QR codes.',
    action: ({ role, basePath }) =>
      role === 'employee'
        ? { label: 'Open My Payment Account', path: '/employee', state: { activeSection: 'payment_account' } }
        : { label: 'Go to Payment Accounts', path: `${basePath}/payment-accounts` },
  },
  {
    id: 'documents',
    keywords: ['document', 'id scanner', 'id', 'tin', 'sss', 'resume', 'license', 'upload'],
    roles: ['employee'],
    title: "Documents & ID's",
    answer: () =>
      "Open **Documents and ID's** in your Employee Dashboard sidebar to view uploaded files, scan Philippine IDs, or check your government ID records.",
    action: () => ({
      label: "Open Documents & ID's",
      path: '/employee',
      state: { activeSection: 'documents' },
    }),
  },
  {
    id: 'activity-logs',
    keywords: ['activity log', 'audit', 'history', 'logs', 'actions log'],
    roles: ['admin', 'hr'],
    title: 'Activity Logs',
    answer: () =>
      'Go to **Activity Logs** in the Sidebar to inspect the audit trail of logins, employee updates, payroll changes, and leave approvals.',
    action: ({ basePath }) => ({
      label: 'Go to Activity Logs',
      path: `${basePath}/activity-logs`,
    }),
  },
  {
    id: 'security-alerts',
    keywords: ['security', 'alert', 'alerts', 'failed login', 'suspicious', 'threat'],
    roles: ['admin', 'hr'],
    title: 'Security Alerts',
    answer: () =>
      'Go to **Security Alerts** in the Sidebar to monitor failed login attempts and unresolved system security events.',
    action: ({ basePath }) => ({
      label: 'Go to Security Alerts',
      path: `${basePath}/security-alerts`,
    }),
  },
  {
    id: 'dashboard',
    keywords: ['dashboard', 'overview', 'summary', 'chart', 'kpi', 'home'],
    roles: ['admin', 'hr', 'employee'],
    title: 'Dashboard Overview',
    answer: ({ role }) =>
      role === 'employee'
        ? 'Click **Overview** in your Employee Dashboard sidebar to see your profile summary, attendance status, and recent updates.'
        : 'Click **Dashboard** in the Sidebar for the live network overview: active headcount, 30-day attendance trends, delivery center charts, live map, and top employees.',
    action: ({ role, basePath }) => ({
      label: 'Go to Dashboard',
      path: role === 'employee' ? '/employee' : basePath,
    }),
  },
];

const formatTime = () =>
  new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

export const SystemChatbot: React.FC = () => {
  const { user, employee } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();

  const rawRole = (user?.role || employee?.role || 'Employee').toString().toLowerCase();
  const role: 'admin' | 'hr' | 'employee' = rawRole.includes('admin')
    ? 'admin'
    : rawRole.includes('hr')
    ? 'hr'
    : 'employee';
  const basePath = role === 'hr' ? '/hr' : role === 'admin' ? '/admin' : '/employee';

  const [isOpen, setIsOpen] = useState(false);
  const [input, setInput] = useState('');
  const [messages, setMessages] = useState<ChatMessage[]>(() => [
    {
      id: 'welcome',
      sender: 'bot',
      text: `Hi${user?.username ? ` ${user.username}` : ''}! I'm the **ManpoLink System Guide**. Ask me where to find any feature (e.g., *"Where can I see payslips?"*, *"How does Decision Support work?"*, or *"Check live workforce status"*).`,
      timestamp: formatTime(),
    },
  ]);

  const listEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (isOpen) {
      listEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
  }, [messages, isOpen]);

  const quickPrompts = useMemo(() => {
    if (role === 'employee') {
      return [
        'Where can I see my attendance?',
        'Where are my payslips?',
        'How do I file a leave request?',
        'Where is my payment account?',
      ];
    }
    return [
      'Where is Decision Support?',
      'Where can I see attendance?',
      'Show live workforce status',
      'Where can I see payslips?',
    ];
  }, [role]);

  const buildBotReply = (query: string): { text: string; actions?: ChatAction[] } => {
    const q = query.trim().toLowerCase();

    // Live status summary from cached React Query data (Admin/HR)
    if (
      role !== 'employee' &&
      (q.includes('status') ||
        q.includes('how many') ||
        q.includes('shortage') ||
        q.includes('summary') ||
        q.includes('live'))
    ) {
      const analytics: any = queryClient.getQueryData([QUERY_KEYS.DASHBOARD_ANALYTICS, undefined]);
      const predictions: any = queryClient.getQueryData(QUERY_KEYS.PREDICTIONS_OVERVIEW(14));
      if (analytics || predictions) {
        const parts: string[] = [];
        if (analytics) {
          parts.push(
            `• **Workforce:** ${analytics.active_employees ?? 0} active out of ${analytics.total_employees ?? 0} total employees across ${analytics.total_hubs ?? 0} delivery centers (${analytics.online_count ?? 0} online now).`
          );
          if (analytics.leave_overview) {
            parts.push(`• **Pending Leave Requests:** ${analytics.leave_overview.pending ?? 0}.`);
          }
        }
        if (predictions?.staffing_risk) {
          const sr = predictions.staffing_risk;
          parts.push(
            `• **14-Day Staffing Readiness:** ${sr.coverage_pct ?? 100}% coverage (Net Gap: ${sr.total_staffing_gap > 0 ? `+${sr.total_staffing_gap}` : sr.total_staffing_gap}, Overall Risk: ${sr.overall_risk}).`
          );
        }
        if (predictions?.attrition) {
          parts.push(
            `• **Attrition Risk:** ${predictions.attrition.high_risk_count ?? 0} High-risk and ${predictions.attrition.medium_risk_count ?? 0} Medium-risk staff.`
          );
        }
        return {
          text: `Here is your current system snapshot:\n${parts.join('\n')}`,
          actions: [
            { label: 'Open Decision Support', path: `${basePath}/decision-support` },
            { label: 'Open Dashboard', path: basePath },
          ],
        };
      }
    }

    // Score matching knowledge entries for the current role
    const eligible = KNOWLEDGE_BASE.filter((entry) => entry.roles.includes(role));
    const scored = eligible
      .map((entry) => {
        let score = 0;
        for (const kw of entry.keywords) {
          if (q.includes(kw)) {
            score += kw.includes(' ') ? 3 : 2;
          }
        }
        return { entry, score };
      })
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score);

    if (scored.length > 0) {
      const top = scored[0].entry;
      const secondary = scored.slice(1, 3).map((s) => s.entry.action({ role, basePath }));
      return {
        text: top.answer({ role, basePath }),
        actions: [top.action({ role, basePath }), ...secondary],
      };
    }

    // Fallback directory help
    const availableTitles = eligible.slice(0, 6).map((e) => e.title).join(', ');
    return {
      text: `I can help you locate any module in ManpoLink! Try asking about: **${availableTitles}**, or type keywords like *"attendance"*, *"payslips"*, *"leave"*, *"hubs"*, *"predictions"*, or *"decision support"*.`,
      actions:
        role === 'employee'
          ? [
              { label: 'My Attendance', path: '/employee/attendance' },
              { label: 'My Payslips', path: '/employee', state: { activeSection: 'payroll' } },
            ]
          : [
              { label: 'Dashboard', path: basePath },
              { label: 'Decision Support', path: `${basePath}/decision-support` },
            ],
    };
  };

  const handleSend = (textOverride?: string) => {
    const content = (textOverride ?? input).trim();
    if (!content) return;

    const userMsg: ChatMessage = {
      id: `u-${Date.now()}`,
      sender: 'user',
      text: content,
      timestamp: formatTime(),
    };

    const reply = buildBotReply(content);
    const botMsg: ChatMessage = {
      id: `b-${Date.now() + 1}`,
      sender: 'bot',
      text: reply.text,
      actions: reply.actions,
      timestamp: formatTime(),
    };

    setMessages((prev) => [...prev, userMsg, botMsg]);
    if (!textOverride) setInput('');
  };

  const handleReset = () => {
    setMessages([
      {
        id: `welcome-${Date.now()}`,
        sender: 'bot',
        text: 'Conversation cleared. Ask me where to find any page or feature in the system!',
        timestamp: formatTime(),
      },
    ]);
  };

  const handleActionClick = (action: ChatAction) => {
    navigate(action.path, action.state ? { state: action.state } : undefined);
    if (window.innerWidth < 768) {
      setIsOpen(false);
    }
  };

  // Avoid colliding with the mobile "+ Add" FAB on /employees or /hubs
  const hasMobileFab =
    location.pathname.endsWith('/employees') || location.pathname.endsWith('/hubs');
  const mobileBottomClass = hasMobileFab
    ? 'bottom-44 md:bottom-24 lg:bottom-6'
    : 'bottom-24 lg:bottom-6';

  return (
    <div className={`fixed ${mobileBottomClass} right-4 lg:right-6 z-[9996] flex flex-col items-end`}>
      {/* Chat Panel */}
      {isOpen && (
        <div
          className="mb-3 w-[calc(100vw-2rem)] sm:w-[380px] max-h-[72vh] flex flex-col rounded-2xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 shadow-2xl overflow-hidden"
          role="dialog"
          aria-label="ManpoLink System Assistant"
        >
          {/* Header */}
          <div className="bg-gradient-to-r from-[#8B0000] to-red-700 text-white px-4 py-3 flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-xl bg-white/15 flex items-center justify-center">
                <Bot className="w-4 h-4" />
              </div>
              <div>
                <p className="text-sm font-bold leading-tight">ManpoLink Assistant</p>
                <p className="text-[11px] text-red-100 flex items-center gap-1">
                  <Sparkles className="w-3 h-3" /> System Guide &amp; Quick Navigation
                </p>
              </div>
            </div>

            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={handleReset}
                title="Clear conversation"
                className="p-1.5 rounded-lg hover:bg-white/15 transition-colors"
              >
                <RotateCcw className="w-4 h-4" />
              </button>
              <button
                type="button"
                onClick={() => setIsOpen(false)}
                title="Close assistant"
                className="p-1.5 rounded-lg hover:bg-white/15 transition-colors"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>

          {/* Messages */}
          <div className="flex-1 overflow-y-auto p-3.5 space-y-3 bg-slate-50 dark:bg-slate-950/60">
            {messages.map((msg) => (
              <div
                key={msg.id}
                className={`flex flex-col ${msg.sender === 'user' ? 'items-end' : 'items-start'}`}
              >
                <div
                  className={`max-w-[88%] rounded-2xl px-3.5 py-2.5 text-xs leading-relaxed whitespace-pre-line shadow-xs ${
                    msg.sender === 'user'
                      ? 'bg-[#8B0000] text-white rounded-br-sm'
                      : 'bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100 border border-slate-200 dark:border-slate-700 rounded-bl-sm'
                  }`}
                >
                  {msg.text.split(/(\*\*.*?\*\*|\*.*?\*)/g).map((part, idx) => {
                    if (part.startsWith('**') && part.endsWith('**')) {
                      return <strong key={idx}>{part.slice(2, -2)}</strong>;
                    }
                    if (part.startsWith('*') && part.endsWith('*')) {
                      return <em key={idx}>{part.slice(1, -1)}</em>;
                    }
                    return <span key={idx}>{part}</span>;
                  })}
                </div>

                {msg.actions && msg.actions.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 mt-1.5 max-w-[90%]">
                    {msg.actions.map((act, idx) => (
                      <button
                        key={`${msg.id}-act-${idx}`}
                        type="button"
                        onClick={() => handleActionClick(act)}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-semibold bg-red-50 dark:bg-red-900/30 text-[#8B0000] dark:text-red-300 border border-red-200 dark:border-red-800 hover:bg-red-100 dark:hover:bg-red-900/50 transition-colors"
                      >
                        {act.label}
                        <ArrowRight className="w-3 h-3" />
                      </button>
                    ))}
                  </div>
                )}

                <span className="text-[10px] text-slate-400 mt-1 px-1">{msg.timestamp}</span>
              </div>
            ))}
            <div ref={listEndRef} />
          </div>

          {/* Quick Prompt Chips */}
          <div className="px-3 py-2 border-t border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 flex gap-1.5 overflow-x-auto thin-scrollbar">
            {quickPrompts.map((prompt) => (
              <button
                key={prompt}
                type="button"
                onClick={() => handleSend(prompt)}
                className="shrink-0 px-2.5 py-1 rounded-full text-[11px] font-medium bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 hover:bg-red-50 hover:text-[#8B0000] dark:hover:bg-red-900/30 dark:hover:text-red-300 transition-colors"
              >
                {prompt}
              </button>
            ))}
          </div>

          {/* Input Bar */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleSend();
            }}
            className="p-2.5 border-t border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 flex items-center gap-2"
          >
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask where to find something..."
              aria-label="Ask ManpoLink Assistant"
              className="flex-1 h-9 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 px-3 text-xs text-slate-900 dark:text-white placeholder:text-slate-400 outline-none focus:ring-2 focus:ring-red-500/30 focus:border-[#8B0000]"
            />
            <button
              type="submit"
              disabled={!input.trim()}
              aria-label="Send message"
              className="w-9 h-9 rounded-xl bg-[#8B0000] hover:bg-red-800 text-white flex items-center justify-center transition-colors disabled:opacity-40"
            >
              <Send className="w-4 h-4" />
            </button>
          </form>
        </div>
      )}

      {/* Floating Toggle Button */}
      <button
        type="button"
        onClick={() => setIsOpen((prev) => !prev)}
        aria-label={isOpen ? 'Close System Assistant' : 'Open System Assistant'}
        className="group flex items-center gap-2 rounded-full bg-gradient-to-r from-[#8B0000] to-red-700 hover:from-red-800 hover:to-red-600 text-white px-4 py-3 shadow-xl shadow-red-900/25 border border-white/15 transition-all active:scale-95"
      >
        {isOpen ? (
          <X className="w-5 h-5" />
        ) : (
          <MessageSquare className="w-5 h-5" />
        )}
        <span className="hidden sm:inline text-xs font-bold tracking-wide">
          {isOpen ? 'Close Guide' : 'Ask System'}
        </span>
      </button>
    </div>
  );
};

export default SystemChatbot;
