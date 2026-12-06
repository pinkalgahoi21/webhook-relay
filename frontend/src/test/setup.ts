import '@testing-library/jest-dom';
import { afterEach, vi } from 'vitest';

// Cleanup mocks after each test
afterEach(() => {
  vi.clearAllMocks();
  if (typeof sessionStorage !== 'undefined') sessionStorage.clear();
});

