# ServiceNow AI Incident Triage Copilot

A local proof of concept that correlates an incident with service logs and resolved ticket/SOP knowledge, then prepares a human-review recommendation. It supports Ollama or OpenAI, ChromaDB, optional OpenSearch, a Streamlit review UI, and an optional authenticated ServiceNow webhook/client.

## Scope and safety

This repository currently performs **triage and dry-run only**. Approval invokes one read-only placeholder action and never runs model-generated shell commands or restarts services. It does not automatically resolve or change production incidents. The Streamlit UI can update a ServiceNow incident to resolved only after an operator explicitly attests that recovery was verified. The webhook may append internal work notes when ServiceNow credentials are configured. The ServiceNow decision endpoint and Streamlit approval UI are process-local because LangGraph uses an in-memory checkpointer; use one app process and do not treat this as durable or highly available. Production deployment needs persistent checkpoint storage, user identity/authorization, audit retention, secret management, and integration-specific testing.

## Architecture

```mermaid
flowchart LR
    Operator[Operator] --> UI[Streamlit incident workspace]
    SN[ServiceNow incident event] -->|Bearer token| API[FastAPI webhook]
    UI -->|Incident form| Graph[LangGraph workflow]
    API -->|Normalized incident| Graph

    subgraph Investigation[Automated investigation]
        Graph --> Logs[Log lookup node]
        Logs --> OS[(OpenSearch)]
        Logs -. demo fallback .-> Sample[data/sample_logs.json]
        Graph --> Retrieve[Knowledge retrieval node]
        Retrieve --> Dense[(Chroma dense search)]
        Retrieve --> BM25[BM25 lexical search]
        Dense --> Fuse[Reciprocal-rank fusion]
        BM25 --> Fuse
        Fuse --> Rerank[Cross-encoder reranker]
        Rerank --> Diagnose[LLM diagnosis]
        Logs --> Diagnose
        Diagnose -. invokes .-> Model[Ollama or OpenAI]
    end

    Diagnose --> Gate{Safety gate and confidence >= 75?}
    Gate -->|No| Escalate[Prepare L2 handoff]
    Gate -->|Yes| Pause[Interrupt for human approval]
    Pause --> Decision[Human approval UI or API]
    Decision -->|Approve| DryRun[Read-only dry run]
    Decision -->|Reject| Escalate
    DryRun -->|Streamlit| Outcome[Operator chooses outcome]
    Escalate -->|Streamlit| Outcome
    DryRun -->|Webhook| Notes[Append result work notes]
    Escalate -->|Webhook| Notes
    Outcome -->|Verified recovery| Resolve[Resolve incident]
    Outcome -->|Route to suggested team| Handoff[Escalate to L2]
    Resolve -->|Optional configured integration| SN
    Handoff -->|Optional notes and group mapping| SN
    API -->|Decision endpoint resumes thread| Decision
    Notes --> SN

    Graph -. optional spans and metrics .-> Observe[LangSmith or Phoenix]
```

The workflow has two entry points: an operator submits an incident in Streamlit, or ServiceNow sends an authenticated event to FastAPI. Both use the same LangGraph investigation. OpenSearch is optional; demo mode reads the sample log file. The RAG path combines Chroma semantic candidates with BM25 lexical matches, merges ranks, and reranks the shortlist with the configured cross-encoder.

## End-to-end workflow

### 1. Prepare data and services

1. Install requirements, copy `.env.example` to `.env`, and configure Ollama or OpenAI.
2. Start Ollama and pull the configured chat and embedding models, or configure the OpenAI API key.
3. Put approved Markdown runbooks under `data/sops/`. Keep raw ticket exports out of Git.
4. Run the scrubber and ingest the sanitized ticket export and SOPs into the configured Chroma collection:

   ```powershell
   python -m rag.scrub_pii
   python -m rag.ingest
   ```

5. Optionally start OpenSearch and set its endpoint, index, credentials, and trusted CA settings. Without it, the app uses `data/sample_logs.json`.

### 2. Submit an incident

- **Streamlit path:** enter incident number, service/CI, summary, and details in the left panel, then select **Run incident triage**.
- **ServiceNow path:** run the FastAPI app, configure a random `SERVICENOW_WEBHOOK_TOKEN`, and POST a payload with `record.number`, `record.cmdb_ci`, `record.short_description`, `record.description`, and optionally `record.opened_at` to `/webhooks/servicenow`. Include `Authorization: Bearer <token>`.

