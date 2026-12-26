"""Event-driven backtesting of single-asset, long-only strategies on daily OHLCV bars.

This is separate from the Phase 0 order book on purpose: daily bars record only four
prices and a volume per day, not the orders behind them, so an order book cannot be
rebuilt from them. Fills are modelled at the next day's open plus slippage instead.
"""
