import { useEffect, useState } from 'react';
import { Card, Button, Badge } from '@/components/common';
import { SkeletonTable } from '@/components/Skeleton';
import { Modal } from '@/components/Modal';
import { useToast } from '@/hooks/useToast';
import { CheckCircle, XCircle, Clock, Eye, Download, FileText } from 'lucide-react';
import { Sidebar } from '@/components/Sidebar';
import AdminMobileProfile from '@/components/AdminMobileProfile';
import { apiUrl } from '@/constants/api';
import { AttachmentPreviewModal } from './AttachmentPreviewModal';

type LeaveRequestStatus = 'pending' | 'approved' | 'rejected';

type LeaveRequest = {
  id: number;
  employee: number;
  employee_name: string;
  leave_type: string;
  start_date: string;
  end_date: string;
  reason: string | null;
  status: LeaveRequestStatus;
  reviewed_by: { username?: string } | null;
  reviewed_at: string | null;
  notes: string | null;
  created_at: string;
  attachments?: Array<string | { url?: string; file?: { url?: string } }>;
};

const ITEMS_PER_PAGE = 10;

export const LeaveRequestsPanel = ({ initialFilter = 'pending' }: { initialFilter?: LeaveRequestStatus | 'all' }) => {
  const { success, error } = useToast();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [filterStatus, setFilterStatus] = useState<LeaveRequestStatus | 'all'>(initialFilter);
  const [currentPage, setCurrentPage] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [leaveRequests, setLeaveRequests] = useState<LeaveRequest[]>([]);
  const [selectedRequest, setSelectedRequest] = useState<LeaveRequest | null>(null);
  const [rejectNotes, setRejectNotes] = useState<Record<number, string>>({});
  const [previewFile, setPreviewFile] = useState<{ url: string; type: 'image' | 'pdf' | 'other' } | null>(null);

  useEffect(() => {
    fetchLeaveRequests();
  }, [filterStatus, currentPage]);

  const fetchLeaveRequests = async () => {
    try {
      setLoading(true);
      const params = new URLSearchParams();
      params.set('page', String(currentPage));
      params.set('page_size', String(ITEMS_PER_PAGE));
      if (filterStatus !== 'all') params.set('status', filterStatus);
      const response = await fetch(apiUrl(`leave-requests/?${params.toString()}`), {
        headers: {
          Authorization: `Bearer ${localStorage.getItem('access_token')}`,
        },
      });
      if (response.status === 401) {
        localStorage.removeItem('access_token');
        localStorage.removeItem('currentUser');
        localStorage.removeItem('currentEmployee');
        window.location.href = '/login';
        return;
      }

      if (!response.ok) throw new Error('Failed to fetch leave requests');
      const data = await response.json();
      const rows = Array.isArray(data) ? data : (data.results || []);
      setLeaveRequests(rows);
      setTotalCount(typeof data?.count === 'number' ? data.count : rows.length);
    } catch (e) {
      error('Failed to fetch leave requests');
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  const handleApprove = async (requestId: number) => {
    try {
      const response = await fetch(apiUrl(`leave-requests/${requestId}/approve/`), {
        method: 'PATCH',
        headers: {
          Authorization: `Bearer ${localStorage.getItem('access_token')}`,
          'Content-Type': 'application/json',
        },
      });
      if (response.status === 401) {
        localStorage.removeItem('access_token');
        localStorage.removeItem('currentUser');
        localStorage.removeItem('currentEmployee');
        window.location.href = '/login';
        return;
      }
      if (!response.ok) throw new Error('Failed to approve leave request');
      success('Leave request approved successfully');
      setSelectedRequest(null);
      fetchLeaveRequests();
    } catch (e) {
      error('Failed to approve leave request');
      console.error(e);
    }
  };

  const handleReject = async (requestId: number) => {
    try {
      const response = await fetch(apiUrl(`leave-requests/${requestId}/reject/`), {
        method: 'PATCH',
        headers: {
          Authorization: `Bearer ${localStorage.getItem('access_token')}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ notes: rejectNotes[requestId] || '' }),
      });
      if (response.status === 401) {
        localStorage.removeItem('access_token');
        localStorage.removeItem('currentUser');
        localStorage.removeItem('currentEmployee');
        window.location.href = '/login';
        return;
      }
      if (!response.ok) throw new Error('Failed to reject leave request');
      success('Leave request rejected successfully');
      setRejectNotes((prev) => {
        const next = { ...prev };
        delete next[requestId];
        return next;
      });
      setSelectedRequest(null);
      fetchLeaveRequests();
    } catch (e) {
      error('Failed to reject leave request');
      console.error(e);
    }
  };

  const getStatusBadgeVariant = (status: string) => {
    switch (status) {
      case 'approved':
        return 'success';
      case 'rejected':
        return 'error';
      case 'pending':
        return 'warning';
      default:
        return 'secondary';
    }
  };

  const getAttachmentUrls = (req: LeaveRequest): string[] => {
    const attachments = Array.isArray(req.attachments) ? req.attachments : [];
    const srcs = attachments
      .map((a: any) => {
        if (!a) return null;
        if (typeof a === 'string') return a;
        if (typeof a === 'object') return (a.url as string) || (a.file as any) || ((a.file && a.file.url) as string) || null;
        return null;
      })
      .filter(Boolean) as string[];
    return Array.from(new Set(srcs));
  };

  const totalPages = Math.max(1, Math.ceil(totalCount / ITEMS_PER_PAGE));

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-dark-bg">
      <div className="hidden lg:block">
        <Sidebar open={sidebarOpen} onToggle={() => setSidebarOpen(!sidebarOpen)} />
      </div>
      <div className="lg:ml-64">
        <AdminMobileProfile />
        <div className="p-4 lg:p-6 space-y-5 pb-32 lg:pb-6">
          {/* Header rendered immediately */}
          <div className="hidden md:block">
            <h1 className="text-2xl lg:text-3xl font-bold mb-1">Leave Requests</h1>
            <p className="text-gray-600 dark:text-gray-400 text-sm">
              Review and approve/reject employee leave requests
            </p>
          </div>

          {/* Filter Buttons */}
          <div className="grid grid-cols-2 sm:flex sm:flex-wrap gap-2">
            {(['all', 'pending', 'approved', 'rejected'] as const).map((status) => (
              <Button
                key={status}
                variant={filterStatus === status ? 'primary' : 'secondary'}
                onClick={() => {
                  setFilterStatus(status);
                  setCurrentPage(1);
                }}
                className="capitalize sm:w-auto w-full text-sm"
              >
                {status}
              </Button>
            ))}
          </div>

          {loading ? (
            <SkeletonTable rows={6} cols={5} />
          ) : leaveRequests.length === 0 ? (
            <Card>
              <div className="text-center py-8">
                <p className="text-gray-500">No leave requests found</p>
              </div>
            </Card>
          ) : (
            <div className="space-y-3">
              {leaveRequests.map((request) => (
                <Card key={request.id} className="p-4">
                  <div className="flex justify-between items-start gap-3">
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2.5 mb-1.5 flex-wrap">
                        <h3 className="text-base font-bold break-words">{request.employee_name}</h3>
                        <Badge variant={getStatusBadgeVariant(request.status)}>{request.status}</Badge>
                      </div>

                      <p className="text-sm text-gray-600 dark:text-gray-400 mb-1 break-words">
                        {request.leave_type} • {request.start_date} to {request.end_date}
                      </p>

                      {request.reason && (
                        <p className="text-xs text-gray-500 dark:text-gray-400 mb-1.5 break-words line-clamp-2">
                          {request.reason}
                        </p>
                      )}

                      <p className="text-xs text-gray-500">
                        <Clock size={13} className="inline mr-1" />
                        Requested: {new Date(request.created_at).toLocaleDateString()}
                      </p>
                    </div>

                    <button
                      type="button"
                      onClick={() => setSelectedRequest(request)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-blue-50 dark:bg-blue-900/30 text-blue-700 dark:text-blue-300 hover:bg-blue-100 dark:hover:bg-blue-900/50 text-xs font-semibold transition-colors shrink-0"
                      title="View leave request details"
                    >
                      <Eye size={15} />
                      <span>View</span>
                    </button>
                  </div>
                </Card>
              ))}

              {/* Pagination (max 10 records per page) */}
              {totalCount > 0 && (
                <div className="flex items-center justify-between gap-2 pt-2 max-md:flex-col">
                  <span className="text-xs text-gray-600 dark:text-gray-400">
                    Showing {(currentPage - 1) * ITEMS_PER_PAGE + 1} to{' '}
                    {Math.min(currentPage * ITEMS_PER_PAGE, totalCount)} of {totalCount}
                  </span>
                  <div className="flex items-center gap-2 max-md:w-full">
                    <button
                      type="button"
                      disabled={currentPage <= 1}
                      onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                      className="px-3.5 py-1.5 max-md:flex-1 rounded-lg bg-gray-200 dark:bg-gray-700 text-gray-700 dark:text-gray-300 disabled:opacity-50 text-xs font-semibold"
                    >
                      Previous
                    </button>
                    <span className="text-xs font-semibold text-gray-600 dark:text-gray-300 px-2 whitespace-nowrap">
                      Page {currentPage} of {totalPages}
                    </span>
                    <button
                      type="button"
                      disabled={currentPage >= totalPages}
                      onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                      className="px-3.5 py-1.5 max-md:flex-1 rounded-lg bg-gray-200 dark:bg-gray-700 text-gray-700 dark:text-gray-300 disabled:opacity-50 text-xs font-semibold"
                    >
                      Next
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Leave Request Details Modal (outside-click dismissible) */}
      <Modal
        isOpen={Boolean(selectedRequest)}
        onClose={() => setSelectedRequest(null)}
        title={selectedRequest ? selectedRequest.employee_name : 'Leave Request Details'}
        subtitle={
          selectedRequest
            ? `${selectedRequest.leave_type} • ${selectedRequest.start_date} to ${selectedRequest.end_date}`
            : undefined
        }
        size="xl"
      >
        {selectedRequest && (
          <div className="space-y-4">
            <div className="flex items-center gap-2 flex-wrap">
              <Badge variant={getStatusBadgeVariant(selectedRequest.status)}>
                {selectedRequest.status}
              </Badge>
              <span className="text-xs text-gray-500 dark:text-gray-400">
                Requested: {new Date(selectedRequest.created_at).toLocaleString()}
              </span>
            </div>

            <div>
              <h4 className="font-semibold text-sm mb-2">Leave Details</h4>
              <div className="bg-gray-50 dark:bg-gray-800/50 p-3.5 rounded-xl border border-gray-100 dark:border-gray-800 space-y-2.5 text-sm">
                <div>
                  <span className="font-medium text-gray-500 uppercase text-[10px] tracking-wider block">Type</span>
                  <span className="break-words">{selectedRequest.leave_type}</span>
                </div>
                <div>
                  <span className="font-medium text-gray-500 uppercase text-[10px] tracking-wider block">Dates</span>
                  <span>{selectedRequest.start_date} → {selectedRequest.end_date}</span>
                </div>
                <div>
                  <span className="font-medium text-gray-500 uppercase text-[10px] tracking-wider block">Reason</span>
                  <p className="break-words whitespace-pre-wrap">{selectedRequest.reason || 'N/A'}</p>
                </div>
              </div>
            </div>

            {/* Attachments */}
            <div>
              <h4 className="font-semibold text-sm mb-2">Attachments</h4>
              {getAttachmentUrls(selectedRequest).length === 0 ? (
                <div className="text-sm text-gray-500 italic">No attachments provided</div>
              ) : (
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                  {getAttachmentUrls(selectedRequest).map((url, idx) => {
                    const isImage = /\.(jpg|jpeg|png|gif|webp)$/i.test(url);
                    const isPDF = /\.(pdf)$/i.test(url);
                    const nameMatch = url.split('/').pop() || `file-${idx}`;

                    return (
                      <div
                        key={url}
                        onClick={() => {
                          if (isImage) setPreviewFile({ url, type: 'image' });
                          else if (isPDF) setPreviewFile({ url, type: 'pdf' });
                          else {
                            const link = document.createElement('a');
                            link.href = url;
                            link.download = nameMatch;
                            link.click();
                          }
                        }}
                        className="cursor-pointer border border-gray-200 dark:border-gray-800 rounded-xl p-2.5 bg-white dark:bg-gray-800/40 flex flex-col hover:border-blue-500/50 hover:shadow-md transition-all group"
                      >
                        <div className="flex-1 mb-2 flex items-center justify-center overflow-hidden relative aspect-video rounded-lg bg-gray-100 dark:bg-gray-900">
                          {isImage ? (
                            <img src={url} alt={`attachment-${idx}`} className="w-full h-full object-cover" />
                          ) : (
                            <div className="flex flex-col items-center gap-1">
                              <span className="px-2 py-0.5 text-[9px] font-black uppercase rounded bg-red-100 dark:bg-red-950/40 text-red-700 dark:text-red-400">
                                {isPDF ? 'PDF' : nameMatch.split('.').pop()?.toUpperCase() || 'FILE'}
                              </span>
                              <FileText size={18} className="text-gray-400" />
                            </div>
                          )}
                        </div>
                        <div className="text-[11px] truncate font-semibold text-gray-700 dark:text-gray-300" title={nameMatch}>
                          {nameMatch}
                        </div>
                        <div className="text-[10px] text-blue-600 dark:text-blue-400 flex items-center gap-1 mt-0.5">
                          {isImage ? 'View Image' : isPDF ? 'View PDF' : (<><Download size={10} /> Download</>)}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {selectedRequest.status === 'pending' ? (
              <div className="space-y-3 pt-2 border-t dark:border-gray-800">
                <div>
                  <label className="block text-[10px] font-black uppercase tracking-widest text-gray-500 mb-1">
                    Rejection Notes (optional)
                  </label>
                  <textarea
                    value={rejectNotes[selectedRequest.id] || ''}
                    onChange={(e) => setRejectNotes((prev) => ({ ...prev, [selectedRequest.id]: e.target.value }))}
                    placeholder="Add notes if rejecting..."
                    className="w-full px-3 py-2 border rounded-xl dark:bg-gray-800 dark:border-gray-700 text-sm"
                    rows={3}
                  />
                </div>
                <div className="flex gap-2 max-sm:flex-col">
                  <Button
                    variant="success"
                    onClick={() => handleApprove(selectedRequest.id)}
                    icon={<CheckCircle size={18} />}
                    className="flex-1 font-bold"
                  >
                    Approve
                  </Button>
                  <Button
                    variant="error"
                    onClick={() => handleReject(selectedRequest.id)}
                    icon={<XCircle size={18} />}
                    className="flex-1 font-bold"
                  >
                    Reject
                  </Button>
                </div>
              </div>
            ) : (
              <div className="bg-gray-50 dark:bg-gray-800/50 p-3 rounded-xl border border-gray-100 dark:border-gray-800 space-y-1">
                <p className="text-xs text-gray-500">
                  Reviewed by <span className="text-gray-900 dark:text-white font-bold">{selectedRequest.reviewed_by?.username || 'N/A'}</span>
                </p>
                <p className="text-xs text-gray-500">
                  Date <span className="text-gray-900 dark:text-white font-bold">{selectedRequest.reviewed_at ? new Date(selectedRequest.reviewed_at).toLocaleString() : 'N/A'}</span>
                </p>
                {selectedRequest.notes && (
                  <div className="mt-2 p-2 bg-white dark:bg-gray-900 rounded-lg text-xs italic break-words whitespace-pre-wrap">
                    &ldquo;{selectedRequest.notes}&rdquo;
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </Modal>

      {previewFile && (
        <AttachmentPreviewModal
          url={previewFile.url}
          type={previewFile.type}
          onClose={() => setPreviewFile(null)}
        />
      )}
    </div>
  );
};
