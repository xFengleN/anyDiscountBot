import time
import requests
import threading
import json
import argparse
import os
import logging
import re
from datetime import datetime, timedelta
from bs4 import BeautifulSoup
from urllib.parse import urlparse

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------
DEFAULT_CONFIG = "./config.json"
DEFAULT_CHECK_INTERVAL = 30
DEFAULT_HEARTBEAT_INTERVAL = 60
DEFAULT_LOG_DIR = "./logs"
DEFAULT_SUMMARY_HOURS = [8, 20]
DEFAULT_MIN_DISCOUNT_PERCENT = 5

DISCOUNT_KEYWORDS = [
    "sale", "deal", "clearance", "reduced", "special offer",
    "save", "discount", "off", "% off", "price cut", "markdown",
]

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
def setup_logging(enable_logging, log_dir=DEFAULT_LOG_DIR):
    if enable_logging:
        os.makedirs(log_dir, exist_ok=True)
        log_file = os.path.join(log_dir, f"bot_{datetime.now().strftime('%Y%m%d')}.log")
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s - %(levelname)s - %(message)s",
            handlers=[
                logging.FileHandler(log_file),
                logging.StreamHandler(),
            ],
        )
        logger.info(f"Logging enabled to {log_dir}")
    else:
        logging.basicConfig(level=logging.CRITICAL)


def log(message, level="info"):
    print(message)
    getattr(logger, level, logger.info)(message)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
def load_config(path):
    with open(path, "r") as f:
        return json.load(f)


def save_config(path, config):
    with open(path, "w") as f:
        json.dump(config, f, indent=2)


# ---------------------------------------------------------------------------
# Price history
# ---------------------------------------------------------------------------
def load_price_history(path="price_history.json"):
    if os.path.exists(path):
        with open(path, "r") as f:
            return json.load(f)
    return {}


def save_price_history(history, path="price_history.json"):
    with open(path, "w") as f:
        json.dump(history, f, indent=2)


# ---------------------------------------------------------------------------
# HTTP fetch
# ---------------------------------------------------------------------------
def fetch_page(url):
    log(f"Fetching {url}...")
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/125.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        response = requests.get(url, headers=headers, timeout=15)
        log(f"Received response with status code: {response.status_code}")
        if response.status_code == 200:
            return response.text
        log(f"Failed to fetch {url} (HTTP {response.status_code})")
        return None
    except requests.exceptions.Timeout:
        log(f"Request timed out for {url}")
        return None
    except Exception as e:
        log(f"Error fetching {url}: {e}")
        return None


# ---------------------------------------------------------------------------
# Price extraction (generic, multi-strategy)
# ---------------------------------------------------------------------------
def _extract_from_json_ld(html):
    """Try to extract price from JSON-LD structured data."""
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string)
            items = data if isinstance(data, list) else [data]
            for item in items:
                if item.get("@type") == "Product":
                    offers = item.get("offers", {})
                    if isinstance(offers, list):
                        offers = offers[0] if offers else {}
                    price = offers.get("price") or offers.get("lowPrice")
                    if price is not None:
                        return float(price), "json-ld"
        except (json.JSONDecodeError, ValueError, TypeError, IndexError):
            continue
    return None, None


def _extract_from_meta(html):
    """Try to extract price from meta tags."""
    soup = BeautifulSoup(html, "html.parser")
    for prop in ["og:price:amount", "product:price:amount", "twitter:data1"]:
        tag = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
        if tag and tag.get("content"):
            try:
                return float(tag["content"].replace(",", "").strip()), "meta"
            except ValueError:
                continue
    return None, None


