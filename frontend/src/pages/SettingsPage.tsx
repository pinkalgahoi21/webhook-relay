import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { useAuth } from '../context/AuthContext';
import { useTheme } from '../context/ThemeContext';
import { api, getBaseUrl } from '../api/client';
import { Button } from '../components/common/Button';
import {
  Settings as SettingsIcon,
  LogOut,
  Sun,
  Moon,
  Activity,
  Database,
  CheckCircle2,
  XCircle,
  RefreshCw,
} from 'lucide-react';

export const SettingsPage: React.FC = () => {
  const { email, logout } = useAuth();
  const { theme, setTheme } = useTheme();

  const baseUrl = getBaseUrl();

  const {
    data: health,
    isLoading: loadingHealth,
    refetch: refetchHealth,
    isFetching: fetchingHealth,
  } = useQuery({
    queryKey: ['health-status'],
    queryFn: () => api.health.check(),
    refetchInterval: 15000,
  });

  return (
    <div className="max-w-3xl mx-auto space-y-6 animate-in fade-in duration-150">
      <div>
        <h2 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100 flex items-center gap-2.5">
          <SettingsIcon className="w-6 h-6 text-indigo-500" />
          <span>Dashboard & Account Settings</span>
        </h2>
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">
          Tenant account identity, theme preferences, and backend connection health
        </p>
      </div>

      {/* Account Info */}
      <div className="p-6 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm space-y-4">
        <h3 className="font-semibold text-sm uppercase tracking-wider text-slate-500">
          Tenant Identity
        </h3>
        <div className="flex items-center justify-between p-4 rounded-xl bg-slate-50 dark:bg-slate-800/50">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-full bg-indigo-100 dark:bg-indigo-950 text-indigo-600 dark:text-indigo-400 flex items-center justify-center font-bold">
              {email ? email.charAt(0).toUpperCase() : 'T'}
            </div>
            <div>
              <div className="text-xs text-slate-400">Current Logged-in Tenant</div>
              <div className="text-sm font-semibold text-slate-900 dark:text-slate-100 font-mono">
                {email || 'Active Tenant Session'}
              </div>
            </div>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={logout}
            icon={<LogOut className="w-4 h-4 text-rose-500" />}
          >
            Sign Out
          </Button>
        </div>
      </div>

      {/* Appearance / Theme */}
      <div className="p-6 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm space-y-4">
        <h3 className="font-semibold text-sm uppercase tracking-wider text-slate-500">
          Appearance Theme
        </h3>
        <div className="grid grid-cols-2 gap-4">
          <button
            type="button"
            onClick={() => setTheme('light')}
            className={`p-4 rounded-xl border text-left flex items-start gap-3 transition-all ${
              theme === 'light'
                ? 'border-indigo-600 bg-indigo-50/50 text-indigo-950 ring-2 ring-indigo-500/20 dark:bg-slate-800'
                : 'border-slate-200 dark:border-slate-800 hover:bg-slate-50 dark:hover:bg-slate-800/40 text-slate-600 dark:text-slate-400'
            }`}
          >
            <Sun className="w-5 h-5 text-amber-500 shrink-0 mt-0.5" />
            <div>
              <div className="font-semibold text-sm text-slate-900 dark:text-slate-100">Light Mode</div>
              <div className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                Crisp high-contrast daylight styling
              </div>
            </div>
          </button>

          <button
            type="button"
            onClick={() => setTheme('dark')}
            className={`p-4 rounded-xl border text-left flex items-start gap-3 transition-all ${
              theme === 'dark'
                ? 'border-indigo-500 bg-indigo-950/40 text-indigo-200 ring-2 ring-indigo-500/20'
                : 'border-slate-200 dark:border-slate-800 hover:bg-slate-50 dark:hover:bg-slate-800/40 text-slate-600 dark:text-slate-400'
            }`}
          >
            <Moon className="w-5 h-5 text-indigo-400 shrink-0 mt-0.5" />
            <div>
              <div className="font-semibold text-sm text-slate-900 dark:text-slate-100">Dark Mode</div>
              <div className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                Easy on the eyes for developer environments
              </div>
            </div>
          </button>
        </div>
      </div>

      {/* Backend & Health Status */}
      <div className="p-6 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="font-semibold text-sm uppercase tracking-wider text-slate-500">
            Backend Target & Connectivity
          </h3>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => refetchHealth()}
            disabled={fetchingHealth}
            icon={<RefreshCw className={`w-3.5 h-3.5 ${fetchingHealth ? 'animate-spin' : ''}`} />}
          >
            Probe Health
          </Button>
        </div>

        <div className="space-y-3">
          <div className="flex items-center justify-between p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/50 text-xs">
            <span className="text-slate-500 dark:text-slate-400">Configured Base API URL</span>
            <code className="font-mono font-semibold text-indigo-600 dark:text-indigo-400 bg-white dark:bg-slate-900 px-2 py-1 rounded-md border border-slate-200 dark:border-slate-700">
              {baseUrl}
            </code>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            {/* Overall Health */}
            <div className="p-3.5 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900">
              <div className="text-slate-400 text-[11px] mb-1">FastAPI Engine</div>
              <div className="flex items-center gap-2">
                {health?.status === 'ok' ? (
                  <>
                    <CheckCircle2 className="w-4 h-4 text-emerald-500" />
                    <span className="font-semibold text-xs text-emerald-600 dark:text-emerald-400">
                      Healthy (200 OK)
                    </span>
                  </>
                ) : (
                  <>
                    <XCircle className="w-4 h-4 text-rose-500" />
                    <span className="font-semibold text-xs text-rose-500">
                      {loadingHealth ? 'Checking...' : 'Unreachable'}
                    </span>
                  </>
                )}
              </div>
            </div>

            {/* PostgreSQL */}
            <div className="p-3.5 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900">
              <div className="text-slate-400 text-[11px] mb-1">PostgreSQL 16</div>
              <div className="flex items-center gap-2">
                {health?.db === 'ok' ? (
                  <>
                    <Database className="w-4 h-4 text-emerald-500" />
                    <span className="font-semibold text-xs text-emerald-600 dark:text-emerald-400">
                      Connected
                    </span>
                  </>
                ) : (
                  <>
                    <XCircle className="w-4 h-4 text-rose-500" />
                    <span className="font-semibold text-xs text-rose-500">
                      {loadingHealth ? 'Checking...' : 'Disconnected'}
                    </span>
                  </>
                )}
              </div>
            </div>

            {/* Redis */}
            <div className="p-3.5 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900">
              <div className="text-slate-400 text-[11px] mb-1">Redis 7 (Rate Limits / CB)</div>
              <div className="flex items-center gap-2">
                {health?.redis === 'ok' ? (
                  <>
                    <Activity className="w-4 h-4 text-emerald-500" />
                    <span className="font-semibold text-xs text-emerald-600 dark:text-emerald-400">
                      Connected
                    </span>
                  </>
                ) : (
                  <>
                    <XCircle className="w-4 h-4 text-rose-500" />
                    <span className="font-semibold text-xs text-rose-500">
                      {loadingHealth ? 'Checking...' : 'Disconnected'}
                    </span>
                  </>
                )}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
