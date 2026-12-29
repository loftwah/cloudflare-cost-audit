#!/usr/bin/env python3
"""Private Cloudflare snapshot. REST reads and fixed GraphQL analytics queries only."""

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def products(rows, start, account):
    costs = defaultdict(Decimal)
    ends = {}
    for row in rows:
        if row["BillingPeriodStart"] != start:
            continue
        if row["BillingAccountId"] != account or row["BillingCurrency"] != "USD":
            raise ValueError("Unexpected billing account or currency")
        name = row["ServiceName"]
        costs[name] += Decimal(str(row["BilledCost"]))
        ends[name] = max(ends.get(name, ""), row["ChargePeriodEnd"])
    if not costs:
        raise ValueError("No charges reported for selected period yet")
    return {
        "posted_usage_usd": str(sum(costs.values())),
        "products": [
            {"name": k, "usd": str(costs[k]), "through_exclusive": ends[k]}
            for k in sorted(costs, key=costs.get, reverse=True)
        ],
    }


def workers(rows):
    out = []
    for row in rows:
        s = row["sum"]
        requests, cpu = s["requests"], s["cpuTimeUs"]
        out.append(
            dict(
                row["dimensions"],
                requests=requests,
                errors=s["errors"],
                cpu_ms=round(cpu / 1000, 3),
                mean_ms=round(cpu / 1000 / requests, 3) if requests else None,
                standard_usd_before_allowances=round(cpu / 5e10 + requests * 3e-7, 8),
            )
        )
    return sorted(out, key=lambda i: -i["standard_usd_before_allowances"])


def idle_checks(report, names):
    """Compare explicit expectations with all events, including low-volume jobs."""
    gaps = report["gaps"]
    partial = report.get("workers") is None or any(
        key in gaps for key in ("workers", "workersInvocationsAdaptive")
    )
    checks = []
    for name in dict.fromkeys(names):
        events = [row for row in report.get("workers") or []
                  if row["scriptName"] == name and
                  (row["requests"] or row["cpu_ms"] or row["errors"])]
        if events:
            status = "activity_detected"
        elif partial:
            status = "unknown"
        elif name not in (report.get("scripts") or []):
            status = "unverified_name"
        else:
            status = "no_activity_observed"
        checks.append(dict(script=name, status=status, events=events))
    return checks


