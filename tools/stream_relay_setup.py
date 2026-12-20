"""One-time setup of the private relay for the TradingView opening candles (owner's PC only)."""
import json
import pathlib
import secrets

FILE = pathlib.Path(__file__).resolve().parent.parent / "data" / "stream_relay.json"


def main():
    if FILE.exists():
        topic = json.loads(FILE.read_text(encoding="utf-8"))["topic"]
        print("A topic already exists (kept).")
    else:
        topic = "bp-" + secrets.token_urlsafe(18).replace("-", "x").replace("_", "y")
        FILE.parent.mkdir(parents=True, exist_ok=True)
        FILE.write_text(json.dumps({"topic": topic}), encoding="utf-8")
        print("New topic saved.")
    print()
    print("Webhook URL for the TradingView alert (keep it private):")
    print("  https://ntfy.sh/" + topic)
    print()
    print("See tradingview/LIVE-SETUP.md, section 'Opening candles from TradingView', for the alert steps.")


if __name__ == "__main__":
    main()
