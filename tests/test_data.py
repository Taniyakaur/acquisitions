"""Unit tests for the 10-K parsing in data.py. No network access."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import data  # noqa: E402

CIK = 123
NEW = {"accn": "0001-26-000001", "filed": "2026-02-01", "end": "2025-12-31", "fy": 2025}
OLD = {"accn": "0001-25-000001", "filed": "2025-02-01", "end": "2024-12-31", "fy": 2024}


def entry(val, filing=NEW, form="10-K", end=None):
    return {"val": val, "form": form, "accn": filing["accn"], "filed": filing["filed"],
            "end": end or filing["end"], "fy": filing["fy"]}


def facts(**tags):
    """facts(CashAndCashEquivalentsAtCarryingValue=[entry(...)], ...) -> company-facts dict.

    Share tags go under the right taxonomy/unit automatically.
    """
    out = {"us-gaap": {}, "dei": {}}
    for tag, entries in tags.items():
        if tag == "EntityCommonStockSharesOutstanding":
            out["dei"][tag] = {"units": {"shares": entries}}
        elif tag == "CommonStockSharesOutstanding":
            out["us-gaap"][tag] = {"units": {"shares": entries}}
        else:
            out["us-gaap"][tag] = {"units": {"USD": entries}}
    return out


# ---------------------------------------------------------------- _latest

def test_latest_prefers_newest_filing_across_fallback_tags():
    f = facts(
        CashAndCashEquivalentsAtCarryingValue=[entry(100, OLD)],
        CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents=[entry(250, NEW)],
    )
    value, e, tag = data._latest(f, data.CASH)
    assert value == 250
    assert tag == "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"


def test_latest_ignores_10q_entries():
    later_q = {"accn": "0001-26-000009", "filed": "2026-05-01", "end": "2026-03-31", "fy": 2026}
    f = facts(CashAndCashEquivalentsAtCarryingValue=[entry(100), entry(999, later_q, form="10-Q")])
    value, _, _ = data._latest(f, data.CASH)
    assert value == 100


def test_latest_sums_share_classes_in_one_filing():
    f = facts(EntityCommonStockSharesOutstanding=[
        entry(5_000, end="2026-01-20"), entry(800, end="2026-01-20"),  # class A + B
        entry(4_900, OLD),
    ])
    value, _, _ = data._latest(f, data.SHARES)
    assert value == 5_800


# ---------------------------------------------------------------- parse_10k

def base(**extra):
    return facts(
        EntityCommonStockSharesOutstanding=[entry(1_000, end="2026-01-20")],
        CashAndCashEquivalentsAtCarryingValue=[entry(50), entry(40, OLD)],
        **extra,
    )


def test_total_debt_sums_noncurrent_current_and_short_term():
    out, warnings = data.parse_10k(base(
        LongTermDebtNoncurrent=[entry(300)],
        LongTermDebtCurrent=[entry(20)],
        CommercialPaper=[entry(5)],
    ), CIK)
    assert out["debt"]["value"] == 325
    assert [p["label"] for p in out["debt"]["parts"]] == [
        "Long-term debt", "Current portion of long-term debt", "Commercial paper"]
    assert warnings == []


def test_long_term_debt_total_does_not_add_current_portion_again():
    out, _ = data.parse_10k(base(
        LongTermDebt=[entry(320)],          # already includes the 20 below
        LongTermDebtCurrent=[entry(20)],
    ), CIK)
    assert out["debt"]["value"] == 320


def test_short_term_borrowings_win_over_commercial_paper():
    out, _ = data.parse_10k(base(
        LongTermDebtNoncurrent=[entry(300)],
        ShortTermBorrowings=[entry(12)],    # includes the commercial paper
        CommercialPaper=[entry(5)],
    ), CIK)
    assert out["debt"]["value"] == 312


def test_balance_sheet_items_come_from_latest_10k_only():
    out, _ = data.parse_10k(base(
        LongTermDebtNoncurrent=[entry(300), entry(280, OLD)],
        PreferredStockValue=[entry(75, OLD)],   # stale: redeemed since
        MinorityInterest=[entry(9)],
    ), CIK)
    assert out["cash"]["value"] == 50
    assert out["debt"]["value"] == 300
    assert out["preferred"]["value"] == 0
    assert out["preferred"]["reported"] is False
    assert out["minority_interest"]["value"] == 9
    assert out["minority_interest"]["reported"] is True


def test_missing_debt_is_a_warning_not_an_error():
    out, warnings = data.parse_10k(base(), CIK)
    assert out["debt"]["value"] == 0
    assert any("No debt" in w for w in warnings)


def test_no_10k_data_raises():
    with pytest.raises(data.DataError, match="20-F"):
        data.parse_10k(facts(), CIK)


def test_source_link_points_at_filing():
    out, _ = data.parse_10k(base(), CIK)
    assert out["cash"]["url"] == "https://www.sec.gov/Archives/edgar/data/123/000126000001/"
    assert out["cash"]["as_of"] == "2025-12-31"


# ---------------------------------------------------------------- lookup

@pytest.fixture
def offline(monkeypatch):
    def setup(yahoo_market_cap):
        monkeypatch.setattr(data, "get_cik", lambda t: (CIK, "Test Co"))
        monkeypatch.setattr(data, "fetch_company_facts",
                            lambda cik: base(LongTermDebtNoncurrent=[entry(300)]))
        monkeypatch.setattr(data, "get_price", lambda t: {
            "price": 10.0, "market_cap": yahoo_market_cap, "as_of": "2026-12-03T00:00+00:00"})
    return setup


def test_lookup_computes_market_cap(offline):
    offline(yahoo_market_cap=10_100)
    r = data.lookup(" test.b ")
    assert r["ticker"] == "TEST-B"
    assert r["market_cap"] == 10_000
    assert r["warnings"] == []


def test_lookup_warns_when_yahoo_market_cap_disagrees(offline):
    offline(yahoo_market_cap=25_000)
    r = data.lookup("TEST")
    assert any("different share class" in w for w in r["warnings"])


def test_lookup_rejects_blank_ticker():
    with pytest.raises(data.DataError):
        data.lookup("  ")
