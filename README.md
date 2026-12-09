<div align="center">

<img src="docs/icon.png" width="88" alt="Auto Stock Bot icon">

# Auto Stock Bot

**A friendly stock-trading bot for beginners that uses practice money only.**

[![Latest release](https://img.shields.io/github/v/release/jasonwatson-tech/auto-stock-bot?label=download&color=17845a)](https://github.com/jasonwatson-tech/auto-stock-bot/releases/latest)
![Windows 10 and 11](https://img.shields.io/badge/Windows-10%20%7C%2011-2f5fd0)
![Paper trading only](https://img.shields.io/badge/money-practice%20only-b7791f)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-1c2230)
[![MIT license](https://img.shields.io/badge/license-MIT-6b7280)](LICENSE)

[**Download**](https://github.com/jasonwatson-tech/auto-stock-bot/releases/latest) · [Get Alpaca keys](#step-1-get-your-free-alpaca-practice-account-and-keys) · [Install](#step-2-install-in-2-minutes) · [Features](#features) · [Safety](#built-to-be-careful) · [FAQ](#faq) · [Code signing policy](CODE_SIGNING.md)

<br>

<img src="docs/screenshots/dashboard.png" alt="The Auto Stock Bot dashboard" width="900">

<sub>Screenshots use made-up demo data.</sub>

</div>

---

Auto Stock Bot buys and sells US stocks for you, following a careful set of rules, and explains everything it does in plain English. It connects to a free [Alpaca](https://alpaca.markets) **paper trading** account. The prices are real, but the money is pretend, so you can learn how trading works without risking a cent.

> [!IMPORTANT]
> **Practice money only. Not financial advice.** Auto Stock Bot is an educational tool. It refuses real-money keys and only works with Alpaca paper accounts. Nothing here is a recommendation to buy or sell any investment, and practice results don't guarantee anything with real money.

## What you need

- **A Windows 10 or 11 computer** that's online.
- **A free Alpaca account with practice ("paper") trading.** Alpaca is the online broker the bot places its practice trades with. A practice-only account is free, and you don't add any money. The steps are below.

That's all. The installer sets up everything else the app needs.

## Step 1: Get your free Alpaca practice account and keys

The bot connects to Alpaca with two **API keys**, a bit like a username and password made just for apps. You create them once on Alpaca's website.

1. **Sign up** at [alpaca.markets](https://alpaca.markets), using **Sign Up** at the top right. Confirm your email address with the link Alpaca sends you.
2. **Sign in** at [app.alpaca.markets](https://app.alpaca.markets).
3. **Switch to practice money.** In the **upper-left corner**, choose your **Paper Trading** account. It shows a paper account number that starts with **PA**. If it shows a live account instead, click it and pick the paper one.
4. **Make your keys.** On the **Home** page, find the **API Keys** box on the right side and click **Generate New Keys**. Alpaca shows two keys:
   - **API Key ID**, which starts with **PK** (PK means paper; live keys start with AK and the bot refuses them);
   - **Secret Key**, a longer code.
5. **Copy both keys right away.** Paste them into a note for a minute. **Alpaca shows the Secret Key only once.** If you lose it, click **Regenerate** to make a new pair; the old pair stops working.

> [!TIP]
> Treat your keys like a password. Don't post them or share them. The bot saves them only on your own computer (in a file named `.env` in the app's folder) and sends them only to Alpaca.

## Step 2: Install in 2 minutes

1. **[Download the installer zip](https://github.com/jasonwatson-tech/auto-stock-bot/releases/latest)** (`AutoStockBot-Setup-….zip`) from the latest release.
2. Right-click the zip → **Extract All** → **Extract**.
3. Double-click **Install Auto Stock Bot**.
4. **Enter your keys when the installer asks.** The black installer window shows `API Key (starts with PK):`.
   - Paste your API Key ID by **right-clicking** in the window (or pressing **Ctrl+V**), then press **Enter**.
   - Do the same for the **Secret Key**.
   - The installer checks the keys with Alpaca and shows *"Connected! Your practice account has $100,000."* (or whatever your practice balance is).
   - No keys yet? Just press **Enter** to skip. The app shows a **Connect your Alpaca practice account** box when it opens; paste the keys there and click **Connect**.
5. The app opens in your web browser. Press **Start**. It begins in **Watch only** mode, which shows what it *would* buy without buying anything.

> [!NOTE]
> If Windows says **"Windows protected your PC"**, click **More info → Run anyway**. Windows shows this for programs that don't have a paid signing certificate.

**Updating:** the app shows a green note when a new version is out. Run the new installer; your keys, settings and trade history are kept, and it won't ask for your keys again.
**Made new keys on Alpaca?** Click **↻ Restart** in the app; it will ask for the new ones.
**Want a fresh practice account?** Open **⚙ Settings → Start over**. It walks you through it.
**Removing:** Windows Settings → Apps → Installed apps → Auto Stock Bot → Uninstall.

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

**Also included:**
- Three trading styles: Careful dip buyer, Trend rider and Steady funds.
- A report card that compares real results with a 3-year test of your style.
- A plain-English activity feed and finished-trade history, with notes and Excel export.
- Market weather, holiday and half-day warnings, and a health light that tells you if anything needs attention.
- Pop-up alerts, starting with Windows, keeping the PC awake, and one-click Restart.
- Short lessons and a full, searchable Help guide.

<p align="center"><img src="docs/screenshots/help-guide.png" alt="The built-in Help guide" width="760"></p>

## Built to be careful

| Rule | What it means |
|---|---|
| **Safety stop on every buy** | Each purchase gets a stop-loss and a profit target, held at Alpaca, so they work even when your PC is off. |
| **Small, fixed risk** | About 1% of the account at risk per trade, and no more than 3% at risk in total. |
| **No buying in a falling market** | No new buys while the S&P 500 is below its 200-day average. |
| **No earnings surprises** | No buys within 5 days of a company's earnings report. |
| **Spread out** | At most 5 stocks at once, 3 new buys a day and 2 per industry. All of these are adjustable. |
| **Bad-day brake** | New buys pause for the day if the account falls 2%. |
| **Paper only** | Real-money keys are refused. |

Your Alpaca keys are saved only on your computer and are sent only to Alpaca.

## FAQ

<details><summary><b>Why isn't it buying anything?</b></summary>

Usually for a good reason, and the activity feed says which one: no stock has the right setup, the overall market is falling, it's outside buying hours (8:45 AM–2:00 PM Central), or a limit is reached. Waiting is part of the plan.
</details>

<details><summary><b>Can I lose real money?</b></summary>

No. It only works with an Alpaca paper (practice) account and refuses real-money keys.
</details>

<details><summary><b>What happens when my computer is off or asleep?</b></summary>

It can't look for new buys, but the safety stops and profit targets keep working because they're held at Alpaca.
</details>

<details><summary><b>Can I try it without an Alpaca account?</b></summary>

Yes. After extracting the zip, open the <code>app</code> folder and double-click <b>Try Demo.bat</b>. Everything in demo mode is made up. The demo needs Python installed.
</details>

## For developers

- **Code:** Python 3.10+, standard library only. There are no packages to install, so it runs on PCs where Windows Smart App Control blocks unsigned add-ons. The dashboard is plain HTML and JavaScript in `app/web/`.
- **Run from source:** copy `app/.env.example` to `app/.env`, add paper keys, then run `python app/app.py`. Use `python app/app.py --demo` to run without keys.
- **Tests:** `pip install pytest`, then `python -m pytest app`.
- **Releases:** set `APP_VERSION` in `app/app.py` and `VERSION` in `app/install_helper.py`, then publish a GitHub Release tagged `vX.Y.Z`. The [Build release files](.github/workflows/release.yml) workflow builds the zip and the one-file `Setup.exe` from the code, has the `.exe` signed through SignPath (when enabled), and attaches both to the release. Installed copies check the latest release tag to offer updates.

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

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it. It talks only to Alpaca (to trade), Nasdaq (public earnings calendar) and GitHub (new-version check); the last two can be turned off in Settings. [Details](CODE_SIGNING.md#privacy-policy).

## License

[MIT](LICENSE). You're free to use, change and share it. It comes with no warranty.
