# NMS Detailed Technical Architecture Proposal (Rev.2)
Based on `docs/PRODUCT_REQUIREMENTS.md`. Modular monolith V1, no K8s.

## 0. Guiding Decisions
1. Modular monolith + out-of-band collectors. `core-api` is the only web process. Web requests never touch devices.
2. Single image, multiple `COMMAND`: `api, scheduler, poller, discovery, listener, notifier, config-mgr`. Scales via `compose --scale poller=N`.
3. V1 single-site, forward-compatible. `org_id, site_id` on every row from day 1.
4. V1 proves polling + TSDB + events + workgroup Windows. vCenter/flows/config-full/correlation are P2-P3 adapters.

## 1. Overall Architecture

```mermaid
flowchart TB
  subgraph UI["Frontend"]
    FE[React+TS+Vite]
  end
  subgraph CENTRAL["Central - single VM V1"]
    API[core-api FastAPI<br/>REST + /ws + event-engine module]
    SCHED[scheduler leader]
    POLL[poller x N<br/>snmp/icmp/ssh/winrm]
    DISC[discovery]
    CFG[config-mgr]
    LIS[listener syslog/trap]
    NOTIF[notifier smtp/webhook]
  end
  subgraph DATA["Data"]
    PG[(Postgres 16 + Timescale)]
    RED[(Redis Streams + cache/locks/pubsub)]
  end
  subgraph NET["Monitored"]
    DEV[Cisco/ZTE/Fortinet SNMP/SSH]
    WIN[Windows WinRM]
    LIN[Linux SSH/SNMP]
    VC[vCenter P2]
  end
  subgraph SITE2["Remote site P4"]
    RP[remote poller SITE_ID]
  end
  FE -- :443 REST/WS --> API
  API <--> PG
  API <--> RED
  SCHED -- XADD pollq --> RED
  POLL -- XREADGROUP/XACK --> RED
  POLL -- HTTPS lease/results --> API
  POLL -- batch metrics --> PG
  LIS -- XADD logq/eventq --> RED
  RP -- HTTPS 443 outbound only<br/>/jobs/lease /metrics/batch --> API
```

```mermaid
sequenceDiagram
  participant S as scheduler
  participant Q as Redis Stream pollq
  participant P as poller
  participant A as core-api
  participant D as device
  S->>Q: XADD pollq {job_id, idempotency_key}
  P->>Q: XREADGROUP poller-group BLOCK 5s COUNT 50
  P->>A: POST /credentials/lease (worker JWT)
  A->>P: plaintext TTL 60s + lease_id
  P->>D: SNMP/ICMP/SSH/WinRM
  P->>A: POST /metrics/batch + /jobs/ack
  P->>Q: XACK pollq + XADD eventq if needed
```

Rationale: API stays responsive under storms; pollers scale linearly; no cross-WAN Redis; TSDB writes batched.

## 2. Backend / Frontend Choices
Backend: FastAPI + SQLAlchemy 2.0 + Pydantic v2 + Alembic. SNMP via `SnmpClient` interface, V1 impl `pysnmp-le` (maintained fork, not dead `pysnmp`), escape hatch to `gosnmp` sidecar. SSH Netmiko/NAPALM. WinRM pywinrm. vSphere pyvmomi P2. Go reserved for listener/flow hot path only.
Frontend: React+TS+Vite SPA, TanStack Query+Router, ECharts + uPlot, React Flow (300-node cap, server aggregation). CSV/XLSX via openpyxl V1, PDF via HTML template P3.

## 3. Core Services
| Package | Responsibility | Queue | Scale |
|---|---|---|---|
| core-api (+event-engine module in-process V1) | auth/RBAC/inventory/creds-meta/rules/reports/WS/threshold eval | consumes eventq/logq via engine-group | 1-2 |
| scheduler | poll/discovery/backup/retention enqueue, jitter ±10% | XADD pollq | 1 leader via SET NX |
| poller | snmp/icmp/ssh/winrm adapters | XREADGROUP poller-group | N, site-tagged |
| discovery | sweep + sysObjectID + ARP/FDB + CDP/LLDP → Link proposals | ad-hoc jobs | 1/site at a time |
| listener | syslog 514 + trap 162 normalize/dedup | XADD logq/eventq | 1-2, high-port map 1514:514/1162:162 or cap_add NET_BIND_SERVICE |
| notifier | SMTP V1 + webhook P3, retry/backoff | XREADGROUP notifier-group on alertq | 1 |
| config-mgr | SSH backup/diff/change event, night window | scheduled | 1 |
| flow-collector | stub interface V1, goflow2 aggregates P3 | — | stub |

