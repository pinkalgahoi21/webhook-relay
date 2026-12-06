import React, { useState } from 'react';
import nodeSnippet from './verifyWebhook.mjs?raw';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { CodeBlock } from '../common/CodeBlock';
import { ShieldCheck, Clock } from 'lucide-react';

export interface SignatureDocsModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export const SignatureDocsModal: React.FC<SignatureDocsModalProps> = ({
  isOpen,
  onClose,
}) => {
  const [tab, setTab] = useState<'node' | 'python'>('node');

  const pythonSnippet = `# Copy the standalone verifier from webhook-relay/app/services/signature_v2.py.
from signature_v2 import verify_v2

raw = await request.body()  # enforce a request-size limit before buffering
msg = verify_v2(endpoint_secret, raw, request.scope["headers"])
if msg is None:
    raise HTTPException(401)
# Use msg.event_type for routing. In one database transaction, insert
# msg.delivery_id into a unique inbox and apply the effect on first insert.
# See webhook-relay/examples/verified_receiver.py for a runnable example.`;

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title="Verifying Webhook Signatures"
      description="Protect your receiver by cryptographically verifying HMAC-SHA256 signatures."
      maxWidth="2xl"
    >
      <div className="space-y-4 text-sm">
        {/* Header Format Box */}
        <div className="p-3.5 rounded-xl border border-indigo-200 bg-indigo-50/70 text-indigo-950 dark:border-indigo-900/60 dark:bg-indigo-950/40 dark:text-indigo-200">
          <div className="flex items-center gap-2 font-semibold text-xs uppercase tracking-wider mb-1">
            <ShieldCheck className="w-4 h-4 text-indigo-600 dark:text-indigo-400" />
            Signature Header Specification
          </div>
          <p className="text-xs text-indigo-900/90 dark:text-indigo-300/90 mb-2">
            Require one copy each of X-Webhook-Id, X-Webhook-Event-Id, X-Webhook-Event and the signature header.
          </p>
          <code className="block p-2 rounded-lg bg-indigo-100/80 dark:bg-slate-900 text-xs font-mono text-indigo-800 dark:text-indigo-300 font-semibold select-all">
            X-Webhook-Signature: t=&lt;unix_timestamp&gt;,v2=&lt;hmac_sha256_hex&gt;
          </code>
          <div className="mt-2.5 flex items-center gap-1.5 text-xs text-indigo-800/80 dark:text-indigo-300/80">
            <Clock className="w-3.5 h-3.5" />
            <span>
              Verify the v2 prefix, timestamp, delivery ID, event ID, event type and exact body bytes. Accept timestamps within five minutes and deduplicate verified deliveries before applying business effects.
            </span>
          </div>
        </div>

        {/* Tab selection */}
        <div>
          <div className="flex items-center justify-between mb-2">
            <div className="flex rounded-lg bg-slate-100 dark:bg-slate-800 p-0.5 text-xs font-medium">
              <button
                type="button"
                onClick={() => setTab('node')}
                className={`px-3 py-1.5 rounded-md transition-all ${
                  tab === 'node'
                    ? 'bg-white dark:bg-slate-900 text-indigo-600 dark:text-indigo-400 shadow-sm font-semibold'
                    : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200'
                }`}
              >
                Node.js (crypto)
              </button>
              <button
                type="button"
                onClick={() => setTab('python')}
                className={`px-3 py-1.5 rounded-md transition-all ${
                  tab === 'python'
                    ? 'bg-white dark:bg-slate-900 text-indigo-600 dark:text-indigo-400 shadow-sm font-semibold'
                    : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200'
                }`}
              >
                Python (hmac)
              </button>
            </div>
          </div>

          {tab === 'node' ? (
            <CodeBlock code={nodeSnippet} language="javascript" maxHeight="max-h-80" />
          ) : (
            <CodeBlock code={pythonSnippet} language="python" maxHeight="max-h-80" />
          )}
        </div>

        <div className="pt-2 flex justify-end">
          <Button variant="secondary" onClick={onClose}>
            Close Guide
          </Button>
        </div>
      </div>
    </Modal>
  );
};
