from __future__ import annotations

import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from inspect import signature
from pathlib import Path
from tempfile import TemporaryDirectory

from corini.arbitrage import ArbitrageScanConfig, generate_synthetic_cross_venue_bars, scan_arbitrage_premium
from corini.backtest import CONSERVATIVE_FEE_BPS, CONSERVATIVE_SLIPPAGE_BPS, BacktestConfig, run_backtest
from corini.bithumb import BithumbPublicCandleAdapter
from corini.collection import collect_public_history_for_symbols
from corini.catalog import build_collection_catalog, select_research_symbol_paths
from corini.csv_data import CsvDataError, build_data_quality_report, load_csv_1m_bars, load_csv_1m_bars_tail
from corini.data import utc_datetime
from corini.compare import compare_phase1_strategies
from corini.dca import DcaConfig, run_dca_backtest
from corini.dummy_data import generate_dummy_1m_bars
from corini.grid import GridConfig, run_grid_backtest
from corini.market_data import (
    DeterministicMarketDataAdapter,
    MarketDataBatch,
    MarketDataError,
    MarketDataRequest,
    require_ready_market_data,
)
from corini.multi_period_lab import combine_multi_period_lab_reports, run_multi_period_lab_from_catalog, write_multi_period_lab_reports
from corini.normalization import fill_missing_1m_bars_with_previous_close
from corini.readiness import evaluate_prelive_readiness
from corini.reports import write_market_data_csv
from corini.regime_lab import classify_regimes, run_regime_adaptive_lab
from corini.regime_charts import generate_regime_adaptive_charts
from corini.realistic_artifacts import (
    CODE_VERSION,
    HASH_ALGORITHM,
    SCHEMA_VERSION,
    VALIDATOR_VERSION,
    build_required_hashes,
    ensure_default_policy_files,
    validate_artifact_manifest,
    validate_policy_file,
)
from corini.realistic_intraday_lab import (
    IntradayCandidate,
    aggregate_1m_bars,
    default_realistic_intraday_candidates,
    run_event_driven_intraday_candidate,
    run_realistic_intraday_lab_from_artifacts,
    run_realistic_intraday_lab_from_catalog,
    write_realistic_intraday_lab_reports,
)
from corini.realistic_intraday_charts import generate_realistic_intraday_charts
from corini.realistic_preprocessing import PreprocessConfig, build_realistic_preprocessing_artifacts
from corini.ralph import RalphRunConfig, run_ralph_until_prelive
from corini.research import analyze_market_patterns, generate_strategy_candidates, run_research_cycle
from corini.risk import RiskConfig, position_notional_for_risk
from corini.strategy import SmaCrossStrategy
from corini.strategy_lab import default_lab_candidates, resample_bars, run_lab_candidate, run_strategy_lab_from_catalog, write_strategy_lab_reports
from corini.strategy_lab_charts import generate_strategy_lab_charts
from corini.swing import SwingConfig, run_swing_backtest
from corini.topn import (
    TopNExperimentConfig,
    build_topn_tracking_manifest,
    estimate_minute_storage,
    upbit_krw_symbols_from_markets,
)
from corini.topn_daily import build_upbit_topn_daily_universe
from corini.topn_minute_runner import MinuteBatchRunnerConfig, run_minute_collection_batches
from corini.universe import (
    UniverseSelectionConfig,
    build_tracking_union_from_rebalances,
    select_top_quote_volume_universe,
)
from corini.upbit import UpbitPublicCandleAdapter
from corini.validator import DataValidationError, validate_1m_bars


