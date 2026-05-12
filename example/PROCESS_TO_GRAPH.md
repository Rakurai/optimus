# Converting Real-World Processes to Graph Workflows

A guide for taking text-based process documentation (SOPs, runbooks, policy docs, flowcharts-in-prose) and systematically converting them into executable `WorkflowBuilder` graphs.

## The Problem

Organizations have processes documented as:

- Standard Operating Procedures (SOPs)
- Policy manuals
- Runbooks and playbooks
- Email chains describing "how we do X"
- Compliance checklists
- Flowcharts embedded in PDFs or slide decks

These are human-readable but not machine-executable. This guide shows how to bridge that gap.

---

## Step 1: Extract Actions (→ Executors)

Read through the process document and highlight every **verb phrase** that represents a discrete action or decision point.

### Source Text Example

> When a new insurance claim arrives, the intake team logs it in the system and
> assigns a claim number. A fraud analyst then checks the claim against known
> patterns. If fraud is suspected, the claim is escalated to the Special
> Investigations Unit. Otherwise, an adjuster reviews the damage estimate. For
> claims over $50,000, a senior adjuster must approve. Finally, the system
> generates a settlement letter.

### Extraction

| # | Action (verb phrase) | Executor Name |
|---|---------------------|---------------|
| 1 | logs it and assigns a claim number | `claim_intake` |
| 2 | checks against known fraud patterns | `fraud_check` |
| 3 | escalated to Special Investigations | `escalate_to_siu` |
| 4 | adjuster reviews the damage estimate | `damage_review` |
| 5 | senior adjuster must approve | `senior_approval` |
| 6 | generates a settlement letter | `generate_settlement` |

**Rule of thumb:** If a phrase involves waiting, calling an external system, making a judgment, or producing an artifact — it's an executor.

---

## Step 2: Identify Data Objects (→ Message Types)

Look for **nouns** that flow between actions. These become your typed message dataclasses.

From the same text:

```python
@dataclass
class Claim:
    claim_id: str
    claimant_name: str
    amount: float
    description: str
    documents: list[str]

@dataclass
class FraudResult:
    claim_id: str
    is_suspicious: bool
    confidence: float
    flags: list[str]

@dataclass
class DamageAssessment:
    claim_id: str
    approved_amount: float
    adjuster_notes: str
    requires_senior: bool

@dataclass
class Settlement:
    claim_id: str
    final_amount: float
    letter_content: str
```

**Rule of thumb:** If data is created, transformed, or consumed between two actions — it's a message type.

---

## Step 3: Map Transitions (→ Edges)

Look for **connecting language** in the process text that describes flow:

| Text Pattern | Edge Type |
|-------------|-----------|
| "then", "next", "after that" | Direct edge |
| "if … then …", "when … occurs" | Conditional edge |
| "either … or …", "depending on" | Switch-case edge group |
| "simultaneously", "in parallel", "at the same time" | Fan-out (multiple edges from one node) |
| "once all … are complete", "after both" | Fan-in edge |
| "requires approval", "must be reviewed by" | HITL (human-in-the-loop) |
| "goes back to", "retry", "resubmit" | Loop (edge back to earlier node) |

### Applied to Our Example

```
"When a new claim arrives" → claim_intake (start node)
"then checks" → direct edge: claim_intake → fraud_check
"If fraud is suspected" → conditional: fraud_check → escalate_to_siu (is_suspicious)
"Otherwise" → conditional: fraud_check → damage_review (not is_suspicious)
"For claims over $50,000" → conditional: damage_review → senior_approval (requires_senior)
"must approve" → HITL: senior_approval uses ctx.request_info()
"Finally" → direct: damage_review → generate_settlement
                     senior_approval → generate_settlement
```

---

## Step 4: Identify Conditions (→ Condition Functions)

Every conditional edge needs a Python function that inspects the outgoing message and returns `True`/`False`.

Scan the source text for:

- Threshold values ("over $50,000", "more than 3 days")
- Status checks ("if approved", "when valid")
- Category distinctions ("for residential", "if international")
- Boolean flags ("is suspected", "has been verified")

```python
def is_suspicious(msg: FraudResult) -> bool:
    return msg.is_suspicious

def is_clean(msg: FraudResult) -> bool:
    return not msg.is_suspicious

def requires_senior(msg: DamageAssessment) -> bool:
    return msg.requires_senior or msg.approved_amount > 50_000

def standard_approval(msg: DamageAssessment) -> bool:
    return not requires_senior(msg)
```

---

## Step 5: Detect Parallelism (→ Fan-Out / Fan-In)

Look for language indicating concurrent activities:

> "The team simultaneously conducts a background check, verifies references, and
> runs a credit report. Once all three are complete, the hiring manager reviews."

This maps to:

```python
# Fan-out: one source → multiple targets (same condition or unconditional)
builder.add_edge(screening_start, background_check)
builder.add_edge(screening_start, reference_check)
builder.add_edge(screening_start, credit_check)

# Fan-in: multiple sources → one target (waits for all)
builder.add_fan_in_edge(
    [background_check, reference_check, credit_check],
    hiring_manager_review
)
```

**Indicators in text:**

- "at the same time"
- "concurrently"
- "in parallel"
- Lists of independent tasks under one trigger
- "once all of the following are complete"

---

## Step 6: Detect Human Touchpoints (→ HITL)

Look for language requiring human judgment, approval, or sign-off:

- "manager must approve"
- "await client confirmation"
- "legal team signs off"
- "requires manual review"
- "hold for inspection"

These become class-based executors with `ctx.request_info()`:

