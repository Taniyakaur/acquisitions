"""Fetch the numbers the acquisition calculator needs for a ticker.

- Share price (and Yahoo's own market cap, as a cross-check): Yahoo Finance,
  via yfinance.
- Shares outstanding, cash, debt, preferred stock, minority interest: the
  company's latest 10-K, read from the SEC's free EDGAR "company facts" API
  (the structured data behind every 10-K, so no PDF parsing is needed).
"""

import os
from datetime import datetime, timezone
from functools import lru_cache

import requests
import yfinance as yf

# The SEC asks every automated client to identify itself with a name and
# contact email. Set SEC_USER_AGENT to your own, e.g. "My Calc you@example.com".
SEC_HEADERS = {
    "User-Agent": os.environ.get(
        "SEC_USER_AGENT", "acquisition-calculator contact@example.com"
    )
}

TEN_K_FORMS = {"10-K", "10-K/A"}

# If price × 10-K shares and Yahoo's market cap differ by more than this,
# warn: usually a share-class mismatch.
MARKET_CAP_TOLERANCE = 0.15


def _tags(*names, taxonomy="us-gaap", unit="USD"):
    return [(taxonomy, n, unit) for n in names]


SHARES = (_tags("EntityCommonStockSharesOutstanding", taxonomy="dei", unit="shares")
          + _tags("CommonStockSharesOutstanding", unit="shares"))
CASH = _tags("CashAndCashEquivalentsAtCarryingValue",
             "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents")
LTD_NONCURRENT = _tags("LongTermDebtNoncurrent")
LTD_CURRENT = _tags("LongTermDebtCurrent")
LTD_TOTAL = _tags("LongTermDebt")  # already includes the current portion
# First one found is used, so commercial paper isn't counted twice when it's
# already inside short-term borrowings.
SHORT_TERM = _tags("ShortTermBorrowings", "CommercialPaper")
PREFERRED = _tags("PreferredStockValue")
MINORITY = _tags("MinorityInterest")


class DataError(Exception):
    """A problem worth showing to the user as-is."""


def money(v):
    for size, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if abs(v) >= size:
            return f"${v / size:,.2f}{suffix}"
    return f"${v:,.0f}"


# ---------------------------------------------------------------- network

def get_price(ticker):
    t = yf.Ticker(ticker)
    price = market_cap = None
    try:
        price = t.fast_info["last_price"]
        market_cap = t.fast_info["market_cap"]
    except Exception:
        pass
    if not price:
        hist = t.history(period="5d")
        if not hist.empty:
            price = float(hist["Close"].iloc[-1])
    if not price:
        raise DataError(f"Yahoo Finance has no price for {ticker}.")
    return {
        "price": float(price),
        "market_cap": float(market_cap) if market_cap else None,
        "as_of": datetime.now(timezone.utc).isoformat(timespec="minutes"),
    }


@lru_cache(maxsize=1)
def _ticker_map():
    r = requests.get("https://www.sec.gov/files/company_tickers.json",
                     headers=SEC_HEADERS, timeout=20)
    r.raise_for_status()
    return {row["ticker"].upper(): (row["cik_str"], row["title"])
            for row in r.json().values()}


def get_cik(ticker):
    hit = _ticker_map().get(ticker.upper().replace(".", "-"))
    if not hit:
        raise DataError(f"{ticker} isn't in the SEC's list of US-listed companies.")
    return hit


def fetch_company_facts(cik):
    r = requests.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json",
                     headers=SEC_HEADERS, timeout=30)
    if r.status_code == 404:
        raise DataError("The SEC has no financial data for this company.")
    r.raise_for_status()
    return r.json().get("facts", {})


# ---------------------------------------------------------------- parsing

def _entries(facts, taxonomy, tag, unit):
    entries = facts.get(taxonomy, {}).get(tag, {}).get("units", {}).get(unit, [])
    return [e for e in entries if e.get("form") in TEN_K_FORMS]


def _latest(facts, candidates):
    """Most recent 10-K value across the candidate tags.

    Returns (value, entry, tag), or (None, None, None). Entries reported in
    the same filing for the same date are summed, which covers companies with
    several share classes.
    """
    best = None
    for taxonomy, tag, unit in candidates:
        entries = _entries(facts, taxonomy, tag, unit)
        if not entries:
            continue
        top = max(entries, key=lambda e: (e["filed"], e["end"]))
        value = sum(e["val"] for e in entries
                    if e["accn"] == top["accn"] and e["end"] == top["end"])
        rank = (top["filed"], top["end"])
        if best is None or rank > best[0]:
            best = (rank, value, top, tag)
    return best[1:] if best else (None, None, None)


