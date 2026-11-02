import React, { useState } from 'react';
import { Button } from '../components/common/Button';
import { Input } from '../components/common/Input';
import { CodeBlock } from '../components/common/CodeBlock';
import { api, ApiClientError } from '../api/client';
import {
  Send,
  RefreshCw,
  Eye,
  EyeOff,
  Sparkles,
  AlertCircle,
  CheckCircle2,
  Clock,
  Zap,
  Info,
} from 'lucide-react';

const DEFAULT_SAMPLE_PAYLOAD = JSON.stringify(
  {
    event: 'payment.succeeded',
    payment_id: 'pay_' + Math.random().toString(36).substring(2, 9),
    customer: {
      id: 'cust_9921',
      name: 'Alex Johnson',
      email: 'alex@example.com',
    },
    amount_cents: 8900,
    currency: 'USD',
    method: 'credit_card',
    created_at: new Date().toISOString(),
  },
  null,
  2
);

const MAX_PAYLOAD_BYTES = 256 * 1024; // 262,144 bytes

export const TestEventPage: React.FC = () => {
  // In-memory ONLY
  const [apiKey, setApiKey] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [eventType, setEventType] = useState('payment.succeeded');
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
      // Ignore invalid JSON
    }
  };

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    setResult(null);

    const cleanKey = apiKey.trim();
    if (!cleanKey) {
      setResult({
        status: 400,
        statusText: 'Validation Error',
        message: 'Please paste your Ingestion API Key (whr_live_...).',
        body: { error: 'Missing X-API-Key' },
        isError: true,
      });
      return;
    }

    const cleanType = eventType.trim();
    if (!cleanType || /\s/.test(cleanType)) {
      setResult({
        status: 400,
        statusText: 'Validation Error',
        message: 'Event type must be printable ASCII without spaces (max 255 characters).',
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
        message: `Payload exceeds 256 KB limit (${payloadBytes.toLocaleString()} bytes vs limit ${MAX_PAYLOAD_BYTES.toLocaleString()} bytes).`,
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
        statusText: isDup ? '200 OK — Duplicate Replay' : '202 Accepted',
        message: isDup
          ? 'Duplicate event recognized via Idempotency-Key. Returned original event record without re-dispatching.'
          : 'Event successfully accepted! Persisted in PostgreSQL and queued for asynchronous fan-out delivery.',
        body: response,
        isError: false,
      });
    } catch (err) {
      if (err instanceof ApiClientError) {
        let explanation = err.message;
        if (err.statusCode === 409) {
          explanation =
            '409 Conflict: This Idempotency-Key was previously used with a different event type or payload.';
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
          statusText: 'Client Error',
          message: (err as Error).message || 'Failed to dispatch event.',
          body: { error: String(err) },
          isError: true,
        });
      }
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="max-w-4xl mx-auto space-y-6 animate-in fade-in duration-150">
      <div>
        <h2 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100 flex items-center gap-2.5">
          <Zap className="w-6 h-6 text-indigo-600 dark:text-indigo-400" />
          <span>Interactive Event Ingestion Tester</span>
        </h2>
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">
          Directly inject webhook events into the ingestion pipeline using an API key and Idempotency-Key
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Form Form Column */}
        <div className="lg:col-span-2 space-y-5">
          <form
            onSubmit={handleSend}
            className="p-6 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm space-y-4"
          >
            {/* API Key */}
            <div>
              <label className="block text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-slate-300 mb-1.5">
                Ingestion API Key (<code className="font-mono text-indigo-600 dark:text-indigo-400">X-API-Key</code>) <span className="text-rose-500">*</span>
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
                <button
                  type="button"
                  onClick={() => setShowKey(!showKey)}
                  className="absolute inset-y-0 right-0 flex items-center pr-3 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
                  aria-label={showKey ? 'Hide key' : 'Show key'}
                >
                  {showKey ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
              <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                In-memory only. Not saved or persisted to storage.
              </p>
            </div>

            {/* Event Type & Idempotency Key */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <Input
                label="Event Topic"
                required
                placeholder="order.completed"
                value={eventType}
                onChange={(e) => setEventType(e.target.value)}
                helperText="No spaces, max 255 chars."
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
                    <RefreshCw className="w-3 h-3" /> Regenerate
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
                  JSON Body Payload
                </span>
                <div className="flex items-center gap-3">
                  <button
                    type="button"
                    onClick={handleFormatJson}
                    className="text-indigo-600 dark:text-indigo-400 hover:underline flex items-center gap-1 font-medium"
                  >
                    <Sparkles className="w-3.5 h-3.5" /> Format
                  </button>
                  <span
                    className={`font-mono text-[11px] font-medium ${
                      isOverSize
                        ? 'text-rose-600 font-bold'
                        : payloadBytes > MAX_PAYLOAD_BYTES * 0.8
                        ? 'text-amber-500'
                        : 'text-slate-500'
                    }`}
                  >
                    {payloadBytes.toLocaleString()} / 262,144 bytes
                  </span>
                </div>
              </div>

              {/* Progress bar towards 256KB */}
              <div className="w-full h-1.5 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
                <div
                  className={`h-full transition-all duration-300 ${
                    isOverSize ? 'bg-rose-500' : 'bg-indigo-500'
                  }`}
                  style={{
                    width: `${Math.min(100, (payloadBytes / MAX_PAYLOAD_BYTES) * 100)}%`,
                  }}
                />
              </div>

              <textarea
                rows={9}
                value={payloadText}
                onChange={(e) => setPayloadText(e.target.value)}
                className="w-full font-mono text-xs rounded-xl border border-slate-300 dark:border-slate-700 bg-slate-900 text-slate-100 p-3.5 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 focus:border-indigo-500 leading-relaxed"
              />
            </div>

            <Button
              type="submit"
              variant="primary"
              size="lg"
              className="w-full"
              isLoading={isLoading}
              icon={<Send className="w-4 h-4" />}
            >
              Dispatch Event to Ingestion API
            </Button>
          </form>

          {/* Response Inspector */}
          {result && (
            <div
              className={`p-5 rounded-2xl border text-xs sm:text-sm animate-in fade-in duration-200 ${
                result.isError
                  ? 'border-rose-200 bg-rose-50/70 dark:border-rose-900/60 dark:bg-rose-950/40 text-rose-950 dark:text-rose-100'
                  : result.status === 200
                  ? 'border-amber-200 bg-amber-50/70 dark:border-amber-900/60 dark:bg-amber-950/40 text-amber-950 dark:text-amber-100'
                  : 'border-emerald-200 bg-emerald-50/70 dark:border-emerald-900/60 dark:bg-emerald-950/40 text-emerald-950 dark:text-emerald-100'
              }`}
            >
              <div className="flex items-center justify-between mb-2">
                <div className="flex items-center gap-2">
                  {result.isError ? (
                    <AlertCircle className="w-5 h-5 text-rose-600 dark:text-rose-400" />
                  ) : (
                    <CheckCircle2 className="w-5 h-5 text-emerald-600 dark:text-emerald-400" />
                  )}
                  <span className="font-bold text-sm">{result.statusText}</span>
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
                maxHeight="max-h-60"
              />
            </div>
          )}
        </div>

        {/* Info Column */}
        <div className="space-y-4">
          <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 text-xs space-y-3">
            <div className="flex items-center gap-2 font-semibold text-slate-900 dark:text-slate-100 text-sm">
              <Info className="w-4 h-4 text-indigo-500" />
              <span>Status Code Reference</span>
            </div>

            <div className="space-y-2.5">
              <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                <div className="font-bold text-emerald-600 dark:text-emerald-400">202 Accepted</div>
                <div className="text-slate-500 dark:text-slate-400 mt-0.5">
                  Event validated and scheduled for asynchronous delivery fan-out.
                </div>
              </div>

              <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                <div className="font-bold text-amber-600 dark:text-amber-400">200 Duplicate Replay</div>
                <div className="text-slate-500 dark:text-slate-400 mt-0.5">
                  Idempotent submission detected with same key and identical payload.
                </div>
              </div>

              <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                <div className="font-bold text-rose-600 dark:text-rose-400">409 Conflict</div>
                <div className="text-slate-500 dark:text-slate-400 mt-0.5">
                  Idempotency-Key was previously submitted with a different body or event type.
                </div>
              </div>

              <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                <div className="font-bold text-rose-600 dark:text-rose-400">413 Payload Too Large</div>
                <div className="text-slate-500 dark:text-slate-400 mt-0.5">
                  Body exceeds the hard 256 KB memory budget limit.
                </div>
              </div>

              <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                <div className="font-bold text-rose-600 dark:text-rose-400">429 Rate Limited</div>
                <div className="text-slate-500 dark:text-slate-400 mt-0.5">
                  Per-key fixed window request budget exhausted. Check Retry-After.
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
