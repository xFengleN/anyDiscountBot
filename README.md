# anyDiscountBot

A Python bot that monitors product URLs for discounts and price drops, sending push notifications via [ntfy.sh](https://ntfy.sh).

## Features

- **Multi-strategy price extraction** — JSON-LD, meta tags, CSS patterns, regex fallback
- **Original price comparison** — set the retail price in config, bot alerts when it drops
- **Price history tracking** — detects drops between runs via `price_history.json`
- **Discount keyword detection** — scans for "sale", "clearance", "deal", etc.
- **Push notifications** — ntfy.sh (free, open-source)
- **Daily summaries** — scheduled 8am and 8pm reports regardless of changes
- **Startup summary** — immediate status on bot start/restart
- **Heartbeat** — periodic bot-alive pings
- **Deduplication** — only notifies on new or changed discounts
- **Quiet mode** — suppress no-change notifications

## Quick Start

```bash
# Clone and set up
git clone https://github.com/xFengleN/anyDiscountBot.git
cd anyDiscountBot
python3 -m venv .myenv
source .myenv/bin/activate
pip install requests beautifulsoup4

# Configure
cp config.json.example config.json
# Edit config.json with your product links and ntfy topic

# Run
python lin_discount_bot.py
```

## Configuration

Edit `config.json`:

```json
{
  "ntfy_topic": "lin_discount_bot",
  "check_interval_minutes": 30,
  "heartbeat_interval_minutes": 60,
  "summary_hours": [8, 20],
  "min_discount_percent": 5,
  "quiet_mode": false,
  "log_enabled": true,
  "log_dir": "./logs",
  "links": [
    {
      "url": "https://www.example.com/product/123",
      "label": "My Product",
      "original_price": 99.99,
      "min_discount_percent": null
    }
  ]
}
```

### Config Fields

| Field | Description |
|-------|-------------|
| `ntfy_topic` | Your ntfy.sh topic (install ntfy app, subscribe to this) |
| `check_interval_minutes` | How often to scan links |
| `heartbeat_interval_minutes` | Bot-alive ping interval |
| `summary_hours` | Hours to send daily summaries (24h format) |
| `min_discount_percent` | Global minimum discount % to trigger alert |
| `quiet_mode` | Suppress notifications when nothing changes |
| `links` | Array of product URLs to monitor |

### Link Fields

| Field | Description |
|-------|-------------|
| `url` | Product page URL |
| `label` | Friendly name for notifications |
| `original_price` | Known retail/full price (bot compares scraped price against this) |
| `min_discount_percent` | Override global min discount for this link (optional) |

## CLI Options

```
python lin_discount_bot.py [options]

Options:
  -c, --config PATH       Config file path (default: ./config.json)
  -i, --interval MIN      Override check interval in minutes
  -l, --log               Enable logging to log folder
  -d, --logdir DIR        Log directory (default: ./logs)
  -b, --heartbeat MIN     Override heartbeat interval in minutes
  -q, --quiet             Suppress no-change notifications
  --no-summary            Disable 8am/8pm daily summaries
  --summary-hours H [H]   Custom summary hours (default: 8 20)
  --history-path PATH     Price history file path
```

## Notifications

### Discount Alert
```
DISCOUNT ALERT - 1 item(s) on sale!
  Sony WH-1000XM5: $279.99 (was $399.99) - 30% off
  https://www.bestbuy.com/site/...
```

### Daily Summary
```
DAILY SUMMARY - Morning (08:00 AM)
========================================
Monitored: 3 links
Discounts found: 1
Errors: 0

  ! Sony WH-1000XM5 - $279.99 (30% off)
  - Kindle Paperwhite - $149.99 (no discount)
  - Some Widget - $49.99 (no discount)

Price tracking highlights:
  Sony WH-1000XM5: $30.00 above lowest ($249.99)
========================================
```

## Phone Setup

1. Install the **ntfy** app ([Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy) / [iOS](https://apps.apple.com/us/app/ntfy/id1625396347))
2. Subscribe to your topic (default: `lin_discount_bot`)
3. You'll receive push notifications when discounts are found

## Running in Background

```bash
# Using nohup
nohup python lin_discount_bot.py -l &

# Using screen
screen -S discount-bot
python lin_discount_bot.py -l
# Ctrl+A, D to detach

# Using tmux
tmux new -s discount-bot
python lin_discount_bot.py -l
# Ctrl+B, D to detach
```

## Tests

```bash
.myenv/bin/python test_lin_discount_bot.py
```