def _extract_from_css_patterns(html):
    """Try common CSS class/id patterns for prices."""
    soup = BeautifulSoup(html, "html.parser")
    selectors = [
        '[class*="sale-price"]', '[class*="sale_price"]', '[class*="salePrice"]',
        '[class*="current-price"]', '[class*="current_price"]', '[class*="currentPrice"]',
        '[class*="special-price"]', '[class*="special_price"]', '[class*="specialPrice"]',
        '[class*="deal-price"]', '[class*="deal_price"]', '[class*="dealPrice"]',
        '[class*="our-price"]', '[class*="our_price"]', '[class*="ourPrice"]',
        '[data-testid*="price"]', '[data-price]',
        '[id*="price"]',
        ".price", ".Price",
    ]
    for sel in selectors:
        for el in soup.select(sel):
            text = el.get_text(strip=True)
            match = re.search(r"\$?([\d,]+\.?\d*)", text)
            if match:
                try:
                    return float(match.group(1).replace(",", "")), f"css:{sel}"
                except ValueError:
                    continue
    return None, None


def _extract_from_regex(html):
    """Fallback: find dollar amounts in page text."""
    matches = re.findall(r"\$([\d,]+\.?\d{2})", html)
    if matches:
        prices = []
        for m in matches:
            try:
                prices.append(float(m.replace(",", "")))
            except ValueError:
                continue
        if prices:
            # Return the most common price, or the lowest non-zero
            from collections import Counter
            counts = Counter(prices)
            most_common = counts.most_common(1)[0][0]
            return most_common, "regex"
    return None, None


def extract_price(html):
    """Try multiple strategies to extract the current price."""
    for strategy in [_extract_from_json_ld, _extract_from_meta, _extract_from_css_patterns, _extract_from_regex]:
        price, method = strategy(html)
        if price is not None and price > 0:
            return price, method
    return None, None


def extract_original_price(html):
    """Try to extract an original/list price (strikethrough, 'was' price, etc.)."""
    soup = BeautifulSoup(html, "html.parser")

    # Look for strikethrough or "was" price patterns
    selectors = [
        '[class*="original"]', '[class*="regular"]', '[class*="list"]',
        '[class*="was"]', '[class*="msrp"]', '[class*="strike"]',
        'del', 's',
    ]
    for sel in selectors:
        for el in soup.select(sel):
            text = el.get_text(strip=True)
            match = re.search(r"\$?([\d,]+\.?\d*)", text)
            if match:
                try:
                    val = float(match.group(1).replace(",", ""))
                    if val > 0:
                        return val
                except ValueError:
                    continue
    return None


def detect_discount_keywords(html):
    """Check page text for discount-related keywords."""
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text().lower()
    found = [kw for kw in DISCOUNT_KEYWORDS if kw in text]
    return found


# ---------------------------------------------------------------------------
# Discount detection
# ---------------------------------------------------------------------------
def compute_discount(current_price, original_price):
    """Return discount percentage if both prices available."""
    if original_price and current_price and original_price > current_price > 0:
        return round((1 - current_price / original_price) * 100, 1)
    return None


def check_discount(link, html, history, global_min_discount):
    """Check a single link for discount. Returns a result dict."""
    label = link.get("label", link["url"][:50])
    result = {
        "url": link["url"],
        "label": label,
        "current_price": None,
        "original_price": None,
        "discount_percent": None,
        "keywords_found": [],
        "method": None,
        "error": None,
        "is_discounted": False,
        "price_dropped": False,
        "history": {},
    }

    if html is None:
        result["error"] = "fetch_failed"
        return result

    # Extract current price
    current_price, method = extract_price(html)
    if current_price is None:
        result["error"] = "no_price_found"
        return result

    result["current_price"] = current_price
    result["method"] = method

    # Extract original price (prefer config value, fallback to page-scraped)
    config_original = link.get("original_price")
    page_original = extract_original_price(html)
    original_price = config_original or page_original
    result["original_price"] = original_price

    # Compute discount from original/sale
    discount_pct = compute_discount(current_price, original_price)
    result["discount_percent"] = discount_pct

    # Check discount keywords
    keywords_found = detect_discount_keywords(html)
    result["keywords_found"] = keywords_found

    # Check price history
    url_history = history.get(link["url"], {})
    last_price = url_history.get("last_price")
    price_dropped = False
    if last_price is not None and current_price < last_price:
        price_dropped = True
        history_drop_pct = round((1 - current_price / last_price) * 100, 1) if last_price > 0 else 0
        if discount_pct is None or history_drop_pct > discount_pct:
            discount_pct = history_drop_pct
            result["discount_percent"] = discount_pct
    result["price_dropped"] = price_dropped

    # Determine if this qualifies as a discount
    min_discount = link.get("min_discount_percent") or global_min_discount

    is_discounted = False
    if discount_pct is not None and discount_pct >= min_discount:
        is_discounted = True
    if keywords_found and (discount_pct is None or discount_pct < min_discount):
        pass
    if price_dropped:
        is_discounted = True

    result["is_discounted"] = is_discounted
    result["history"] = {
        "last_price": url_history.get("last_price"),
        "lowest_seen": url_history.get("lowest_seen"),
        "highest_seen": url_history.get("highest_seen"),
        "last_checked": url_history.get("last_checked"),
    }

    return result


