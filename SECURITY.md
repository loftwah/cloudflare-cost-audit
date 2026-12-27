# Reporting a security issue

[Report a vulnerability privately](https://github.com/loftwah/cloudflare-cost-audit/security/advisories/new). Include the affected release, a minimal reproduction using invented values and what you expected to happen.

Keep credentials, account identifiers, invoices, request paths, private hostnames and raw reports out of issues, pull requests and screenshots. If you have exposed a credential, revoke it with Cloudflare before reporting the incident.

The collector sends authenticated requests to the Cloudflare API. It refuses redirects. It has no upload, deployment or billing configuration commands. Review the code before running it with credentials. Prefer a scoped read token and grant access only to the account and zones you need.
