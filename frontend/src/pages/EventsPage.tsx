import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../api/client';
import { Button } from '../components/common/Button';
import { TableSkeleton } from '../components/common/Skeleton';
import { EmptyState } from '../components/common/EmptyState';
import { Pagination } from '../components/common/Pagination';
import { EventDetailDrawer } from '../components/events/EventDetailDrawer';
import { SendTestEventModal } from '../components/events/SendTestEventModal';
import { AttemptsTimelineDrawer } from '../components/deliveries/AttemptsTimelineDrawer';
import { DeliveryItem } from '../api/types';
import {
  Layers,
  Zap,
  Search,
  Calendar,
  Eye,
  RefreshCw,
} from 'lucide-react';

const PAGE_SIZE = 15;

export const EventsPage: React.FC = () => {
  const [offset, setOffset] = useState(0);
  const [typeFilter, setTypeFilter] = useState('');
  const [appliedType, setAppliedType] = useState('');

  const [selectedEventId, setSelectedEventId] = useState<string | null>(null);
  const [isTestEventOpen, setIsTestEventOpen] = useState(false);
  const [selectedDelivery, setSelectedDelivery] = useState<DeliveryItem | null>(null);

  // Query events list
  const {
    data: events,
    isLoading: loadingEvents,
    error: eventsError,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: ['events', appliedType, offset],
    queryFn: () =>
      api.events.list({
        type: appliedType || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
  });

  // Query single event details when drawer is opened
  const { data: eventDetail } = useQuery({
    queryKey: ['event-detail', selectedEventId],
    queryFn: () => (selectedEventId ? api.events.get(selectedEventId) : Promise.resolve(null)),
    enabled: !!selectedEventId,
  });

  // Query deliveries to show related deliveries inside drawer
  const { data: allDeliveries } = useQuery({
    queryKey: ['event-deliveries', selectedEventId],
    queryFn: () => api.deliveries.list({ limit: 100, event_id: selectedEventId! }),
    enabled: !!selectedEventId,
  });

  const handleFilterSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setOffset(0);
    setAppliedType(typeFilter.trim());
  };

  const handleClearFilter = () => {
    setTypeFilter('');
    setAppliedType('');
    setOffset(0);
  };

  return (
    <div className="space-y-6 animate-in fade-in duration-150">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100">
            Ingested Events
          </h2>
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">
            Audit log of accepted events and their fan-out delivery statuses
          </p>
        </div>
        <div className="flex items-center gap-3">
          <Button
            variant="outline"
            size="sm"
            onClick={() => refetch()}
            disabled={isFetching}
            icon={<RefreshCw className={`w-3.5 h-3.5 ${isFetching ? 'animate-spin' : ''}`} />}
          >
            Refresh
          </Button>
          <Button
            variant="primary"
            onClick={() => setIsTestEventOpen(true)}
            icon={<Zap className="w-4 h-4" />}
          >
            Send Test Event
          </Button>
        </div>
      </div>

      {/* Filter Bar */}
      <div className="p-4 rounded-lg bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm flex flex-col sm:flex-row items-center justify-between gap-3">
        <form onSubmit={handleFilterSubmit} className="flex-1 flex items-center gap-2 w-full">
          <div className="relative flex-1">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              placeholder="Filter by event type (e.g. order.created, payment.succeeded)..."
              value={typeFilter}
              onChange={(e) => setTypeFilter(e.target.value)}
              className="w-full text-xs sm:text-sm pl-9 pr-3.5 py-2 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 focus:border-indigo-500"
            />
          </div>
          <Button type="submit" variant="secondary" size="md">
            Filter
          </Button>
          {appliedType && (
            <Button type="button" variant="ghost" size="sm" onClick={handleClearFilter}>
              Clear
            </Button>
          )}
        </form>
      </div>

      {/* Main Events Table Card */}
      <div className="rounded-lg bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm overflow-hidden">
        {loadingEvents ? (
          <div className="p-6">
            <TableSkeleton rows={5} cols={4} />
          </div>
        ) : eventsError ? (
          <div className="p-8 text-center text-xs text-rose-600">
            Failed to load events: {(eventsError as Error).message}
          </div>
        ) : !events || events.length === 0 ? (
          <div className="p-8">
            <EmptyState
              icon={<Layers className="w-8 h-8 text-indigo-500" />}
              title={appliedType ? `No events found matching "${appliedType}"` : 'No Events Ingested Yet'}
              description={
                appliedType
                  ? 'Try clearing the filter or sending an event with this topic.'
                  : 'Start sending webhooks using an API key or launch the interactive tester.'
              }
              actionLabel={appliedType ? 'Clear Filter' : 'Send Test Event'}
              onAction={appliedType ? handleClearFilter : () => setIsTestEventOpen(true)}
              actionIcon={appliedType ? <RefreshCw className="w-4 h-4" /> : <Zap className="w-4 h-4" />}
            />
          </div>
        ) : (
          <div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs sm:text-sm">
                <thead className="bg-slate-50/75 dark:bg-slate-800/40 border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 text-xs font-semibold uppercase tracking-wider">
                  <tr>
                    <th className="py-3.5 px-4">Event Topic</th>
                    <th className="py-3.5 px-4">Idempotency Key</th>
                    <th className="py-3.5 px-4">Event ID</th>
                    <th className="py-3.5 px-4 text-right">Created Timestamp</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
                  {events.map((evt) => (
                    <tr
                      key={evt.id}
                      onClick={() => setSelectedEventId(evt.id)}
                      className="hover:bg-indigo-50/40 dark:hover:bg-slate-800/50 cursor-pointer transition-colors group"
                    >
                      <td className="py-4 px-4 font-semibold text-indigo-600 dark:text-indigo-400">
                        <div className="flex items-center gap-2">
                          <Layers className="w-4 h-4 text-indigo-500 shrink-0" />
                          <span>{evt.type}</span>
                        </div>
                      </td>

                      <td className="py-4 px-4 font-mono text-slate-600 dark:text-slate-300">
                        <span className="truncate block max-w-xs">{evt.idempotency_key}</span>
                      </td>

                      <td className="py-4 px-4 font-mono text-slate-400 text-xs">
                        <span className="truncate block max-w-xs">{evt.id}</span>
                      </td>

                      <td className="py-4 px-4 text-right text-slate-500 dark:text-slate-400">
                        <div className="flex items-center justify-end gap-1.5 text-xs">
                          <Calendar className="w-3.5 h-3.5 text-slate-400" />
                          <span>{new Date(evt.created_at).toLocaleString()}</span>
                          <Eye className="w-3.5 h-3.5 opacity-0 group-hover:opacity-100 text-indigo-500 ml-1 transition-opacity" />
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* Pagination Controls */}
            <Pagination
              offset={offset}
              limit={PAGE_SIZE}
              currentCount={events.length}
              onPrev={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
              onNext={() => setOffset(offset + PAGE_SIZE)}
            />
          </div>
        )}
      </div>

      {/* Event Details Drawer */}
      <EventDetailDrawer
        isOpen={!!selectedEventId}
        onClose={() => setSelectedEventId(null)}
        event={eventDetail || null}
        deliveries={allDeliveries || []}
        onSelectDelivery={(del) => setSelectedDelivery(del)}
      />

      {/* Attempts Timeline Drawer if clicked from related deliveries */}
      <AttemptsTimelineDrawer
        isOpen={!!selectedDelivery}
        onClose={() => setSelectedDelivery(null)}
        delivery={selectedDelivery}
      />

      {/* Send Test Event Modal */}
      <SendTestEventModal
        isOpen={isTestEventOpen}
        onClose={() => setIsTestEventOpen(false)}
        onSuccess={() => refetch()}
      />
    </div>
  );
};