Contracts: `MetricStore.write/query`, `CredentialProvider.lease/revoke`, `Notifier.send`, `VendorProfile.get`, `BlobStore.put`. Swaps Timescale→Victoria, local-vault→HashiCorp without rewrites.

## 4. Collectors
Common: `PollJob{job_id, org_id, site_id, device_id, profile, timeout, retries, idempotency_key}`. Per-OID timeout. Failures → Event, not exception. Batch 500-1000 pts/write.
SNMP: v1/v2c/v3 authPriv, system/ifTable/ifXTable HC/HOST-RESOURCES/cisco/fortinet/ZTE-generic fallback, 5-min, skip admin-down/idle by default. snmpsim CI.
ICMP: async, 60s core / 5-min edge, 3 misses → down.
SSH: allow-listed commands, enable-secret via lease only, raw + normalized hash.
WinRM: see §5.

## 5. Agentless Windows — Workgroup in V1 (moved early from P2)
V1 includes functional workgroup monitoring, no AD required. AD is config-flag only.
Credential: `winrm-local` {host,5985/5986,https,NTLM,local-user,secret_ref}. `winrm-domain` reserved P2+ (same schema + domain, Kerberos).
Transport: HTTPS mandatory except lab HTTP with banner. NTLMv2 only, no Basic/LM. Self-signed: pinned fingerprint on first trust (TOFU) + explicit confirm in UI. Time skew tolerance documented.
WMI allow-list V1: Win32_Processor, Win32_OperatingSystem, Win32_LogicalDisk, Win32_NetworkAdapterConfiguration (or SNMP for net-if), Win32_Service (subset), Win32_Process (top-N), Win32_NTLogEvent tail 15-min. CPU/mem/disk/svc/net in 5-min; eventlog 15-min.
Concurrency: separate WinRM pool 10-20/host-worker, 30s timeout, per-host circuit breaker (3 fails → backoff 5-min). Target: 100 Windows hosts on 2 pollers (see §6).
Lab without AD: Windows Server Eval VM + WinRM HTTPS + NTLM fixture; CI adds mocked WinRM server (pywinrm test double) + contract tests for NTLM handshake, HTTPS pinning, WMI class parsing, timeout/retry. No domain controller in Compose. Kerberos path mocked, `kerberos_enabled=false` default.
Roadmap change: P1 now = SNMP/ICMP + syslog/trap + threshold/email + dashboard + workgroup WinRM subset + CSV. P2 adds AD/Kerberos/gMSA, vCenter, full eventlog/services depth, config backup.

## 6. Measurable Performance Targets (V1 lock)
Scale: 500 devices, 15k interfaces, 100 Windows hosts included. SNMP 5-min, ICMP 60s core, WinRM OS 5-min / eventlog 15-min.
Throughput: ~90k interface series × 6 counters = 540k points/300s ≈ 1800 pts/min avg ≈ 30/s sustained SNMP; with host/sensor + retries design for 500 metrics/s sustained, 2000/s peak. ICMP 500/60 ≈ 9/s. WinRM ~0.4 jobs/s avg, 40 concurrent max.
Latency: dashboard 24h graph p95 <2s (downsampled), live WS throttle 2s, poll_lag alert >2 intervals, queue depth alert >1000.
Retention: metrics raw 14d, 5-min 90d, hourly 1y (continuous aggregates); logs/traps 30d full-text; configs full history (text, dedup by hash). Stage 11 amendment: Timescale compression is disabled on the five raw hypertables to enable RLS (see `docs/STAGE_11_DECISION_RECORD.md` §1); retention policies unchanged.
Resources V1 min: 4vCPU / 16GB / 100GB SSD (corrects 4GB claim). PG shared buffer 25%, Timescale compression on. Load test to 2× (1000 devices sim, <0.1% poll loss, chaos kill-poller → requeue via XAUTOCLAIM).
Exit: 500-device sim passes + 100-device real mix + dashboard SLO + email on down/high-util.

