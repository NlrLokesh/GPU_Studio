# Security, Privacy & `$0.00` Guardrail Policy

Virtual GPU Studio is engineered around **hard, fail-closed security, privacy, and zero-spend invariants**. Every guardrail is enforced at multiple layers (database schema, 7-stage policy engine, provider adapters, MCP server, and UI).

---

## 1. Two-Bucket Isolation & Spend Protection (`$0.00` Mandate)

1. **`STRICT_NO_CARD_MODE = true` by Default:**
   - Only **Bucket 1 (Zero-Card)** providers (`local_cpu`, `local_cas`, `b2_private`, `workers_ai`, `groq_free`, `gemini_free`, `kaggle`, `colab`, `hf_zerogpu`) can ever be routed while `STRICT_NO_CARD_MODE=true`.
   - **Bucket 2 (Card-Verified)** providers (`modal`, `cloudflare_r2`) require **both** `strict_no_card_mode = false` **and** `portal_spend_limit_confirmed = true` before settings enablement (`PATCH /v1/providers/{id}/settings`) or routing succeeds.
2. **Hard Software Cutoffs & Zero-Retry Billing Breakers:**
   - **Modal Starter:** Metered across `wall_seconds + cold_start_seconds + keep_warm_seconds` with a **`1.15x` safety cushion**. Reaching **`$27.00`** immediately locks Modal into `SOFT_CAP_LOCKED`, fires a `CRITICAL` alert, executes **0 retries**, and fails over automatically. Region pinning and Modal Model APIs are hard-rejected.
   - **Cloudflare R2:** Enforces **`8.5 GiB` storage**, **`800,000` Class A ops**, and **`8,000,000` Class B ops** pre-call cutoffs. Any `*.r2.dev` public URL is hard-rejected (`R2_PUBLIC_DEV_URL_FORBIDDEN`).
   - **Backblaze B2 Private:** Enforces **`8.5 GiB` storage** and **`20.0 GiB/mo` egress** cutoffs. Public buckets/ACLs are hard-rejected (`B2_PUBLIC_BUCKET_FORBIDDEN`).
   - **HTTP `402` / Daily Exhaustion `429`:** Immediately trips `EXHAUSTED_STOPPED` with **strictly 0 retries** and fails over to the next healthy provider.
   - **`SERVICE_DISCONTINUED_HALTED` & Beam Cloud Quarantine:** Never auto-resets even after cooldown or billing period rollover; requires explicit `founder_confirmed=true`. **Beam Cloud (`beam`)** is permanently locked as `PAID_GATED_DISABLED` (`409` on enable/reset) due to its `$20/mo` paid baseline.
3. **Production Chaos Gate:**
   - When `STUDIO_ENV=production`, all `/v1/chaos/*` fault-injection routes return HTTP `403` (`CHAOS_DISABLED_IN_PRODUCTION`) and write an `audit_logs` record (`CHAOS_BLOCKED_IN_PRODUCTION`).

---

## 2. Privacy Classification Matrix (`PRIVATE_SENSITIVE` Enforcement)

| Provider | `PRIVATE_SENSITIVE` Allowed? | Policy Basis |
|---|---|---|
| `local_cpu` / `local_cas` | **YES** | 100% air-gapped local Windows 11 execution & storage. |
| `workers_ai` | **YES** | Direct Cloudflare REST API ONLY (`gateway.ai.cloudflare.com` is hard-blocked) -> Zero Data Retention & No Training. |
| `groq_free` | **YES** | No training on customer data (note: up to 30-day abuse/reliability logging). |
| `modal` / `b2_private` / `cloudflare_r2` | **YES** *(when unlocked)* | Private S3 presigned URLs & isolated ephemeral workers only. |
| `gemini_free` | **NO — HARD-BLOCKED** | Outside EEA/UK/CH, Google may use Gemini Free inputs/outputs for model training and human review. Rejected at **both** `PolicyEngine` Stage 4 and the first line of `GeminiFreeAdapter.execute()` (zero bytes sent). |
| `hf_zerogpu` | **NO — HARD-BLOCKED** | Optional public Gradio Space demo/viewer only. |

---

## 3. Commercial & Terms-of-Service Compliance Locks

