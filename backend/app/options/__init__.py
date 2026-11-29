"""Index options layer: turns index signals into simulated CE/PE option trades.

Premiums for past dates are MODELLED (Black-Scholes from India VIX), because Kite does not
serve history for expired option contracts. Results are estimates, not real fills.
"""
