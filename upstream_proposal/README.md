# Binance Vision loader proposal

The candidate reads downloaded hourly Binance ZIPs and aligns three observable price
series with funding settlements. Spot archives can use microsecond timestamps and
futures files can include CSV headers. The caller supplies the applicable funding
schedule so missing payments cannot silently turn into zero funding.

Run the synthetic tests from the private project root.

```bash
python -m unittest -v upstream_proposal.test_binance_vision
```

This directory is an offline contribution candidate. It has not been submitted to
Fractal. The upstream repository requires a dependency-graph check before editing
and preparing commits. Automated review rejected that check because repository
source or derived metadata could be transmitted to a third-party service.