## 7. Queues & Scheduling (resolves Streams vs BRPOP)
Redis Streams only. No BRPOP, no visibility-timeout term.
Streams: `pollq, eventq, alertq, logq` with `MAXLEN ~100k`. Groups: `pollq:poller-group, eventq:engine-group, alertq:notifier-group, logq:writer-group`.
Consume: `XREADGROUP GROUP <g> <consumer=host:pid:uuid> BLOCK 5000 COUNT 50 STREAMS <s> >`. Ack `XACK` only after PG commit + downstream XADD (at-least-once, idempotent via idempotency_key).
Recovery: `XAUTOCLAIM pollq poller-group <idle 60s>`, `XPENDING` dashboard. Retry: delivery-count ≤3 → requeue with backoff; else `XADD pollq:dlq {reason, history}` + Event + alert on dlq growth. Same for eventq/alertq (dlq: `eventq:dlq`, `alertq:dlq`).
Scheduler: single leader `SET NX scheduler:leader PX 15000` + renew; jitter ±10%; `next_poll` in PG; enqueue due. Pollers pull only (NAT-friendly single-site; P4 remote uses HTTPS lease API, not WAN Redis).

## 8. Metrics, Events, Logs
Metrics: hypertables `metric_if, metric_host, metric_sensor` tagged `org_id, site_id, device_id, ifIndex`. Continuous aggregates 5-min→hourly. `MetricStore` abstraction for VictoriaMetrics later.
Events: `collector/listener → Stream → event-engine (dedup 10-min, flap 3×, severity map) → alert → notifier`. V1 threshold+down+email. P3 correlation (suppress child if parent down via confirmed topology), escalation, webhook.
Logs: listener parses RFC5424/3164 + trap OID map, batch 100-500 or 1s, storm mode per-source throttle + `storm_suppressed_count`.

## 9. Database Strategy + Multi-Tenant Isolation
Postgres16+Timescale single instance V1. Tables all include `org_id, site_id`; composite FKs `(org_id, site_id, device_id)`; unique `(org_id, site_id, key)`.
RLS enforced: `ALTER TABLE ... ENABLE ROW LEVEL SECURITY; CREATE POLICY org_isolation USING (org_id = current_setting('app.current_org')::uuid)`. API middleware sets `app.current_org` from JWT per transaction; service roles bypass only in migrations. JWT carries `org_id + roles`; every query scoped; admin wildcard requires `superadmin` + audit.
Authz: `require(perm, scope{org,site,group})` deny-by-default. Roles V1 admin/operator/viewer + site scope; P4 device-group grants.
Audit: append-only `audit_log{org_id, actor, action, object, before/after hash, request_id, worker_id, lease_id}`. Credential leases, link confirms, config restores, RBAC changes always logged.
Isolation tests (CI must-pass): cross-org read/write denied, RLS bypass attempt fails, token from orgA cannot lease orgB credential, revoked site cannot poll, DLQ does not leak secrets.

## 10. WebSockets
Single `/ws` on core-api. Ticket via `GET /ws/ticket` (60s). Channels `device:{id}:metrics, alerts:global, topology:site:{id}, discovery:{run}:progress`. Redis pub/sub backplane; fallback to polling. Remote pollers never expose WS.

## 11. Authentication, RBAC, Credential Security
Auth: built-in argon2, JWT access 15-min + refresh 7d rotation + API tokens (prefix+hash, per-user, scope-limited). OIDC reserved P4.
Worker auth: each worker gets service identity `worker:{site_id}:{uuid}` with short JWT (60-min, auto-renew via mTLS, see §12). Least-privilege: poller can only `lease creds for assigned site + write metrics/events for that site`.
CredentialProvider interface:
`lease(worker_jwt, credential_id, job_id, purpose) → {plaintext, lease_id, expires_at 60s}`; `renew/disclose denied`; `audit(lease_id, success/fail)`. Secrets never in queue/env/logs/frontend. In-memory only, `mlock` best-effort, zeroed after use. Lease single-purpose (one job_id), no reuse across devices. Failed lease → job to DLQ, no retry with same token.
Protection V1 (see §13 for vault path): envelope — DEK per credential (random 256-bit, encrypts secret with Fernet/AES-GCM), DEK wrapped by KEK from Compose secret / env file 0600. Key version column. TLS everywhere, self-signed bootstrap + BYO cert docs. Privileged ops (backup/CLI exec) need `config:write` + allow-list + second audit entry.

## 12. Remote Poller Enrollment & Security (P4-ready, schema in V1)
Outbound-only: remote initiates HTTPS 443 to central; no inbound ports, no WAN Redis. Uses `POST /sites/{id}/jobs/lease`, `POST /metrics/batch`, `POST /jobs/ack` (same job shape as Streams).
Enrollment: admin `POST /sites → {site_id, enrollment_token single-use 15-min}`. Poller boots with token → `POST /sites/{id}/enroll {csr}` → central CA signs client cert (or step-ca). Poller stores cert+key 0600, exchanges for worker JWT. Auto-renew JWT hourly, cert rotation 30d (overlap 7d). Revocation: `POST /sites/{id}:revoke` → PG `revoked=true` + Redis blocklist `revoked:worker:*` + CRL; all lease/batch calls check blocklist (<50ms cache). Compromise procedure: revoke site → rotate KEK/DEKs for site creds → re-enroll with new token.
Identity: `CN=worker:{site_id}:{worker_uuid}, O={org_id}` in cert; JWT mirrors claims. Central filters UI/RBAC by site_id.