# ---------------------------------------------------------------------------
# Notification
# ---------------------------------------------------------------------------
def send_notification(body, topic):
    url = f"https://ntfy.sh/{topic}"
    headers = {"Content-Type": "text/plain"}
    response = requests.post(url, data=body.encode("utf-8"), headers=headers)
    if response.status_code == 200:
        log("Notification sent successfully")
    else:
        log(f"Failed to send notification: {response.status_code}")


def format_discount_notification(results):
    """Format discount results into a notification message."""
    discounted = [r for r in results if r.get("is_discounted")]
    if not discounted:
        return None

    lines = []
    for r in discounted:
        price_str = f"${r['current_price']:.2f}" if r["current_price"] else "N/A"
        orig_str = f" (was ${r['original_price']:.2f})" if r.get("original_price") else ""
        disc_str = f" - {r['discount_percent']:.0f}% off" if r.get("discount_percent") else ""
        history = r.get("history", {})
        hist_note = ""
        if history.get("lowest_seen") and r["current_price"] == history["lowest_seen"]:
            hist_note = " (lowest seen!)"
        elif history.get("lowest_seen"):
            hist_note = f" (lowest: ${history['lowest_seen']:.2f})"

        lines.append(f"  {r['label']}: {price_str}{orig_str}{disc_str}{hist_note}")
        lines.append(f"  {r['url']}")
        lines.append("")

    header = f"DISCOUNT ALERT - {len(discounted)} item(s) on sale!"
    return header + "\n" + "\n".join(lines)


def format_summary(results, config):
    """Format daily summary notification."""
    now = datetime.now()
    time_label = "Morning" if now.hour < 12 else "Evening"
    discounted = [r for r in results if r.get("is_discounted")]
    errors = [r for r in results if r.get("error")]

    lines = [
        f"DAILY SUMMARY - {time_label} ({now.strftime('%I:%M %p')})",
        "=" * 40,
        f"Monitored: {len(results)} links",
        f"Discounts found: {len(discounted)}",
        f"Errors: {len(errors)}",
        "",
    ]

    for r in results:
        if r.get("error"):
            lines.append(f"  X {r['label']} - error: {r['error']}")
        elif r.get("is_discounted"):
            price_str = f"${r['current_price']:.2f}" if r["current_price"] else "N/A"
            disc_str = f" ({r['discount_percent']:.0f}% off)" if r.get("discount_percent") else ""
            lines.append(f"  ! {r['label']} - {price_str}{disc_str}")
        else:
            price_str = f"${r['current_price']:.2f}" if r["current_price"] else "N/A"
            lines.append(f"  - {r['label']} - {price_str} (no discount)")

    # Show lowest tracked
    lines.append("")
    lines.append("Price tracking highlights:")
    for r in results:
        hist = r.get("history", {})
        if hist.get("lowest_seen") and r["current_price"]:
            diff = r["current_price"] - hist["lowest_seen"]
            if diff > 0:
                lines.append(f"  {r['label']}: ${diff:.2f} above lowest (${hist['lowest_seen']:.2f})")
            elif diff == 0:
                lines.append(f"  {r['label']}: AT lowest (${hist['lowest_seen']:.2f})!")

    lines.append("=" * 40)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Scan loop
