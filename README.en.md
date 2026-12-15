# QuantRivals

[中文说明](README.md) · [MIT](LICENSE)

QuantRivals is a local paper-trading workbench. The default U.S. research view covers 12 stocks across nine sectors and two ETF proxies. Five separate USD accounts compare a rule-based evidence review, a price/volume model, an equal allocation and buy-and-hold positions in SPY and QQQ. A-share simulations run independently in CNY.

![U.S. research with synthetic candles and an example USD account](docs/images/us-workbench.png)

The U.S. model freezes target shares before the next regular open. Orders expire if it cannot verify opening prices within the first 30 minutes. Quarterly earnings, news headlines and Treasury yields can reduce the baseline risk budget in forward testing. The 240-session historical comparison uses price and volume only. See the [U.S. model and data notes](docs/美股行情.md).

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

Select **60 分 K** to view hourly candles. The U.S. chart checks for updates about once per minute and uses New York time. The [A-share workbench](http://127.0.0.1:8787/?view=workbench) checks the selected symbol about every five seconds during market hours and uses Beijing time. The current candle is provisional and the feed can lag. Chart requests do not trigger simulated fills.

Each engine records plans separately from fills. The U.S. simulation trades whole shares with settled cash and assumes 5 basis points of friction per side. Its market calendar covers 2025–2028. Neither engine fully models execution, corporate actions or taxes. Data can be delayed. Use the results for research only. The MIT license covers the code. Third-party market data is subject to its providers' terms.

## Offline tests

```sh
python -B -m unittest discover -s tests -v
```

The tests use synthetic prices and isolated ledgers. Contributions are welcome, especially small reproducible examples of missing data, date boundaries and chart rendering issues.
