[![Cloudflare Cost Audit. A raccoon in a pinstripe suit grabs a receipt streaming from a cloud.](docs/cloudflare-cost-audit.jpg)](#audit-my-cloudflare-bill)

# Cloudflare Cost Audit

[![Checks](https://github.com/loftwah/cloudflare-cost-audit/actions/workflows/check.yml/badge.svg)](https://github.com/loftwah/cloudflare-cost-audit/actions/workflows/check.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Which Worker ran up the bill?** Find the script, follow the traffic to a route and check where the work went after you changed it.

[Copy the audit prompt](#audit-my-cloudflare-bill) · [Run the CLI](#run-the-cli) · [Install the skill](#install-the-skill) · [See the results](#what-the-audit-found)

## Audit my Cloudflare bill

Copy the block below into a coding agent that can read GitHub and run Python locally. You can try it before installing the skill. Keep credentials in your environment and check how your agent handles private output.

```text
Use Cloudflare Cost Audit v1.1.0 from
https://github.com/loftwah/cloudflare-cost-audit/tree/v1.1.0
Review the skill and collector first. Confirm the account with me.
Use only existing, authorised read access. Never ask me to paste secrets.
Keep raw reports local. Make no changes.

What drove my Cloudflare bill? Separate fixed fees, posted usage and
estimates. Tell me how current each meter is and what you couldn't read.
Rank Workers by CPU and requests. Trace the biggest cost to a route
if the evidence allows. Check old URLs and redirect destinations.
Compare projects I thought had stopped with observed traffic and scheduled
jobs. Use --expect-idle for known quiet Workers. Flag missing evidence and
check what still depends on each project before recommending cuts.

Give me the safest first fix, what it could break and how to measure
the result across both ends of the redirect. Stop before applying it.
```

**Prefer to run it yourself?** [Get the terminal summary](#run-the-cli) with Python 3.10 or later. The collector uses the standard library and makes read-only requests.

## What the audit found

The 9 December invoice came to US$27.52. Workers CPU accounted for US$20.78. R2 storage cost US$0.84. An old gallery was still rebuilding the page on every visit. Redirecting it sent the crawlers straight to Maestro, where the work started up again.

We marked arrivals from the old gallery and checked them at the edge before rendering the new page. We also restricted bulk AI crawlers on expensive routes. Then we checked the whole account.

**Why did the first count go up while the others fell?** The first row counts every request to the old URL. Cloudflare can reply with the new address at the edge, so one incoming request can mean zero Worker requests. Following the redirect makes a separate request to Maestro. The remaining rows cover Workers across all projects, including any work at the destination.

| 27 December 2026, UTC | 01:13–01:58 | 02:03–02:48 |
| --- | ---: | ---: |
| Edge requests to the old gallery | 27,130 | 107,749 |
| Worker requests across the account | 45,398 | 7,444 |
| Workers CPU across the account | 4,184 s | 306 s |
| Estimated request and CPU cost in US cents | 9.73¢ | 0.83¢ |

**The old URL got nearly four times as many requests while account-wide Workers CPU fell 92.7%.** Every request to the old URL in the second sample received a redirect. The samples don’t tell us why more requests arrived.

The estimated cost fell 91.4% between these 45-minute samples. Other traffic varied too. The monthly bill includes fees and allowances that this comparison leaves out.

[Check the two samples](docs/gallery.csv) using [Workers Standard rates](https://developers.cloudflare.com/workers/platform/pricing/). Multiply requests by US$0.30 and CPU milliseconds by US$0.02, add them and divide by one million. [Read the original prompts and the investigation on Maestro](https://maestro.loftwah.com/articles/cloudflare-cost-audit).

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

## Check a project you thought had stopped

Give the audit the exact names of Workers you expect to be idle. It checks every returned event, including scheduled jobs outside the top ten.

```sh
python3 skills/cloudflare-cost-audit/scripts/audit.py --account "Example Account" --expect-idle old-gallery --expect-idle old-preview --summary
```

Without `--summary`, read `idle_checks` in the JSON. Investigate `activity_detected` before making changes. Check spelling and inventory access for `unverified_name` and coverage gaps for `unknown`. A result of `no_activity_observed` covers just the selected window. Check old URLs separately when a Worker serves several projects.

[Read the mistakes and Cloudflare wishlist](https://gist.github.com/loftwah/a8450c07fb835dfbaa1a6fe26f4155e7).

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

After [cloning this repository](#run-the-cli), copy just the [skill directory](skills/cloudflare-cost-audit/SKILL.md) into your agent’s skills folder. For Codex on macOS or Linux, this command preserves an existing installation.

```sh
skills_dir="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$skills_dir"
test ! -e "$skills_dir/cloudflare-cost-audit" && cp -R skills/cloudflare-cost-audit "$skills_dir/"
```

Start a new session and try `Use $cloudflare-cost-audit to find what changed on my Cloudflare bill and rank safe savings.`

## Where this came from

[Maestro](https://maestro.loftwah.com) lets you build and run apps on your own Cloudflare account. Try [Spin](https://spin.loftwah.com) to put a few choices on a wheel and let it pick. Spin has its own hostname and shares a Worker with Maestro. That’s why the audit lets you look at both scripts and hostnames.

[Get the cover art on Maestro Share](https://maestro.loftwah.com/share?tag=cloudflare-cost-audit) · [Download v1.1.0](https://github.com/loftwah/cloudflare-cost-audit/releases/tag/v1.1.0)

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT licence](LICENSE)
