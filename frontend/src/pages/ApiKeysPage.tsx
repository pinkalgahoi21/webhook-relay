import React, { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { api, ApiClientError } from '../api/client';
import { Button } from '../components/common/Button';
import { Modal } from '../components/common/Modal';
import { Input } from '../components/common/Input';
import { TableSkeleton } from '../components/common/Skeleton';
import { EmptyState } from '../components/common/EmptyState';
import { ConfirmModal } from '../components/common/ConfirmModal';
import { SecretRevealModal } from '../components/common/SecretRevealModal';
import { useToast } from '../components/common/Toast';
import { ApiKeyItem, ApiKeyCreateResponse } from '../api/types';
import { Key, Plus, Trash2, Calendar, AlertCircle } from 'lucide-react';

export const ApiKeysPage: React.FC = () => {
  const queryClient = useQueryClient();
  const toast = useToast();

  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [keyName, setKeyName] = useState('');
  const [createError, setCreateError] = useState<string | null>(null);
  const [createdKey, setCreatedKey] = useState<ApiKeyCreateResponse | null>(null);
  const [revokingKey, setRevokingKey] = useState<ApiKeyItem | null>(null);

  const { data: keys, isLoading, error } = useQuery({
    queryKey: ['api-keys'],
    queryFn: () => api.apiKeys.list(),
  });

  // Create key mutation
  const createMutation = useMutation({
    mutationFn: (name: string) => api.apiKeys.create({ name }),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['api-keys'] });
      setIsCreateOpen(false);
      setKeyName('');
      setCreateError(null);
      setCreatedKey(res);
    },
    onError: (err: ApiClientError) => {
      setCreateError(err.message || 'Failed to create API key.');
    },
  });

  // Revoke mutation
  const revokeMutation = useMutation({
    mutationFn: (id: string) => api.apiKeys.revoke(id),
    onSuccess: () => {
      toast.success('API key revoked.');
      queryClient.invalidateQueries({ queryKey: ['api-keys'] });
      setRevokingKey(null);
    },
    onError: (err: ApiClientError) => {
      toast.error(err.message || 'Failed to revoke API key.');
    },
  });

  const handleCreateSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setCreateError(null);
    const clean = keyName.trim();
    if (!clean) {
      setCreateError('API key label/name is required (1-100 characters).');
      return;
    }
    createMutation.mutate(clean);
  };

  return (
    <div className="space-y-6 animate-in fade-in duration-150">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100">
            Ingestion API Keys
          </h2>
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">
            Machine-to-machine keys used in the <code className="font-mono text-xs text-indigo-600 dark:text-indigo-400">X-API-Key</code> header
          </p>
        </div>
        <div>
          <Button
            variant="primary"
            onClick={() => {
              setKeyName('');
              setCreateError(null);
              setIsCreateOpen(true);
            }}
            icon={<Plus className="w-4 h-4" />}
          >
            Create API Key
          </Button>
        </div>
      </div>

      {/* Main Table Card */}
      <div className="rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm overflow-hidden">
        {isLoading ? (
          <div className="p-6">
            <TableSkeleton rows={3} cols={4} />
          </div>
        ) : error ? (
          <div className="p-8 text-center text-xs text-rose-600">
            Failed to load API keys: {(error as Error).message}
          </div>
        ) : !keys || keys.length === 0 ? (
          <div className="p-8">
            <EmptyState
              icon={<Key className="w-8 h-8 text-indigo-500" />}
              title="No API Keys Generated"
              description="Create an API key to authenticate and push events to the ingestion pipeline."
              actionLabel="Create First API Key"
              onAction={() => setIsCreateOpen(true)}
              actionIcon={<Plus className="w-4 h-4" />}
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs sm:text-sm">
              <thead className="bg-slate-50/75 dark:bg-slate-800/40 border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 text-xs font-semibold uppercase tracking-wider">
                <tr>
                  <th className="py-3.5 px-4">Name / Label</th>
                  <th className="py-3.5 px-4">Key Prefix</th>
                  <th className="py-3.5 px-4">Created Date</th>
                  <th className="py-3.5 px-4 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
                {keys.map((k) => (
                  <tr key={k.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/30 transition-colors">
                    <td className="py-4 px-4 font-semibold text-slate-900 dark:text-slate-100">
                      <div className="flex items-center gap-2">
                        <Key className="w-4 h-4 text-indigo-500 shrink-0" />
                        <span>{k.name}</span>
                      </div>
                    </td>

                    <td className="py-4 px-4 font-mono text-slate-600 dark:text-slate-300">
                      <span className="px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-800 text-xs">
                        {k.prefix}...
                      </span>
                    </td>

                    <td className="py-4 px-4 text-slate-500 dark:text-slate-400">
                      <div className="flex items-center gap-1.5 text-xs">
                        <Calendar className="w-3.5 h-3.5" />
                        <span>{new Date(k.created_at).toLocaleString()}</span>
                      </div>
                    </td>

                    <td className="py-4 px-4 text-right">
                      <Button
                        variant="ghost"
                        size="sm"
                        className="text-rose-600 hover:text-rose-700 hover:bg-rose-50 dark:hover:bg-rose-950/40"
                        onClick={() => setRevokingKey(k)}
                        icon={<Trash2 className="w-3.5 h-3.5" />}
                      >
                        Revoke
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Create Key Modal */}
      <Modal
        isOpen={isCreateOpen}
        onClose={() => setIsCreateOpen(false)}
        title="Create Machine API Key"
        description="Generates an ingestion key for event submission (X-API-Key)."
        maxWidth="md"
      >
        <form onSubmit={handleCreateSubmit} className="space-y-4">
          {createError && (
            <div className="p-3 rounded-xl bg-rose-50 text-rose-800 dark:bg-rose-950/60 dark:text-rose-200 text-xs border border-rose-200 flex items-start gap-2">
              <AlertCircle className="w-4 h-4 text-rose-500 shrink-0 mt-0.5" />
              <span>{createError}</span>
            </div>
          )}

          <Input
            label="Key Name / Purpose"
            required
            placeholder="e.g. Production Ingestion Service, Billing Webhook Ingest"
            value={keyName}
            onChange={(e) => setKeyName(e.target.value)}
            helperText="1 to 100 characters to identify this machine key."
          />

          <div className="pt-2 flex justify-end gap-3 border-t border-slate-100 dark:border-slate-800">
            <Button
              type="button"
              variant="secondary"
              onClick={() => setIsCreateOpen(false)}
              disabled={createMutation.isPending}
            >
              Cancel
            </Button>
            <Button type="submit" variant="primary" isLoading={createMutation.isPending}>
              Generate Key
            </Button>
          </div>
        </form>
      </Modal>

      {/* One-time Key Reveal Modal */}
      {createdKey && (
        <SecretRevealModal
          isOpen={!!createdKey}
          onClose={() => setCreatedKey(null)}
          secret={createdKey.key}
          type="api_key"
        />
      )}

      {/* Revoke Confirmation Modal */}
      <ConfirmModal
        isOpen={!!revokingKey}
        onClose={() => setRevokingKey(null)}
        onConfirm={() => revokingKey && revokeMutation.mutate(revokingKey.id)}
        isLoading={revokeMutation.isPending}
        title="Revoke Ingestion Key"
        message={`Are you sure you want to revoke "${revokingKey?.name}" (${revokingKey?.prefix}...)? Any external system using this key will immediately receive HTTP 401 Unauthorized.`}
        confirmText="Revoke Key"
      />
    </div>
  );
};
