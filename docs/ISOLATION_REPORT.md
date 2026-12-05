# O3 V2 isolation and local verification

**6 December 2026 Â· GENISYS 2027 Â· Problem Statement 06, Sentinel**

The independent repository is at `C:\Users\Dell\Documents\O3-V2`, beside the V1 checkout. The local presentation console and API share port **8027**. The Next.js development console uses **3027**. Both listeners bind to IPv4 loopback. The presentation database starts paused at seed **2027**, tick zero, with zero incidents. Rehearsals use separate disposable databases.

## Source and deployment provenance

- **V1 release checkout.** `C:\Users\Dell\Documents\O3`, branch `codex/o3-deploy`, commit `c60d1c36036f8fd500e421c2cda452289ca548be`. Clean status. The local `origin/codex/o3-deploy` ref agreed. The sanitized origin identifies the GitHub repository `adarshmaurya700/o3`.
- **Source chosen for V2.** `D:\O3-analyst-workflow` is a clean linked V1 worktree at `0f86d078293e023b8ecc239047f3bbdb849091aa` on `codex/o3-analyst-workflow`. It is one direct commit beyond the release checkout. Its cases, named analyst/lead roles and approval gates are relevant to Round 1. Both its standard simulation path and its analyst path passed in V2.
- **V1 deployment evidence.** V1's Dockerfile builds a static Next.js frontend and serves it through one FastAPI/Uvicorn worker. The checked-in release guide describes Railway, a persistent SQLite volume under `/var/data`, a health check at `/healthz`, and evaluator access. An older Render blueprint also exists. Local hosting records and a historical acceptance run identify the Railway production service and its public origin. The guide's older release-candidate SHA, the local Git tracking ref, and historical browser results do not attest the current running build.
- **V1 configuration inventory.** In the release source, local Next.js proxies API requests to port 8000. The default store is `.runtime/campus.sqlite`. Deployment configuration uses `O3_DB`, `O3_ARENA_REPORTS_DIR`, `O3_PUBLIC_ORIGIN`, `O3_DEPLOYMENT`, `O3_DEMO_USER`, `O3_DEMO_PASSWORD`, `O3_SESSION_KEY` and the optional `O3_REVIEW_TOKEN`. The source image defaults to port 10000, and the guide specifies a hosted database path of `/var/data/o3.sqlite`. These are source settings and documented defaults. Secret values were excluded.
- **Verification limit.** An authenticated, read-only Railway management query for the latest V1 deployment rejected the existing authorization. The hosted SHA, live environment settings, uptime and current review-link behavior are unverified. No request was sent to the public application or its review links. No deployment, login, project link, domain change, volume change or cloud provisioning was performed.

## V1 preservation evidence

Read-only Git inspection and filesystem manifests were taken before and after the work. Both comparisons found **zero changed paths, zero missing tracked paths and zero read errors**. Both branches, commits and porcelain statuses matched. The manifests compare regular-file contents, sizes, modification times, directory entries and recorded reparse targets. Coverage includes the canonical Git administrative directory and the linked worktree's administrative records.

- **Release checkout.** Covered 316 files, including all 90 tracked paths and seven SQLite database or sidecar files. Tree SHA-256 `6c084fdedf56f85714e72b5a339e0b5556247b3f8315bcf7828fa6c8c2d19cda`. Database subset SHA-256 `1db120cfbf14a9f4d82055af70d4270cff3af9b83e2bd556be0095354c34e0d4`.
- **Analyst checkout.** Covered 141 files, including all 96 tracked paths and one SQLite file. Tree SHA-256 `32d4131a7caad5ec2a3f9cfd9c0d77839638d7c5e1a79bbded38d56b5a2f685b`. Database subset SHA-256 `e829a7744b71143abc7c8f5f56cfadc57f9825a4b3b76547ce60016941be0aa1`.
- **Coverage boundary.** The manifests omit the interiors of dependency folders and Next.js build caches. Three reparse points, including V1's virtual environment, were recorded without following them. Hosted databases and third-party infrastructure are outside this comparison.

## Independent repository and runtime

The import used regular Git blobs from the selected commit. A new Git repository was initialized on `main`. It has its own object store, no remotes, no tracking branch, no inherited hooks, and local `push.default=nothing`. No Git history, automatic deployment workflow, linked hosting metadata or V1 Render descriptor was imported. V2 commits have no configured path to the V1 deployment.

The import kept the Python and frontend sources, tests, dependency locks and two synthetic benchmark fixtures. The existing console reads `results/benchmark.json`. The image recipe uses `results/final/study/benchmark.json` as its historical study. No V1 database, journal, virtual environment, dependency tree, review link, token store, browser profile, generated report collection or release log was copied. The `frontend/app/` and `frontend/public/` files all matched the selected commit byte for byte (15 of 15). The model, planner, operational store and simulator were carried forward.

`local_runtime.py` resolves database and Arena report paths beneath this checkout's `.runtime`. External and traversing paths, directory aliases that escape the root, and pre-existing hardlinks to the database or its sidecars fail validation. `run_local.py` starts a single worker using the local `.env`. The application reads V2-specific `O3V2_*` settings and uses a distinct session cookie and review header. The frontend uses same-origin API calls. Its development rewrite targets only `127.0.0.1:8027`. Browser tests check the server's V2 identity before sending credentials or commands. These checks address accidental configuration reuse. A local user with filesystem write access can still replace application files or edit SQLite directly.

