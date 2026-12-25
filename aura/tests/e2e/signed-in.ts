import { test as base } from "@playwright/test"
import { encode } from "next-auth/jwt"

/**
 * `test` with a signed session cookie. proxy.ts checks the session on the
 * server, so mocking /api/auth/session in the browser only reaches /login.
 * The secret is the one playwright.config.ts starts the server with.
 */
export const test = base.extend({
  context: async ({ context, baseURL }, provide) => {
    const value = await encode({
      token: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001" },
      secret: "e2e-nextauth-secret",
    })
    await context.addCookies([{ name: "next-auth.session-token", value, url: baseURL }])
    await provide(context)
  },
})
