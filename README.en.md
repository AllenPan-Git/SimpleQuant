<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-en-dark.png">
    <img src="docs/images/banner-en-light.png" alt="SimpleQuant" width="100%">
  </picture>
</p>

<p align="center"><a href="README.md">简体中文</a> · <b>English</b></p>

<p align="center">Desktop app for Windows / macOS / Linux · Backtrader engine · Open source under GPLv3</p>

SimpleQuant is a low-code quant backtesting tool for China A-shares, covering stocks, ETFs (including bond ETFs) and convertible bonds. You can go from data to strategy, backtest, parameter optimization and paper trading without writing code. If you prefer, you can also write Python strategies, run multi-factor selection (stocks or convertibles), build an allocation across asset classes from a risk assessment, or export strategies to JoinQuant, MyQuant (掘金) and QMT for cross-checking.

> **Disclaimer**: This software is for learning and research only and is not investment advice. Backtest and paper-trading results do not guarantee future returns; any live trading based on them is at your own risk.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/backtest-en-dark.png">
  <img src="docs/images/backtest-en.png" alt="Backtest report">
</picture>

## Interface

The sidebar groups the app by purpose (the default interface since 3.0):

| Group | Items |
|---|---|
| | **Today**: continue your last work, today's paper trading, start something new |
| Research | **Timing strategies** (workbench), **Stock selection**, **Asset allocation**, **Factor lab** |
| Tracking | **Paper trading** |
| Reference | **Data** (market data, selection data, convertible bonds, interest rates), **Tools** (stock overview, holdings check) |

Timing strategies and stock selection each work on one page: settings, the backtest report and validation sit together, and the four-step progress at the top (01 Setup — 02 Backtest — 03 Validation — 04 Paper trading) shows how far the current strategy has got and suggests the next step; click a step to go there. When a backtest needs data that is missing, the notice offers a Download button and shows progress in place.

<img src="docs/images/home-en.png" alt="Home">

### Data
Download into a local library with one click: AKShare daily bars (Eastmoney, with ETFs and stocks falling back to Sina when Eastmoney is unreachable; backtest reports state the data source), BaoStock 5–60 minute bars and stock daily bars (with PE, PB, PS and turnover), and local TDX (通达信) 1/5-minute bars. AKShare downloads of common broad-index ETFs / indices such as the CSI 300 and CSI 500 include the tracked index's P/E and P/B (updated monthly) for valuation percentile conditions. You can also import CSV files (bars, or snapshot/tick data with a `last` column, resampled to N-second/N-minute bars). ChinaBond yield curves (10-year government yield, term spread, credit spread) can be downloaded for use in timing rules.

### Timing strategies: writing
Write the strategy in the workbench's settings area, in one of four ways:
- **Templates**: buy & hold, moving-average cross, RSI, Bollinger bands, momentum rotation (e.g. stocks vs. bonds), fixed-weight rebalancing (e.g. 60/40), dollar-cost averaging, valuation-based DCA and more — just tune the parameters.
- **Rule builder**: combine indicators such as MA, EMA, MACD, RSI, KDJ, Bollinger bands, ATR, volume ratio, valuation and valuation percentiles, rates and credit spreads, the equity risk premium, and position return with crosses above/below and comparisons; stop-losses supported. **Trade pacing**: require a condition to hold for N bars in a row (filters out one- or two-day false breakouts), block new buys for N bars after a sell, or scale in (split the position into parts and add one after a set rise / fall or when the buy conditions are met again).
- **Describe it in words (AI)**: e.g. "buy when MACD crosses up and RSI is below 70; sell on a cross down or an 8% loss". A large language model turns this into rules (rules only, never code) and lists anything it cannot express. A condition breakdown marks each condition as a "state" (> / <, checked on every bar) or an "event" (crosses above / below, true only on the day of the cross), and warns when the wording and the rule disagree or when the same description produces a different rule than last time.
- **Write Python**: write a strategy class; board lots, T+1 and trading costs still apply, and its parameters can be optimized.

### Timing strategies: backtest
Multiple assets (capital split equally), custom date range and costs, and a choice of dividend handling (reinvest, or cash dividends with dividend tax). The report opens with a plain-language summary, followed by return, CAGR, Sharpe, drawdown, win rate and profit factor, plus the equity curve, trades on the price chart, P&L per trade and the full fill list; the native Backtrader chart is also available. The report also includes a **credibility assessment**: whether there are enough trades, whether returns are concentrated in a few trades, a bootstrap range of returns, what share of random trades with the same count and holding periods the strategy beats (timing skill versus simply riding the market), and whether positions still open at the end carry a large unrealized loss. With a language model configured, AI can explain the results: it compares the annualized return with the risk-free rate, rates Sharpe and Calmar against common yardsticks, and points out how much excess return comes from a falling benchmark; it also looks at the trades, noting when returns rest on a few of them or when positions still open at the end carry a large unrealized loss.

