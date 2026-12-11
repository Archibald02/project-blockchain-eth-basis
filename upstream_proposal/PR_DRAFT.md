# Add an offline hourly Binance Vision reader

Binance Vision stores spot opens, perpetual trade opens, mark opens and settled funding in separate archives. This standalone reader joins the downloaded ZIPs by UTC hour. It validates a caller-supplied funding schedule so a missing published payment raises an error.

The reader accepts spot epoch microseconds and futures epoch milliseconds, rejects overlapping timestamps or incomplete price coverage, and performs no remote requests. The proposal adds a callable under a new module and can target the upstream `dev` branch after its repository checks.

## Test plan

- [x] Six local synthetic tests for feed alignment, missing prices or funding, overlaps, bar timing and time zones.
- [ ] Run the upstream dependency-graph check and CI.
- [ ] Submit against `dev` and obtain maintainer review.
