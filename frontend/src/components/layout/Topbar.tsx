import React from 'react';
import { Menu } from 'lucide-react';

export interface TopbarProps {
  onOpenMobileMenu: () => void;
  title?: string;
  action?: React.ReactNode;
}

export const Topbar: React.FC<TopbarProps> = ({ onOpenMobileMenu, title, action }) => {
  return (
    <header className="h-16 border-b border-slate-200 dark:border-slate-800 bg-white/80 dark:bg-slate-900/80 backdrop-blur-md px-4 sm:px-8 flex items-center justify-between sticky top-0 z-30">
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={onOpenMobileMenu}
          className="lg:hidden p-2 rounded-lg text-slate-500 hover:text-slate-700 dark:hover:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
          aria-label="Open navigation menu"
        >
          <Menu className="w-5 h-5" />
        </button>
        {title && (
          <h1 className="text-lg font-bold text-slate-900 dark:text-slate-100 tracking-tight">
            {title}
          </h1>
        )}
      </div>

      <div className="flex items-center gap-3">{action}</div>
    </header>
  );
};
