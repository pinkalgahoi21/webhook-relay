import React from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { Badge } from '../common/Badge';
import { Skeleton } from '../common/Skeleton';
import { useToast } from '../common/Toast';
import { api, ApiClientError } from '../../api/client';
import { DeliveryItem } from '../../api/types';
import {
  RotateCcw,
  AlertCircle,
  CheckCircle2,
  XCircle,
  Timer,
  Calendar,
} from 'lucide-react';

export interface AttemptsTimelineDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  delivery: DeliveryItem | null;
  onReplaySuccess?: () => void;
}

export const AttemptsTimelineDrawer: React.FC<AttemptsTimelineDrawerProps> = ({
  isOpen,
  onClose,
  delivery,
  onReplaySuccess,
}) => {
  const queryClient = useQueryClient();
  const toast = useToast();

  const { data: attempts, isLoading, error } = useQuery({
    queryKey: ['delivery-attempts', delivery?.id],
    queryFn: () => (delivery ? api.deliveries.getAttempts(delivery.id) : Promise.resolve([])),
    enabled: isOpen && !!delivery,
  });

  const replayMutation = useMutation({
    mutationFn: (deliveryId: string) => api.deliveries.replay(deliveryId),
    onSuccess: () => {
      toast.success('Delivery successfully rescheduled for replay (status: pending).');
      queryClient.invalidateQueries({ queryKey: ['deliveries'] });
      queryClient.invalidateQueries({ queryKey: ['delivery-attempts', delivery?.id] });
      queryClient.invalidateQueries({ queryKey: ['overview-metrics'] });
      onReplaySuccess?.();
      onClose();
    },
    onError: (err: ApiClientError) => {
      toast.error(err.message || 'Failed to replay delivery.');
    },
  });

  if (!delivery) return null;

  const isDead = delivery.status === 'dead';

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title="Delivery Attempt History"
      description={`Delivery ID: ${delivery.id}`}
      maxWidth="xl"
    >
      <div className="space-y-5 text-sm">
        {/* Delivery Header Card */}
        <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/50 flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2 mb-1">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Status:
              </span>
              <Badge status={delivery.status} size="md" />
            </div>
            <div className="text-xs text-slate-500 dark:text-slate-400 font-mono">
              Endpoint: <span className="text-slate-700 dark:text-slate-300">{delivery.endpoint_id}</span>
            </div>
          </div>

          {/* Replay Button - ONLY shown for dead deliveries */}
          {isDead && (
            <Button
              variant="primary"
              size="sm"
              icon={<RotateCcw className="w-3.5 h-3.5" />}
              isLoading={replayMutation.isPending}
              onClick={() => replayMutation.mutate(delivery.id)}
            >
              Replay Dead Delivery
            </Button>
          )}
        </div>

        {/* Last Error Notice if any */}
        {delivery.last_error && (
          <div className="p-3 rounded-xl border border-rose-200 bg-rose-50 dark:border-rose-900/50 dark:bg-rose-950/40 text-rose-900 dark:text-rose-200 text-xs">
            <div className="flex items-center gap-1.5 font-semibold mb-0.5">
              <AlertCircle className="w-4 h-4 text-rose-600 dark:text-rose-400 shrink-0" />
              Last Error Encountered:
            </div>
            <div className="font-mono break-words pl-5">{delivery.last_error}</div>
          </div>
        )}

        {/* Timeline List */}
        <div className="space-y-2">
          <div className="text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-slate-300 flex items-center justify-between">
            <span>Execution Timeline</span>
            <span className="text-slate-400 font-normal">
              {attempts?.length ?? 0} attempt{attempts?.length === 1 ? '' : 's'} recorded
            </span>
          </div>

          {isLoading ? (
            <div className="space-y-3 py-2">
              <Skeleton className="h-16 w-full rounded-xl" count={3} />
            </div>
          ) : error ? (
            <div className="p-4 rounded-xl border border-rose-200 bg-rose-50 text-rose-800 text-xs text-center">
              Failed to load attempt logs: {(error as Error).message}
            </div>
          ) : !attempts || attempts.length === 0 ? (
            <div className="p-6 text-center rounded-xl border border-dashed border-slate-200 dark:border-slate-800 text-xs text-slate-500">
              No delivery execution attempts recorded yet.
            </div>
          ) : (
            <div className="relative pl-6 space-y-4 before:absolute before:left-2.5 before:top-3 before:bottom-3 before:w-0.5 before:bg-slate-200 dark:before:bg-slate-800">
              {attempts.map((attempt) => {
                const is2xx =
                  attempt.response_status &&
                  attempt.response_status >= 200 &&
                  attempt.response_status < 300;

                return (
                  <div key={attempt.id} className="relative group">
                    {/* Timeline Dot */}
                    <div
                      className={`absolute -left-6 top-3 w-5 h-5 rounded-full border-2 bg-white dark:bg-slate-900 flex items-center justify-center ${
                        is2xx
                          ? 'border-emerald-500 text-emerald-500'
                          : 'border-rose-500 text-rose-500'
                      }`}
                    >
                      {is2xx ? (
                        <CheckCircle2 className="w-3 h-3" />
                      ) : (
                        <XCircle className="w-3 h-3" />
                      )}
                    </div>

                    {/* Attempt Card */}
                    <div className="p-3.5 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shadow-sm hover:border-slate-300 dark:hover:border-slate-700 transition-colors">
                      <div className="flex items-center justify-between text-xs mb-1.5">
                        <div className="font-semibold text-slate-900 dark:text-slate-100 flex items-center gap-2">
                          <span>Attempt #{attempt.attempt_no}</span>
                          {attempt.response_status ? (
                            <span
                              className={`px-2 py-0.5 rounded-md font-mono text-[11px] font-bold ${
                                is2xx
                                  ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300'
                                  : 'bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300'
                              }`}
                            >
                              HTTP {attempt.response_status}
                            </span>
                          ) : (
                            <span className="px-2 py-0.5 rounded-md font-mono text-[11px] font-bold bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300">
                              Socket Timeout / Network Error
                            </span>
                          )}
                        </div>

                        <div className="flex items-center gap-1.5 text-slate-500 dark:text-slate-400 font-mono text-xs">
                          <Timer className="w-3.5 h-3.5" />
                          <span>{attempt.duration_ms}ms</span>
                        </div>
                      </div>

                      <div className="text-[11px] text-slate-400 flex items-center gap-1.5 mb-2">
                        <Calendar className="w-3 h-3" />
                        <span>{new Date(attempt.started_at).toLocaleString()}</span>
                      </div>

                      {attempt.error && (
                        <div className="p-2 rounded-lg bg-rose-50/70 dark:bg-rose-950/30 text-rose-700 dark:text-rose-300 font-mono text-xs break-all border border-rose-100 dark:border-rose-900/40">
                          {attempt.error}
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="pt-2 flex justify-end">
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </Modal>
  );
};
