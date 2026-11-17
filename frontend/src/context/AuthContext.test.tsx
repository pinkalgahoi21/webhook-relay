import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { describe, expect, it } from 'vitest';
import { AuthProvider, useAuth } from './AuthContext';
import { setAuthToken } from '../api/client';

describe('tenant session isolation', () => {
  it('removes cached tenant data when logging out', async () => {
    const client = new QueryClient();
    client.setQueryData(['events'], [{ id: 'private-tenant-event' }]);
    setAuthToken('tenant-token');
    const Logout = () => {
      const { logout } = useAuth();
      return <button onClick={logout}>Log out</button>;
    };
    render(<QueryClientProvider client={client}><AuthProvider><Logout /></AuthProvider></QueryClientProvider>);
    fireEvent.click(screen.getByText('Log out'));
    await waitFor(() => expect(client.getQueryData(['events'])).toBeUndefined());
  });
});
