import React, { useState } from 'react';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { Input } from '../common/Input';
import { api, ApiClientError } from '../../api/client';
import { EndpointCreateResponse } from '../../api/types';
import { Globe, Plus, X, AlertCircle } from 'lucide-react';

export interface AddEndpointModalProps {
  isOpen: boolean;
  onClose: () => void;
  onCreated: (endpoint: EndpointCreateResponse) => void;
}

export const AddEndpointModal: React.FC<AddEndpointModalProps> = ({
  isOpen,
  onClose,
  onCreated,
}) => {
  const [url, setUrl] = useState('');
  const [eventTypes, setEventTypes] = useState<string[]>([]);
  const [tagInput, setTagInput] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const resetForm = () => {
    setUrl('');
    setEventTypes([]);
    setTagInput('');
    setError(null);
  };

  const handleClose = () => {
    resetForm();
    onClose();
  };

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
    setError(null);

    const trimmedUrl = url.trim();
    if (!trimmedUrl) {
      setError('Endpoint URL is required.');
      return;
    }

    setIsLoading(true);
    try {
      const res = await api.endpoints.create({
        url: trimmedUrl,
        event_types: eventTypes,
      });
      handleClose();
      onCreated(res);
    } catch (err) {
      if (err instanceof ApiClientError) {
        setError(err.message);
      } else {
        setError('Failed to create endpoint. Please check your URL and try again.');
      }
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={handleClose}
      title="Add Webhook Destination"
      description="Register an HTTPS URL to receive webhook event notifications."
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
          placeholder="https://api.yourdomain.com/webhooks"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          leftIcon={<Globe className="w-4 h-4" />}
          helperText="Must be an HTTPS endpoint that resolves to a public IP address (SSRF protected)."
        />

        <div className="space-y-1.5">
          <label className="block text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-slate-300">
            Subscribed Event Topics
          </label>
          <div className="flex gap-2">
            <Input
              type="text"
              placeholder="e.g. order.created, payment.succeeded"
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
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Leave empty to subscribe to <strong>all</strong> incoming event types.
          </p>

          {/* Chips */}
          {eventTypes.length > 0 && (
            <div className="flex flex-wrap gap-1.5 pt-2">
              {eventTypes.map((tag) => (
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
              ))}
            </div>
          )}
        </div>

        <div className="pt-3 flex justify-end gap-3 border-t border-slate-100 dark:border-slate-800">
          <Button type="button" variant="secondary" onClick={handleClose} disabled={isLoading}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" isLoading={isLoading}>
            Create Endpoint
          </Button>
        </div>
      </form>
    </Modal>
  );
};

