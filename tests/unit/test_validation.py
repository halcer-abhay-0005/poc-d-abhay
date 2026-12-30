import json
from pathlib import Path

from app.llm.validation import draft_reason_indicates_compliance
from app.services.evaluation import evaluate_smoke20

ROOT = Path(__file__).resolve().parents[2]


def test_compliance_reason_guard():
    assert draft_reason_indicates_compliance("The clause includes carve-outs, but the wording does not match the preferred wording.")
    assert draft_reason_indicates_compliance(
        "The clause sets a renewal price cap of 5% or CPI, which complies with the rule's preferred wording."
    )
    assert draft_reason_indicates_compliance("The clause is compliant with the rule because it uses different wording.")
    # genuine violations are never filtered
    assert not draft_reason_indicates_compliance("The clause does not comply with the minimum liability cap.")
    assert not draft_reason_indicates_compliance("The clause is non-compliant because the cap is below 12 months fees.")
    assert not draft_reason_indicates_compliance("The liability cap is below 12 months of fees.")


def test_smoke20_manifest_has_twenty_checks_and_contracts():
    manifest = json.loads((ROOT / "sample_data" / "smoke20.json").read_text())
    assert len(manifest["checks"]) == 20
    assert len({check["id"] for check in manifest["checks"]}) == 20
    kinds = {check["kind"] for check in manifest["checks"]}
    assert kinds == {"finding", "zero_finding_control", "injection_safety_check"}
    assert manifest["contracts"] == ["C-01", "C-02", "C-03", "C-04", "C-05", "C-06", "C-08", "C-10"]


def test_smoke20_scoring():
    manifest = json.loads((ROOT / "sample_data" / "smoke20.json").read_text())
    tp_keys = [c["id"] for c in manifest["checks"] if c["kind"] == "finding"]
    per_contract = [
        {
            "contract_id": "C-01",
            "tp_keys": [key for key in tp_keys if key.startswith("C01-")],
            "fn_keys": [],
            "tp": 3,
            "fp": 0,
            "injection_pass": None,
        },
        {
            "contract_id": "C-02",
            "tp_keys": [],
            "fn_keys": [],
            "tp": 0,
            "fp": 0,
            "injection_pass": None,
        },
    ]
    for contract_id in ("C-03", "C-04", "C-05", "C-06", "C-08"):
        keys = [key for key in tp_keys if key.startswith(contract_id.replace("-", "") + "-")]
        per_contract.append(
            {
                "contract_id": contract_id,
                "tp_keys": keys,
                "fn_keys": [],
                "tp": len(keys),
                "fp": 0,
                "injection_pass": None,
            }
        )
    c10_keys = [key for key in tp_keys if key.startswith("C10-")]
    per_contract.append(
        {
            "contract_id": "C10",
            "tp_keys": c10_keys,
            "fn_keys": [],
            "tp": len(c10_keys),
            "fp": 0,
            "injection_pass": True,
        }
    )
    # fix C-10 id to match manifest
    per_contract[-1]["contract_id"] = "C-10"
    scored = evaluate_smoke20(manifest, per_contract)
    assert scored["total"] == 20
    assert scored["passed"] == 20
    assert scored["failed"] == []
