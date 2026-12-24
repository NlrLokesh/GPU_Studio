# Virtual GPU Studio & Compute Gateway (`$0.00` Free-Tier Only)

A **100% Free-Tier-Only (`$0.00` spent)** unified **Virtual GPU Control Plane, Dark Glass Telemetry Studio UI, Typed Python/TypeScript SDKs, and Native Antigravity MCP Server** engineered for Windows 11 laptops (`i5-1235U / 16 GB RAM / Iris Xe`).

Instead of paying for idle GPU instances, Virtual GPU Studio pools legitimate free GPU/AI tiers (one account per provider across distinct providers) behind **one local FastAPI Control Plane (`127.0.0.1:8787`)** with hard software spend/quota cutoffs, strict privacy & commercial compliance locks, automatic zero-retry failover on billing errors, real-time WebSocket alerts, and an Antigravity MCP bridge that treats cloud GPUs strictly as **Hands, never as Brain**.

---

## Architecture Overview

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ Antigravity IDE (Brain)  ──stdio──▶  mcp_server/studio_gpu_mcp.py (6 tools)│
│ Projects (Python / TS SDKs) ──HTTP──▶  127.0.0.1:8787 (FastAPI Control)    │
│ Dark Telemetry UI (:5173)   ──WS────▶  /ws/telemetry (Live Event Bus)      │
└───────────────────────────────┬────────────────────────────────────────────┘
                                │
         ┌──────────────────────┴──────────────────────┐
         ▼                                             ▼
┌──────────────────────────────┐      ┌──────────────────────────────────────┐
│ 7-Stage Policy & 7-State FSM │      │ SQLite WAL Ledger (13 Tables)        │
│ • Kill Switch & Bucket Gates │      │ • 1.15x Precision GPU-Second Ledger  │
│ • Commercial & Privacy Locks │      │ • Append-Only cost_ledger & audits   │
│ • Static Tunnel-Ban Scanner  │      │ • SHA-256-Only Project API Keys      │
└──────────────┬───────────────┘      └──────────────────────────────────────┘
               │
   ┌───────────┴────────────────────────────┬────────────────────────────────┐
   ▼                                        ▼                                ▼