## 13. Secrets Management V1 + Vault Migration
V1: local envelope (KEK in Compose secret, DEKs in PG wrapped). Backup: `pg_dump + kek backup (offline sealed)`; restore tested in CI. No plaintext in dumps (DEKs stay wrapped; KEK separate).
Migration (no downtime): `CredentialProvider` has backends `local` + `vault (KV-v2 + Transit)`. Dual-write flag: new/rotated creds write to both; reads prefer Vault if `vault_ref` present. Background `re-encrypt --to=vault` job with `key_version++`. Cutover: flip `read_preference=vault`, monitor DLQ/audit, then disable local reads. Rollback by flipping back. P4 adds HSM/KMS-wrapped KEK, Transit auto-unseal docs.

## 14. APIs
`REST /api/v1` OpenAPI, cursor pagination, problem+json, ETag inventory, rate-limit 60/min viewer 600/min admin, `X-Request-ID` propagated.
`POST /auth/login|refresh, GET /users/me, CRUD /devices|/interfaces|/credentials(meta only)|/sites, POST /discovery/runs, GET /discovery/runs/{id}, POST /topology/links/{id}:confirm, GET /metrics/query|/latest, GET /events|/alerts, POST /alerts/{id}:ack, CRUD /alert-rules|/notification-channels, GET /configs/latest, POST /configs/backup-now, GET /configs/diff, GET /reports/availability, POST /exports, GET /ws/ticket, POST /credentials/lease (worker only), POST /sites/{id}/jobs/lease|/metrics/batch|/jobs/ack (remote).`

## 15. Docker Compose V1 + Distributed Path
`db (postgres:16-timescale), redis, api, scheduler, poller (scale 2), listener (1514:514,1162:162), notifier, frontend (nginx), snmpsim (lab only)`. Volumes `pgdata, redisdata`. `SITE_ID=default`. `/healthz /readyz /metrics` each process, JSON logs, optional `prometheus+grafana` profile. P4: NATS leaf or HTTPS job API, PG replica, Victoria remote-write — behind interfaces, no job-shape change.

## 16. Backup, Observability, Testing, DR
Backup: nightly `pg_dump + KEK sealed backup`; restore `fresh compose → restore → smoke` in CI. P4 WAL+S3.
Observability: Prometheus exposition (queue depth, PEL, poll_lag, lease failures, WinRM pool saturation), structured logs, alert `poll_lag>2 intervals or dlq_growth`.
Testing: unit (parsers/diff), contract (MIB fixtures), integration (snmpsim+syslog-gen+mock WinRM without AD + HTTPS NTLM), load 2×, chaos (kill poller → XAUTOCLAIM requeue), isolation (cross-org denied), restore test. No hardware/AD needed for CI.
DR: RPO 24h / RTO 1h V1; per-site export for partial restore.

## 17. Risks & Decisions
| # | Item | Proposal |
|---|---|---|
| 1 | Scale | Lock 500/15k/5-min, test 2×, Victoria path ready |
| 2 | SNMPv3 | Code day1, lab v2c + 1× v3 fixture |
| 3 | Windows | Workgroup NTLM/HTTPS in P1 (this rev), AD/Kerberos P2 |
| 4 | Flows | Defer P3, SNMP util 6mo |
| 5 | Remote | Schema+binary ready, docs P4, HTTPS job API (no WAN Redis) |
| 6 | MIB variance | Profile YAML + generic + timebox |
| 7 | Storm | Batch+throttle+storm mode |
| 8 | SSO/Vault | Interface now, impl P4, dual-write migration |
| 9 | IPv6/SSH/Telnet | IPv6 RO V1, SSH keys yes, Telnet never |
| 10 | Map perf | Aggregation + 300 cap |

V1 ships: ICMP/SNMP, workgroup WinRM subset, basic discovery, syslog/trap store+filter, threshold+email, live dash/history, basic RBAC+RLS, CSV, Compose. Defers: AD/Kerberos, vCenter/Hyper-V, flows, config-full/compliance, auto-maps, correlation/escalation, webhooks, SLA/PDF, multi-site run, SSO/Vault, HA.
