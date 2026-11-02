import React, { useState, useEffect } from 'react';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { Input } from '../common/Input';
import { api, ApiClientError } from '../../api/client';
import { EndpointItem, EndpointStatus } from '../../api/types';
import { Globe, Plus, X, AlertCircle } from 'lucide-react';

export interface EditEndpointModalProps {
  isOpen: boolean;
  onClose: () => void;
  endpoint: EndpointItem | null;
  onUpdated: (endpoint: EndpointItem) => void;
}

export const EditEndpointModal: React.FC<EditEndpointModalProps> = ({
  isOpen,
  onClose,
  endpoint,
  onUpdated,
}) => {
  const [url, setUrl] = useState('');
  const [eventTypes, setEventTypes] = useState<string[]>([]);
  const [status, setStatus] = useState<EndpointStatus>('active');
  const [tagInput, setTagInput] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (endpoint) {
      setUrl(endpoint.url);
      setEventTypes(endpoint.event_types || []);
      setStatus(endpoint.status);
      setError(null);
    }
  }, [endpoint]);

  const handleAddTag = () => {
    const trimmed = tagInput.trim().toLowerCase();
    if (trimmed && !eventTypes.includes(trimmed)) {
      setEventTypes([...eventTypes, trimmed]);
      setTagInput('');
    }
  };

  const handleRemoveTag = (tag: string) => {
    setEventTypes(eventTypes.filter((t) => t !== tag));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!endpoint) return;
    setError(null);

    const trimmedUrl = url.trim();
    if (!trimmedUrl) {
      setError('URL cannot be empty.');
      return;
    }

    setIsLoading(true);
    try {
      const updated = await api.endpoints.update(endpoint.id, {
        url: trimmedUrl,
        event_types: eventTypes,
        status,
      });
      onUpdated(updated);
      onClose();
    } catch (err) {
      if (err instanceof ApiClientError) {
        setError(err.message);
      } else {
        setError('Failed to update endpoint.');
      }
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title="Edit Webhook Endpoint"
      description="Update destination URL, subscriptions, or delivery status."
      maxWidth="lg"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && (
          <div className="flex items-start gap-2.5 p-3 rounded-xl bg-rose-50 text-rose-800 dark:bg-rose-950/60 dark:text-rose-200 text-xs sm:text-sm border border-rose-200 dark:border-rose-900">
            <AlertCircle className="w-4 h-4 text-rose-600 dark:text-rose-400 shrink-0 mt-0.5" />
            <div className="flex-1 break-words font-medium">{error}</div>
          </div>
        )}

        <Input
          label="Destination URL"
          required
          type="text"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          leftIcon={<Globe className="w-4 h-4" />}
        />

        <div className="space-y-1.5">
          <label className="block text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-slate-300">
            Delivery Status
          </label>
          <div className="grid grid-cols-2 gap-3">
            <button
              type="button"
              onClick={() => setStatus('active')}
              className={`p-3 text-left rounded-xl border text-xs font-medium transition-all ${
                status === 'active'
                  ? 'border-emerald-500 bg-emerald-50/50 text-emerald-950 dark:bg-emerald-950/30 dark:text-emerald-200 ring-2 ring-emerald-500/20'
                  : 'border-slate-200 dark:border-slate-800 hover:bg-slate-50 dark:hover:bg-slate-800/40 text-slate-600 dark:text-slate-400'
              }`}
            >
              <div className="font-semibold text-sm text-emerald-600 dark:text-emerald-400 mb-0.5">Active</div>
              Delivers events normally
            </button>
            <button
              type="button"
              onClick={() => setStatus('disabled')}
              className={`p-3 text-left rounded-xl border text-xs font-medium transition-all ${
                status === 'disabled'
                  ? 'border-amber-500 bg-amber-50/50 text-amber-950 dark:bg-amber-950/30 dark:text-amber-200 ring-2 ring-amber-500/20'
                  : 'border-slate-200 dark:border-slate-800 hover:bg-slate-50 dark:hover:bg-slate-800/40 text-slate-600 dark:text-slate-400'
              }`}
            >
              <div className="font-semibold text-sm text-amber-600 dark:text-amber-400 mb-0.5">Disabled</div>
              Pauses deliveries to this URL
            </button>
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="block text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-slate-300">
            Subscribed Event Topics
          </label>
          <div className="flex gap-2">
            <Input
              type="text"
              placeholder="e.g. payment.succeeded"
              value={tagInput}
              onChange={(e) => setTagInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  handleAddTag();
                }
              }}
            />
            <Button
              type="button"
              variant="secondary"
              onClick={handleAddTag}
              disabled={!tagInput.trim()}
              icon={<Plus className="w-4 h-4" />}
            >
              Add
            </Button>
          </div>

          {/* Chips */}
          <div className="flex flex-wrap gap-1.5 pt-2">
            {eventTypes.length === 0 ? (
              <span className="text-xs text-slate-400 dark:text-slate-500 italic">
                Subscribed to all events (empty list)
              </span>
            ) : (
              eventTypes.map((tag) => (
                <span
                  key={tag}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-indigo-50 text-indigo-700 border border-indigo-200 dark:bg-indigo-950/50 dark:text-indigo-300 dark:border-indigo-800"
                >
                  {tag}
                  <button
                    type="button"
                    onClick={() => handleRemoveTag(tag)}
                    className="hover:text-indigo-900 dark:hover:text-indigo-100"
                    aria-label={`Remove ${tag}`}
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                </span>
              ))
            )}
          </div>
        </div>

        <div className="pt-3 flex justify-end gap-3 border-t border-slate-100 dark:border-slate-800">
          <Button type="button" variant="secondary" onClick={onClose} disabled={isLoading}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" isLoading={isLoading}>
            Save Changes
          </Button>
        </div>
      </form>
    </Modal>
  );
};

