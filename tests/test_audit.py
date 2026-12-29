import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills/cloudflare-cost-audit/scripts")
)
import audit

ACCOUNT = "a" * 32
ENV = {"CLOUDFLARE_ACCOUNT_ID": ACCOUNT, "CLOUDFLARE_API_TOKEN": "fixture-only"}


class Accounting(unittest.TestCase):
    def setUp(self):
        self.item = dict(
            BillingPeriodStart="current",
            BillingAccountId=ACCOUNT,
            BillingCurrency="USD",
            ServiceName="Storage",
            BilledCost="0.1",
            ChargePeriodEnd="2026-01-03",
        )

    def test_only_selected_cycle_and_latest_coverage(self):
        report = audit.products(
            [
                self.item,
                dict(self.item, BillingPeriodStart="older", BilledCost=35),
                dict(self.item, BilledCost="0.2", ChargePeriodEnd="2026-01-02"),
            ],
            "current",
            ACCOUNT,
        )
        self.assertEqual(report["posted_usage_usd"], "0.3")
        self.assertEqual(report["products"][0]["through_exclusive"], "2026-01-03")

    def test_incompatible_or_missing_data(self):
        for rows in [
            [],
            [dict(self.item, BillingAccountId="another")],
            [dict(self.item, BillingCurrency="EUR")],
        ]:
            with self.assertRaises(ValueError):
                audit.products(rows, "current", ACCOUNT)

    def test_worker_units_and_sorting(self):
        def sample(count, micros):
            return {
                "dimensions": {"eventType": "fetch"},
                "sum": dict(requests=count, cpuTimeUs=micros, errors=0),
            }

        high, low = audit.workers([sample(0, 0), sample(1_000_000, 1_000_000_000)])
        self.assertEqual(high["standard_usd_before_allowances"], 0.32)
        self.assertEqual(high["mean_ms"], 1)
        self.assertIsNone(low["mean_ms"])


class OfflineCLI(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.name = "Example Account"

    def open(self, request, timeout):
        self.requests.append(request)
        url = request.full_url
        if url.endswith("/" + ACCOUNT):
            result = {"id": ACCOUNT, "name": self.name}
        elif url.endswith("/subscriptions"):
            raise HTTPError(url, 403, "denied", {}, None)
        elif url.endswith("/graphql"):
            return io.BytesIO(b'{"data":{"viewer":{"accounts":[{"x":[]}]}}}')
        elif url.endswith("/workers/scripts"):
            result = [{"id": "sample"}]
        else:
            result = []
        return io.BytesIO(json.dumps({"success": True, "result": result}).encode())

    def run_cli(self, *extra):
        output = io.StringIO()
        with (
            patch.dict(os.environ, ENV, clear=True),
            patch.object(
                sys, "argv", ["audit.py", "--account", "Example Account", *extra]
            ),
            patch.object(audit, "build_opener", return_value=self),
            redirect_stdout(output),
            redirect_stderr(io.StringIO()),
        ):
            audit.main()
        return output.getvalue()

    def test_partial_permissions_and_read_only_transport(self):
        raw = self.run_cli()
        report = json.loads(raw)
        self.assertEqual(report["gaps"]["subscriptions"], "HTTP 403")
        self.assertIn("usage", report["gaps"])
        self.assertEqual(report["scripts"], ["sample"])
        self.assertNotIn(ENV["CLOUDFLARE_API_TOKEN"], raw)
        for req in self.requests:
            self.assertEqual(req.host, "api.cloudflare.com")
            if req.get_method() == "POST":
                self.assertEqual(req.selector, "/client/v4/graphql")
                self.assertTrue(json.loads(req.data)["query"].startswith("{viewer{"))
            else:
                self.assertEqual(req.get_method(), "GET")

    def test_account_mismatch_stops_before_metrics(self):
        self.name = "Different"
        with self.assertRaises(SystemExit):
            self.run_cli()
        self.assertEqual(len(self.requests), 1)

    def test_unknown_host_never_queried(self):
        report = json.loads(self.run_cli("--host", "unknown.example"))
        self.assertIn("routes", report["gaps"])
        self.assertFalse(
            any(b"unknown.example" in (req.data or b"") for req in self.requests)
        )

    def test_idle_checks_distinguish_unknown_names_and_empty_windows(self):
        result = json.loads(self.run_cli("--expect-idle", "sample", "--expect-idle", "old"))
        self.assertEqual([c["status"] for c in result["idle_checks"]],
                         ["no_activity_observed", "unverified_name"])
        self.assertFalse(any(b"old" in (req.data or b"") for req in self.requests))

    def test_idle_checks_keep_partial_evidence(self):
        report = {"workers": None, "scripts": ["sample"], "gaps": {"workers": "HTTP 403"}}
        self.assertEqual(audit.idle_checks(report, ["sample"])[0]["status"], "unknown")
        report.update(workers=[], gaps={"workersInvocationsAdaptive": "At row limit"})
        self.assertEqual(audit.idle_checks(report, ["sample"])[0]["status"], "unknown")

    def test_idle_summary_includes_quiet_cron_outside_top_ten(self):
        def event(name, kind, count):
            return dict(scriptName=name, eventType=kind, requests=count, errors=0,
                        mean_ms=1, cpu_ms=count, standard_usd_before_allowances=0)
        rows = [event("sample-preview", "fetch", 40)] * 10 + [
            event("sample", "cron", 1), event("sample", "fetch", 2)]
        with patch.object(audit, "workers", return_value=rows):
            output = self.run_cli("--expect-idle", "sample", "--expect-idle", "sample", "--summary")
        self.assertEqual(output.count("Expected idle  sample  activity_detected"), 1)
        self.assertIn("cron  requests=1", output)
        self.assertIn("fetch  requests=2", output)

    def test_summary_preserves_gaps(self):
        output = self.run_cli("--summary")
        self.assertIn("unavailable", output)
        self.assertIn("HTTP 403", output)

    def test_invalid_window_stops_before_credentials(self):
        with self.assertRaises(SystemExit):
            self.run_cli("--minutes", "0")
        self.assertFalse(self.requests)

    def test_refuse_credential_redirects(self):
        self.assertIsNone(
            audit.NoRedirect().redirect_request(
                None, None, 302, "", {}, "https://example.org"
            )
        )


if __name__ == "__main__":
    unittest.main()
