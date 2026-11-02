import React, { useState } from 'react';
import { Modal } from './Modal';
import { Button } from './Button';
import { Check, Copy, Eye, EyeOff, KeyRound, ShieldAlert } from 'lucide-react';

export interface SecretRevealModalProps {
  isOpen: boolean;
  onClose: () => void;
  title?: string;
  description?: string;
  secret: string;
  type?: 'endpoint_secret' | 'api_key';
}

export const SecretRevealModal: React.FC<SecretRevealModalProps> = ({
  isOpen,
  onClose,
  title,
  description,
  secret,
  type = 'endpoint_secret',
}) => {
  const [copied, setCopied] = useState(false);
  const [revealed, setRevealed] = useState(true);

  const defaultTitle =
    type === 'api_key' ? 'API Ingestion Key Created' : 'Webhook Signing Secret Generated';

  const defaultDescription =
    type === 'api_key'
      ? 'Use this API key in the X-API-Key header to ingest events.'
      : 'Use this secret to verify HMAC-SHA256 signatures on incoming webhooks.';

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(secret);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      // Fallback
    }
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={title || defaultTitle}
      description={description || defaultDescription}
      maxWidth="lg"
    >
      <div className="space-y-4">
        {/* Warning Banner */}
        <div className="flex items-start gap-3 p-3.5 rounded-xl border border-amber-300 bg-amber-50 text-amber-950 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-200 text-xs sm:text-sm">
          <ShieldAlert className="w-5 h-5 text-amber-600 dark:text-amber-400 shrink-0 mt-0.5" />
          <div>
            <p className="font-semibold">Save this secret immediately!</p>
            <p className="mt-0.5 text-amber-900/90 dark:text-amber-300/90 leading-relaxed">
              For security reasons, this value is never stored in plaintext and will{' '}
              <strong className="font-bold underline">never be shown again</strong>. If you lose it,
              you will need to generate a new {type === 'api_key' ? 'API key' : 'endpoint'}.
            </p>
          </div>
        </div>

        {/* Secret Display Box */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400 font-medium">
            <span className="flex items-center gap-1.5">
              <KeyRound className="w-3.5 h-3.5 text-indigo-500" />
              {type === 'api_key' ? 'Machine API Key' : 'HMAC Signing Secret'}
            </span>
            <button
              type="button"
              onClick={() => setRevealed(!revealed)}
              className="text-xs text-indigo-600 hover:text-indigo-700 dark:text-indigo-400 flex items-center gap-1"
            >
              {revealed ? (
                <>
                  <EyeOff className="w-3.5 h-3.5" /> Hide
                </>
              ) : (
                <>
                  <Eye className="w-3.5 h-3.5" /> Show
                </>
              )}
            </button>
          </div>

          <div className="flex items-center gap-2 p-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-slate-100 dark:bg-slate-950">
            <code
              data-testid="secret-code"
              className="flex-1 font-mono text-xs sm:text-sm break-all select-all px-2 py-1 text-slate-900 dark:text-indigo-300 font-semibold"
            >
              {revealed ? secret : '•'.repeat(Math.min(secret.length, 36))}
            </code>
            <Button
              type="button"
              variant={copied ? 'secondary' : 'primary'}
              size="sm"
              onClick={handleCopy}
              className="shrink-0"
              icon={copied ? <Check className="w-4 h-4 text-emerald-500" /> : <Copy className="w-4 h-4" />}
            >
              {copied ? 'Copied!' : 'Copy'}
            </Button>
          </div>
        </div>

        {/* Confirmation Footer */}
        <div className="pt-2 flex justify-end">
          <Button variant="secondary" onClick={onClose}>
            I've copied this secret safely
          </Button>
        </div>
      </div>
    </Modal>
  );
};
