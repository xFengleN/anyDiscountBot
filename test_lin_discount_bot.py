import json
import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from datetime import datetime

import lin_discount_bot as bot


# ---------------------------------------------------------------------------
# Test constants / sample HTML
# ---------------------------------------------------------------------------
SAMPLE_JSON_LD_HTML = """
<html><head>
<script type="application/ld+json">
{"@type": "Product", "name": "Widget", "offers": {"@type": "Offer", "price": "29.99"}}
</script>
</head><body><h1>Widget</h1></body></html>
"""

SAMPLE_META_HTML = """
<html><head>
<meta property="og:price:amount" content="49.99">
<meta property="og:price:currency" content="USD">
</head><body><h1>Gadget</h1></body></html>
"""

SAMPLE_CSS_SALE_HTML = """
<html><head></head><body>
<span class="sale-price">$199.99</span>
<span class="original-price"><del>$349.99</del></span>
</body></html>
"""

SAMPLE_DISCOUNT_KEYWORDS_HTML = """
<html><head></head><body>
<h1>Big Sale!</h1>
<p>This item is on clearance. Save 30% off!</p>
<span class="price">$79.99</span>
</body></html>
"""

SAMPLE_NO_DISCOUNT_HTML = """
<html><head></head><body>
<h1>Regular Item</h1>
<p>Normal price, nothing special here.</p>
<span class="price">$100.00</span>
</body></html>
"""

SAMPLE_STRIKE_HTML = """
<html><head></head><body>
<span class="current-price">$59.99</span>
<del>$99.99</del>
</body></html>
"""


class TestConstants(unittest.TestCase):
    def test_default_values(self):
        self.assertEqual(bot.DEFAULT_CHECK_INTERVAL, 30)
        self.assertEqual(bot.DEFAULT_HEARTBEAT_INTERVAL, 60)
        self.assertEqual(bot.DEFAULT_MIN_DISCOUNT_PERCENT, 5)
        self.assertEqual(bot.DEFAULT_SUMMARY_HOURS, [8, 20])
        self.assertIsInstance(bot.DISCOUNT_KEYWORDS, list)
        self.assertIn("sale", bot.DISCOUNT_KEYWORDS)


