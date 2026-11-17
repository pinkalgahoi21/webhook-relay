import React from 'react';
import { NavLink } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { useTheme } from '../../context/ThemeContext';
import {
  LayoutDashboard,
  Globe,
  KeyRound,
  Layers,
  Send,
  Settings,
  LogOut,
  Sun,
  Moon,
  ArrowUpRight,
  Webhook,
} from 'lucide-react';

export interface SidebarProps {
  onCloseMobile?: () => void;
}
export const Sidebar: React.FC<SidebarProps> = ({ onCloseMobile }) => {
  const { email, logout } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const groups = [
    {
      label: 'Workspace',
      items: [
        { to: '/', label: 'Overview', icon: LayoutDashboard },
        { to: '/endpoints', label: 'Endpoints', icon: Globe },
        { to: '/events', label: 'Events', icon: Layers },
        { to: '/deliveries', label: 'Deliveries', icon: Send },
      ],
    },
    {
      label: 'Developer',
      items: [
        { to: '/api-keys', label: 'API keys', icon: KeyRound },
        { to: '/test-event', label: 'Send test event', icon: ArrowUpRight },
        { to: '/settings', label: 'Settings', icon: Settings },
      ],
    },
  ];
  return (
    <aside className="relay-sidebar w-60 flex flex-col h-full select-none">
      <div className="flex h-[76px] items-center gap-2.5 px-6">
        <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900">
          <Webhook size={21} strokeWidth={1.65} />
        </span>
        <span className="text-[17px] font-semibold tracking-[-0.06em]">
          webhook<span className="font-normal text-slate-400"> / </span>relay
        </span>
      </div>
      <div className="mx-4 mb-7 flex items-center gap-2.5 rounded-lg border border-slate-200 bg-white px-3 py-2.5 dark:border-slate-700 dark:bg-slate-900">
        <span className="flex h-7 w-7 items-center justify-center rounded-md bg-slate-100 text-xs font-semibold dark:bg-slate-800">
          W
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-xs font-semibold">My workspace</p>
          <p className="mt-0.5 text-[10px] text-slate-500">
            Webhook infrastructure
          </p>
        </div>
      </div>
      <nav
        className="flex-1 space-y-7 overflow-y-auto px-3"
        aria-label="Main navigation"
      >
        {groups.map((group) => (
          <div key={group.label}>
            <p className="mb-2 px-3 text-[10px] font-medium uppercase tracking-[0.12em] text-slate-400">
              {group.label}
            </p>
            <div className="space-y-1">
              {group.items.map(({ to, label, icon: Icon }) => (
                <NavLink
                  key={to}
                  to={to}
                  end={to === '/'}
                  onClick={onCloseMobile}
                  className={({ isActive }) =>
                    `relay-nav-link flex items-center gap-3 rounded-md px-3 py-2 text-[13px] transition-colors ${isActive ? 'relay-nav-active font-medium' : 'text-slate-500 hover:bg-slate-200/50 hover:text-slate-900 dark:hover:bg-slate-800 dark:hover:text-slate-100'}`
                  }
                >
                  <Icon size={16} strokeWidth={1.65} />
                  <span>{label}</span>
                </NavLink>
              ))}
            </div>
          </div>
        ))}
      </nav>
      <div className="m-4 rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center gap-2 text-xs font-medium">
          <Webhook size={14} />
          Built for reliable delivery
        </div>
        <p className="mt-1.5 text-[11px] leading-relaxed text-slate-500">
          Your events. Every destination.
        </p>
      </div>
      <div className="border-t border-slate-200 p-4 dark:border-slate-800">
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-slate-200 text-xs font-medium dark:bg-slate-800">
            {email?.slice(0, 2).toUpperCase() || 'WS'}
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-xs font-medium">Your account</p>
            <p className="mt-0.5 truncate text-[10px] text-slate-500">
              {email || 'Workspace member'}
            </p>
          </div>
          <button
            type="button"
            onClick={toggleTheme}
            className="relay-icon-button"
            aria-label="Toggle color theme"
          >
            {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
          </button>
          <button
            type="button"
            onClick={logout}
            className="relay-icon-button"
            aria-label="Log out"
            title="Log out"
          >
            <LogOut size={15} />
          </button>
        </div>
      </div>
    </aside>
  );
};
