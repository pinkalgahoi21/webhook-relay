import React, { useState } from 'react';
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

  const nodeSnippet = `// Node.js (Express / Fastify) Webhook Verification
import crypto from 'crypto';

export function verifyWebhookSignature({
  rawBody,       // Raw buffer or utf-8 string of request body (do NOT JSON.parse first)
  signatureHeader, // req.headers['x-webhook-signature']
  secret,        // whsec_...
  toleranceSec = 300 // 5 minutes
}) {
  if (!signatureHeader) {
    throw new Error('Missing X-Webhook-Signature header');
  }

  // Parse t=<timestamp>,v1=<signature>
  const parts = Object.fromEntries(
    signatureHeader.split(',').map((p) => p.split('='))
  );

  const timestamp = parseInt(parts.t, 10);
  const signature = parts.v1;

  if (!timestamp || !signature) {
    throw new Error('Invalid signature format');
  }

  // Check 5-minute timestamp tolerance against replay attacks
  const now = Math.floor(Date.now() / 1000);
  if (Math.abs(now - timestamp) > toleranceSec) {
    throw new Error('Webhook timestamp outside tolerance window');
  }

  // Compute expected HMAC-SHA256 signature
  const payload = \`\${timestamp}.\${rawBody}\`;
  const expectedSignature = crypto
    .createHmac('sha256', secret)
    .update(payload, 'utf8')
    .digest('hex');

  // Constant-time comparison to prevent timing attacks
  const sigBuffer = Buffer.from(signature, 'hex');
  const expectedBuffer = Buffer.from(expectedSignature, 'hex');

  if (sigBuffer.length !== expectedBuffer.length ||
      !crypto.timingSafeEqual(sigBuffer, expectedBuffer)) {
    throw new Error('HMAC signature mismatch');
  }

  return true;
}`;

  const pythonSnippet = `# Python (FastAPI / Flask) Webhook Verification
import hmac
import hashlib
import time

def verify_webhook_signature(
    raw_body: bytes,        # Raw request body bytes (do NOT parse JSON first)
    signature_header: str,  # request.headers.get("x-webhook-signature")
    secret: str,            # whsec_...
    tolerance_seconds: int = 300  # 5 minutes
) -> bool:
    if not signature_header:
        raise ValueError("Missing X-Webhook-Signature header")

    # Parse t=<timestamp>,v1=<signature>
    parts = dict(item.split("=", 1) for item in signature_header.split(","))
    timestamp = int(parts.get("t", 0))
    signature = parts.get("v1", "")

    if not timestamp or not signature:
        raise ValueError("Malformed X-Webhook-Signature header")

    # Check 5-minute timestamp tolerance against replay attacks
    now = int(time.time())
    if abs(now - timestamp) > tolerance_seconds:
        raise ValueError("Webhook timestamp outside tolerance window")

    # Compute expected HMAC-SHA256 signature
    signed_payload = f"{timestamp}.".encode("utf-8") + raw_body
    expected_signature = hmac.new(
        secret.encode("utf-8"),
        signed_payload,
        hashlib.sha256
    ).hexdigest()

    # Constant-time comparison to defeat timing attacks
    if not hmac.compare_digest(signature, expected_signature):
        raise ValueError("HMAC signature verification failed")

    return True`;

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
            Every webhook dispatched includes the header:
          </p>
          <code className="block p-2 rounded-lg bg-indigo-100/80 dark:bg-slate-900 text-xs font-mono text-indigo-800 dark:text-indigo-300 font-semibold select-all">
            X-Webhook-Signature: t=&lt;unix_timestamp&gt;,v1=&lt;hmac_sha256_hex&gt;
          </code>
          <div className="mt-2.5 flex items-center gap-1.5 text-xs text-indigo-800/80 dark:text-indigo-300/80">
            <Clock className="w-3.5 h-3.5" />
            <span>
              Signature payload is computed as: <code className="font-mono font-bold">HMAC-SHA256(secret, "&lt;t&gt;.&lt;raw_body&gt;")</code>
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
