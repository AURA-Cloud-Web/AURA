# Two-factor login

Anyone who signs in with Google can add a second step in **Settings > Security**: a 6-digit code
from an authenticator app. It is optional, and off until the person turns it on.

## How it works

1. Google sign-in works as before. `/internal/resolve-identity` also says which enrolment the account
   uses, if any.
2. While the code is owed, the session has no role and no ERP ID
   ([options.ts](../aura/lib/auth/options.ts)), so every page and API route treats it as nobody.
   [proxy.ts](../aura/proxy.ts) leads the person to `/two-factor`.
3. The backend judges the code ([two_factor.py](../server/api/two_factor.py)). Next.js then signs a
   one-minute ticket for that account and enrolment, and the session callback accepts nothing else.

Turning it on also asks the person's other open sessions, within about a minute.

A code works once. Five wrong ones in a row stop the next for 15 minutes. The secret and the
recovery codes are stored encrypted with `LLM_KEY_VAULT_KEY`; without that key nobody can set it up.

## When someone is locked out

- **Lost phone:** each of the 10 recovery codes signs them in once.
- **Lost phone and codes:** check who they are, then run
  `DELETE FROM user_two_factor WHERE erp_id = '...';`. They sign in with Google and can set it up again.
- **Codes stopped working for everybody**, for example after `LLM_KEY_VAULT_KEY` was replaced instead
  of rotated: set `AURA_TWO_FACTOR=false` on the backend. Nobody is asked for a code until it is removed.

## Asking it of every admin

Set `AURA_ADMIN_TWO_FACTOR=true` on the backend, and the admin tools answer only admins who use
two-factor login. The others keep the rest of AURA and are told to turn it on in **Settings > Security**.
Off by default. Every admin should set it up before you switch it on.
