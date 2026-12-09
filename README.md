# Auto Stock Bot

**A friendly stock-trading bot for beginners that uses practice money only.**

Auto Stock Bot buys and sells US stocks for you, following a careful set of rules, and explains everything it does in plain English. It connects to a free [Alpaca](https://alpaca.markets) **paper trading** account. The prices are real, but the money is pretend, so you can learn how trading works without risking a cent.

> ⚠️ **Practice money only. Not financial advice.** Auto Stock Bot is an educational tool. It refuses real-money keys and only works with Alpaca paper accounts. Nothing here is a recommendation to buy or sell any investment. Results in practice don't guarantee anything with real money. Use at your own risk.

---

## Download and install (Windows 10 or 11)

1. **[Download the latest version](https://github.com/jasonwatson-tech/auto-stock-bot/releases/latest)**. Click the file named `AutoStockBot-Setup-….zip`.
2. **Right-click** the downloaded zip, choose **Extract All**, then **Extract**.
3. In the folder that opens, double-click **Install Auto Stock Bot**.
4. If a blue box says **"Windows protected your PC"**, click **More info**, then **Run anyway**. Windows shows this for programs that aren't from a big company with a paid signing certificate. It's expected.
5. Wait until the window says **Done**. The bot opens in your web browser.
6. Paste your two Alpaca **paper** keys. To get them, sign up at [app.alpaca.markets](https://app.alpaca.markets) and make sure the top left says **Paper**. Then on the Home page find **API Keys** and click **Generate New Keys**. The first key starts with **PK**.

That's it. You don't need to install anything else: the installer downloads its own private copy of Python. You'll find an **Auto Stock Bot** icon on your desktop.

**Updating:** when a new version is out, the app shows a green note with a **Download** button. Run the new installer the same way. Your keys, settings and trade history are kept.

**Removing:** Windows Settings → Apps → Installed apps → Auto Stock Bot → Uninstall.

---

## What it does

- **Watches about 50 large, well-known companies and funds** and buys only when its rules say the moment is right. It starts in **Watch only** mode, where it shows what it *would* buy without buying anything.
- **Every purchase gets a safety stop and a profit target**, held at Alpaca, so they work even when your computer is off.
- **Strict limits:** about 1% of the account at risk per trade, no more than 3% at risk in total, no buys when the overall market is falling, and no buys right before a company's earnings report.
- **Three trading styles:** Careful dip buyer, Trend rider and Steady funds.
- **A dashboard made for beginners:**
  - how you're doing today, this week, this month and this year, compared with the S&P 500;
  - a live scan that shows the bot looking at each stock;
  - a report card;
  - plain-English explanations of every buy and sale;
  - ⓘ tips on every part of the screen, short lessons, and a full Help guide.

It runs quietly in the background on your own computer. Your Alpaca keys are saved only on your computer and are never sent anywhere except to Alpaca.

## Try it without an account

Download the zip, extract it, open the `app` folder and double-click **Try Demo.bat**. Everything in demo mode is made up and nothing connects to Alpaca. The demo needs Python installed. The regular installer sets Python up for you.

## For developers

- **Language:** Python 3.10 or newer, standard library only. There are no packages to install, which keeps it working on PCs where Windows Smart App Control blocks unsigned add-ons. The dashboard is plain HTML and JavaScript in `app/web/`.
- **Run from source:** copy `app/.env.example` to `app/.env`, add your paper keys, then run `python app/app.py`. Use `python app/app.py --demo` to run without keys.
- **Tests:** `pip install pytest`, then `python -m pytest app`.
- **Layout:**

  | Path | What it is |
  |---|---|
  | `app/app.py` | dashboard server |
  | `app/bot.py` | trading loop and safety limits |
  | `app/strategy.py` | trading styles |
  | `app/broker.py` | Alpaca connection |
  | `app/features.py` | extras |
  | `installer/` | the Windows installer script |
- **Making a release:**
  1. Zip `installer/Install Auto Stock Bot.bat`, `installer/README - Start here.txt` and the `app` folder together.
  2. Attach the zip to a GitHub Release whose tag is `vX.Y.Z`.
  3. Bump `APP_VERSION` in `app/app.py` and `VERSION` in `app/install_helper.py` to match. Installed copies compare their version with the latest release's tag.

## License

[MIT](LICENSE). You're free to use, change and share it. It comes with no warranty.
