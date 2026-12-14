# AI AGENTS

The multi-agent layer: which agents exist, what each may conclude, how the graph
runs and suspends for humans, and where every judgement stops.

Authoritative sources: `backend/app/ai/orchestration/`

| File | Contents |
|---|---|
| `orchestration/graph.py` | `build_graph()`, the node/edge wiring, `graph_topology()` |
| `orchestration/service.py` | Task lifecycle used by the router (`run_orchestrated_task`, `pause/resume/cancel/retry`, `decide_approval`, `agent_registry`, `task_payload`, `health`) |
| `orchestration/state.py` | `AgentState`, `AGENT_NAMES`, `AGENT_RESPONSIBILITIES`, `AGENT_TOOLS`, `ORCHESTRATION_NODES` |
| `orchestration/tools.py` | The tools the agents call and the queries behind them |
| `orchestration/providers.py` | LLM/vision provider abstraction and the heuristic path |
| `orchestration/orders.py` | Proposed-order construction applied after an approval |
| `orchestration/observability.py` | `AgentExecution`/`ToolInvocation` recording and WebSocket publishing |
| `orchestration/demo.py` | The scripted demo journey |
| `llm.py`, `pipeline.py`, `team.py`, `toolkit.py`, `telemetry.py`, `checkpointing.py` | Earlier module layout, still importable (see the note at the end) |

`GET /api/v1/ai/agents` serves the same catalog, and
`GET /api/v1/ai/health` reports the live provider/checkpoint modes.

---

## 1. Principles

1. **Agents read the platform's own data.** Every number comes from a query over
   `produce_listings`, `demand_requests`, `market_price_observations`,
   `matches`, `vehicles`/`vehicle_availability`, `quality_assessments`, orders
   and deliveries — never from a prompt's imagination.
2. **Agents propose; humans commit.** An intent that implies a financial or stock
   commitment (`new_listing`, `match_request`) passes through the `approval` node;
   the proposed order is only created after a decision.
3. **Every claim carries provenance.** `source`, `observed_at`, `confidence`,
   `is_demo`, `stale` travel in the agent envelope and are persisted with the task.
4. **Insufficient data is an answer.** "No verified price", "no confirmed
   vehicle", "insufficient coverage" are valid, labelled results — never a
   fabricated number.
5. **The heuristic path is first-class.** With `LLM_PROVIDER=heuristic` (default)
   the graph runs end to end with no network call; the LLM writes language and
   parses intent, never the numbers.
6. **Failure is visible.** A failed agent writes `AgentExecution.status="failed"`
   with `error`/`retries`, and the graph routes through `failure → finalize`.

---

## 2. Agent roster

`GET /api/v1/ai/agents` returns this registry
(`orchestration/service.py::agent_registry`, text from
`orchestration/state.py::AGENT_RESPONSIBILITIES`).

| Agent (`name`) | Responsibility (as served) | Tools (`AGENT_TOOLS`) |
|---|---|---|
| **supply** | "Reads the farmer's own listings and quantifies the stock that is actually unreserved." | `supply.list_farmer_stock` |
| **demand** | "Finds open buyer demand for the crop and region, with buyer identity and timing." | `demand.open_for_crop` |
| **market_intelligence** | "Aggregates verified MarketPriceObservation rows only, always with source/observed_at/confidence/is_demo/stale." | `market.verified_observations` |
| **matching** | "Scores supply against demand with `app.services.matching` (explainable weights, blocker list)." | `matching.rank_and_persist` |
| **logistics** | "Quotes transport with the documented cost rules and only claims availability when a confirmed VehicleAvailability window matches." | `logistics.transport_estimate`, `logistics.confirmed_availability` |
| **quality** | "Assesses grade/loss risk from listing metadata; labelled heuristic when no vision provider is configured." | `quality.metadata_heuristic` |
| **negotiation** | "Derives a fair offer range from verified observations (never invents a price)." | `negotiation.fair_range` |
| **risk** | "Produces review flags (expiry, price deviation, availability gap, verification) - flags, never accusations." | `risk.evaluate_flags` |

There is no separate "recommendation" agent: composition happens in the
`finalize` node and in `orchestration/orders.py`.

---

## 3. Graph

`orchestration/graph.py::build_graph()` — a LangGraph `StateGraph` over
`orchestration/state.py::AgentState`. `graph_topology()` returns nodes, edges,
the interrupt point and the checkpointer.

