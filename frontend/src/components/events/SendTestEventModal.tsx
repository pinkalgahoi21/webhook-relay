import React, { useState } from 'react';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { Input } from '../common/Input';
import { CodeBlock } from '../common/CodeBlock';
import { api, ApiClientError } from '../../api/client';
import {
  Send,
  RefreshCw,
  Eye,
  EyeOff,
  CheckCircle2,
  AlertCircle,
  Clock,
  Sparkles,
} from 'lucide-react';

export interface SendTestEventModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess?: () => void;
  initialApiKey?: string;
}

const DEFAULT_SAMPLE_PAYLOAD = JSON.stringify(
  {
    event: 'order.completed',
    order_id: 'ord_' + Math.random().toString(36).substring(2, 9),
    customer: {
      id: 'cust_8829',
      name: 'Jane Doe',
      email: 'jane@example.com',
    },
    amount_cents: 4999,
    currency: 'USD',
    timestamp: new Date().toISOString(),
  },
  null,
  2
);

const MAX_PAYLOAD_BYTES = 256 * 1024; // 262,144 bytes

export const SendTestEventModal: React.FC<SendTestEventModalProps> = ({
  isOpen,
  onClose,
  onSuccess,
  initialApiKey = '',
}) => {
  // Kept in component state ONLY, never written to sessionStorage or localStorage
  const [apiKey, setApiKey] = useState(initialApiKey);
  const [showKey, setShowKey] = useState(false);
  const [eventType, setEventType] = useState('order.created');
  const [idempotencyKey, setIdempotencyKey] = useState(() => 'evt_test_' + crypto.randomUUID());
  const [payloadText, setPayloadText] = useState(DEFAULT_SAMPLE_PAYLOAD);

  const [isLoading, setIsLoading] = useState(false);
  const [result, setResult] = useState<{
    status: number;
    statusText: string;
    message: string;
    body: unknown;
    retryAfter?: number;
    isError?: boolean;
  } | null>(null);

  const regenerateKey = () => {
    setIdempotencyKey('evt_test_' + crypto.randomUUID());
  };

  // Calculate byte size using UTF-8 encoding
  const payloadBytes = React.useMemo(() => {
    try {
      return new TextEncoder().encode(payloadText).length;
    } catch {
      return payloadText.length;
    }
  }, [payloadText]);

  const isOverSize = payloadBytes > MAX_PAYLOAD_BYTES;

  const handleFormatJson = () => {
    try {
      const parsed = JSON.parse(payloadText);
      setPayloadText(JSON.stringify(parsed, null, 2));
    } catch {
      // Invalid JSON
    }
  };

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    setResult(null);

    const cleanKey = apiKey.trim();
    if (!cleanKey) {
      setResult({
        status: 400,
        statusText: 'Client Validation Error',
        message: 'Please provide an Ingestion API Key (whr_live_...).',
        body: { error: 'API key required' },
        isError: true,
      });
      return;
    }

    const cleanType = eventType.trim();
    if (!cleanType || /\s/.test(cleanType)) {
      setResult({
        status: 400,
        statusText: 'Validation Error',
        message: 'Event type must be printable ASCII without spaces (max 255 chars).',
        body: { error: 'Invalid event type format' },
        isError: true,
      });
      return;
    }

    let parsedPayload: Record<string, unknown>;
    try {
      parsedPayload = JSON.parse(payloadText);
    } catch (err) {
      setResult({
        status: 400,
        statusText: 'JSON Syntax Error',
        message: 'Payload is not valid JSON: ' + (err as Error).message,
        body: { error: 'JSON Parse Error' },
        isError: true,
      });
      return;
    }

    if (isOverSize) {
      setResult({
        status: 413,
        statusText: '413 Payload Too Large',
        message: `Payload exceeds the 256 KB limit (${payloadBytes.toLocaleString()} bytes vs limit ${MAX_PAYLOAD_BYTES.toLocaleString()} bytes).`,
        body: { error: 'Payload too large' },
        isError: true,
      });
      return;
    }

    setIsLoading(true);
    try {
      const response = await api.events.ingest(cleanKey, idempotencyKey.trim(), {
        type: cleanType,
        payload: parsedPayload,
      });

      const isDup = response.isDuplicate;
      setResult({
        status: isDup ? 200 : 202,
        statusText: isDup ? '200 OK (Duplicate Replay)' : '202 Accepted',
        message: isDup
          ? 'Duplicate event recognized via Idempotency-Key. Returned original event record without re-dispatching.'
          : 'Event successfully accepted! Persisted in PostgreSQL and queued for asynchronous fan-out delivery.',
        body: response,
        isError: false,
      });

      onSuccess?.();
    } catch (err) {
      if (err instanceof ApiClientError) {
        let explanation = err.message;
        if (err.statusCode === 409) {
          explanation =
            '409 Conflict: This Idempotency-Key was already used previously with a different event type or payload.';
        } else if (err.statusCode === 413) {
          explanation = '413 Payload Too Large: The serialized payload exceeded 256 KB.';
        } else if (err.statusCode === 429) {
          explanation = `429 Rate Limited: Per-key request limit exceeded! Try again after ${
            err.retryAfter ?? 60
          } seconds.`;
        } else if (err.statusCode === 401) {
          explanation = '401 Unauthorized: Invalid or revoked API key.';
        }

        setResult({
          status: err.statusCode,
          statusText: `HTTP ${err.statusCode}`,
          message: explanation,
          body: { detail: err.message, retryAfter: err.retryAfter },
          retryAfter: err.retryAfter,
          isError: true,
        });
      } else {
        setResult({
          status: 500,
          statusText: 'Network / Client Error',
          message: (err as Error).message || 'Failed to send event.',
          body: { error: String(err) },
          isError: true,
        });
      }
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title="Send Test Webhook Event"
      description="Inject an event into the delivery pipeline using an API key and Idempotency-Key."
      maxWidth="2xl"
    >
      <form onSubmit={handleSend} className="space-y-4">
        {/* API Key Input */}
        <div>
          <label className="block text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-slate-300 mb-1.5">
            Ingestion API Key (X-API-Key) <span className="text-rose-500">*</span>
          </label>
          <div className="relative">
            <input
              type={showKey ? 'text' : 'password'}
              required
              placeholder="whr_live_..."
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              className="w-full text-xs sm:text-sm font-mono rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 placeholder-slate-400 pl-3.5 pr-20 py-2 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 focus:border-indigo-500"
            />
            <div className="absolute inset-y-0 right-0 flex items-center pr-2 gap-1">
              <button
                type="button"
                onClick={() => setShowKey(!showKey)}
                className="p-1 rounded text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
                aria-label={showKey ? 'Hide key' : 'Show key'}
              >
                {showKey ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
          </div>
          <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
            Stored in browser memory only. Never logged or saved to local storage.
          </p>
        </div>

        {/* Row: Event Type & Idempotency Key */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <Input
            label="Event Type"
            required
            placeholder="order.created"
            value={eventType}
            onChange={(e) => setEventType(e.target.value)}
            helperText="Printable ASCII, no spaces (max 255 chars)."
          />

          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-slate-300">
                Idempotency-Key <span className="text-rose-500">*</span>
              </label>
              <button
                type="button"
                onClick={regenerateKey}
                className="text-[11px] text-indigo-600 dark:text-indigo-400 hover:underline flex items-center gap-1 font-medium"
              >
                <RefreshCw className="w-3 h-3" /> New Key
              </button>
            </div>
            <input
              type="text"
              required
              value={idempotencyKey}
              onChange={(e) => setIdempotencyKey(e.target.value)}
              className="w-full text-xs font-mono rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 px-3 py-2 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 focus:border-indigo-500"
            />
          </div>
        </div>

        {/* JSON Payload Editor */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold uppercase tracking-wider text-slate-700 dark:text-slate-300">
              JSON Payload
            </span>
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={handleFormatJson}
                className="text-indigo-600 dark:text-indigo-400 hover:underline flex items-center gap-1 font-medium"
              >
                <Sparkles className="w-3.5 h-3.5" /> Format JSON
              </button>
              <span
                className={`font-mono text-[11px] ${
                  isOverSize
                    ? 'text-rose-600 font-bold'
                    : payloadBytes > MAX_PAYLOAD_BYTES * 0.8
                    ? 'text-amber-500'
                    : 'text-slate-500'
                }`}
              >
                {payloadBytes.toLocaleString()} / 262,144 B
              </span>
            </div>
          </div>

          <textarea
            rows={7}
            value={payloadText}
            onChange={(e) => setPayloadText(e.target.value)}
            className="w-full font-mono text-xs rounded-xl border border-slate-300 dark:border-slate-700 bg-slate-900 text-slate-100 p-3 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 focus:border-indigo-500"
          />

          {isOverSize && (
            <div className="flex items-center gap-1.5 text-xs text-rose-500 font-medium">
              <AlertCircle className="w-4 h-4" />
              Payload exceeds 256 KB limit (HTTP 413 will be returned).
            </div>
          )}
        </div>

        {/* Result Card */}
        {result && (
          <div
            className={`p-4 rounded-xl border text-xs sm:text-sm animate-in fade-in duration-150 ${
              result.isError
                ? 'border-rose-200 bg-rose-50 dark:border-rose-900/60 dark:bg-rose-950/40 text-rose-950 dark:text-rose-100'
                : result.status === 200
                ? 'border-amber-200 bg-amber-50 dark:border-amber-900/60 dark:bg-amber-950/40 text-amber-950 dark:text-amber-100'
                : 'border-emerald-200 bg-emerald-50 dark:border-emerald-900/60 dark:bg-emerald-950/40 text-emerald-950 dark:text-emerald-100'
            }`}
          >
            <div className="flex items-center justify-between mb-2">
              <div className="flex items-center gap-2">
                {result.isError ? (
                  <AlertCircle className="w-5 h-5 text-rose-600 dark:text-rose-400" />
                ) : (
                  <CheckCircle2 className="w-5 h-5 text-emerald-600 dark:text-emerald-400" />
                )}
                <span className="font-semibold text-sm">{result.statusText}</span>
              </div>
              {result.retryAfter && (
                <span className="flex items-center gap-1 text-xs font-mono font-medium text-amber-600 dark:text-amber-400">
                  <Clock className="w-3.5 h-3.5" /> Retry-After: {result.retryAfter}s
                </span>
              )}
            </div>
            <p className="mb-3 leading-relaxed opacity-90">{result.message}</p>
            <CodeBlock
              code={JSON.stringify(result.body, null, 2)}
              language="json"
              maxHeight="max-h-48"
            />
          </div>
        )}

        <div className="pt-2 flex justify-end gap-3 border-t border-slate-100 dark:border-slate-800">
          <Button type="button" variant="secondary" onClick={onClose} disabled={isLoading}>
            Close
          </Button>
          <Button type="submit" variant="primary" isLoading={isLoading} icon={<Send className="w-4 h-4" />}>
            Send Event
          </Button>
        </div>
      </form>
    </Modal>
  );
};
