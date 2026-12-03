# Acquisition Cost Calculator

Type a ticker and see what it would cost to buy the company.

## Run it

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
export SEC_USER_AGENT="Your Name you@example.com"   # the SEC asks for a contact
.venv/bin/python server.py
```

Then open http://localhost:5050.

## Host it (Render)

`render.yaml` sets up a free Render web service. On render.com choose
**New → Blueprint**, pick this GitHub repo, and enter `SEC_USER_AGENT` when
asked. Every push to `main` redeploys. Lookups are cached for 10 minutes.

## Where the numbers come from

| Number | Source |
|---|---|
| Share price | Yahoo Finance (via `yfinance`) |
| Shares outstanding | Cover page of the latest **10-K** |
| Cash, debt, preferred stock, minority interest | Balance sheet of the latest **10-K** |

A **10-K** is the annual report every US public company must file with the SEC
(Securities and Exchange Commission). The app reads its numbers from the SEC's
free EDGAR API, so you never open the PDF. Each number links to the filing it
came from, and all balance-sheet numbers come from the same filing and date.

**Total debt** = long-term debt + the current portion of long-term debt +
short-term borrowings (or commercial paper, if that's all that's reported).

The app also compares its market cap with Yahoo's own figure and warns you
if they differ by more than 15%.

## The math

1. Market cap = share price × shares outstanding
2. Enterprise value = market cap + debt + preferred stock + minority interest − cash
3. Purchase EV = market cap × (1 + control premium) + debt + preferred + minority interest − cash
4. Total acquisition cost = purchase EV + transaction fees

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q
```

The tests use made-up 10-K data and don't touch the network. To check one
real company from the terminal: `.venv/bin/python data.py MSFT`.

## Limits

- US companies only. Foreign companies file a 20-F instead of a 10-K.
- 10-K numbers can be up to a year old; newer quarterly reports (10-Q) aren't used.
- Companies that report debt under unusual labels (e.g. Berkshire Hathaway,
  banks, insurers) can show debt as 0, with a warning. Enter it by hand.
- Companies with share classes at very different prices (e.g. Berkshire) get
  the market-cap mismatch warning. Fix shares outstanding by hand.