```
request (POST /ai/tasks)
   │
   ▼
detect_intent ──► planner ──► supervisor
                                 │  conditional: pick the next planned agent
      ┌──────────┬───────────┬───┴────────┬───────────┬─────────┬──────────────┬──────┐
      ▼          ▼           ▼            ▼           ▼         ▼              ▼      ▼
   supply     demand   market_intel.  matching   logistics  quality   negotiation  risk
      └──────────┴───────────┴────────────┴───────────┴─────────┴──────────────┴──────┘
                                 │  every agent returns to the supervisor
                                 ▼
            supervisor ──(no agent left)──► approval_prepare ──► await_approval ──► apply_decision ──► finalize ──► END
                              └──────────(nothing to approve)──────────────────────────────────────────► finalize ──► END
```

* `ORCHESTRATION_NODES = (detect_intent, planner, supervisor,
  approval_prepare, await_approval, apply_decision, finalize)`.
* An agent error is recorded on the task (`errors`) and the supervisor continues
  with the remaining plan; exhaustion of `AGENT_MAX_RETRIES` marks the run
  `failed` while still producing a labelled partial answer.
* `await_approval` is the LangGraph `interrupt` point: the process may return and
  the run resumes when a human decides.

### 3.1 Intent → plan

`detect_intent` classifies the request (LLM when configured, keyword synonyms
otherwise) into one of: `price_inquiry`, `new_listing`, `match_request`,
`quality_check`, `food_loss`, `negotiation`, `risk_review`, `general`. The
planner turns that intent into the ordered agent list and an `approval` flag.
Only `new_listing` and `match_request` imply a commitment and therefore an
approval. The plan, with its reason, is stored on the task and visible in
`GET /ai/tasks/{task_id}`.

### 3.2 State

`orchestration/state.py::AgentState` (JSON-safe): `task_id`, `task_pk`,
`thread_id`, `run_id`, `user_id`, `user_role`, `user_name`, `message`, `channel`,
`request_context`, `instructions`, `intent`, `plan`, `context_facts`,
`current_agent`, `agent_results`, `errors`, `proposal`, `approval_id`,
`approval_required`, `decision`, `orders`, `final_status`, `summary`,
`tokens_in`, `tokens_out`, `cost_usd`, `retries`, `started_at`,
`deadline_epoch`, `step_index`, `provider`.

`run_id` increments on retry so a decision on an earlier attempt cannot be
replayed into the new one.

### 3.3 Checkpoints

| Layer | Role |
|---|---|
| LangGraph checkpointer (`AGENT_CHECKPOINT_BACKEND=memory`) | Live suspend/resume cursor for `await_approval` |
| `ai_tasks.checkpoint` (`AGENT_CHECKPOINT_BACKEND=db`, default) | Durable, queryable mirror of step, plan, agent results and pending approval |

`GET /ai/tasks/{task_id}/trace` reads the durable mirror, so a run stays
explainable after a restart. The interrupt cursor itself is in-process: resuming
a task in a *different* worker replays from the mirror (see
[ROADMAP.md](ROADMAP.md)).

Lifecycle endpoints: `POST /ai/tasks/{id}/pause`, `/resume`, `/cancel`, `/retry`,
`/instructions`, `/feedback`.

---

## 4. Approval checkpoints

Policy: `platform_config["approval"]` (seeded) —

```json
{"required_for": ["order_creation", "binding_offer", "price_change"], "expiry_minutes": 1440}
```

graph-side intents: `approval_intents = ["new_listing", "match_request"]`;
`APPROVAL_REQUIRED_ROLES` in `pipeline.py` lists the roles allowed to decide.

| Field (`human_approvals`) | Purpose |
|---|---|
| `kind` | `order_creation` / `binding_offer` / `price_change` |
| `title`, `summary` | What a human reads first |
| `proposed_action` (JSON) | The exact mutation proposed (order lines, prices, parties) |
| `alternatives` (JSON) | Alternatives the agents considered |
| `required_roles` (JSON) | Who may decide |
| `status` | `pending → approved / rejected / modified / escalated / paused` |
| `modifications` (JSON) | The diff applied when the decision is `modify` |
| `decided_by`, `decided_at`, `decision_note` | Accountability |
| `expires_at` | After expiry the task stays `awaiting_approval`; nothing auto-commits |

`POST /ai/approvals/{approval_id}/decision` takes
`{"decision":"approve|reject|modify|escalate|pause","note":"…","modifications":{…}}`.
A `modify` is recorded as `modified` — never silently rewritten as `approve`.

