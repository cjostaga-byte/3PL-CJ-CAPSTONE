import React, { useState } from 'react';
import { createPortal } from 'react-dom';
import { LogOut, Loader2 } from 'lucide-react';

interface LogoutButtonProps {
  onLogout: () => Promise<void> | void;
  variant?: 'sidebar' | 'menu' | 'employee';
  className?: string;
}

export const LogoutButton: React.FC<LogoutButtonProps> = ({
  onLogout,
  variant = 'sidebar',
  className = '',
}) => {
  const [isLoggingOut, setIsLoggingOut] = useState(false);

  const handleClick = async () => {
    if (isLoggingOut) return;
    setIsLoggingOut(true);
    try {
      await Promise.all([
        Promise.resolve(onLogout()),
        new Promise((resolve) => setTimeout(resolve, 600)),
      ]);
    } catch {
      setIsLoggingOut(false);
    }
  };

  const baseClasses =
    variant === 'menu'
      ? 'w-full px-4 py-2.5 flex items-center justify-between gap-3 rounded-lg border border-black/80 dark:border-red-500/75 ring-1 ring-red-600/75 dark:ring-black/80 bg-white dark:bg-gray-900 text-gray-900 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/30 transition-all duration-200 font-semibold text-sm disabled:opacity-75'
      : variant === 'employee'
      ? 'w-full flex items-center justify-center gap-3 px-4 py-3 rounded-2xl border border-black/80 dark:border-red-500/75 ring-1 ring-red-600/75 dark:ring-black/80 bg-white dark:bg-red-950/30 text-red-700 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/40 transition-all duration-200 font-semibold text-sm disabled:opacity-75'
      : 'w-full flex items-center gap-3 px-4 py-3 rounded-lg border border-black/80 dark:border-red-500/75 ring-1 ring-red-600/75 dark:ring-black/80 bg-white dark:bg-gray-900 text-red-700 dark:text-red-400 hover:bg-red-50 dark:hover:bg-gray-800 transition-all duration-200 font-semibold disabled:opacity-75';

  return (
    <>
      <button
        type="button"
        onClick={handleClick}
        disabled={isLoggingOut}
        className={`${baseClasses} ${isLoggingOut ? 'animate-pulse scale-[0.98]' : ''} ${className}`}
      >
        <span className="flex items-center gap-2.5">
          {isLoggingOut ? (
            <Loader2 size={variant === 'menu' ? 16 : 18} className="animate-spin text-red-600" />
          ) : (
            <LogOut size={variant === 'menu' ? 16 : 18} className="text-red-600 dark:text-red-400" />
          )}
          <span>{isLoggingOut ? 'Logging out...' : 'Logout'}</span>
        </span>
      </button>

      {isLoggingOut &&
        typeof document !== 'undefined' &&
        createPortal(
          <div className="fixed inset-0 z-[9999] flex items-center justify-center bg-black/55 backdrop-blur-sm animate-in fade-in duration-200">
            <div className="mx-4 w-full max-w-xs rounded-2xl bg-white dark:bg-gray-900 p-6 text-center shadow-2xl border border-black/80 dark:border-red-500/75 ring-1 ring-red-600/75 dark:ring-black/80">
              <div className="mx-auto mb-4 relative flex h-14 w-14 items-center justify-center">
                <span className="absolute inset-0 rounded-full border-4 border-red-200 dark:border-red-900/40" />
                <span className="absolute inset-0 rounded-full border-4 border-t-red-600 border-r-black dark:border-r-white border-b-transparent border-l-transparent animate-spin" />
                <LogOut className="h-5 w-5 text-red-600 dark:text-red-400" />
              </div>
              <p className="text-base font-bold text-gray-900 dark:text-white">Logging out...</p>
              <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                Securing and ending your session
              </p>
            </div>
          </div>,
          document.body
        )}
    </>
  );
};

export default LogoutButton;
