import React from 'react';
import { Menu, ChevronRight, BookOpen, ArrowUpRight } from 'lucide-react';
export interface TopbarProps {
  onOpenMobileMenu: () => void;
  title?: string;
  action?: React.ReactNode;
}
export const Topbar: React.FC<TopbarProps> = ({
  onOpenMobileMenu,
  title,
  action,
}) => (
  <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-slate-200 bg-white/95 px-4 backdrop-blur-sm dark:border-slate-800 dark:bg-slate-950/95 sm:px-8">
    <div className="flex min-w-0 items-center gap-3 text-xs">
      <button
        type="button"
        onClick={onOpenMobileMenu}
        className="relay-icon-button lg:hidden"
        aria-label="Open navigation menu"
      >
        <Menu size={18} />
      </button>
      <span className="hidden text-slate-400 sm:inline">Workspace</span>
      <ChevronRight size={13} className="hidden text-slate-300 sm:block" />
      <span className="truncate font-medium text-slate-700 dark:text-slate-200">
        {title}
      </span>
    </div>
    <div className="flex items-center gap-4">
      {action}
      <a
        href="/docs"
        target="_blank"
        rel="noreferrer"
        className="flex items-center gap-1.5 text-[11px] text-slate-500 hover:text-slate-900 dark:hover:text-white"
      >
        <BookOpen size={14} />
        <span className="hidden sm:inline">API reference</span>
        <ArrowUpRight size={12} />
      </a>
    </div>
  </header>
);
