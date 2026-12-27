# Security

AURA handles student accounts, timetables and users' own API keys, so security reports are
welcome.

## Reporting a vulnerability

Please don't open a public issue. Report it privately to one of the maintainers through GitHub:
[Madhav Thesiya](https://github.com/madhavthesiya) or
[Parth Agrawal](https://github.com/ParthAgrawal-07). Include what you found, how to reproduce it,
and what an attacker could do with it.

We'll reply within a few days, agree on a fix and a disclosure date with you, and credit you if
you'd like.

## Scope

In scope: this repository and the deployment at <https://aura-dau-web.vercel.app>. Areas that
matter most are authentication and role checks, document access labels, the quota and rate
limits, the encrypted storage of users' API keys, and prompt injection that leaks another user's
data.

Out of scope: denial of service, the free-plan limits themselves, and findings in third-party
services (Vercel, Render, Supabase, Upstash, Pinecone, Groq, Google).

## Responsible disclosure

Only test systems you have permission to test, using your own accounts and synthetic data.
This reporting policy grants no additional access or deployment rights. See [NOTICE](NOTICE).

Stop as soon as you can demonstrate the issue. If another person's information appears,
avoid copying it or investigating further. Report the affected feature and approximate time
privately. Share the minimum steps needed to reproduce the issue and redact credentials,
student identifiers, chat content, cookies and tokens from evidence. Coordinate disclosure
with the maintainers before publishing details.
