# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }

import json
import re
from typing import NoReturn

from genlayer import *


STATUS_SUBMITTED = "SUBMITTED"
STATUS_RESOLVING = "RESOLVING"
STATUS_VERIFIED = "VERIFIED"
STATUS_REJECTED = "REJECTED"
STATUS_INCONCLUSIVE = "INCONCLUSIVE"

SOURCE_SUPPORTS = "SUPPORTS"
SOURCE_REFUTES = "REFUTES"
SOURCE_INCONCLUSIVE = "INCONCLUSIVE"

ERROR_EXPECTED = "[EXPECTED]"
ERROR_EXTERNAL = "[EXTERNAL]"
ERROR_TRANSIENT = "[TRANSIENT]"
ERROR_LLM = "[LLM_ERROR]"

MAX_CLAIM_LENGTH = 1_000
MAX_URLS = 8
MAX_URL_LENGTH = 2_048
MAX_EVIDENCE_SIZE = 12_000
MAX_PROMPT_SIZE = 40_000
MAX_OUTPUT_SIZE = 4_000

PROMPT_PREFIX = (
    "Evaluate the claim against every supplied source. Return JSON only. "
    "Each source must contain classification using "
    "SUPPORTS, REFUTES, or INCONCLUSIVE. Return status using VERIFIED, "
    "REJECTED, or INCONCLUSIVE. VERIFIED requires all sources available, "
    "at least one SUPPORTS, and zero REFUTES. REJECTED requires all sources "
    "available, at least one REFUTES, and zero SUPPORTS. Otherwise status is "
    "INCONCLUSIVE. Include confidence_bucket as NONE, LOW, MEDIUM, or HIGH. "
)


def _error(prefix: str, message: str) -> NoReturn:
    raise gl.vm.UserError(f"{prefix} {message}")


def _clean_text(value: str, maximum: int, label: str) -> str:
    if not isinstance(value, str):
        _error(ERROR_EXPECTED, f"{label} must be text")
    cleaned = " ".join(value.strip().split())
    if not cleaned:
        _error(ERROR_EXPECTED, f"{label} must not be empty")
    if len(cleaned) > maximum:
        _error(ERROR_EXPECTED, f"{label} exceeds its limit")
    return cleaned


def _normalize_url(value: str) -> str:
    url = _clean_text(value, MAX_URL_LENGTH, "evidence URL")
    if " " in url or "#" in url or "@" in url:
        _error(ERROR_EXPECTED, "evidence URL contains a forbidden character")
    url = url.split("://", 1)[0].lower() + "://" + url.split("://", 1)[1] if "://" in url else url
    if not (url.startswith("https://") or url.startswith("http://")):
        _error(ERROR_EXPECTED, "evidence URL must use http or https")
    scheme, remainder = url.split("://", 1)
    if not remainder:
        _error(ERROR_EXPECTED, "evidence URL must include a host")
    host = remainder.split("/", 1)[0].split("?", 1)[0]
    if not host:
        _error(ERROR_EXPECTED, "evidence URL must include a host")
    suffix = remainder[len(host):]
    return scheme.lower() + "://" + host.lower() + suffix


def _parse_json_response(raw) -> dict:
    if isinstance(raw, dict):
        try:
            if len(json.dumps(raw, sort_keys=True)) > MAX_OUTPUT_SIZE:
                _error(ERROR_LLM, "response exceeded its size limit")
        except (ValueError, TypeError):
            _error(ERROR_LLM, "response could not be serialized")
        return raw
    if not isinstance(raw, str):
        _error(ERROR_LLM, "response was not an object or JSON string")
    text = raw.strip()
    if len(text) > MAX_OUTPUT_SIZE:
        _error(ERROR_LLM, "response exceeded its size limit")
    first = text.find("{")
    last = text.rfind("}")
    if first < 0 or last <= first:
        _error(ERROR_LLM, "response did not contain a JSON object")
    candidate = re.sub(r",\s*([}\]])", r"\1", text[first:last + 1])
    try:
        parsed = json.loads(candidate)
    except (ValueError, TypeError):
        _error(ERROR_LLM, "response contained malformed JSON")
    if not isinstance(parsed, dict):
        _error(ERROR_LLM, "response JSON was not an object")
    return parsed


def _first_value(mapping: dict, names: tuple):
    for name in names:
        if name in mapping:
            return mapping[name]
    return None


