"""Local server for the acquisition calculator.

Run:  python server.py   then open http://localhost:5050
"""

from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from data import DataError, lookup

HERE = Path(__file__).parent
app = Flask(__name__)


@app.get("/")
def index():
    return send_from_directory(HERE, "index.html")


@app.get("/api/lookup")
def api_lookup():
    try:
        return jsonify(lookup(request.args.get("ticker", "")))
    except DataError as e:
        return jsonify(error=str(e)), 404
    except Exception as e:  # network trouble, rate limits, etc.
        return jsonify(error=f"Lookup failed: {e}"), 502


@app.after_request
def allow_file_page(resp):
    # Lets index.html opened straight from disk call this server too.
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp


if __name__ == "__main__":
    # Port 5000 is taken by AirPlay Receiver on macOS, so use 5050.
    app.run(port=5050, debug=False)
