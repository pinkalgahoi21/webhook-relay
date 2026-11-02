import React from 'react';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { Badge } from '../common/Badge';
import { CodeBlock } from '../common/CodeBlock';
import { EventDetailItem, DeliveryItem } from '../../api/types';
import { Calendar, Hash, Layers, Copy, Check } from 'lucide-react';

export interface EventDetailDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  event: EventDetailItem | null;
  deliveries?: DeliveryItem[];
  onSelectDelivery?: (delivery: DeliveryItem) => void;
}

export const EventDetailDrawer: React.FC<EventDetailDrawerProps> = ({
  isOpen,
  onClose,
  event,
  deliveries = [],
  onSelectDelivery,
}) => {
  const [copiedKey, setCopiedKey] = React.useState(false);

  if (!event) return null;

  const payloadString = JSON.stringify(event.payload, null, 2);

  const handleCopyKey = async () => {
    try {
      await navigator.clipboard.writeText(event.idempotency_key);
      setCopiedKey(true);
      setTimeout(() => setCopiedKey(false), 2000);
    } catch {
      // Fallback
    }
  };

  const relatedDeliveries = deliveries.filter((d) => d.event_id === event.id);

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={`Event: ${event.type}`}
      description={`ID: ${event.id}`}
      maxWidth="xl"
    >
      <div className="space-y-5 text-sm">
        {/* Metadata grid */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/50">
          <div className="flex items-center gap-2">
            <Calendar className="w-4 h-4 text-slate-400 shrink-0" />
            <div>
              <div className="text-xs text-slate-500 dark:text-slate-400">Created At</div>
              <div className="font-medium text-xs sm:text-sm text-slate-900 dark:text-slate-100">
                {new Date(event.created_at).toLocaleString()}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Layers className="w-4 h-4 text-slate-400 shrink-0" />
            <div>
              <div className="text-xs text-slate-500 dark:text-slate-400">Delivery Count</div>
              <div className="font-medium text-xs sm:text-sm text-slate-900 dark:text-slate-100">
                {event.delivery_count ?? relatedDeliveries.length} fan-out destinations
              </div>
            </div>
          </div>

          <div className="sm:col-span-2 flex items-center justify-between pt-2 border-t border-slate-200 dark:border-slate-800">
            <div className="flex items-center gap-2 overflow-hidden">
              <Hash className="w-4 h-4 text-slate-400 shrink-0" />
              <div className="truncate">
                <span className="text-xs text-slate-500 dark:text-slate-400 mr-2">Idempotency Key:</span>
                <code className="text-xs font-mono text-indigo-600 dark:text-indigo-400 font-semibold">
                  {event.idempotency_key}
                </code>
              </div>
            </div>
            <button
              type="button"
              onClick={handleCopyKey}
              className="p-1 rounded text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
              aria-label="Copy idempotency key"
            >
              {copiedKey ? <Check className="w-3.5 h-3.5 text-emerald-500" /> : <Copy className="w-3.5 h-3.5" />}
            </button>
          </div>
        </div>

        {/* JSON Payload */}
        <div className="space-y-1.5">
          <div className="text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-slate-300">
            Event Payload
          </div>
          <CodeBlock code={payloadString} language="json" maxHeight="max-h-64" />
        </div>

        {/* Related Deliveries */}
        <div className="space-y-2">
          <div className="text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-slate-300">
            Related Deliveries ({relatedDeliveries.length})
          </div>
          {relatedDeliveries.length === 0 ? (
            <div className="p-4 text-center rounded-xl border border-dashed border-slate-200 dark:border-slate-800 text-xs text-slate-500">
              No delivery records found matching this event in current cache.
            </div>
          ) : (
            <div className="divide-y divide-slate-100 dark:divide-slate-800/80 rounded-xl border border-slate-200 dark:border-slate-800 max-h-48 overflow-y-auto">
              {relatedDeliveries.map((del) => (
                <div
                  key={del.id}
                  onClick={() => onSelectDelivery?.(del)}
                  className="p-3 flex items-center justify-between text-xs hover:bg-slate-50 dark:hover:bg-slate-800/50 cursor-pointer transition-colors"
                >
                  <div className="truncate pr-3">
                    <div className="font-mono text-slate-700 dark:text-slate-300 truncate">
                      Endpoint: {del.endpoint_id}
                    </div>
                    <div className="text-slate-400 text-[11px] mt-0.5">
                      Attempts: {del.attempt_count} • Updated: {new Date(del.updated_at).toLocaleTimeString()}
                    </div>
                  </div>
                  <Badge status={del.status} size="sm" />
                </div>
              ))}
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
