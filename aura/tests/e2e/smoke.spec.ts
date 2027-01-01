import { test, expect } from "@playwright/test";

test.describe("AURA PWA - Smoke Tests", () => {
  test("@pwa preserves a draft across disconnection and reconnection", async ({ page, context }) => {
    await page.goto("/login");
    await page.getByRole("button", { name: "Continue as guest" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Continue as guest" }).click();
    await expect(page.getByText("3 messages left")).toBeVisible();
    const input = page.getByLabel("Message AURA");
    const send = page.getByLabel("Send message");
    await input.fill("What programs does DAU offer?");
    await expect(send).toBeEnabled();
    await context.setOffline(true);
    await expect(page.getByText(/You’re offline/)).toBeVisible();
    await expect(send).toBeDisabled();
    await context.setOffline(false);
    await expect(page.getByText(/You’re offline/)).toBeHidden();
    await expect(send).toBeEnabled();
    await expect(input).toHaveValue("What programs does DAU offer?");
  });

  test("guest welcome offers DAU sign-in once and keeps guest access optional", async ({ page }) => {
    await page.goto("/login");
    await page.getByRole("button", { name: "Continue as guest" }).click();
    const dialog = page.getByRole("dialog", { name: "Get the most out of AURA" });
    await expect(dialog).toContainText("your own API keys");
    await expect(dialog).toContainText("Google Calendar");
    await dialog.getByRole("link", { name: "Sign in with DAU" }).click();
    await expect(page.getByRole("button", { name: "Continue with your DAU account" })).toBeVisible();

    await page.getByRole("button", { name: "Continue as guest" }).click();
    await page.getByLabel("Message AURA").fill("What can I ask?");
    await expect(dialog).toHaveCount(0);
  });

  // Test 1: Unauthenticated user flow
  test("guest user sees limited chat access and a sign-in action", async ({ page }) => {
    await page.goto("/");

    await page.getByRole("button", { name: "Continue as guest" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Continue as guest" }).click();
    await expect(page.getByRole("textbox", { name: "Message AURA" })).toBeVisible();
    await page.reload();
    await expect(page.getByRole("textbox", { name: "Message AURA" })).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(page.getByText("3 messages left")).toBeVisible();
    await page.getByRole("link", { name: "Sign in", exact: true }).click();
    await expect(page.getByRole("button", { name: "Continue with your DAU account" })).toBeVisible();
  });

  test("is redirected to /login when visiting a protected route", async ({ page }) => {
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/login/);
  });

  // NOTE: PR #145's rewrite of this file dropped the two tests below
  // (protected-API-401 and manifest-serving) in favour of the new
  // login/dashboard/offline tests. Both are kept here — they cover
  // distinct regressions (an unauthenticated API call that silently
  // succeeds, and a broken/missing PWA manifest) that none of the new
  // tests exercise.
  test("hitting a protected API route returns 401, not a crash page", async ({ request }) => {
    const res = await request.get("/api/auth/history");
    expect(res.status()).toBe(401);
  });

  test("@pwa manifest.json is served and installable-shaped", async ({ request }) => {
    const res = await request.get("/manifest.json");
    expect(res.ok()).toBeTruthy();
    const manifest = await res.json();
    expect(manifest.name).toContain("AURA");
    expect(manifest.display).toBe("standalone");
    expect(manifest.icons.length).toBeGreaterThan(0);

    for (const icon of manifest.icons) {
      const iconResponse = await request.get(icon.src);
      expect(iconResponse.ok()).toBeTruthy();
    }
  });

  test("@pwa production service worker is served", async ({ request }) => {
    const res = await request.get("/sw.js");
    expect(res.ok()).toBeTruthy();
    expect(res.headers()["content-type"]).toContain("javascript");
    expect(await res.text()).toContain("/offline");
  });

  // Test 2: Login page and elements
  test("login page renders all sign-in options", async ({ page }) => {
    await page.goto("/login");

    const googleBtn = page.locator("button:has-text('Continue with your DAU account')");
    await expect(googleBtn).toBeVisible();

    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Sign in to AURA");
    await expect(page.getByRole("button", { name: "Continue as guest" })).toBeVisible();
  });

  // Test 3: Offline fallback route check
  test("@pwa offline route renders correct offline messages", async ({ page }) => {
    await page.goto("/offline");

    // Verify offline message elements
    await expect(page.locator("h1")).toHaveText("You are offline");
    await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
    await expect(page.locator("text=Go to home")).toBeVisible();
  });
});