You can add **periodic contributions** (monthly / weekly, i.e. dollar-cost averaging): returns are measured against the total invested with a money-weighted annual return (XIRR), the benchmark buys and holds with the same amounts on the same dates, and drawdown uses the unit value with contributions removed (see "Dollar-cost averaging" below).

A-share rules: 100-share board lots (sized at the real share price, since adjusted data carries the unadjusted price; the fill list shows real share counts and prices), T+1 by product type (stocks and domestic equity ETFs are T+1; bond, money-market, gold, commodity and cross-border ETFs and convertibles are T+0, detected from the code and name), stamp duty on sells, minimum commission and slippage. Signals form at a bar's close and fill at the next bar's open.

### Timing strategies: validation
The workbench's Validation tab lists each check and its status: the credibility assessment, random-timing comparison and rebalance-day test (done automatically with the backtest), plus parameter and walk-forward optimization. Parameter optimization runs a grid search over any numeric parameter (up to 3 parameters and 500 combinations, run in parallel), with a heatmap of how results vary; the earlier part of the data picks parameters and the later part checks them out of sample, with overfitting warnings (too many combinations tested, most combinations losing money, markedly weaker out-of-sample results); "Best parameters, year by year" shows where the best parameters rank among all combinations in each calendar year, with a warning when they miss the top half in most years. Walk-forward optimization stitches together a fully out-of-sample equity curve.

<img src="docs/images/optimize-en.png" alt="Optimization">

### Paper trading
Open a simulated account for any saved strategy — no brokerage account needed. After each trading day's close it updates data, advances the account with **the same code as the backtest**, and lists the trades for the next open. A scheduled task (Windows Task Scheduler, macOS launchd or a Linux systemd timer) can run it automatically; the home page warns if no schedule is set, the last run failed or the data has not been updated for several days.

<img src="docs/images/paper-en.png" alt="Paper trading">

### Multi-factor stock selection
Using free BaoStock data, score the **historical constituents** of the CSI 300 and CSI 500 by value, momentum, low volatility, quality, growth and other factors, and rebalance on a schedule; or pick from **all convertible bonds** (including delisted ones) by double-low, premium and other factors. Includes factor research (Rank IC, quantile backtests, factor correlation), industry/size neutralization, IC/ICIR weighting, machine-learning factor combination, custom factors and walk-forward optimization; **AI factor mining** has the AI propose factors round after round, evaluates them on a mining period only, then tests the accepted ones once on a held-out period and compares them with existing factors; describe a selection idea in one sentence and refine the current settings step by step (AI); factor research, custom factors and AI factor mining are gathered in the Factor lab, which shares the universe and prepared data with the Stock selection page, and a tested factor can be added to the selection backtest with one click; selection strategies can be paper traded as well.

<img src="docs/images/selection-en.png" alt="Stock selection">

<img src="docs/images/selection-cb-en.png" alt="Convertible-bond selection">

<img src="docs/images/mining-en.png" alt="AI factor mining">

### Asset allocation
A risk assessment modelled on broker suitability questionnaires (C1 conservative to C5 aggressive, with a maximum tolerable drawdown) leads to a reference allocation across cash, Treasury ETFs, broad-market ETFs, a gold ETF and your own timing or selection strategies: the risk level sets the class mix, risk parity splits weight within each class, and if the portfolio's historical drawdown exceeds the tolerance, weight moves to defensive assets automatically. Portfolio backtests support several rebalancing rules and show each component's return and risk contribution and the correlations; weights can be edited and re-tested. Once you settle on an allocation, open a **portfolio paper account** with its current weights and rebalancing rule in one click; it advances with the other paper accounts every trading day and lists the rebalancing trades for the next open when they fall due.

<img src="docs/images/allocation-en.png" alt="Asset allocation">

<img src="docs/images/paper-portfolio-en.png" alt="Portfolio paper account">

### Export
- **Python script**: runs on its own, with fills identical to the SimpleQuant backtest.
- **JoinQuant / MyQuant / QMT**: strategy files (timing and selection) ready to import into each platform, for cross-checking results elsewhere.

The interface is available in **Chinese and English**, with light and dark themes.

## Installation

