# Code signing policy

Windows releases of Auto Stock Bot (`AutoStockBot-Setup-X.Y.Z.exe`) are code-signed so that Windows can confirm they really come from this project and haven't been changed.

**Free code signing provided by [SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org).**

> Status: the project has applied to the SignPath Foundation open-source program. Until signing is active, releases offer only the zip download, and no unsigned `.exe` is published.

## What gets signed

- Only files built from the source code in this repository, by the [Build release files](.github/workflows/release.yml) GitHub Actions workflow, are signed. Nobody builds signed files on a personal computer.
- The signed file is the one-file installer `AutoStockBot-Setup-X.Y.Z.exe`. It is built with [NSIS](https://nsis.sourceforge.io) from [`installer/AutoStockBot.nsi`](installer/AutoStockBot.nsi).
- The app itself is Python source code. It runs on the official Python for Windows, which python.org signs and the installer downloads from python.org.
- No third-party binaries are re-signed with this project's certificate.

## Team roles

| Role | Members | Responsibility |
|---|---|---|
| Authors (committers) | [@jasonwatson-tech](https://github.com/jasonwatson-tech) | May change the source code directly. |
| Reviewers | [@jasonwatson-tech](https://github.com/jasonwatson-tech) | Review every change from anyone who isn't an author, such as pull requests, before it is merged. |
| Approvers | [@jasonwatson-tech](https://github.com/jasonwatson-tech) | Approve every signing request in SignPath, one release at a time. |

All team members use multi-factor authentication for GitHub and SignPath.

## Privacy policy

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it.

In detail, these are the only services it talks to:

| Service | What is sent | Why | How to turn it off |
|---|---|---|---|
| **Your broker** (Alpaca, Tradier, Schwab, Webull or Interactive Brokers) | Your API keys or sign-in, account and order requests | It's the service you ask the app to trade with | Don't enter keys, or uninstall the app |
| **Nasdaq** (nasdaq.com) | A request for the public earnings calendar; no personal information | To avoid buying right before a company's earnings report | Settings → turn off "Skip stocks with earnings coming up" |
| **ntfy.sh** (only if you turn on phone alerts) | Short alert messages (stock, what happened, amounts) to the private name shown in Settings | To send alerts to your phone | Settings → turn off "Send alerts to my phone" |
| **Anthropic** (api.anthropic.com, only if you add your own key) | Your Anthropic key; for the reviewer, the planned buy, company name, earnings date and recent headlines; for Ask Claude, your question and the bot's records (trades, holdings, rules, activity). Never your broker keys or account number | So the AI reviewer can check each buy, and Ask Claude can answer your questions | Settings → AI reviewer → Off, or Remove key |
| **python.org** | A download request, during installation only | To download the official Python the app runs on | — |

- **Where your keys are kept:** only on your computer, in a file named `.env` in the app folder.
- **No tracking:** the app has no user accounts, analytics, ads or telemetry.
- **During installation:** the installer shows this policy before anything is installed.

## Installing and uninstalling

- **What the installer changes:** it puts the app in `%LOCALAPPDATA%\Auto Stock Bot` (no administrator rights needed), adds desktop and Start-menu shortcuts, and adds an entry to **Settings → Apps**. It shows this list before installing.
- **Uninstalling:** **Settings → Apps → Installed apps → Auto Stock Bot → Uninstall**, or **Uninstall Auto Stock Bot** in the Start menu.

## Reporting a problem

If you believe a signed release is malicious or was built from code that isn't in this repository, please [open an issue](https://github.com/jasonwatson-tech/auto-stock-bot/issues) or contact [SignPath Foundation](https://signpath.org).
