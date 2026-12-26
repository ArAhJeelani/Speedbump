"""Run every configured strategy on every configured dataset under identical conditions.

An experiment is defined by a JSON config committed to the repository *before* it is
run: datasets, partition, capital, costs, and the exact strategy configurations. The
output records how many configurations were evaluated, so a reader can judge how much
searching produced any good-looking number (testing 100 variants and reporting the best
one is a classic way to fool yourself).
"""

import csv
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from speedbump.backtest.costs import CostModel
from speedbump.backtest.registry import make_strategy
from speedbump.backtest.results import BacktestResult, money, write_results
from speedbump.backtest.runner import run_backtest
from speedbump.backtest.svg import write_line_chart
from speedbump.data.storage import load_dataset
from speedbump.session import parse_dollars

BENCHMARK = "buy-and-hold"


@dataclass(frozen=True, slots=True)
class StrategyConfig:
    label: str
    name: str
    params: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ExperimentConfig:
    name: str
    description: str
    datasets: tuple[Path, ...]
    partition: str
    capital_cents: int
    costs: CostModel
    strategies: tuple[StrategyConfig, ...]


def load_config(path: Path) -> ExperimentConfig:
    raw = json.loads(path.read_text(encoding="utf-8"))
    costs = raw.get("costs", {})
    strategies = tuple(
        StrategyConfig(s.get("label", s["name"]), s["name"], dict(s.get("params", {})))
        for s in raw["strategies"]
    )
    labels = [s.label for s in strategies]
    if len(set(labels)) != len(labels):
        raise ValueError("strategy labels must be unique (add a 'label' to repeats)")
    if raw.get("partition", "validation") in ("test", "all"):
        raise ValueError("experiments may not use the held-out test set in this phase")
    return ExperimentConfig(
        name=raw["name"],
        description=raw.get("description", ""),
        datasets=tuple(Path(p) for p in raw["datasets"]),
        partition=raw.get("partition", "validation"),
        capital_cents=parse_dollars(str(raw.get("capital", "10000"))),
        costs=CostModel(parse_dollars(str(costs.get("fee_fixed", "0"))),
                        Decimal(str(costs.get("fee_bps", "0"))),
                        Decimal(str(costs.get("slippage_bps", "0")))),
        strategies=strategies,
    )


@dataclass(frozen=True, slots=True)
class Row:
    label: str
    result: BacktestResult
    excess_vs_benchmark: Decimal | None  # net return minus buy-and-hold's, same data


def run_experiment(config: ExperimentConfig) -> list[Row]:
    rows: list[Row] = []
    for path in config.datasets:
        dataset = load_dataset(path)  # verifies the checksum; missing data is an error
        results = {
            s.label: run_backtest(dataset, make_strategy(s.name, **s.params),
                                  config.capital_cents, config.costs, config.partition)
            for s in config.strategies
        }
        benchmark = next((results[s.label] for s in config.strategies
                          if s.name == BENCHMARK), None)
        for label, result in results.items():
            excess = None if benchmark is None else result.net_return - benchmark.net_return
            rows.append(Row(label, result, excess))
    return rows


SUMMARY_HEADER = [
    "symbol", "synthetic", "strategy", "parameters", "start", "end", "bars", "warmup_used",
    "warmup_needed", "net_return", "gross_return", "excess_vs_buy_and_hold", "max_drawdown",
    "sharpe_ratio", "trades", "closed_trades", "win_rate", "exposure", "fees", "slippage",
    "total_costs", "ending_value",
]


def _text(value: Decimal | None) -> str:
    return "undefined" if value is None else str(value)


def write_experiment(config: ExperimentConfig, rows: list[Row], out_dir: Path) -> list[Path]:
    """Write summary.csv, summary.json, per-symbol equity CSV + SVG, and per-run files."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    summary_csv = out_dir / "summary.csv"
    with summary_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(SUMMARY_HEADER)
        for row in rows:
            r = row.result
            writer.writerow([
                r.symbol, r.is_synthetic, row.label, json.dumps(r.parameters, sort_keys=True),
                r.equity_curve[0].date, r.equity_curve[-1].date, r.observations,
                r.warmup_used, r.warmup_needed, r.net_return, r.gross_return,
                _text(row.excess_vs_benchmark), r.max_drawdown, _text(r.sharpe_ratio),
                len(r.fills), r.closed_trades, _text(r.win_rate), r.exposure,
                money(r.total_fees_cents), f"{r.total_slippage_cents / 100:.4f}",
                f"{r.total_costs_cents / 100:.4f}", money(r.final_equity_cents),
            ])
    written.append(summary_csv)

    symbols = list(dict.fromkeys(row.result.symbol for row in rows))
    for symbol in symbols:
        group = [row for row in rows if row.result.symbol == symbol]
        dates = [e.date.isoformat() for e in group[0].result.equity_curve]
        equity_csv = out_dir / f"equity_{symbol}.csv"
        with equity_csv.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(["date", *(row.label for row in group)])
            for i, date in enumerate(dates):
                writer.writerow([date, *(money(row.result.equity_curve[i].equity_cents)
                                         for row in group)])
        chart = out_dir / f"equity_{symbol}.svg"
        tag = " [SYNTHETIC]" if group[0].result.is_synthetic else ""
        write_line_chart(chart, f"{symbol}{tag}: equity, {config.partition} partition", dates,
                         {row.label: [e.equity_cents / 100 for e in row.result.equity_curve]
                          for row in group})
        written += [equity_csv, chart]
        for row in group:
            written += write_results(row.result, out_dir / "runs", f"{symbol}_{row.label}")

    summary_json = out_dir / "summary.json"
    payload = {
        "experiment": config.name,
        "description": config.description,
        "partition": config.partition,
        "capital": money(config.capital_cents),
        "costs": {"fee_fixed": money(config.costs.fee_fixed_cents),
                  "fee_bps": str(config.costs.fee_bps),
                  "slippage_bps": str(config.costs.slippage_bps)},
        "strategy_configurations_evaluated": len(config.strategies),
        "runs": len(rows),
        "contains_synthetic_data": any(row.result.is_synthetic for row in rows),
        "datasets": {row.result.symbol: row.result.dataset_checksum for row in rows},
        "results": [dict(zip(SUMMARY_HEADER, _row_values(row), strict=True)) for row in rows],
    }
    summary_json.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n",
                            encoding="utf-8", newline="\n")
    written.append(summary_json)
    return written


def _row_values(row: Row) -> list[Any]:
    r = row.result
    return [r.symbol, r.is_synthetic, row.label, r.parameters, r.equity_curve[0].date.isoformat(),
            r.equity_curve[-1].date.isoformat(), r.observations, r.warmup_used,
            r.warmup_needed, str(r.net_return), str(r.gross_return),
            None if row.excess_vs_benchmark is None else str(row.excess_vs_benchmark),
            str(r.max_drawdown), None if r.sharpe_ratio is None else str(r.sharpe_ratio),
            len(r.fills), r.closed_trades, None if r.win_rate is None else str(r.win_rate),
            str(r.exposure), money(r.total_fees_cents), f"{r.total_slippage_cents / 100:.4f}",
            f"{r.total_costs_cents / 100:.4f}", money(r.final_equity_cents)]
