import { useState, useRef } from 'react';
import { useAuth } from '@/hooks/useAuth';
import { useToast } from '@/hooks/useToast';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { LoadingSpinner } from '@/components/common';
import {
  useGetPaymentAccounts,
  useCreatePaymentAccount,
  useUpdatePaymentAccount,
  useDeletePaymentAccount,
} from '@/hooks/useQueries';
import { normalizeApiResponse } from '@/utils/apiResponseHandler';
import { detectPaymentProviderFromQR } from '@/utils/qrDetector';
import { Plus, Trash2, Edit2, X, Upload, QrCode, CreditCard, Sparkles, Loader2 } from 'lucide-react';
import gcashLogo from '@/images/gcash_logo.webp';
import mayaLogo from '@/images/maya_logo.jpg';

/* ─── Constants ─────────────────────────────────────────── */
const ACCOUNT_TYPES = ['Maya', 'GCash', 'Bank Card', 'Credit Card/Debit Card'];

/* Brand logos using uploaded images / styled components */
const GCashLogo = ({ className = 'w-12 h-12' }: { className?: string }) => (
  <div className={`${className} rounded-xl bg-white flex items-center justify-center shrink-0 shadow-sm border border-slate-100 dark:border-slate-800 overflow-hidden p-1.5`}>
    <img src={gcashLogo} alt="GCash" className="w-full h-full object-contain" />
  </div>
);

const MayaLogo = ({ className = 'w-12 h-12' }: { className?: string }) => (
  <div className={`${className} rounded-xl bg-black flex items-center justify-center shrink-0 shadow-sm border border-slate-900 overflow-hidden p-1`}>
    <img src={mayaLogo} alt="Maya" className="w-full h-full object-contain" />
  </div>
);

const BankLogo = ({ className = 'w-12 h-12' }: { className?: string }) => (
  <div className={`${className} rounded-xl bg-amber-500 flex items-center justify-center shrink-0 shadow-sm`}>
    <span className="text-white text-xl">🏦</span>
  </div>
);

const CardLogo = ({ className = 'w-12 h-12' }: { className?: string }) => (
  <div className={`${className} rounded-xl bg-slate-700 flex items-center justify-center shrink-0 shadow-sm`}>
    <CreditCard size={22} className="text-white" />
  </div>
);

const UnassignedQrLogo = ({ className = 'w-12 h-12' }: { className?: string }) => (
  <div className={`${className} rounded-xl bg-gray-100 dark:bg-slate-800 flex items-center justify-center shrink-0 border border-dashed border-gray-300 dark:border-slate-600`}>
    <QrCode size={22} className="text-gray-400 dark:text-slate-500" />
  </div>
);

const getBrandLogo = (type: string, hasQr: boolean) => {
  if (!hasQr || !type) return <UnassignedQrLogo />;
  if (type === 'GCash') return <GCashLogo />;
  if (type === 'Maya') return <MayaLogo />;
  if (type === 'Bank Card') return <BankLogo />;
  return <CardLogo />;
};

/* ─── Types ──────────────────────────────────────────────── */
interface PaymentAccount {
  id: number;
  account_name: string;
  account_number: string;
  account_type: string;
  bank_name: string | null;
  qr_code_url: string | null;
  employee?: number;
}

interface FormState {
  account_name: string;
  account_number: string;
  account_type: string;
  bank_name: string;
  notes: string;
  qr_code: File | null;
  qr_preview: string | null;
  detectionStatus: string | null;
}

const EMPTY: FormState = {
  account_name: '',
  account_number: '',
  account_type: '',
  bank_name: '',
  notes: '',
  qr_code: null,
  qr_preview: null,
  detectionStatus: null,
};

interface EmployeePaymentAccountsTabProps {
  employeeId?: number;
}

