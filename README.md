# Flight Price Tracker

Automated daily flight price tracker (in **INR**) with **Telegram price-drop alerts**, a **GitHub Actions** schedule (9:00 AM IST daily), and a responsive **GitHub Pages** trend dashboard.

## Tracked Routes

| Route | Cities | Default Target Price (INR) |
| --- | --- | --- |
| `IMF → DEL` | Imphal → New Delhi | ₹8,500 |
| `DEL → IMF` | New Delhi → Imphal | ₹8,500 |
| `IMF → JAI` | Imphal → Jaipur | ₹9,000 |
| `JAI → IMF` | Jaipur → Imphal | ₹9,500 |

Edit target prices, fixed travel dates, or rolling lookahead offsets anytime in [`config.json`](./config.json).

---

## Project Structure

```text
flight-price-tracker/
├── .github/workflows/track.yml   # Runs daily at 09:00 AM IST (03:30 UTC)
├── data/prices.json              # Historical daily lowest prices (auto-committed)
├── config.json                   # Routes, target prices (INR), and alert settings
├── tracker.py                    # Price fetcher + Telegram alert notifier
├── test_tracker.py               # Offline unit tests
├── index.html                    # GitHub Pages dashboard
├── styles.css                    # Design system & responsive styles
├── app.js                        # Interactive Chart.js visualizations & table
├── requirements.txt              # Python dependencies
└── .env.example                  # Local environment variable template
```

---

## Local Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 1. Configure Telegram Alerts

1. Message **@BotFather** on Telegram and run `/newbot` to get your `TELEGRAM_BOT_TOKEN`.
2. Start a chat with your new bot, then retrieve your `TELEGRAM_CHAT_ID` (e.g., via **@userinfobot** or `https://api.telegram.org/bot<TOKEN>/getUpdates`).
3. Copy `.env.example` to `.env` and fill in your values:

```bash
cp .env.example .env
```

Test your Telegram connection:

```bash
python tracker.py --test-telegram
```

### 2. Run the Tracker

```bash
python tracker.py
```

Useful flags:

- `python tracker.py --no-alerts` — Update `data/prices.json` without sending Telegram messages.
- `python tracker.py --seed-demo --demo-days 21` — Generate clearly-labeled sample history for previewing the dashboard. *(Automatically cleared and replaced on the first successful live run.)*
- `python -m unittest -v test_tracker.py` — Run offline unit tests.

### 3. Preview the Dashboard Locally

```bash
python3 -m http.server 8000
```

Open `http://localhost:8000` in your browser.

---

## GitHub Setup (Automation + Pages)

### 1. Add Repository Secrets

Go to **Settings → Secrets and variables → Actions → New repository secret** and add:

| Secret | Required | Description |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Yes (for alerts) | Bot token from @BotFather |
| `TELEGRAM_CHAT_ID` | Yes (for alerts) | Your Telegram chat/user/group ID |
| `SERPAPI_API_KEY` | Optional (recommended) | Free-tier [SerpApi](https://serpapi.com/) key (250 searches/mo) — **4 routes/day = 120 searches/mo** |

> **Why is `SERPAPI_API_KEY` recommended?**
> `tracker.py` tries providers in order: **SerpApi** (when `SERPAPI_API_KEY` is set) → **`flights` (`fli`)** → **`fast-flights`**. Google Flights occasionally returns empty server-rendered shells to plain HTTP requests from datacenter IPs (such as GitHub Actions runners). Adding a free-tier SerpApi key guarantees reliable daily INR fares within the 250 searches/month allowance when tracking 1 date per route.

### 2. Enable GitHub Actions Write Permission

Go to **Settings → Actions → General → Workflow permissions** and confirm **Read and write permissions** is allowed (the workflow also declares `permissions: contents: write`).

The workflow [`.github/workflows/track.yml`](./.github/workflows/track.yml) runs automatically every day at **9:00 AM IST (`30 3 * * *` UTC)** and can also be triggered manually via **Actions → Daily Flight Price Tracker → Run workflow**.

### 3. Enable GitHub Pages

1. Go to **Settings → Pages**.
2. Under **Build and deployment**, select **Deploy from a branch**.
3. Choose branch `main` and folder `/ (root)`, then click **Save**.

Your dashboard will be live at `https://<username>.github.io/flight-price-tracker/`.

---

## Configuration Tips (`config.json`)

- **Fixed travel date**: Set `"travel_date": "2027-02-15"` on a route to track one specific departure date.
- **Rolling window**: Leave `"travel_date": null` to track `default_days_ahead` days from today (default `[21]`, or e.g. `[14, 21, 30]` to pick the cheapest across multiple upcoming dates).
- **Target alerts**: By default, alerts fire whenever `price_inr < target_price_inr`. Set `"alert_when_equal": true` to also trigger on exact matches.
- **Alert cooldown**: `alert_cooldown_hours` (default `12`) prevents duplicate alerts within the window unless the fare drops strictly lower than the last alerted price.

---

## Note on Initial Data

`data/prices.json` ships pre-seeded with clearly-marked sample data (`"source": "sample"`) so the dashboard renders rich trend charts immediately on GitHub Pages. A banner highlights this until the first live `tracker.py` run replaces it automatically.
