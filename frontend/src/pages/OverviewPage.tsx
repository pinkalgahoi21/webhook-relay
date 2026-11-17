import React, { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  Plus,
  ArrowUpRight,
  ArrowRight,
  RefreshCw,
  Globe,
  CircleCheck,
  Clock3,
  Radio,
  AlertCircle,
  Webhook,
  Layers,
  Terminal,
  ChevronRight,
} from 'lucide-react';
import { api } from '../api/client';
import { Button } from '../components/common/Button';
import { Skeleton } from '../components/common/Skeleton';
import { Badge } from '../components/common/Badge';
import { AddEndpointModal } from '../components/endpoints/AddEndpointModal';
import { SecretRevealModal } from '../components/common/SecretRevealModal';
import { SendTestEventModal } from '../components/events/SendTestEventModal';
import { EventDetailDrawer } from '../components/events/EventDetailDrawer';
import {
  EventDetailItem,
  EndpointCreateResponse,
  DeliveryStatus,
} from '../api/types';
import { useToast } from '../components/common/Toast';

const statuses: {
  key: DeliveryStatus;
  label: string;
  description: string;
  icon: typeof CircleCheck;
  color: string;
}[] = [
  {
    key: 'succeeded',
    label: 'Succeeded',
    description: 'Delivered successfully',
    icon: CircleCheck,
    color: 'bg-emerald-500',
  },
  {
    key: 'pending',
    label: 'Pending',
    description: 'Queued for delivery',
    icon: Clock3,
    color: 'bg-amber-400',
  },
  {
    key: 'in_flight',
    label: 'In flight',
    description: 'Being delivered now',
    icon: Radio,
    color: 'bg-slate-400',
  },
  {
    key: 'dead',
    label: 'Failed',
    description: 'Ready for review or replay',
    icon: AlertCircle,
    color: 'bg-rose-400',
  },
];

