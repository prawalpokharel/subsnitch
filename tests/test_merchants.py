import pytest

from subsnitch import merchants


@pytest.mark.parametrize("raw,want", [
    ("NETFLIX.COM 866-579-7172 CA", "NETFLIX.COM"),
    ("KROGER #0432 AUSTIN TX", "KROGER"),
    ("AMZN Mktp US*2X4Y67Z90 Amzn.com/bill WA", "AMZN MKTP US"),
    ("SQ *BLUE BOTTLE COFFEE Oakland CA", "BLUE BOTTLE COFFEE"),
    ("SHELL OIL 57444123400 AUSTIN TX", "SHELL OIL"),
    ("Audible*2K4GH1XY3 Amzn.com/bill NJ", "AUDIBLE"),
    ("CHECKCARD 0412 PLANET FITNESS AUSTIN TX 24055234103000123456789", "PLANET FITNESS"),
    ("IRONWORKS CLIMBING GYM  ROUND ROCK   TX", "IRONWORKS CLIMBING GYM"),
    ("POS DEBIT TRADER JOE S #188 AUSTIN TX", "TRADER JOE S"),
    ("TST* THE SALTY PIG", "THE SALTY PIG"),
    ("PAYPAL *HULU 402-935-7733 CA", "HULU"),
])
def test_normalize(raw, want):
    assert merchants.normalize(raw) == want


@pytest.mark.parametrize("raw,name", [
    ("NETFLIX.COM 866-579-7172 CA", "Netflix"),
    ("PAYPAL *HULU 402-935-7733 CA", "Hulu"),
    ("GOOGLE *YouTubePremium g.co/helppay# CA", "YouTube Premium"),
    ("APPLE.COM/BILL 866-712-7753 CA", "Apple (App Store, iCloud, Apple TV+)"),
    ("AMAZON PRIME*2Y4KL0PQ3 Amzn.com/bill WA", "Amazon Prime"),
    ("UBER *ONE MEMBERSHIP", "Uber One"),
])
def test_known_merchants(raw, name):
    assert merchants.lookup(raw).name == name


@pytest.mark.parametrize("raw", ["UBER *TRIP HELP.UBER.COM CA", "AMZN Mktp US*2X4Y67Z90 Amzn.com/bill WA",
                                  "KROGER #0432 AUSTIN TX", "SHELL OIL 57444123400 AUSTIN TX"])
def test_everyday_shops_are_not_known_subscriptions(raw):
    assert merchants.lookup(raw) is None
    assert merchants.is_everyday(raw)


def test_bundled_cancel_links_are_https():
    for k in merchants.KNOWN:
        assert k.cancel_url is None or k.cancel_url.startswith("https://")
