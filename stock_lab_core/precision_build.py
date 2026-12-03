"""Include loaded observatory helpers in the existing source provenance."""

from copy import deepcopy
import hashlib
from pathlib import Path
import sys

from stock_lab_core import report_build


MODULES = ("market_regime", "today_queue", "chart_scorecard", "scorecard_review", "etf_holdings", "precision_review_export",
           "intraday_chart", "intraday_chart_view", "kis_display_chart", "kis_chart_probe",
           "monthly_fill_view", "monthly_fills", "monthly_review_summary", "monthly_store", "monthly_execution",
           "monthly_execution_view", "monthly_rebalance_view", "precision_check_evidence", "precision_overview", "extended_check_review",
           "chart_patterns", "chart_execution", "precision_chart_view", "chart_structure", "execution_readiness",
           "data_freshness", "money_flow", "execution_gate", "decision_workflow", "flow_connection", "prices",
           "valuation_inputs", "today_enrichment", "earnings_comparison", "flow_ability_evidence", "flow_snapshot", "flow_symbols", "today_snapshot",
           "account_performance", "account_performance_io", "account_performance_view", "account_performance_store",
           "decision_priority", "decision_followup", "decision_inputs", "decision_signals", "leveraged_watch", "quote_html", "ta_engine",
           "leveraged_product_view", "overnight_quote", "leveraged_comparison", "leveraged_quote_view",
           "decision_brief", "decision_workspace", "precision_scenarios", "entry_prices",
           "decision_engine", "signal_basis", "precision_plan_panel", "precision_plan_text", "precision_plan_rows", "precision_market_context", "scenario_evidence", "signal_input_contract", "quote_observation", "quote_prefetch", "yahoo_daily_close")


def precision_build_info(entrypoint=None):
    info = deepcopy(report_build.get_report_build_info(entrypoint))
    from streamlit import config
    # Runtime evidence: Cloud environment/CLI settings may override config.toml.
    info["source_watcher_type"] = config.get_option("server.fileWatcherType")
    sources = info.setdefault("sources", {})
    stale = set(info.get("stale_modules", []))
    for short_name in MODULES:
        name = "stock_lab_core." + short_name
        module = sys.modules.get(name)
        if module is None:
            continue
        loaded = dict(report_build._LOADED.get(name) or getattr(module, "IMPORTED_SOURCE", {}))
        path = loaded.get("path") or getattr(module, "__file__", "")
        try:
            disk = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        except (OSError, TypeError, ValueError):
            disk = "unavailable"
        loaded.update(path=path, sha256=loaded.get("sha256", "unrecorded"), disk_sha256=disk)
        sources[name] = loaded
        if loaded["sha256"] in {"unrecorded", "unavailable"} or loaded["sha256"] != disk:
            stale.add(name)
    info["stale_modules"] = sorted(stale)
    info["restart_required"] = bool(stale)
    info["loaded_source_sha256"] = hashlib.sha256(
        repr(sorted((name, row["sha256"]) for name, row in sources.items())).encode()
    ).hexdigest()
    return info