/* ─── Main Component ─────────────────────────────────────── */
export const EmployeePaymentAccountsTab = ({ employeeId: propEmployeeId }: EmployeePaymentAccountsTabProps = {}) => {
  const { employee: authEmployee } = useAuth();
  const { success, error } = useToast();

  const targetEmployeeId = propEmployeeId !== undefined ? propEmployeeId : authEmployee?.id;

  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState<FormState>(EMPTY);
  const [detectingQr, setDetectingQr] = useState(false);
  const [uploadingMulti, setUploadingMulti] = useState(false);
  const [qrViewUrl, setQrViewUrl] = useState<string | null>(null);
  const [deleteConfirm, setDeleteConfirm] = useState({ isOpen: false, id: 0 });
  const qrInputRef = useRef<HTMLInputElement>(null);
  const multiQrInputRef = useRef<HTMLInputElement>(null);

  const { data, isLoading } = useGetPaymentAccounts(
    targetEmployeeId ? { employee: targetEmployeeId } : undefined
  );
  const createMutation = useCreatePaymentAccount();
  const updateMutation = useUpdatePaymentAccount();
  const deleteMutation = useDeletePaymentAccount();

  const allAccounts: PaymentAccount[] = normalizeApiResponse(data) || [];
  const accounts = targetEmployeeId
    ? allAccounts.filter(
        (a) => a.employee == null || String(a.employee) === String(targetEmployeeId)
      )
    : allAccounts;

  const hasQrInForm = Boolean(form.qr_code || form.qr_preview);

  const openAdd = () => {
    setEditingId(null);
    setForm(EMPTY);
    setShowForm(true);
  };

  const openEdit = (acc: PaymentAccount) => {
    setEditingId(acc.id);
    const hasQr = Boolean(acc.qr_code_url);
    setForm({
      account_name: acc.account_name || '',
      account_number: acc.account_number || '',
      account_type: hasQr ? (acc.account_type || '') : '',
      bank_name: acc.bank_name || '',
      notes: '',
      qr_code: null,
      qr_preview: acc.qr_code_url || null,
      detectionStatus: null,
    });
    setShowForm(true);
  };

  const closeForm = () => {
    setShowForm(false);
    setForm(EMPTY);
    setEditingId(null);
    setDetectingQr(false);
  };

  const handleSingleQrSelect = async (file: File) => {
    const preview = URL.createObjectURL(file);
    setForm((s) => ({
      ...s,
      qr_code: file,
      qr_preview: preview,
      detectionStatus: 'Scanning QR code…',
    }));
    setDetectingQr(true);
    try {
      const detected = await detectPaymentProviderFromQR(file);
      if (detected.detected && detected.accountType) {
        setForm((s) => ({
          ...s,
          account_type: detected.accountType,
          bank_name: detected.bankName || s.bank_name,
          account_name: s.account_name || detected.accountName || '',
          detectionStatus: `Detected: ${detected.bankName || detected.accountType}${detected.source === 'barcode' ? ' (from QR)' : ' (from filename)'}`,
        }));
      } else {
        setForm((s) => ({
          ...s,
          account_type: s.account_type || '',
          detectionStatus: 'QR uploaded. Could not auto-detect provider — please select type below.',
        }));
      }
    } finally {
      setDetectingQr(false);
    }
  };

  const handleMultipleQrUpload = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    const files = Array.from(fileList);
    setUploadingMulti(true);
    let uploadedCount = 0;
    try {
      for (const file of files) {
        const detected = await detectPaymentProviderFromQR(file);
        const fd = new FormData();
        fd.append('account_name', detected.accountName || '');
        fd.append('account_number', '');
        fd.append('account_type', detected.accountType || '');
        fd.append('bank_name', detected.bankName || '');
        fd.append('qr_code', file);
        if (targetEmployeeId) {
          fd.append('employee', String(targetEmployeeId));
        }
        await createMutation.mutateAsync(fd);
        uploadedCount += 1;
      }
      success(`Uploaded ${uploadedCount} payment QR code${uploadedCount > 1 ? 's' : ''}!`);
    } catch (err: any) {
      error(err?.response?.data?.detail || 'Some QR codes failed to upload.');
    } finally {
      setUploadingMulti(false);
      if (multiQrInputRef.current) multiQrInputRef.current.value = '';
    }
  };

  const buildFD = () => {
    const fd = new FormData();
    fd.append('account_name', form.account_name);
    fd.append('account_number', form.account_number);
    // Only persist account_type when a QR code is present
    fd.append('account_type', hasQrInForm ? form.account_type : '');
    fd.append('bank_name', hasQrInForm ? form.bank_name : '');
    if (form.qr_code) fd.append('qr_code', form.qr_code);
    if (!editingId && targetEmployeeId) {
      fd.append('employee', String(targetEmployeeId));
    }
    return fd;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!hasQrInForm && !form.account_number.trim()) {
      error('Please upload a QR code or enter an account/mobile number');
      return;
    }
    try {
      if (editingId) {
        await updateMutation.mutateAsync({ id: editingId, formData: buildFD() });
        success('Payment account updated!');
      } else {
        await createMutation.mutateAsync(buildFD());
        success('Payment account added!');
      }
      closeForm();
    } catch (err: any) {
      error(err?.response?.data?.detail || 'Failed to save. Please try again.');
    }
  };

  const handleDelete = async () => {
    try {
      await deleteMutation.mutateAsync(deleteConfirm.id);
      success('Account removed');
      setDeleteConfirm({ isOpen: false, id: 0 });
    } catch {
      error('Failed to remove account');
    }
  };

  if (isLoading) {
    return (
      <div className="flex justify-center py-16">
        <LoadingSpinner />
      </div>
    );
  }

  return (
    <div className="space-y-5">
      {/* ── Saved Accounts section ── */}
      {accounts.length > 0 && (
        <div>
          <h4 className="text-sm font-semibold text-gray-500 dark:text-gray-400 mb-3 uppercase tracking-wider">
            Saved Payment Accounts ({accounts.length})
          </h4>
          <div className="space-y-3">
            {accounts.map((acc) => {
              const hasQr = Boolean(acc.qr_code_url);
              const showType = hasQr && Boolean(acc.account_type);
              return (
                <div
                  key={acc.id}
                  className="bg-white dark:bg-[#0d1526] border border-gray-200 dark:border-slate-800 rounded-2xl p-4 shadow-sm"
                >
                  <div className="flex items-center gap-4 flex-wrap sm:flex-nowrap">
                    {/* Brand logo — hidden/neutral if no QR uploaded */}
                    {getBrandLogo(acc.account_type, hasQr)}

                    {/* Details */}
                    <div className="flex-1 min-w-0">
                      {/* 5.2: Hide account type when no QR code is uploaded */}
                      {showType && (
                        <p className="font-bold text-gray-900 dark:text-white text-base break-words">
                          {acc.account_type}
                        </p>
                      )}
                      <p className="text-xs text-gray-400 dark:text-gray-500 mt-0.5">Account Name</p>
                      <p className="text-sm font-semibold text-gray-800 dark:text-gray-200 break-words">
                        {acc.account_name || '—'}
                      </p>
                      {acc.account_number && (
                        <>
                          <p className="text-xs text-gray-400 dark:text-gray-500 mt-1">Account / Mobile Number</p>
                          <p className="text-sm font-semibold text-gray-800 dark:text-gray-200 font-mono break-all">
                            {acc.account_number}
                          </p>
                        </>
                      )}
                      {showType && acc.bank_name && acc.bank_name !== acc.account_type && (
                        <p className="text-xs text-gray-400 dark:text-gray-500 mt-0.5 break-words">{acc.bank_name}</p>
                      )}
                      {!hasQr && (
                        <p className="text-xs text-amber-600 dark:text-amber-400 mt-1">
                          Upload a QR code to identify account type
                        </p>
                      )}
                    </div>

                    {/* QR Code preview */}
                    <div className="flex flex-col items-center gap-1 shrink-0">
                      {acc.qr_code_url ? (
                        <>
                          <p className="text-xs text-gray-400 dark:text-gray-500">QR Code</p>
                          <button
                            type="button"
                            onClick={() => setQrViewUrl(acc.qr_code_url!)}
                            className="w-16 h-16 rounded-xl border border-gray-200 dark:border-slate-700 overflow-hidden bg-white hover:ring-2 hover:ring-blue-400 transition-all"
                          >
                            <img src={acc.qr_code_url} alt="QR" className="w-full h-full object-contain" />
                          </button>
                        </>
                      ) : (
                        <>
                          <p className="text-xs text-gray-400 dark:text-gray-500">QR Code</p>
                          <div className="w-16 h-16 rounded-xl border-2 border-dashed border-gray-200 dark:border-slate-700 flex items-center justify-center">
                            <QrCode size={20} className="text-gray-300 dark:text-slate-600" />
                          </div>
                        </>
                      )}
                    </div>

                    {/* Status + actions */}
                    <div className="flex flex-col items-end gap-3 shrink-0 ml-auto">
                      <span className="px-2.5 py-0.5 rounded-full bg-green-100 dark:bg-green-900/30 text-green-600 dark:text-green-400 text-xs font-semibold">
                        Active
                      </span>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => openEdit(acc)}
                          className="p-1.5 rounded-lg border border-gray-200 dark:border-slate-700 text-gray-500 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-slate-700 transition-colors"
                          title="Edit payment account"
                        >
                          <Edit2 size={14} />
                        </button>
                        <button
                          type="button"
                          onClick={() => setDeleteConfirm({ isOpen: true, id: acc.id })}
                          className="p-1.5 rounded-lg border border-red-200 dark:border-red-900/40 text-red-500 hover:bg-red-50 dark:hover:bg-red-900/20 transition-colors"
                          title="Remove payment account"
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* ── Actions: Add Single or Upload Multiple QR Codes ── */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <button
          type="button"
          onClick={openAdd}
          className="w-full border-2 border-dashed border-blue-300 dark:border-blue-800 rounded-2xl py-6 px-4 flex flex-col items-center gap-2 hover:border-blue-400 dark:hover:border-blue-600 hover:bg-blue-50/50 dark:hover:bg-blue-900/10 transition-all group"
        >
          <div className="w-9 h-9 rounded-full bg-blue-600 flex items-center justify-center shadow-lg group-hover:scale-105 transition-transform">
            <Plus size={18} className="text-white" />
          </div>
          <p className="text-blue-600 dark:text-blue-400 font-semibold text-sm">
            Add Payment Account
          </p>
          <p className="text-gray-400 dark:text-gray-500 text-xs text-center">
            Upload a QR code to auto-detect provider
          </p>
        </button>

        <button
          type="button"
          disabled={uploadingMulti}
          onClick={() => multiQrInputRef.current?.click()}
          className="w-full border-2 border-dashed border-emerald-300 dark:border-emerald-800 rounded-2xl py-6 px-4 flex flex-col items-center gap-2 hover:border-emerald-400 dark:hover:border-emerald-600 hover:bg-emerald-50/50 dark:hover:bg-emerald-900/10 transition-all group disabled:opacity-60"
        >
          <div className="w-9 h-9 rounded-full bg-emerald-600 flex items-center justify-center shadow-lg group-hover:scale-105 transition-transform">
            {uploadingMulti ? (
              <Loader2 size={18} className="text-white animate-spin" />
            ) : (
              <QrCode size={18} className="text-white" />
            )}
          </div>
          <p className="text-emerald-700 dark:text-emerald-400 font-semibold text-sm">
            {uploadingMulti ? 'Uploading QR Codes…' : 'Upload Multiple QR Codes'}
          </p>
          <p className="text-gray-400 dark:text-gray-500 text-xs text-center">
            Select GCash, Maya, and Bank QRs together
          </p>
        </button>

        <input
          ref={multiQrInputRef}
          type="file"
          multiple
          accept="image/png,image/jpeg,image/jpg,image/webp"
          className="hidden"
          onChange={(e) => handleMultipleQrUpload(e.target.files)}
        />
      </div>

      {/* ══════════════════════════════════════
          Add / Edit Modal (outside-click dismissible)
      ══════════════════════════════════════ */}
      {showForm && (
        <div
          className="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={(e) => {
            if (e.target === e.currentTarget) closeForm();
          }}
        >
          <div className="bg-white dark:bg-gray-900 rounded-2xl shadow-2xl w-full max-w-lg max-h-[90vh] overflow-y-auto">
            {/* Modal header */}
            <div className="flex items-center justify-between px-6 py-5 border-b border-gray-200 dark:border-gray-700">
              <h2 className="text-lg font-bold text-gray-900 dark:text-white">
                {editingId ? 'Edit Payment Account' : 'Add Payment Account'}
              </h2>
              <button
                type="button"
                onClick={closeForm}
                className="p-1.5 rounded-lg text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-800 hover:text-gray-600 dark:hover:text-gray-200 transition-colors"
              >
                <X size={18} />
              </button>
            </div>

            <form onSubmit={handleSubmit} className="p-6 space-y-5">
              {/* Step 1: Upload QR Code first so provider can be auto-detected */}
              <div>
                <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1.5">
                  Upload QR Code
                </label>
                {form.qr_preview ? (
                  <div className="space-y-2">
                    <div className="relative w-full h-[140px] rounded-xl border border-gray-200 dark:border-gray-600 overflow-hidden group bg-gray-50 dark:bg-gray-800">
                      <img src={form.qr_preview} alt="QR" className="w-full h-full object-contain" />
                      <button
                        type="button"
                        onClick={() =>
                          setForm((f) => ({
                            ...f,
                            qr_code: null,
                            qr_preview: null,
                            account_type: '',
                            bank_name: '',
                            detectionStatus: null,
                          }))
                        }
                        className="absolute top-2 right-2 bg-red-500 text-white rounded-full p-1.5 shadow hover:bg-red-600 transition-colors"
                        title="Remove QR code"
                      >
                        <X size={12} />
                      </button>
                    </div>
                    {form.detectionStatus && (
                      <div className="flex items-center gap-1.5 text-xs font-medium text-blue-700 dark:text-blue-300 bg-blue-50 dark:bg-blue-900/20 px-3 py-1.5 rounded-lg">
                        {detectingQr ? (
                          <Loader2 size={13} className="animate-spin shrink-0" />
                        ) : (
                          <Sparkles size={13} className="shrink-0" />
                        )}
                        <span className="break-words">{form.detectionStatus}</span>
                      </div>
                    )}
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => qrInputRef.current?.click()}
                    className="w-full h-[120px] border-2 border-dashed border-gray-300 dark:border-gray-600 rounded-xl flex flex-col items-center justify-center gap-1.5 text-gray-400 hover:border-blue-400 hover:text-blue-500 dark:hover:border-blue-600 transition-colors"
                  >
                    <Upload size={24} className="text-gray-400" />
                    <span className="text-xs font-medium">Click to upload payment QR code</span>
                    <span className="text-[10px] text-gray-400">Account type is automatically identified from the QR</span>
                  </button>
                )}
                <input
                  ref={qrInputRef}
                  type="file"
                  accept="image/png,image/jpeg,image/jpg,image/webp"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void handleSingleQrSelect(f);
                  }}
                />
              </div>

              {/* 5.2: Account Type ONLY appears once a QR code is uploaded */}
              {hasQrInForm && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1.5">
                      Detected Account Type
                    </label>
                    <div className="relative">
                      <div className="absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none flex items-center justify-center">
                        {form.account_type === 'GCash' && (
                          <img src={gcashLogo} alt="GCash" className="w-5 h-5 object-contain" />
                        )}
                        {form.account_type === 'Maya' && (
                          <img src={mayaLogo} alt="Maya" className="w-5 h-5 object-contain rounded bg-black" />
                        )}
                        {form.account_type === 'Bank Card' && <span className="text-sm">🏦</span>}
                        {form.account_type === 'Credit Card/Debit Card' && (
                          <CreditCard size={14} className="text-gray-500" />
                        )}
                      </div>
                      <select
                        value={form.account_type}
                        onChange={(e) => setForm((f) => ({ ...f, account_type: e.target.value }))}
                        className="w-full pl-10 pr-6 py-2.5 border border-gray-300 dark:border-gray-600 rounded-xl bg-white dark:bg-gray-800 text-sm text-gray-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-blue-500 appearance-none"
                      >
                        <option value="">Select type…</option>
                        {ACCOUNT_TYPES.map((t) => (
                          <option key={t} value={t}>{t}</option>
                        ))}
                      </select>
                      <div className="absolute right-3 top-1/2 -translate-y-1/2 pointer-events-none text-gray-400">▾</div>
                    </div>
                  </div>

                  {(form.account_type === 'Bank Card' || form.account_type === 'Credit Card/Debit Card') && (
                    <div>
                      <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1.5">
                        Bank / Provider Name
                      </label>
                      <input
                        type="text"
                        value={form.bank_name}
                        onChange={(e) => setForm((f) => ({ ...f, bank_name: e.target.value }))}
                        placeholder="e.g. BDO, BPI, UnionBank"
                        className="w-full px-3 py-2.5 border border-gray-300 dark:border-gray-600 rounded-xl bg-white dark:bg-gray-800 text-sm text-gray-900 dark:text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-blue-500"
                      />
                    </div>
                  )}
                </div>
              )}

              {/* Account Name & Number */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1.5">
                    Account Name
                  </label>
                  <input
                    type="text"
                    value={form.account_name}
                    onChange={(e) => setForm((f) => ({ ...f, account_name: e.target.value }))}
                    placeholder="e.g. Juan Dela Cruz"
                    className="w-full px-3 py-2.5 border border-gray-300 dark:border-gray-600 rounded-xl bg-white dark:bg-gray-800 text-sm text-gray-900 dark:text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-blue-500"
                  />
                </div>

                <div>
                  <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1.5">
                    Account / Mobile Number
                  </label>
                  <input
                    type="text"
                    value={form.account_number}
                    onChange={(e) => setForm((f) => ({ ...f, account_number: e.target.value }))}
                    placeholder="e.g. 0917 123 4567"
                    className="w-full px-3 py-2.5 border border-gray-300 dark:border-gray-600 rounded-xl bg-white dark:bg-gray-800 text-sm text-gray-900 dark:text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-blue-500"
                  />
                </div>
              </div>

              {/* Action buttons */}
              <div className="flex gap-3 pt-1">
                <button
                  type="button"
                  onClick={closeForm}
                  className="flex-1 py-2.5 rounded-xl border border-gray-300 dark:border-gray-600 text-gray-700 dark:text-gray-300 text-sm font-semibold hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={createMutation.isPending || updateMutation.isPending || detectingQr}
                  className="flex-1 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-700 active:scale-95 text-white text-sm font-bold transition-all disabled:opacity-60 flex items-center justify-center gap-2 shadow-lg shadow-blue-600/20"
                >
                  {createMutation.isPending || updateMutation.isPending ? (
                    <><div className="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" /> Saving…</>
                  ) : (
                    editingId ? 'Save Changes' : 'Save Account'
                  )}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* QR View Modal (outside-click dismissible) */}
      {qrViewUrl && (
        <div
          className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setQrViewUrl(null)}
        >
          <div
            className="relative bg-white dark:bg-gray-900 rounded-2xl p-5 shadow-2xl max-w-[300px] w-full"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              onClick={() => setQrViewUrl(null)}
              className="absolute top-3 right-3 text-gray-400 hover:text-gray-600 dark:hover:text-gray-200"
            >
              <X size={18} />
            </button>
            <div className="flex items-center gap-2 mb-3">
              <QrCode size={18} className="text-blue-500" />
              <h3 className="font-bold text-gray-900 dark:text-white text-sm">QR Code</h3>
            </div>
            <img
              src={qrViewUrl}
              alt="QR Code"
              className="w-full rounded-xl border border-gray-200 dark:border-gray-700 object-contain bg-gray-50 dark:bg-gray-800"
            />
          </div>
        </div>
      )}

      {/* Delete Confirm */}
      <ConfirmDialog
        isOpen={deleteConfirm.isOpen}
        title="Remove Payment Account?"
        message="Are you sure you want to remove this payment account? This cannot be undone."
        onConfirm={handleDelete}
        onCancel={() => setDeleteConfirm({ isOpen: false, id: 0 })}
        confirmText="Remove"
        isDangerous
        isLoading={deleteMutation.isPending}
      />
    </div>
  );
};
