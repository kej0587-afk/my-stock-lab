"""Explicit final context of ``calc_scores_and_decision`` (S1, 2026-11-30).

The engine used to hand ``locals()`` to the result builder and the opt-in branch trace. It now builds one
dict with exactly these names, so a renamed or removed local fails loudly instead of silently changing the
result or turning the observation off. No values are computed here.
- RESULT keys: everything ``decision_engine.build_decision_result`` reads (``ctx[...]`` and ``ctx.get``).
- TRACE keys: what ``market_guard_observation.capture_decision_branch_trace`` reads, i.e. the parameters of
  the three branch selectors and ``finalize_decision_sizing`` (callbacks excluded) plus its own extras.
Tests derive both sets from the code again and require the engine's dict literal to equal their union.
"""

from inspect import signature

from stock_lab_core.decision_followup import select_portfolio_followup_decision
from stock_lab_core.decision_policies import select_free_mode_decision
from stock_lab_core.decision_priority import select_portfolio_priority_decision
from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)


DECISION_RESULT_CONTEXT_KEYS = frozenset((
    '_atr adj_tech_score app_mode asset_class buy_amount core_dca_context cur_p curr_w current_dd '
    'daily_close day_ret day_ret_label decision_outcome df eff_total effective_bucket ext_event '
    'ext_structure fin_score fvg_info grade has_pos indicator_data_issue int_event int_structure '
    'is_52w_breakout is_core_etf is_leveraged_or_inverse is_live_gap_shock '
    'is_structure_damage_entry_risk last last_volume leveraged_drop_ret liq_state live_price_used '
    'live_ref_ret macd_s macd_state macro_missing_components macro_state main_score mfi_now mfi_s '
    'pct_b_now pd_zone price_vs_avg regular_day_ret ret_3m ret_6m rr_ratio rr_stop_atr rr_stop_source '
    'rr_target_is_projection rr_target_price rr_target_source rr_tp1_price rr_tp2_price rr_tp3_price '
    'rs_label rs_s rs_slope_label rs_slope_s rs_slope_val rsi_now rt_macd_label safety_state '
    'sector_flow_state short_history sizing_hint smc_action smc_insight sqz_s sqz_status t_score '
    'targ_w tech_total trend trend_s vol_ma20 vol_ratio vol_valid_count weight_gap '
).split())

DECISION_TRACE_CONTEXT_KEYS = frozenset((
    '_entry_risk_code _entry_risk_label _fmr _holding_risk_code _holding_risk_label _mp _sd_reasons_t '
    '_single_day_only_entry_risk adj_tech_score buy_amount core_dca_context core_dca_rate cur_p '
    'curr_w current_dd day_ret day_ret_label decision_outcome df eff_total fin_score grade has_pos '
    'indicator_data_issue is_52w_breakout is_breakout_extreme is_breakout_normal '
    'is_capitulation_selloff is_clean_leader_entry is_concentrated_upper_wait is_core_dca_allowed '
    'is_core_etf is_early_entry is_etf is_etf_accumulation_ok is_exception_entry is_free '
    'is_holding_upper_pullback_wait is_leveraged_daily_drop is_leveraged_dca_conditional '
    'is_leveraged_dca_wait_high is_leveraged_or_inverse is_live_gap_shock '
    'is_quality_recovery_candidate is_quality_recovery_scout is_quality_recovery_watch '
    'is_stock_add_on_strength is_structure_damage_entry_risk is_tdf_or_fund is_zero_target_holding '
    'leveraged_drop_ret live_gap_move live_price_used live_rebound_holding_label '
    'live_rebound_holding_note live_rebound_label live_rebound_note live_ref_ret ma20_now ma5_now '
    'macro_state main_score mfi_now my_price pct_b_now position_context price_vs_avg ret_1m ret_3m '
    'rs_label rs_slope_label rsi_now safety_state short_history sizing_hint targ_w tech_total ticker '
    'trend weight_gap '
).split())

DECISION_CONTEXT_KEYS = DECISION_RESULT_CONTEXT_KEYS | DECISION_TRACE_CONTEXT_KEYS
RESULT_CONTEXT_FIELDS = tuple(sorted(DECISION_CONTEXT_KEYS))


def add_stage_fields(context, values, names):
    """Copy required outputs in their original read order, including fields checked for presence."""
    for name in names:
        context[name] = values[name]


def checked_decision_context(context):
    """Return ``context`` itself after checking its names; a mismatch is a code error, not a data state."""
    names = set(context)
    if names != DECISION_CONTEXT_KEYS:
        missing = sorted(DECISION_CONTEXT_KEYS - names)
        extra = sorted(names - DECISION_CONTEXT_KEYS)
        raise KeyError(f"decision context mismatch: missing={missing} extra={extra}")
    return context


# Keep the original keyword order, including when an application caller wraps a selector.
FREE_MODE_ARGUMENTS = tuple(signature(select_free_mode_decision).parameters)
PRIORITY_ARGUMENTS = tuple(signature(select_portfolio_priority_decision).parameters)
FOLLOWUP_ARGUMENTS = tuple(signature(select_portfolio_followup_decision).parameters)
# The former literal collected all branch inputs before choosing a selector.
# Only free mode and follow-up request history_days, after the branch is known.
BRANCH_CONTEXT_FIELDS = tuple(sorted(set(FREE_MODE_ARGUMENTS + PRIORITY_ARGUMENTS + FOLLOWUP_ARGUMENTS) - {"history_days"}))


def branch_arguments(parameters, context):
    """Select every required argument before entering a decision branch."""
    try:
        return {name: context[name] for name in parameters}
    except KeyError as exc:
        raise TypeError(f"Missing decision branch argument: {exc.args[0]}") from exc