```python
class SeniorApprovalExecutor(Executor[DamageAssessment]):
    @handler
    async def process(self, ctx: WorkflowContext, msg: DamageAssessment):
        await ctx.request_info(
            prompt=f"Approve ${msg.approved_amount} for claim {msg.claim_id}?",
            metadata={"claim_id": msg.claim_id, "amount": msg.approved_amount},
        )

    @response_handler
    async def handle_response(self, ctx: WorkflowContext, response: str):
        if "approve" in response.lower():
            await ctx.send(Settlement(claim_id=..., final_amount=..., ...))
        else:
            await ctx.send(DenialNotice(claim_id=..., reason=response))
```

---

## Step 7: Assemble the Graph

Once you have all components, the builder call is mechanical:

```python
from agent_framework import WorkflowBuilder, InMemoryCheckpointStorage

def build_claims_workflow():
    senior_approval = SeniorApprovalExecutor()

    workflow = (
        WorkflowBuilder(
            start_executor=claim_intake,
            checkpoint_storage=InMemoryCheckpointStorage(),
        )
        # Linear start
        .add_edge(claim_intake, fraud_check)

        # Fraud gate
        .add_edge(fraud_check, escalate_to_siu, condition=is_suspicious)
        .add_edge(fraud_check, damage_review, condition=is_clean)

        # Approval gate
        .add_edge(damage_review, senior_approval, condition=requires_senior)
        .add_edge(damage_review, generate_settlement, condition=standard_approval)

        # Senior approval flows to settlement
        .add_edge(senior_approval, generate_settlement)

        .build()
    )
    return workflow
```

---

## Cheat Sheet: Text Patterns → Graph Components

| Process Document Pattern | Graph Component |
|--------------------------|-----------------|
| A person/team **does** something | `@executor` function or `Executor` class |
| Data **created or passed** between steps | `@dataclass` message type |
| "then", "next", "afterwards" | `.add_edge(A, B)` |
| "if X", "when Y happens" | `.add_edge(A, B, condition=fn)` |
| "either … or …" (exactly one) | `.add_switch_case_edge_group(...)` |
| "all of the following" (one or more) | `.add_multi_selection_edge_group(...)` |
| Parallel/concurrent tasks | Multiple edges from same source |
| "once all complete" | `.add_fan_in_edge([...], target)` |
| "requires approval" | `ctx.request_info()` + `@response_handler` |
| "retry", "resubmit" | Edge looping back to earlier executor |
| "log", "notify", "record" | Side-effect in executor (no outgoing message) |
| "end", "complete", "close" | Terminal executor (no outgoing edges) |

---

## Worked Example: Converting a Real SOP

### Input: IT Incident Response SOP (abbreviated)

> 1. Alert received from monitoring system.
> 2. On-call engineer acknowledges and triages severity (P1–P4).
> 3. For P1/P2: page the incident commander and open a bridge call.
> 4. For P3/P4: assign to the backlog for next business day.
> 5. Incident commander coordinates response. In parallel:
>    a. Engineering team investigates root cause.
>    b. Communications team drafts customer notice.
> 6. Once investigation and comms are ready, IC approves the customer notice.
> 7. Notice is sent. Incident is marked resolved.
> 8. Within 5 days, a post-mortem is conducted.

### Resulting Graph

```python
# Executors
alert_received          # Ingests monitoring alert
triage                  # Engineer assigns severity
page_ic                 # Pages incident commander
assign_backlog          # Puts in backlog queue
investigate             # Engineering root-cause analysis
draft_notice            # Comms writes customer notice
ic_approval             # HITL: IC approves notice (class-based)
send_notice             # Dispatches customer communication
mark_resolved           # Closes the incident
schedule_postmortem     # Creates post-mortem calendar entry

# Conditions
is_high_severity = lambda msg: msg.severity in ("P1", "P2")
is_low_severity  = lambda msg: msg.severity in ("P3", "P4")

# Graph
workflow = (
    WorkflowBuilder(start_executor=alert_received)
    .add_edge(alert_received, triage)
    .add_edge(triage, page_ic, condition=is_high_severity)
    .add_edge(triage, assign_backlog, condition=is_low_severity)

    # Parallel investigation + comms
    .add_edge(page_ic, investigate)
    .add_edge(page_ic, draft_notice)

    # Fan-in before IC approval
    .add_fan_in_edge([investigate, draft_notice], ic_approval)

    # HITL approval → send → resolve → post-mortem
    .add_edge(ic_approval, send_notice)
    .add_edge(send_notice, mark_resolved)
    .add_edge(mark_resolved, schedule_postmortem)
    .build()
)
```

---

## Tips for Messy Source Documents

| Challenge | Strategy |
|-----------|----------|
| Process is described across multiple docs | Consolidate into a single ordered list first |
| Steps are vague ("handle the request") | Ask: what input does it need? What does it produce? |
| Implicit parallelism | If two actions have no data dependency, they can be parallel |
| Loops/retries mentioned | Model as a conditional edge back to the retry target |
| Exception paths ("if anything goes wrong") | Add conditional edges to an error-handling executor |
| Roles mentioned but no clear action | The role becomes metadata on the executor, not a separate node |
| Time delays ("wait 24 hours") | Use checkpointing + external trigger to resume |

---

## Validation Checklist

After building your graph, verify:

- [ ] Every executor has at least one incoming edge (except the start node).
- [ ] Every executor has at least one outgoing edge (except terminal nodes).
- [ ] Conditional edges from the same source cover all cases (no message gets "stuck").
- [ ] Fan-in edges list ALL sources that must complete before the target fires.
- [ ] HITL nodes have both `@handler` and `@response_handler`.
- [ ] Message types contain all fields needed by downstream executors.
- [ ] `WorkflowViz(workflow).to_mermaid()` produces a graph matching your mental model.