def _value_in(facts, candidates, accn, end):
    """Value of the first candidate tag reported in filing `accn` for date `end`.

    Returns (value, tag), or (None, None) if none of the tags is in that
    filing, so a number last reported years ago is never picked up.
    """
    for taxonomy, tag, unit in candidates:
        same = [e["val"] for e in _entries(facts, taxonomy, tag, unit)
                if e["accn"] == accn and e["end"] == end]
        if same:
            return sum(same), tag
    return None, None


def _filing_url(cik, accn):
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/"


def _source(cik, entry):
    return {
        "as_of": entry["end"],
        "filed": entry["filed"],
        "fiscal_year": entry.get("fy"),
        "url": _filing_url(cik, entry["accn"]),
    }


def parse_10k(facts, cik):
    """Pull the calculator's inputs out of a company-facts dict.

    Balance-sheet items all come from one filing and one date: the latest
    10-K's balance sheet. Shares come from the cover page of the latest 10-K.
    """
    out, warnings = {}, []

    value, entry, tag = _latest(facts, SHARES)
    if entry:
        out["shares"] = {"value": value, "tag": tag, **_source(cik, entry)}
    else:
        out["shares"] = None
        warnings.append("Shares outstanding not found in any 10-K; entered as 0.")

    # Anchor: the latest 10-K balance sheet, found via cash (or debt).
    _, anchor, _ = _latest(facts, CASH)
    if anchor is None:
        _, anchor, _ = _latest(facts, LTD_NONCURRENT + LTD_TOTAL)
    if anchor is None:
        if out["shares"] is None:
            raise DataError(
                "No 10-K data found. Foreign companies file a 20-F instead, "
                "so enter their numbers by hand."
            )
        warnings.append("No 10-K balance sheet found; cash and debt entered as 0.")
        for k in ("cash", "debt", "preferred", "minority_interest"):
            out[k] = None
        return out, warnings

    accn, end = anchor["accn"], anchor["end"]
    src = _source(cik, anchor)
    get = lambda tags: _value_in(facts, tags, accn, end)

    cash, cash_tag = get(CASH)
    if cash is None:
        warnings.append("Cash not reported on the latest 10-K balance sheet; entered as 0.")
    out["cash"] = {"value": cash or 0, "tag": cash_tag, **src}

    parts = []
    noncurrent, _ = get(LTD_NONCURRENT)
    if noncurrent is not None:
        parts.append(("Long-term debt", noncurrent))
        current, _ = get(LTD_CURRENT)
        if current is not None:
            parts.append(("Current portion of long-term debt", current))
    else:
        total_ltd, _ = get(LTD_TOTAL)
        if total_ltd is not None:
            parts.append(("Long-term debt (incl. current portion)", total_ltd))
    short, short_tag = get(SHORT_TERM)
    if short is not None:
        parts.append(("Commercial paper" if short_tag == "CommercialPaper"
                      else "Short-term borrowings", short))
    if not parts:
        warnings.append("No debt reported on the latest 10-K balance sheet; entered as 0.")
    out["debt"] = {
        "value": sum(v for _, v in parts),
        "parts": [{"label": label, "value": v} for label, v in parts],
        **src,
    }

    # Most companies have neither; not reported simply means 0.
    for key, tags in (("preferred", PREFERRED), ("minority_interest", MINORITY)):
        v, t = get(tags)
        out[key] = {"value": v or 0, "reported": v is not None, "tag": t, **src}

    return out, warnings


# ---------------------------------------------------------------- entry point

def lookup(ticker):
    ticker = ticker.strip().upper().replace(".", "-")
    if not ticker:
        raise DataError("Enter a ticker.")
    cik, name = get_cik(ticker)
    facts, warnings = parse_10k(fetch_company_facts(cik), cik)
    price = get_price(ticker)

    shares = facts["shares"]["value"] if facts["shares"] else None
    market_cap = price["price"] * shares if shares else None
    yahoo = price["market_cap"]
    if market_cap and yahoo and abs(market_cap - yahoo) / yahoo > MARKET_CAP_TOLERANCE:
        warnings.append(
            f"Yahoo reports a market cap of {money(yahoo)} vs {money(market_cap)} "
            "calculated. The 10-K share count may cover a different share class, "
            "so check shares outstanding."
        )
    return {
        "ticker": ticker,
        "name": name,
        "cik": cik,
        "price": price,
        "facts": facts,
        "market_cap": market_cap,
        "yahoo_market_cap": yahoo,
        "warnings": warnings,
    }


if __name__ == "__main__":
    import json, sys
    print(json.dumps(lookup(sys.argv[1] if len(sys.argv) > 1 else "AAPL"), indent=2))