class Phase1BacktestTests(unittest.TestCase):
    fixture_dir = Path(__file__).parent / "fixtures"

    def test_seed_100_dummy_data_is_deterministic_and_valid(self) -> None:
        first = generate_dummy_1m_bars(seed=100)
        second = generate_dummy_1m_bars(seed=100)
        other = generate_dummy_1m_bars(seed=101)

        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertEqual(validate_1m_bars(first), first)
        self.assertEqual(first[0].symbol, "BTC-KRW")
        self.assertGreater(first[1].timestamp, first[0].timestamp)

    def test_validator_rejects_missing_required_field(self) -> None:
        bars = generate_dummy_1m_bars(seed=100, periods=3)
        broken = replace(bars[0], source="")

        with self.assertRaisesRegex(DataValidationError, "missing required fields"):
            validate_1m_bars([broken, *bars[1:]])

    def test_validator_rejects_invalid_ohlcv(self) -> None:
        cases = [
            ("volume", -1.0, "negative volume"),
            ("quote_volume", -1.0, "negative quote_volume"),
            ("high", 1.0, "high below"),
            ("open", 0.1, "low above open"),
            ("close", 0.1, "low above close"),
        ]
        for field, value, message in cases:
            with self.subTest(field=field):
                bars = generate_dummy_1m_bars(seed=100, periods=3)
                broken = replace(bars[0], **{field: value})

                with self.assertRaisesRegex(DataValidationError, message):
                    validate_1m_bars([broken, *bars[1:]])

    def test_validator_rejects_duplicate_and_naive_timestamp(self) -> None:
        bars = generate_dummy_1m_bars(seed=100, periods=3)
        duplicate = replace(bars[1], timestamp=bars[0].timestamp)

        with self.assertRaisesRegex(DataValidationError, "duplicate"):
            validate_1m_bars([bars[0], duplicate, bars[2]])

        naive = replace(bars[0], timestamp=datetime(2026, 1, 1))
        with self.assertRaisesRegex(DataValidationError, "timezone-aware"):
            validate_1m_bars([naive, *bars[1:]])

    def test_backtest_report_is_deterministic_with_minimum_fields(self) -> None:
        bars = generate_dummy_1m_bars(seed=100)
        report = run_backtest(bars, strategy=SmaCrossStrategy(), config=BacktestConfig(start_equity=100))
        second_report = run_backtest(bars, strategy=SmaCrossStrategy(), config=BacktestConfig(start_equity=100))

        self.assertEqual(report, second_report)
        self.assertTrue(
            {
                "trade_count",
                "gross_pnl",
                "net_pnl",
                "max_drawdown",
                "start_equity",
                "end_equity",
            }.issubset(report)
        )
        self.assertEqual(report["start_equity"], 100)
        self.assertGreaterEqual(report["trade_count"], 1)

    def test_default_backtest_costs_are_conservative(self) -> None:
        config = BacktestConfig(start_equity=100)

        self.assertEqual(config.fee_bps, CONSERVATIVE_FEE_BPS)
        self.assertEqual(config.slippage_bps, CONSERVATIVE_SLIPPAGE_BPS)
        self.assertGreaterEqual(config.fee_bps, 10)
        self.assertGreaterEqual(config.slippage_bps, 10)

    def test_public_collection_defaults_use_conservative_costs(self) -> None:
        params = signature(collect_public_history_for_symbols).parameters

        self.assertEqual(params["fee_bps"].default, CONSERVATIVE_FEE_BPS)
        self.assertEqual(params["slippage_bps"].default, CONSERVATIVE_SLIPPAGE_BPS)

    def test_fee_and_slippage_reduce_net_result(self) -> None:
        bars = generate_dummy_1m_bars(seed=100)
        frictionless = run_backtest(
            bars,
            strategy=SmaCrossStrategy(),
            config=BacktestConfig(start_equity=100, fee_bps=0, slippage_bps=0),
        )
        with_costs = run_backtest(
            bars,
            strategy=SmaCrossStrategy(),
            config=BacktestConfig(start_equity=100, fee_bps=10, slippage_bps=10),
        )

        self.assertLess(with_costs["net_pnl"], frictionless["net_pnl"])
        self.assertGreater(with_costs["fees_paid"], 0)

    def test_dca_backtest_is_deterministic_and_uses_seed_100_budget(self) -> None:
        bars = generate_dummy_1m_bars(seed=100)
        config = BacktestConfig(start_equity=100, fee_bps=5, slippage_bps=2)
        dca_config = DcaConfig(interval_minutes=30, order_notional=10)

        report = run_dca_backtest(bars, config=config, dca_config=dca_config)
        second_report = run_dca_backtest(bars, config=config, dca_config=dca_config)

        self.assertEqual(report, second_report)
        self.assertEqual(report["strategy"], "dca")
        self.assertEqual(report["start_equity"], 100)
        self.assertEqual(report["trade_count"], 8)
        self.assertEqual(report["dca_interval_minutes"], 30)
        self.assertEqual(report["dca_order_notional"], 10)
        self.assertGreaterEqual(report["remaining_cash"], 0)
        self.assertTrue(
            {
                "trade_count",
                "gross_pnl",
                "net_pnl",
                "max_drawdown",
                "start_equity",
                "end_equity",
            }.issubset(report)
        )

    def test_dca_fee_and_slippage_reduce_net_result(self) -> None:
        bars = generate_dummy_1m_bars(seed=100)
        dca_config = DcaConfig(interval_minutes=30, order_notional=10)
        frictionless = run_dca_backtest(
            bars,
            config=BacktestConfig(start_equity=100, fee_bps=0, slippage_bps=0),
            dca_config=dca_config,
        )
        with_costs = run_dca_backtest(
            bars,
            config=BacktestConfig(start_equity=100, fee_bps=10, slippage_bps=10),
            dca_config=dca_config,
        )

        self.assertLess(with_costs["net_pnl"], frictionless["net_pnl"])
        self.assertGreater(with_costs["fees_paid"], 0)

    def test_dca_config_rejects_invalid_inputs(self) -> None:
        with self.assertRaisesRegex(ValueError, "interval_minutes"):
            DcaConfig(interval_minutes=0, order_notional=10)
        with self.assertRaisesRegex(ValueError, "order_notional"):
            DcaConfig(interval_minutes=30, order_notional=0)

    def test_risk_config_sizes_position_conservatively(self) -> None:
        risk_config = RiskConfig(
            risk_fraction_per_trade=0.02,
            max_position_notional=40,
            stop_loss_pct=0.02,
            take_profit_pct=0.04,
            max_hold_bars=60,
        )

        self.assertEqual(
            position_notional_for_risk(equity=100, cash=100, risk_config=risk_config),
            40,
        )
        self.assertEqual(
            position_notional_for_risk(equity=100, cash=25, risk_config=risk_config),
            25,
        )

    def test_risk_config_rejects_invalid_inputs(self) -> None:
        with self.assertRaisesRegex(ValueError, "risk_fraction_per_trade"):
            RiskConfig(risk_fraction_per_trade=0)
        with self.assertRaisesRegex(ValueError, "max_position_notional"):
            RiskConfig(max_position_notional=0)
        with self.assertRaisesRegex(ValueError, "stop_loss_pct"):
            RiskConfig(stop_loss_pct=0)
        with self.assertRaisesRegex(ValueError, "take_profit_pct"):
            RiskConfig(take_profit_pct=0)
        with self.assertRaisesRegex(ValueError, "max_hold_bars"):
            RiskConfig(max_hold_bars=0)

    def test_swing_backtest_is_deterministic_and_risk_bounded(self) -> None:
        bars = generate_dummy_1m_bars(seed=100)
        config = BacktestConfig(start_equity=100, fee_bps=5, slippage_bps=2)
        swing_config = SwingConfig(trend_window=20)
        risk_config = RiskConfig(
            risk_fraction_per_trade=0.02,
            max_position_notional=50,
            stop_loss_pct=0.02,
            take_profit_pct=0.04,
            max_hold_bars=60,
        )

        report = run_swing_backtest(
            bars,
            config=config,
            swing_config=swing_config,
            risk_config=risk_config,
        )
        second_report = run_swing_backtest(
            bars,
            config=config,
            swing_config=swing_config,
            risk_config=risk_config,
        )

        self.assertEqual(report, second_report)
        self.assertEqual(report["strategy"], "swing")
        self.assertEqual(report["start_equity"], 100)
        self.assertGreaterEqual(report["trade_count"], 1)
        buy_notional = max(trade["price"] * trade["quantity"] for trade in report["trades"] if trade["side"] == "buy")
        self.assertLessEqual(buy_notional, 50)
        self.assertTrue(set(report["exit_reasons"]).issubset({"stop_loss", "take_profit", "max_hold", "end_of_data"}))
        self.assertTrue(
            {
                "trade_count",
                "gross_pnl",
                "net_pnl",
                "max_drawdown",
                "start_equity",
                "end_equity",
            }.issubset(report)
        )

    def test_swing_config_rejects_invalid_inputs(self) -> None:
        with self.assertRaisesRegex(ValueError, "trend_window"):
            SwingConfig(trend_window=1)

    def test_grid_backtest_is_deterministic_and_inventory_bounded(self) -> None:
        bars = generate_dummy_1m_bars(seed=100)
        config = BacktestConfig(start_equity=100, fee_bps=5, slippage_bps=2)
        grid_config = GridConfig(
            lower_price=98,
            upper_price=104,
            grid_count=7,
            order_notional=10,
            max_inventory_notional=30,
        )

        report = run_grid_backtest(bars, config=config, grid_config=grid_config)
        second_report = run_grid_backtest(bars, config=config, grid_config=grid_config)

        self.assertEqual(report, second_report)
        self.assertEqual(report["strategy"], "grid")
        self.assertEqual(report["start_equity"], 100)
        self.assertGreaterEqual(report["trade_count"], 1)
        self.assertLessEqual(report["ending_inventory_value"], 35)
        self.assertGreaterEqual(report["remaining_cash"], 0)
        self.assertTrue(
            {
                "trade_count",
                "gross_pnl",
                "net_pnl",
                "max_drawdown",
                "start_equity",
                "end_equity",
            }.issubset(report)
        )

    def test_grid_fee_and_slippage_reduce_net_result(self) -> None:
        bars = generate_dummy_1m_bars(seed=100)
        grid_config = GridConfig(
            lower_price=98,
            upper_price=104,
            grid_count=7,
            order_notional=10,
            max_inventory_notional=30,
        )
        frictionless = run_grid_backtest(
            bars,
            config=BacktestConfig(start_equity=100, fee_bps=0, slippage_bps=0),
            grid_config=grid_config,
        )
        with_costs = run_grid_backtest(
            bars,
            config=BacktestConfig(start_equity=100, fee_bps=10, slippage_bps=10),
            grid_config=grid_config,
        )

        self.assertLess(with_costs["net_pnl"], frictionless["net_pnl"])
        self.assertGreater(with_costs["fees_paid"], 0)

    def test_grid_config_rejects_invalid_inputs(self) -> None:
        with self.assertRaisesRegex(ValueError, "lower_price"):
            GridConfig(lower_price=0)
        with self.assertRaisesRegex(ValueError, "upper_price"):
            GridConfig(lower_price=100, upper_price=99)
        with self.assertRaisesRegex(ValueError, "grid_count"):
            GridConfig(grid_count=1)
        with self.assertRaisesRegex(ValueError, "order_notional"):
            GridConfig(order_notional=0)
        with self.assertRaisesRegex(ValueError, "max_inventory_notional"):
            GridConfig(max_inventory_notional=0)

    def test_strategy_comparison_is_deterministic_and_analysis_only(self) -> None:
        bars = generate_dummy_1m_bars(seed=100)
        config = BacktestConfig(start_equity=100, fee_bps=5, slippage_bps=2)
        comparison = compare_phase1_strategies(
            bars,
            config=config,
            dca_config=DcaConfig(interval_minutes=30, order_notional=10),
            swing_config=SwingConfig(trend_window=20),
            risk_config=RiskConfig(
                risk_fraction_per_trade=0.02,
                max_position_notional=50,
                stop_loss_pct=0.02,
                take_profit_pct=0.04,
                max_hold_bars=60,
            ),
            grid_config=GridConfig(
                lower_price=98,
                upper_price=104,
                grid_count=7,
                order_notional=10,
                max_inventory_notional=50,
            ),
        )
        second_comparison = compare_phase1_strategies(
            bars,
            config=config,
            dca_config=DcaConfig(interval_minutes=30, order_notional=10),
            swing_config=SwingConfig(trend_window=20),
            risk_config=RiskConfig(
                risk_fraction_per_trade=0.02,
                max_position_notional=50,
                stop_loss_pct=0.02,
                take_profit_pct=0.04,
                max_hold_bars=60,
            ),
            grid_config=GridConfig(
                lower_price=98,
                upper_price=104,
                grid_count=7,
                order_notional=10,
                max_inventory_notional=50,
            ),
        )

        self.assertEqual(comparison, second_comparison)
        self.assertEqual(comparison["mode"], "analysis_only")
        self.assertIn("not live readiness", comparison["warning"])
        self.assertEqual(comparison["strategy_count"], 4)
        self.assertEqual(
            {row["strategy"] for row in comparison["strategies"]},
            {"sma-cross", "dca", "swing", "grid"},
        )
        self.assertIn(comparison["best_by_net_pnl"], {"sma-cross", "dca", "swing", "grid"})
        self.assertIn(comparison["lowest_drawdown"], {"sma-cross", "dca", "swing", "grid"})

    def test_research_cycle_builds_candidate_matrix_and_dry_run_rows(self) -> None:
        btc = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=180)
        eth = generate_dummy_1m_bars(seed=101, symbol="ETH-KRW", periods=180)
        report = run_research_cycle(
            {"BTC-KRW": btc, "ETH-KRW": eth},
            config=BacktestConfig(start_equity=100),
            folds=3,
            dry_run_bars=60,
        )

        self.assertEqual(report["mode"], "analysis_only")
        self.assertIn(report["decision"], {"promote_to_parallel_dry_run", "fallback_to_strategy_review"})
        self.assertGreaterEqual(report["candidate_count"], 1)
        self.assertEqual(len(report["matrix"]), report["candidate_count"])
        self.assertGreaterEqual(len(report["walk_forward_rows"]), report["candidate_count"])
        self.assertGreaterEqual(len(report["dry_run_rows"]), report["candidate_count"])
        self.assertIn("BTC-KRW", report["patterns"])
        self.assertEqual(report["fee_bps"], CONSERVATIVE_FEE_BPS)
        self.assertEqual(report["slippage_bps"], CONSERVATIVE_SLIPPAGE_BPS)

    def test_pattern_analysis_and_candidate_generation_are_data_driven(self) -> None:
        bars = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=120)
        patterns = analyze_market_patterns(bars)
        candidates = generate_strategy_candidates({"BTC-KRW": bars})

        self.assertEqual(patterns["symbol"], "BTC-KRW")
        self.assertIn(patterns["regime"], {"range", "volatile_range", "uptrend", "downtrend"})
        self.assertGreaterEqual(len(candidates), 1)
        self.assertTrue(all(candidate.hypothesis for candidate in candidates))

    def test_synthetic_arbitrage_scan_is_deterministic_and_analysis_only(self) -> None:
        bars = generate_dummy_1m_bars(seed=100)
        cross_venue_bars = generate_synthetic_cross_venue_bars(bars, fx_rate=1300)
        second_cross_venue_bars = generate_synthetic_cross_venue_bars(bars, fx_rate=1300)
        scan = scan_arbitrage_premium(
            cross_venue_bars,
            config=ArbitrageScanConfig(entry_threshold_pct=1.0, exit_threshold_pct=0.2),
        )
        second_scan = scan_arbitrage_premium(
            second_cross_venue_bars,
            config=ArbitrageScanConfig(entry_threshold_pct=1.0, exit_threshold_pct=0.2),
        )

        self.assertEqual(cross_venue_bars, second_cross_venue_bars)
        self.assertEqual(scan, second_scan)
        self.assertEqual(scan["mode"], "analysis_only")
        self.assertEqual(scan["strategy"], "arbitrage-scan")
        self.assertIn("not executable arbitrage", scan["warning"])
        self.assertEqual(scan["bar_count"], len(bars))
        self.assertGreater(scan["entry_candidate_count"], 0)
        self.assertGreater(scan["max_premium_pct"], scan["entry_threshold_pct"])

    def test_strategy_lab_candidates_run_on_resampled_bars(self) -> None:
        bars = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=240)
        resampled = resample_bars(bars, 15)
        candidate = default_lab_candidates()[0]
        report = run_lab_candidate(candidate, resampled, config=BacktestConfig(start_equity=100))

        self.assertEqual(len(resampled), 16)
        self.assertIn("net_pnl", report)
        self.assertIn("max_drawdown", report)
        self.assertEqual(report["fee_bps"], CONSERVATIVE_FEE_BPS)

    def test_strategy_lab_writes_candidate_dry_run_readiness(self) -> None:
        output_root = self.fixture_dir / "tmp-strategy-lab"
        btc_path = write_market_data_csv(
            generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=2880),
            output_root / "BTC_KRW",
        )
        eth_path = write_market_data_csv(
            generate_dummy_1m_bars(seed=101, symbol="ETH-KRW", periods=2880),
            output_root / "ETH_KRW",
        )
        catalog = {
            "symbols": [
                {"symbol": "BTC-KRW", "bar_count": 2880, "history_limited": False, "gap_ratio": 0, "market_data_csv": str(btc_path)},
                {"symbol": "ETH-KRW", "bar_count": 2880, "history_limited": False, "gap_ratio": 0, "market_data_csv": str(eth_path)},
            ]
        }
        try:
            report = run_strategy_lab_from_catalog(
                catalog,
                config=BacktestConfig(start_equity=100),
                max_symbols=2,
                max_bars_per_symbol=2880,
                target_valid=1,
                target_research=1,
                folds=3,
                dry_run_bars=4,
            )
            paths = write_strategy_lab_reports(report, output_root / "report")

            self.assertEqual(
                len(report["dry_run_readiness"]),
                len(report["valid_candidates"]) + len(report["research_candidates"]),
            )
            self.assertTrue({"candidate_id", "dry_run_ready", "readiness_decision"}.issubset(report["dry_run_readiness"][0]))
            self.assertTrue(paths["dry_run_readiness_csv"].exists())
        finally:
            for path in sorted(output_root.glob("**/*"), reverse=True):
                if path.is_file():
                    path.unlink()
                elif path.is_dir():
                    path.rmdir()
            if output_root.exists():
                output_root.rmdir()

    def test_strategy_lab_charts_write_svg_index_and_summary(self) -> None:
        output_root = self.fixture_dir / "tmp-strategy-lab-charts"
        btc_path = write_market_data_csv(
            generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=2880),
            output_root / "BTC_KRW",
        )
        catalog_path = output_root / "catalog.json"
        catalog_path.write_text(
            (
                '{"symbols":[{"symbol":"BTC-KRW","bar_count":2880,'
                '"history_limited":false,"gap_ratio":0,'
                f'"market_data_csv":"{btc_path.as_posix()}"'
                '}]}'
            ),
            encoding="utf-8",
        )
        report_path = output_root / "report.json"
        report_path.write_text(
            (
                '{"valid_candidates":[{"candidate_id":"mom-15m-fast::BTC-KRW",'
                '"scope":"symbol","symbol":"BTC-KRW"}],'
                '"research_candidates":[],"dry_run_rows":[]}'
            ),
            encoding="utf-8",
        )
        try:
            result = generate_strategy_lab_charts(
                report_path=report_path,
                catalog_path=catalog_path,
                output_dir=output_root / "charts",
                config=BacktestConfig(start_equity=100),
                max_universe_symbols=1,
            )

            self.assertEqual(result["chart_count"], 1)
            self.assertTrue(Path(str(result["summary_csv"])).exists())
            self.assertTrue(Path(str(result["index_html"])).exists())
            self.assertTrue(Path(str(result["charts"][0])).exists())
        finally:
            for path in sorted(output_root.glob("**/*"), reverse=True):
                if path.is_file():
                    path.unlink()
                elif path.is_dir():
                    path.rmdir()
            if output_root.exists():
                output_root.rmdir()

    def test_multi_period_lab_writes_paper_research_and_review_outputs(self) -> None:
        output_root = self.fixture_dir / "tmp-multi-period-lab"
        btc_path = write_market_data_csv(
            generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=2880),
            output_root / "BTC_KRW",
        )
        catalog = {
            "symbols": [
                {"symbol": "BTC-KRW", "bar_count": 2880, "history_limited": False, "gap_ratio": 0, "market_data_csv": str(btc_path)}
            ]
        }
        try:
            report = run_multi_period_lab_from_catalog(
                catalog,
                config=BacktestConfig(start_equity=100),
                target_paper=1,
                target_research=2,
                max_symbols=1,
                folds=2,
                dry_run_bars=4,
                min_trades_365=1,
            )
            paths = write_multi_period_lab_reports(report, output_root / "report")

            self.assertEqual(report["mode"], "analysis_only")
            self.assertGreaterEqual(report["matrix_count"], 1)
            self.assertTrue(paths["matrix_csv"].exists())
            self.assertTrue(paths["paper_csv"].exists())
            self.assertTrue(paths["review_queue_csv"].exists())
        finally:
            for path in sorted(output_root.glob("**/*"), reverse=True):
                if path.is_file():
                    path.unlink()
                elif path.is_dir():
                    path.rmdir()
            if output_root.exists():
                output_root.rmdir()

    def test_multi_period_lab_combines_chunk_reports(self) -> None:
        row = {
            "candidate_id": "revert-4h-capitulation::BTC-KRW",
            "base_candidate_id": "revert-4h-capitulation",
            "family": "mean_reversion",
            "symbol": "BTC-KRW",
            "score": 10,
            "net_pnl_365d": 5,
            "positive_short_period_count": 3,
            "walk_forward_positive_ratio": 1,
            "dry_run_net_pnl": 1,
            "passes_paper_gate": True,
            "rejection_reasons": "",
        }

        combined = combine_multi_period_lab_reports(
            [{"symbol_count": 1, "candidate_count": 1, "matrix": [row], "fee_bps": 10, "slippage_bps": 10}],
            target_paper=1,
            target_research=1,
        )

        self.assertEqual(combined["decision"], "promote_to_parallel_paper_dry_run")
        self.assertEqual(len(combined["paper_candidates"]), 1)
        self.assertEqual(combined["matrix_count"], 1)

    def test_regime_adaptive_lab_writes_comparison_outputs(self) -> None:
        output_root = self.fixture_dir / "tmp-regime-adaptive-lab"
        bars = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=240 * 80)
        csv_path = write_market_data_csv(bars, output_root / "BTC_KRW")
        catalog = {
            "collected_symbol_count": 1,
            "symbols": [
                {"symbol": "BTC-KRW", "bar_count": len(bars), "history_limited": False, "gap_ratio": 0, "market_data_csv": str(csv_path)}
            ],
        }
        candidate_report = {
            "paper_candidates": [
                {"candidate_id": "revert-4h-capitulation::BTC-KRW", "base_candidate_id": "revert-4h-capitulation", "symbol": "BTC-KRW"}
            ]
        }
        try:
            labels = classify_regimes(generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=80))
            report = run_regime_adaptive_lab(
                catalog=catalog,
                candidate_report=candidate_report,
                config=BacktestConfig(start_equity=100),
                output_dir=output_root / "report",
            )

            self.assertEqual(len(labels), 80)
            self.assertEqual(report["mode"], "analysis_only")
            self.assertEqual(report["paper_candidate_count"], 1)
            self.assertTrue((output_root / "report" / "regime-adaptive-comparison.csv").exists())
            self.assertTrue((output_root / "report" / "catalog-regime-summary.csv").exists())
        finally:
            for path in sorted(output_root.glob("**/*"), reverse=True):
                if path.is_file():
                    path.unlink()
                elif path.is_dir():
                    path.rmdir()
            if output_root.exists():
                output_root.rmdir()

    def test_regime_adaptive_charts_write_svg_index_and_summary(self) -> None:
        output_root = self.fixture_dir / "tmp-regime-adaptive-charts"
        bars = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=240 * 80)
        csv_path = write_market_data_csv(bars, output_root / "BTC_KRW")
        catalog_path = output_root / "catalog.json"
        catalog_path.write_text(
            (
                '{"symbols":[{"symbol":"BTC-KRW","bar_count":19200,'
                '"history_limited":false,"gap_ratio":0,'
                f'"market_data_csv":"{csv_path.as_posix()}"'
                '}]}'
            ),
            encoding="utf-8",
        )
        candidate_path = output_root / "candidates.json"
        candidate_path.write_text(
            (
                '{"paper_candidates":[{"candidate_id":"revert-4h-capitulation::BTC-KRW",'
                '"base_candidate_id":"revert-4h-capitulation","symbol":"BTC-KRW"}]}'
            ),
            encoding="utf-8",
        )
        regime_path = output_root / "regime.json"
        regime_path.write_text(
            (
                '{"comparison_rows":[{"candidate_id":"revert-4h-capitulation::BTC-KRW",'
                '"baseline_net_pnl":1,"adaptive_net_pnl":1,"baseline_max_drawdown":0.01,'
                '"adaptive_max_drawdown":0.01,"blocked_entry_count":0,"loss_avoidance_ratio":0}]}'
            ),
            encoding="utf-8",
        )
        try:
            report = generate_regime_adaptive_charts(
                catalog_path=catalog_path,
                candidate_report_path=candidate_path,
                regime_report_path=regime_path,
                output_dir=output_root / "charts",
                config=BacktestConfig(start_equity=100),
            )

            self.assertEqual(report["chart_count"], 1)
            self.assertTrue(Path(str(report["summary_csv"])).exists())
            self.assertTrue(Path(str(report["index_html"])).exists())
            self.assertTrue(Path(str(report["charts"][0])).exists())
        finally:
            for path in sorted(output_root.glob("**/*"), reverse=True):
                if path.is_file():
                    path.unlink()
                elif path.is_dir():
                    path.rmdir()
            if output_root.exists():
                output_root.rmdir()

    def test_arbitrage_scan_config_rejects_invalid_inputs(self) -> None:
        with self.assertRaisesRegex(ValueError, "entry_threshold_pct"):
            ArbitrageScanConfig(entry_threshold_pct=0)
        with self.assertRaisesRegex(ValueError, "exit_threshold_pct"):
            ArbitrageScanConfig(entry_threshold_pct=1, exit_threshold_pct=-0.1)
        with self.assertRaisesRegex(ValueError, "exit_threshold_pct"):
            ArbitrageScanConfig(entry_threshold_pct=1, exit_threshold_pct=1)
        with self.assertRaisesRegex(ValueError, "fx_rate"):
            generate_synthetic_cross_venue_bars(generate_dummy_1m_bars(seed=100), fx_rate=0)

    def test_readonly_market_data_adapter_returns_ready_valid_bars(self) -> None:
        request = MarketDataRequest(symbol="BTC-KRW", limit=10)
        batch = DeterministicMarketDataAdapter(seed=100).fetch_1m_bars(request)
        bars, readiness = require_ready_market_data(batch, now=batch.fetched_at)

        self.assertEqual(len(bars), 10)
        self.assertTrue(readiness.ready)
        self.assertEqual(readiness.reason, "ready")
        self.assertEqual(readiness.source, "deterministic-dummy-readonly")

    def test_market_data_request_rejects_invalid_inputs(self) -> None:
        with self.assertRaisesRegex(ValueError, "symbol"):
            MarketDataRequest(symbol="")
        with self.assertRaisesRegex(ValueError, "timeframe"):
            MarketDataRequest(symbol="BTC-KRW", timeframe="5m")
        with self.assertRaisesRegex(ValueError, "limit"):
            MarketDataRequest(symbol="BTC-KRW", limit=0)

    def test_market_data_fail_closed_on_degraded_stale_incomplete_and_clock_drift(self) -> None:
        request = MarketDataRequest(symbol="BTC-KRW", limit=5)
        batch = DeterministicMarketDataAdapter(seed=100).fetch_1m_bars(request)
        now = batch.fetched_at

        with self.assertRaisesRegex(MarketDataError, "degraded"):
            require_ready_market_data(replace(batch, degraded=True), now=now)
        with self.assertRaisesRegex(MarketDataError, "rate-limited"):
            require_ready_market_data(replace(batch, rate_limited=True), now=now)
        with self.assertRaisesRegex(MarketDataError, "incomplete"):
            require_ready_market_data(replace(batch, bars=batch.bars[:-1]), now=now)
        with self.assertRaisesRegex(MarketDataError, "stale"):
            require_ready_market_data(batch, now=now + timedelta(minutes=3))
        with self.assertRaisesRegex(MarketDataError, "clock drift"):
            require_ready_market_data(batch, now=now - timedelta(seconds=1))
        with self.assertRaisesRegex(MarketDataError, "timezone-aware"):
            require_ready_market_data(replace(batch, fetched_at=datetime(2026, 1, 1)), now=utc_datetime(2026, 1, 1))
        with self.assertRaisesRegex(MarketDataError, "timezone-aware"):
            require_ready_market_data(batch, now=datetime(2026, 1, 1))

    def test_market_data_fail_closed_on_contract_invalid_payload(self) -> None:
        request = MarketDataRequest(symbol="BTC-KRW", limit=5)
        batch = DeterministicMarketDataAdapter(seed=100).fetch_1m_bars(request)
        broken_bars = [replace(batch.bars[0], volume=-1), *batch.bars[1:]]

        with self.assertRaisesRegex(MarketDataError, "contract-invalid"):
            require_ready_market_data(replace(batch, bars=broken_bars), now=batch.fetched_at)

    def test_csv_import_loads_valid_1m_bars_and_quality_report(self) -> None:
        bars = load_csv_1m_bars(
            self.fixture_dir / "sample_1m_ohlcv.csv",
            symbol="BTC-KRW",
            naive_timezone="reject",
        )
        quality = build_data_quality_report(bars, source="csv-test")

        self.assertEqual(len(bars), 3)
        self.assertEqual(bars[0].symbol, "BTC-KRW")
        self.assertEqual(bars[0].timestamp.isoformat(), "2026-01-01T00:00:00+00:00")
        self.assertTrue(quality.ready)
        self.assertEqual(quality.reason, "ready")
        self.assertEqual(quality.symbols, ("BTC-KRW",))

    def test_csv_tail_import_loads_recent_rows_only(self) -> None:
        bars = load_csv_1m_bars_tail(
            self.fixture_dir / "sample_1m_ohlcv.csv",
            max_rows=2,
            symbol="BTC-KRW",
            naive_timezone="reject",
        )

        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0].timestamp.isoformat(), "2026-01-01T00:01:00+00:00")

    def test_market_data_csv_writer_persists_normalized_bars(self) -> None:
        bars = load_csv_1m_bars(
            self.fixture_dir / "sample_1m_ohlcv.csv",
            symbol="BTC-KRW",
            naive_timezone="reject",
        )
        output_dir = self.fixture_dir / "tmp-report-output"
        try:
            path = write_market_data_csv(bars, output_dir)
            content = path.read_text(encoding="utf-8")

            self.assertIn("symbol,timestamp,open,high,low,close,volume,quote_volume,source,ingested_at", content)
            self.assertIn("BTC-KRW,2026-01-01T00:00:00+00:00", content)
        finally:
            if output_dir.exists():
                for child in output_dir.iterdir():
                    child.unlink()
                output_dir.rmdir()

    def test_csv_import_rejects_naive_timestamp_without_explicit_timezone(self) -> None:
        path = self.fixture_dir / "sample_1m_ohlcv.csv"
        raw = path.read_text(encoding="utf-8").replace("+00:00", "")
        temp_path = self.fixture_dir / "sample_1m_ohlcv_naive.tmp.csv"
        temp_path.write_text(raw, encoding="utf-8")
        try:
            with self.assertRaisesRegex(CsvDataError, "naive datetime"):
                load_csv_1m_bars(temp_path, symbol="BTC-KRW")

            bars = load_csv_1m_bars(temp_path, symbol="BTC-KRW", naive_timezone="UTC")
            self.assertEqual(bars[0].timestamp.isoformat(), "2026-01-01T00:00:00+00:00")
        finally:
            temp_path.unlink(missing_ok=True)

    def test_bithumb_public_adapter_normalizes_descending_payload_without_network(self) -> None:
        payload = [
            {
                "market": "KRW-BTC",
                "candle_date_time_utc": "2026-01-01T00:01:00",
                "opening_price": 101,
                "high_price": 102,
                "low_price": 100,
                "trade_price": 101.5,
                "timestamp": 1767225660000,
                "candle_acc_trade_price": 203.0,
                "candle_acc_trade_volume": 2.0,
                "unit": 1,
            },
            {
                "market": "KRW-BTC",
                "candle_date_time_utc": "2026-01-01T00:00:00",
                "opening_price": 100,
                "high_price": 101,
                "low_price": 99,
                "trade_price": 100.5,
                "timestamp": 1767225600000,
                "candle_acc_trade_price": 100.5,
                "candle_acc_trade_volume": 1.0,
                "unit": 1,
            },
        ]
        seen_urls: list[str] = []

        def fake_get_json(url: str) -> object:
            seen_urls.append(url)
            return payload

        batch = BithumbPublicCandleAdapter(
            get_json=fake_get_json,
            now=lambda: utc_datetime(2026, 1, 1, 0, 2),
        ).fetch_1m_bars(MarketDataRequest(symbol="BTC-KRW", limit=2))
        bars, readiness = require_ready_market_data(batch, now=batch.fetched_at)

        self.assertEqual([bar.timestamp.isoformat() for bar in bars], [
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T00:01:00+00:00",
        ])
        self.assertIn("market=KRW-BTC", seen_urls[0])
        self.assertIn("count=2", seen_urls[0])
        self.assertEqual(readiness.source, "bithumb-public-readonly")

    def test_upbit_public_adapter_normalizes_descending_payload_without_network(self) -> None:
        payload = [
            {
                "market": "KRW-BTC",
                "candle_date_time_utc": "2026-01-01T00:01:00",
                "candle_date_time_kst": "2026-01-01T09:01:00",
                "opening_price": 101,
                "high_price": 102,
                "low_price": 100,
                "trade_price": 101.5,
                "timestamp": 1767225660000,
                "candle_acc_trade_price": 203.0,
                "candle_acc_trade_volume": 2.0,
                "unit": 1,
            },
            {
                "market": "KRW-BTC",
                "candle_date_time_utc": "2026-01-01T00:00:00",
                "candle_date_time_kst": "2026-01-01T09:00:00",
                "opening_price": 100,
                "high_price": 101,
                "low_price": 99,
                "trade_price": 100.5,
                "timestamp": 1767225600000,
                "candle_acc_trade_price": 100.5,
                "candle_acc_trade_volume": 1.0,
                "unit": 1,
            },
        ]
        seen_urls: list[str] = []

        def fake_get_json(url: str) -> object:
            seen_urls.append(url)
            return payload

        batch = UpbitPublicCandleAdapter(
            get_json=fake_get_json,
            now=lambda: utc_datetime(2026, 1, 1, 0, 2),
        ).fetch_1m_bars(MarketDataRequest(symbol="BTC-KRW", limit=2))
        bars, readiness = require_ready_market_data(batch, now=batch.fetched_at)

        self.assertEqual([bar.timestamp.isoformat() for bar in bars], [
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T00:01:00+00:00",
        ])
        self.assertEqual(len(batch.raw_payloads or []), 2)
        self.assertIn("market=KRW-BTC", seen_urls[0])
        self.assertIn("count=2", seen_urls[0])
        self.assertEqual(readiness.source, "upbit-public-readonly")

    def test_bithumb_public_adapter_paginates_recent_bars_without_network(self) -> None:
        payloads = [
            [
                {
                    "market": "KRW-BTC",
                    "candle_date_time_utc": "2026-01-01T00:03:00",
                    "opening_price": 103,
                    "high_price": 104,
                    "low_price": 102,
                    "trade_price": 103.5,
                    "timestamp": 1767225780000,
                    "candle_acc_trade_price": 103.5,
                    "candle_acc_trade_volume": 1.0,
                    "unit": 1,
                },
                {
                    "market": "KRW-BTC",
                    "candle_date_time_utc": "2026-01-01T00:02:00",
                    "opening_price": 102,
                    "high_price": 103,
                    "low_price": 101,
                    "trade_price": 102.5,
                    "timestamp": 1767225720000,
                    "candle_acc_trade_price": 102.5,
                    "candle_acc_trade_volume": 1.0,
                    "unit": 1,
                },
            ],
            [
                {
                    "market": "KRW-BTC",
                    "candle_date_time_utc": "2026-01-01T00:01:00",
                    "opening_price": 101,
                    "high_price": 102,
                    "low_price": 100,
                    "trade_price": 101.5,
                    "timestamp": 1767225660000,
                    "candle_acc_trade_price": 101.5,
                    "candle_acc_trade_volume": 1.0,
                    "unit": 1,
                },
                {
                    "market": "KRW-BTC",
                    "candle_date_time_utc": "2026-01-01T00:00:00",
                    "opening_price": 100,
                    "high_price": 101,
                    "low_price": 99,
                    "trade_price": 100.5,
                    "timestamp": 1767225600000,
                    "candle_acc_trade_price": 100.5,
                    "candle_acc_trade_volume": 1.0,
                    "unit": 1,
                },
            ],
        ]
        urls: list[str] = []

        def fake_get_json(url: str) -> object:
            urls.append(url)
            return payloads.pop(0)

        batch = BithumbPublicCandleAdapter(
            get_json=fake_get_json,
            now=lambda: utc_datetime(2026, 1, 1, 0, 4),
        ).fetch_recent_1m_bars(
            MarketDataRequest(symbol="BTC-KRW", limit=4),
            max_request_count=2,
            request_delay_seconds=0,
        )

        self.assertEqual([bar.timestamp.isoformat() for bar in batch.bars], [
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T00:01:00+00:00",
            "2026-01-01T00:02:00+00:00",
            "2026-01-01T00:03:00+00:00",
        ])
        self.assertNotIn("to=", urls[0])
        self.assertIn("to=2026-01-01+09%3A02%3A00", urls[1])

    def test_upbit_public_adapter_paginates_recent_bars_without_network(self) -> None:
        payloads = [
            [
                {
                    "market": "KRW-BTC",
                    "candle_date_time_utc": "2026-01-01T00:03:00",
                    "candle_date_time_kst": "2026-01-01T09:03:00",
                    "opening_price": 103,
                    "high_price": 104,
                    "low_price": 102,
                    "trade_price": 103.5,
                    "timestamp": 1767225780000,
                    "candle_acc_trade_price": 103.5,
                    "candle_acc_trade_volume": 1.0,
                    "unit": 1,
                },
                {
                    "market": "KRW-BTC",
                    "candle_date_time_utc": "2026-01-01T00:02:00",
                    "candle_date_time_kst": "2026-01-01T09:02:00",
                    "opening_price": 102,
                    "high_price": 103,
                    "low_price": 101,
                    "trade_price": 102.5,
                    "timestamp": 1767225720000,
                    "candle_acc_trade_price": 102.5,
                    "candle_acc_trade_volume": 1.0,
                    "unit": 1,
                },
            ],
            [
                {
                    "market": "KRW-BTC",
                    "candle_date_time_utc": "2026-01-01T00:01:00",
                    "candle_date_time_kst": "2026-01-01T09:01:00",
                    "opening_price": 101,
                    "high_price": 102,
                    "low_price": 100,
                    "trade_price": 101.5,
                    "timestamp": 1767225660000,
                    "candle_acc_trade_price": 101.5,
                    "candle_acc_trade_volume": 1.0,
                    "unit": 1,
                },
                {
                    "market": "KRW-BTC",
                    "candle_date_time_utc": "2026-01-01T00:00:00",
                    "candle_date_time_kst": "2026-01-01T09:00:00",
                    "opening_price": 100,
                    "high_price": 101,
                    "low_price": 99,
                    "trade_price": 100.5,
                    "timestamp": 1767225600000,
                    "candle_acc_trade_price": 100.5,
                    "candle_acc_trade_volume": 1.0,
                    "unit": 1,
                },
            ],
        ]
        urls: list[str] = []

        def fake_get_json(url: str) -> object:
            urls.append(url)
            return payloads.pop(0)

        batch = UpbitPublicCandleAdapter(
            get_json=fake_get_json,
            now=lambda: utc_datetime(2026, 1, 1, 0, 4),
        ).fetch_recent_1m_bars(
            MarketDataRequest(symbol="BTC-KRW", limit=4),
            max_request_count=2,
            request_delay_seconds=0,
        )

        self.assertEqual([bar.timestamp.isoformat() for bar in batch.bars], [
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T00:01:00+00:00",
            "2026-01-01T00:02:00+00:00",
            "2026-01-01T00:03:00+00:00",
        ])
        self.assertNotIn("to=", urls[0])
        self.assertIn("to=2026-01-01T00%3A02%3A00Z", urls[1])

    def test_upbit_public_adapter_paginates_daily_candles_without_network(self) -> None:
        base_day = datetime(2026, 1, 1)
        first_page = [
            {
                "market": "KRW-BTC",
                "candle_date_time_utc": (base_day + timedelta(days=day - 1)).isoformat(),
                "candle_acc_trade_price": float(day),
            }
            for day in range(201, 1, -1)
        ]
        payloads = [
            first_page,
            [
                {
                    "market": "KRW-BTC",
                    "candle_date_time_utc": "2026-01-01T00:00:00",
                    "candle_acc_trade_price": 100.0,
                }
            ],
        ]
        urls: list[str] = []

        def fake_get_json(url: str) -> object:
            urls.append(url)
            return payloads.pop(0)

        rows = UpbitPublicCandleAdapter(get_json=fake_get_json).fetch_recent_daily_candles(
            "BTC-KRW",
            days=201,
            request_delay_seconds=0,
        )

        self.assertEqual(len(rows), 201)
        self.assertEqual(rows[0]["candle_date_time_utc"], "2026-01-01T00:00:00")
        self.assertEqual(rows[-1]["candle_date_time_utc"], "2026-07-20T00:00:00")
        self.assertNotIn("to=", urls[0])
        self.assertIn("to=2026-01-02T00%3A00%3A00Z", urls[1])

    def test_upbit_topn_daily_plan_builds_tracking_universe_without_network(self) -> None:
        payload_by_symbol = {
            "BTC-KRW": [
                {"candle_date_time_utc": "2026-01-01T00:00:00", "candle_acc_trade_price": 10.0},
                {"candle_date_time_utc": "2026-01-02T00:00:00", "candle_acc_trade_price": 1000.0},
                {"candle_date_time_utc": "2026-01-03T00:00:00", "candle_acc_trade_price": 10.0},
            ],
            "ETH-KRW": [
                {"candle_date_time_utc": "2026-01-01T00:00:00", "candle_acc_trade_price": 900.0},
                {"candle_date_time_utc": "2026-01-02T00:00:00", "candle_acc_trade_price": 10.0},
                {"candle_date_time_utc": "2026-01-03T00:00:00", "candle_acc_trade_price": 10.0},
            ],
        }

        def fake_get_json(url: str) -> object:
            if "market%2Fall" in url or "market/all" in url:
                return [{"market": "KRW-BTC"}, {"market": "KRW-ETH"}]
            if "KRW-BTC" in url:
                return list(reversed(payload_by_symbol["BTC-KRW"]))
            if "KRW-ETH" in url:
                return list(reversed(payload_by_symbol["ETH-KRW"]))
            return []

        manifest = build_upbit_topn_daily_universe(
            adapter=UpbitPublicCandleAdapter(get_json=fake_get_json),
            config=TopNExperimentConfig(top_n=1, history_days=3, lookback_days=1, rebalance_days=1),
            request_delay_seconds=0,
        )

        self.assertEqual(manifest["mode"], "analysis_only")
        self.assertEqual(manifest["tracking_universe"], ["BTC-KRW", "ETH-KRW"])
        self.assertEqual(manifest["tracking_symbol_count"], 2)
        self.assertEqual(len(manifest["minute_collection_batches"]), 1)
        self.assertIn("--symbols BTC-KRW,ETH-KRW", manifest["minute_collection_batches"][0]["command"])
        self.assertEqual(manifest["failure_count"], 0)
        self.assertIn("collection planning only", manifest["warning"])

    def test_minute_batch_runner_skips_existing_completed_batch(self) -> None:
        output_root = self.fixture_dir / "tmp-minute-runner"
        plan_path = self.fixture_dir / "tmp-topn-plan.json"
        batch_dir = output_root / "batch-001"
        batch_dir.mkdir(parents=True, exist_ok=True)
        (batch_dir / "collection-manifest.json").write_text(
            (
                '{"runs":[{"symbol":"BTC-KRW"},{"symbol":"ETH-KRW"}],"failures":[],'
                '"mode":"analysis_only"}'
            ),
            encoding="utf-8",
        )
        plan_path.write_text(
            (
                '{"minute_collection_batches":[{"batch_index":1,"symbols":["BTC-KRW","ETH-KRW"],'
                '"history_days":365}]}'
            ),
            encoding="utf-8",
        )
        try:
            summary = run_minute_collection_batches(
                topn_plan_path=plan_path,
                config=MinuteBatchRunnerConfig(output_root=output_root, max_batches=1),
            )

            self.assertEqual(summary["completed_batch_count"], 1)
            self.assertEqual(summary["results"][0]["status"], "skipped_completed")
            self.assertEqual(summary["failed_symbol_count"], 0)
        finally:
            if plan_path.exists():
                plan_path.unlink()
            for summary_path in output_root.glob("minute-batch-runner-summary*.json"):
                summary_path.unlink()
            if (batch_dir / "collection-manifest.json").exists():
                (batch_dir / "collection-manifest.json").unlink()
            if batch_dir.exists():
                batch_dir.rmdir()
            if output_root.exists():
                output_root.rmdir()

    def test_minute_batch_runner_selects_only_assigned_lane(self) -> None:
        output_root = self.fixture_dir / "tmp-minute-runner-lane"
        plan_path = self.fixture_dir / "tmp-topn-plan-lane.json"
        (output_root / "batch-002").mkdir(parents=True, exist_ok=True)
        (output_root / "batch-002" / "collection-manifest.json").write_text(
            '{"runs":[{"symbol":"ETH-KRW"}],"failures":[],"mode":"analysis_only"}',
            encoding="utf-8",
        )
        plan_path.write_text(
            (
                '{"minute_collection_batches":['
                '{"batch_index":1,"symbols":["BTC-KRW"],"history_days":365},'
                '{"batch_index":2,"symbols":["ETH-KRW"],"history_days":365}'
                ']}'
            ),
            encoding="utf-8",
        )
        try:
            summary = run_minute_collection_batches(
                topn_plan_path=plan_path,
                config=MinuteBatchRunnerConfig(
                    output_root=output_root,
                    max_batches=1,
                    lane_count=2,
                    lane_index=1,
                ),
            )

            self.assertEqual(summary["lane_count"], 2)
            self.assertEqual(summary["lane_index"], 1)
            self.assertEqual(summary["requested_batch_count"], 1)
            self.assertEqual(summary["results"][0]["batch_index"], 2)
        finally:
            if plan_path.exists():
                plan_path.unlink()
            for summary_path in output_root.glob("minute-batch-runner-summary*.json"):
                summary_path.unlink()
            manifest_path = output_root / "batch-002" / "collection-manifest.json"
            if manifest_path.exists():
                manifest_path.unlink()
            batch_dir = output_root / "batch-002"
            if batch_dir.exists():
                batch_dir.rmdir()
            if output_root.exists():
                output_root.rmdir()

    def test_collection_catalog_reports_completeness_and_research_paths(self) -> None:
        output_root = self.fixture_dir / "tmp-catalog"
        batch_dir = output_root / "batch-001"
        symbol_dir = batch_dir / "BTC_KRW"
        symbol_dir.mkdir(parents=True, exist_ok=True)
        csv_path = symbol_dir / "market-data-bars.csv"
        csv_path.write_text("symbol,timestamp,open,high,low,close,volume,quote_volume,source,ingested_at\n", encoding="utf-8")
        (batch_dir / "collection-manifest.json").write_text(
            (
                '{"runs":[{"symbol":"BTC-KRW","bar_count":3,"requested_bar_count":3,'
                '"history_limited":false,"gap_filled_count":0,'
                '"first_timestamp":"2026-01-01T00:00:00+00:00",'
                '"last_timestamp":"2026-01-01T00:02:00+00:00",'
                f'"market_data_csv":"{csv_path.as_posix()}"'
                '}],"failures":[]}'
            ),
            encoding="utf-8",
        )
        plan_path = self.fixture_dir / "tmp-catalog-plan.json"
        plan_path.write_text('{"tracking_universe":["BTC-KRW","ETH-KRW"]}', encoding="utf-8")
        try:
            catalog = build_collection_catalog(collection_root=output_root, topn_plan_path=plan_path)
            selected = select_research_symbol_paths(catalog, max_symbols=1)

            self.assertEqual(catalog["expected_symbol_count"], 2)
            self.assertEqual(catalog["collected_symbol_count"], 1)
            self.assertEqual(catalog["missing_symbols"], ["ETH-KRW"])
            self.assertEqual(selected, [csv_path])
        finally:
            if plan_path.exists():
                plan_path.unlink()
            for path in [csv_path, batch_dir / "collection-manifest.json"]:
                if path.exists():
                    path.unlink()
            if symbol_dir.exists():
                symbol_dir.rmdir()
            if batch_dir.exists():
                batch_dir.rmdir()
            if output_root.exists():
                output_root.rmdir()

    def test_gap_fill_adds_zero_volume_previous_close_bars(self) -> None:
        bars = generate_dummy_1m_bars(seed=100, periods=5)
        sparse = [bars[0], bars[3], bars[4]]

        result = fill_missing_1m_bars_with_previous_close(sparse)

        self.assertEqual(result.filled_count, 2)
        self.assertEqual(len(result.bars), 5)
        self.assertEqual(result.bars[1].close, bars[0].close)
        self.assertEqual(result.bars[1].volume, 0)
        self.assertIn("gap-filled", result.bars[1].source)
        self.assertEqual(validate_1m_bars(result.bars), result.bars)

    def test_universe_selection_uses_only_point_in_time_history(self) -> None:
        base = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=3)
        eth = [
            replace(bar, symbol="ETH-KRW", quote_volume=bar.quote_volume * 2)
            for bar in generate_dummy_1m_bars(seed=101, symbol="ETH-KRW", periods=3)
        ]
        future_xrp = [
            replace(bar, symbol="XRP-KRW", timestamp=bar.timestamp + timedelta(days=10), quote_volume=10**12)
            for bar in generate_dummy_1m_bars(seed=102, symbol="XRP-KRW", periods=3)
        ]

        selection = select_top_quote_volume_universe(
            [*base, *eth, *future_xrp],
            as_of=base[-1].timestamp + timedelta(minutes=1),
            config=UniverseSelectionConfig(top_n=2, lookback_days=1),
        )

        self.assertEqual(selection.symbols, ("ETH-KRW", "BTC-KRW"))
        self.assertNotIn("XRP-KRW", selection.symbols)
        self.assertIn("before as_of", selection.warning)

    def test_tracking_universe_is_union_of_point_in_time_entry_universes(self) -> None:
        btc = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=5)
        eth = [
            replace(bar, symbol="ETH-KRW", quote_volume=bar.quote_volume * (3 if index < 3 else 0.1))
            for index, bar in enumerate(generate_dummy_1m_bars(seed=101, symbol="ETH-KRW", periods=5))
        ]
        xrp = [
            replace(bar, symbol="XRP-KRW", quote_volume=bar.quote_volume * (0.1 if index < 3 else 4))
            for index, bar in enumerate(generate_dummy_1m_bars(seed=102, symbol="XRP-KRW", periods=5))
        ]

        rolling = build_tracking_union_from_rebalances(
            [*btc, *eth, *xrp],
            rebalance_times=[
                btc[2].timestamp + timedelta(minutes=1),
                btc[4].timestamp + timedelta(minutes=1),
            ],
            config=UniverseSelectionConfig(top_n=1, lookback_days=1),
        )

        self.assertEqual(rolling.mode, "point_in_time_quote_volume_with_tracking_union")
        self.assertIn("ETH-KRW", rolling.tracking_universe)
        self.assertIn("XRP-KRW", rolling.tracking_universe)
        self.assertEqual(len(rolling.entry_universes), 2)
        self.assertIn("new buys only", rolling.warning)

    def test_topn_manifest_tracks_all_point_in_time_entries(self) -> None:
        btc = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=2880)
        eth = [
            replace(bar, symbol="ETH-KRW", quote_volume=bar.quote_volume * (5 if index < 1440 else 0.1))
            for index, bar in enumerate(generate_dummy_1m_bars(seed=101, symbol="ETH-KRW", periods=2880))
        ]
        xrp = [
            replace(bar, symbol="XRP-KRW", quote_volume=bar.quote_volume * (0.1 if index < 1440 else 6))
            for index, bar in enumerate(generate_dummy_1m_bars(seed=102, symbol="XRP-KRW", periods=2880))
        ]

        manifest = build_topn_tracking_manifest(
            [*btc, *eth, *xrp],
            config=TopNExperimentConfig(top_n=1, history_days=365, lookback_days=1, rebalance_days=1),
        )

        self.assertEqual(manifest["universe_policy"], "point_in_time_topn_entry_tracking_union")
        self.assertIn("ETH-KRW", manifest["tracking_universe"])
        self.assertIn("XRP-KRW", manifest["tracking_universe"])
        self.assertGreater(manifest["entry_universe_count"], 0)
        self.assertGreaterEqual(manifest["actual_history_days"], 1)

    def test_upbit_market_symbols_and_storage_estimate_are_deterministic(self) -> None:
        symbols = upbit_krw_symbols_from_markets(
            [
                {"market": "KRW-BTC"},
                {"market": "BTC-ETH"},
                {"market": "KRW-XRP"},
                {"market": "KRW-BTC"},
            ]
        )
        estimate = estimate_minute_storage(symbol_count=50, history_days=365)

        self.assertEqual(symbols, ["BTC-KRW", "XRP-KRW"])
        self.assertEqual(estimate["minute_bars"], 50 * 365 * 24 * 60)
        self.assertGreater(estimate["total_gib_estimate"], 0)

    def test_prelive_readiness_fails_closed_without_full_topn_and_passed_candidate(self) -> None:
        research = run_research_cycle(
            {"BTC-KRW": generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=180)},
            config=BacktestConfig(start_equity=100),
            folds=3,
            dry_run_bars=60,
        )
        readiness = evaluate_prelive_readiness(research_report=research, topn_manifest=None)

        self.assertFalse(readiness["ready"])
        self.assertEqual(readiness["decision"], "fail_closed_strategy_review")
        self.assertIn("missing point-in-time Top-N tracking universe manifest", readiness["reasons"])
        self.assertIn("never authorizes live orders", readiness["warning"])

    def test_ralph_loop_returns_strategy_review_queue_when_gate_fails(self) -> None:
        report = run_ralph_until_prelive(
            {"BTC-KRW": generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=240)},
            backtest_config=BacktestConfig(start_equity=100),
            topn_config=TopNExperimentConfig(top_n=1, history_days=365, lookback_days=1, rebalance_days=1),
            run_config=RalphRunConfig(folds=3, dry_run_bars=60, max_iterations=2),
        )

        self.assertEqual(report["mode"], "analysis_only")
        self.assertFalse(report["ready"])
        self.assertEqual(report["final_decision"], "fail_closed_strategy_review")
        self.assertGreaterEqual(len(report["iterations"][0]["strategy_review_queue"]), 1)
        self.assertIn("live orders remain blocked", report["warning"])

    def test_realistic_intraday_candidates_exclude_4h_signals(self) -> None:
        candidates = default_realistic_intraday_candidates()

        self.assertGreaterEqual(len(candidates), 1)
        self.assertTrue(all(candidate.signal_timeframe_minutes in {1, 5, 15, 30, 60} for candidate in candidates))
        self.assertTrue(all("4h" not in candidate.candidate_id for candidate in candidates))
        with self.assertRaisesRegex(ValueError, "signal_timeframe_minutes"):
            IntradayCandidate("bad-4h", "breakout", "not allowed", 240, {})

    def test_realistic_intraday_executes_signal_on_next_1m_open(self) -> None:
        bars = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=8)
        bars = [replace(bar, open=100.0, high=100.0, low=100.0, close=100.0, volume=1.0, quote_volume=100.0) for bar in bars]
        bars[2] = replace(bars[2], close=101.0, high=101.0, quote_volume=1000.0)
        bars[3] = replace(bars[3], open=102.0, high=103.0, low=101.0, close=102.5)
        candidate = IntradayCandidate(
            "unit-1m-spike",
            "volume_spike",
            "closed 1m signal should execute on the next 1m open",
            1,
            {"lookback": 2, "volume_mult": 5.0, "min_return": 0.005, "take_profit": 0.20, "stop_loss": -0.20, "max_hold_minutes": 2, "order_notional": 25},
        )

        result = run_event_driven_intraday_candidate(candidate, bars, config=BacktestConfig(start_equity=100, fee_bps=0, slippage_bps=0))
        trades = result.report["trades"]

        self.assertEqual(result.signal_count, 1)
        self.assertEqual(len(trades), 2)
        self.assertEqual(trades[0]["timestamp"], bars[3].timestamp.isoformat())
        self.assertEqual(trades[0]["price"], 102.0)

    def test_realistic_intraday_reenters_after_early_sell_before_max_hold(self) -> None:
        bars = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=8)
        bars = [replace(bar, open=100.0, high=100.0, low=100.0, close=100.0, volume=1.0, quote_volume=100.0) for bar in bars]
        bars[2] = replace(bars[2], close=101.0, high=101.0, quote_volume=1000.0)
        bars[3] = replace(bars[3], open=102.0, high=103.0, low=101.0, close=102.5)
        bars[4] = replace(bars[4], close=104.0, high=104.0, quote_volume=3000.0)
        bars[5] = replace(bars[5], open=105.0, high=106.0, low=104.0, close=105.5)
        candidate = IntradayCandidate(
            "unit-1m-reentry",
            "volume_spike",
            "early sell must allow the next signal to re-enter before max hold would have ended",
            1,
            {"lookback": 2, "volume_mult": 5.0, "min_return": 0.005, "take_profit": 0.001, "stop_loss": -0.20, "max_hold_minutes": 5, "order_notional": 25},
        )

        result = run_event_driven_intraday_candidate(candidate, bars, config=BacktestConfig(start_equity=100, fee_bps=0, slippage_bps=0))
        buy_trades = [trade for trade in result.report["trades"] if trade["side"] == "buy"]

        self.assertEqual(len(result.report["trades"]), 4)
        self.assertEqual([trade["timestamp"] for trade in buy_trades], [bars[3].timestamp.isoformat(), bars[5].timestamp.isoformat()])
        self.assertEqual(result.skipped_signal_count, 0)

    def test_realistic_intraday_report_includes_round_trip_metrics(self) -> None:
        # One winning round trip (take-profit) and one losing round trip (stop).
        bars = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=12)
        bars = [replace(bar, open=100.0, high=100.0, low=100.0, close=100.0, volume=1.0, quote_volume=100.0) for bar in bars]
        # First spike -> enter at bar 3 open, take-profit hit on bar 3 high.
        bars[2] = replace(bars[2], close=101.0, high=101.0, quote_volume=1000.0)
        bars[3] = replace(bars[3], open=100.0, high=110.0, low=100.0, close=105.0)
        # Second spike -> enter at bar 7 open, stop-loss hit on bar 7 low.
        bars[6] = replace(bars[6], close=101.0, high=101.0, quote_volume=1000.0)
        bars[7] = replace(bars[7], open=100.0, high=100.0, low=90.0, close=95.0)
        candidate = IntradayCandidate(
            "unit-1m-roundtrips",
            "volume_spike",
            "two round trips for metric checks",
            1,
            {"lookback": 2, "volume_mult": 5.0, "min_return": 0.005, "take_profit": 0.05, "stop_loss": -0.05, "max_hold_minutes": 2, "order_notional": 25},
        )

        report = run_event_driven_intraday_candidate(candidate, bars, config=BacktestConfig(start_equity=100, fee_bps=0, slippage_bps=0)).report

        self.assertEqual(report["round_trip_count"], 2)
        self.assertEqual(report["round_trip_count"], report["trade_count"] // 2)
        self.assertAlmostEqual(report["win_rate"], 0.5, places=6)
        self.assertGreater(report["gross_profit"], 0.0)
        self.assertLess(report["gross_loss"], 0.0)
        self.assertGreater(report["profit_factor"], 0.0)
        self.assertGreaterEqual(report["single_trade_net_pnl_share"], 0.0)
        self.assertLessEqual(report["single_trade_net_pnl_share"], 1.0)

    def test_realistic_artifact_paper_gate_requires_strategy_filter_and_full_metrics(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            started_at = datetime(2026, 6, 10, tzinfo=timezone.utc)
            btc_path = write_market_data_csv(
                generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=200, start=started_at),
                root / "market" / "BTC_KRW",
            )
            catalog = {"symbols": [{"symbol": "BTC-KRW", "bar_count": 200, "history_limited": True, "gap_ratio": 0, "market_data_csv": str(btc_path)}]}
            topn_plan = {"top_n": 50, "lookback_days": 7, "entry_universes": {"2026-06-10": ["BTC-KRW"]}}
            catalog_path = root / "collection-catalog.json"
            topn_path = root / "topn-plan.json"
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            topn_path.write_text(json.dumps(topn_plan), encoding="utf-8")
            preprocess = build_realistic_preprocessing_artifacts(
                PreprocessConfig(run_id="unit-gate", catalog_path=catalog_path, topn_plan_path=topn_path, output_root=root / "preprocessed")
            )

            report = run_realistic_intraday_lab_from_artifacts(
                Path(str(preprocess["manifest_path"])),
                config=BacktestConfig(start_equity=100, fee_bps=10, slippage_bps=10),
                target_paper=1,
                target_research=1,
                max_symbols=1,
                folds=3,
                dry_run_bars=60,
                candidate_ids={"volspike-1m-follow"},
            )

        row = report["matrix"][0]
        # Strategy-filter layer is applied on the validated-artifact path.
        self.assertTrue(row["strategy_filter_applied"])
        # New gate metric fields are present.
        for field in ("round_trip_count_365d", "win_rate_365d", "profit_factor_365d", "single_trade_net_pnl_share_365d", "return_on_seed_365d"):
            self.assertIn(field, row)
        # A 200-bar history symbol cannot clear the 365d gate.
        self.assertFalse(row["passes_paper_gate"])
        self.assertEqual(len(report["paper_candidates"]), 0)

    def test_realistic_intraday_lab_writes_fallback_report_from_catalog(self) -> None:
        with TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            bars = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=1440 * 3)
            csv_path = write_market_data_csv(bars, output_dir)
            catalog = {
                "symbols": [
                    {
                        "symbol": "BTC-KRW",
                        "bar_count": len(bars),
                        "history_limited": True,
                        "gap_ratio": 0,
                        "market_data_csv": str(csv_path),
                    }
                ]
            }

            report = run_realistic_intraday_lab_from_catalog(
                catalog,
                config=BacktestConfig(start_equity=100),
                target_paper=1,
                target_research=2,
                max_symbols=1,
                folds=3,
                dry_run_bars=120,
            )
            paths = write_realistic_intraday_lab_reports(report, output_dir / "lab")

        self.assertEqual(report["mode"], "analysis_only")
        self.assertEqual(report["decision"], "fallback_to_strategy_review")
        self.assertEqual(report["input_path"], "catalog_direct_legacy_research_only")
        self.assertEqual(report["run_classification"], "research_only")
        self.assertIn("next-1m open execution", report["backtest_standard"])
        self.assertEqual(report["allowed_signal_timeframes"], [1, 5, 15, 30, 60])
        self.assertEqual(len(report["paper_candidates"]), 0)
        self.assertTrue(paths["json"].name.endswith("realistic-intraday-lab-report.json"))

    def test_realistic_artifact_lab_fails_closed_on_invalid_artifact(self) -> None:
        with TemporaryDirectory() as temp_dir:
            manifest_path = Path(temp_dir) / "missing-manifest.json"
            report = run_realistic_intraday_lab_from_artifacts(
                manifest_path,
                config=BacktestConfig(start_equity=100),
                target_paper=1,
                target_research=1,
            )

        self.assertEqual(report["decision"], "fallback_to_strategy_review")
        self.assertEqual(report["run_classification"], "research_only")
        self.assertEqual(report["matrix_count"], 0)
        self.assertEqual(len(report["paper_candidates"]), 0)
        self.assertIn("artifact_validation", report["strategy_review_queue"][0]["candidate_id"])

    def test_realistic_artifact_lab_uses_validated_feature_shards(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            started_at = datetime(2026, 6, 10, tzinfo=timezone.utc)
            btc_path = write_market_data_csv(
                generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=180, start=started_at),
                root / "market" / "BTC_KRW",
            )
            catalog = {
                "symbols": [
                    {"symbol": "BTC-KRW", "bar_count": 180, "history_limited": True, "gap_ratio": 0, "market_data_csv": str(btc_path)},
                ]
            }
            topn_plan = {"top_n": 50, "lookback_days": 7, "entry_universes": {"2026-06-10": ["BTC-KRW"]}}
            catalog_path = root / "collection-catalog.json"
            topn_path = root / "topn-plan.json"
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            topn_path.write_text(json.dumps(topn_plan), encoding="utf-8")
            preprocess = build_realistic_preprocessing_artifacts(
                PreprocessConfig(run_id="unit-lab", catalog_path=catalog_path, topn_plan_path=topn_path, output_root=root / "preprocessed")
            )

            report = run_realistic_intraday_lab_from_artifacts(
                Path(str(preprocess["manifest_path"])),
                config=BacktestConfig(start_equity=100, fee_bps=10, slippage_bps=10),
                target_paper=1,
                target_research=1,
                max_symbols=1,
                folds=3,
                dry_run_bars=60,
                candidate_ids={"volspike-1m-follow"},
            )

        self.assertEqual(report["input_path"], "validated_realistic_intraday_v1_artifact")
        self.assertEqual(report["run_classification"], "paper_eligible")
        self.assertEqual(report["symbol_count"], 1)
        self.assertEqual(report["candidate_count"], 1)
        self.assertEqual(report["matrix_count"], 1)
        self.assertEqual(report["matrix"][0]["artifact_feature_path"].endswith("features\\1m\\BTC-KRW.csv.gz") or report["matrix"][0]["artifact_feature_path"].endswith("features/1m/BTC-KRW.csv.gz"), True)

    def test_trailing_stop_exits_on_pullback_from_peak(self) -> None:
        bars = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=8)
        bars = [replace(b, open=100.0, high=100.0, low=100.0, close=100.0, volume=1.0, quote_volume=100.0) for b in bars]
        bars[2] = replace(bars[2], close=101.0, high=101.0, quote_volume=1000.0)  # spike -> entry at bar 3
        bars[3] = replace(bars[3], open=100.0, high=100.0, low=100.0, close=100.0)
        bars[4] = replace(bars[4], open=100.0, high=110.0, low=100.0, close=109.0)  # peak 110
        bars[5] = replace(bars[5], open=108.0, high=108.0, low=105.0, close=105.0)  # 105 <= 110*0.97 -> trail exit
        candidate = IntradayCandidate(
            "trail-unit", "volume_spike", "unit", 1,
            {"lookback": 2, "volume_mult": 5.0, "min_return": 0.005, "take_profit": 9.99, "stop_loss": -0.5, "trailing_stop_pct": 0.03, "max_hold_minutes": 5, "order_notional": 25},
        )
        report = run_event_driven_intraday_candidate(candidate, bars, config=BacktestConfig(start_equity=100, fee_bps=0, slippage_bps=0)).report
        rt = report["round_trips"]
        self.assertEqual(len(rt), 1)
        self.assertEqual(rt[0]["exit_reason"], "trailing")
        # exited near peak(110)*(1-0.03)=106.7, well above entry 100 -> captured the run.
        self.assertGreater(report["net_pnl"], 0.0)

    def test_stagnation_exit_closes_range_bound_trade(self) -> None:
        bars = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=10)
        bars = [replace(b, open=100.0, high=100.0, low=100.0, close=100.0, volume=1.0, quote_volume=100.0) for b in bars]
        bars[2] = replace(bars[2], close=101.0, high=101.0, quote_volume=1000.0)  # spike -> entry at bar 3
        # bars 3.. stay flat at 100 (range-bound) -> stagnation should fire.
        candidate = IntradayCandidate(
            "stag-unit", "volume_spike", "unit", 1,
            {"lookback": 2, "volume_mult": 5.0, "min_return": 0.005, "take_profit": 9.99, "stop_loss": -0.99, "stagnation_window": 3, "stagnation_range_pct": 0.01, "max_hold_minutes": 20, "order_notional": 25},
        )
        report = run_event_driven_intraday_candidate(candidate, bars, config=BacktestConfig(start_equity=100, fee_bps=0, slippage_bps=0)).report
        rt = report["round_trips"]
        self.assertEqual(len(rt), 1)
        self.assertEqual(rt[0]["exit_reason"], "stagnation")
        self.assertLessEqual(rt[0]["hold_minutes"], 5)  # closed soon after the flat window, not at max_hold(20)

    def test_hypothesis_v2_candidates_are_contrarian_with_asymmetric_rr(self) -> None:
        from corini.realistic_intraday_lab import hypothesis_candidates_v2, resolve_candidate_set

        v2 = hypothesis_candidates_v2()
        self.assertGreaterEqual(len(v2), 6)
        for c in v2:
            self.assertIn(c.signal_timeframe_minutes, {5, 15, 30, 60})  # no 1m tight scalps
            tp = abs(float(c.params["take_profit"]))
            sl = abs(float(c.params["stop_loss"]))
            self.assertGreaterEqual(tp, 2.0 * sl)  # reward >> risk fixes the v1 R/R inversion
        # range_fade is the new mechanic; most v2 entries are range-regime only.
        self.assertTrue(any(c.family == "range_fade" for c in v2))
        self.assertEqual(len(resolve_candidate_set("all")), len(resolve_candidate_set("v1")) + len(v2))

    def test_range_fade_enters_near_rolling_low(self) -> None:
        bars = generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=10)
        bars = [replace(b, open=100.0, high=100.0, low=100.0, close=100.0, volume=1.0, quote_volume=100.0) for b in bars]
        # Drive price down so the latest close sits at the rolling low, then a bar to execute on.
        bars[6] = replace(bars[6], open=95.0, high=95.0, low=95.0, close=95.0)
        bars[7] = replace(bars[7], open=95.0, high=96.0, low=95.0, close=95.5)
        candidate = IntradayCandidate("rf-unit", "range_fade", "unit", 1, {"lookback": 5, "low_pct": 0.005, "take_profit": 0.03, "stop_loss": -0.015, "max_hold_minutes": 3, "order_notional": 25})
        result = run_event_driven_intraday_candidate(candidate, bars, config=BacktestConfig(start_equity=100, fee_bps=0, slippage_bps=0))
        self.assertGreaterEqual(result.signal_count, 1)

    def test_realistic_artifact_lab_runs_v2_candidate_set(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            started_at = datetime(2026, 6, 10, tzinfo=timezone.utc)
            btc_path = write_market_data_csv(generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=200, start=started_at), root / "market" / "BTC_KRW")
            catalog = {"symbols": [{"symbol": "BTC-KRW", "bar_count": 200, "history_limited": True, "gap_ratio": 0, "market_data_csv": str(btc_path)}]}
            topn_plan = {"top_n": 50, "lookback_days": 7, "entry_universes": {"2026-06-10": ["BTC-KRW"]}}
            (root / "collection-catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
            (root / "topn-plan.json").write_text(json.dumps(topn_plan), encoding="utf-8")
            preprocess = build_realistic_preprocessing_artifacts(PreprocessConfig(run_id="unit-v2", catalog_path=root / "collection-catalog.json", topn_plan_path=root / "topn-plan.json", output_root=root / "preprocessed"))

            from corini.realistic_intraday_lab import hypothesis_candidates_v2
            report = run_realistic_intraday_lab_from_artifacts(
                Path(str(preprocess["manifest_path"])),
                config=BacktestConfig(start_equity=100, fee_bps=10, slippage_bps=10),
                max_symbols=1, folds=3, dry_run_bars=60,
                candidate_set=hypothesis_candidates_v2(),
            )

        ids = {str(row["base_candidate_id"]) for row in report["matrix"]}
        self.assertTrue(any(i.endswith("-v2") for i in ids))
        self.assertTrue(all(str(row["candidate_id"]).find("::") > 0 for row in report["matrix"]))

    def test_realistic_intraday_combine_dedups_and_carries_replay(self) -> None:
        from corini.realistic_intraday_lab import combine_realistic_intraday_reports

        def chunk(candidate_id: str, score: float, passes: bool, symbol_count: int) -> dict[str, object]:
            row = {"candidate_id": candidate_id, "base_candidate_id": candidate_id.split("::")[0], "family": "f", "symbol": candidate_id.split("::")[1], "signal_timeframe_minutes": 5, "score": score, "passes_paper_gate": passes, "net_pnl_365d": 1.0, "trade_count_365d": 1, "positive_short_period_count": 0, "walk_forward_positive_ratio": 0.0, "dry_run_net_pnl": 0.0, "rejection_reasons": "" if passes else "x"}
            return {
                "matrix": [row],
                "symbol_count": symbol_count,
                "candidate_count": 1,
                "decision": "fallback_to_strategy_review",
                "replay_logs": [{"candidate_id": candidate_id, "timestamp": "t", "equity": 1.0}],
                "start_equity": 100,
            }

        reports = [
            chunk("a::BTC-KRW", 5.0, False, 30),
            chunk("b::ETH-KRW", 9.0, False, 30),
            chunk("a::BTC-KRW", 5.0, False, 30),  # duplicate candidate row
        ]
        combined = combine_realistic_intraday_reports(reports, target_paper=3, target_research=10)

        self.assertEqual(combined["matrix_count"], 2)
        self.assertEqual(combined["duplicate_candidate_row_count"], 1)
        self.assertEqual(combined["symbol_count"], 90)
        # Deterministic order: higher score first.
        self.assertEqual([row["candidate_id"] for row in combined["matrix"]], ["b::ETH-KRW", "a::BTC-KRW"])
        # Replay logs carried for the selected (research) candidates, deduped set.
        self.assertEqual({event["candidate_id"] for event in combined["replay_logs"]}, {"a::BTC-KRW", "b::ETH-KRW"})

    def test_realistic_intraday_charts_write_korean_svg_report(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            report = {
                "decision": "fallback_to_strategy_review",
                "matrix_count": 1,
                "start_equity": 100.0,
                "paper_candidates": [],
                "matrix": [
                    {
                        "base_candidate_id": "unit",
                        "symbol": "BTC-KRW",
                        "net_pnl_365d": 12.5,
                        "trade_count_365d": 4,
                    }
                ],
            }
            report_path = root / "realistic-intraday-lab-report.json"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            (root / "candidate-replay-log.csv").write_text(
                "candidate_id,base_candidate_id,family,symbol,signal_timeframe_minutes,timestamp,event,side,equity,cash,held_position_active,position_notional,trade_count,net_pnl\n"
                "unit::BTC,unit,unit,BTC-KRW,1,2026-06-10T00:01:00+00:00,trade,buy,100.5,75,true,25,1,0.5\n"
                "unit::BTC,unit,unit,BTC-KRW,1,2026-06-10T00:02:00+00:00,trade,sell,112.5,112.5,false,0,2,12.5\n",
                encoding="utf-8",
            )

            paths = generate_realistic_intraday_charts(report_path, root / "charts")

            self.assertTrue(paths["cumulative_return_svg"].exists())
            self.assertTrue(paths["seed_equity_svg"].exists())
            self.assertTrue(paths["index_html"].exists())
            self.assertIn("realistic-intraday-v1", paths["index_html"].read_text(encoding="utf-8"))

    def test_realistic_artifact_default_policies_validate(self) -> None:
        with TemporaryDirectory() as temp_dir:
            policy_paths = ensure_default_policy_files(
                Path(temp_dir),
                created_at="2026-06-10T00:00:00+00:00",
            )
            as_of = datetime(2026, 6, 10, 1, tzinfo=timezone.utc)

            reasons = [
                reason
                for kind, path in policy_paths.items()
                for reason in validate_policy_file(path, policy_kind=kind, validation_as_of=as_of)
            ]

        self.assertEqual(reasons, [])

    def test_realistic_artifact_policy_rejects_stale_and_bad_window(self) -> None:
        with TemporaryDirectory() as temp_dir:
            policy_dir = Path(temp_dir)
            policy_paths = ensure_default_policy_files(policy_dir, created_at="2026-06-08T00:00:00+00:00")
            readiness_reasons = validate_policy_file(
                policy_paths["readiness"],
                policy_kind="readiness",
                validation_as_of=datetime(2026, 6, 10, 1, tzinfo=timezone.utc),
            )
            bad_news = policy_dir / "bad-news.json"
            bad_news.write_text(
                json.dumps(
                    {
                        "schema_version": "news_risk_policy.v1",
                        "updated_at": "2026-06-10T00:00:00+00:00",
                        "valid_until": None,
                        "windows": [
                            {
                                "start_utc": "2026-06-10T02:00:00+00:00",
                                "end_utc": "2026-06-10T01:00:00+00:00",
                                "symbols": ["BTC-KRW"],
                                "severity": "medium",
                                "reason": "bad range",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            news_reasons = validate_policy_file(
                bad_news,
                policy_kind="news_risk",
                validation_as_of=datetime(2026, 6, 10, 1, tzinfo=timezone.utc),
            )

        self.assertIn("stale_readiness_signal", readiness_reasons)
        self.assertIn("invalid_news_risk_window_range_0", news_reasons)

    def test_realistic_artifact_manifest_validation_fails_closed_on_missing_policy(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "universe").mkdir()
            required = "universe/daily-entry-universe.csv"
            (root / required).write_text("rebalance_as_of_utc,symbol\n2026-06-10T00:00:00+00:00,BTC-KRW\n", encoding="utf-8")
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "status": "ready",
                "run_id": "unit",
                "created_at": "2026-06-10T00:00:00+00:00",
                "validated_at": "2026-06-10T00:30:00+00:00",
                "validator_version": VALIDATOR_VERSION,
                "code_version": CODE_VERSION,
                "git_commit": "unit",
                "dirty_worktree": True,
                "hash_algorithm": HASH_ALGORITHM,
                "blacklist_policy_path": "policies/missing-blacklist.json",
                "news_risk_policy_path": "policies/missing-news.json",
                "risk_defense_policy_path": "policies/missing-risk.json",
                "readiness_signal_path": "policies/missing-readiness.json",
                "required_files": [required],
                "input_hashes": build_required_hashes(root, [required]),
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            result = validate_artifact_manifest(
                root / "manifest.json",
                validation_as_of=datetime(2026, 6, 10, 1, tzinfo=timezone.utc),
            )

        self.assertEqual(result.artifact_status, "fail_closed")
        self.assertEqual(result.run_classification, "research_only")
        self.assertIn("missing_blacklist_policy", result.failure_reasons)

    def test_realistic_preprocessing_builds_valid_small_artifacts(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            started_at = datetime(2026, 6, 10, tzinfo=timezone.utc)
            btc_path = write_market_data_csv(
                generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=90, start=started_at),
                root / "market" / "BTC_KRW",
            )
            xrp_path = write_market_data_csv(
                generate_dummy_1m_bars(seed=101, symbol="XRP-KRW", periods=90, start=started_at),
                root / "market" / "XRP_KRW",
            )
            catalog = {
                "symbols": [
                    {"symbol": "BTC-KRW", "bar_count": 90, "history_limited": False, "gap_ratio": 0, "market_data_csv": str(btc_path)},
                    {"symbol": "XRP-KRW", "bar_count": 90, "history_limited": False, "gap_ratio": 0, "market_data_csv": str(xrp_path)},
                ]
            }
            topn_plan = {
                "top_n": 50,
                "lookback_days": 7,
                "entry_universes": {
                    "2026-06-10": ["BTC-KRW", "XRP-KRW"],
                },
            }
            catalog_path = root / "collection-catalog.json"
            topn_path = root / "topn-plan.json"
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            topn_path.write_text(json.dumps(topn_plan), encoding="utf-8")

            result = build_realistic_preprocessing_artifacts(
                PreprocessConfig(
                    run_id="unit",
                    catalog_path=catalog_path,
                    topn_plan_path=topn_path,
                    output_root=root / "preprocessed",
                )
            )
            validation = validate_artifact_manifest(Path(str(result["manifest_path"])))

            feature_path = root / "preprocessed" / "unit" / "features" / "1m" / "BTC-KRW.csv.gz"
            import gzip

            with gzip.open(feature_path, "rt", newline="", encoding="utf-8") as handle:
                feature_rows = list(__import__("csv").DictReader(handle))

            self.assertEqual(result["symbol_count"], 2)
            self.assertEqual(validation.artifact_status, "ready")
            self.assertTrue(feature_rows)
            self.assertEqual(feature_rows[0]["entry_universe_eligible"], "True")
            self.assertIn("common_entry_allowed", feature_rows[0])
            self.assertTrue((root / "preprocessed" / "unit" / "features" / "60m" / "BTC-KRW.csv.gz").exists())

    def _build_resume_artifacts(self, root: Path, *, run_id: str, resume: bool) -> dict[str, object]:
        started_at = datetime(2026, 6, 10, tzinfo=timezone.utc)
        btc_path = write_market_data_csv(
            generate_dummy_1m_bars(seed=100, symbol="BTC-KRW", periods=120, start=started_at),
            root / "market" / "BTC_KRW",
        )
        xrp_path = write_market_data_csv(
            generate_dummy_1m_bars(seed=101, symbol="XRP-KRW", periods=120, start=started_at),
            root / "market" / "XRP_KRW",
        )
        catalog = {
            "symbols": [
                {"symbol": "BTC-KRW", "bar_count": 120, "history_limited": False, "gap_ratio": 0, "market_data_csv": str(btc_path)},
                {"symbol": "XRP-KRW", "bar_count": 120, "history_limited": False, "gap_ratio": 0, "market_data_csv": str(xrp_path)},
            ]
        }
        topn_plan = {"top_n": 50, "lookback_days": 7, "entry_universes": {"2026-06-10": ["BTC-KRW", "XRP-KRW"]}}
        catalog_path = root / "collection-catalog.json"
        topn_path = root / "topn-plan.json"
        catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
        topn_path.write_text(json.dumps(topn_plan), encoding="utf-8")
        return build_realistic_preprocessing_artifacts(
            PreprocessConfig(
                run_id=run_id,
                catalog_path=catalog_path,
                topn_plan_path=topn_path,
                output_root=root / "preprocessed",
                resume=resume,
            )
        )

    @staticmethod
    def _shard_content(root: Path) -> dict[str, list[dict[str, str]]]:
        import csv as _csv
        import gzip as _gzip

        content: dict[str, list[dict[str, str]]] = {}
        for shard in sorted(root.rglob("*.csv.gz")):
            with _gzip.open(shard, "rt", newline="", encoding="utf-8") as handle:
                content[str(shard.relative_to(root))] = list(_csv.DictReader(handle))
        return content

    def test_realistic_preprocessing_resume_reuses_completed_shards(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = self._build_resume_artifacts(root, run_id="resume", resume=True)
            run_root = root / "preprocessed" / "resume"
            first_content = self._shard_content(run_root)

            second = self._build_resume_artifacts(root, run_id="resume", resume=True)
            second_content = self._shard_content(run_root)

            self.assertEqual(first["processed_symbol_count"], 2)
            self.assertEqual(first["reused_symbol_count"], 0)
            # Second run trusts the existing shards and rebuilds nothing.
            self.assertEqual(second["reused_symbol_count"], 2)
            self.assertEqual(second["processed_symbol_count"], 0)
            # Resumed output is byte-for-byte identical in decompressed content,
            # including the global market and BTC state rebuilt from the cache.
            self.assertEqual(first_content, second_content)
            self.assertEqual(
                validate_artifact_manifest(Path(str(second["manifest_path"]))).artifact_status,
                "ready",
            )

    def test_realistic_preprocessing_resume_rebuilds_when_shard_missing(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._build_resume_artifacts(root, run_id="resume", resume=True)
            run_root = root / "preprocessed" / "resume"
            # Simulate a crash that left one symbol without its 60m aggregate shard.
            (run_root / "features" / "60m" / "XRP-KRW.csv.gz").unlink()

            second = self._build_resume_artifacts(root, run_id="resume", resume=True)

            self.assertEqual(second["reused_symbol_count"], 1)
            self.assertEqual(second["processed_symbol_count"], 1)
            self.assertTrue((run_root / "features" / "60m" / "XRP-KRW.csv.gz").exists())
            self.assertEqual(
                validate_artifact_manifest(Path(str(second["manifest_path"]))).artifact_status,
                "ready",
            )

    def test_bithumb_public_adapter_rejects_unsupported_limit_and_symbol(self) -> None:
        adapter = BithumbPublicCandleAdapter(get_json=lambda _url: [])

        with self.assertRaisesRegex(MarketDataError, "count max"):
            adapter.fetch_1m_bars(MarketDataRequest(symbol="BTC-KRW", limit=201))
        with self.assertRaisesRegex(MarketDataError, "KRW markets"):
            adapter.fetch_1m_bars(MarketDataRequest(symbol="BTC-USDT", limit=1))

    def test_phase1_code_has_no_live_order_surface(self) -> None:
        forbidden_names = {"place_order", "submit_order", "withdraw", "set_leverage"}
        modules = [
            __import__("corini.arbitrage").arbitrage,
            __import__("corini.backtest").backtest,
            __import__("corini.bithumb").bithumb,
            __import__("corini.catalog").catalog,
            __import__("corini.collection").collection,
            __import__("corini.compare").compare,
            __import__("corini.csv_data").csv_data,
            __import__("corini.dca").dca,
            __import__("corini.grid").grid,
            __import__("corini.market_data").market_data,
            __import__("corini.multi_period_lab").multi_period_lab,
            __import__("corini.normalization").normalization,
            __import__("corini.ralph").ralph,
            __import__("corini.readiness").readiness,
            __import__("corini.regime_lab").regime_lab,
            __import__("corini.regime_charts").regime_charts,
            __import__("corini.common_filters").common_filters,
            __import__("corini.realistic_artifacts").realistic_artifacts,
            __import__("corini.realistic_intraday_charts").realistic_intraday_charts,
            __import__("corini.realistic_intraday_lab").realistic_intraday_lab,
            __import__("corini.realistic_preprocessing").realistic_preprocessing,
            __import__("corini.research").research,
            __import__("corini.strategy_lab").strategy_lab,
            __import__("corini.strategy_lab_charts").strategy_lab_charts,
            __import__("corini.swing").swing,
            __import__("corini.topn").topn,
            __import__("corini.topn_daily").topn_daily,
            __import__("corini.topn_minute_runner").topn_minute_runner,
            __import__("corini.universe").universe,
            __import__("corini.upbit").upbit,
            __import__("corini.risk").risk,
        ]
        public_names = {name for module in modules for name in dir(module)}

        self.assertTrue(forbidden_names.isdisjoint(public_names))


if __name__ == "__main__":
    unittest.main()