FastAPI validates the bearer token and required fields, normalizes the payload, and starts the same LangGraph workflow used by the UI. It returns a `thread_id`, a confidence score, and whether a human decision is pending.

### 3. Gather evidence and build the diagnosis

1. The log node queries recent WARN/ERROR/FATAL events for the service and masks common PII before the events reach the model. The incident timestamp is used when supplied.
2. The retrieval node searches resolved tickets and SOP chunks through Chroma dense similarity and BM25. Reciprocal-rank fusion combines the candidate rankings; the cross-encoder reranks the shortlist.
3. The diagnosis node passes the incident, scrubbed logs, and retrieved evidence to the configured LLM. It returns a probable cause, suggested next action, confidence score, and target L2 team.
4. The safety/confidence router sends unsafe or below-threshold results to an L2 handoff. Safe results at or above 75% pause at the LangGraph human approval checkpoint.

The UI shows the original incident, evidence, model recommendation, safety gate, confidence, suggested group, and available latency/token data in separate tabs.

### 4. Review and choose the outcome

- At the approval checkpoint, **Approve read-only dry run** runs the registered diagnostic placeholder. It does not execute the model recommendation or modify production infrastructure. **Reject dry run** prepares an L2 handoff.
- After triage, an operator can choose **Resolve incident** only after checking the service-health attestation box. If ServiceNow is configured, this updates the incident state and close notes using `SERVICENOW_RESOLVED_STATE`.
- **Escalate to the suggested team** records the handoff. ServiceNow work notes are appended when configured; the assignment group is changed only when `SERVICENOW_GROUP_SYS_IDS` contains that team's sys_id.
- Without ServiceNow credentials, these outcome choices are recorded in the local UI state only.

For API approvals, resume the in-memory checkpoint with `POST /incidents/{thread_id}/decision?approved=true` and the same bearer token. Setting `approved=false` rejects the dry run and returns the incident to the L2 handoff path. The API decision endpoint does not expose the UI's resolve/escalate outcome controls.

### 5. Evaluate and observe

Run `python -m evals.evaluate_rag` to generate RAGAS faithfulness, context precision, and answer relevancy values from the labeled evaluation cases. The script saves detailed case results and refreshes the README score table. Set `OBSERVABILITY_PROVIDER` to `phoenix` or `langsmith` to capture workflow/model traces; the UI also displays per-node latency and provider-reported token counts.

## Setup (Windows PowerShell)

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Install and start Ollama separately, then pull the model and embedding model configured in `.env`. OpenAI is also supported by setting `LLM_PROVIDER=openai` and `OPENAI_API_KEY`.

## Prepare local knowledge

Provide an authorized, PII-scrubbed ServiceNow export at `data/servicenow_incidents.xlsx` before ingestion; this local data file is intentionally excluded from Git. Optional SOPs go in `data/sops/`. Ingestion replaces the local project collection by default; use `python -m rag.ingest --append` to preserve existing records and upsert the supplied files.

```powershell
python -m rag.scrub_pii
python -m rag.ingest
```

PII scrubbing is defense in depth; verify your organization's data handling requirements before sending incident data to a hosted model.

## Run the UI and webhook

```powershell
streamlit run app/ui.py
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

For the API, set a long random `SERVICENOW_WEBHOOK_TOKEN`. Send an `Authorization: Bearer <token>` header and a JSON body containing `record.number`, `record.cmdb_ci`, `record.short_description`, `record.description`, and optionally `record.opened_at`. `POST /webhooks/servicenow` returns the `thread_id` and whether approval is needed. For an approval checkpoint, call `POST /incidents/{thread_id}/decision?approved=true` with the same authorization header. Work notes are appended only when ServiceNow URL and credentials are configured.

The UI offers **Resolve incident** and **Escalate to the suggested team** after triage. Resolution requires an operator to attest that service recovery was verified; with ServiceNow configured it updates the incident state and close notes. Set `SERVICENOW_RESOLVED_STATE` to the resolved state value used by your instance. Escalation appends work notes and changes the assignment group only when `SERVICENOW_GROUP_SYS_IDS` maps the suggested team name to that group's sys_id, for example `{"L2-App-Support":"<your-group-sys_id>"}`. Without a mapping, it reports that the escalation was noted but the assignment was not changed.

Local demo mode can read a locally supplied `data/sample_logs.json`, which is intentionally excluded from Git. Without that file, configure OpenSearch or triage proceeds with an empty-log result. To start the optional local OpenSearch node:

```powershell
docker compose up -d opensearch
```

The Compose node disables its security plugin and is intended only for isolated local development. Do not expose it to an untrusted network. Configure `OPENSEARCH_ENABLED=true`, host `http://localhost:9200`, and a compatible index mapping before use. The query expects exact service values in `service.keyword`, levels in `level.keyword`, and `@timestamp` dates.

