# EvidenceConsensus

EvidenceConsensus is a standalone GenLayer Intelligent Contract primitive for evaluating real-world claims against multiple web evidence sources using independent validator execution and GenLayer consensus.

A user submits a claim together with a bounded set of evidence URLs. During resolution, GenLayer independently retrieves and evaluates the evidence, canonicalizes the results, compares substantive outputs between leader and validator execution, and only settles a final verdict after successful consensus.

The contract is intentionally contract-only: there is no frontend, centralized backend, external database, or application-specific product layer.

## Why GenLayer

Traditional deterministic smart contracts cannot independently retrieve and interpret arbitrary web content. Applications that need this capability normally depend on a centralized service or a single off-chain AI decision.

EvidenceConsensus uses GenLayer for the actual decision process:

- External web evidence is retrieved during nondeterministic execution.
- An LLM interprets the retrieved evidence.
- The leader and validator independently perform the substantive evaluation.
- Results are normalized into a small canonical representation.
- A comparative validator checks substantive agreement.
- The final verdict is persisted only after consensus succeeds.

This makes GenLayer consensus part of the contract's core security and correctness model rather than simply using the chain as storage.

## Core Use Case

Consider a claim such as:

> "The manufacturer currently lists Product X as available."

A submission can provide several evidence sources:

1. The manufacturer's product page.
2. A retailer listing.
3. A merchant listing.

Each validator independently retrieves and evaluates those sources. The contract derives a canonical result from the available evidence and settles one of three outcomes:

- `VERIFIED`
- `REJECTED`
- `INCONCLUSIVE`

`INCONCLUSIVE` means the evidence quality is insufficient to establish the claim reliably. It is different from validator disagreement: disagreement prevents consensus and therefore prevents settlement.

## Architecture

```text
Claim + Evidence URLs
        |
        v
Input validation & URL normalization
        |
        v
Evidence retrieval
        |
        v
Fetch-derived availability
        |
        v
Independent LLM evaluation
        |
        v
Canonicalization
        |
        +----------------------+
        |                      |
        v                      v
      Leader                Validator
        |                      |
        +----------+-----------+
                   |
                   v
        Comparative equivalence
                   |
                   v
          GenLayer consensus
                   |
                   v
       VERIFIED / REJECTED /
          INCONCLUSIVE
                   |
                   v
        Persistent settlement
```

## Contract Lifecycle

The contract uses the following lifecycle:

```text
SUBMITTED -> RESOLVING -> VERIFIED
                     -> REJECTED
                     -> INCONCLUSIVE
```

### SUBMITTED

A validated claim and normalized evidence URLs have been stored.

### RESOLVING

A resolution attempt is in progress. The contract is performing nondeterministic evidence retrieval and evaluation.

### VERIFIED

Consensus established that sufficient available evidence supports the claim without material contradiction.

### REJECTED

Consensus established that sufficient available evidence contradicts the claim.

### INCONCLUSIVE

Consensus established that the evidence is unavailable, insufficient, materially conflicting, or otherwise unable to reliably establish the claim.

If leader and validator executions disagree, the disagreement is not converted into `INCONCLUSIVE`. Consensus fails and no terminal result is settled.

Claims left in `RESOLVING` after a failed attempt can be retried.

## Public Contract API

The contract exposes four public methods.

### `submit_claim(claim, evidence_urls)`

Creates a new claim.

Parameters:

- `claim: string` — the claim to evaluate.
- `evidence_urls: string[]` — bounded evidence URLs.

The contract validates the claim and URLs, normalizes them, removes duplicate normalized URLs, and stores the resulting claim record.

Returns the generated claim identifier.

### `resolve_claim(claim_id)`

Resolves a submitted claim.

The method:

1. Loads and validates the claim.
2. Marks it as `RESOLVING`.
3. Independently retrieves the evidence.
4. Evaluates available evidence.
5. Canonicalizes the result.
6. Runs the independent validator.
7. Requires substantive equivalence.
8. Derives the final verdict deterministically.
9. Persists the terminal result only after consensus succeeds.

