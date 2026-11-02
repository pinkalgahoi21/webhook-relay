import React from 'react';
import { Button } from './Button';
import { ChevronLeft, ChevronRight } from 'lucide-react';

export interface PaginationProps {
  offset: number;
  limit: number;
  currentCount: number;
  onPrev: () => void;
  onNext: () => void;
}

export const Pagination: React.FC<PaginationProps> = ({
  offset,
  limit,
  currentCount,
  onPrev,
  onNext,
}) => {
  const currentPage = Math.floor(offset / limit) + 1;
  const hasPrev = offset > 0;
  // If current page returned fewer items than the limit, we're on the last page
  const hasNext = currentCount === limit;

  if (!hasPrev && !hasNext && currentCount === 0) {
    return null;
  }

  return (
    <div className="flex items-center justify-between px-4 py-3 border-t border-slate-200 dark:border-slate-800 text-xs sm:text-sm">
      <div className="text-slate-500 dark:text-slate-400">
        Showing <span className="font-medium text-slate-900 dark:text-slate-100">{offset + 1}</span> to{' '}
        <span className="font-medium text-slate-900 dark:text-slate-100">
          {offset + currentCount}
        </span>
      </div>
      <div className="flex items-center gap-2">
        <span className="text-xs text-slate-400 dark:text-slate-500 mr-2">
          Page {currentPage}
        </span>
        <Button
          variant="outline"
          size="sm"
          onClick={onPrev}
          disabled={!hasPrev}
          icon={<ChevronLeft className="w-4 h-4" />}
          aria-label="Previous page"
        >
          Previous
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={onNext}
          disabled={!hasNext}
          aria-label="Next page"
        >
          <span>Next</span>
          <ChevronRight className="w-4 h-4 ml-1" />
        </Button>
      </div>
    </div>
  );
};

