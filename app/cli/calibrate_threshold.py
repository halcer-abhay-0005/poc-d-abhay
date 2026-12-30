import argparse
import asyncio
import json
import math
from pathlib import Path

from app.config import get_settings
from app.providers import build_embedding_provider, rule_embedding_text
from app.services.ingestion import (
    chunk_clauses,
    extract_canonical_document,
    split_clauses,
)

ROOT = Path(__file__).resolve().parents[2]
HEADING_KEYWORDS = [
    ("liability", "liability_cap"),
    ("payment", "payment_terms"),
    ("termination", "termination"),
    ("confidential", "confidentiality"),
    ("data protection", "data_protection"),
    ("renewal", "renewal"),
]


def classify_heading(clause_text: str) -> str:
    first_line = clause_text.split("\n", 1)[0].lower()
    if "other" in first_line:
        return "other"
    for keyword, clause_type in HEADING_KEYWORDS:
        if keyword in first_line:
            return clause_type
    return "other"


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def percentile(values: list[float], quantile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(quantile * (len(ordered) - 1))))
    return round(ordered[index], 4)


def distribution(values: list[float]) -> dict[str, float]:
    return {
        "min": round(min(values), 4) if values else 0.0,
        "p50": percentile(values, 0.50),
        "p75": percentile(values, 0.75),
        "p90": percentile(values, 0.90),
        "p95": percentile(values, 0.95),
        "p99": percentile(values, 0.99),
        "max": round(max(values), 4) if values else 0.0,
    }


async def calibrate(sample_path: Path, percentile_value: float, margin: float) -> dict:
    settings = get_settings()
    rules_data = json.loads((sample_path / "rules_seed.json").read_text())["rules"]
    answer_key = json.loads((sample_path / "answer_key.json").read_text())
    dev_entries = [c for c in answer_key["contracts"] if c["split"] == "dev"]

    provider = build_embedding_provider(settings)
    rule_vectors = await provider.embed(
        [
            rule_embedding_text(
                title=rule["title"],
                clause_type=rule["clause_type"],
                preferred_wording=rule["preferred_wording"],
                unacceptable_wording=rule["unacceptable_wording"],
                guidance=rule.get("guidance"),
            )
            for rule in rules_data
        ]
    )
    rule_types = [rule["clause_type"] for rule in rules_data]

    same_type: list[float] = []
    cross_type: list[float] = []
    other_max: list[float] = []
    clause_count = 0
    for entry in dev_entries:
        relative_path = entry.get("canonical_path") or entry["path"]
        document_path = ROOT / relative_path
        canonical_text, ranges = extract_canonical_document(document_path)
        drafts = split_clauses(
            canonical_text,
            ranges,
            chunk_size=settings.chunk_size_tokens,
            chunk_overlap=settings.chunk_overlap_tokens,
        )
        chunks = chunk_clauses(
            drafts,
            ranges,
            chunk_size=settings.chunk_size_tokens,
            chunk_overlap=settings.chunk_overlap_tokens,
        )
        texts = [chunk.embed_text for chunk in chunks]
        vectors = await provider.embed(texts)
        clause_type_by_index = {draft.clause_index: classify_heading(draft.text) for draft in drafts}
        for chunk, vector in zip(chunks, vectors):
            clause_type = clause_type_by_index[chunk.clause_index]
            clause_count += 1
            similarities = [cosine(vector, rule_vector) for rule_vector in rule_vectors]
            if clause_type == "other":
                other_max.append(max(similarities))
                continue
            for similarity, rule_type in zip(similarities, rule_types):
                if rule_type == clause_type:
                    same_type.append(similarity)
                else:
                    cross_type.append(similarity)

    cross_p = percentile(cross_type, percentile_value)
    recommended = round(max(cross_p, percentile(other_max, 1.0)) + margin, 3)
    return {
        "schema_version": "1.0",
        "embedding_model": provider.model_name,
        "split": "dev",
        "contracts": [entry["contract_id"] for entry in dev_entries],
        "clauses": clause_count,
        "same_type": distribution(same_type),
        "cross_type": distribution(cross_type),
        "other_clause_max": distribution(other_max),
        "percentile_used": percentile_value,
        "margin": margin,
        "recommended_threshold": recommended,
        "note": (
            "Exact clause-type matches are always included by hybrid retrieval; the threshold "
            "only gates extra cross-type vector candidates, so it is chosen above the dev "
            "cross-type and other-clause similarity ceiling."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Calibrate the hybrid retrieval similarity threshold on the dev split.")
    parser.add_argument("--sample-path", default=str(ROOT / "sample_data"))
    parser.add_argument("--percentile", type=float, default=0.99)
    parser.add_argument("--margin", type=float, default=0.006)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    sample_path = Path(args.sample_path)
    result = asyncio.run(calibrate(sample_path, args.percentile, args.margin))
    output = Path(args.output) if args.output else sample_path / "threshold_calibration.json"
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
