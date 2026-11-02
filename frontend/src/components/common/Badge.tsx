import React from 'react';
import { DeliveryStatus, EndpointStatus } from '../../api/types';

export interface BadgeProps {
  children?: React.ReactNode;
  variant?: 'default' | 'success' | 'warning' | 'error' | 'info' | 'neutral';
  status?: DeliveryStatus | EndpointStatus | string;
  size?: 'sm' | 'md';
  className?: string;
}

export const Badge: React.FC<BadgeProps> = ({
  children,
  variant,
  status,
  size = 'sm',
  className = '',
}) => {
  // Map delivery / endpoint statuses to colors if status is provided
  let determinedVariant = variant || 'default';
  if (status) {
    switch (status.toLowerCase()) {
      case 'succeeded':
      case 'active':
      case 'ok':
        determinedVariant = 'success';
        break;
      case 'pending':
      case 'warning':
        determinedVariant = 'warning';
        break;
      case 'in_flight':
        determinedVariant = 'info';
        break;
      case 'dead':
      case 'disabled':
      case 'error':
        determinedVariant = 'error';
        break;
      default:
        determinedVariant = 'neutral';
    }
  }

  const variantStyles = {
    default:
      'bg-indigo-50 text-indigo-700 border-indigo-200 dark:bg-indigo-950/50 dark:text-indigo-300 dark:border-indigo-800',
    success:
      'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/50 dark:text-emerald-300 dark:border-emerald-800',
    warning:
      'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-950/50 dark:text-amber-300 dark:border-amber-800',
    error:
      'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-950/50 dark:text-rose-300 dark:border-rose-800',
    info:
      'bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-950/50 dark:text-sky-300 dark:border-sky-800',
    neutral:
      'bg-slate-100 text-slate-700 border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700',
  }[determinedVariant];

  const sizeStyles = size === 'sm' ? 'text-xs px-2 py-0.5' : 'text-xs px-2.5 py-1 font-medium';

  return (
    <span
      className={`inline-flex items-center gap-1.5 font-medium rounded-full border ${sizeStyles} ${variantStyles} ${className}`}
    >
      {/* Status indicator dot */}
      {status && (
        <span
          className={`w-1.5 h-1.5 rounded-full ${
            determinedVariant === 'success'
              ? 'bg-emerald-500'
              : determinedVariant === 'warning'
              ? 'bg-amber-500'
              : determinedVariant === 'error'
              ? 'bg-rose-500'
              : determinedVariant === 'info'
              ? 'bg-sky-500 animate-pulse'
              : 'bg-slate-400'
          }`}
        />
      )}
      {children || status}
    </span>
  );
};

