Glenn's Footprint - live crypto footprint chart
================================================

WHAT IT IS
A live order-flow footprint chart for crypto perpetual futures, using public
market data from Binance. It reconstructs the bid x ask volume traded at each
price inside every candle (something a normal candlestick chart cannot show),
and highlights:
  - Diagonal imbalances (default 300% / 3x - adjustable to 150/200/400)
  - Stacked imbalances (3+ in a row) drawn as boxes (green = bullish, red = bearish)
  - Per-candle delta (net aggressive buying vs selling), shown along the bottom

HOW TO RUN
1. Unzip this folder anywhere.
2. Open the unzipped folder and double-click  GlennsFootprint.exe
3. Windows may show "Windows protected your PC" (SmartScreen) because the app
   is not code-signed. Click "More info" -> "Run anyway". It is safe; this is
   normal for small independent apps.
4. You need an internet connection, and to be somewhere Binance's public API
   is reachable.

CONTROLS
  Symbol / TF / Mins / Row : choose market, timeframe, history, price-row size
                             (press Apply after changing any of these)
  Imb%   : imbalance threshold (300% is the strict setting)
  View   : toggle Clusters (heatmap) <-> Numbers (bid x ask printed; zoom in to read)
  Auto-fit: ON follows price; turns OFF when you zoom/pan so the view holds
  Bottom-left light: green = live data, amber = loading, red = reconnecting

NOTES
  - Windows only.
  - This is an analysis/charting tool. It does NOT give signals or advice.
  - Not financial advice. Trading carries risk. Data is from Binance's public API.

Built for sharing by Glenn. Enjoy.
