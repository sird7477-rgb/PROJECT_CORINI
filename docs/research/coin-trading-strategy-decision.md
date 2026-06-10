# Coin Trading Strategy Decision Note

Source reviewed:

- `C:/Users/jungwon01/Downloads/coin_trading_strategies_a_z.html`
- Local HTML title: `코인 매매 전략 A-Z: 스테디 & 트렌디 바이블`

This note records how the research applies to Project Corini. It is not live
trading approval and not profitability evidence.

## Strategy Candidates From Research

The research compares four broad strategy families:

- DCA: scheduled fixed-amount accumulation. Lower operational complexity, but
  depends on long-term asset selection and patience.
- Swing trading: medium-term trend or wave following using levels and technical
  indicators. Requires stop discipline and false-breakout handling.
- Grid trading: systematic buy/sell ladder inside a price range. Useful for
  ranging markets, but range breaks can expand losses and fees matter.
- Arbitrage, including kimchi premium: exploits cross-venue price differences.
  Direction-neutral in theory, but execution speed, transfer delay, FX, and
  exchange constraints make it operationally complex.

## Project Decision

For Phase 1, the baseline strategy remains a deterministic SMA-cross strategy.
This is intentionally simple. Its purpose is to validate the local backtest
engine, fee/slippage handling, reporting, and reproducibility with seed `100`
and start equity `100`.

DCA is now implemented as the first research-derived strategy module. It buys a
fixed notional amount at a fixed bar interval against deterministic local dummy
data. It is still framework evidence only, not a live allocation rule.

Swing is now implemented as the second research-derived strategy module. It
uses a deterministic trend entry, bounded position sizing, stop-loss,
take-profit, and max-hold exits. It is framework evidence only, not a live
allocation rule.

Grid is now implemented as the third research-derived strategy module. It uses
an explicit local price band, finite grid count, fixed order notional, max
inventory notional, and open-slot mark-to-market reporting. It is framework
evidence only, not a live order ladder.

Arbitrage is now represented by a synthetic cross-venue premium scan. It fixes
the first local input contract for synchronized domestic/foreign prices, FX
rate, and premium thresholds, but it does not simulate executable arbitrage,
transfers, borrow, settlement, or exchange account actions.

The next strategy implementation order should be:

1. Real read-only multi-venue market data intake plan after Phase 1 local
   contracts are stable
2. Arbitrage execution modeling only after FX assumptions, latency evidence,
   transfer-risk modeling, account boundaries, and explicit approval exist

## Bithumb MCP Versus Full-Coded Adapter

Recommendation: use full-coded core logic first, then consider Bithumb MCP as a
read-only convenience adapter.

Reasons:

- Immediate reaction paths, risk rules, deterministic tests, and incident logs
  must live in code we own and can test.
- MCP can be useful for interactive lookup, operator convenience, and quick
  read-only exploration after contracts are defined.
- MCP should not become the first order execution path. Order execution remains
  blocked until a separate live-trading approval plan exists.

Phase 1 action:

- No Bithumb MCP integration.
- No exchange API integration.
- No secrets.
- Preserve the research as strategy context and continue building deterministic
  local backtests.

## Evidence Boundary

The charts in the HTML are illustrative. They are not accepted as backtest
evidence for this project unless reproduced through `corini/` with explicit
data source, timeframe, fees, slippage, seed/config, and report artifacts.
