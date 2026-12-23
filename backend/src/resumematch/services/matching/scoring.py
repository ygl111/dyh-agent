from collections import defaultdict
from collections.abc import Iterable
from typing import TypedDict


SUPPORTED_STATUSES = {"MATCHED", "PARTIAL"}
LOW_EVIDENCE_COVERAGE_THRESHOLD = 60.0


class RequirementScore(TypedDict):
    dimension: str
    status: str
    score: float | None
    weight: float
    has_valid_evidence: bool


def calculate_match_metrics(
    items: Iterable[RequirementScore],
    dimension_weights: dict[str, float],
) -> tuple[dict[str, float | None], float | None, float, dict[str, int | float | bool | str]]:
    """Score only evidence-backed MATCHED/PARTIAL requirements.

    The displayed evidence coverage is a requirement-count ratio. Match score
    keeps the existing per-dimension mean and configured dimension weights.
    """
    rows = list(items)
    supported = [
        row for row in rows
        if row["status"] in SUPPORTED_STATUSES
        and row["has_valid_evidence"]
        and row["score"] is not None
    ]
    dimensions: dict[str, list[float]] = defaultdict(list)
    for row in supported:
        dimensions[row["dimension"]].append(float(row["score"]))

    dimension_scores: dict[str, float | None] = {
        key: round(sum(values) / len(values) * 100, 2) if values else None
        for key, values in dimensions.items()
    }
    for key in dimension_weights:
        dimension_scores.setdefault(key, None)

    effective_weights = {
        key: weight for key, weight in dimension_weights.items()
        if dimension_scores.get(key) is not None
    }
    denominator = sum(effective_weights.values())
    total = (
        sum(float(dimension_scores[key]) * weight for key, weight in effective_weights.items())
        / denominator
        if denominator
        else None
    )
    total_count = len(rows)
    supported_count = len(supported)
    not_found_count = sum(row["status"] == "NOT_FOUND" for row in rows)
    evaluated_count = supported_count + not_found_count
    coverage = supported_count / total_count * 100 if total_count else 0.0
    summary: dict[str, int | float | bool | str] = {
        "total_requirement_count": total_count,
        "evaluated_requirement_count": evaluated_count,
        "supported_requirement_count": supported_count,
        "not_found_count": not_found_count,
        "unknown_count": sum(row["status"] == "UNKNOWN" for row in rows),
        "evidence_coverage_percent": round(coverage, 2),
        "coverage_basis": "supported MATCHED/PARTIAL requirements / all job requirements",
        "low_confidence": coverage < LOW_EVIDENCE_COVERAGE_THRESHOLD,
        "low_confidence_threshold_percent": LOW_EVIDENCE_COVERAGE_THRESHOLD,
    }
    return dimension_scores, round(total, 2) if total is not None else None, round(coverage, 2), summary