---

## 5. Tools

Tool ids are the ones in `orchestration/state.py::AGENT_TOOLS`, implemented in
`orchestration/tools.py`. Every call is recorded as a `ToolInvocation` row
(`tool_name`, `arguments`, `result`, `status`, `duration_ms`, `error`), so an
answer can be replayed step by step.

| Tool id | Backing query / service | Writes? |
|---|---|---|
| `supply.list_farmer_stock` | the caller's listings, `quantity_kg − quantity_reserved` | no |
| `demand.open_for_crop` | `demand_requests` (open/matched) for crop + region | no |
| `market.verified_observations` | `market_price_observations` within `MARKET_DATA_MAX_AGE_HOURS` | no |
| `matching.rank_and_persist` | `services.matching` scoring | yes (`matches`) |
| `logistics.transport_estimate` | `services.geo` + configured logistics rules | no |
| `logistics.confirmed_availability` | `vehicle_availability` windows | no |
| `quality.metadata_heuristic` | listing metadata (+ image stats when a vision provider is set) | yes (`quality_assessments`) |
| `negotiation.fair_range` | verified observations → non-binding range | no |
| `risk.evaluate_flags` | listing/payment signals → alerts | yes (`risk_alerts`) |

Agents may persist a match, an assessment or an alert, and may *propose* an
order; only the approval path (`orchestration/orders.py`) commits one. Agents
never approve, pay or deliver.

---

## 6. Observability

| Table | Fields that make a run debuggable |
|---|---|
| `ai_tasks` | `task_id`, `intent`, `channel`, `status`, `plan`, `result`, `error`, `tokens_in/out`, `cost_usd`, `duration_ms`, `checkpoint`, `approval_required`/`approval_id`, `started_at`/`finished_at`, `parent_task_id` |
| `agent_executions` | `agent_name`, `step_index`, `status`, `input`, `output`, `tool_calls`, `duration_ms`, `retries`, `tokens_in/out`, `cost_usd`, `error` |
| `tool_invocations` | `tool_name`, `arguments`, `result`, `status`, `duration_ms`, `error` |
| `human_approvals` | `kind`, `status`, `required_roles`, `decided_by/at`, `decision_note`, `modifications` |

Surfaces:

* `GET /ai/tasks/{task_id}/trace` — ordered steps with inputs/outputs/tools.
* `GET /ai/tasks/{task_id}/executions` — raw execution rows.
* `GET /ai/command-centre` — running tasks, agent statuses, durations, tokens,
  costs, recent tool calls, failures, pending approvals.
* `GET /ai/agents` — the catalog in §2 plus last-run status.
* `GET /ai/health` — orchestrator, provider and checkpoint modes.
* `WS /api/v1/ws?topics=agents` — live execution events
  (`services/realtime.py`, published from `telemetry.py`).

With `LOG_JSON=true`, log lines carry `agent` and `task_id`, joining a trace with
`request_id`.

---

## 7. LLM provider abstraction

`orchestration/providers.py` (model calls; integer parsing helpers in `app/ai/llm.py`), configured by:

```python
LLM_PROVIDER   = heuristic | openai | anthropic | openai_compatible
LLM_MODEL      = "gpt-4o-mini"
LLM_API_KEY    = <empty by default>
LLM_BASE_URL   = <openai_compatible gateways>
LLM_TEMPERATURE = 0.2
LLM_TIMEOUT_SECONDS = 30
LLM_MAX_TOKENS = 1200
VISION_PROVIDER = heuristic | openai
VISION_MODEL    = "gpt-4o-mini"
```

* One interface — agents never import a vendor SDK; `detect_intent` and the
  narrative helpers call the same abstraction, and an unreachable provider falls
  back to the heuristic instead of failing the task.
* `runtime_mode["llm"]` is `live` only when provider ≠ `heuristic` **and** a key
  exists; otherwise `deterministic_fallback` (`GET /api/v1/meta`,
  `GET /ai/health`).
* The model writes prose and resolves intent; numbers still come from tool calls.
  A malformed model response falls back to the heuristic answer instead of
  failing the task.

### 7.1 Heuristic behaviour