### `get_claim(claim_id)`

Returns the stored claim record for a claim identifier.

### `get_status(claim_id)`

Returns the current lifecycle status.

## Evidence Model

EvidenceConsensus accepts multiple URLs per claim.

Input handling includes:

- claim-length validation;
- URL count limits;
- URL-length limits;
- URL normalization;
- duplicate removal;
- bounded evidence retrieval;
- aggregate evidence limits.

### Fetch Availability Is Authoritative

The contract itself determines whether evidence was successfully retrieved.

A source is treated as unavailable when its web request fails, its response is missing, decoding fails, or the resulting body is blank.

The LLM does **not** control this availability decision.

An unavailable source is forcibly canonicalized as unavailable and cannot contribute to the support or refutation counts.

This prevents an LLM response from turning an empty or failed web fetch into apparently valid evidence.

## Consensus Design

Consensus is the central part of EvidenceConsensus.

The leader and validator independently perform the substantive evaluation. The validator does not merely check whether the leader returned valid JSON.

Each execution independently:

1. Retrieves every submitted evidence URL.
2. Determines fetch availability.
3. Builds evidence material from available sources.
4. Evaluates the evidence using the LLM.
5. Canonicalizes classifications and values.
6. Derives the result deterministically.

The canonical result includes substantive fields such as:

- final status;
- evidence availability vector;
- per-source classification vector;
- support count;
- refutation count;
- bounded confidence information where implemented.

These canonical fields are compared between leader and validator execution.

Free-form LLM reasoning is not part of equivalence checking.

This is important because raw web content and free-form model explanations are inherently nondeterministic. Comparing normalized semantic outputs instead makes the consensus decision stable and meaningful.

## Verdict Semantics

### VERIFIED

Sufficient available evidence supports the submitted claim and there is no material contradiction.

### REJECTED

Sufficient available evidence contradicts the submitted claim.

### INCONCLUSIVE

The evidence cannot reliably establish the claim because it is unavailable, insufficient, materially conflicting, or otherwise unsuitable for a definitive result.

An unavailable source cannot become supporting or refuting evidence simply because the LLM produces such a classification.

### Consensus Failure

Validator disagreement is not a verdict.

If the leader and validator produce materially different canonical results, the comparative validator rejects the result. The contract does not convert this disagreement into `INCONCLUSIVE`.

This provides fail-closed behavior.

## Fail-Closed Behavior

EvidenceConsensus is designed so that uncertain or inconsistent execution does not silently produce a definitive settlement.

Examples include:

- malformed LLM output;
- unsupported classifications;
- inconsistent canonical results;
- failed evidence retrieval;
- insufficient evidence;
- validator disagreement;
- failed nondeterministic consensus.

Terminal results require successful consensus.

The contract never relies on a leader-only answer to settle `VERIFIED` or `REJECTED`.

## Bounds and Resource Safety

The contract uses explicit limits to prevent unbounded inputs and prompt construction.

Current limits include:

| Resource | Limit |
|---|---:|
| Maximum claim length | 1,000 characters |
| Maximum evidence URLs | 8 |
| Maximum URL length | 2,048 characters |
| Maximum evidence per source | 12,000 characters |
| Maximum aggregate serialized evidence | 21,937 characters |
| Maximum prompt size | 40,000 characters |
| Maximum LLM output | 4,000 characters |

The `21,937` aggregate evidence budget is deliberately below the total prompt limit.

It is calculated from:

```text
MAX_PROMPT_SIZE
- worst-case prompt base
= 40,000
- 18,063
= 21,937
```

The reserved prompt base accounts for the maximum claim, eight maximum-length URLs, instructions, JSON framing, and serialization overhead.

Evidence above the aggregate budget is deterministically rejected before the LLM call. Evidence is not silently truncated.

