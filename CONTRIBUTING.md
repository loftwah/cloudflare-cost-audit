# Contributing

For a bug report, include your Python version, the command with invented account and host names, the dataset that failed and the HTTP status. A small synthetic example helps more than a screenshot of a bill.

Run the offline tests from the repository root.

```sh
python3 -m unittest discover -s tests -v
python3 skills/cloudflare-cost-audit/scripts/audit.py --help
```

Keep the collector read-only and compatible with the Python standard library. Cover changes to units, billing periods and permissions with synthetic tests. For pricing changes, link the applicable Cloudflare plan and show the arithmetic for one example. Check that the skill instructions and the CLI still agree.

Never add real account data to fixtures. Use the [security reporting process](SECURITY.md) for vulnerabilities.