# ---------------------------------------------------------------------------
def scan_links(config, history):
    """Scan all links and return results. Updates history in-place."""
    links = config.get("links", [])
    global_min = config.get("min_discount_percent", DEFAULT_MIN_DISCOUNT_PERCENT)
    results = []

    for link in links:
        html = fetch_page(link["url"])
        result = check_discount(link, html, history, global_min)
        results.append(result)

        # Update history
        url = link["url"]
        now_str = datetime.now().isoformat()
        if url not in history:
            history[url] = {}
        entry = history[url]
        if result["current_price"] is not None:
            entry["last_price"] = result["current_price"]
            entry["last_checked"] = now_str
            if "lowest_seen" not in entry or result["current_price"] < entry["lowest_seen"]:
                entry["lowest_seen"] = result["current_price"]
            if "highest_seen" not in entry or result["current_price"] > entry["highest_seen"]:
                entry["highest_seen"] = result["current_price"]

    return results


# ---------------------------------------------------------------------------
# Summary scheduler thread
# ---------------------------------------------------------------------------
def summary_loop(config, history, history_path, topic, stop_event):
    """Send summaries at configured hours (e.g., 8am and 8pm)."""
    summary_hours = config.get("summary_hours", DEFAULT_SUMMARY_HOURS)
    log(f"Summary thread started (hours: {summary_hours})")

    while not stop_event.is_set():
        now = datetime.now()
        # Find next summary time
        next_summary = None
        for hour in sorted(summary_hours):
            candidate = now.replace(hour=hour, minute=0, second=0, microsecond=0)
            if candidate > now:
                next_summary = candidate
                break
        if next_summary is None:
            # Wrap to tomorrow
            tomorrow = now + timedelta(days=1)
            next_summary = tomorrow.replace(
                hour=min(summary_hours), minute=0, second=0, microsecond=0
            )

        wait_sec = (next_summary - now).total_seconds()
        log(f"Next summary at {next_summary.strftime('%Y-%m-%d %H:%M:%S')} (in {wait_sec:.0f}s)")
        stop_event.wait(wait_sec)
        if stop_event.is_set():
            break

        log("Sending scheduled summary...")
        results = scan_links(config, history)
        save_price_history(history, history_path)
        summary_msg = format_summary(results, config)
        send_notification(summary_msg, topic)