class TestLoadConfig(unittest.TestCase):
    def test_load_valid_config(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump({"ntfy_topic": "test_topic", "links": []}, f)
            f.flush()
            path = f.name
        try:
            config = bot.load_config(path)
            self.assertEqual(config["ntfy_topic"], "test_topic")
            self.assertEqual(config["links"], [])
        finally:
            os.unlink(path)

    def test_save_and_load_config(self):
        path = tempfile.mktemp(suffix=".json")
        try:
            original = {"ntfy_topic": "roundtrip", "check_interval_minutes": 15}
            bot.save_config(path, original)
            loaded = bot.load_config(path)
            self.assertEqual(loaded, original)
        finally:
            if os.path.exists(path):
                os.unlink(path)


class TestPriceHistory(unittest.TestCase):
    def test_load_nonexistent_returns_empty(self):
        result = bot.load_price_history("/tmp/nonexistent_price_history_test.json")
        self.assertEqual(result, {})

    def test_save_and_load_history(self):
        path = tempfile.mktemp(suffix=".json")
        try:
            history = {"https://example.com": {"last_price": 29.99, "lowest_seen": 24.99}}
            bot.save_price_history(history, path)
            loaded = bot.load_price_history(path)
            self.assertEqual(loaded["https://example.com"]["last_price"], 29.99)
            self.assertEqual(loaded["https://example.com"]["lowest_seen"], 24.99)
        finally:
            if os.path.exists(path):
                os.unlink(path)


class TestExtractJsonLd(unittest.TestCase):
    def test_extracts_price(self):
        price, method = bot._extract_from_json_ld(SAMPLE_JSON_LD_HTML)
        self.assertEqual(price, 29.99)
        self.assertEqual(method, "json-ld")

    def test_no_json_ld(self):
        price, method = bot._extract_from_json_ld("<html><body>empty</body></html>")
        self.assertIsNone(price)
        self.assertIsNone(method)


class TestExtractMeta(unittest.TestCase):
    def test_extracts_price(self):
        price, method = bot._extract_from_meta(SAMPLE_META_HTML)
        self.assertEqual(price, 49.99)
        self.assertEqual(method, "meta")

    def test_no_meta(self):
        price, method = bot._extract_from_meta("<html><body>empty</body></html>")
        self.assertIsNone(price)


class TestExtractCssPatterns(unittest.TestCase):
    def test_extracts_sale_price(self):
        price, method = bot._extract_from_css_patterns(SAMPLE_CSS_SALE_HTML)
        self.assertEqual(price, 199.99)
        self.assertIn("css:", method)

    def test_no_matching_css(self):
        price, method = bot._extract_from_css_patterns("<html><body>nothing</body></html>")
        self.assertIsNone(price)


class TestExtractRegex(unittest.TestCase):
    def test_extracts_dollar_amount(self):
        price, method = bot._extract_from_regex(SAMPLE_NO_DISCOUNT_HTML)
        self.assertEqual(price, 100.00)
        self.assertEqual(method, "regex")

    def test_no_dollar_amounts(self):
        price, method = bot._extract_from_regex("<html><body>no prices here</body></html>")
        self.assertIsNone(price)


class TestExtractPrice(unittest.TestCase):
    def test_tries_all_strategies(self):
        price, method = bot.extract_price(SAMPLE_JSON_LD_HTML)
        self.assertEqual(price, 29.99)

    def test_meta_fallback(self):
        price, method = bot.extract_price(SAMPLE_META_HTML)
        self.assertEqual(price, 49.99)

    def test_css_fallback(self):
        price, method = bot.extract_price(SAMPLE_CSS_SALE_HTML)
        self.assertEqual(price, 199.99)

    def test_regex_fallback(self):
        price, method = bot.extract_price(SAMPLE_NO_DISCOUNT_HTML)
        self.assertEqual(price, 100.00)

    def test_nothing_found(self):
        price, method = bot.extract_price("<html><body>no prices</body></html>")
        self.assertIsNone(price)


class TestExtractOriginalPrice(unittest.TestCase):
    def test_strikethrough(self):
        price = bot.extract_original_price(SAMPLE_STRIKE_HTML)
        self.assertEqual(price, 99.99)

    def test_css_original(self):
        price = bot.extract_original_price(SAMPLE_CSS_SALE_HTML)
        self.assertEqual(price, 349.99)

    def test_no_original(self):
        price = bot.extract_original_price(SAMPLE_NO_DISCOUNT_HTML)
        self.assertIsNone(price)


class TestDetectDiscountKeywords(unittest.TestCase):
    def test_finds_keywords(self):
        keywords = bot.detect_discount_keywords(SAMPLE_DISCOUNT_KEYWORDS_HTML)
        self.assertIn("sale", keywords)
        self.assertIn("clearance", keywords)
        self.assertIn("save", keywords)
        self.assertIn("off", keywords)

    def test_no_keywords(self):
        keywords = bot.detect_discount_keywords(SAMPLE_NO_DISCOUNT_HTML)
        self.assertEqual(keywords, [])


class TestComputeDiscount(unittest.TestCase):
    def test_valid_discount(self):
        pct = bot.compute_discount(70.0, 100.0)
        self.assertEqual(pct, 30.0)

    def test_no_discount(self):
        pct = bot.compute_discount(100.0, 100.0)
        self.assertIsNone(pct)

    def test_higher_current(self):
        pct = bot.compute_discount(120.0, 100.0)
        self.assertIsNone(pct)

    def test_none_prices(self):
        self.assertIsNone(bot.compute_discount(None, 100.0))
        self.assertIsNone(bot.compute_discount(50.0, None))
        self.assertIsNone(bot.compute_discount(None, None))

    def test_zero_original(self):
        self.assertIsNone(bot.compute_discount(50.0, 0))


class TestCheckDiscount(unittest.TestCase):
    def setUp(self):
        self.link = {
            "url": "https://example.com/product",
            "label": "Test Product",
            "target_price": None,
            "min_discount_percent": None,
        }
        self.history = {}

    def test_discount_from_original_price(self):
        result = bot.check_discount(self.link, SAMPLE_CSS_SALE_HTML, self.history, 5)
        self.assertTrue(result["is_discounted"])
        self.assertEqual(result["current_price"], 199.99)
        self.assertEqual(result["original_price"], 349.99)
        self.assertGreater(result["discount_percent"], 40)

    def test_fetch_failed(self):
        result = bot.check_discount(self.link, None, self.history, 5)
        self.assertFalse(result["is_discounted"])
        self.assertEqual(result["error"], "fetch_failed")

    def test_no_price_found(self):
        html = "<html><body>no prices</body></html>"
        result = bot.check_discount(self.link, html, self.history, 5)
        self.assertFalse(result["is_discounted"])
        self.assertEqual(result["error"], "no_price_found")

    def test_price_drops_below_last(self):
        self.history["https://example.com/product"] = {"last_price": 250.00}
        result = bot.check_discount(self.link, SAMPLE_NO_DISCOUNT_HTML, self.history, 5)
        self.assertTrue(result["price_dropped"])
        self.assertTrue(result["is_discounted"])

    def test_original_price_triggers(self):
        link = {**self.link, "original_price": 200.0}
        result = bot.check_discount(link, SAMPLE_NO_DISCOUNT_HTML, self.history, 5)
        self.assertTrue(result["is_discounted"])
        self.assertEqual(result["discount_percent"], 50.0)

    def test_no_discount_qualifies(self):
        link = {**self.link, "min_discount_percent": 50}
        result = bot.check_discount(link, SAMPLE_STRIKE_HTML, self.history, 50)
        self.assertFalse(result["is_discounted"])

    def test_history_updated(self):
        self.history["https://example.com/product"] = {"last_price": 200.00, "lowest_seen": 180.00, "highest_seen": 300.00}
        result = bot.check_discount(self.link, SAMPLE_NO_DISCOUNT_HTML, self.history, 5)
        self.assertEqual(result["history"]["last_price"], 200.00)
        self.assertEqual(result["history"]["lowest_seen"], 180.00)


class TestScanLinks(unittest.TestCase):
    @patch("lin_discount_bot.fetch_page")
    def test_scan_updates_history(self, mock_fetch):
        mock_fetch.return_value = SAMPLE_JSON_LD_HTML
        config = {
            "links": [{"url": "https://example.com/a", "label": "A"}],
            "min_discount_percent": 5,
        }
        history = {}
        results = bot.scan_links(config, history)
        self.assertEqual(len(results), 1)
        self.assertIn("https://example.com/a", history)
        self.assertEqual(history["https://example.com/a"]["last_price"], 29.99)

    @patch("lin_discount_bot.fetch_page")
    def test_scan_with_fetch_failure(self, mock_fetch):
        mock_fetch.return_value = None
        config = {
            "links": [{"url": "https://example.com/b", "label": "B"}],
            "min_discount_percent": 5,
        }
        history = {}
        results = bot.scan_links(config, history)
        self.assertEqual(results[0]["error"], "fetch_failed")


class TestFormatDiscountNotification(unittest.TestCase):
    def test_with_discounts(self):
        results = [
            {"is_discounted": True, "label": "Widget", "current_price": 19.99,
             "original_price": 39.99, "discount_percent": 50, "url": "https://x.com",
             "history": {}},
        ]
        msg = bot.format_discount_notification(results)
        self.assertIn("DISCOUNT ALERT", msg)
        self.assertIn("Widget", msg)
        self.assertIn("$19.99", msg)

    def test_no_discounts(self):
        results = [{"is_discounted": False}]
        msg = bot.format_discount_notification(results)
        self.assertIsNone(msg)


class TestFormatSummary(unittest.TestCase):
    def test_summary_content(self):
        config = {}
        results = [
            {"is_discounted": True, "label": "Sale Item", "current_price": 9.99,
             "original_price": 19.99, "discount_percent": 50, "url": "https://x.com",
             "error": None, "history": {"lowest_seen": 9.99}},
            {"is_discounted": False, "label": "Full Price", "current_price": 49.99,
             "url": "https://y.com", "error": None, "history": {}},
        ]
        msg = bot.format_summary(results, config)
        self.assertIn("DAILY SUMMARY", msg)
        self.assertIn("Monitored: 2 links", msg)
        self.assertIn("Discounts found: 1", msg)
        self.assertIn("Sale Item", msg)
        self.assertIn("Full Price", msg)

    def test_summary_with_errors(self):
        config = {}
        results = [
            {"is_discounted": False, "label": "Broken", "current_price": None,
             "url": "https://z.com", "error": "fetch_failed", "history": {}},
        ]
        msg = bot.format_summary(results, config)
        self.assertIn("Errors: 1", msg)
        self.assertIn("Broken", msg)


class TestNotification(unittest.TestCase):
    @patch("lin_discount_bot.requests.post")
    def test_send_notification_success(self, mock_post):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_post.return_value = mock_response
        bot.send_notification("test message", "test_topic")
        mock_post.assert_called_once()
        call_args = mock_post.call_args
        self.assertIn("test_topic", call_args[0][0])

    @patch("lin_discount_bot.requests.post")
    def test_send_notification_failure(self, mock_post):
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_post.return_value = mock_response
        # Should not raise
        bot.send_notification("test message", "test_topic")


class TestFetchPage(unittest.TestCase):
    @patch("lin_discount_bot.requests.get")
    def test_success(self, mock_get):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = "<html>ok</html>"
        mock_get.return_value = mock_response
        result = bot.fetch_page("https://example.com")
        self.assertEqual(result, "<html>ok</html>")

    @patch("lin_discount_bot.requests.get")
    def test_http_error(self, mock_get):
        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_get.return_value = mock_response
        result = bot.fetch_page("https://example.com")
        self.assertIsNone(result)

    @patch("lin_discount_bot.requests.get")
    def test_timeout(self, mock_get):
        import requests as req
        mock_get.side_effect = req.exceptions.Timeout()
        result = bot.fetch_page("https://example.com")
        self.assertIsNone(result)


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------
def run_tests():
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for name, obj in globals().items():
        if isinstance(obj, type) and issubclass(obj, unittest.TestCase) and obj is not unittest.TestCase:
            suite.addTests(loader.loadTestsFromTestCase(obj))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return result


if __name__ == "__main__":
    run_tests()
