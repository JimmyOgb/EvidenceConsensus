import json
import re
from pathlib import Path

import pytest

from conftest import mock_evaluation, mock_sources


URLS = ["https://example.com/a", "https://example.com/b"]
MAX_CLAIM_LENGTH = 1_000
MAX_URLS = 8
MAX_URL_LENGTH = 2_048
MAX_PROMPT_SIZE = 40_000
MAX_AGGREGATE_EVIDENCE_SIZE = 21_937
PROMPT_PREFIX = (
    "Evaluate the claim against every supplied source. Return JSON only. "
    "Each source must contain classification using "
    "SUPPORTS, REFUTES, or INCONCLUSIVE. Return status using VERIFIED, "
    "REJECTED, or INCONCLUSIVE. VERIFIED requires all sources available, "
    "at least one SUPPORTS, and zero REFUTES. REJECTED requires all sources "
    "available, at least one REFUTES, and zero SUPPORTS. Otherwise status is "
    "INCONCLUSIVE. Include confidence_bucket as NONE, LOW, MEDIUM, or HIGH. "
)


def evaluation(status, classifications, available=None, confidence="HIGH"):
    available = available or [True] * len(classifications)
    return {
        "status": status,
        "sources": [{"available": available[i], "classification": classifications[i]} for i in range(len(classifications))],
        "confidence_bucket": confidence,
    }


def deploy(direct_deploy, direct_vm, direct_alice):
    contract = direct_deploy("contracts/evidence_consensus.py")
    direct_vm.sender = direct_alice
    return contract


