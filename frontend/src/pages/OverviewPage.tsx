import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api } from '../api/client';
import { Button } from '../components/common/Button';
import { Skeleton } from '../components/common/Skeleton';
import { EmptyState } from '../components/common/EmptyState';
import { AddEndpointModal } from '../components/endpoints/AddEndpointModal';
import { SecretRevealModal } from '../components/common/SecretRevealModal';
import { SendTestEventModal } from '../components/events/SendTestEventModal';
import { EventDetailDrawer } from '../components/events/EventDetailDrawer';
import { EventDetailItem, EndpointCreateResponse } from '../api/types';
import {
  Plus,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Layers,
  ArrowRight,
  Globe,
  Radio,
  Zap,
} from 'lucide-react';

export const OverviewPage: React.FC = () => {
  const [isAddEndpointOpen, setIsAddEndpointOpen] = useState(false);
  const [createdEndpoint, setCreatedEndpoint] = useState<EndpointCreateResponse | null>(null);
  const [isTestEventOpen, setIsTestEventOpen] = useState(false);
  const [selectedEvent, setSelectedEvent] = useState<EventDetailItem | null>(null);

  // Deliveries counts by status
  const { data: succeededDeliveries, isLoading: loadingSucceeded } = useQuery({
    queryKey: ['deliveries-count', 'succeeded'],
    queryFn: () => api.deliveries.list({ status: 'succeeded', limit: 100 }),
    refetchInterval: 10000,
  });

  const { data: pendingDeliveries, isLoading: loadingPending } = useQuery({
    queryKey: ['deliveries-count', 'pending'],
    queryFn: () => api.deliveries.list({ status: 'pending', limit: 100 }),
    refetchInterval: 5000,
  });

  const { data: inFlightDeliveries, isLoading: loadingInFlight } = useQuery({
    queryKey: ['deliveries-count', 'in_flight'],
    queryFn: () => api.deliveries.list({ status: 'in_flight', limit: 100 }),
    refetchInterval: 5000,
  });

  const { data: deadDeliveries, isLoading: loadingDead } = useQuery({
    queryKey: ['deliveries-count', 'dead'],
    queryFn: () => api.deliveries.list({ status: 'dead', limit: 100 }),
    refetchInterval: 10000,
  });

  // Endpoints for warning banner
  const { data: endpoints } = useQuery({
    queryKey: ['endpoints'],
    queryFn: () => api.endpoints.list(),
  });

  // Recent Events
  const { data: recentEvents, isLoading: loadingEvents } = useQuery({
    queryKey: ['events-recent'],
    queryFn: () => api.events.list({ limit: 5 }),
    refetchInterval: 10000,
  });

  const degradedEndpoints =
    endpoints?.filter(
      (ep) => ep.status === 'disabled' || ep.consecutive_failures > 0
    ) || [];

  return (
    <div className="space-y-8 animate-in fade-in duration-150">
      {/* Top Banner Actions */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100">
            System Overview
          </h2>
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">
            Real-time delivery status, degraded endpoints, and event throughput
          </p>
        </div>
        <div className="flex items-center gap-3">
          <Button
            variant="outline"
            onClick={() => setIsTestEventOpen(true)}
            icon={<Zap className="w-4 h-4 text-indigo-500" />}
          >
            Send Test Event
          </Button>
          <Button
            variant="primary"
            onClick={() => setIsAddEndpointOpen(true)}
            icon={<Plus className="w-4 h-4" />}
          >
            Add Endpoint
          </Button>
        </div>
      </div>

      {/* Warning Banner: Disabled or Failing Endpoints */}
      {degradedEndpoints.length > 0 && (
        <div className="p-4 rounded-2xl border border-amber-300 bg-amber-50 dark:border-amber-900/60 dark:bg-amber-950/40 text-amber-950 dark:text-amber-200">
          <div className="flex items-start gap-3">
            <AlertTriangle className="w-5 h-5 text-amber-600 dark:text-amber-400 shrink-0 mt-0.5" />
            <div className="flex-1">
              <div className="font-semibold text-sm">
                Attention Required: {degradedEndpoints.length} endpoint
                {degradedEndpoints.length === 1 ? '' : 's'} experiencing issues or paused
              </div>
              <p className="mt-1 text-xs text-amber-900/80 dark:text-amber-300/80">
                The following destinations are either manually disabled or have tripped the circuit breaker due to consecutive delivery failures:
              </p>
              <div className="mt-3 divide-y divide-amber-200/60 dark:divide-amber-900/40 rounded-xl bg-white/60 dark:bg-slate-900/60 border border-amber-200 dark:border-amber-900/60">
                {degradedEndpoints.map((ep) => (
                  <div key={ep.id} className="p-2.5 px-3.5 flex items-center justify-between text-xs">
                    <div className="flex items-center gap-2 truncate pr-2">
                      <Globe className="w-3.5 h-3.5 text-slate-400" />
                      <span className="font-mono truncate">{ep.url}</span>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      {ep.status === 'disabled' && (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300">
                          Disabled
                        </span>
                      )}
                      {ep.consecutive_failures > 0 && (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300">
                          {ep.consecutive_failures} failure{ep.consecutive_failures > 1 ? 's' : ''}
                        </span>
                      )}
                      <Link
                        to="/endpoints"
                        className="text-xs font-semibold text-indigo-600 dark:text-indigo-400 hover:underline ml-2"
                      >
                        Inspect →
                      </Link>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Metrics Stat Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 sm:gap-6">
        {/* Succeeded */}
        <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
          <div className="flex items-center justify-between text-slate-500 dark:text-slate-400 text-xs font-semibold uppercase tracking-wider mb-2">
            <span>Succeeded</span>
            <div className="w-8 h-8 rounded-lg bg-emerald-50 dark:bg-emerald-950/60 text-emerald-600 dark:text-emerald-400 flex items-center justify-center">
              <CheckCircle2 className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900 dark:text-slate-100">
            {loadingSucceeded ? <Skeleton className="h-8 w-16" /> : succeededDeliveries?.length ?? 0}
          </div>
          <div className="text-xs text-slate-400 mt-1">Delivered with 2xx status</div>
        </div>

        {/* Pending */}
        <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
          <div className="flex items-center justify-between text-slate-500 dark:text-slate-400 text-xs font-semibold uppercase tracking-wider mb-2">
            <span>Pending</span>
            <div className="w-8 h-8 rounded-lg bg-amber-50 dark:bg-amber-950/60 text-amber-600 dark:text-amber-400 flex items-center justify-center">
              <Clock className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900 dark:text-slate-100">
            {loadingPending ? <Skeleton className="h-8 w-16" /> : pendingDeliveries?.length ?? 0}
          </div>
          <div className="text-xs text-slate-400 mt-1">Queued or waiting for backoff</div>
        </div>

        {/* In Flight */}
        <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
          <div className="flex items-center justify-between text-slate-500 dark:text-slate-400 text-xs font-semibold uppercase tracking-wider mb-2">
            <span>In Flight</span>
            <div className="w-8 h-8 rounded-lg bg-sky-50 dark:bg-sky-950/60 text-sky-600 dark:text-sky-400 flex items-center justify-center">
              <Radio className="w-4 h-4 animate-pulse" />
            </div>
          </div>
          <div className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900 dark:text-slate-100">
            {loadingInFlight ? <Skeleton className="h-8 w-16" /> : inFlightDeliveries?.length ?? 0}
          </div>
          <div className="text-xs text-slate-400 mt-1">Actively executing HTTP POST</div>
        </div>

        {/* Dead / Exhausted */}
        <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
          <div className="flex items-center justify-between text-slate-500 dark:text-slate-400 text-xs font-semibold uppercase tracking-wider mb-2">
            <span>Dead (DLQ)</span>
            <div className="w-8 h-8 rounded-lg bg-rose-50 dark:bg-rose-950/60 text-rose-600 dark:text-rose-400 flex items-center justify-center">
              <AlertTriangle className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl sm:text-3xl font-bold tracking-tight text-rose-600 dark:text-rose-400">
            {loadingDead ? <Skeleton className="h-8 w-16" /> : deadDeliveries?.length ?? 0}
          </div>
          <div className="text-xs text-slate-400 mt-1">Max retries exceeded</div>
        </div>
      </div>

      {/* Recent Events Section */}
      <div className="p-6 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <Layers className="w-5 h-5 text-indigo-500" />
            <h3 className="font-semibold text-base text-slate-900 dark:text-slate-100">
              Recent Ingested Events
            </h3>
          </div>
          <Link
            to="/events"
            className="text-xs font-semibold text-indigo-600 dark:text-indigo-400 hover:underline flex items-center gap-1"
          >
            <span>View all events</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </Link>
        </div>

        {loadingEvents ? (
          <div className="space-y-3 py-2">
            <Skeleton className="h-12 w-full rounded-xl" count={3} />
          </div>
        ) : !recentEvents || recentEvents.length === 0 ? (
          <EmptyState
            title="No events ingested yet"
            description="Use your API keys to send webhooks or launch the test event sender."
            actionLabel="Send First Test Event"
            onAction={() => setIsTestEventOpen(true)}
            actionIcon={<Zap className="w-4 h-4" />}
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 dark:border-slate-800 text-slate-400 uppercase font-semibold">
                <tr>
                  <th className="pb-3 px-2">Type</th>
                  <th className="pb-3 px-2">Event ID</th>
                  <th className="pb-3 px-2">Idempotency Key</th>
                  <th className="pb-3 px-2 text-right">Created</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
                {recentEvents.map((evt) => (
                  <tr
                    key={evt.id}
                    onClick={() =>
                      setSelectedEvent({
                        ...evt,
                        delivery_count: 0,
                      })
                    }
                    className="hover:bg-slate-50 dark:hover:bg-slate-800/40 cursor-pointer transition-colors"
                  >
                    <td className="py-3 px-2 font-semibold text-indigo-600 dark:text-indigo-400">
                      {evt.type}
                    </td>
                    <td className="py-3 px-2 font-mono text-slate-500 dark:text-slate-400 truncate max-w-xs">
                      {evt.id}
                    </td>
                    <td className="py-3 px-2 font-mono text-slate-500 dark:text-slate-400 truncate max-w-xs">
                      {evt.idempotency_key}
                    </td>
                    <td className="py-3 px-2 text-right text-slate-400">
                      {new Date(evt.created_at).toLocaleTimeString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Modals */}
      <AddEndpointModal
        isOpen={isAddEndpointOpen}
        onClose={() => setIsAddEndpointOpen(false)}
        onCreated={(ep) => setCreatedEndpoint(ep)}
      />

      {createdEndpoint && (
        <SecretRevealModal
          isOpen={!!createdEndpoint}
          onClose={() => setCreatedEndpoint(null)}
          secret={createdEndpoint.secret}
          type="endpoint_secret"
        />
      )}

      <SendTestEventModal
        isOpen={isTestEventOpen}
        onClose={() => setIsTestEventOpen(false)}
      />

      <EventDetailDrawer
        isOpen={!!selectedEvent}
        onClose={() => setSelectedEvent(null)}
        event={selectedEvent}
      />
    </div>
  );
};
