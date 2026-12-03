"""Web server for the acquisition calculator.

Local:   python server.py            then open http://localhost:5050
Hosted:  gunicorn server:app         (the host sets $PORT)
"""

import os
import time
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from data import DataError, lookup

HERE = Path(__file__).parent
CACHE_SECONDS = 600  # a ticker's result is reused for 10 minutes
_cache = {}

app = Flask(__name__)


@app.get("/")
def index():
    return send_from_directory(HERE, "index.html")


def cached_lookup(ticker):
    key = ticker.strip().upper()
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    result = lookup(key)
    if len(_cache) > 500:
        _cache.clear()
    _cache[key] = (time.time(), result)
    return result


@app.get("/api/lookup")
def api_lookup():
    try:
        return jsonify(cached_lookup(request.args.get("ticker", "")))
    except DataError as e:
        return jsonify(error=str(e)), 404
    except Exception as e:  # network trouble, rate limits, etc.
        return jsonify(error=f"Lookup failed: {e}"), 502


@app.get("/healthz")
def health():
    return "ok"


@app.after_request
def allow_file_page(resp):
    # Lets index.html opened straight from disk call this server too.
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp


if __name__ == "__main__":
    # Port 5000 is taken by AirPlay Receiver on macOS, so default to 5050.
    app.run(port=int(os.environ.get("PORT", 5050)), debug=False)