A final prompt-length check remains in place as a defensive second layer.

## Persistent State

The contract uses typed GenLayer persistent storage.

Complex claim records are stored as serialized JSON strings rather than Python dictionaries or lists.

The storage model includes:

- a monotonically increasing claim identifier;
- a `TreeMap[str, str]` containing serialized claim records.

A stored claim record contains the normalized claim information, evidence references, lifecycle status, counts, and bounded resolution information supported by the implementation.

Transient Python dictionaries and lists are used during execution but are not assigned directly to persistent storage.

## Error Handling

Business validation failures use explicit GenLayer user errors.

Examples include:

- invalid claim;
- invalid URL;
- excessive URL count;
- excessive URL length;
- duplicate/invalid submission conditions;
- evidence exceeding the aggregate budget.

Web retrieval failures are treated as unavailable evidence.

Malformed or unexpected LLM responses fail closed rather than being trusted as a valid canonical result.

The contract does not claim to distinguish external and transient web error categories where the underlying implementation does not reliably preserve those categories.

## Security and Correctness Properties

The implementation maintains the following important invariants:

1. Unavailable evidence cannot be treated as supporting or refuting evidence.
2. The LLM cannot override fetch-derived availability.
3. The leader cannot unilaterally determine the final verdict.
4. Terminal results require successful consensus.
5. Validator disagreement cannot produce a terminal verdict.
6. Free-form reasoning is excluded from equivalence checking.
7. Evidence and prompt construction are explicitly bounded.
8. Complex persistent records are serialized rather than stored as raw Python containers.
9. Terminal claims cannot be resolved repeatedly.
10. Failed resolution does not create a terminal result.

## Testing

The project includes direct and integration test scaffolding.

Current verification:

```text
GenVM lint       PASS
Schema           PASS
Typecheck        PASS
Direct tests     21 PASS
Integration      5 SKIPPED
```

The direct tests cover:

- initial state;
- claim submission;
- invalid inputs;
- URL normalization;
- duplicate removal;
- input limits;
- VERIFIED results;
- REJECTED results;
- INCONCLUSIVE results;
- unavailable evidence;
- empty pages;
- failed fetches;
- authoritative availability;
- canonical availability vectors;
- aggregate evidence boundaries;
- oversized evidence rejection;
- malformed LLM output;
- lifecycle failure behavior;
- bounded persisted output.

The integration tests are scaffolding for a configured GenLayer environment. They are not represented as completed real-network consensus tests.

## Development

Install the project's Python dependencies according to `requirements.txt`.

Run lint:

```powershell
genvm-lint check contracts/evidence_consensus.py --json
```

Validate the contract schema:

```powershell
genvm-lint schema contracts/evidence_consensus.py --json
```

Run type checking:

```powershell
genvm-lint typecheck contracts/evidence_consensus.py --json
```

Run direct tests:

```powershell
pytest tests/direct/ -v
```

Run integration tests:

```powershell
pytest tests/integration/ -v
```

## Deployment

EvidenceConsensus is intended to be deployed as a standalone GenLayer Intelligent Contract.

The contract uses the pinned runner dependency:

```text
# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
```

For CLI-based StudioNet deployment, the configured network should be verified before deployment:

```powershell
genlayer network set studionet
genlayer network info
```

The contract has no constructor parameters.

Deployment can be performed using the installed GenLayer CLI:

```powershell
genlayer deploy --contract contracts/evidence_consensus.py
```

After deployment:

1. Record the deployed contract address.
2. Perform a read-only status call.
3. Submit a small controlled claim.
4. Resolve the claim.
5. Inspect the resulting transaction/receipt.
6. Verify the actual contract execution result.

Transaction states such as `ACCEPTED` or `FINALIZED` should not by themselves be treated as proof that the contract execution succeeded. Execution output, receipt information, and relevant stdout/stderr should be inspected when validating or debugging a deployment.

## Example Verification

A generic claim could be:

