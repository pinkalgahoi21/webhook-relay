import { test, expect } from '@playwright/test';

test.describe('Webhook Relay E2E Smoke Flow', () => {
  const randomSuffix = Math.random().toString(36).substring(2, 8);
  const testEmail = `tenant_${randomSuffix}@example.com`;
  const testPassword = 'SecurePassword123!';
  // Registration only: a public literal IP keeps this smoke test independent of DNS.
  const testEndpointUrl = `https://8.8.8.8/webhook?test=${randomSuffix}`;

  test('Signup with OTP -> Login -> Create Endpoint -> Reveal Secret', async ({ page }) => {
    // 1. Visit signup page
    await page.goto('/signup');
    await expect(page.getByRole('heading', { name: /create tenant account/i })).toBeVisible({ timeout: 15000 });

    // 2. Fill registration form (Step 1)
    await page.getByLabel(/email address/i).fill(testEmail);
    const passwordInputs = await page.getByLabel(/password/i).all();
    await passwordInputs[0].fill(testPassword);
    await page.getByLabel(/confirm password/i).fill(testPassword);

    // 3. Request OTP
    await page.getByRole('button', { name: /send verification otp/i }).click();

    // 4. Verify OTP screen appears (Step 2)
    await expect(page.getByRole('heading', { name: /verify your email/i })).toBeVisible({ timeout: 10000 });
    await expect(page.getByText(testEmail)).toBeVisible();

    // In dev mode, click "Autofill" or fill OTP
    const autofillBtn = page.getByRole('button', { name: /autofill/i });
    if (await autofillBtn.isVisible()) {
      await autofillBtn.click();
    } else {
      await page.getByPlaceholder('123456').fill('123456');
    }

    // 5. Submit OTP verification
    await page.getByRole('button', { name: /verify & create account/i }).click();

    // 6. Verify landing on Overview dashboard
    await expect(page.getByRole('heading', { name: /system overview/i })).toBeVisible({ timeout: 15000 });

    // 7. Navigate to Endpoints page
    await page.getByRole('link', { name: 'Endpoints', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Webhook Endpoints', exact: true })).toBeVisible();

    // 8. Open "Add Endpoint" modal
    await page.getByRole('button', { name: /add endpoint/i }).click();
    await expect(page.getByRole('heading', { name: /add webhook destination/i })).toBeVisible();

    // 9. Fill endpoint URL and topic
    await page.getByLabel(/destination url/i).fill(testEndpointUrl);
    const topicInput = page.getByPlaceholder(/order\.created/i);
    await topicInput.fill('payment.succeeded');
    await page.getByRole('button', { name: /^add$/i }).click();

    // 10. Submit creation
    await page.getByRole('button', { name: /create endpoint/i }).click();

    // 11. Verify One-Time Secret Reveal Dialog opens
    await expect(page.getByRole('heading', { name: /webhook signing secret generated/i })).toBeVisible({ timeout: 10000 });
    await expect(page.getByText(/save this secret immediately/i)).toBeVisible();
    await expect(page.getByTestId('secret-code')).toContainText('whsec_');

    // 12. Close secret dialog and verify endpoint exists in table
    await page.getByRole('button', { name: /i've copied this secret safely/i }).click();
    await expect(page.getByText(testEndpointUrl)).toBeVisible();
  });
});
