// A queued request can outlive the session that initiated it. The expected
// account is a consistency assertion, not a source of authorization.
const EXPECTED_ACCOUNT = "X-AURA-Account"

export function expectedAccountHeaders(email?: string | null): Record<string, string> {
  return email ? { [EXPECTED_ACCOUNT]: email } : {}
}

export function matchesExpectedAccount(req: Request, email?: string | null): boolean {
  const expected = req.headers.get(EXPECTED_ACCOUNT)
  // Older clients have no assertion; their target remains the signed session.
  return expected === null || expected.toLowerCase() === email?.toLowerCase()
}