```text
Claim:
"The manufacturer currently lists Product X as available."
```

Evidence:

```text
1. Manufacturer product page
2. Retailer listing
3. Merchant listing
```

The contract independently retrieves and evaluates those sources.

If sufficient evidence supports the claim and leader/validator canonical results agree, the claim can settle as:

```text
VERIFIED
```

If sufficient evidence contradicts it:

```text
REJECTED
```

If evidence is unavailable, insufficient, or materially conflicting and the validators agree on that assessment:

```text
INCONCLUSIVE
```

The example is illustrative and does not claim that these particular URLs have been executed on-chain.

## Reuse by Other Builders

EvidenceConsensus is designed as a reusable primitive rather than a complete application.

Potential systems can build application-specific logic around it for:

- marketplace dispute resolution;
- product verification;
- insurance evidence;
- grant milestone verification;
- compliance checks;
- DAO and governance evidence;
- news or event verification;
- escrow decisions;
- reputation systems.

These are potential consumers of the primitive, not built-in features of the contract.

A product can provide its own interface and workflow while using EvidenceConsensus as the consensus-backed evidence verification layer.

## Design Decisions

### Fetch availability is contract-derived

The contract, rather than the LLM, determines whether evidence was successfully retrieved.

### LLM status is not trusted

The LLM interprets available evidence, but the final status is derived from canonicalized evidence classifications.

### Leader and validator both evaluate the evidence

The validator performs substantive independent evaluation rather than validating only the leader's formatting.

### Canonical equivalence excludes free-form reasoning

Only stable semantic fields participate in consensus comparison.

### INCONCLUSIVE is explicit

Not every evidence set can support a reliable binary decision. INCONCLUSIVE provides a meaningful evidence-quality outcome.

### Disagreement fails closed

Validator disagreement is treated as consensus failure rather than silently converted into a verdict.

### Aggregate evidence is bounded

Prompt construction is explicitly bounded so valid maximum-size inputs cannot create unsupported prompt sizes.

### Serialized persistent records

Complex records are serialized before being stored, keeping persistent storage compatible with the contract's typed storage model.

## Limitations

EvidenceConsensus has important limitations:

- Web sources can change after submission.
- Web retrieval can fail or return incomplete content.
- Validators can disagree, preventing settlement.
- Failed resolution attempts can leave a claim in `RESOLVING` and require retry.
- Direct tests do not reproduce real validator consensus.
- Full integration testing requires a configured GenLayer environment.
- The contract evaluates submitted evidence but cannot prove that an external source is truthful.
- `INCONCLUSIVE` represents uncertainty in the available evidence, not proof that a claim is false.

## Project Structure

```text
EvidenceConsensus/
├── contracts/
│   └── evidence_consensus.py
├── tests/
│   ├── direct/
│   │   ├── conftest.py
│   │   └── test_evidence_consensus.py
│   └── integration/
│       └── test_consensus_scaffolding.py
├── README.md
├── requirements.txt
└── pyproject.toml
```

## Project Status

EvidenceConsensus has passed:

- GenVM lint;
- contract schema validation;
- type checking;
- 21 direct tests.

Real GenLayer integration tests remain environment-dependent and are currently represented by five skipped integration tests when no configured integration environment is available.

No frontend is required or included. The contract is intended to stand alone as a reusable Intelligent Contract primitive.

## License

No license has been specified yet.

## Summary

EvidenceConsensus is a standalone GenLayer Intelligent Contract for consensus-backed verification of real-world claims using external web evidence.

Its core contribution is the combination of:

- nondeterministic web retrieval;
- LLM-assisted evidence interpretation;
- authoritative fetch availability;
- independent leader/validator evaluation;
- canonical comparative equivalence;
- consensus-gated settlement;
- bounded resource usage;
- fail-closed behavior;
- persistent claim lifecycle.

The result is a reusable contract primitive that other builders can incorporate into applications requiring trustworthy, consensus-backed interpretation of external evidence.
