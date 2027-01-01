import fs from 'node:fs';
import path from 'node:path';
import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

const repoRoot = path.resolve(__dirname, '..', '..');
const phaseShotsDir = path.join(repoRoot, 'docs', 'phases');

test.describe('Phase 2 UI Primitives — keyboard, ARIA, and axe WCAG 2.2 AA', () => {
  test.beforeEach(async ({ context, page }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Design System Primitives' })).toBeVisible();
  });

  test('passes axe-core WCAG 2.0 / 2.1 / 2.2 AA with zero violations at 1440px and 390px', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    fs.mkdirSync(phaseShotsDir, { recursive: true });
    await page.screenshot({ path: path.join(phaseShotsDir, 'phase-2-primitives-1440.png'), fullPage: true });

    const desktopAxe = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze();
    expect(desktopAxe.violations).toEqual([]);

    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(100);
    await page.screenshot({ path: path.join(phaseShotsDir, 'phase-2-primitives-390.png'), fullPage: true });

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    );
    expect(overflow).toBe(false);

    const mobileAxe = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze();
    expect(mobileAxe.violations).toEqual([]);
  });

  test('Button keyboard activation, disabled guard, and target sizes >= 24px (44px primary)', async ({ page }) => {
    const primary = page.getByTestId('btn-primary');
    const disabled = page.getByTestId('btn-disabled');
    const count = page.getByTestId('click-count');

    const box = await primary.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.height).toBeGreaterThanOrEqual(44);
    expect(box!.width).toBeGreaterThanOrEqual(44);

    await primary.focus();
    await expect(primary).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(count).toHaveText('Actions: 1');
    await page.keyboard.press('Space');
    await expect(count).toHaveText('Actions: 2');

    await expect(disabled).toBeDisabled();
  });

  test('CopyButton swaps to Copied for 400ms via keyboard without creating a toast', async ({ page }) => {
    const copyBtn = page.getByRole('button', { name: /Copy J02\.9/i });
    const toastCountBefore = await page.locator('[role="status"], [role="alert"]').count();

    await copyBtn.focus();
    await page.keyboard.press('Enter');

    await expect(copyBtn).toContainText('Copied');
    await page.waitForTimeout(550);
    await expect(copyBtn).toContainText('Copy J02.9');

    const toastCountAfter = await page.locator('[role="status"], [role="alert"]').count();
    expect(toastCountAfter).toBe(toastCountBefore);
  });

  test('Field + TextField support visible label, paste (WCAG 3.3.8), and aria-invalid error wiring', async ({ page }) => {
    const input = page.getByLabel(/Synthetic Patient ID/i);
    await input.focus();
    await expect(input).toBeFocused();

    // Clear input to trigger accessible error state
    await input.fill('');
    await expect(input).toHaveAttribute('aria-invalid', 'true');
    const alert = page.locator('p[role="alert"]');
    await expect(alert).toContainText('Patient ID requires review');

    // Verify paste is never blocked
    await page.evaluate(async () => {
      await navigator.clipboard.writeText('PAT-9942');
    });
    const modKey = process.platform === 'darwin' ? 'Meta' : 'Control';
    await page.keyboard.press(`${modKey}+v`);
    await expect(input).toHaveValue('PAT-9942');
  });

  test('Dialog traps Tab focus inside modal, closes on Escape, and restores trigger focus', async ({ page }) => {
    const trigger = page.getByTestId('btn-secondary');
    await trigger.focus();
    await page.keyboard.press('Enter');

    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();
    await expect(dialog).toHaveAttribute('aria-modal', 'true');

    // Axe scan while dialog is open
    const modalAxe = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
      .analyze();
    expect(modalAxe.violations).toEqual([]);

    // Tab through dialog focusable buttons and verify focus wraps inside dialog
    for (let i = 0; i < 6; i++) {
      await page.keyboard.press('Tab');
      const inside = await page.evaluate(() => {
        const dlg = document.querySelector('[role="dialog"]');
        return Boolean(dlg && dlg.contains(document.activeElement));
      });
      expect(inside).toBe(true);
    }

    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await expect(trigger).toBeFocused();
  });

  test('Meter renders 12 DOM scaleY bars and stops moving cleanly when idle or reduced motion', async ({ page }) => {
    const activeMeter = page.getByRole('meter', { name: 'Active consultation audio meter' });
    const idleMeter = page.getByRole('meter', { name: 'Idle consultation audio meter' });
    const reducedMeter = page.getByRole('meter', { name: 'Reduced motion audio meter' });

    await expect(activeMeter.getByTestId('meter-bar')).toHaveCount(12);
    await expect(idleMeter.getByTestId('meter-bar')).toHaveCount(12);
    await expect(reducedMeter.getByTestId('meter-bar')).toHaveCount(12);

    const idleTransforms = await idleMeter
      .getByTestId('meter-bar')
      .evaluateAll((els) => els.map((e) => (e as HTMLElement).style.transform));
    expect(idleTransforms.every((t) => t === 'scaleY(0.14)')).toBe(true);

    const reducedTransforms = await reducedMeter
      .getByTestId('meter-bar')
      .evaluateAll((els) => els.map((e) => (e as HTMLElement).style.transform));
    expect(reducedTransforms.every((t) => t === 'scaleY(0.38)')).toBe(true);
  });

  test('Toast can be dismissed via keyboard without errors', async ({ page }) => {
    const dismissButtons = page.getByRole('button', { name: 'Dismiss notification' });
    const before = await dismissButtons.count();
    expect(before).toBe(2);

    await dismissButtons.first().focus();
    await page.keyboard.press('Enter');
    await expect(dismissButtons).toHaveCount(before - 1);
  });

  test('Table exposes semantic caption, th[scope=col], and >= 44px rows', async ({ page }) => {
    const table = page.getByRole('table', { name: /Billing Code Candidates/i });
    await expect(table).toBeVisible();
    const headers = await table.locator('thead th[scope="col"]').count();
    expect(headers).toBe(4);

    const firstRow = table.locator('tbody tr').first();
    const rowBox = await firstRow.boundingBox();
    expect(rowBox).not.toBeNull();
    expect(rowBox!.height).toBeGreaterThanOrEqual(44);
  });
});