def summary(report):
    """Give the reader a small first view without printing identifiers or paths."""
    lines = [
        f"Analytics (UTC)  {report['analytics_start']} to {report['analytics_end']}"
    ]
    usage = report.get("usage")
    if usage:
        lines.append(
            f"Posted usage    USD {usage['posted_usage_usd']} since {report['billing_start']} (excludes subscriptions)"
        )
        for product in usage["products"]:
            if Decimal(product["usd"]):
                lines.append(
                    f"  {product['usd']:>10}  {product['name']}  until {product['through_exclusive']} (exclusive)"
                )
    else:
        lines.append("Posted usage    unavailable")
    rows = report.get("workers") or []
    if rows:
        lines.append(
            "Workers Standard estimates before allowances (top 10 by event type)"
        )
        lines.append("       USD     Requests   Errors   Mean ms  Worker / event")
        for row in rows[:10]:
            mean = "-" if row["mean_ms"] is None else f"{row['mean_ms']:.2f}"
            lines.append(
                f"{row['standard_usd_before_allowances']:10.4f} {row['requests']:12,d} {row['errors']:8,d} {mean:>9}  {row['scriptName']} / {row['eventType']}"
            )
    else:
        lines.append("No Worker samples returned")
    for check in report.get("idle_checks", []):
        lines.append(f"Expected idle  {check['script']}  {check['status']}")
        for event in check["events"]:
            lines.append(
                f"  {event['eventType']}  requests={event['requests']:,}  "
                f"{event['cpu_ms']} ms CPU  {event['errors']:,} errors"
            )
    for key, reason in sorted(report["gaps"].items()):
        lines.append(f"Gap  {key} — {reason}")
    return "\n".join(
        "".join(c if c.isprintable() else "?" for c in line) for line in lines
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--summary",
        action="store_true",
        help="Print posted usage, top Worker events and coverage gaps instead of JSON",
    )
    p.add_argument("--account", required=True, help="Expected account display name")
    p.add_argument("--auth", choices=["token", "key"], default="token")
    p.add_argument(
        "--minutes", type=int, default=10080, help="Analytics window, up to seven days"
    )
    p.add_argument("--end", help="Exclusive UTC end YYYY-MM-DDTHH:MMZ (analytics only)")
    p.add_argument(
        "--portfolio",
        action="store_true",
        help="Include service inventory and traffic by hostname across owned zones",
    )
    p.add_argument(
        "--host",
        help="Optional owned hostname for path breakdown, last 24h of window at most",
    )
    p.add_argument(
        "--expect-idle", action="append", metavar="SCRIPT",
        help="Flag observed activity for an exact Worker name (repeatable)",
    )
    args = p.parse_args()
    if any(not name.strip() for name in args.expect_idle or []):
        p.error("Expected a non-empty Worker name")
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    end = (
        datetime.strptime(args.end, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
        if args.end
        else now - timedelta(minutes=5)
    )
    if end > now or not 1 <= args.minutes <= 10080:
        p.error("Choose a completed window of 1 to 10080 minutes")
    start = end - timedelta(minutes=args.minutes)
    env = os.environ
    account = env["CLOUDFLARE_ACCOUNT_ID"]
    if not re.fullmatch("[0-9a-f]{32}", account):
        p.error("Check CLOUDFLARE_ACCOUNT_ID")
    headers = (
        {"Authorization": "Bearer " + env["CLOUDFLARE_API_TOKEN"]}
        if args.auth == "token"
        else {
            "X-Auth-Key": env["CLOUDFLARE_API_KEY"],
            "X-Auth-Email": env["CLOUDFLARE_API_EMAIL"],
        }
    )
    if (
        any(
            not v.strip() or not v.isascii() or not v.isprintable()
            for v in headers.values()
        )
        or headers.get("Authorization") == "Bearer "
    ):
        p.error("Check the selected credential environment variables")
    base = "accounts/" + account
    gaps = {}

    def read(path, query=None):
        data = json.dumps({"query": query}).encode() if query else None
        req = Request(
            "https://api.cloudflare.com/client/v4/" + path,
            data,
            headers={**headers, "Content-Type": "application/json"},
        )
        with build_opener(NoRedirect).open(req, timeout=35) as response:
            payload = json.load(response)
        if payload.get("errors") or payload.get("success") is False:
            raise RuntimeError(
                "Cloudflare rejected query. Check grants, fields and time range."
            )
        if query:
            return payload["data"]["viewer"]
        result = payload["result"]
        info = payload.get("result_info") or {}
        size = (
            len(result.get("buckets", [])) if isinstance(result, dict) else len(result)
        )
        if isinstance(result, list) or "buckets" in result:
            if (info.get("total_count") or 0) > size or (
                info.get("total_pages") or 1
            ) > 1:
                gaps[path.split("?")[0].split("/")[-1]] = "First page only"
        return result

    def api(path):
        return read(base + "/" + path)

    def attempt(name, fn):
        try:
            return fn()
        except HTTPError as exc:
            gaps[name] = "HTTP " + str(exc.code)
        except Exception as exc:
            gaps[name] = type(exc).__name__ + (
                ": " + str(exc) if isinstance(exc, RuntimeError) else ""
            )
        return None

    identity = read(base)
    if identity["name"] != args.account or identity["id"] != account:
        p.error("Account mismatch. No billing or analytics queries sent.")

    def metrics(table, dimensions, fields, since=start, zone=None, extra="", order=""):
        scope, tag, target = (
            ("zones", "zoneTag", zone) if zone else ("accounts", "accountTag", account)
        )
        q = (
            "{viewer{"
            + scope
            + "(filter:{"
            + tag
            + ':"'
            + target
            + '"}){x:'
            + table
            + "(limit:10000,"
            + order
            + 'filter:{datetime_geq:"'
            + stamp(since)
            + '",datetime_lt:"'
            + stamp(end)
            + '"'
            + extra
            + "}){dimensions{"
            + dimensions
            + "} "
            + fields
            + "}}}}"
        )
        rows = read("graphql", q)[scope][0]["x"]
        if len(rows) >= 10000:
            gaps[table] = "At row limit. Narrow the window."
        return rows

    zones = []
    if args.host or args.portfolio:
        zones = (
            attempt("zones", lambda: read("zones?per_page=50&account.id=" + account))
            or []
        )

    def routes():
        host = args.host.lower()
        owned = [
            z
            for z in zones
            if z["account"]["id"] == account
            and (host == z["name"] or host.endswith("." + z["name"]))
        ]
        if not owned or not re.fullmatch("[a-z0-9.-]+", host):
            raise RuntimeError("No matching account zone")
        zone = max(owned, key=lambda z: len(z["name"]))
        since = max(start, end - timedelta(days=1))
        rows = metrics(
            "httpRequestsAdaptiveGroups",
            "clientRequestPath edgeResponseStatus cacheStatus verifiedBotCategory",
            "count",
            since,
            zone["id"],
            ',requestSource:"eyeball",clientRequestHTTPHost:"' + host + '"',
            "orderBy:[count_DESC],",
        )
        return {"host": host, "start": stamp(since), "top_groups": rows[:100]}

    jobs = {
        "subscriptions": lambda: api("subscriptions"),
        "policies": lambda: api("billing/spend-policies"),
        "invoices": lambda: api("billing/history?per_page=12"),
        "scripts": lambda: sorted(i["id"] for i in api("workers/scripts")),
        "domains": lambda: {
            i["hostname"]: i["service"] for i in api("workers/domains")
        },
        "databases": lambda: {
            i["uuid"]: i["name"] for i in api("d1/database?per_page=100")
        },
        "workers": lambda: workers(
            metrics(
                "workersInvocationsAdaptive",
                "scriptName eventType",
                "sum{requests errors cpuTimeUs}",
            )
        ),
        "d1": lambda: metrics(
            "d1AnalyticsAdaptiveGroups",
            "databaseId",
            "sum{rowsRead rowsWritten readQueries writeQueries}",
        ),
        "r2": lambda: metrics(
            "r2OperationsAdaptiveGroups", "bucketName actionType", "sum{requests}"
        ),
        "r2_peak": lambda: metrics(
            "r2StorageAdaptiveGroups",
            "bucketName storageClass",
            "max{metadataSize payloadSize objectCount}",
        ),
        "ai": lambda: metrics(
            "aiInferenceAdaptiveGroups", "modelId date", "sum{totalNeurons}"
        ),
        "queues": lambda: metrics(
            "queueMessageOperationsAdaptiveGroups",
            "actionType outcome",
            "sum{billableOperations}",
        ),
    }
    if args.portfolio:
        jobs.update(
            {
                "pages": lambda: [i["name"] for i in api("pages/projects")],
                "buckets": lambda: [
                    i["name"] for i in api("r2/buckets?per_page=100")["buckets"]
                ],
                "kv": lambda: [
                    i["title"] for i in api("storage/kv/namespaces?per_page=100")
                ],
                "durable_objects": lambda: [
                    i["name"] for i in api("workers/durable_objects/namespaces")
                ],
                "queue_names": lambda: [i["queue_name"] for i in api("queues")],
            }
        )
        for z in zones:
            if z["account"]["id"] == account:
                jobs["zone:" + z["name"]] = lambda zone=z: metrics(
                    "httpRequestsAdaptiveGroups",
                    "clientRequestHTTPHost verifiedBotCategory",
                    "count",
                    max(start, end - timedelta(days=1)),
                    zone["id"],
                    ',requestSource:"eyeball"',
                )
    if args.host:
        jobs["routes"] = routes
    with ThreadPoolExecutor(4) as pool:
        results = dict(zip(jobs, pool.map(lambda k: attempt(k, jobs[k]), jobs)))
    subs = results.pop("subscriptions")
    policies = results.pop("policies")
    invoices = results.pop("invoices")
    if subs is not None:
        results["subscriptions"] = [
            dict(
                plan=i["rate_plan"]["public_name"],
                currency=i["rate_plan"]["currency"],
                price=i["price"],
                period_start=i.get("current_period_start"),
                period_end=i.get("current_period_end"),
            )
            for i in subs
        ]
    if policies is not None:
        results["policies"] = [
            {
                k: i.get(k)
                for k in (
                    "product_id",
                    "enabled",
                    "action",
                    "threshold_cents",
                    "current_state",
                )
            }
            for i in policies
        ]
    if invoices is not None:
        results["recent_history"] = [
            {
                k: i.get(k)
                for k in ("occurred_at", "type", "amount", "currency", "status")
            }
            for i in invoices
        ]
    periods = {
        i["current_period_start"]
        for i in subs or []
        if i.get("current_period_start")
        and (i.get("current_period_end") or "")
        > stamp(now)
        >= i["current_period_start"]
    }
    periods.update(
        i["current_state"]["billing_period_start"]
        for i in policies or []
        if (i.get("current_state") or {}).get("billing_period_start")
    )
    if len(periods) == 1:
        cycle = periods.pop()
        results["billing_start"] = cycle
        results["usage"] = attempt(
            "usage",
            lambda: products(
                api("billable-usage?from=" + cycle[:10] + "&to=" + stamp(now)[:10]),
                cycle,
                account,
            ),
        )
    else:
        gaps["usage"] = "Missing or conflicting billing periods. Check dashboard."
    for row in results.get("d1") or []:
        dim = row["dimensions"]
        dim["database"] = (results.get("databases") or {}).get(
            dim["databaseId"], "unmapped"
        )
    report = dict(
        account=args.account,
        as_of=stamp(now),
        analytics_start=stamp(start),
        analytics_end=stamp(end),
        gaps=gaps,
        **results,
    )
    if args.expect_idle:
        report["idle_checks"] = idle_checks(report, args.expect_idle)
    print(summary(report) if args.summary else json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        main()
    except KeyError as err:
        sys.exit("Missing environment variable or API field: " + str(err))
    except HTTPError as err:
        sys.exit("Account read failed: HTTP " + str(err.code))
    except (URLError, TimeoutError, ValueError, RuntimeError):
        sys.exit("Check UTC window, account access, connection and API response.")