def _canonical_source(value) -> str:
    if not isinstance(value, str):
        _error(ERROR_LLM, "source classification was not text")
    normalized = value.strip().upper().replace("-", "_").replace(" ", "_")
    if normalized in ("SUPPORT", "SUPPORTS", "TRUE", "YES", "CONFIRMED"):
        return SOURCE_SUPPORTS
    if normalized in ("REFUTE", "REFUTES", "REFUTED", "FALSE", "NO", "CONTRADICTS"):
        return SOURCE_REFUTES
    if normalized in ("INCONCLUSIVE", "UNKNOWN", "UNCLEAR", "UNAVAILABLE"):
        return SOURCE_INCONCLUSIVE
    _error(ERROR_LLM, "unknown source classification")


def _canonical_result(raw: dict, urls: list[str], fetch_availability: list[bool]) -> dict:
    sources = _first_value(raw, ("sources", "evidence", "results", "evaluations"))
    if not isinstance(sources, list) or len(sources) != len(urls) or len(fetch_availability) != len(urls):
        _error(ERROR_LLM, "source result count did not match URL count")
    source_list = sources
    classifications = []
    availability = []
    for index in range(len(urls)):
        item = source_list[index]
        if not isinstance(item, dict):
            _error(ERROR_LLM, "source result was not an object")
        classification = _first_value(item, ("classification", "verdict", "assessment", "result"))
        if classification is None:
            _error(ERROR_LLM, "source classification was missing")
        availability.append(fetch_availability[index])
        if fetch_availability[index]:
            classifications.append(_canonical_source(classification))
        else:
            classifications.append(SOURCE_INCONCLUSIVE)

    support_count = classifications.count(SOURCE_SUPPORTS)
    refutation_count = classifications.count(SOURCE_REFUTES)
    unavailable_count = availability.count(False)
    derived = STATUS_INCONCLUSIVE
    if unavailable_count == 0 and support_count > 0 and refutation_count == 0:
        derived = STATUS_VERIFIED
    elif unavailable_count == 0 and refutation_count > 0 and support_count == 0:
        derived = STATUS_REJECTED
    raw_confidence = _first_value(raw, ("confidence_bucket", "confidence", "certainty"))
    confidence = "NONE"
    if raw_confidence is not None:
        confidence = str(raw_confidence).strip().upper()
        if confidence not in ("NONE", "LOW", "MEDIUM", "HIGH"):
            confidence = "NONE"
    return {
        "status": derived,
        "availability": availability,
        "classifications": classifications,
        "support_count": support_count,
        "refutation_count": refutation_count,
        "confidence_bucket": confidence,
    }


def _leader_error_message(result) -> str:
    if hasattr(result, "message"):
        return str(result.message)
    return ""


def _prompt_base(claim: str, urls: list[str]) -> str:
    empty_material = [{"url": url, "text": ""} for url in urls]
    return PROMPT_PREFIX + f"Claim: {claim}\nSources: {json.dumps(empty_material, sort_keys=True)}"


def _max_prompt_base() -> str:
    max_url = "https://" + ("a" * (MAX_URL_LENGTH - len("https://")))
    return _prompt_base("x" * MAX_CLAIM_LENGTH, [max_url] * MAX_URLS)


# This reserves the worst-case claim, URL list, framing, and JSON scaffold.
# Evidence is measured as its serialized increase over the empty scaffold.
MAX_AGGREGATE_EVIDENCE_SIZE = MAX_PROMPT_SIZE - len(_max_prompt_base())


def _build_evaluation_prompt(
    claim: str,
    urls: list[str],
    source_material: list[dict],
    fetch_availability: list[bool],
) -> str:
    empty_material = [{"url": url, "text": ""} for url in urls]
    serialized_evidence_size = 0
    for index in range(len(urls)):
        if not fetch_availability[index]:
            continue
        empty_source = json.dumps(empty_material[index], sort_keys=True)
        filled_source = json.dumps(source_material[index], sort_keys=True)
        serialized_evidence_size += len(filled_source) - len(empty_source)
    if serialized_evidence_size > MAX_AGGREGATE_EVIDENCE_SIZE:
        _error(ERROR_EXPECTED, "aggregate evidence exceeds its limit")
    prompt_base = _prompt_base(claim, urls)
    if serialized_evidence_size > MAX_PROMPT_SIZE - len(prompt_base):
        _error(ERROR_EXPECTED, "aggregate evidence exceeds the remaining prompt budget")
    prompt = PROMPT_PREFIX + f"Claim: {claim}\nSources: {json.dumps(source_material, sort_keys=True)}"
    if len(prompt) > MAX_PROMPT_SIZE:
        _error(ERROR_LLM, "evaluation prompt exceeded its size limit")
    return prompt


