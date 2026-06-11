from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path

from corini.arbitrage import ArbitrageScanConfig, generate_synthetic_cross_venue_bars, scan_arbitrage_premium
from corini.backtest import CONSERVATIVE_FEE_BPS, CONSERVATIVE_SLIPPAGE_BPS, BacktestConfig, run_backtest
from corini.bithumb import BithumbPublicCandleAdapter
from corini.collection import collect_public_history_for_symbols
from corini.compare import compare_phase1_strategies
from corini.csv_data import build_data_quality_report, load_csv_1m_bars
from corini.dca import DcaConfig, run_dca_backtest
from corini.dummy_data import generate_dummy_1m_bars
from corini.grid import GridConfig, run_grid_backtest
from corini.market_data import DeterministicMarketDataAdapter, MarketDataRequest, require_ready_market_data
from corini.normalization import fill_missing_1m_bars_with_previous_close
from corini.reports import (
    write_comparison_reports,
    write_data_quality_report,
    write_json_document,
    write_jsonl,
    write_market_data_csv,
    write_ralph_reports,
    write_research_cycle_reports,
    write_reports,
)
from corini.research import load_market_data_dir, run_research_cycle
from corini.ralph import RalphRunConfig, run_ralph_until_prelive
from corini.risk import RiskConfig
from corini.strategy import SmaCrossStrategy
from corini.swing import SwingConfig, run_swing_backtest
from corini.topn import TopNExperimentConfig, estimate_minute_storage
from corini.upbit import UpbitPublicCandleAdapter


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a deterministic local Phase 1 backtest.")
    parser.add_argument("--seed", type=int, default=100)
    parser.add_argument("--start-equity", type=float, default=100.0)
    parser.add_argument("--fee-bps", type=float, default=CONSERVATIVE_FEE_BPS)
    parser.add_argument("--slippage-bps", type=float, default=CONSERVATIVE_SLIPPAGE_BPS)
    parser.add_argument("--periods", type=int, default=240)
    parser.add_argument(
        "--strategy",
        choices=(
            "sma-cross",
            "dca",
            "swing",
            "grid",
            "all",
            "arbitrage-scan",
            "research-cycle",
            "ralph",
            "ralph-catalog",
            "upbit-topn-daily-plan",
            "run-topn-minute-batches",
            "collection-catalog",
            "strategy-lab",
            "strategy-lab-charts",
            "multi-period-lab",
            "multi-period-combine",
            "realistic-preprocess",
            "realistic-validate-artifacts",
            "realistic-artifact-lab",
            "realistic-intraday-lab",
            "realistic-intraday-combine",
            "realistic-intraday-charts",
            "regime-adaptive-lab",
            "regime-adaptive-combine",
            "regime-adaptive-charts",
        ),
        default="sma-cross",
    )
    parser.add_argument(
        "--data-source",
        choices=("dummy", "adapter-dummy", "csv", "bithumb-public", "upbit-public"),
        default="dummy",
    )
    parser.add_argument("--symbol", default="BTC-KRW")
    parser.add_argument("--symbols", default="")
    parser.add_argument("--csv-path", type=Path)
    parser.add_argument("--csv-timezone", choices=("reject", "UTC", "KST"), default="reject")
    parser.add_argument("--history-days", type=float, default=0.0)
    parser.add_argument("--request-delay-seconds", type=float, default=0.12)
    parser.add_argument("--fill-missing-candles", action="store_true")
    parser.add_argument("--write-raw-payloads", action="store_true")
    parser.add_argument("--run-symbol-backtests", action="store_true")
    parser.add_argument("--dca-interval-minutes", type=int, default=30)
    parser.add_argument("--dca-order-notional", type=float, default=10.0)
    parser.add_argument("--grid-lower-price", type=float, default=98.0)
    parser.add_argument("--grid-upper-price", type=float, default=104.0)
    parser.add_argument("--grid-count", type=int, default=7)
    parser.add_argument("--grid-order-notional", type=float, default=10.0)
    parser.add_argument("--grid-max-inventory-notional", type=float, default=50.0)
    parser.add_argument("--swing-trend-window", type=int, default=20)
    parser.add_argument("--risk-fraction-per-trade", type=float, default=0.02)
    parser.add_argument("--max-position-notional", type=float, default=50.0)
    parser.add_argument("--stop-loss-pct", type=float, default=0.02)
    parser.add_argument("--take-profit-pct", type=float, default=0.04)
    parser.add_argument("--max-hold-bars", type=int, default=60)
    parser.add_argument("--arb-entry-threshold-pct", type=float, default=1.0)
    parser.add_argument("--arb-exit-threshold-pct", type=float, default=0.2)
    parser.add_argument("--synthetic-fx-rate", type=float, default=1300.0)
    parser.add_argument("--research-data-dir", type=Path)
    parser.add_argument("--topn-plan-path", type=Path)
    parser.add_argument("--minute-output-root", type=Path, default=Path("reports") / "upbit-topn-minute-collection")
    parser.add_argument("--collection-root", type=Path)
    parser.add_argument("--catalog-path", type=Path)
    parser.add_argument("--strategy-lab-report-path", type=Path)
    parser.add_argument("--research-max-symbols", type=int, default=30)
    parser.add_argument("--research-symbol-offset", type=int, default=0)
    parser.add_argument("--multi-period-report-paths", default="")
    parser.add_argument("--realistic-intraday-report-paths", default="")
    parser.add_argument("--realistic-report-path", type=Path)
    parser.add_argument("--regime-report-paths", default="")
    parser.add_argument("--regime-report-path", type=Path)
    parser.add_argument("--candidate-report-path", type=Path)
    parser.add_argument("--artifact-manifest-path", type=Path)
    parser.add_argument("--preprocess-run-id", default="")
    parser.add_argument("--preprocess-max-bars-per-symbol", type=int, default=0)
    parser.add_argument("--preprocess-no-resume", action="store_true", help="rebuild every symbol shard even if it already exists")
    parser.add_argument("--candidate-ids", default="")
    parser.add_argument("--candidate-set", default="v1", choices=["v1", "v2", "all"], help="which intraday candidate set to evaluate")
    parser.add_argument("--research-max-bars-per-symbol", type=int, default=43200)
    parser.add_argument("--include-history-limited-research", action="store_true")
    parser.add_argument("--target-valid-candidates", type=int, default=5)
    parser.add_argument("--target-paper-candidates", type=int, default=3)
    parser.add_argument("--target-research-candidates", type=int, default=5)
    parser.add_argument("--walk-forward-folds", type=int, default=3)
    parser.add_argument("--dry-run-bars", type=int, default=1440)
    parser.add_argument("--top-n", type=int, default=50)
    parser.add_argument("--topn-history-days", type=int, default=365)
    parser.add_argument("--topn-lookback-days", type=int, default=7)
    parser.add_argument("--topn-rebalance-days", type=int, default=1)
    parser.add_argument("--topn-max-symbols", type=int)
    parser.add_argument("--topn-minute-batch-size", type=int, default=10)
    parser.add_argument("--ralph-max-iterations", type=int, default=3)
    parser.add_argument("--max-minute-batches", type=int)
    parser.add_argument("--minute-lane-count", type=int, default=1)
    parser.add_argument("--minute-lane-index", type=int, default=0)
    parser.add_argument("--output-dir", type=Path, default=Path("reports") / "phase-1")
    args = parser.parse_args()

    if args.strategy == "realistic-preprocess":
        from corini.realistic_preprocessing import PreprocessConfig, build_realistic_preprocessing_artifacts

        if args.catalog_path is None:
            parser.error("--catalog-path is required when --strategy realistic-preprocess")
        if args.topn_plan_path is None:
            parser.error("--topn-plan-path is required when --strategy realistic-preprocess")
        run_id = args.preprocess_run_id or "local"
        result = build_realistic_preprocessing_artifacts(
            PreprocessConfig(
                run_id=run_id,
                catalog_path=args.catalog_path,
                topn_plan_path=args.topn_plan_path,
                output_root=Path("data") / "runtime" / "preprocessed" / "realistic-intraday-v1",
                max_symbols=args.research_max_symbols,
                symbol_offset=args.research_symbol_offset,
                max_bars_per_symbol=args.preprocess_max_bars_per_symbol or None,
                resume=not args.preprocess_no_resume,
            )
        )
        print("strategy=realistic-preprocess")
        print(f"run_id={run_id}")
        print(f"root={result['root']}")
        print(f"manifest_path={result['manifest_path']}")
        print(f"symbol_count={result['symbol_count']}")
        print(f"reused_symbol_count={result['reused_symbol_count']}")
        print(f"processed_symbol_count={result['processed_symbol_count']}")
        print(f"artifact_status={result['validation']['artifact_status']}")
        print(f"run_classification={result['validation']['run_classification']}")
        return 0

    if args.strategy == "realistic-validate-artifacts":
        from corini.realistic_artifacts import validate_artifact_manifest

        if args.artifact_manifest_path is None:
            parser.error("--artifact-manifest-path is required when --strategy realistic-validate-artifacts")
        result = validate_artifact_manifest(args.artifact_manifest_path)
        print("strategy=realistic-validate-artifacts")
        print(f"manifest_path={args.artifact_manifest_path}")
        print(f"artifact_status={result.artifact_status}")
        print(f"run_classification={result.run_classification}")
        print(f"failure_reasons={';'.join(result.failure_reasons)}")
        return 0

    if args.strategy == "strategy-lab":
        import json
        from corini.strategy_lab import run_strategy_lab_from_catalog, write_strategy_lab_reports

        if args.catalog_path is None:
            parser.error("--catalog-path is required when --strategy strategy-lab")
        catalog = json.loads(args.catalog_path.read_text(encoding="utf-8"))
        report = run_strategy_lab_from_catalog(
            catalog,
            config=BacktestConfig(
                start_equity=args.start_equity,
                fee_bps=args.fee_bps,
                slippage_bps=args.slippage_bps,
            ),
            max_symbols=args.research_max_symbols,
            max_bars_per_symbol=args.research_max_bars_per_symbol,
            target_valid=args.target_valid_candidates,
            target_research=args.target_research_candidates,
            folds=args.walk_forward_folds,
            dry_run_bars=args.dry_run_bars,
        )
        paths = write_strategy_lab_reports(report, args.output_dir)
        print("strategy=strategy-lab")
        print(f"catalog_path={args.catalog_path}")
        print(f"research_symbol_count={report['research_symbol_count']}")
        print(f"candidate_count={report['candidate_count']}")
        print(f"valid_candidate_count={len(report['valid_candidates'])}")
        print(f"research_candidate_count={len(report['research_candidates'])}")
        print(f"decision={report['decision']}")
        for kind, path in paths.items():
            print(f"{kind}={path}")
        return 0

    if args.strategy == "multi-period-lab":
        import json
        from corini.multi_period_lab import run_multi_period_lab_from_catalog, write_multi_period_lab_reports

        if args.catalog_path is None:
            parser.error("--catalog-path is required when --strategy multi-period-lab")
        catalog = json.loads(args.catalog_path.read_text(encoding="utf-8"))
        report = run_multi_period_lab_from_catalog(
            catalog,
            config=BacktestConfig(
                start_equity=args.start_equity,
                fee_bps=args.fee_bps,
                slippage_bps=args.slippage_bps,
            ),
            target_paper=args.target_paper_candidates,
            target_research=args.target_research_candidates,
            max_symbols=args.research_max_symbols,
            symbol_offset=args.research_symbol_offset,
            folds=args.walk_forward_folds,
            dry_run_bars=args.dry_run_bars,
            candidate_ids={candidate_id.strip() for candidate_id in args.candidate_ids.split(",") if candidate_id.strip()} or None,
        )
        paths = write_multi_period_lab_reports(report, args.output_dir)
        print("strategy=multi-period-lab")
        print(f"decision={report['decision']}")
        print(f"symbol_count={report['symbol_count']}")
        print(f"symbol_offset={report['symbol_offset']}")
        print(f"matrix_count={report['matrix_count']}")
        print(f"paper_candidate_count={len(report['paper_candidates'])}")
        print(f"research_candidate_count={len(report['research_candidates'])}")
        for kind, path in paths.items():
            print(f"{kind}={path}")
        return 0

    if args.strategy == "multi-period-combine":
        import json
        from corini.multi_period_lab import combine_multi_period_lab_reports, write_multi_period_lab_reports

        report_paths = [Path(path.strip()) for path in args.multi_period_report_paths.split(",") if path.strip()]
        if not report_paths:
            parser.error("--multi-period-report-paths is required when --strategy multi-period-combine")
        reports = [json.loads(path.read_text(encoding="utf-8")) for path in report_paths]
        report = combine_multi_period_lab_reports(
            reports,
            target_paper=args.target_paper_candidates,
            target_research=args.target_research_candidates,
        )
        paths = write_multi_period_lab_reports(report, args.output_dir)
        print("strategy=multi-period-combine")
        print(f"decision={report['decision']}")
        print(f"symbol_count={report['symbol_count']}")
        print(f"matrix_count={report['matrix_count']}")
        print(f"paper_candidate_count={len(report['paper_candidates'])}")
        print(f"research_candidate_count={len(report['research_candidates'])}")
        for kind, path in paths.items():
            print(f"{kind}={path}")
        return 0

    if args.strategy == "realistic-intraday-lab":
        import json
        from corini.realistic_intraday_lab import run_realistic_intraday_lab_from_catalog, write_realistic_intraday_lab_reports

        if args.catalog_path is None:
            parser.error("--catalog-path is required when --strategy realistic-intraday-lab")
        catalog = json.loads(args.catalog_path.read_text(encoding="utf-8"))
        report = run_realistic_intraday_lab_from_catalog(
            catalog,
            config=BacktestConfig(
                start_equity=args.start_equity,
                fee_bps=args.fee_bps,
                slippage_bps=args.slippage_bps,
            ),
            target_paper=args.target_paper_candidates,
            target_research=args.target_research_candidates,
            max_symbols=args.research_max_symbols,
            symbol_offset=args.research_symbol_offset,
            folds=args.walk_forward_folds,
            dry_run_bars=args.dry_run_bars,
            candidate_ids={candidate_id.strip() for candidate_id in args.candidate_ids.split(",") if candidate_id.strip()} or None,
        )
        paths = write_realistic_intraday_lab_reports(report, args.output_dir)
        print("strategy=realistic-intraday-lab")
        print(f"decision={report['decision']}")
        print(f"backtest_standard={report['backtest_standard']}")
        print(f"symbol_count={report['symbol_count']}")
        print(f"symbol_offset={report['symbol_offset']}")
        print(f"matrix_count={report['matrix_count']}")
        print(f"paper_candidate_count={len(report['paper_candidates'])}")
        print(f"research_candidate_count={len(report['research_candidates'])}")
        for kind, path in paths.items():
            print(f"{kind}={path}")
        return 0

    if args.strategy == "realistic-artifact-lab":
        from corini.realistic_intraday_lab import resolve_candidate_set, run_realistic_intraday_lab_from_artifacts, write_realistic_intraday_lab_reports

        if args.artifact_manifest_path is None:
            parser.error("--artifact-manifest-path is required when --strategy realistic-artifact-lab")
        report = run_realistic_intraday_lab_from_artifacts(
            args.artifact_manifest_path,
            config=BacktestConfig(
                start_equity=args.start_equity,
                fee_bps=args.fee_bps,
                slippage_bps=args.slippage_bps,
            ),
            target_paper=args.target_paper_candidates,
            target_research=args.target_research_candidates,
            max_symbols=args.research_max_symbols,
            symbol_offset=args.research_symbol_offset,
            folds=args.walk_forward_folds,
            dry_run_bars=args.dry_run_bars,
            candidate_ids={candidate_id.strip() for candidate_id in args.candidate_ids.split(",") if candidate_id.strip()} or None,
            candidate_set=resolve_candidate_set(args.candidate_set),
        )
        paths = write_realistic_intraday_lab_reports(report, args.output_dir)
        print("strategy=realistic-artifact-lab")
        print(f"decision={report['decision']}")
        print(f"run_classification={report['run_classification']}")
        print(f"backtest_standard={report['backtest_standard']}")
        print(f"symbol_count={report['symbol_count']}")
        print(f"symbol_offset={report['symbol_offset']}")
        print(f"matrix_count={report['matrix_count']}")
        print(f"paper_candidate_count={len(report['paper_candidates'])}")
        print(f"research_candidate_count={len(report['research_candidates'])}")
        for kind, path in paths.items():
            print(f"{kind}={path}")
        return 0

    if args.strategy == "realistic-intraday-combine":
        import json
        from corini.realistic_intraday_lab import combine_realistic_intraday_reports, write_realistic_intraday_lab_reports

        report_paths = [Path(path.strip()) for path in args.realistic_intraday_report_paths.split(",") if path.strip()]
        if not report_paths:
            parser.error("--realistic-intraday-report-paths is required when --strategy realistic-intraday-combine")
        reports = [json.loads(path.read_text(encoding="utf-8")) for path in report_paths]
        report = combine_realistic_intraday_reports(
            reports,
            target_paper=args.target_paper_candidates,
            target_research=args.target_research_candidates,
        )
        paths = write_realistic_intraday_lab_reports(report, args.output_dir)
        print("strategy=realistic-intraday-combine")
        print(f"decision={report['decision']}")
        print(f"backtest_standard={report['backtest_standard']}")
        print(f"symbol_count={report['symbol_count']}")
        print(f"matrix_count={report['matrix_count']}")
        print(f"paper_candidate_count={len(report['paper_candidates'])}")
        print(f"research_candidate_count={len(report['research_candidates'])}")
        for kind, path in paths.items():
            print(f"{kind}={path}")
        return 0

    if args.strategy == "realistic-intraday-charts":
        from corini.realistic_intraday_charts import generate_realistic_intraday_charts

        if args.realistic_report_path is None:
            parser.error("--realistic-report-path is required when --strategy realistic-intraday-charts")
        paths = generate_realistic_intraday_charts(
            args.realistic_report_path,
            args.output_dir,
            display_seed_krw=1_000_000.0,
            top_n=args.target_research_candidates + args.target_paper_candidates,
        )
        print("strategy=realistic-intraday-charts")
        for kind, path in paths.items():
            print(f"{kind}={path}")
        return 0

    if args.strategy == "regime-adaptive-lab":
        import json
        from corini.regime_lab import run_regime_adaptive_lab

        if args.catalog_path is None:
            parser.error("--catalog-path is required when --strategy regime-adaptive-lab")
        if args.candidate_report_path is None:
            parser.error("--candidate-report-path is required when --strategy regime-adaptive-lab")
        report = run_regime_adaptive_lab(
            catalog=json.loads(args.catalog_path.read_text(encoding="utf-8")),
            candidate_report=json.loads(args.candidate_report_path.read_text(encoding="utf-8")),
            config=BacktestConfig(
                start_equity=args.start_equity,
                fee_bps=args.fee_bps,
                slippage_bps=args.slippage_bps,
            ),
            output_dir=args.output_dir,
            catalog_symbol_offset=args.research_symbol_offset,
            catalog_max_symbols=args.research_max_symbols,
        )
        print("strategy=regime-adaptive-lab")
        print(f"decision={report['decision']}")
        print(f"catalog_symbol_count={report['catalog_symbol_count']}")
        print(f"catalog_classified_symbol_count={report['catalog_classified_symbol_count']}")
        print(f"catalog_symbol_offset={report['catalog_symbol_offset']}")
        print(f"paper_candidate_count={report['paper_candidate_count']}")
        print(f"maintained_candidate_count={report['maintained_candidate_count']}")
        print(f"json={args.output_dir / 'regime-adaptive-report.json'}")
        return 0

    if args.strategy == "regime-adaptive-combine":
        import json
        from corini.regime_lab import combine_regime_adaptive_reports

        report_paths = [Path(path.strip()) for path in args.regime_report_paths.split(",") if path.strip()]
        if not report_paths:
            parser.error("--regime-report-paths is required when --strategy regime-adaptive-combine")
        report = combine_regime_adaptive_reports(
            [json.loads(path.read_text(encoding="utf-8")) for path in report_paths],
            args.output_dir,
        )
        print("strategy=regime-adaptive-combine")
        print(f"decision={report['decision']}")
        print(f"catalog_classified_symbol_count={report['catalog_classified_symbol_count']}")
        print(f"paper_candidate_count={report['paper_candidate_count']}")
        print(f"maintained_candidate_count={report['maintained_candidate_count']}")
        print(f"json={args.output_dir / 'regime-adaptive-report.json'}")
        return 0

    if args.strategy == "regime-adaptive-charts":
        from corini.regime_charts import generate_regime_adaptive_charts

        if args.catalog_path is None:
            parser.error("--catalog-path is required when --strategy regime-adaptive-charts")
        if args.candidate_report_path is None:
            parser.error("--candidate-report-path is required when --strategy regime-adaptive-charts")
        if args.regime_report_path is None:
            parser.error("--regime-report-path is required when --strategy regime-adaptive-charts")
        report = generate_regime_adaptive_charts(
            catalog_path=args.catalog_path,
            candidate_report_path=args.candidate_report_path,
            regime_report_path=args.regime_report_path,
            output_dir=args.output_dir,
            config=BacktestConfig(
                start_equity=args.start_equity,
                fee_bps=args.fee_bps,
                slippage_bps=args.slippage_bps,
            ),
        )
        print("strategy=regime-adaptive-charts")
        print(f"chart_count={report['chart_count']}")
        print(f"summary_csv={report['summary_csv']}")
        print(f"index_html={report['index_html']}")
        return 0

    if args.strategy == "strategy-lab-charts":
        from corini.strategy_lab_charts import generate_strategy_lab_charts

        if args.catalog_path is None:
            parser.error("--catalog-path is required when --strategy strategy-lab-charts")
        if args.strategy_lab_report_path is None:
            parser.error("--strategy-lab-report-path is required when --strategy strategy-lab-charts")
        report = generate_strategy_lab_charts(
            report_path=args.strategy_lab_report_path,
            catalog_path=args.catalog_path,
            output_dir=args.output_dir,
            config=BacktestConfig(
                start_equity=args.start_equity,
                fee_bps=args.fee_bps,
                slippage_bps=args.slippage_bps,
            ),
            max_universe_symbols=args.research_max_symbols,
        )
        print("strategy=strategy-lab-charts")
        print(f"chart_count={report['chart_count']}")
        print(f"summary_csv={report['summary_csv']}")
        print(f"index_html={report['index_html']}")
        return 0

    if args.strategy == "ralph-catalog":
        import json
        from corini.catalog import select_research_symbol_paths
        from corini.ralph import RalphRunConfig, run_ralph_until_prelive
        from corini.research import load_market_data_paths
        from corini.topn import TopNExperimentConfig

        if args.catalog_path is None:
            parser.error("--catalog-path is required when --strategy ralph-catalog")
        catalog = json.loads(args.catalog_path.read_text(encoding="utf-8"))
        paths = select_research_symbol_paths(
            catalog,
            max_symbols=args.research_max_symbols,
            include_history_limited=args.include_history_limited_research,
        )
        report = run_ralph_until_prelive(
            load_market_data_paths(paths, max_bars_per_symbol=args.research_max_bars_per_symbol),
            backtest_config=BacktestConfig(
                start_equity=args.start_equity,
                fee_bps=args.fee_bps,
                slippage_bps=args.slippage_bps,
            ),
            topn_config=TopNExperimentConfig(
                top_n=min(args.top_n, max(1, len(paths))),
                history_days=args.topn_history_days,
                lookback_days=args.topn_lookback_days,
                rebalance_days=args.topn_rebalance_days,
            ),
            run_config=RalphRunConfig(
                folds=args.walk_forward_folds,
                dry_run_bars=args.dry_run_bars,
                max_iterations=args.ralph_max_iterations,
            ),
        )
        report["catalog_path"] = str(args.catalog_path)
        report["research_symbol_count"] = len(paths)
        report["research_max_bars_per_symbol"] = args.research_max_bars_per_symbol
        paths_out = write_ralph_reports(report, args.output_dir)
        print("strategy=ralph-catalog")
        print(f"catalog_path={args.catalog_path}")
        print(f"research_symbol_count={len(paths)}")
        print(f"ready={report['ready']}")
        print(f"final_decision={report['final_decision']}")
        for kind, path in paths_out.items():
            print(f"{kind}={path}")
        return 0

    if args.strategy == "collection-catalog":
        from corini.catalog import build_collection_catalog, write_collection_catalog

        if args.collection_root is None:
            parser.error("--collection-root is required when --strategy collection-catalog")
        catalog = build_collection_catalog(
            collection_root=args.collection_root,
            topn_plan_path=args.topn_plan_path,
        )
        path = write_collection_catalog(catalog, args.output_dir)
        print("strategy=collection-catalog")
        print(f"collection_root={catalog['collection_root']}")
        print(f"expected_symbol_count={catalog['expected_symbol_count']}")
        print(f"collected_symbol_count={catalog['collected_symbol_count']}")
        print(f"missing_symbol_count={catalog['missing_symbol_count']}")
        print(f"history_limited_count={catalog['history_limited_count']}")
        print(f"full_history_count={catalog['full_history_count']}")
        print(f"json={path}")
        return 0

    if args.strategy == "run-topn-minute-batches":
        from corini.topn_minute_runner import MinuteBatchRunnerConfig, run_minute_collection_batches

        if args.topn_plan_path is None:
            parser.error("--topn-plan-path is required when --strategy run-topn-minute-batches")
        summary = run_minute_collection_batches(
            topn_plan_path=args.topn_plan_path,
            config=MinuteBatchRunnerConfig(
                output_root=args.minute_output_root,
                start_equity=args.start_equity,
                request_delay_seconds=args.request_delay_seconds,
                fill_missing_candles=args.fill_missing_candles,
                write_raw_payloads=args.write_raw_payloads,
                run_symbol_backtests=args.run_symbol_backtests,
                max_batches=args.max_minute_batches,
                lane_count=args.minute_lane_count,
                lane_index=args.minute_lane_index,
            ),
        )
        print("strategy=run-topn-minute-batches")
        print(f"source_topn_plan={summary['source_topn_plan']}")
        print(f"output_root={summary['output_root']}")
        print(f"requested_batch_count={summary['requested_batch_count']}")
        print(f"completed_batch_count={summary['completed_batch_count']}")
        print(f"failed_symbol_count={summary['failed_symbol_count']}")
        print(f"lane={summary['lane_index']}/{summary['lane_count']}")
        print(f"summary={args.minute_output_root / 'minute-batch-runner-summary.json'}")
        return 0

    if args.strategy == "upbit-topn-daily-plan":
        from corini.topn_daily import build_upbit_topn_daily_universe

        topn_config = TopNExperimentConfig(
            top_n=args.top_n,
            history_days=args.topn_history_days,
            lookback_days=args.topn_lookback_days,
            rebalance_days=args.topn_rebalance_days,
        )
        manifest = build_upbit_topn_daily_universe(
            adapter=UpbitPublicCandleAdapter(),
            config=topn_config,
            max_symbols=args.topn_max_symbols,
            minute_batch_size=args.topn_minute_batch_size,
            request_delay_seconds=args.request_delay_seconds,
        )
        path = write_json_document(manifest, args.output_dir, "upbit-topn-daily-plan.json")
        print("strategy=upbit-topn-daily-plan")
        print(f"top_n={manifest['top_n']}")
        print(f"history_days={manifest['history_days']}")
        print(f"market_symbol_count={manifest['market_symbol_count']}")
        print(f"tracking_symbol_count={manifest['tracking_symbol_count']}")
        print(f"minute_batch_count={len(manifest['minute_collection_batches'])}")
        print(f"failure_count={manifest['failure_count']}")
        print(f"storage_total_gib_estimate={manifest['storage_estimate']['total_gib_estimate']}")
        print(f"json={path}")
        return 0

    if args.strategy == "ralph":
        if args.research_data_dir is None:
            parser.error("--research-data-dir is required when --strategy ralph")
        topn_config = TopNExperimentConfig(
            top_n=args.top_n,
            history_days=args.topn_history_days,
            lookback_days=args.topn_lookback_days,
            rebalance_days=args.topn_rebalance_days,
        )
        bars_by_symbol = load_market_data_dir(args.research_data_dir)
        report = run_ralph_until_prelive(
            bars_by_symbol,
            backtest_config=BacktestConfig(
                start_equity=args.start_equity,
                fee_bps=args.fee_bps,
                slippage_bps=args.slippage_bps,
            ),
            topn_config=topn_config,
            run_config=RalphRunConfig(
                folds=args.walk_forward_folds,
                dry_run_bars=args.dry_run_bars,
                max_iterations=args.ralph_max_iterations,
            ),
        )
        storage_estimate = estimate_minute_storage(
            symbol_count=max(1, int(report["topn_manifest"]["tracking_symbol_count"])),
            history_days=args.topn_history_days,
        )
        report["storage_estimate"] = storage_estimate
        paths = write_ralph_reports(report, args.output_dir)
        print("strategy=ralph")
        print(f"research_data_dir={args.research_data_dir}")
        print(f"ready={report['ready']}")
        print(f"final_decision={report['final_decision']}")
        print(f"tracking_symbol_count={report['topn_manifest']['tracking_symbol_count']}")
        print(f"storage_total_gib_estimate={storage_estimate['total_gib_estimate']}")
        for kind, path in paths.items():
            print(f"{kind}={path}")
        return 0

    if args.strategy == "research-cycle":
        if args.research_data_dir is None:
            parser.error("--research-data-dir is required when --strategy research-cycle")
        report = run_research_cycle(
            load_market_data_dir(args.research_data_dir),
            config=BacktestConfig(
                start_equity=args.start_equity,
                fee_bps=args.fee_bps,
                slippage_bps=args.slippage_bps,
            ),
            folds=args.walk_forward_folds,
            dry_run_bars=args.dry_run_bars,
        )
        paths = write_research_cycle_reports(report, args.output_dir)
        print("strategy=research-cycle")
        print(f"research_data_dir={args.research_data_dir}")
        print(f"candidate_count={report['candidate_count']}")
        print(f"decision={report['decision']}")
        for kind, path in paths.items():
            print(f"{kind}={path}")
        return 0

    if args.symbols:
        symbols = [symbol.strip() for symbol in args.symbols.split(",") if symbol.strip()]
        manifest = collect_public_history_for_symbols(
            data_source=args.data_source,
            symbols=symbols,
            history_days=args.history_days,
            output_dir=args.output_dir,
            start_equity=args.start_equity,
            fee_bps=args.fee_bps,
            slippage_bps=args.slippage_bps,
            request_delay_seconds=args.request_delay_seconds,
            fill_missing_candles=args.fill_missing_candles,
            write_raw_payloads=True,
            run_symbol_backtests=True,
        )
        print(f"collection_manifest={manifest['manifest_path']}")
        print(f"data_source={manifest['data_source']}")
        print(f"symbols={','.join(manifest['symbols'])}")
        print(f"history_days={manifest['history_days']}")
        print(f"run_count={len(manifest['runs'])}")
        return 0

    gap_filled_count = 0
    raw_candle_path: Path | None = None
    market_metadata_path: Path | None = None
    if args.data_source == "adapter-dummy":
        request = MarketDataRequest(symbol=args.symbol, limit=args.periods)
        batch = DeterministicMarketDataAdapter(seed=args.seed).fetch_1m_bars(request)
        bars, _readiness = require_ready_market_data(
            batch,
            now=batch.fetched_at,
        )
    elif args.data_source == "csv":
        if args.csv_path is None:
            parser.error("--csv-path is required when --data-source csv")
        bars = load_csv_1m_bars(
            args.csv_path,
            symbol=args.symbol,
            source=f"csv-readonly:{args.csv_path.name}",
            naive_timezone=args.csv_timezone,
        )
    elif args.data_source in {"bithumb-public", "upbit-public"}:
        limit = int(args.history_days * 24 * 60) if args.history_days > 0 else args.periods
        request = MarketDataRequest(symbol=args.symbol, limit=limit)
        adapter = BithumbPublicCandleAdapter() if args.data_source == "bithumb-public" else UpbitPublicCandleAdapter()
        if args.history_days > 0:
            batch = adapter.fetch_recent_1m_bars(
                request,
                request_delay_seconds=args.request_delay_seconds,
                validate_continuity=not args.fill_missing_candles,
            )
        else:
            batch = adapter.fetch_1m_bars(request)
        if args.fill_missing_candles:
            bars = batch.bars
        else:
            bars, _readiness = require_ready_market_data(
                batch,
                now=batch.fetched_at,
            )
        if batch.raw_payloads is not None:
            raw_candle_path = write_jsonl(batch.raw_payloads, args.output_dir, f"raw-{args.data_source}-candles.jsonl")
        market_metadata_path = write_json_document(
            adapter.fetch_markets(details=False),
            args.output_dir,
            f"raw-{args.data_source}-markets.json",
        )
    else:
        bars = generate_dummy_1m_bars(seed=args.seed, symbol=args.symbol, periods=args.periods)
    if args.fill_missing_candles:
        fill_result = fill_missing_1m_bars_with_previous_close(bars)
        bars = fill_result.bars[-request.limit:] if args.data_source in {"bithumb-public", "upbit-public"} else fill_result.bars
        gap_filled_count = fill_result.filled_count
        if args.data_source in {"bithumb-public", "upbit-public"}:
            require_ready_market_data(replace(batch, bars=bars), now=batch.fetched_at)
    quality_report = build_data_quality_report(
        bars,
        source=args.data_source,
        gap_filled_count=gap_filled_count,
    ).as_dict()
    quality_paths = write_data_quality_report(quality_report, args.output_dir)
    bars_csv_path = write_market_data_csv(bars, args.output_dir)
    backtest_config = BacktestConfig(
        start_equity=args.start_equity,
        fee_bps=args.fee_bps,
        slippage_bps=args.slippage_bps,
    )
    dca_config = DcaConfig(
        interval_minutes=args.dca_interval_minutes,
        order_notional=args.dca_order_notional,
    )
    swing_config = SwingConfig(trend_window=args.swing_trend_window)
    risk_config = RiskConfig(
        risk_fraction_per_trade=args.risk_fraction_per_trade,
        max_position_notional=args.max_position_notional,
        stop_loss_pct=args.stop_loss_pct,
        take_profit_pct=args.take_profit_pct,
        max_hold_bars=args.max_hold_bars,
    )
    grid_config = GridConfig(
        lower_price=args.grid_lower_price,
        upper_price=args.grid_upper_price,
        grid_count=args.grid_count,
        order_notional=args.grid_order_notional,
        max_inventory_notional=args.grid_max_inventory_notional,
    )
    if args.strategy == "dca":
        report = run_dca_backtest(
            bars,
            config=backtest_config,
            dca_config=dca_config,
        )
    elif args.strategy == "swing":
        report = run_swing_backtest(
            bars,
            config=backtest_config,
            swing_config=swing_config,
            risk_config=risk_config,
        )
    elif args.strategy == "grid":
        report = run_grid_backtest(
            bars,
            config=backtest_config,
            grid_config=grid_config,
        )
    elif args.strategy == "all":
        report = compare_phase1_strategies(
            bars,
            config=backtest_config,
            dca_config=dca_config,
            swing_config=swing_config,
            risk_config=risk_config,
            grid_config=grid_config,
        )
        paths = write_comparison_reports(report, args.output_dir)
        print(f"seed={args.seed}")
        print("strategy=all")
        print(f"start_equity={args.start_equity}")
        print(f"market_data_csv={bars_csv_path}")
        if raw_candle_path is not None:
            print(f"raw_candles_jsonl={raw_candle_path}")
        if market_metadata_path is not None:
            print(f"raw_markets_json={market_metadata_path}")
        for kind, path in quality_paths.items():
            print(f"data_quality_{kind}={path}")
        for kind, path in paths.items():
            print(f"{kind}={path}")
        return 0
    elif args.strategy == "arbitrage-scan":
        report = scan_arbitrage_premium(
            generate_synthetic_cross_venue_bars(bars, fx_rate=args.synthetic_fx_rate),
            config=ArbitrageScanConfig(
                entry_threshold_pct=args.arb_entry_threshold_pct,
                exit_threshold_pct=args.arb_exit_threshold_pct,
            ),
        )
    else:
        report = run_backtest(
            bars,
            strategy=SmaCrossStrategy(),
            config=backtest_config,
        )
    paths = write_reports(report, args.output_dir)
    print(f"seed={args.seed}")
    print(f"strategy={args.strategy}")
    print(f"start_equity={args.start_equity}")
    print(f"market_data_csv={bars_csv_path}")
    if raw_candle_path is not None:
        print(f"raw_candles_jsonl={raw_candle_path}")
    if market_metadata_path is not None:
        print(f"raw_markets_json={market_metadata_path}")
    for kind, path in quality_paths.items():
        print(f"data_quality_{kind}={path}")
    for kind, path in paths.items():
        print(f"{kind}={path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
