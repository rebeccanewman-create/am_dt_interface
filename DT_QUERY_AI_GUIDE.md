# AI Query Backend Guide

The upgraded query feature separates the public/static Three.js webpage from a
private Python service:

```text
GitHub Pages / Live Server
        |
        | question + viewer context
        v
Private FastAPI backend
        |
        | validated read-only tools
        +----> manifest / reports
        +----> melt-pool CSV
        +----> XYPT CSV
        +----> XCT CSV
        |
        | NIST API key stays here
        v
NIST private LLM
```

The model cannot browse the filesystem, write files, or execute generated
Python. It can only call the tools defined in `backend/dt_tools.py`.

## 1. Make a Git checkpoint

From the interface repository:

```powershell
git add .
git commit -m "Checkpoint before AI query backend"
git tag pre-ai-query-backend
```

## 2. Install the backend dependencies

```powershell
cd "C:\Users\rpn\OneDrive - NIST\dt_project\interface"
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

## 3. Configure the private LLM

Copy the example:

```powershell
Copy-Item .env.example .env
```

Open `.env` in VS Code and set:

```text
DT_PACKAGE_DIR=<absolute path to newest registered package>
NIST_LLM_API_KEY=<private key>
NIST_LLM_BASE_URL=<approved base URL>
NIST_LLM_MODEL=<approved model/deployment>
```

Do not paste the key into JavaScript. Do not commit `.env`.

If the NIST gateway uses an `api-key` header:

```text
NIST_LLM_API_KEY_HEADER=api-key
NIST_LLM_API_KEY_PREFIX=
```

If its API is not compatible with `/chat/completions`, request a redacted
example request/response from the NIST service owner. Only
`backend/llm_client.py` should need an adapter.

## 4. Start the query backend

Use the exact newest package path:

```powershell
.\scripts\run_dt_query_backend.ps1 `
  -Package "C:\Users\rpn\OneDrive - NIST\dt_project\viewer_test\viewer_dt_package_xypt_sampled"
```

Keep this terminal open. Check:

```text
http://127.0.0.1:8001/health
```

Interactive API documentation is available at:

```text
http://127.0.0.1:8001/docs
```

## 5. Open the interface

Use VS Code Live Server or:

```powershell
.\.venv\Scripts\python.exe -m http.server 8000
```

Load the same package folder in the webpage. In **Ask the Digital Twin**, the
backend URL should be:

```text
http://127.0.0.1:8001
```

Click **Connect** if the status is not already green.

## Tool coverage

The assistant can:

- report package contents, validation, provenance, and coordinate systems;
- explain metric meanings and limitations;
- summarize one part or layer across melt-pool, XYPT, and XCT data;
- calculate averages, medians, ranges, counts, and standard deviations;
- compare parts or rank layers using a named signal;
- calculate layer-level relationships across datasets;
- explain XCT datum registration and point-classification results;
- answer general AM questions using the approved model.

It cannot honestly infer:

- calibrated melt-pool temperature from image intensity;
- confirmed porosity from candidate points alone;
- causal relationships from correlation;
- tensile strength or failure without labels and a validated model;
- registration accuracy without independent residual/fiducial evidence.

## Offline behavior

If the backend is running without an API key, deterministic tools still answer
common package, part, layer, comparison, and registration questions. General
questions and broad multi-step reasoning require the LLM.

## Production/security note

The default backend is intended for a local or NIST-internal demonstration. Do
not expose it publicly without approved authentication, rate limiting, logging,
TLS, and NIST security review. GitHub Pages may call a NIST-hosted backend only
if that backend is intentionally reachable and its CORS policy allows the
GitHub Pages origin.