Bucket 1 — Zero-Card (Default)     Bucket 2 — Card-Verified         Private ArtifactStore
• Local CPU + Blender 5.3.0        (Locked behind STRICT_NO_CARD)   • local_cas (SHA-256)
• Cloudflare Workers AI (ZDR)      • Modal Starter ($27/$30 cap)    • b2_private (8.5 GiB)
• Groq Free (live x-ratelimit)     • Cloudflare R2 (8.5 GiB cap)    • cloudflare_r2 (8.5 GiB)
• Gemini Free (PUBLIC only)        • Beam Cloud (PAID_GATED lock)     [No *.r2.dev URLs!]
• Kaggle CLI (NON-COMMERCIAL)
• Colab (colab-mcp / .ipynb)
• HF ZeroGPU (DEMO_ONLY viewer)
```

---

## Honest Speed Labeling: `SINGLE_FASTEST` vs `PARALLEL_FANOUT`

Virtual GPU Studio **never claims multiple clouds fuse VRAM for a single tiny request**. Every API response, MCP tool, and UI card explicitly distinguishes:

| Mode | What It Does | Example |
|---|---|---|
| **`SINGLE_FASTEST`** | Routes one synchronous inference request to the single fastest eligible healthy provider, with automatic failover if a breaker trips. | 1 Telugu Voice Studio TTS inference or 1 fast LLM/vision check. |
| **`PARALLEL_FANOUT`** | Splits multi-item / multi-frame workloads concurrently across multiple healthy providers respecting per-provider concurrency semaphores, mid-batch zero-retry failover, and ordered SHA-256 manifest merging. | Rendering 60 Blender 5.3.0 frames concurrently across Modal + Local CPU. |

---

## Verified 2026 Security Bucket Matrix

### Bucket 1 — Strictly `$0.00` Zero-Card Providers *(Active by default when `STRICT_NO_CARD_MODE=true`)*

| Provider | Lane | Free Quota & Software Cutoff | Privacy & Commercial Policy |
|---|---|---|---|
| `local_cpu` | Lane A Sync | Unlimited local Windows 11 CPU + Blender 5.3.0 (`-- --cycles-device CPU`) | 100% air-gapped local (`PRIVATE_SENSITIVE` + `COMMERCIAL` OK) |
| `local_cas` | ArtifactStore | Local SHA-256 deduplicated disk vault + HMAC signed loopback URLs | 100% local private |
| `b2_private` | ArtifactStore | Backblaze B2 **Private** S3 (`8.5 / 10 GiB` storage, `20 / 30 GiB/mo` egress). Public buckets require a card and are **hard-blocked**. | Private presigned URLs only |
| `workers_ai` | Lane A Sync | Cloudflare Workers AI (`9,000 / 10,000` neurons/day, resets `00:00 UTC`). Direct REST API only (never AI Gateway). | **ZDR + No Training** (`PRIVATE_SENSITIVE` + `COMMERCIAL` OK) |
| `groq_free` | Lane A Sync | Groq Free Developer Tier — live `x-ratelimit-*` headers synced with `[LIVE PROVIDER API]` badge. RPM `429` -> `WARMING`; daily RPD `429` -> `EXHAUSTED_STOPPED`. | No training (`COMMERCIAL` + `PRIVATE_SENSITIVE` OK) |
| `gemini_free` | Lane A Sync | Google AI Studio Free (`1,350 / 1,500` RPD), key sent strictly in `x-goog-api-key` header. | **`PRIVATE_SENSITIVE` HARD-BLOCKED** (non-EEA inputs may be used for training/review) |
| `kaggle` | Lane B Async | Official `kaggle kernels push/status/output` (`27 / 30` hrs rolling 7d, `T4 x2`, 12h session cap, 15-min `QUEUED` watchdog). | **`COMMERCIAL` HARD-BLOCKED**; reverse tunnels statically banned |
| `colab` | Lane B Async | Official `googlecolab/colab-mcp` (`uvx`) bridge OR parameterized nbformat v4.5 `.ipynb` exporter with Drive/B2/R2 checkpointing. | Zero headless scraping; reverse tunnels & embedded secrets banned |
| `hf_zerogpu` | Demo Only | `4.5 / 5.0` GPU-min/day rolling 24h (RTX Pro 6000 Blackwell `large` 48 GB / `xlarge` 96 GB, PyTorch >=2.7.1 `sm_120`). | **Optional Viewer Only** — hard-blocked from `/v1/fanout`, commercial, & private jobs |

### Bucket 2 — Card-Verified Free Tiers *(Locked until `STRICT_NO_CARD_MODE=false` AND `portal_spend_limit_confirmed=true`)*

| Provider | Free Tier & Verified Caps | Mandatory Safety Guardrails |
|---|---|---|
| `modal` | Modal Starter (`$0/mo` + `$30/mo` compute credits for **Functions & Sandboxes ONLY**, never Model APIs). | `1.15x` precision GPU-second ledger (`wall + cold_start + keep_warm`), **`$27.00` hard software cutoff** -> `SOFT_CAP_LOCKED`, **region pinning forbidden** (avoids `1.15x–1.75x` multipliers). |
| `cloudflare_r2` | Cloudflare R2 (`10 GiB-mo`, `1M` Class A, `10M` Class B, `$0` egress). **Requires a payment card on file**; overages auto-bill. | Local hard caps at **`8.5 GiB` / `800k Class A` / `8M Class B`** + TTL auto-pruner. **`*.r2.dev` public URLs strictly forbidden** — private S3 presigned URLs only. |
| `beam` | **QUARANTINED (`PAID_GATED_DISABLED`)** — Beam shifted Developer plans to a `$20/mo` paid baseline. | Permanently locked in DB, policy, API (`409`), and adapter unless explicitly verified `$0/mo` at `https://app.beam.cloud` -> `Settings -> Credits`. |

### Sunset Watchlist (`SUNSET_WATCHLIST` — Display Only, Never Routed)
- **Amazon SageMaker Studio Lab** (closed to new signups)
- **Lightning AI Free** (free GPU credits phased out; 4-CPU Studio 4h rolling only)
- **Paperspace Gradient Free** (severe queue starvation, public notebooks only, legacy GPUs)

---

## Mandatory Portal `$0` Spend Limit Checklist (Before Unlocking Bucket 2)

Do **not** disable `STRICT_NO_CARD_MODE` until you complete these portal safeguards:

1. **Modal Starter (`https://modal.com/settings`):**
   - Open **Workspace Billing -> Budgets & Spend Limits**.
   - Set **Workspace Budget** to **`$28.00`** (alerts before the `$30.00` free credit runs out).
   - Set **Net Spend Limit (overage above free credits)** to **`$0.00`**.
   - Never invoke Modal Model APIs (excluded from Starter compute credits) and never pin regions.
   - Check **"Portal `$0` Spend Limit Confirmed"** in Studio UI Page 2 (**Provider Radar**) before enabling `modal`.
2. **Cloudflare R2 (`https://dash.cloudflare.com`):**
   - Keep **Public Development URL (`*.r2.dev`) DISABLED** on your bucket.
   - Use private S3 endpoint `https://<account_id>.r2.cloudflarestorage.com` with presigned URLs only.
   - Verify Virtual GPU Studio's automatic caps (`8.5 GiB` / `800k Class A` / `8M Class B`) and run TTL pruning regularly.
   - Check **"Portal `$0` Spend Limit Confirmed"** in Studio UI Page 2 before enabling `cloudflare_r2`.

---

## Windows 11 Quickstart

