# Entropy protocol reference

Use this reference to keep a run reproducible and to prevent post-hoc selection.

## Frozen-spec template

```text
Outcome:
Audience and decision:
Knockouts:
Rubric (3–6 criteria, total 100):
Reality checks:
Interpretation rules:
Shared evidence and sources:
Permitted read-only tools and approved data routes:
Collision and deduplication definition:
Collision winner rule:
Anonymous shortlist rule:
Lane-diversity quota:
Ties resolve by:
Run size:
Survivor target:
Stop when:
Frozen at (timestamp):
```

Choose criteria that can distinguish strong answers. Do not score the same
property twice under different labels. Put non-negotiable facts in knockouts,
not in a weighted score that a candidate can compensate for elsewhere.

## Lane-design template

Define semantic axes before choosing models. Useful axes depend on the task:

- source domain or metaphor;
- causal mechanism or theory of change;
- stakeholder or buyer perspective;
- evidence source or information asymmetry;
- morphology, register, or communication style;
- conservative, adversarial, or opportunity-seeking risk posture;
- conventional center.

Write each brief positively:

```text
Lane ID:
Positive commitment:
Why this partitions the space:
Shared frozen spec:
Required output:
Actual model and effort:
Isolation mechanism:
```

Make the conventional center a real baseline. It may win. Use the same quality
floor in every lane so diversity cannot excuse irrelevance or poor craft.

Give every lane the identical frozen evidence and sources and permitted
read-only tool scope. Before cross-provider dispatch, confirm that the route is
approved, remove secrets and unnecessary private identifiers, and minimize the
shared inputs to what the lane needs. If the material cannot cross providers, use fresh
isolated contexts on an approved family and report the reduced family diversity.

## Lane-output contract

Ask for:

```text
Approach descriptor: 2–3 lines
Candidates: fixed requested count
For each: rationale, largest risk, falsifier
Self-identified duplicates or weak entries:
LANE_VERDICT: <short recommendation>
```

Do not ask a lane to rank against unseen competitors. Do not leak another lane's
candidate, vocabulary, or preferred metaphor through the prompt.

## Merge and collision rules

Freeze the family definition, collision winner, shortlist rule, tie-break, and
lane-diversity quota before generation. First create an administrative merge
table with these fields:

```text
Candidate ID | Lane | Approach family | Knockout result | Collision group
```

Then give the shortlist evaluator only this lane-hidden table:

```text
Candidate ID | Candidate | Knockout result | Shortlist scores | Total
```

Freeze shortlist scores before an allocator reveals lane labels and applies the
predeclared diversity quota. Do not add an unexplained `Keep?` judgment during
merge. Define “same family” before generation. Examples:

- naming: shared root morpheme, same translated noun, or same governing
  metaphor;
- architecture: same state owner, persistence model, and execution boundary;
- strategy: same acquisition loop and economic assumption;
- research: same causal hypothesis and discriminating prediction.

Count:

- raw candidates;
- unique approach families;
- candidates killed by each knockout;
- cross-lane collision groups;
- lanes refilled;
- survivors entering evidence checks.

A collision reveals an attractor. It does not create extra votes for that idea.
Refill at most once; repeated collapse is itself evidence that the assigned axis
does not open a useful region.

## Evidence-pass template

Hide lane origin while evaluating. Use this table:

```text
Candidate | Knockouts | Reality evidence | Criterion scores | Total | Main risk
```

Run hard checks before assigning soft scores. Preserve the raw result or stable
source reference needed to reproduce each finalist's status. Recheck evidence
that is volatile immediately before the final decision.

Use pairwise comparison when rubric scores are close or subjective. Randomize
display order when position bias matters. Do not let a same-model judge silently
replace real-world checks.

## Naming and domain interpretation

Freeze the preferred TLD and fallback policy before generation. Do not switch
TLD policy after discovering that a preferred candidate is taken.

For each finalist:

1. Query the authoritative RDAP service for the exact fully qualified domain,
   or use a standards-aware RDAP client that follows the IANA bootstrap.
2. Record the UTC timestamp, endpoint, HTTP status, and response meaning.
3. Treat a valid domain record as registered.
4. Treat an authoritative `404 Not Found` or equivalent “no object found” only
   as “no registration found at lookup time,” not as a guarantee that a
   registrar will sell it.
5. Mark timeouts, unsupported TLDs, ambiguous responses, premium/reserved
   status, or missing network access as `unverified`.
6. Check exact-name and confusingly similar live companies, products, app-store
   listings, and relevant trademark databases. Prefer primary registers and
   direct product/company pages.

Never infer availability from a search-engine miss. Never claim trademark
clearance from a screening search. Domain status can change after the lookup,
and an unregistered domain may still be reserved, premium-priced, blocked by a
registry policy, or unavailable at a registrar.

## Final report template

```text
Decision:
Runner-up:
Frozen evaluator:
Lanes and actual models:
Diversity evidence:
Conventional control:
Finalist evidence:
Near-misses and rejection reasons:
What would flip the decision:
Uncertainty and legal/availability caveats:
Stop reason:
```

Keep the report compact enough to audit. Report the entire candidate inventory
by reference or appendix when selection integrity matters; do not present only
the winner and retroactively flattering rationale.
