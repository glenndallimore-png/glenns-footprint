Glenn's Footprint - live crypto footprint chart
================================================

WHAT IT IS
A live order-flow footprint chart for perpetual futures, built from public
trade data. It reconstructs the bid x ask volume traded at each price inside
every candle (something a normal candlestick chart cannot show).

DATA SOURCES
  - Binance USDT-margined perps (BTC, ETH, HYPE and the rest), from Binance's
    public API.
  - Hyperliquid's xyz markets (indices, stocks and commodities, for example
    xyz:XYZ100 for the Nasdaq 100), from Hyperliquid's live public trade feed.
  Type a symbol into the Symbol box, or pass one when starting the app:
      python fp_app.py xyz:XYZ100

WHAT IT SHOWS
  - Bid x ask numbers per price row, in an ATAS-style cluster view
  - Diagonal imbalances (default 300% / 3x, adjustable) and stacked imbalances
  - Per-candle delta, plus cumulative delta and a statistics table
  - Absorption: heavy aggressive volume at a price that didn't move it
  - Divergence markers between price and delta
  - The opening range (first 30 minutes of the US session) with its POC
  - Setups and first-touch alerts at key levels (zones.py)

HOW TO RUN FROM SOURCE
1. Install Python 3.11+ on Windows.
2. pip install matplotlib numpy httpx websockets certifi truststore
3. python fp_app.py            (defaults to HYPEUSDT)
   python fp_app.py BTCUSDT    (or any symbol)

CONTROLS
  Symbol / TF / Mins / Row : choose market, timeframe, history, price-row size
                             (press Apply after changing any of these)
  Imb%   : imbalance threshold (300% is the strict setting)
  View   : switch between the cluster view and printed numbers
  OR     : show or hide the opening range and its POC
  Auto-fit: ON follows price; turns OFF when you zoom/pan so the view holds
  Bottom-left light: green = live data, amber = loading, red = reconnecting

NOTES
  - Windows only.
  - This is an analysis/charting tool. It does NOT give signals or advice.
  - Not financial advice. Trading carries risk.
  - Data comes from Binance's and Hyperliquid's public APIs. You need to be
    somewhere they are reachable.

Built for sharing by Glenn Dallimore (satdish.co.uk). Enjoy.