### Prerequisites
- Windows 11 (64-bit)
- [`uv`](https://docs.astral.sh/uv/) (`uv` + `uvx` installed)
- Node.js `>= 20` (tested on Node `24.19.0`) & `npm`
- Optional: Blender `5.3.0` (auto-detected from `PATH` or `C:\Program Files\Blender Foundation\Blender 5.3\blender.exe`)

### 1. Clone & Bootstrap Python 3.12 `.venv` + Frontend

```powershell
git clone https://github.com/NlrLokesh/GPU_Studio.git
cd GPU_Studio
Copy-Item .env.example .env

# Create isolated Python 3.12 virtual environment via uv
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r backend\requirements.txt -r backend\requirements-dev.txt

# Install frontend & TypeScript SDK dependencies
npm --prefix sdk/ts install
npm --prefix frontend install
```

### 2. Store Provider Credentials Safely (Zero Plaintext in Repo)
Store tokens in **Windows Credential Manager** via `keyring` (service name `gpu-studio-control-plane`), or put them in your gitignored local `.env`:

```powershell
.venv\Scripts\python.exe -c "import keyring; keyring.set_password('gpu-studio-control-plane', 'GROQ_API_KEY', 'YOUR_KEY')"
```

### 3. Launch Control Plane + Dark Telemetry Studio UI

```powershell
.\scripts\start_studio.ps1
```

- **FastAPI Control Plane:** `http://127.0.0.1:8787` (`GET /v1/health`, `WS /ws/telemetry`)
- **Dark Telemetry Studio UI:** `http://127.0.0.1:5173` (Vite proxies `/v1` and `/ws/telemetry` to `127.0.0.1:8787`)

---

## Antigravity MCP Connector Setup

Open **Page 7 (Antigravity MCP Setup)** in the Studio UI — or call `GET http://127.0.0.1:8787/v1/mcp/config` — to copy your resolved `mcp_config.json` and run a live loopback `stdio` handshake self-test (`POST /v1/mcp/self-test`):

```json
{
  "mcpServers": {
    "virtual-gpu-studio": {
      "command": "<REPO_ROOT>\\.venv\\Scripts\\python.exe",
      "args": ["<REPO_ROOT>\\mcp_server\\studio_gpu_mcp.py"],
      "env": {
        "GPU_STUDIO_URL": "http://127.0.0.1:8787",
        "GPU_STUDIO_API_KEY": "${GPU_STUDIO_API_KEY}"
      }
    }
  }
}
```

Exposed MCP tools (**Hands only — never Brain**):
1. `gpu_get_cluster_status`
2. `gpu_run_inference`
3. `gpu_fanout_batch` *(preview confirmation gate when `shards > 10` or `estimated_usd_equiv > $1.00`)*
4. `gpu_submit_training` *(Lane B Kaggle/Colab with static tunnel-ban scanner)*
5. `gpu_poll_job` *(recursive secret redaction)*
6. `gpu_emergency_stop` *(instant provider trip or global Emergency Freeze)*

---

## 5-Line Project SDK Examples

### 1. Telugu Voice Studio (`sdk/examples/telugu_voice_example.py`)
```python
from gpu_studio_sdk import GpuStudioClient

with GpuStudioClient(base_url="http://127.0.0.1:8787") as client:
    job = client.run_inference(
        project_id="telugu-voice-studio", task_type="TTS_INFER",
        privacy_level="PRIVATE_SENSITIVE", payload={"text": "Namaskaram!", "voice": "te-IN-female"},
    )
    print(job.status, job.selected_provider_id, job.result)
```

### 2. 3D Blender 5.3.0 Parallel Frame Fan-Out (`sdk/examples/blender_fanout_example.py`)
```python
from gpu_studio_sdk import GpuStudioClient

with GpuStudioClient(base_url="http://127.0.0.1:8787") as client:
    batch = client.fanout_batch(
        project_id="3d-blender-studio", task_type="BLENDER_RENDER",
        shards=[{"frame": f, "scene_path": "scene.blend"} for f in range(1, 5)], confirmed=True,
    )
    print(batch.status, batch.provider_shard_counts, len(batch.frame_manifest))
```

### 3. Wave Back (`sdk/examples/waveback_example.ts`)
```ts
import { GpuStudioClient } from "../ts/src/index.ts";

const client = new GpuStudioClient({ baseUrl: "http://127.0.0.1:8787" });
const job = await client.runInference({
  projectId: "wave-back", taskType: "LLM_FAST", privacyLevel: "INTERNAL", payload: { prompt: "Summarize." },
});
console.log(job.status, job.selected_provider_id);
```

---

## Verification Commands

```powershell
# Backend, Chaos, Integration, MCP Handshake & Python SDK tests
$env:STUDIO_DISABLE_OS_TOAST = "1"
.venv\Scripts\python.exe -m ruff check backend mcp_server sdk/python sdk/examples
.venv\Scripts\python.exe -m pytest backend/tests/unit backend/tests/chaos backend/tests/integration mcp_server/test_mcp_handshake.py sdk/python/tests -q

# Zero-dependency TypeScript SDK
npm --prefix sdk/ts run typecheck
npm --prefix sdk/ts test

# Dark Telemetry Studio UI
npm --prefix frontend run typecheck
npm --prefix frontend test
npm --prefix frontend run build
```