- **`COMMERCIAL` Jobs Blocked from Kaggle:** Setting `commercial_flag=true` is hard-rejected on `kaggle` at both `PolicyEngine` Stage 4 and `KaggleBatchAdapter.execute()` (`COMMERCIAL_POLICY_BLOCKED` + `audit_logs` + `SECURITY_POLICY` alert).
- **HF ZeroGPU Demo-Only Lock:** `hf_zerogpu` is hard-blocked from `/v1/fanout` (`HF_ZEROGPU_BATCH_FORBIDDEN`), automated batch scheduling, `commercial_flag=true`, and `PRIVATE_SENSITIVE`.
- **Static Reverse-Tunnel Ban (`tunnel_scanner.py`):** Every Lane B payload, generated Kaggle script, and generated Colab `.ipynb` notebook cell is statically scanned and rejected (`TUNNEL_BANNED`) if it references `ngrok`, `pyngrok`, `cloudflared`, `trycloudflare.com`, `localtunnel`, `lt --port`, `bore local/server`, `bore.pub`, `bore-cli`, reverse SSH (`ssh -R` / subprocess list variants), `autossh`, `serveo.net`, or `localhost.run`.
- **Official CLIs / No Scraping:** Kaggle uses `kaggle kernels push/status/output` via `asyncio.create_subprocess_exec(..., shell=False)` with a configurable 15-minute `QUEUED` watchdog. Colab uses official `googlecolab/colab-mcp` (`uvx`) or parameterized nbformat v4.5 `.ipynb` export with zero headless browser scraping.

---

## 4. Credential Hygiene & Secret Management

- **Storage:** Provider tokens are loaded via **Windows Credential Manager (`keyring`)** first, with local `.env` fallback (`.gitignore`'d).
- **Zero Plaintext in SQLite or Logs:**
  - `project_api_keys` stores **SHA-256 hex digests only** (`key_hash`); raw `gstudio_...` keys are displayed once at creation and never persisted.
  - `gemini_free` passes `GEMINI_API_KEY` solely via the `x-goog-api-key` header (never in URL query strings).
  - `gpu_poll_job` in `mcp_server/studio_gpu_mcp.py` recursively redacts sensitive keys (`api_key`, `token`, `secret`, `password`, `authorization`, `x-api-key`, `access_key`, `private_key`) and inline `Bearer`/`Basic` credentials.
  - `audit_logs` redacts raw Discord webhook URLs unless stored as `env:VAR_NAME`.
- **Loopback & Auth Boundaries:**
  - FastAPI binds to `127.0.0.1:8787` with strict loopback CORS (`http://localhost:5173`, `http://127.0.0.1:5173` — zero wildcards).
  - MCP primary transport uses `stdio` with **zero `stdout` logging** (all logs go strictly to `stderr`). Optional Streamable HTTP refuses any non-loopback host (`127.0.0.1`/`localhost`/`::1` only) and requires Bearer auth checked with `hmac.compare_digest`.
- **Repository Hygiene:** `.gitignore`, `.pre-commit-config.yaml`, and `.github/workflows/ci.yml` enforce `gitleaks`, `detect-secrets`, `check-added-large-files` (`>1 MB`), and zero tracked `.env`, `*.db*`, `*.vault.enc`, `kaggle.json`, `credentials.json`, or `token.json` files.

---

## 5. Emergency Freeze Kill Switch Protocol

Engage the global kill switch at any time via:
- **Studio UI Header:** Click the red **"EMERGENCY FREEZE ALL CLOUD GPUS"** button.
- **Antigravity MCP:** Call `gpu_emergency_stop(scope="global", reason="...")`.
- **REST API:** `POST http://127.0.0.1:8787/v1/settings/kill-switch` with `{"engaged": true, "reason": "..."}`.

Effect: Immediately halts all outbound cloud GPU/API dispatches (`BLOCKED_KILL_SWITCH` for cloud-only jobs, air-gapped `local_cpu` fallback only if explicitly allowed), displays an **un-dismissable** crimson Top Status Banner across every UI page, broadcasts `KILL_SWITCH_CHANGED` over `/ws/telemetry`, fires an `EMERGENCY` alert, and records an immutable `audit_logs` entry.
