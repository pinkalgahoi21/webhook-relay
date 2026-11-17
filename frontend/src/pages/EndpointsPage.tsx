import React, { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { api, ApiClientError } from '../api/client';
import { Button } from '../components/common/Button';
import { Badge } from '../components/common/Badge';
import { TableSkeleton } from '../components/common/Skeleton';
import { EmptyState } from '../components/common/EmptyState';
import { ConfirmModal } from '../components/common/ConfirmModal';
import { SecretRevealModal } from '../components/common/SecretRevealModal';
import { useToast } from '../components/common/Toast';
import { AddEndpointModal } from '../components/endpoints/AddEndpointModal';
import { EditEndpointModal } from '../components/endpoints/EditEndpointModal';
import { SignatureDocsModal } from '../components/endpoints/SignatureDocsModal';
import { EndpointItem, EndpointCreateResponse } from '../api/types';
import {
  Globe,
  Plus,
  ShieldCheck,
  Edit2,
  Trash2,
  Power,
  AlertTriangle,
} from 'lucide-react';

export const EndpointsPage: React.FC = () => {
  const queryClient = useQueryClient();
  const toast = useToast();

  const [isAddOpen, setIsAddOpen] = useState(false);
  const [createdEndpoint, setCreatedEndpoint] = useState<EndpointCreateResponse | null>(null);
  const [editingEndpoint, setEditingEndpoint] = useState<EndpointItem | null>(null);
  const [deletingEndpoint, setDeletingEndpoint] = useState<EndpointItem | null>(null);
  const [isDocsOpen, setIsDocsOpen] = useState(false);

  const { data: endpoints, isLoading, error } = useQuery({
    queryKey: ['endpoints'],
    queryFn: () => api.endpoints.list(),
    refetchInterval: 5000,
  });

  // Toggle status mutation
  const toggleStatusMutation = useMutation({
    mutationFn: ({ id, currentStatus }: { id: string; currentStatus: string }) =>
      api.endpoints.update(id, {
        status: currentStatus === 'active' ? 'disabled' : 'active',
      }),
    onSuccess: (updated) => {
      toast.success(
        `Endpoint set to ${updated.status}.`
      );
      queryClient.invalidateQueries({ queryKey: ['endpoints'] });
      queryClient.invalidateQueries({ queryKey: ['overview-metrics'] });
    },
    onError: (err: ApiClientError) => {
      toast.error(err.message || 'Failed to update endpoint status.');
    },
  });

  // Delete endpoint mutation
  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.endpoints.delete(id),
    onSuccess: () => {
      toast.success('Endpoint removed successfully.');
      queryClient.invalidateQueries({ queryKey: ['endpoints'] });
      setDeletingEndpoint(null);
    },
    onError: (err: ApiClientError) => {
      toast.error(err.message || 'Failed to delete endpoint.');
    },
  });

  return (
    <div className="space-y-6 animate-in fade-in duration-150">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100">
            Webhook Endpoints
          </h2>
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">
            Registered HTTP destinations receiving signed webhook events
          </p>
        </div>
        <div className="flex items-center gap-3">
          <Button
            variant="outline"
            onClick={() => setIsDocsOpen(true)}
            icon={<ShieldCheck className="w-4 h-4 text-indigo-500" />}
          >
            Verify Signatures
          </Button>
          <Button
            variant="primary"
            onClick={() => setIsAddOpen(true)}
            icon={<Plus className="w-4 h-4" />}
          >
            Add Endpoint
          </Button>
        </div>
      </div>

      {/* Main Table Card */}
      <div className="rounded-lg bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm overflow-hidden">
        {isLoading ? (
          <div className="p-6">
            <TableSkeleton rows={4} cols={5} />
          </div>
        ) : error ? (
          <div className="p-8 text-center text-xs text-rose-600">
            Failed to load endpoints: {(error as Error).message}
          </div>
        ) : !endpoints || endpoints.length === 0 ? (
          <div className="p-8">
            <EmptyState
              icon={<Globe className="w-8 h-8 text-indigo-500" />}
              title="No Webhook Endpoints Configured"
              description="Register your customer's HTTPS endpoint to start relaying incoming webhooks."
              actionLabel="Add First Endpoint"
              onAction={() => setIsAddOpen(true)}
              actionIcon={<Plus className="w-4 h-4" />}
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs sm:text-sm">
              <thead className="bg-slate-50/75 dark:bg-slate-800/40 border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 text-xs font-semibold uppercase tracking-wider">
                <tr>
                  <th className="py-3.5 px-4">Destination URL</th>
                  <th className="py-3.5 px-4">Subscriptions</th>
                  <th className="py-3.5 px-4">Status</th>
                  <th className="py-3.5 px-4">Circuit Health</th>
                  <th className="py-3.5 px-4 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
                {endpoints.map((ep) => (
                  <tr key={ep.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/30 transition-colors">
                    <td className="py-4 px-4 font-mono font-medium text-slate-900 dark:text-slate-100 max-w-xs sm:max-w-md truncate">
                      <div className="flex items-center gap-2 truncate">
                        <Globe className="w-4 h-4 text-indigo-500 shrink-0" />
                        <span className="truncate">{ep.url}</span>
                      </div>
                      <div className="text-[11px] text-slate-400 font-sans mt-0.5">
                        Created {new Date(ep.created_at).toLocaleDateString()}
                      </div>
                    </td>

                    <td className="py-4 px-4">
                      {ep.event_types && ep.event_types.length > 0 ? (
                        <div className="flex flex-wrap gap-1 max-w-xs">
                          {ep.event_types.map((type) => (
                            <span
                              key={type}
                              className="px-2 py-0.5 rounded-full text-[11px] font-medium bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
                            >
                              {type}
                            </span>
                          ))}
                        </div>
                      ) : (
                        <span className="text-xs font-medium text-indigo-600 dark:text-indigo-400">
                          All events (*)
                        </span>
                      )}
                    </td>

                    <td className="py-4 px-4">
                      <button
                        type="button"
                        onClick={() =>
                          toggleStatusMutation.mutate({
                            id: ep.id,
                            currentStatus: ep.status,
                          })
                        }
                        className="group flex items-center gap-1.5 focus:outline-none"
                        title="Click to toggle status"
                      >
                        <Badge status={ep.status} />
                        <Power className="w-3.5 h-3.5 text-slate-400 group-hover:text-slate-600 dark:group-hover:text-slate-200 transition-colors" />
                      </button>
                    </td>

                    <td className="py-4 px-4">
                      {ep.consecutive_failures > 0 ? (
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-semibold bg-rose-50 text-rose-700 border border-rose-200 dark:bg-rose-950/50 dark:text-rose-300 dark:border-rose-900">
                          <AlertTriangle className="w-3 h-3 text-rose-500" />
                          {ep.consecutive_failures} failure{ep.consecutive_failures > 1 ? 's' : ''}
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-xs text-emerald-600 dark:text-emerald-400 font-medium">
                          Healthy (0 failures)
                        </span>
                      )}
                    </td>

                    <td className="py-4 px-4 text-right">
                      <div className="flex items-center justify-end gap-1.5">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => setEditingEndpoint(ep)}
                          icon={<Edit2 className="w-3.5 h-3.5" />}
                          aria-label="Edit endpoint"
                        />
                        <Button
                          variant="ghost"
                          size="sm"
                          className="text-rose-600 hover:text-rose-700 hover:bg-rose-50 dark:hover:bg-rose-950/40"
                          onClick={() => setDeletingEndpoint(ep)}
                          icon={<Trash2 className="w-3.5 h-3.5" />}
                          aria-label="Delete endpoint"
                        />
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Add Endpoint Modal */}
      <AddEndpointModal
        isOpen={isAddOpen}
        onClose={() => setIsAddOpen(false)}
        onCreated={(res) => {
          queryClient.invalidateQueries({ queryKey: ['endpoints'] });
          setCreatedEndpoint(res);
        }}
      />

      {/* One-time secret reveal modal */}
      {createdEndpoint && (
        <SecretRevealModal
          isOpen={!!createdEndpoint}
          onClose={() => setCreatedEndpoint(null)}
          secret={createdEndpoint.secret}
          type="endpoint_secret"
        />
      )}

      {/* Edit Endpoint Modal */}
      <EditEndpointModal
        isOpen={!!editingEndpoint}
        onClose={() => setEditingEndpoint(null)}
        endpoint={editingEndpoint}
        onUpdated={() => {
          queryClient.invalidateQueries({ queryKey: ['endpoints'] });
          toast.success('Endpoint updated.');
        }}
      />

      {/* Delete Confirmation Modal */}
      <ConfirmModal
        isOpen={!!deletingEndpoint}
        onClose={() => setDeletingEndpoint(null)}
        onConfirm={() => deletingEndpoint && deleteMutation.mutate(deletingEndpoint.id)}
        isLoading={deleteMutation.isPending}
        title="Delete Endpoint"
        message={`Are you sure you want to permanently delete "${deletingEndpoint?.url}"? Events matching this endpoint will no longer be dispatched.`}
        confirmText="Delete Endpoint"
      />

      {/* Verification Docs Modal */}
      <SignatureDocsModal
        isOpen={isDocsOpen}
        onClose={() => setIsDocsOpen(false)}
      />
    </div>
  );
};