def test_initial_state_and_submission(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    claim_id = contract.submit_claim("The claim is true", URLS)
    assert claim_id == "0"
    assert contract.get_status(claim_id) == "SUBMITTED"


@pytest.mark.parametrize("claim,urls", [("", URLS), ("x", []), ("x", ["ftp://example.com/a"])])
def test_invalid_inputs_revert(direct_vm, direct_deploy, direct_alice, claim, urls):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    with direct_vm.expect_revert():
        contract.submit_claim(claim, urls)


def test_url_normalization_and_duplicate_removal(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    claim_id = contract.submit_claim("A claim", ["HTTPS://EXAMPLE.COM/a", "https://example.com/a"])
    assert contract.get_claim(claim_id)["evidence_urls"] == ["https://example.com/a"]


def test_limits(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    with direct_vm.expect_revert():
        contract.submit_claim("x" * 1001, URLS)
    with direct_vm.expect_revert():
        contract.submit_claim("x", ["https://example.com/" + ("a" * 2_040)])
    with direct_vm.expect_revert():
        contract.submit_claim("x", ["https://example.com/a"] * 9)


@pytest.mark.parametrize("status,classifications", [("VERIFIED", ["supports", "SUPPORT"]), ("REJECTED", ["refutes", "REFUTED"]), ("INCONCLUSIVE", ["supports", "refutes"])])
def test_resolution_statuses(direct_vm, direct_deploy, direct_alice, status, classifications):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    claim_id = contract.submit_claim("A claim", URLS)
    mock_sources(direct_vm, {"https://example.com/a": "evidence a", "https://example.com/b": "evidence b"})
    mock_evaluation(direct_vm, evaluation(status, classifications))
    assert contract.resolve_claim(claim_id) == status
    assert contract.get_status(claim_id) == status


def test_unavailable_evidence_is_inconclusive(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    claim_id = contract.submit_claim("A claim", URLS)
    direct_vm.mock_web(r"example\.com/a", {"status": 500, "body": "server error"})
    direct_vm.mock_web(r"example\.com/b", {"status": 200, "body": "available evidence"})
    mock_evaluation(direct_vm, evaluation("INCONCLUSIVE", ["inconclusive", "supports"], [False, True], "LOW"))
    assert contract.resolve_claim(claim_id) == "INCONCLUSIVE"


def test_empty_page_cannot_become_available_or_supporting(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    claim_id = contract.submit_claim("A claim", ["https://example.com/empty"])
    direct_vm.mock_web(r"example\.com/empty", {"status": 200, "body": "   "})
    mock_evaluation(direct_vm, evaluation("VERIFIED", ["supports"]))
    assert contract.resolve_claim(claim_id) == "INCONCLUSIVE"
    resolution = contract.get_claim(claim_id)["resolution"]
    assert resolution["availability"] == [False]
    assert resolution["classifications"] == ["INCONCLUSIVE"]
    assert resolution["support_count"] == 0
    assert resolution["refutation_count"] == 0


def test_failed_fetch_cannot_become_available_or_refuting(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    claim_id = contract.submit_claim("A claim", ["https://example.com/fail"])
    direct_vm.mock_web(r"example\.com/fail", {"status": 500, "body": "server error"})
    mock_evaluation(direct_vm, evaluation("REJECTED", ["refutes"]))
    assert contract.resolve_claim(claim_id) == "INCONCLUSIVE"
    resolution = contract.get_claim(claim_id)["resolution"]
    assert resolution["availability"] == [False]
    assert resolution["classifications"] == ["INCONCLUSIVE"]


def test_fetch_availability_vector_is_canonical_equivalence_data(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    urls = ["https://example.com/a", "https://example.com/b"]
    claim_id = contract.submit_claim("A claim", urls)
    direct_vm.mock_web(r"example\.com/a", {"status": 200, "body": "available"})
    direct_vm.mock_web(r"example\.com/b", {"status": 200, "body": ""})
    mock_evaluation(direct_vm, evaluation("INCONCLUSIVE", ["supports", "refutes"]))
    assert contract.resolve_claim(claim_id) == "INCONCLUSIVE"
    assert contract.get_claim(claim_id)["resolution"]["availability"] == [True, False]


def _maximum_urls():
    return ["https://" + (chr(97 + index) * (MAX_URL_LENGTH - 8)) for index in range(MAX_URLS)]


def _boundary_bodies(extra=0):
    total = MAX_AGGREGATE_EVIDENCE_SIZE + extra
    base, remainder = divmod(total, MAX_URLS)
    return ["x" * (base + (index < remainder)) for index in range(MAX_URLS)]


def test_aggregate_evidence_at_safe_prompt_boundary_is_accepted(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    urls = _maximum_urls()
    claim_id = contract.submit_claim("x" * MAX_CLAIM_LENGTH, urls)
    for url, body in zip(urls, _boundary_bodies()):
        direct_vm.mock_web(re.escape(url), {"status": 200, "body": body})
    mock_evaluation(direct_vm, evaluation("VERIFIED", ["supports"] * len(urls)))
    assert contract.resolve_claim(claim_id) == "VERIFIED"
    empty_material = [{"url": url, "text": ""} for url in urls]
    prompt_base = PROMPT_PREFIX + f"Claim: {'x' * MAX_CLAIM_LENGTH}\nSources: {json.dumps(empty_material, sort_keys=True)}"
    assert len(prompt_base) + MAX_AGGREGATE_EVIDENCE_SIZE == MAX_PROMPT_SIZE


def test_aggregate_evidence_one_unit_above_safe_boundary_is_rejected_before_llm(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    urls = _maximum_urls()
    claim_id = contract.submit_claim("x" * MAX_CLAIM_LENGTH, urls)
    for url, body in zip(urls, _boundary_bodies(extra=1)):
        direct_vm.mock_web(re.escape(url), {"status": 200, "body": body})
    with direct_vm.expect_revert("aggregate evidence exceeds its limit"):
        contract.resolve_claim(claim_id)


def test_maximum_urls_and_claim_stay_within_prompt_limit():
    urls = _maximum_urls()
    bodies = _boundary_bodies()
    source_material = [{"url": url, "text": body} for url, body in zip(urls, bodies)]
    prompt = PROMPT_PREFIX + f"Claim: {'x' * MAX_CLAIM_LENGTH}\nSources: {json.dumps(source_material, sort_keys=True)}"
    assert len(prompt) <= MAX_PROMPT_SIZE


def test_final_prompt_length_check_remains_active():
    source = Path("contracts/evidence_consensus.py").read_text(encoding="utf-8")
    assert "if len(prompt) > MAX_PROMPT_SIZE:" in source
    assert '"evaluation prompt exceeded its size limit"' in source


def test_aggregate_evidence_over_limit_is_rejected_before_llm(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    urls = ["https://example.com/a", "https://example.com/b", "https://example.com/c"]
    claim_id = contract.submit_claim("A claim", urls)
    direct_vm.mock_web(r"example\.com/a", {"status": 200, "body": "a" * 8_001})
    direct_vm.mock_web(r"example\.com/b", {"status": 200, "body": "b" * 8_001})
    direct_vm.mock_web(r"example\.com/c", {"status": 200, "body": "c" * 8_001})
    with direct_vm.expect_revert("aggregate evidence exceeds its limit"):
        contract.resolve_claim(claim_id)


def test_malformed_json_reverts_without_settlement(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    claim_id = contract.submit_claim("A claim", URLS)
    direct_vm.mock_llm(r".*Evaluate the claim against every supplied source.*", "not json")
    with direct_vm.expect_revert():
        contract.resolve_claim(claim_id)
    assert contract.get_status(claim_id) == "RESOLVING"


def test_failed_state_transitions(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    claim_id = contract.submit_claim("A claim", URLS)
    mock_sources(direct_vm, {"https://example.com/a": "evidence a", "https://example.com/b": "evidence b"})
    mock_evaluation(direct_vm, evaluation("VERIFIED", ["supports", "supports"]))
    contract.resolve_claim(claim_id)
    with direct_vm.expect_revert():
        contract.resolve_claim(claim_id)


def test_bounded_persisted_output(direct_vm, direct_deploy, direct_alice):
    contract = deploy(direct_deploy, direct_vm, direct_alice)
    claim_id = contract.submit_claim("A claim", URLS)
    mock_sources(direct_vm, {"https://example.com/a": "evidence a", "https://example.com/b": "evidence b"})
    mock_evaluation(direct_vm, evaluation("VERIFIED", ["supports", "supports"]))
    contract.resolve_claim(claim_id)
    assert len(json.dumps(contract.get_claim(claim_id), sort_keys=True)) < 4_000