class EvidenceConsensus(gl.Contract):
    claims: TreeMap[str, str]
    next_claim_id: u256

    def __init__(self):
        self.next_claim_id = 0

    @gl.public.write
    def submit_claim(self, claim: str, evidence_urls: list[str]) -> str:
        normalized_claim = _clean_text(claim, MAX_CLAIM_LENGTH, "claim")
        if not isinstance(evidence_urls, list):
            _error(ERROR_EXPECTED, "evidence_urls must be a list")
        if len(evidence_urls) == 0 or len(evidence_urls) > MAX_URLS:
            _error(ERROR_EXPECTED, "invalid evidence URL count")
        normalized_urls = []
        seen = {}
        for raw_url in evidence_urls:
            normalized_url = _normalize_url(raw_url)
            if normalized_url not in seen:
                seen[normalized_url] = True
                normalized_urls.append(normalized_url)
        if len(normalized_urls) == 0:
            _error(ERROR_EXPECTED, "no usable evidence URLs")

        claim_id = str(self.next_claim_id)
        record = {
            "id": claim_id,
            "claim": normalized_claim,
            "evidence_urls": normalized_urls,
            "status": STATUS_SUBMITTED,
            "resolution": None,
        }
        self.claims[claim_id] = json.dumps(record, sort_keys=True)
        self.next_claim_id += 1
        return claim_id

    @gl.public.write
    def resolve_claim(self, claim_id: str) -> str:
        record = self._read_record(claim_id)
        if record["status"] not in (STATUS_SUBMITTED, STATUS_RESOLVING):
            _error(ERROR_EXPECTED, "claim is already settled")
        record["status"] = STATUS_RESOLVING
        self.claims[claim_id] = json.dumps(record, sort_keys=True)
        claim = record["claim"]
        urls = record["evidence_urls"]

        def evaluate_independently() -> dict:
            source_material = []
            fetch_availability = []
            for url in urls:
                try:
                    response = gl.nondet.web.get(url)
                    if response.status >= 400:
                        fetch_availability.append(False)
                        source_material.append({"url": url, "text": ""})
                        continue
                    raw_body = response.body
                    if raw_body is None:
                        fetch_availability.append(False)
                        source_material.append({"url": url, "text": ""})
                        continue
                    if isinstance(raw_body, bytes):
                        page = raw_body.decode("utf-8")
                    else:
                        page = str(raw_body)
                    page = page[:MAX_EVIDENCE_SIZE]
                    available = bool(page.strip())
                    fetch_availability.append(available)
                    source_material.append({"url": url, "text": page if available else ""})
                except gl.vm.UserError:
                    fetch_availability.append(False)
                    source_material.append({"url": url, "text": ""})
                except (ValueError, TypeError, AttributeError):
                    fetch_availability.append(False)
                    source_material.append({"url": url, "text": ""})

            prompt = _build_evaluation_prompt(claim, urls, source_material, fetch_availability)
            raw = gl.nondet.exec_prompt(prompt, response_format="json")
            return _canonical_result(_parse_json_response(raw), urls, fetch_availability)

        def validate_independently(leader_result) -> bool:
            if not isinstance(leader_result, gl.vm.Return):
                leader_message = _leader_error_message(leader_result)
                try:
                    evaluate_independently()
                    return False
                except gl.vm.UserError as error:
                    validator_message = str(error.message) if hasattr(error, "message") else str(error)
                    if validator_message.startswith(ERROR_EXPECTED) and validator_message == leader_message:
                        return True
                    if validator_message.startswith(ERROR_TRANSIENT) and leader_message.startswith(ERROR_TRANSIENT):
                        return True
                    return validator_message.startswith(ERROR_EXTERNAL) and validator_message == leader_message
            validator_result = evaluate_independently()
            leader_data = leader_result.calldata
            fields = ("status", "availability", "classifications", "support_count", "refutation_count", "confidence_bucket")
            return all(leader_data.get(field) == validator_result.get(field) for field in fields)

        result = gl.vm.run_nondet_unsafe(evaluate_independently, validate_independently)
        final_record = self._read_record(claim_id)
        final_record["status"] = result["status"]
        final_record["resolution"] = result
        self.claims[claim_id] = json.dumps(final_record, sort_keys=True)
        return result["status"]

    @gl.public.view
    def get_claim(self, claim_id: str) -> dict:
        return self._read_record(claim_id)

    @gl.public.view
    def get_status(self, claim_id: str) -> str:
        return self._read_record(claim_id)["status"]

    def _read_record(self, claim_id: str) -> dict:
        if not isinstance(claim_id, str) or not claim_id.isdigit():
            _error(ERROR_EXPECTED, "invalid claim ID")
        encoded = self.claims[claim_id]
        if not encoded:
            _error(ERROR_EXPECTED, "claim not found")
        try:
            record = json.loads(encoded)
        except (ValueError, TypeError):
            _error(ERROR_EXPECTED, "stored claim is malformed")
        if not isinstance(record, dict):
            _error(ERROR_EXPECTED, "stored claim is not an object")
        return record