export const OverviewPage: React.FC = () => {
  const { error: showError } = useToast();
  const queryClient = useQueryClient();
  const [isAddEndpointOpen, setIsAddEndpointOpen] = useState(false);
  const [createdEndpoint, setCreatedEndpoint] =
    useState<EndpointCreateResponse | null>(null);
  const [isTestEventOpen, setIsTestEventOpen] = useState(false);
  const [selectedEvent, setSelectedEvent] = useState<EventDetailItem | null>(
    null
  );
  const { data: relatedDeliveries } = useQuery({
    queryKey: ['event-deliveries', selectedEvent?.id],
    queryFn: () =>
      api.deliveries.list({ limit: 100, event_id: selectedEvent!.id }),
    enabled: !!selectedEvent,
  });
  const {
    data: counts,
    isLoading: loadingCounts,
    isError: countsError,
    isFetching,
  } = useQuery({
    queryKey: ['delivery-summary'],
    queryFn: () => api.deliveries.summary(),
    refetchInterval: 5000,
  });
  const {
    data: endpoints,
    isLoading: loadingEndpoints,
    isError: endpointsError,
  } = useQuery({
    queryKey: ['endpoints'],
    queryFn: () => api.endpoints.list(),
    refetchInterval: 5000,
  });
  const {
    data: events,
    isLoading: loadingEvents,
    isError: eventsError,
  } = useQuery({
    queryKey: ['events-recent'],
    queryFn: () => api.events.list({ limit: 5 }),
    refetchInterval: 10000,
  });
  const { data: health } = useQuery({
    queryKey: ['health'],
    queryFn: () => api.health.check(),
    refetchInterval: 15000,
  });
  const total = statuses.reduce(
    (sum, item) => sum + (counts?.[item.key] ?? 0),
    0
  );
  const activeEndpoints =
    endpoints?.filter((endpoint) => endpoint.status === 'active').length ?? 0;
  const degraded =
    endpoints?.filter(
      (endpoint) =>
        endpoint.status === 'disabled' || endpoint.consecutive_failures > 0
    ) ?? [];
  const successRate = total
    ? (((counts?.succeeded ?? 0) / total) * 100).toFixed(1)
    : null;
  const openEvent = (id: string) =>
    api.events
      .get(id)
      .then(setSelectedEvent)
      .catch(() => showError('Unable to load event details.'));

  return (
    <div className="space-y-7">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="mb-2 flex items-center gap-2 text-[10px] uppercase tracking-[0.14em] text-slate-400">
            <span className="h-1.5 w-1.5 rounded-full bg-slate-400" />
            Workspace overview
          </div>
          <h1 className="text-[26px] font-semibold tracking-[-0.055em] text-slate-900 dark:text-white">
            System Overview
          </h1>
          <p className="mt-1.5 text-xs text-slate-500">
            A clear view of your events, endpoints, and deliveries.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            onClick={() => setIsTestEventOpen(true)}
            icon={<ArrowUpRight size={14} />}
          >
            Send Test Event
          </Button>
          <Button
            onClick={() => setIsAddEndpointOpen(true)}
            icon={<Plus size={14} />}
          >
            Add Endpoint
          </Button>
        </div>
      </div>

      <div className="relay-stat-grid grid grid-cols-2 overflow-hidden rounded-lg border border-slate-200 dark:border-slate-800 xl:grid-cols-4">
        {statuses.map(({ key, label, description, icon: Icon, color }) => (
          <div key={key} className="relay-stat-cell px-5 py-5">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span className="flex items-center gap-2">
                <span className={`h-1.5 w-1.5 rounded-full ${color}`} />
                {label}
              </span>
              <Icon size={15} strokeWidth={1.5} className="text-slate-400" />
            </div>
            <div className="my-3 font-mono text-[29px] font-medium leading-none tracking-[-0.06em]">
              {loadingCounts ? (
                <Skeleton className="h-7 w-14" />
              ) : countsError ? (
                '—'
              ) : (
                (counts?.[key] ?? 0).toLocaleString()
              )}
            </div>
            <p className="text-[10px] text-slate-400">{description}</p>
          </div>
        ))}
      </div>
      {countsError && (
        <p role="alert" className="text-xs text-rose-600">
          Delivery statistics are unavailable. Use refresh to try again.
        </p>
      )}

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1.6fr)_minmax(280px,1fr)]">
        <section className="relay-panel">
          <div className="relay-panel-heading">
            <h2>Delivery overview</h2>
            <span className="relay-muted-label">All time</span>
          </div>
          <div className="p-5">
            <div className="flex items-end justify-between gap-4">
              <div>
                <p className="text-[11px] text-slate-500">Total deliveries</p>
                <p className="mt-2 font-mono text-[32px] font-medium tracking-[-0.06em]">
                  {countsError ? '—' : total.toLocaleString()}
                </p>
              </div>
              <div className="pb-1 text-right">
                <p className="font-mono text-lg tracking-tight">
                  {countsError || !successRate ? '—' : `${successRate}%`}
                </p>
                <p className="mt-1 text-[10px] text-slate-400">
                  Successful deliveries
                </p>
              </div>
            </div>
            <div
              className="my-5 flex h-2.5 overflow-hidden rounded-sm bg-slate-100 dark:bg-slate-800"
              role="img"
              aria-label={
                total
                  ? `${total} deliveries, ${successRate}% successful`
                  : 'No delivery data yet'
              }
            >
              {total > 0 &&
                statuses.map((item) => (
                  <span
                    key={item.key}
                    className={item.color}
                    style={{
                      width: `${((counts?.[item.key] ?? 0) / total) * 100}%`,
                    }}
                  />
                ))}
            </div>
            <div className="flex flex-wrap gap-x-5 gap-y-2">
              {statuses.map((item) => (
                <span
                  key={item.key}
                  className="flex items-center gap-1.5 text-[10px] text-slate-500"
                >
                  <span className={`h-1.5 w-1.5 rounded-full ${item.color}`} />
                  {item.label}
                  <span className="font-mono text-slate-700 dark:text-slate-200">
                    {countsError ? '—' : (counts?.[item.key] ?? 0)}
                  </span>
                </span>
              ))}
            </div>
          </div>
          <Link to="/deliveries" className="relay-panel-footer">
            Explore deliveries <ArrowRight size={13} />
          </Link>
        </section>
        <section className="relay-panel">
          <div className="relay-panel-heading">
            <h2>Infrastructure</h2>
            <span className="relay-muted-label">Live status</span>
          </div>
          <div className="divide-y divide-slate-100 px-5 dark:divide-slate-800">
            {[
              {
                label: 'API service',
                ok: health?.status === 'ok',
                value: health
                  ? health.status === 'ok'
                    ? 'Operational'
                    : 'Degraded'
                  : 'Checking',
              },
              {
                label: 'Database',
                ok: health?.db === 'ok',
                value: health
                  ? health.db === 'ok'
                    ? 'Connected'
                    : 'Unavailable'
                  : 'Checking',
              },
              {
                label: 'Redis',
                ok: health?.redis === 'ok',
                value: health
                  ? health.redis === 'ok'
                    ? 'Connected'
                    : 'Degraded'
                  : 'Checking',
              },
            ].map((item) => (
              <div
                key={item.label}
                className="flex items-center justify-between py-3.5 text-[11px]"
              >
                <span className="text-slate-500">{item.label}</span>
                <span className="flex items-center gap-1.5">
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${item.ok ? 'bg-emerald-500' : 'bg-slate-300'}`}
                  />
                  {item.value}
                </span>
              </div>
            ))}
          </div>
          <Link to="/settings" className="relay-panel-footer">
            View configuration <ArrowRight size={13} />
          </Link>
        </section>
      </div>

      {degraded.length > 0 && (
        <Link
          to="/endpoints"
          className="flex items-center gap-3 rounded-lg border border-amber-200 bg-amber-50/50 px-4 py-3 text-xs text-amber-800 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-200"
        >
          <AlertCircle size={15} />
          <span className="flex-1">
            {degraded.length} endpoint{degraded.length === 1 ? '' : 's'} paused
            or experiencing delivery failures.
          </span>
          <span className="hidden sm:inline">Review endpoints</span>
          <ArrowRight size={13} />
        </Link>
      )}

      <section className="relay-panel">
        <div className="relay-panel-heading">
          <div className="flex items-center gap-2">
            <h2>Recent events</h2>
            {events && (
              <span className="rounded border border-slate-200 px-1.5 py-0.5 font-mono text-[9px] text-slate-500 dark:border-slate-700">
                {events.length}
              </span>
            )}
          </div>
          <div className="flex items-center gap-3">
            <button
              type="button"
              aria-label="Refresh dashboard"
              onClick={() => {
                void queryClient.invalidateQueries({
                  queryKey: ['events-recent'],
                });
                void queryClient.invalidateQueries({
                  queryKey: ['delivery-summary'],
                });
              }}
              className="relay-icon-button"
            >
              <RefreshCw
                size={13}
                className={isFetching ? 'animate-spin' : ''}
              />
            </button>
            <Link
              to="/events"
              className="flex items-center gap-1.5 text-[10px] text-slate-500 hover:text-slate-900 dark:hover:text-white"
            >
              View all
              <ArrowUpRight size={12} />
            </Link>
          </div>
        </div>
        {loadingEvents ? (
          <div className="p-5">
            <Skeleton className="h-10 w-full" count={3} />
          </div>
        ) : eventsError ? (
          <p role="alert" className="p-6 text-xs text-rose-600">
            Unable to load events. Please refresh.
          </p>
        ) : events?.length ? (
          <div className="overflow-x-auto">
            <table className="w-full whitespace-nowrap text-left text-[11px]">
              <thead>
                <tr>
                  <th>Event type</th>
                  <th>Event ID</th>
                  <th>Idempotency key</th>
                  <th className="text-right">Created</th>
                  <th className="w-8" aria-label="Event details" />
                </tr>
              </thead>
              <tbody>
                {events.map((event) => (
                  <tr key={event.id}>
                    <td>
                      <button
                        type="button"
                        onClick={() => void openEvent(event.id)}
                        className="flex items-center gap-2 font-medium hover:underline"
                      >
                        <span className="rounded border border-slate-200 bg-slate-50 p-1 dark:border-slate-700 dark:bg-slate-800">
                          <Layers size={11} />
                        </span>
                        {event.type}
                      </button>
                    </td>
                    <td className="font-mono text-slate-400">
                      {event.id.slice(0, 8)}…{event.id.slice(-4)}
                    </td>
                    <td className="max-w-[180px] truncate font-mono text-slate-500">
                      {event.idempotency_key}
                    </td>
                    <td className="text-right text-slate-500">
                      {new Date(event.created_at).toLocaleString(undefined, {
                        month: 'short',
                        day: 'numeric',
                        hour: '2-digit',
                        minute: '2-digit',
                      })}
                    </td>
                    <td>
                      <button
                        className="relay-icon-button"
                        aria-label={`View ${event.type} event`}
                        onClick={() => void openEvent(event.id)}
                      >
                        <ChevronRight size={13} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="flex flex-col items-center py-10 text-center">
            <span className="mb-3 rounded-lg border border-slate-200 p-2.5 dark:border-slate-800">
              <Layers size={20} strokeWidth={1.3} className="text-slate-400" />
            </span>
            <p className="text-xs font-medium">Your event stream starts here</p>
            <p className="mb-4 mt-1.5 text-[11px] text-slate-500">
              Send an event to see it move through your delivery pipeline.
            </p>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setIsTestEventOpen(true)}
              icon={<Plus size={12} />}
            >
              Send First Test Event
            </Button>
          </div>
        )}
      </section>

      <div className="grid gap-5 lg:grid-cols-2">
        <section className="relay-panel">
          <div className="relay-panel-heading">
            <h2>Endpoints</h2>
            <span className="relay-muted-label">
              {endpointsError ? 'Unavailable' : `${activeEndpoints} active`}
            </span>
          </div>
          {loadingEndpoints ? (
            <div className="p-5">
              <Skeleton className="h-12 w-full" />
            </div>
          ) : endpointsError ? (
            <p className="p-5 text-xs text-rose-600">
              Unable to load endpoints.
            </p>
          ) : endpoints?.length ? (
            <div className="divide-y divide-slate-100 px-5 dark:divide-slate-800">
              {endpoints.slice(0, 3).map((endpoint) => (
                <Link
                  key={endpoint.id}
                  to="/endpoints"
                  className="flex items-center gap-3 py-3.5"
                >
                  <Globe size={14} className="shrink-0 text-slate-400" />
                  <span className="min-w-0 flex-1 truncate font-mono text-[10px] text-slate-600 dark:text-slate-300">
                    {endpoint.url}
                  </span>
                  <Badge status={endpoint.status} />
                </Link>
              ))}
            </div>
          ) : (
            <div className="flex items-center gap-3 p-5">
              <Globe size={18} className="text-slate-400" />
              <p className="flex-1 text-[11px] text-slate-500">
                Connect your first destination.
              </p>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setIsAddEndpointOpen(true)}
              >
                Add endpoint
              </Button>
            </div>
          )}
          <Link to="/endpoints" className="relay-panel-footer">
            Manage endpoints
            <ArrowRight size={13} />
          </Link>
        </section>
        <section className="relay-panel">
          <div className="relay-panel-heading">
            <h2>Developer quickstart</h2>
            <Terminal size={14} className="text-slate-400" />
          </div>
          <div className="px-5 py-4">
            <p className="text-[11px] leading-relaxed text-slate-500">
              Connect an endpoint, create an API key, and send your first event.
              We handle signing, retries, and delivery.
            </p>
            <div className="mt-4 flex flex-wrap gap-2">
              <Link
                to="/api-keys"
                className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 px-2.5 py-1.5 text-[10px] hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
              >
                Create an API key
                <ArrowUpRight size={11} />
              </Link>
              <a
                href="/docs"
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-[10px] text-slate-500 hover:text-slate-900 dark:hover:text-white"
              >
                Read the API reference
                <ArrowUpRight size={11} />
              </a>
            </div>
          </div>
          <div className="relay-panel-footer text-slate-400">
            <span className="flex items-center gap-1.5">
              <Webhook size={12} />
              Built on reliable primitives
            </span>
            <span>HMAC · Retries · Replay</span>
          </div>
        </section>
      </div>
      <footer className="flex flex-wrap justify-between gap-2 border-t border-slate-100 pt-4 text-[10px] text-slate-400 dark:border-slate-800">
        <span>Webhook Relay / Delivery infrastructure</span>
        <span>Statistics refresh every 5 seconds</span>
      </footer>
      <AddEndpointModal
        isOpen={isAddEndpointOpen}
        onClose={() => setIsAddEndpointOpen(false)}
        onCreated={setCreatedEndpoint}
      />
      {createdEndpoint && (
        <SecretRevealModal
          isOpen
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
        deliveries={relatedDeliveries}
      />
    </div>
  );
};