| Agent | Deterministic path |
|---|---|
| supply | Unit-normalised arithmetic over the farmer's listings (`quantity_kg − quantity_reserved`), expiry from `expires_at` |
| demand | SQL over open/matched demand, unmet volume from `quantity_kg − quantity_fulfilled_kg` |
| market | Median/min/max of in-window observations with freshness + `is_demo` flags |
| matching | `services.matching.score_pair` (seven weighted components, blocker list) |
| logistics | haversine × 1.28 road factor, base fee + per-km-per-tonne, declared availability only |
| quality | Image statistics + declared grade/harvest date → conservative suggestion, `method="visual_estimate"` |
| negotiation | Verified observation range; refuses without observations |
| risk | Threshold rules over measurable signals (duplicates, price deviation, verification, payment anomalies) |

---

## 8. Methods and their limits

### 8.1 Price intelligence and negotiation

* Only `market_price_observations` count. Each row carries `source`,
  `observed_at`, `confidence`, `is_demo`; rows older than
  `MARKET_DATA_MAX_AGE_HOURS` (72) are reported as `stale`.
* **No price is ever invented.** With no observation in window the answer says
  so instead of estimating.
* The negotiation range is explicitly **non-binding**; a binding offer needs the
  approval gate.

### 8.2 Quality

* Produces `quality_assessments`: `grade_suggestion` (A–D), `confidence`,
  `visible_indicators`, `damage_detected`, `shelf_life_estimate_days`, `method`
  (`visual_estimate` for the heuristic, provider name when a vision model runs).
* **Limit: this is a visual estimate, not a certified inspection.** Lighting,
  camera quality, variety and hidden damage (internal rot, pest damage under the
  skin) are invisible to a phone photo. Acceptance and disputes are settled by
  people and the delivery record.

### 8.3 Risk

* Emits `risk_alerts` (`risk_type`, `score`, `level`, `signals`,
  `recommendation`, `status="open"`), deduplicated per entity.
* **Limit: a flag, never an accusation.** A high score means "look at this".
  Only a human sets `reviewed`/`dismissed`/`escalated`, and `review_note` records
  why. No automated penalty is applied.

### 8.4 Logistics

* Cost from the seeded `platform_config["logistics"]` rules (base ₦7,500,
  ₦42/km/tonne, road factor 1.28, 45-minute loading).
* Availability is claimed **only** when a `vehicle_availability` row matches the
  requested window; otherwise the answer says availability is unconfirmed.

### 8.5 Matching

* Weighted sum (crop 0.28, quantity 0.22, distance 0.18, price 0.12, quality
  0.08, timing 0.07, reliability 0.05) with hard blockers (`different crop`,
  `no unreserved stock`, `listing expired`, closed demand, …).
* Distances are road *estimates* and are labelled as such; reliability comes from
  platform history, not a credit bureau.
* With too few candidates the agent reports insufficient coverage rather than
  forcing a match.

### 8.6 Forecasting

Forecasts are not an agent of their own in this iteration: the demand agent
aggregates observed rows, and `POST /forecast/run` plus the forecasting module
produce persisted `forecasts` rows (`model_name`, `model_version`, bounds,
`confidence`, `metrics`). Early forecasts are rule-based and directional; the
recorded `metrics` are the only accuracy claim anyone may make.

---

## 9. Extending the layer

1. Add the agent name to `AGENT_NAMES` in `orchestration/state.py`, with its
   `AGENT_RESPONSIBILITIES` sentence and `AGENT_TOOLS` tuple.
2. Implement the node in `orchestration/graph.py`: read the state, call tools
   through the recorder, write `agent_results[name]`, and let the supervisor
   choose the next hop.
3. Register the tools in `orchestration/tools.py`; each must be callable through
   the recorder so a `ToolInvocation` row exists.
4. Add the intent, the intent plan and the `approval` flag; keep
   `new_listing`/`match_request` as the only commitment intents.
5. Keep write tools narrow: persist evidence (matches, assessments, alerts) or
   *propose* an order — never mutate money or stock.
6. Test the heuristic path (no network) and assert the persisted evidence:
   `AgentExecution`, `ToolInvocation`, and the row the agent wrote.

---

## Note on module layout

`app/ai/` went through a restructuring while this project was being built. The
runtime imports `app/ai/orchestration/*` (router → `orchestration.service` and
`orchestration.graph`). The older single-file modules `agents.py`, `graph.py`,
`orchestrator.py`, `observability.py`, `tools.py`, `checkpoints.py`,
`pipeline.py`, `team.py`, `toolkit.py`, `telemetry.py`, `checkpointing.py` and
`llm.py` are still present and importable. Treat `app/ai/orchestration/` as the
source of truth and the rest as transitional — see
[ROADMAP.md](ROADMAP.md#4-known-inconsistencies-to-reconcile).
