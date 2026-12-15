import React from 'react';
import { Home, Users, MapPin, Shield, Clock, FileText, Activity, AlertTriangle, Edit, Sparkles, Compass } from 'lucide-react';

export type NavItem = {
  to: string;
  label: string;
  icon?: React.ReactNode;
  children?: NavItem[];
};

export type NavSection = {
  title?: string;
  items: NavItem[];
};

export const hrNav: NavSection[] = [
  {
    items: [
      { to: '/hr', label: 'Dashboard', icon: <Home size={16} /> },
      { to: '/hr/employees', label: 'Employees', icon: <Users size={16} /> },
    ],
  },
  {
    title: 'Employee Request',
    items: [
      {
        to: '/hr/edit-requests',
        label: 'Information Edit Request',
        icon: <Edit size={14} />,
      },
      {
        to: '/hr/leave-requests',
        label: 'Leave Request',
        icon: <Edit size={14} />,
      },
    ],
  },
  {
    items: [
      { to: '/hr/hubs', label: 'Delivery Centers', icon: <MapPin size={16} /> },
      { to: '/hr/access-control', label: 'Access Control', icon: <Shield size={16} /> },
      { to: '/hr/attendance', label: 'Attendance', icon: <Clock size={16} /> },
      { to: '/hr/payslip', label: 'Payslip', icon: <FileText size={16} /> },
      { to: '/hr/activity-logs', label: 'Activity Logs', icon: <Activity size={16} /> },
      { to: '/hr/security-alerts', label: 'Security Alerts', icon: <AlertTriangle size={16} /> },
      { to: '/hr/predictions', label: 'Predictions', icon: <Sparkles size={16} /> },
      { to: '/hr/decision-support', label: 'Decision Support', icon: <Compass size={16} /> },
    ],
  },
];

export default hrNav;
