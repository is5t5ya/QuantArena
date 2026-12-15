# QuantRivals

[中文说明](README.md) · [MIT](LICENSE)

QuantRivals is a local paper-trading workbench for mainland Chinese A-share main-board stocks. Inspect intraday prices, moving averages and candlesticks, then compare a local model's order history with your own simulated trades. Each account has a separate ledger.

![Watchlist and daily candlestick chart with synthetic data](docs/images/workbench.png)

The screenshot uses synthetic data. The interface is in Chinese. The original agent is a rolling ridge regression model with six price and volume features. No brokerage credentials are needed.

The [local arena](http://127.0.0.1:8787/?view=arena) compares ridge regression, independent voting, a rule-based challenge round and an equal-budget benchmark. It separates historical simulations from four forward paper accounts. Optional Codex reviews use anonymized derived metrics and cannot place orders or change allocations. See the [method and source notes](docs/Agent竞技场.md).

## Start locally

Use Python 3.12 or later. The app needs no third-party Python packages. The quote feeds require a network connection.

```sh
git clone https://github.com/is5t5ya/QuantRivals.git
cd QuantRivals
python -B main.py
```

Open [the dashboard](http://127.0.0.1:8787/). On Windows you can also double-click `launch.pyw`. Keep the service running to capture intraday observations. Use `--home` to choose a local data directory. A normal clone uses `.local/`. A folder named `repo` uses its parent directory by default.

Select **60 分 K** to view hourly candles. During market hours the visible dashboard checks the selected symbol roughly every five seconds. Each candle is labeled by its scheduled end in Beijing time. The current candle is provisional and the feed can lag. These extra chart quotes do not trigger simulated fills.

The engine records its plans separately from fills. It only simulates whole orders using fresh quotes during the modeled continuous trading windows. It does not simulate queue priority, slippage, complete fee schedules, dividends or a full holiday calendar. Data can be delayed. Use the results for research only. The MIT license covers the code. Third-party market data is subject to its providers' terms.

## Offline tests

```sh
python -B -m unittest discover -s tests -v
```

The tests use synthetic prices and isolated ledgers. Contributions are welcome, especially small reproducible examples of missing data, date boundaries and chart rendering issues.
