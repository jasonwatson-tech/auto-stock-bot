<div align="center">

<img src="docs/icon.png" width="88" alt="Auto Stock Bot icon">

# Auto Stock Bot

**A friendly stock-trading bot for beginners that uses practice money only.**

[![Latest release](https://img.shields.io/github/v/release/jasonwatson-tech/auto-stock-bot?label=download&color=17845a)](https://github.com/jasonwatson-tech/auto-stock-bot/releases/latest)
![Windows 10 and 11](https://img.shields.io/badge/Windows-10%20%7C%2011-2f5fd0)
![Paper trading only](https://img.shields.io/badge/money-practice%20only-b7791f)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-1c2230)
[![MIT license](https://img.shields.io/badge/license-MIT-6b7280)](LICENSE)

[**Download**](https://github.com/jasonwatson-tech/auto-stock-bot/releases/latest) · [Get Alpaca](#step-1-get-a-free-alpaca-practice-account) · [Install](#step-2-install-in-2-minutes) · [Features](#features) · [Safety](#built-to-be-careful) · [FAQ](#faq) · [Code signing policy](CODE_SIGNING.md)

<br>

<img src="docs/screenshots/dashboard.png" alt="The Auto Stock Bot dashboard" width="900">

<sub>Screenshots use made-up demo data.</sub>

</div>

---

Auto Stock Bot buys and sells US stocks for you, following a careful set of rules, and explains everything it does in plain English. It connects to a free [Alpaca](https://alpaca.markets) **paper trading** account. The prices are real, but the money is pretend, so you can learn how trading works without risking a cent.

> [!IMPORTANT]
> **Practice money only. Not financial advice.** Auto Stock Bot is an educational tool. It refuses real-money accounts and only works with practice (paper) accounts at Alpaca, Webull, Tradier or Interactive Brokers. Nothing here is a recommendation to buy or sell any investment, and practice results don't guarantee anything with real money.

## Watch: install and use it in 80 seconds

https://github.com/user-attachments/assets/d6d8c5cb-1f11-4d91-be4e-0d9519f05ff8

## What you need

- **A Windows 10 or 11 computer** that's online.
- **A free Alpaca account with practice ("paper") trading.** Alpaca is the online broker the bot places its practice trades with. A practice-only account is free, and you don't add any money. The steps are below.

That's all. The installer sets up everything else the app needs.

## Step 1: Get a free Alpaca practice account

1. **Sign up** at [alpaca.markets](https://alpaca.markets), using **Sign Up** at the top right. Confirm your email address with the link Alpaca sends you.
2. That's it. Every Alpaca account comes with a **Paper Trading** (practice money) account, with a number that starts with **PA**.

## Step 2: Install in 2 minutes

1. **[Download the installer zip](https://github.com/jasonwatson-tech/auto-stock-bot/releases/latest)** (`AutoStockBot-Setup-….zip`) from the latest release.
2. Right-click the zip → **Extract All** → **Extract**.
3. Double-click **Install Auto Stock Bot**. When it asks for keys, just press **Enter** to skip; the app has an easier way.
4. The app opens in your web browser. Click **Connect with Alpaca**, sign in to Alpaca, check that your **Paper** account is ticked, and click **Allow**. You'll see *"Connected!"* and land back in the app.
5. Press **Start**. It begins in **Watch only** mode, which shows what it *would* buy without buying anything.

> [!NOTE]
> If Windows says **"Windows protected your PC"**, click **More info → Run anyway**. Windows shows this for programs that don't have a paid signing certificate.

<details>
<summary><b>Rather paste API keys instead?</b> (works too)</summary>

1. Sign in at [app.alpaca.markets](https://app.alpaca.markets) and choose your **Paper Trading** account in the **upper-left corner** (number starts with **PA**).
2. On the **Home** page, find the **API Keys** box on the right and click **Generate New Keys**. You get an **API Key ID** (starts with **PK**; live keys start with AK and the bot refuses them) and a **Secret Key**.
3. **Copy both right away**: Alpaca shows the Secret Key only once. Lost it? Click **Regenerate**.
4. Paste them when the installer asks (right-click in the black window to paste, then **Enter**), or in the app under **Or paste your API keys instead**.

Treat keys like a password. The bot saves them only on your computer (in `.env` in the app's folder) and sends them only to Alpaca.
</details>

**Updating:** the app shows a green note when a new version is out. Run the new installer; your connection, settings and trade history are kept.
**Connection stopped working?** Open **⚙ Settings → Start over**, or click **Connect with Alpaca** again.
**Want a fresh practice account?** Open **⚙ Settings → Start over**. It walks you through it.
**Removing:** Windows Settings → Apps → Installed apps → Auto Stock Bot → Uninstall.

### Using a different broker

Alpaca is the easiest, but the bot can also connect to these. Pick one on the Connect screen (or **⚙ Settings → Broker → Switch…**) and follow the steps shown.

| Broker | Practice account? | What you'll need |
|---|---|---|
| **Alpaca** | Yes | One click with **Connect with Alpaca**, or API keys. |
| **Charles Schwab** *(Beta)* | No | Your own free app at [developer.schwab.com](https://developer.schwab.com) (Trader API – Individual). You sign in again every 7 days. |
| **Webull** | Yes (paperTrade) | An App Key and Secret from Webull's Developer Console (practice keys are approved in minutes); for real money, approve sign-ins in the Webull app. |
| **Tradier** *(Beta)* | Yes (sandbox) | A Tradier brokerage account (free to open, even for practice), then one access token from API Access. |
| **Interactive Brokers** *(Advanced, Beta)* | Yes (paper) | IBKR's Client Portal Gateway (a Java program) running on your PC. |

**Fidelity, Robinhood, Vanguard:** they don't let apps like this place stock trades. Open a free Alpaca account just for the bot.

*Beta* means the connection was built from the broker's official documentation and tested against sample responses, but hasn't yet been confirmed by a user of that broker. Please try it on a practice account first and [report anything odd](https://github.com/jasonwatson-tech/auto-stock-bot/issues).

## Features

<table>
<tr>
<td width="50%" valign="top">

### See how you're doing
Today, this week, this month and this year, side by side with the S&P 500, so you know whether the bot is really earning its keep.

</td>
<td width="50%" valign="top">

### Watch it work
The Live scan shows the bot looking at each of about 50 stocks, then colors each one by what it decided. Hover a stock to see the reason.

</td>
</tr>
<tr>
<td><img src="docs/screenshots/how-youre-doing.png" alt="How you're doing: account, S&P 500, bought and sold"></td>
<td><img src="docs/screenshots/live-scan.png" alt="Live scan of the stocks the bot watches"></td>
</tr>
<tr>
<td width="50%" valign="top">

### Know what you own
Every stock shows where its price sits between the safety stop and the profit target. Click any ⓘ for a plain-English explanation.

</td>
<td width="50%" valign="top">

### Learn about each company
Click a stock for what the company does, a 3-month chart with your buy, stop and target lines, earnings dates, and the latest news.

</td>
</tr>
<tr>
<td><img src="docs/screenshots/stocks-you-own.png" alt="Stocks you own with safety stop and target bars"></td>
<td><img src="docs/screenshots/stock-details.png" alt="Stock details panel"></td>
</tr>
</table>

<table>
<tr>
<td width="50%" valign="top">

### Ask Claude why
With your own Anthropic key, ask about any trade, stock or rule in plain words, or press ✦ Explain next to a trade. Claude answers from your bot's own records and can't change anything. <sub>(Example answer on demo data.)</sub>

</td>
<td width="50%" valign="top">

### Every trade, explained
Finished trades show the result, why each one sold and how long it was held. Trades that end within 0.25% of the price paid count as break-even, not losses.

</td>
</tr>
<tr>
<td><img src="docs/screenshots/ask-claude.png" alt="Ask Claude explaining why a trade hit its safety stop (example answer, demo data)"></td>
<td><img src="docs/screenshots/finished-trades.png" alt="Finished trades with Explain buttons"></td>
</tr>
</table>

### Big chart
A full-page candle chart in its own tab: 1-day, 1-hour or 5-minute candles, the bot's buys and sales, your safety stop and profit target, and the 50- and 200-day averages. It updates every minute while the market is open.

<p align="center"><img src="docs/screenshots/big-chart.png" alt="Big candle chart with the bot's buy, safety stop, target and moving averages" width="900"></p>

**Also included:**
- Three trading styles: Careful dip buyer, Trend rider and Steady funds.
- A report card that compares real results with a 3-year test of your style.
- A plain-English activity feed and finished-trade history, with notes and Excel export.
- Market weather, holiday and half-day warnings, and a health light that tells you if anything needs attention.
- Pop-up alerts, starting with Windows, keeping the PC awake, and one-click Restart.
- **Phone alerts (optional):** buys, sales, "approve this buy?" requests, problems and an end-of-day summary on your phone through the free ntfy app. On Android, scan a QR code to connect.
- **AI reviewer (optional):** before each buy, Claude reads the stock's latest news and earnings date and can advise or stop the buy. It can never add a trade or change sizes and stops. You'll need your own Anthropic API key.
- **Ask Claude (optional, with your Anthropic key):** ask about any trade, stock or rule in plain words, or press ✦ Explain next to a trade. Claude reads only your bot's records and can't change anything.
- **Big chart:** a full-page candle chart in its own tab, with the bot's buys and sales, safety stops, targets and moving averages. Updates every minute while the market is open.
- **Break-even trades** (sold within 0.25% of the price paid) are counted separately from wins and losses.
- **Self-check:** if the bot ever misses a scheduled check, it notices within a few minutes and restarts its timer.
- Short lessons and a full, searchable Help guide.

<p align="center"><img src="docs/screenshots/help-guide.png" alt="The built-in Help guide" width="760"></p>

## Built to be careful

| Rule | What it means |
|---|---|
| **Safety stop on every buy** | Each purchase gets a stop-loss and a profit target, held at your broker, so they work even when your PC is off. |
| **Small, fixed risk** | About 1% of the account at risk per trade, and no more than 3% at risk in total. |
| **No buying in a falling market** | No new buys while the S&P 500 is below its 200-day average. |
| **No earnings surprises** | No buys within 5 days of a company's earnings report. |
| **Spread out** | At most 5 stocks at once, 3 new buys a day and 2 per industry. All of these are adjustable. |
| **Bad-day brake** | New buys pause for the day if the account falls 2%. |
| **Practice money only** | The public download refuses real-money accounts. |

Your broker sign-in (or keys) is saved only on your computer and is sent only to that broker. You can remove the app's access anytime on your broker's website.

## FAQ

<details><summary><b>Why isn't it buying anything?</b></summary>

Usually for a good reason, and the activity feed says which one: no stock has the right setup, the overall market is falling, it's outside buying hours (8:45 AM–2:00 PM Central), or a limit is reached. Waiting is part of the plan.
</details>

<details><summary><b>Can I lose real money?</b></summary>

Not with the public download: it only works with practice (paper) accounts and refuses real-money accounts.
</details>

<details><summary><b>What happens when my computer is off or asleep?</b></summary>

It can't look for new buys, but the safety stops and profit targets keep working because they're held at your broker.
</details>

<details><summary><b>Can I try it without an Alpaca account?</b></summary>

Yes. After extracting the zip, open the <code>app</code> folder and double-click <b>Try Demo.bat</b>. Everything in demo mode is made up. The demo needs Python installed.
</details>

## For developers

- **Code:** Python 3.10+, standard library only. There are no packages to install, so it runs on PCs where Windows Smart App Control blocks unsigned add-ons. The dashboard is plain HTML and JavaScript in `app/web/`.
- **Run from source:** copy `app/.env.example` to `app/.env`, add paper keys, then run `python app/app.py`. Use `python app/app.py --demo` to run without keys.
- **Tests:** `pip install pytest`, then `python -m pytest app`.
- **Releases:** set `APP_VERSION` in `app/app.py` and `VERSION` in `app/install_helper.py`, then publish a GitHub Release tagged `vX.Y.Z`. The [Build release files](.github/workflows/release.yml) workflow builds the zip and the one-file `Setup.exe` from the code, has the `.exe` signed through SignPath (when enabled), and attaches both to the release.

| Path | What it does |
|---|---|
| `app/app.py` | dashboard server and background monitor |
| `app/bot.py` | trading loop and safety limits |
| `app/strategy.py` | trading styles |
| `app/broker.py` | Alpaca connection |
| `app/backtest.py` | historical test behind the report card |
| `installer/` | Windows installer script |

## Code signing policy

Windows installers are signed through the SignPath Foundation open-source program once it's active. See the [Code signing policy](CODE_SIGNING.md), which also covers the team roles and the **privacy policy**.

## Privacy

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it. It talks only to your broker (to trade), Nasdaq (public earnings calendar), and two services you can choose to turn on: ntfy.sh (phone alerts) and Anthropic (the AI reviewer, which sends the stock's name, the planned buy and recent headlines; never your keys or account number). [Details](CODE_SIGNING.md#privacy-policy).

## License

[MIT](LICENSE). You're free to use, change and share it. It comes with no warranty.
