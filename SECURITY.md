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

Please test only against your own accounts, and stop as soon as you can show the problem.

## Dependencies

Dependabot opens pull requests with new versions every Monday. The
[dependency audit](.github/workflows/dependency-audit.yml) checks the site's two lock files and the
backend's packages against the public lists of known vulnerabilities, every Monday and whenever a
version changes.
