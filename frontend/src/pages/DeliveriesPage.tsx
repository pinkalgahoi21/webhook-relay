import React, { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { api, ApiClientError } from '../api/client';
import { Button } from '../components/common/Button';
import { Badge } from '../components/common/Badge';
import { TableSkeleton } from '../components/common/Skeleton';
import { EmptyState } from '../components/common/EmptyState';
import { Pagination } from '../components/common/Pagination';
import { AttemptsTimelineDrawer } from '../components/deliveries/AttemptsTimelineDrawer';
import { useToast } from '../components/common/Toast';
import { DeliveryItem, DeliveryStatus } from '../api/types';
import {
  Send,
  RotateCcw,
  RefreshCw,
} from 'lucide-react';

const PAGE_SIZE = 15;

const STATUS_FILTERS: Array<{ id: DeliveryStatus | 'all'; label: string }> = [
  { id: 'all', label: 'All Statuses' },
  { id: 'succeeded', label: 'Succeeded' },
  { id: 'pending', label: 'Pending' },
  { id: 'in_flight', label: 'In Flight' },
  { id: 'dead', label: 'Dead (DLQ)' },
];

export const DeliveriesPage: React.FC = () => {
  const queryClient = useQueryClient();
  const toast = useToast();

  const [offset, setOffset] = useState(0);
  const [selectedStatus, setSelectedStatus] = useState<DeliveryStatus | 'all'>('all');
  const [selectedDelivery, setSelectedDelivery] = useState<DeliveryItem | null>(null);

  // Auto-refreshes every 5000ms while visible
  const {
    data: deliveries,
    isLoading,
    error,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: ['deliveries', selectedStatus, offset],
    queryFn: () =>
      api.deliveries.list({
        status: selectedStatus === 'all' ? undefined : selectedStatus,
        limit: PAGE_SIZE,
        offset,
      }),
    refetchInterval: 5000,
  });

  // Replay dead delivery mutation
  const replayMutation = useMutation({
    mutationFn: (id: string) => api.deliveries.replay(id),
    onSuccess: () => {
      toast.success('Delivery rescheduled for replay (status: pending).');
      queryClient.invalidateQueries({ queryKey: ['deliveries'] });
      queryClient.invalidateQueries({ queryKey: ['overview-metrics'] });
    },
    onError: (err: ApiClientError) => {
      toast.error(err.message || 'Failed to replay delivery.');
    },
  });

  return (
    <div className="space-y-6 animate-in fade-in duration-150">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100 flex items-center gap-2.5">
            <span>Webhook Deliveries</span>
            <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-indigo-50 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />
              Live 5s Refresh
            </span>
          </h2>
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">
            Asynchronous execution queue, retries, and dead-letter replay
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => refetch()}
            disabled={isFetching}
            icon={<RefreshCw className={`w-3.5 h-3.5 ${isFetching ? 'animate-spin' : ''}`} />}
          >
            Refresh Now
          </Button>
        </div>
      </div>

      {/* Status Filter Tabs */}
      <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
        {STATUS_FILTERS.map((f) => {
          const isActive = selectedStatus === f.id;
          return (
            <button
              key={f.id}
              type="button"
              onClick={() => {
                setSelectedStatus(f.id);
                setOffset(0);
              }}
              className={`px-3.5 py-1.5 rounded-full text-xs font-semibold whitespace-nowrap transition-all ${
                isActive
                  ? 'bg-indigo-600 text-white shadow-sm'
                  : 'bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-400 hover:bg-slate-50 dark:hover:bg-slate-800'
              }`}
            >
              {f.label}
            </button>
          );
        })}
      </div>

      {/* Deliveries Table Card */}
      <div className="rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm overflow-hidden">
        {isLoading ? (
          <div className="p-6">
            <TableSkeleton rows={5} cols={5} />
          </div>
        ) : error ? (
          <div className="p-8 text-center text-xs text-rose-600">
            Failed to load deliveries: {(error as Error).message}
          </div>
        ) : !deliveries || deliveries.length === 0 ? (
          <div className="p-8">
            <EmptyState
              icon={<Send className="w-8 h-8 text-indigo-500" />}
              title={`No ${selectedStatus === 'all' ? '' : selectedStatus} deliveries found`}
              description="Deliveries are created automatically whenever an event matches registered endpoints."
            />
          </div>
        ) : (
          <div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs sm:text-sm">
                <thead className="bg-slate-50/75 dark:bg-slate-800/40 border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 text-xs font-semibold uppercase tracking-wider">
                  <tr>
                    <th className="py-3.5 px-4">Status</th>
                    <th className="py-3.5 px-4">Delivery ID</th>
                    <th className="py-3.5 px-4">Attempts</th>
                    <th className="py-3.5 px-4">Last Error / Info</th>
                    <th className="py-3.5 px-4 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
                  {deliveries.map((del) => {
                    const isDead = del.status === 'dead';
                    return (
                      <tr
                        key={del.id}
                        onClick={() => setSelectedDelivery(del)}
                        className="hover:bg-indigo-50/40 dark:hover:bg-slate-800/40 cursor-pointer transition-colors"
                      >
                        <td className="py-4 px-4 whitespace-nowrap">
                          <Badge status={del.status} size="md" />
                        </td>

                        <td className="py-4 px-4 font-mono font-medium text-slate-900 dark:text-slate-100">
                          <div className="truncate max-w-xs">{del.id}</div>
                          <div className="text-[11px] text-slate-400 font-sans mt-0.5">
                            Created {new Date(del.created_at).toLocaleTimeString()}
                          </div>
                        </td>

                        <td className="py-4 px-4 whitespace-nowrap">
                          <span className="font-semibold text-slate-700 dark:text-slate-300">
                            {del.attempt_count}
                          </span>
                          <span className="text-slate-400 text-xs ml-1">attempts</span>
                        </td>

                        <td className="py-4 px-4 text-xs font-mono max-w-xs truncate text-slate-500 dark:text-slate-400">
                          {del.last_error ? (
                            <span className="text-rose-600 dark:text-rose-400 truncate block">
                              {del.last_error}
                            </span>
                          ) : del.status === 'succeeded' ? (
                            <span className="text-emerald-600 dark:text-emerald-400">
                              Delivered successfully
                            </span>
                          ) : del.status === 'in_flight' ? (
                            <span className="text-sky-600 dark:text-sky-400">
                              Worker executing HTTP send
                            </span>
                          ) : (
                            <span>Scheduled for worker claim</span>
                          )}
                        </td>

                        <td className="py-4 px-4 text-right" onClick={(e) => e.stopPropagation()}>
                          <div className="flex items-center justify-end gap-2">
                            {/* Replay button ONLY appears for dead deliveries */}
                            {isDead && (
                              <Button
                                variant="primary"
                                size="sm"
                                onClick={() => replayMutation.mutate(del.id)}
                                isLoading={replayMutation.isPending}
                                icon={<RotateCcw className="w-3.5 h-3.5" />}
                              >
                                Replay
                              </Button>
                            )}
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => setSelectedDelivery(del)}
                            >
                              Timeline
                            </Button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* Pagination */}
            <Pagination
              offset={offset}
              limit={PAGE_SIZE}
              currentCount={deliveries.length}
              onPrev={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
              onNext={() => setOffset(offset + PAGE_SIZE)}
            />
          </div>
        )}
      </div>

      {/* Attempts Timeline Drawer */}
      <AttemptsTimelineDrawer
        isOpen={!!selectedDelivery}
        onClose={() => setSelectedDelivery(null)}
        delivery={selectedDelivery}
      />
    </div>
  );
};
