import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { SecretRevealModal } from './SecretRevealModal';

describe('SecretRevealModal', () => {
  const mockOnClose = vi.fn();
  const testSecret = 'whsec_999testsigningsecret1234567890';
  let writeTextMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.clearAllMocks();
    writeTextMock = vi.fn().mockImplementation(() => Promise.resolve());
    Object.defineProperty(navigator, 'clipboard', {
      value: {
        writeText: writeTextMock,
      },
      writable: true,
      configurable: true,
    });
  });

  it('renders the secret and security warning when open', () => {
    render(
      <SecretRevealModal
        isOpen={true}
        onClose={mockOnClose}
        secret={testSecret}
        type="endpoint_secret"
      />
    );

    expect(screen.getByText(/Webhook Signing Secret Generated/i)).toBeInTheDocument();
    expect(screen.getByText(/Save this secret immediately/i)).toBeInTheDocument();
    expect(screen.getByTestId('secret-code')).toHaveTextContent(testSecret);
  });

  it('copies the secret to clipboard when Copy is clicked', async () => {
    render(
      <SecretRevealModal
        isOpen={true}
        onClose={mockOnClose}
        secret={testSecret}
        type="api_key"
      />
    );

    const copyBtn = screen.getByRole('button', { name: /copy/i });
    fireEvent.click(copyBtn);

    expect(writeTextMock).toHaveBeenCalledWith(testSecret);
    expect(await screen.findByText(/Copied!/i)).toBeInTheDocument();
  });

  it('calls onClose when confirmation button is clicked', () => {
    render(
      <SecretRevealModal
        isOpen={true}
        onClose={mockOnClose}
        secret={testSecret}
      />
    );

    const closeBtn = screen.getByRole('button', { name: /I've copied this secret safely/i });
    fireEvent.click(closeBtn);

    expect(mockOnClose).toHaveBeenCalledTimes(1);
  });
});
