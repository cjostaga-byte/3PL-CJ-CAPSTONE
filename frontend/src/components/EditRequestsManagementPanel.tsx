import { useState, useEffect } from 'react';
import { Card, Button, Badge } from '@/components/common';
import { SkeletonTable } from '@/components/Skeleton';
import { Modal } from '@/components/Modal';
import { useToast } from '@/hooks/useToast';
import { Check, X, Clock, Eye, FileText, Download } from 'lucide-react';
import { Sidebar } from '@/components/Sidebar';
import AdminMobileProfile from '@/components/AdminMobileProfile';
import { apiUrl } from '@/constants/api';

interface EditRequest {
  id: number;
  employee: number;
  employee_name: string;
  changes_preview: string;
  requested_data: Record<string, unknown>;
  status: 'pending' | 'approved' | 'rejected';
  reviewed_by: { username?: string } | null;
  reviewed_at: string;
  notes: string | null;
  image_url: string | null;
  created_at: string;
}

const ITEMS_PER_PAGE = 10;

export const EditRequestsPanel = () => {
  const { success, error } = useToast();
  const [editRequests, setEditRequests] = useState<EditRequest[]>([]);
  const [loading, setLoading] = useState(true);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [selectedRequest, setSelectedRequest] = useState<EditRequest | null>(null);
  const [rejectNotes, setRejectNotes] = useState<Record<number, string>>({});
  const [filterStatus, setFilterStatus] = useState<'all' | 'pending' | 'approved' | 'rejected'>('pending');
  const [currentPage, setCurrentPage] = useState(1);
  const [totalCount, setTotalCount] = useState(0);

  const fetchEditRequests = async () => {
    try {
      setLoading(true);
      const params = new URLSearchParams();
      params.set('page', String(currentPage));
      params.set('page_size', String(ITEMS_PER_PAGE));
      if (filterStatus !== 'all') params.set('status', filterStatus);
      const response = await fetch(apiUrl(`edit-requests/?${params.toString()}`), {
        headers: {
          Authorization: `Bearer ${localStorage.getItem('access_token')}`,
        },
      });
      if (!response.ok) throw new Error('Failed to fetch edit requests');

      const data = await response.json();
      const results = (Array.isArray(data) ? data : (data.results ?? [])) as EditRequest[];
      setEditRequests(results);
      setTotalCount(typeof data?.count === 'number' ? data.count : results.length);
    } catch (err) {
      error('Failed to fetch edit requests');
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchEditRequests();
  }, [filterStatus, currentPage]);

  const handleApprove = async (requestId: number) => {
    try {
      const response = await fetch(apiUrl(`edit-requests/${requestId}/approve/`), {
        method: 'PATCH',
        headers: {
          Authorization: `Bearer ${localStorage.getItem('access_token')}`,
          'Content-Type': 'application/json',
        },
      });

      if (!response.ok) throw new Error('Failed to approve');
      success('Edit request approved successfully');
      setSelectedRequest(null);
      fetchEditRequests();
    } catch (err) {
      error('Failed to approve edit request');
      console.error(err);
    }
  };

  const handleReject = async (requestId: number) => {
    try {
      const response = await fetch(apiUrl(`edit-requests/${requestId}/reject/`), {
        method: 'PATCH',
        headers: {
          Authorization: `Bearer ${localStorage.getItem('access_token')}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          notes: rejectNotes[requestId] || '',
        }),
      });

      if (!response.ok) throw new Error('Failed to reject');
      success('Edit request rejected successfully');

      setRejectNotes((prev) => {
        const next = { ...prev };
        delete next[requestId];
        return next;
      });
      setSelectedRequest(null);
      fetchEditRequests();
    } catch (err) {
      error('Failed to reject edit request');
      console.error(err);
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

  const totalPages = Math.max(1, Math.ceil(totalCount / ITEMS_PER_PAGE));

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-dark-bg">
      <div className="hidden lg:block">
        <Sidebar open={sidebarOpen} onToggle={() => setSidebarOpen(!sidebarOpen)} />
      </div>

      <div className="lg:ml-64">
        <AdminMobileProfile />

        <div className="p-4 lg:p-6 space-y-5 pb-32 lg:pb-6 max-md:p-3 max-md:space-y-4">
          {/* Header rendered immediately */}
          <div className="hidden md:block">
            <h1 className="text-2xl lg:text-3xl font-bold mb-1">Information Edit Requests</h1>
            <p className="text-gray-600 dark:text-gray-400 text-sm">
              Review and approve/reject employee information edit requests
            </p>
          </div>

          {/* Filter Buttons */}
          <div className="flex gap-2 flex-wrap max-md:grid max-md:grid-cols-2">
            {(['all', 'pending', 'approved', 'rejected'] as const).map((status) => (
              <Button
                key={status}
                variant={filterStatus === status ? 'primary' : 'secondary'}
                onClick={() => {
                  setFilterStatus(status);
                  setCurrentPage(1);
                }}
                className="capitalize max-md:w-full max-md:text-xs max-md:py-2 max-md:px-2"
              >
                {status}
              </Button>
            ))}
          </div>

          {/* Edit Requests List */}
          {loading ? (
            <SkeletonTable rows={5} cols={4} />
          ) : editRequests.length === 0 ? (
            <Card>
              <div className="text-center py-8">
                <p className="text-gray-500">No information edit requests found</p>
              </div>
            </Card>
          ) : (
            <div className="space-y-3">
              {editRequests.map((request) => (
                <Card key={request.id} className="p-4 max-md:p-3">
                  <div className="flex justify-between items-start gap-3">
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2.5 mb-1.5 flex-wrap">
                        <h3 className="text-base font-bold break-words">{request.employee_name}</h3>
                        <Badge variant={getStatusBadgeVariant(request.status)}>
                          {request.status}
                        </Badge>
                      </div>
                      <p className="text-sm max-md:text-xs text-gray-600 dark:text-gray-400 mb-1.5 break-words whitespace-normal">
                        {request.changes_preview || 'Profile update request'}
                      </p>
                      <p className="text-xs max-md:text-[11px] text-gray-500">
                        <Clock size={13} className="inline mr-1" />
                        Requested: {new Date(request.created_at).toLocaleDateString()}
                      </p>
                    </div>

                    <button
                      type="button"
                      onClick={() => setSelectedRequest(request)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-blue-50 dark:bg-blue-900/30 text-blue-700 dark:text-blue-300 hover:bg-blue-100 dark:hover:bg-blue-900/50 text-xs font-semibold transition-colors shrink-0"
                      title="View requested changes"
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

      {/* Edit Request Details Modal (outside-click dismissible) */}
      <Modal
        isOpen={Boolean(selectedRequest)}
        onClose={() => setSelectedRequest(null)}
        title={selectedRequest ? selectedRequest.employee_name : 'Edit Request Details'}
        subtitle={
          selectedRequest
            ? `Requested on ${new Date(selectedRequest.created_at).toLocaleString()}`
            : undefined
        }
        size="xl"
      >
        {selectedRequest && (
          <div className="space-y-4">
            <div className="flex items-center gap-2">
              <Badge variant={getStatusBadgeVariant(selectedRequest.status)}>
                {selectedRequest.status}
              </Badge>
            </div>

            <div>
              <h4 className="font-semibold text-sm mb-2">Requested Changes</h4>
              <div className="bg-gray-50 dark:bg-gray-800/50 p-3.5 rounded-xl border border-gray-100 dark:border-gray-800 space-y-2.5">
                {Object.entries(selectedRequest.requested_data || {}).length === 0 ? (
                  <p className="text-sm text-gray-500 italic">No field changes listed.</p>
                ) : (
                  Object.entries(selectedRequest.requested_data || {}).map(([key, value]) => (
                    <div key={key} className="text-sm min-w-0">
                      <span className="font-medium text-gray-500 uppercase text-[10px] tracking-wider block">
                        {key.replace(/_/g, ' ')}
                      </span>
                      <span className="text-gray-900 dark:text-white font-medium break-words whitespace-pre-wrap block">
                        {typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value ?? '—')}
                      </span>
                    </div>
                  ))
                )}
              </div>
            </div>

            {selectedRequest.image_url && (
              <div>
                {selectedRequest.requested_data?.document_upload === true ? (
                  <>
                    <h4 className="font-semibold text-sm mb-2">Attached Document</h4>
                    <div className="flex items-center gap-3 p-3 bg-gray-50 dark:bg-gray-800/40 rounded-2xl border border-gray-200 dark:border-gray-800 max-w-full">
                      <div className="w-10 h-10 rounded-xl bg-indigo-50 dark:bg-indigo-500/10 text-indigo-600 dark:text-indigo-400 flex items-center justify-center shrink-0">
                        <FileText size={20} />
                      </div>
                      <div className="min-w-0 flex-1">
                        <p className="text-xs text-gray-500 dark:text-gray-400 font-bold uppercase tracking-wider">Document</p>
                        <p className="text-sm font-bold text-gray-900 dark:text-white break-words">
                          {String(selectedRequest.requested_data.file_name || 'Document')}
                        </p>
                      </div>
                      <a
                        href={selectedRequest.image_url}
                        download={String(selectedRequest.requested_data.file_name || 'document')}
                        target="_blank"
                        rel="noreferrer"
                        className="p-2 rounded-xl bg-indigo-500 hover:bg-indigo-600 text-white shadow-md transition-all shrink-0"
                        title="Download Document"
                      >
                        <Download size={16} />
                      </a>
                    </div>
                  </>
                ) : (
                  <>
                    <h4 className="font-semibold text-sm mb-2">Attached Image</h4>
                    <div className="relative group max-w-xs">
                      <img
                        src={selectedRequest.image_url}
                        alt="Attached"
                        className="rounded-xl shadow-lg border border-gray-100 dark:border-gray-800 w-full object-contain"
                      />
                      <a
                        href={selectedRequest.image_url}
                        target="_blank"
                        rel="noreferrer"
                        className="mt-2 inline-flex items-center gap-1.5 text-xs font-semibold text-blue-600 dark:text-blue-400 hover:underline"
                      >
                        <Eye size={13} /> View Full Image
                      </a>
                    </div>
                  </>
                )}
              </div>
            )}

            {selectedRequest.status === 'pending' ? (
              <div className="space-y-3 pt-2 border-t dark:border-gray-800">
                <div>
                  <label className="block text-[10px] font-black uppercase tracking-widest text-gray-500 mb-1">
                    Rejection Notes (optional)
                  </label>
                  <textarea
                    value={rejectNotes[selectedRequest.id] || ''}
                    onChange={(e) =>
                      setRejectNotes((prev) => ({
                        ...prev,
                        [selectedRequest.id]: e.target.value,
                      }))
                    }
                    placeholder="Add notes if rejecting..."
                    className="w-full px-3 py-2 border rounded-xl dark:bg-gray-800 dark:border-gray-700 text-sm"
                    rows={3}
                  />
                </div>
                <div className="flex gap-2 max-md:flex-col">
                  <Button
                    variant="success"
                    onClick={() => handleApprove(selectedRequest.id)}
                    icon={<Check size={18} />}
                    className="flex-1 font-bold"
                  >
                    Approve
                  </Button>
                  <Button
                    variant="error"
                    onClick={() => handleReject(selectedRequest.id)}
                    icon={<X size={18} />}
                    className="flex-1 font-bold"
                  >
                    Reject
                  </Button>
                </div>
              </div>
            ) : (
              <div className="bg-gray-50 dark:bg-gray-800/50 p-3 rounded-xl border border-gray-100 dark:border-gray-800 space-y-1">
                <p className="text-xs text-gray-500">
                  Reviewed by{' '}
                  <span className="text-gray-900 dark:text-white font-bold">
                    {selectedRequest.reviewed_by?.username || 'N/A'}
                  </span>
                </p>
                <p className="text-xs text-gray-500">
                  Date{' '}
                  <span className="text-gray-900 dark:text-white font-bold">
                    {selectedRequest.reviewed_at ? new Date(selectedRequest.reviewed_at).toLocaleString() : 'N/A'}
                  </span>
                </p>
                {selectedRequest.notes && (
                  <div className="mt-2 p-2 bg-white dark:bg-gray-900 rounded-lg text-xs italic break-words whitespace-pre-wrap">
                    “{selectedRequest.notes}”
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
};
