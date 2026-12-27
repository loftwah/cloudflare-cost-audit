# Cloudflare Cost Audit

[![Checks](https://github.com/loftwah/cloudflare-cost-audit/actions/workflows/check.yml/badge.svg)](https://github.com/loftwah/cloudflare-cost-audit/actions/workflows/check.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Which Worker pushed up your Cloudflare bill? Find the expensive script, trace traffic to a route and check whether a fix actually reduced cost.

Run the Python CLI on its own or install the [agent skill](skills/cloudflare-cost-audit/SKILL.md). Both use the same read-only collector. Python 3.10+ is all you need to run it.

## What to look for

Here’s a made-up hour of traffic.

```text
Workers Standard estimates before allowances (top 10 by event type)
       USD     Requests   Errors   Mean ms  Worker / event
    0.1900      100,000        0     80.00  old-gallery / fetch
    0.1280      400,000        0      1.00  storefront / fetch
```

The storefront got four times the traffic. The gallery cost more because each request used 80 times as much CPU. Check the gallery’s busiest paths first. If you redirect one, measure the destination too. A crawler can follow the redirect and run the same expensive query somewhere else.

## Run the CLI

```sh
git clone https://github.com/loftwah/cloudflare-cost-audit.git
cd cloudflare-cost-audit
python3 skills/cloudflare-cost-audit/scripts/audit.py --help
```

Set `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` in your shell or secret manager. Use a [scoped Cloudflare token](https://developers.cloudflare.com/fundamentals/api/get-started/create-token/) with read access to the account and the datasets you need. Replace `Example Account` with the exact display name. A mismatch stops the audit before billing and analytics requests.

```sh
python3 skills/cloudflare-cost-audit/scripts/audit.py --account "Example Account" --summary
```

Start with account details and analytics access. Billing, product inventories and zone analytics can require separate read permissions. A **Gap** means the collector could not verify that dataset. A 403 on billing can leave Worker analytics available. Check the [billing dashboard](https://developers.cloudflare.com/billing/manage/billable-usage/) before granting more access.

For an existing, authorised Global API key setup, `--auth key` reads `CLOUDFLARE_API_EMAIL` and `CLOUDFLARE_API_KEY`. The CLI never switches credentials automatically.

## Trace a route

Without `--summary`, the command writes JSON to standard output. Reports can contain private hostnames, paths, resource IDs and charges. Store them outside the checkout.

```sh
umask 077
audit_dir=$(mktemp -d)
python3 skills/cloudflare-cost-audit/scripts/audit.py \
  --account "Example Account" --portfolio --host shop.example.com \
  --minutes 60 > "$audit_dir/audit.json"
```

| Option | What it changes |
| --- | --- |
| `--portfolio` | Adds Pages, R2 buckets, KV, Durable Objects, queues and traffic by hostname across the account's zones. |
| `--host` | Returns the top 100 path, status, cache and verified bot category combinations for one hostname in an owned zone. |
| `--minutes` | Sets the analytics window from 1 to 10,080 minutes. The default is seven days. Zone analytics cover at most the last 24 hours of the window. |
| `--end` | Sets an exclusive UTC end such as `2026-01-15T12:00Z`. The default leaves five minutes for analytics to arrive. |

Compare equal windows either side of a change. Check `gaps` in both reports. A successful exit can still mean partial coverage. Zone requests include traffic handled at the edge, so they won’t always match Worker invocations.

## Read the bill

Billing covers the current cycle even when you select an earlier analytics window. Check each meter's `through_exclusive` timestamp. Usage can arrive late.

- `usage.posted_usage_usd` sums reported USD usage. Review subscriptions, taxes, credits and one-off purchases on the invoice separately.
- `workers` ranks script and event pairs using [Workers Standard rates](https://developers.cloudflare.com/workers/platform/pricing/) before included usage. Adding these estimates to posted charges would double count work.
- `d1`, `r2`, `r2_peak`, `ai` and `queues` show activity. Peak storage bytes alone cannot tell you the GB-months billed.
- `policies` shows [product limits and alerts](https://developers.cloudflare.com/billing/manage/spend-management/). A shared limit can interrupt several applications. The collector changes no settings.

## Install the skill

From the repository root, copy just the skill directory into your agent’s skills folder. For Codex on macOS or Linux, this command preserves an existing installation.

```sh
skills_dir="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$skills_dir"
test ! -e "$skills_dir/cloudflare-cost-audit" && cp -R skills/cloudflare-cost-audit "$skills_dir/"
```

Start a new session and try `Use $cloudflare-cost-audit to find what changed on my Cloudflare bill and rank safe savings.`

Review your agent’s data handling before sharing private reports. You can run the CLI independently and keep the output local.

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT licence](LICENSE)