# ---------------------------------------------------------------------------
# Heartbeat thread
# ---------------------------------------------------------------------------
def heartbeat_loop(interval_sec, topic, regions_label, stop_event):
    log("Heartbeat thread started.")
    while not stop_event.is_set():
        stop_event.wait(interval_sec)
        if stop_event.is_set():
            break
        log("Heartbeat tick.")
        send_notification(
            f"Heartbeat - Lin Discount Bot is alive (checked {regions_label})",
            topic,
        )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(
        description="Lin Discount Bot - Monitor product URLs for discounts and price drops",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  python lin_discount_bot.py                        # Default: use config.json
  python lin_discount_bot.py -c myconfig.json       # Custom config file
  python lin_discount_bot.py -i 15                  # Check every 15 minutes
  python lin_discount_bot.py -l                     # Enable logging
  python lin_discount_bot.py --no-summary           # Disable 8am/8pm summaries
  python lin_discount_bot.py --summary-hours 7 19   # Summaries at 7am and 7pm
""",
    )
    parser.add_argument("-c", "--config", type=str, default=DEFAULT_CONFIG,
                        help=f"Config file path (default: {DEFAULT_CONFIG})")
    parser.add_argument("-i", "--interval", type=int, default=None,
                        help="Override check interval in minutes")
    parser.add_argument("-l", "--log", action="store_true",
                        help="Enable logging to log folder")
    parser.add_argument("-d", "--logdir", type=str, default=DEFAULT_LOG_DIR,
                        help=f"Log directory (default: {DEFAULT_LOG_DIR})")
    parser.add_argument("-b", "--heartbeat", type=int, default=None,
                        help="Override heartbeat interval in minutes")
    parser.add_argument("-q", "--quiet", action="store_true",
                        help="Suppress no-change notifications")
    parser.add_argument("--no-summary", action="store_true",
                        help="Disable 8am/8pm daily summaries")
    parser.add_argument("--summary-hours", nargs="+", type=int, default=None,
                        help="Custom summary hours (default: 8 20)")
    parser.add_argument("--history-path", type=str, default="price_history.json",
                        help="Price history file path (default: ./price_history.json)")
    args = parser.parse_args()

    # Load config
    config = load_config(args.config)

    # Apply CLI overrides
    if args.interval is not None:
        config["check_interval_minutes"] = args.interval
    if args.heartbeat is not None:
        config["heartbeat_interval_minutes"] = args.heartbeat
    if args.quiet:
        config["quiet_mode"] = True
    if args.no_summary:
        config["summary_hours"] = []
    if args.summary_hours is not None:
        config["summary_hours"] = args.summary_hours

    log_enabled = args.log or config.get("log_enabled", False)
    log_dir = args.logdir or config.get("log_dir", DEFAULT_LOG_DIR)
    setup_logging(log_enabled, log_dir)

    topic = config.get("ntfy_topic", "lin_discount_bot")
    interval_min = config.get("check_interval_minutes", DEFAULT_CHECK_INTERVAL)
    heartbeat_min = config.get("heartbeat_interval_minutes", DEFAULT_HEARTBEAT_INTERVAL)
    quiet_mode = config.get("quiet_mode", False)
    summary_hours = config.get("summary_hours", DEFAULT_SUMMARY_HOURS)
    links = config.get("links", [])
    history_path = args.history_path

    log(f"Bot starting... (interval: {interval_min}min, heartbeat: {heartbeat_min}min, "
        f"links: {len(links)}, summary hours: {summary_hours}, quiet: {quiet_mode})")

    if not links:
        log("No links configured. Add links to config.json and restart.", "error")
        return

    history = load_price_history(history_path)
    stop_event = threading.Event()

    # Start heartbeat
    heartbeat_sec = heartbeat_min * 60
    heartbeat_thread = threading.Thread(
        target=heartbeat_loop,
        args=(heartbeat_sec, topic, f"{len(links)} links", stop_event),
        daemon=True,
    )
    heartbeat_thread.start()

    # Start summary thread
    if summary_hours:
        summary_thread = threading.Thread(
            target=summary_loop,
            args=(config, history, history_path, topic, stop_event),
            daemon=True,
        )
        summary_thread.start()

    # Startup scan + summary
    log("Running startup scan...")
    startup_results = scan_links(config, history)
    save_price_history(history, history_path)
    startup_summary = format_summary(startup_results, config)
    send_notification(startup_summary, topic)

    # Main scan loop
    interval_sec = interval_min * 60
    last_notified = {}  # url -> last notified price

    try:
        while True:
            log(f"Scanning {len(links)} links...")
            results = scan_links(config, history)
            save_price_history(history, history_path)

            # Determine what to notify
            discounted = [r for r in results if r.get("is_discounted")]
            new_discounts = []
            for r in discounted:
                url = r["url"]
                last_price = last_notified.get(url)
                if last_price is None or r["current_price"] != last_price:
                    new_discounts.append(r)

            if new_discounts:
                msg = format_discount_notification(new_discounts)
                if msg:
                    send_notification(msg, topic)
                for r in new_discounts:
                    last_notified[r["url"]] = r["current_price"]
            elif not quiet_mode:
                errors = [r for r in results if r.get("error")]
                if errors:
                    err_summary = ", ".join(f"{r['label']}: {r['error']}" for r in errors)
                    log(f"Scan complete. Errors: {err_summary}")
                else:
                    log("Scan complete. No discounts found.")

            log(f"Sleeping {interval_min} minutes...")
            time.sleep(interval_sec)
    except KeyboardInterrupt:
        stop_event.set()
        log("Bot stopped.")


if __name__ == "__main__":
    main()