## Quantitative RAG evaluation

After installing the full `requirements.txt` and ingesting the collection, run:

```powershell
python -m evals.evaluate_rag
```

The script runs the hybrid retriever and response generator on labeled incident cases, then uses RAGAS to score faithfulness, context precision, and answer relevancy. It writes case-level results to `evals/latest_report.json` and updates the score table below. The evaluator uses the configured LLM and embedding provider, so OpenAI evaluation can incur API charges; Ollama runs locally. The current labeled set is small and should be expanded before presenting the scores as representative.

### Latest RAGAS results

Run `python -m evals.evaluate_rag` to replace this table with fresh measured values from the configured evaluator. Scores depend on the local index, model, and provider configuration.

<!-- RAGAS_RESULTS_START -->
| Faithfulness | Context precision | Answer relevancy | Cases | Evaluator model |
|---:|---:|---:|---:|---|
| 0.167 | 0.958 | 0.000 | 2 | `qwen2.5:3b` |
<!-- RAGAS_RESULTS_END -->

These are the first-run results for two labeled cases, not a production benchmark. The 3B local evaluator marked both answer-relevancy scores noncommittal, yielding 0.000; use a stronger evaluator and a larger reviewed case set before making a reliability claim. To reproduce this exact local setup in PowerShell:

```powershell
$env:OLLAMA_LLM_MODEL = "qwen2.5:3b"
$env:OLLAMA_EMBED_MODEL = "nomic-embed-text:latest"
python -m evals.evaluate_rag
```

## Agent observability

Set `OBSERVABILITY_PROVIDER=phoenix` or `langsmith` in `.env`. Traces include workflow/model spans and stage latency; token counts are also shown in the Streamlit results when the provider returns usage metadata. Prompt and response content is hidden from both trace backends by default; keep this behavior for incident data.

For local Phoenix, start its optional Compose profile and open `http://localhost:6006`:

```powershell
docker compose --profile observability up -d phoenix
```

For LangSmith, set `LANGSMITH_API_KEY` and `LANGSMITH_PROJECT`. For Phoenix, set `PHOENIX_COLLECTOR_ENDPOINT` and optionally `PHOENIX_API_KEY`. With `OBSERVABILITY_PROVIDER=none`, no external tracing is started. Tool/model durations are recorded as spans; total pipeline latency is the sum of node durations.

## Hybrid retrieval and reranking

Incident retrieval now combines Chroma dense similarity with BM25 lexical ranking using reciprocal-rank fusion, then reranks the candidate pool with the local `sentence-transformers` cross-encoder configured by `RERANKER_MODEL`. BM25 tokenization preserves error signatures such as `ORA-12154` and `HTTP 502`. The model downloads on first use and requires network access for that initial download unless it is already cached. Set `RERANKER_ENABLED=false` to use dense + BM25 fusion without the cross-encoder.

## Configuration reference

Copy `.env.example` to `.env`; never commit real credentials. `.gitignore` excludes `.env`, raw Excel exports, local vector data, and evaluation output. OpenSearch TLS certificate verification stays enabled; provide `OPENSEARCH_CA_CERTS` when using a private CA. ServiceNow must use HTTPS.

## Next production steps

- Replace process-local memory with a persistent LangGraph checkpointer and idempotent event storage.
- Put the webhook behind network controls and validate ServiceNow event signatures/allowlisted source instances.
- Add user authentication and per-incident authorization to the approval UI/API.
- Add a real remediation integration only for typed, explicitly allowlisted operations with independent policy checks, audit trail, rollback, and post-action verification.
- Add representative relevance labels and model-answer evaluations; instrument latency, failures, token use, and end-to-end incident outcomes.
- Validate PII handling and retention with the data owner; redact all log and document fields before external model calls.