The local `.env` was created from the credential-free [.env.example](../.env.example). Default simulation mode needs no account. Authenticated browser fixtures generate fresh credentials per run. Git excludes local configuration, runtime state, keys, caches, build output, tool metadata and dependencies. The Docker build context allowlists only the runtime and build inputs.

## Verification results

- **Dependencies and frontend.** A new Python 3.12.14 virtual environment installed the exact lock and `pip check` passed. Node 26.13.0 and npm 11.20.0 installed 155 packages with `npm ci`. The Next.js 16.4.6 static build and `npm run typecheck` passed.
- **Python.** All 48 inherited tests passed. Full discovery passed **54 of 54**, including six V2 isolation regressions. The additional tests cover legacy variables, a valid local database, escaped paths, a Windows junction, SQLite hardlinks and review-token/cookie separation. The test client emitted an upstream HTTPX deprecation warning.
- **Browser.** All three Playwright modes passed in local Chrome. Standard mode checked advancing SSE, synthetic injection, the incident timeline, the 17-node topology, Foresight, rollback, recovery, Arena replay and mobile layout. Protected mode repeated the flow with a fresh evaluator login and cookie. Analyst mode verified ownership, wrong-owner rejection, escalation, rejection and approval, release or review, resolution and a shared audit history across two signed-in accounts.
- **Independent service.** Both local frontends returned HTML and loaded their own API session and snapshot. The presentation server identified itself as `O3-V2` at `/healthz`. The benchmark route returned HTTP 200. A read-only integrity check on `.runtime/campus.sqlite` returned `ok`. It contained all nine application tables. The presentation database retained the initial paused state after the test fixtures finished.
- **Reproducibility.** Two four-scene rehearsals against fresh databases agreed on seed, per-device states and policies, plan choice, number of combinations, verification and rollback outcome. UUIDs and wall-clock times are outside this comparison. The Arena quick/replay browser checks passed. The full 120-case comprehensive suite and a fresh model-performance study were outside this baseline run.

## Reproduce locally

The existing checkout has dependencies and the static console installed. Open the [presentation console](http://127.0.0.1:8027/) or the [development frontend](http://127.0.0.1:3027/). Use the presentation console for authenticated demonstrations because its UI and API share one origin.

For a clean checkout, open PowerShell in `O3-V2`. Use Python 3.12 and a current Node installation compatible with the lock. The first command uses the installed 3.12 interpreter on the verified machine. On a workstation with Python 3.12 registered with the Windows launcher, `py -3.12 -m venv .venv` is equivalent.

```powershell
& "$env:USERPROFILE\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
Copy-Item .env.example .env
$env:NEXT_TELEMETRY_DISABLED = '1'
npm.cmd --prefix frontend ci --no-audit --no-fund
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run typecheck
```

On a fresh launch, start the backend and static console below. For frontend development, start `npm.cmd --prefix frontend run dev` in a second terminal. The same commands work after the current listeners have stopped.

```powershell
.\.venv\Scripts\python.exe run_local.py
```

**Live walkthrough.** In **Simulation lab**, create a fresh run with seed **2027**. With the stream paused, inject the monitoring sensor's `unexpected` scenario. Inspect its timeline and probe readback in **Investigation**. Open **Response safety** and calculate the joint forecast. For the two-role walkthrough, use the analyst browser rehearsal below, or enable analyst mode in a private `.env` using the template's two account settings, distinct passwords (at least eight characters), a fresh session key (at least 32 bytes) and the loopback origin. Leave the database setting empty to use the separate `analyst.sqlite`. Restart the local server after changing mode.

**Repeat the recorded evidence.** Run these from the V2 root. The browser checks require a locally installed Google Chrome or a Chromium executable selected using `O3V2_CHROME`. Their temporary state is deleted after each run. The rehearsal JSON is retained under the ignored runtime directory.

```powershell
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe final_evaluation.py demo --output .runtime/demo-2027.json
.\.venv\Scripts\python.exe browser_check.py
.\.venv\Scripts\python.exe browser_check.py --protected
.\.venv\Scripts\python.exe browser_check.py --analyst
```

The sensor case selected `restrict` and reached containment. The camera/light case considered 25 action combinations, selected camera rate limiting and light isolation, and passed the simulated risk and service checks. Prediction disagreement placed the group in human review. Explicit rollback restored the prior leases. The redundant-gateway case had no feasible joint choice. The integrity scenario selected monitoring and human review. These are synthetic results from this checkout.

## Future independent Railway configuration

The root [Dockerfile](../Dockerfile) is prepared for a separate service. It builds the frontend, serves it alongside FastAPI, listens on the platform-provided `PORT` and runs one worker. The image enables the V2 authentication gate. A future independent project would use a new repository connection, a new service and domain, one replica, its own volume mounted at `/app/.runtime`, and `/healthz` as the health check. Its `O3V2_PUBLIC_ORIGIN` would be the new HTTPS origin. Supply only freshly generated V2 account credentials and a fresh session key. A review token is optional in evaluator mode. Railway documents root Dockerfile detection and service health checks in its [configuration reference](https://docs.railway.com/config-as-code/reference).

No project, domain or volume has been reserved. Docker was unavailable on this workstation, so the Linux image and platform startup remain unverified. Local runtime verification used the native Windows stack. Provisioning, hosting and spending are outside Phase 0.