SimpleQuant runs on Windows 10 / 11 (64-bit), macOS 11 or later (Apple silicon) and Linux (x86_64). Direct downloads are available at [**simplequant.org/#download**](https://simplequant.org/#download) (hosted on Cloudflare R2), or from this repository's **Releases** page:

| System | File |
|---|---|
| Windows | `SimpleQuant-<version>-Setup.exe` |
| macOS (Apple silicon: M1 and later) | `SimpleQuant-<version>-macos-arm64.dmg` |
| Linux | `SimpleQuant-<version>-linux-x86_64.tar.gz` |

Intel Macs are supported up to [0.2.5](https://github.com/AllenPan-Git/SimpleQuant/releases/tag/v0.2.5); installed copies keep working, but later versions are not built for them.

After installing, download the data you need on the "01 Data" page (AKShare and BaoStock are free).

### Windows
1. Run the installer. SimpleQuant installs to `%LOCALAPPDATA%\Programs\SimpleQuant` without administrator rights and adds a Start menu shortcut (desktop shortcut optional).
2. On first launch, Windows SmartScreen may say "Windows protected your PC": click "More info → Run anyway".

### macOS
1. Open the dmg and drag SimpleQuant into the Applications folder.
2. The app is not notarized by Apple (notarization requires a paid developer account), so macOS blocks it on first launch. Allow it once, either way:
   - open System Settings → Privacy & Security, find the message about SimpleQuant near the bottom and click "Open Anyway"; or
   - run `xattr -dr com.apple.quarantine /Applications/SimpleQuant.app` in Terminal (also use this if macOS says the app "is damaged").
3. If you prefer not to run an unnotarized app, run from source instead (see below); it is just as simple.

### Linux
1. Extract and run: `tar -xzf SimpleQuant-<version>-linux-x86_64.tar.gz`, then `SimpleQuant/SimpleQuant`. Extract it somewhere in your home folder: automatic updates need write access to the program folder.
2. The Qt components for the window are included. If a minimal distribution reports missing system libraries, on Debian / Ubuntu install `sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libegl1`.

### Notes
- **Automatic updates** (Windows from 0.1.1; macOS and Linux from their first release): after startup SimpleQuant checks for updates in the background (preferring Cloudflare R2, with automatic fallback to GitHub Releases) and usually downloads only the files that changed. When the download is ready it asks you to restart; the files are replaced and the app reopens. If the full package is needed (over 30 MB) it asks first. Updates are verified by signature and SHA256, and a failed replacement keeps the previous version. Check manually or turn off automatic checks on the Settings page; if automatic updates fail, download the new version from the website or Releases. Windows 0.1.0 needs one manual install of a newer version.
- **Data folder** (market data, stock data, paper accounts, saved strategies, AI settings): `%LOCALAPPDATA%\SimpleQuant` on Windows, `~/Library/Application Support/SimpleQuant` on macOS, `~/.local/share/SimpleQuant` on Linux (under `XDG_DATA_HOME` if set). Upgrading and uninstalling leave it untouched. It can be moved to another drive under Settings → Data location (copied, then used after a restart; the old copy is deleted automatically). The error log is `logs/app.log` in the data folder.
- **Daily paper-trading runs**: set them up with one click on the Paper Trading page. Windows uses Task Scheduler, macOS launchd, Linux a systemd user timer (crontab when systemd is not available).
- **Command line**: `SimpleQuant --paper` advances all paper accounts without opening the window (the scheduled run uses this); `SimpleQuant --run-script picks.py` runs an exported selection script. On macOS the executable is `/Applications/SimpleQuant.app/Contents/MacOS/SimpleQuant`.
- The installed version does not include LiteLLM; for AI features use Claude, OpenAI or an OpenAI-compatible service (DeepSeek, Qwen, Kimi, Zhipu, Gemini, local Ollama, etc.).

### Run from source
Requires Python 3.10 or later (developed and tested on 3.14).
- **Windows**: double-click `start.bat`. The first run creates a virtual environment and installs dependencies, then opens the desktop window.
- **macOS / Linux**: in a terminal, go to the project folder and run `sh start.sh`; the first run sets everything up the same way.
  - The Python that ships with macOS is too old; install one from [python.org](https://www.python.org/downloads/) or Homebrew (`brew install python`).
  - On Linux the desktop window uses the system's GTK WebKit. On Debian / Ubuntu install `sudo apt install python3-venv python3-gi gir1.2-webkit2-4.1` (`start.sh` detects it and lets the virtual environment use it). Without it, SimpleQuant opens in your browser instead.
- Or manually: `python -m venv .venv`, install dependencies with `pip install -r requirements.txt -c constraints.txt`, run `python main.py` (add `--browser` to open in a browser).
- Dependency versions: `constraints.txt` lists the tested versions (applies to Python 3.12 and later). The start scripts install them and reinstall automatically when the dependency files change; `requirements.txt` only sets minimum versions.
- LiteLLM is optional: `pip install litellm -c constraints.txt`.
- The source version keeps its data in `data_cache`, `user_strategies` and `user_factors` inside the project folder, separate from the installed version.

### Build
PyInstaller cannot cross-compile, so each system's version is built on that system. Output goes to `dist/windows`, `dist/macos` and `dist/linux`.
1. Install the build tools: `pip install pyinstaller pillow`. The Windows installer also needs [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install JRSoftware.InnoSetup`); Linux also needs `pip install "pywebview[qt]"` (the packaged app's window uses the bundled Qt).
2. Set the version `__version__` in `simplequant/__init__.py`.
3. Windows: double-click `build.bat` to build `dist\windows\SimpleQuant\` and the installer `SimpleQuant-<version>-Setup.exe` (see `SimpleQuant.spec` and `installer/SimpleQuant.iss`). macOS / Linux: run `sh tools/build_unix.sh` to build the `.app` and `.dmg`, or the program folder and `.tar.gz`.
4. To publish a release, use `tools/release.py`. It builds the Windows version locally, writes the update manifest (SHA256 of every file, Ed25519-signed) and patch packages, tags the commit and uploads a draft GitHub release. The tag also triggers GitHub Actions (`.github/workflows/build.yml`), which tests, builds and uploads the macOS and Linux versions; `release.py` waits for them and signs their manifests. See the top of the file. The signing key stays on the publisher's machine; the app contains only the public key.
5. The icon `gui/static/icon.ico` is generated by `tools/make_icon.py`; the README banners and screenshots by `tools/readme_assets.py` (both need Microsoft Edge).

## Features in detail

<details>
<summary><b>Multi-factor stock selection</b></summary>

- **Data**: free BaoStock data. Index constituents are queried month by month (avoiding survivorship bias); each stock's unadjusted prices and adjustment factors are downloaded (returns use back-adjusted prices, board lots use actual prices), along with suspensions, ST status, price limits, PE/PB/PS and turnover. Parallel, resumable, incremental; the first CSI 300 download takes about 8–10 minutes and 80 MB. Data packs can be exported and imported (check the data source's terms before sharing).
- **Factors**: EP, BP, SP, 5/20/60-day returns, medium-term momentum (120 days, skipping the latest 20), 60-day volatility, 20-day turnover, Amihud illiquidity, and fundamentals such as ROE, gross margin, net margin, profit/revenue growth and market cap, plus risk factors: debt ratio, current ratio and operating cash flow / net profit (also usable as screens that exclude highly indebted stocks or profits without cash behind them). Daily MAD winsorization and z-scoring; multiple factors are combined by direction and weight.
- **Fundamentals**: BaoStock quarterly data, effective from the day after the first announcement; late filings for older periods never overwrite newer ones; data older than 15 months counts as missing. Risk data (balance sheet and cash flow ratios) is a separate download needing twice the requests of the financials; the debt ratio is derived from the equity multiplier because BaoStock's debt-ratio field was divided by an extra 100 from mid-2024 to the 2025 annual reports. AKShare's earnings tables are not used because their "latest announcement date" changes with later filings, which would leak future information.
- **Factor research**: Rank IC (mean, annualized ICIR, t-stat, share of IC > 0), quantile backtests (group equity, annual returns, long-short, monotonicity, top-group turnover), an overview of all factors and a correlation matrix.
- **Neutralization**: daily cross-sectional regression removes industry (CSRC classification) and/or size exposure before standardizing.
- **IC/ICIR weighting**: each factor's weight and direction come from its average Rank IC (or IC / std) over the past N trading days, using only ICs already fully realized at the time.
- **Machine-learning factor combination**: the chosen factors are features and the cross-sectional rank of future returns is the target; on every rebalance date a model is trained on a rolling window using only data known at the time, and its predictions pick the stocks. Choose ridge regression, k-nearest neighbors, random forest or gradient boosting (all implemented in numpy, no extra install, reproducible). The results compare out-of-sample IC of the model, ICIR weighting and each single factor, list factor importance, and the credibility check flags overfitting (training IC far above out-of-sample IC).
- **AI factor mining** (stock universes only): the range is split in time into a "mining period" and a held-out "test period" at the end (about 30% by default). Each round makes one language-model call that proposes a batch of factor code; the software computes Rank IC, t-statistics and correlation with existing / accepted factors on the mining period only and feeds the results back so the AI can refine them or change direction. Factors whose |t| reaches the minimum and that do not duplicate existing ones are accepted. Only after the last round are the accepted factors measured once on the test period, side by side with the best existing factors from the mining period and equal-weight composites of both. The credibility assessment shows how many factors were tried and the matching multiple-testing threshold (Bonferroni), and whether each accepted factor passes the threshold and held up in the test period. Code written by the AI runs automatically on this computer: it is strictly checked first (no imports, no file access, etc.) and recomputed on data cut off at earlier dates, and factors that use future data are rejected. The mining record (settings, every candidate's results and code, the model's notes per round) can be exported as Markdown, and accepted factors can be saved as custom factors with one click.
- **Selection backtest**: monthly, weekly or every N days, stocks are scored at the rebalance-day close and the top N are traded at the next open; dropped stocks are sold first, then new picks are bought in equal amounts. Suspended or limit-down stocks cannot be sold (retried daily) and suspended or limit-up stocks cannot be bought; the benchmark is the total return version of the corresponding index (dividends reinvested, matching how strategy returns are computed; from China Securities Index).
- **Dividends**: "reinvest" (back-adjusted) by default. "Cash dividends, taxed" pays cash on the ex-date, adds bonus shares, and deducts dividend tax on sale by holding period (≤1 month 20%, 1 month–1 year 10%, over 1 year exempt), matching JoinQuant and live trading. Special and interim dividends missing from BaoStock's dividend table are filled in from the exchange's ex-dividend reference prices.
- **Market conditions and drawdown stop**: market-exit and recovery conditions based on universe benchmark index technicals (SMA, MACD, etc.); "Drawdown stop" pauses new buying and liquidates positions when NAV drops from its peak by a specified threshold, resuming on the next scheduled rebalance after the benchmark index satisfies recovery conditions (default > 20-day SMA).
- Also: describing a selection in words (AI; tick "Modify the current settings" to make changes such as "add a low-volatility factor, hold 30 stocks" — only what you mention changes), AI explanation of selection backtest results, industry breakdown of each period's picks, and custom factors (write `def factor(p)` and preview coverage, IC and group returns, or describe one in words and let AI write the code for you to read before the trial run).
- **Stock overview** (Tools page, stocks only): enter a code or name to see P/E and P/B history with their percentile in local history, ROE and margins by year, dividends and yield by year, and risk indicators — facts only, no score. Click a period under Picks per period in selection results to see each pick's factor values that day (raw and standardized), then click a stock to open its overview.
- **Holdings check** (Tools page, stocks only): enter holdings one by one, paste a table from broker software or read a paper account to see concentration (effective number of holdings), industry mix, style (percentiles of market cap, P/E, P/B, dividend yield and ROE within a chosen universe), past-year correlations, and the return, volatility and drawdown had the holdings been kept over the past year (against the index) — facts only, no score.
</details>

<details>
<summary><b>Convertible-bond selection</b></summary>

- **Data**: Eastmoney (bond list including delisted bonds, terms, daily bond floor / conversion value / conversion price), Sina (daily bars), China Securities Index (CSI Convertible Bond Index as the benchmark). The first download covers about 1,000 bonds (about 40 MB, 6–10 minutes); later updates fetch only bonds still trading.
- **Factors**: double-low (price + conversion premium), price, conversion premium, premium over bond floor, conversion value, issue size, years to maturity, underlying-stock 20-day return and 60-day volatility, call-trigger days; price/volume factors (returns, momentum, volatility, Amihud) are shared with stocks. Over 2018–2026, double-low has a 20-day Rank IC of about −0.06 (t ≈ −3.3) with monotonic quintile returns.
- **Filters**: max price, minimum 20-day average turnover, minimum years to maturity, max conversion premium, max call-trigger days.
- **Trading rules**: lots of 10 bonds, T+0; ±20% price limits from 2022-08-01, +57.3% / −43.3% of par on the first day; convertibles trade at full price, and coupons are added after 20% tax as an adjustment factor.
- **Calls and maturity**: once a forced-redemption or maturity notice is published the bond is no longer selected and holdings are sold at the next open; bonds that stop trading unexpectedly (suspension, default, stock delisting) cannot be sold and stay at their last price, as in reality. Call warnings have no history, so "call-trigger days" approximates them: the number of the last 30 trading days with a conversion value of 130 or more (most bonds can be called after 15; about 97% of 2018–2026 call notices had reached 15 on the notice date). Use it as a factor or a filter to step aside before the notice.
- Industry neutralization uses the underlying stock's industry; size neutralization uses issue size. Factor research, backtests, walk-forward, paper trading, Python script export and natural-language selection all work; export to JoinQuant / MyQuant / QMT is not supported, and conversion, puts and reset plays are not simulated.
- Trading convertibles requires investor suitability (since 2022: 100k CNY average assets over the previous 20 trading days and 2 years of trading experience).
</details>

<details>
<summary><b>Asset allocation</b></summary>

- **Risk assessment**: 10 single-choice questions (age, income, share of assets to invest, income stability, experience, riskiest product held, horizon, objective, largest tolerable loss, reaction to a 20% fall). The total score's position between the minimum and maximum maps to C1-C5 in five equal bands; "no loss at all" caps the rating at C1 and a horizon under one year caps it at C2. The maximum tolerable drawdown has five bands: 3%, 10%, 20%, 35% and 50%.
- **Candidates**: cash (a fixed annual rate), buy-and-hold ETFs, a timing strategy on an asset, or a saved selection strategy. Built-in candidates are cash, a Treasury ETF (511010), a 10-year Treasury ETF (511260), CSI 300 and CSI 500 ETFs and a gold ETF (518880); missing data can be downloaded with one click. Each candidate's risk grade R1-R5 comes from its annualized volatility (2% / 6% / 15% / 25%) and maximum drawdown (3% / 10% / 20% / 35%) over the common period, taking the higher grade; the drawdown bands match C1-C5.
- **Reference allocation**: the risk level sets the shares of cash, bonds, equities and other assets (gold, convertibles, etc.), with missing classes redistributed proportionally; within each class, weights are inversely proportional to volatility (risk parity). Mean-variance optimization is not used because it is highly sensitive to errors in expected returns. If the portfolio's maximum drawdown over the common period exceeds the tolerance, 5% of the weight moves at a time from equities and other assets to bonds, then from bonds to cash, until the limit is met.
- **Portfolio backtest**: component daily returns are combined by weight, with monthly, quarterly, yearly, threshold (5 percentage points) or no rebalancing; each rebalance costs 0.05% of the traded amount. An equal-weight mix of all candidates serves as the reference. Results include CAGR, volatility, maximum drawdown, Sharpe, the portfolio risk grade, return and risk contributions, correlations, and notes on the length of the common period, whether the drawdown limit holds and whether the portfolio grade exceeds the risk tolerance.
- **Portfolio paper accounts**: opened below the portfolio backtest results; the weights, the rebalancing rule and the strategies of timing / selection components are stored with the account (later edits to strategies of the same name do not affect it). Each component advances exactly as in the backtest: cash accrues at its fixed rate, buy-and-hold ETFs follow forward-adjusted closes, and timing and selection components run the backtest code in a 1,000,000 sub-account whose positions and signals are scaled to the component's value. Combining and rebalancing use the same function as the portfolio backtest, and tests ensure day-by-day progress matches a single run and the portfolio backtest. When rebalancing falls due (the last trading day of a period, or drift beyond the threshold), each component's adjustment is computed at the close and executed at the next open; trades smaller than one lot after scaling are not listed. The Paper trading page shows target and actual component weights, underlying holdings, the equity curve (against an equal-weight mix of the components) and the rebalancing history.
- The drawdown limit and risk grades rely on historical data; future volatility and drawdowns may be larger. Results are for research only.
</details>

<details>
<summary><b>Backtest charts</b></summary>

- **Interactive strategy chart**: mirrors the native Backtrader chart but supports zoom, pan and linked hover: P&L per trade, price (with indicators and trades), volume and indicator panels share one time axis; quick ranges 1M/3M/6M/1Y/All; non-trading days removed. Rule strategies plot the indicator lines actually used by the rules, plus threshold reference lines.
- **Native Backtrader chart**: Backtrader's own matplotlib chart, with a selectable range and PNG download; it shares the backtest's setup, and tests ensure its fills match the backtest exactly.
</details>

<details>
<summary><b>Dollar-cost averaging</b></summary>

- **Contributions**: added before the open on the first trading day of each month / week; the initial capital counts as the first period. Supported in backtests, parameter optimization, walk-forward (with "Keep positions"), single-asset and selection paper accounts and exported Python scripts; paper trading reminds you to transfer the money the day before.
- **Dollar-cost averaging**: buys whole lots at the close on the day each contribution arrives, filled at the next open; split equally across assets, with amounts too small for a lot rolled over.
- **Valuation-based DCA**: scales each contribution by the P/E percentile over the past N years (default 5): 2x below 30%, 0.5x above 70% (0 pauses when expensive), 1x otherwise. Money held back is kept as a reserve and spent first when cheap; the reserve earns the set annual rate (default 2%, like a money market fund). Needs data with P/E: stock daily data, or ETFs / indexes downloaded with index valuation (updated monthly).
- **Metrics**: total return = final value ÷ total invested − 1; XIRR is the money-weighted annual return, accounting for when each amount was invested; time-weighted return, CAGR, Sharpe and max drawdown use the unit value with contributions removed, so new money does not hide losses.
- **Selection backtests**: new money waits as cash until the next rebalance open — dropped stocks are sold, new picks bought, and what is left tops up the stocks still held toward their target weight (never trimmed); it stays in cash during skipped months and market-exit periods. The benchmark buys and holds the universe index with the same amounts on the same dates.
- Not yet supported: selection walk-forward (computed as a lump sum), contributions in portfolio paper accounts, and export to JoinQuant / MyQuant / QMT.
</details>

<details>
<summary><b>Walk-forward optimization</b></summary>

- Splits the data into training/testing windows (rolling: fixed training length; anchored: growing from the earliest data). Each window picks parameters on its training period only and is tested on the period right after it, producing a fully out-of-sample equity curve compared with "original parameters throughout" and buy & hold.
- When parameters change: **carry positions over** (as if the new parameters had always been running) or **restart each segment** (start each segment flat and pass the capital on; more conservative).
- Reports out-of-sample return, CAGR, Sharpe, drawdown, walk-forward efficiency (WFE), a parameter-stability chart and per-window details. Works for timing and selection strategies.
</details>

<details>
<summary><b>Paper trading</b></summary>

- Each run: update data → replay the strategy from the start date with the backtest code → append new fills to the ledger (append-only) → orders placed on the last bar but not yet filled are the "signals" for the next open. Tests ensure day-by-day progress matches a single full backtest exactly.
- Uses only complete daily bars that "should have been published by now", so unfinished intraday bars are never used; missed trading days are caught up on the next run; the trading calendar includes holidays.
- Single-asset accounts can use cash dividends, with signal share counts based on actual prices; selection accounts follow the selection strategy's dividend setting.
- Signals and positions export to CSV for manual orders at a broker; you are warned if revised data makes the replay differ from the ledger.
- Scheduled task: Monday to Friday, 19:00 by default (BaoStock usually publishes the day's data by 18:40); the source version runs `paper_daily.bat` (`paper_daily.sh` on macOS / Linux), the installed version `SimpleQuant --paper`.
</details>

<details>
<summary><b>Exporting strategies</b></summary>

- **Timing → Python script**: a standalone `.py` (needs only `backtrader pandas akshare baostock`) with the data setup, strategy and costs; tests ensure every fill matches the SimpleQuant backtest.
- **Timing → JoinQuant / MyQuant / QMT**: embeds a platform-independent signal core, `simplequant/export/signal_core.py` (pure numpy, Python 3.6 compatible, indicators and warm-up checked item by item against Backtrader), plus a thin adapter per platform. Same timing as SimpleQuant: signals at the previous close, fills at the next open. Verified on JoinQuant: trade dates match SimpleQuant.
- **Selection → export**: a Python script (update data → backtest → save the latest picks to `picks.csv`; can be scheduled); "computed on the platform" versions for JoinQuant / MyQuant / QMT (the platform's own data, same algorithm) and "follow SimpleQuant's list" versions (each period's picks written into the file). Verified on JoinQuant: fills match one for one.
- JoinQuant and MyQuant backtests only need a free account; QMT requires a brokerage account. Not yet supported: valuation/turnover/rates factors in timing rules, minute bars, and convertible-bond selection (rates conditions and valuation percentiles on AKShare ETF / index data can't be exported as Python scripts either); for machine-learning selections, use "follow picks" when exporting to a platform.
</details>

<details>
<summary><b>Timing indicators</b></summary>

Price: close/open/high/low, N-day high/low; trend: MA, EMA, MACD, MA slope, BIAS, DMI/ADX, N-day return; oscillators: RSI, KDJ, CCI, Williams %R; volume: volume, average volume, volume ratio, OBV; volatility: Bollinger bands, ATR, return volatility; valuation/turnover: turnover, PE (TTM), PB, PS (TTM) (needs BaoStock stock daily bars), P/E and P/B percentiles (where the current valuation sits within the past N years, 0 = lowest, 100 = highest; BaoStock stock daily bars, or common broad-index ETFs / indices downloaded with AKShare); rates/credit: 10-year government yield, term spread (10Y − 1Y), credit spread (3Y AAA medium-term notes − 3Y government) from the ChinaBond curves, downloaded first (the Interest rates tab on the Data page, or in place when a rule needs them); equity risk premium (100 / P/E − 10Y government yield) and its percentile, which need P/E and rates data; position: position return (take-profit/stop-loss). KDJ and OBV follow the formulas used by Chinese trading software and are checked value by value against independent implementations.
</details>

<details>
<summary><b>About the data sources</b></summary>

- AKShare ETF and stock daily bars come from Eastmoney, with Sina as the fallback. Adjustment is always proportional (dividends reinvested, matching BaoStock and stock selection): stocks are raw prices × BaoStock adjustment factors (Sina's own factors on the fallback), and ETFs are rebuilt from raw prices and Sina cumulative dividends (with share splits handled). Eastmoney's own adjusted prices are additive (adjusted price = raw price + cumulative dividends since listing), which compresses daily percentage moves (to about two thirds of the real move for the dividend ETF 510880), so they are used only when the factors are unavailable (e.g. Beijing Stock Exchange stocks), and backtests and optimizations warn about it. Backtest reports state the data source under the title.
- ETF / index valuation comes from Legulegu, with month-end values plus the latest day only; re-download existing ETF / index data to get it.
- ETF / stock data downloaded before the switch to proportional adjustment is additive; backtests point this out, and re-downloading on the Data page updates it.
- BaoStock publishes the day's bars after the close (by 18:40 in our tests).
- Convertibles: Sina bars are unadjusted with volume in bonds; a few bonds lack bars for their first months (those days use Eastmoney closes for factors only and are not traded). Eastmoney's rating is the latest one, which would introduce look-ahead bias in backtests, so it is not offered as a filter.
- Rates: the ChinaBond curves can be queried about a year at a time; there is no corporate-bond curve, so the credit spread uses AAA medium-term notes. Curves are published in the evening, so daily strategies use the same day's value (fills happen at the next open) and minute strategies use the previous day's.
</details>

<details>
<summary><b>Project layout and extending</b></summary>

```
main.py                    entry point (desktop window / --browser / --paper / --run-script)
gui/                       UI (NiceGUI): app (routes), layout (sidebar), pages/, components, widgets, theme
ui/                        framework-independent parts: texts (UI strings), charts, shared (page logic)
simplequant/data/          data sources (akshare / baostock / tdx_local / csv), local library, cash-dividend prices
simplequant/engine/        backtest runner, A-share cost model, strategy base (lots / T+1 / dividends), metrics, optimization, walk-forward, credibility checks
simplequant/strategies/    templates, rule strategies, code strategies
simplequant/rules/         rule JSON schema, validation and descriptions
simplequant/stocks/        stock selection: downloads, panels, factors, research, selection backtest, machine-learning combination (ml), AI factor mining (mining), dividends, universe entry point
simplequant/bonds/          convertible-bond data and panels, rates and credit spreads
simplequant/paper/         paper trading: accounts, replay and ledger, allocation portfolio accounts, trading calendar, scheduled task, health checks
simplequant/allocation/    asset allocation: risk assessment, candidates and risk grades, reference allocation, portfolio backtest
simplequant/export/        export: Python scripts, JoinQuant / MyQuant / QMT
simplequant/llm/           LLM access: presets and config, Claude / OpenAI / LiteLLM adapters, natural language to rules, selections and factor code, factor-mining prompts
simplequant/update/        automatic updates: check and download, signed manifest verification, file replacement script
installer/                 installer script (Inno Setup)
tools/                     release (release.py), macOS / Linux builds (build_unix.sh, smoke_test.py), icon, README images and other helper scripts
.github/workflows/         GitHub Actions: macOS / Linux tests and builds
tests/                     pytest
```

- **New data source**: subclass `simplequant.data.base.DataSource`, implement `fetch()` returning a standard OHLCV DataFrame, and add it to `SOURCES` in `simplequant/data/__init__.py`.
- **New template**: subclass `_PerAsset` or `BaseStrategy` in `simplequant/strategies/templates.py` and register it with `register(Template(...))`; the UI builds the parameter form automatically.
- **New indicator**: describe it in `INDICATORS` in `rules/schema.py` and implement it in `_build_line` in `strategies/rule_strategy.py`.
- **UI strings**: UI text lives in `ui/texts.py` and core text (indicator names, logs, errors) in `simplequant/i18n.py`, written as `L("中文", "English")`; tests check that every key in use has both languages.
- **Platform differences**: data folder, program folder, opening folders etc. live in `simplequant/system.py`; scheduled runs in `simplequant/paper/schedule.py`; the update scripts are `simplequant/update/apply_update.ps1` (Windows) and `apply_update.sh` (macOS / Linux).
- **Tests**: `.venv\Scripts\python -m pytest -q tests` (macOS / Linux: `.venv/bin/python -m pytest -q tests`)
</details>

## Support

SimpleQuant is free and open source, and every feature is available to everyone. Questions and suggestions are welcome in [Discussions](https://github.com/AllenPan-Git/SimpleQuant/discussions); please report bugs in Issues. Feedback can also be sent anonymously under Settings → Usage statistics & feedback, without a GitHub account. A Star on GitHub is also appreciated.

## Privacy and usage statistics

Since 3.1, the first time SimpleQuant opens, the home page asks whether to send anonymous usage statistics (checked by default; it takes effect only after clicking OK). It can be turned off at any time under Settings → Usage statistics & feedback, where "See what is sent" shows the exact content.

- **Sent**: a randomly generated install ID (not linked to any personal information), version, system, interface language and interface version; the number of days after installation at which data download, backtest, validation, paper trading etc. were first used; daily counts of page views and main buttons; the type and program location of errors (not the message)
- **Never sent**: strategies, stock codes, capital, backtest results, file paths, API keys. The IP address is used only for server-side rate limiting and is not stored
- **Frequency**: while the app is running, at most once every 10 minutes when the statistics change; right away the first time data download, backtest, validation, paper trading etc. is completed; and once more when the app closes (waiting at most 3 seconds). If the network is unavailable, it waits until next time without affecting anything
- **Feedback**: the feedback box in Settings submits anonymously with the version and system; it is not linked to the install ID and collects no contact details
- The receiving end is `api.simplequant.org` on Cloudflare. When running from source, set the environment variable `SIMPLEQUANT_TELEMETRY=0` to disable statistics entirely

## License

SimpleQuant is released under the [GNU General Public License v3.0](LICENSE) (GPLv3): you may use, modify and redistribute it freely, but any redistribution (including modified versions or packaged builds) must provide the complete source under the same license. GPLv3 is used because the backtest engine, Backtrader, is licensed under GPLv3.

## Third-party components

- Main dependencies: [Backtrader](https://github.com/mementum/backtrader) (GPLv3+), [NiceGUI](https://nicegui.io) (MIT), [pywebview](https://pywebview.flowrl.com) (BSD), [AKShare](https://github.com/akfamily/akshare) (MIT), [BaoStock](http://baostock.com) (BSD), [mootdx](https://github.com/mootdx/mootdx) (MIT), pandas / NumPy (BSD), Plotly (MIT), PyArrow (Apache-2.0), Anthropic / OpenAI SDKs (MIT / Apache-2.0). Their licenses ship with each package.
- Fonts: Inter, JetBrains Mono and Noto Serif SC (GB2312 subset) are under the SIL Open Font License; license texts are in `gui/static/fonts/`.
- The installer is built with [Inno Setup](https://jrsoftware.org/isinfo.php); the Simplified Chinese messages file `installer/ChineseSimplified.isl` is an unofficial translation from the Inno Setup repository.
- Data: market data from AKShare, BaoStock, TDX and others belongs to the respective providers. This repository contains no market data; check each source's terms before exporting or sharing data packs.
