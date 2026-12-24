"""Pytest regression & mechanism verification suite for ResumeMatch.

Verifies both baseline-vs-mechanism deltas and post-optimization invariants:
1. LLM Retry + Primary/Fallback Failover + Circuit Breaker (OPEN fast-fail & HALF_OPEN recovery)
2. Anti-Hallucination Evidence Grounding + Targeted `validation_issues` JSON Self-Healing
3. Golden Dataset Human-Job Matching (Precision, Recall, F1, False-Positive Rate = 0%)
4. DeepSeek V4.1 Prefix Caching Layout (Common Token Prefix Ratio >= 65%)
5. High-Concurrency Backend Invariants:
   - Zero DB connections held open while awaiting external LLM explanation HTTP calls
   - Outbox `FOR UPDATE SKIP LOCKED` zero duplicate dispatches & poison-message dead-lettering
   - SQL `COUNT(*) FILTER` pushdown without full-table ORM memory scan
   - Redis ProviderLease Watchdog survival across transient network blips within remaining TTL
"""
from __future__ import annotations

import asyncio

import pytest

from tests.ablation_benchmark import (
    bootstrap_test_env,
    ensure_test_postgres,
    _run_llm_resilience_mode,
    run_experiment_2_repair_and_hallucination,
    run_experiment_3_golden_matching,
    run_experiment_4_prefix_caching,
    run_experiment_5_backend_concurrency,
)


@pytest.fixture(scope="session", autouse=True)
def _setup_isolated_postgres():
    pg, db_url = ensure_test_postgres()
    bootstrap_test_env(db_url)
    yield pg


def test_llm_retry_failover_and_circuit_breaker_improvement() -> None:
    bare = asyncio.run(_run_llm_resilience_mode("bare"))
    retry_only = asyncio.run(_run_llm_resilience_mode("retry_only"))
    no_cb = asyncio.run(_run_llm_resilience_mode("retry_failover_no_cb"))
    full = asyncio.run(_run_llm_resilience_mode("live_full"))

    # 1. Progressive success-rate gains: Bare (41.67%) -> Retry (66.67%) -> Failover+CB (100%)
    assert bare["success_rate_percent"] < 50.0
    assert retry_only["success_rate_percent"] > bare["success_rate_percent"] + 20.0
    assert no_cb["success_rate_percent"] == 100.0
    assert full["success_rate_percent"] == 100.0

    # 2. Circuit breaker drastically cuts wasted HTTP calls & outage latency
    assert no_cb["outage_wasted_primary_calls"] == 60
    assert full["outage_wasted_primary_calls"] == 3
    assert full["total_http_calls"] < no_cb["total_http_calls"] - 50
    assert full["outage_p90_latency_ms"] < no_cb["outage_p90_latency_ms"] * 0.20
    assert full["outage_avg_latency_ms"] < no_cb["outage_avg_latency_ms"] * 0.25


def test_evidence_grounding_and_targeted_json_repair() -> None:
    res = asyncio.run(run_experiment_2_repair_and_hallucination())
    bare = res["bare_no_mechanism"]
    live = res["live_system"]

    # Bare JSON validation leaks 100% of fabricated quotes that have valid JSON syntax
    assert bare["hallucinations_leaked"] == 6
    # Live system intercepts 100% of fabricated quotes (zero hallucination leak)
    assert live["hallucinations_leaked"] == 0
    assert live["hallucination_interception_percent"] == 100.0
    # Targeted repair with field-level `validation_issues` recovers >95% of malformed outputs
    assert live["valid_rate_percent"] >= 95.0
    assert live["repaired_cases"] >= 12


def test_golden_matching_accuracy_and_zero_false_positives() -> None:
    res = run_experiment_3_golden_matching()
    naive = res["naive_no_mechanism"]
    rule_only = res["live_rule_only_no_bge"]
    hybrid = res["live_hybrid_with_bge"]

    # Naive substring/sum baseline suffers high false-positive rate (>30%)
    assert naive["false_positive_rate_percent"] >= 30.0

    # Optimized live engine achieves 0% false positives and >95% F1
    assert rule_only["false_positive_rate_percent"] == 0.0
    assert hybrid["false_positive_rate_percent"] == 0.0
    assert hybrid["f1_percent"] >= 95.0
    assert hybrid["f1_percent"] > naive["f1_percent"] + 20.0


def test_deepseek_prefix_caching_token_alignment() -> None:
    res = run_experiment_4_prefix_caching()
    assert res["resume_extraction"]["prefix_hit_percent"] >= 65.0
    assert res["match_explanation"]["prefix_hit_percent"] >= 65.0
    assert res["match_explanation"]["estimated_input_cost_saving_percent"] >= 50.0


def test_high_concurrency_short_session_outbox_sql_and_watchdog() -> None:
    res = run_experiment_5_backend_concurrency()

    # 1. Zero DB connections held open while awaiting slow external LLM explanation
    db_metrics = res["db_session_during_250ms_llm"]
    assert db_metrics["connections_held_while_waiting_on_llm"] == 0
    assert db_metrics["max_single_connection_hold_ms"] < 120.0

    # 2. Outbox publishes 100% of valid events behind 5 poison events with 0 duplicates
    outbox_metrics = res["outbox_concurrency_and_hol"]
    assert outbox_metrics["duplicate_broker_dispatches"] == 0
    assert outbox_metrics["valid_throughput_percent"] == 100.0

    # 3. Reliability report uses SQL aggregation instead of full-table ORM load
    rep_metrics = res["reliability_report_query"]
    assert rep_metrics["uses_full_table_orm_load"] is False

    # 4. Watchdog survives transient single-tick renewal blips within remaining lease TTL
    wd_metrics = res["watchdog_transient_blip"]
    assert wd_metrics["survival_rate_percent"] == 100.0
