# Emergency access operations

## Emergency fallback

Independent approval is the default. For a synthetic coverage drill, a local
operator with access to the API's state directory can record a confirmed
facility approver outage for 1–60 minutes. Use the API's dataset and state
directory settings in the operator terminal.

```powershell
python fallback_policy.py outage SYN-FACILITY-1 --minutes 10 --reason "On-call approver unavailable during the drill"
```

1. In **Request and retrieve**, open the original pending case. For a drill
   where allergies and active medications were both requested, open
   **Time-critical fallback**, choose one of those categories, select the
   urgency criterion and document why waiting would cause harm.
2. Select **Activate emergency fallback**, then **Retrieve fallback evidence**.
   The API grants one originally requested category, either allergies or active
   medications, strictly narrowing the case scope. A case requesting only one
   category uses the independent approval path. Scope extensions also require
   independent approval.
3. In **Review and approve**, a separate approver at the same facility can
   refresh **Fallback reviews**, open the high-priority alert and record a
   finding of **Justified** or **Needs follow-up** with a reason. The alert
   remains in the SQLite queue through expiry, revocation, and API restarts
   until a reviewer records the outcome. The review shows how often the requester
   used fallback in the preceding 24 hours. Alerts are delivered in the dashboard.

The prototype caps fallback access at 60 seconds, half the normal token
lifetime, and ends it earlier if the recorded coverage window expires. A new
token cannot extend the original deadline. The API and each HIP verify the
signed authorization mode and scope. Recording the review, revoking the case,
or restoring facility coverage also closes access. To end a drill early, run

```powershell
python fallback_policy.py restore SYN-FACILITY-1
```

API clients activate fallback with `POST /cases/{case_id}/fallback`, read the
facility queue with `GET /fallback-reviews` and complete review with
`POST /cases/{case_id}/fallback-review`. Token issuance and evidence retrieval
use the same endpoints as the independently approved workflow.

Run `python -m evaluation.authorization --samples 5` to check the five labeled
authorization scenarios in an isolated SQLite database. The report covers
decision accuracy, unauthorized grants, fallback use, review completion and
in-process decision and token issuance times. Each scenario has equal weight.
Timings exclude human response time and provider retrieval.

## Progressive retrieval

The dashboard streams cumulative evidence from
`GET /cases/{case_id}/critical/stream` using the same credentials as
`GET /cases/{case_id}/critical`. The stream sends newline-delimited JSON
(`application/x-ndjson`). Each `progress` event carries an `in_progress`
snapshot. A `complete` event carries the final outcome, such as `complete`,
`partial`, `unavailable`, or a discovery failure. A terminal `error` stops the stream when authorization
or storage prevents further disclosure. The single-response route still
returns the final snapshot and uses HTTP 503 when all linked sources fail.

Approved lookups share a cap of four concurrent HIP calls per API worker.
The retrieval deadline is five seconds and each active provider has up to
four seconds for its request and any retry. The API retries only connection
failures before delivery, once per provider. After two transient failures,
the affected provider is skipped for ten seconds, then gets one recovery
probe. Breaker state is local to the API worker. Each snapshot retains source
statuses and evidence already received. An empty category means the source
returned no evidence for it.

Use P4's allergies to see early and late evidence together. Apply a delay to
HIP-2 and retrieve approved allergy evidence. HIP-1 reports an explicit
no-known-allergy entry and HIP-2 reports latex allergy. Both entries retain
their source. To measure a live run, use an approved case ID and the
requester's token in the API server environment.

```powershell
python -m evaluation.retrieval <case-id> --samples 10
```

The report includes p50, p95 and p99 retrieval time and time to first evidence
in the API, useful availability, completeness, and outbound request counts.
Useful availability is the fraction of lookups returning at least one item
in the approved categories. Timing starts at retrieval discovery and excludes
token issuance and dashboard rendering.

## Clinical evidence

Emergency retrieval shows an evidence summary alongside the source records.
The API keeps lineage for each item, including the HIP, document and resource
IDs and any available version and timestamp. Identical recorded claims can
share a summary row with separate source references. Disagreements stay
visible as later provider results arrive.

The demo rules flag the planted allergy-status, medication-dose and
medication-route disagreements and the P1 allergy and medication
co-occurrence. The rules use the supplied synthetic scenarios and a small
study-specific code map. Empty, pending, unavailable, invalid and stale
evidence have distinct states. An empty or failed source leaves the relevant
clinical status unknown.

For P4, request allergies and retrieve approved evidence to see the HIP-1
no-known-allergy entry alongside HIP-2's latex allergy. To add another
category, choose **Request additional categories**, provide a reason, and copy
the linked case ID to the approver tab. Issue a new token after that linked
case is approved. The original case keeps its approved categories. Revoking
or letting an ancestor case expire also closes access through its linked
scope requests.

Provider validation checks the FHIR structure and patient references needed
for scoped projection, then validates the evidence shape at the federation
boundary. The [dataset validation report](clinical-validation.md) records the separate R4 schema, declared profile and terminology checks.

Run `python -m evaluation.clinical --evidence-only` to reproduce the labeled fixture
checks for conflicts, repeated evidence, missing-data states, and how many
scoped evidence records are returned relative to raw FHIR entries.

## Audit checkpoints

SQLite guards keep ordinary event writes append-only. A database administrator
can change those guards and recompute the local hashes. The checkpoint operator
signs a digest of the ordered audit events with a dedicated Ed25519 key and
keeps the signed files outside the API state directory. Verification detects
changes to the anchored events, including deletion of an entire case, a
shortened history, or a change in order across cases. Checkpoints contain
digests, sequence numbers, event counts and timestamps.

Open a synthetic case first so the selected dataset has an audit database.
Use the same dataset and state directory settings as the API. The following
PowerShell example uses a separate local directory for the operator.

```powershell
$auditRoot = Join-Path $env:LOCALAPPDATA "ECHIAS-audit-demo"
$auditPrivate = Join-Path $auditRoot "signer\private.pem"
$auditPublic = Join-Path $auditRoot "trust\public.pem"
$auditArchive = Join-Path $auditRoot "archive"
python -m audit.checkpoint init-keys --private-key $auditPrivate --public-key $auditPublic
python -m audit.checkpoint create --archive $auditArchive --private-key $auditPrivate --public-key $auditPublic
python -m audit.checkpoint verify --archive $auditArchive --public-key $auditPublic --min-sequence 1
```

Give each dataset its own keys and create a separate archive for each stream.
The default stream covers emergency cases. To anchor discovery history, add
`--stream discovery` to both `create` and `verify`, point `--archive` to
a second directory and retain that stream's sequence floor separately.
Give the signer exclusive control
of its private key, protect the archive independently of the API, and give the
verifier a trusted copy of the public key. The local demo relies on the
operator's filesystem permissions for this separation.

The report's `event_count` is the number of signed events. `live_event_count`
also includes valid events appended since the checkpoint. A matching report
covers the history up to the signed count. Retain the latest sequence in a
separately protected operator record and supply it as `--min-sequence` on
subsequent runs. This detects removal of the newest checkpoint files even
when an older signed prefix still verifies.

For periodic signing, start the operator in its own terminal. Set the minimum
sequence to the value you last retained. The example starts after sequence 1.

```powershell
python -m audit.checkpoint watch --interval-seconds 60 --archive $auditArchive --private-key $auditPrivate --public-key $auditPublic --min-sequence 1
```

Each pass verifies prior checkpoints and signs newly appended events. The
operator exits with an error on an integrity failure. Ctrl+C stops it. Events
changed before their first external checkpoint fall outside the signed
coverage.

## Audit outage recovery

By default the API records each disclosure in the emergency SQLite database.
To enable a second recording path, provision a journal for the same dataset.
Use these environment settings in the API and journal operator terminals.
Keep both settings and the original key available after each restart.

```powershell
$env:ECHIAS_AUDIT_JOURNAL_DIR = Join-Path $env:LOCALAPPDATA "ECHIAS-audit-demo\journal"
$env:ECHIAS_AUDIT_JOURNAL_KEY = Join-Path $env:LOCALAPPDATA "ECHIAS-audit-demo\keys\outage.key"
python -m audit.journal init --capacity 256
python -m audit.journal status
```

The API still checks the live case, approval and token. If an audit insert
hits a recoverable storage error, the API encrypts its original event and
commits it together with the case or token change. Subsequent events join
the queue in order until an operator reconciles it. This uses on-disk SQLite
rollback journals and FULL or stronger synchronous writes in both databases.
[SQLite multi-database transactions](https://www.sqlite.org/lang_attach.html)

During recovery, run the following commands against the same dataset.

```powershell
python -m audit.journal status
python -m audit.journal reconcile
```

`status` reports the queue depth in `pending` and the age of the first
waiting event in `oldest_pending_seconds`. `reconciled` and `tail` are the last replayed
and last queued sequence numbers. Reconciliation verifies the encrypted
queue and the affected case histories, then appends the original events
in one transaction. A retry after success leaves the counts unchanged.
Case audit history, patient access notices and checkpoint creation wait
for the pending events.

The journal holds 1–1,024 events with a maximum of 16 KiB per event. If
the authority database is unavailable, or an event cannot be recorded in
either permitted location, the API returns HTTP 503 or a terminal stream
error before sending the affected evidence. Reconcile a full journal
before retrying. This is the fail-safe policy for the synthetic testbed.

Use a journal directory outside the emergency state directory and keep the
32-byte key outside both. Restrict the directory and key with filesystem
permissions and retain the key for recovery. Restore the two databases
from a consistent backup. Separately retained signed checkpoints cover
previously anchored history if local state is rolled back.

## FHIR audit export

Open **Emergency access** in the dashboard, enter a case ID with a requester
or approver credential that can view it, and select **Prepare FHIR audit export**.
Choose **Download FHIR audit JSON** to save the verified clinician timeline.
The same collection is available from `GET /cases/{case_id}/audit-history/fhir`
with the clinician's bearer credential.

Each visible event becomes an `AuditEvent` with the recorded time, actor,
case and event kind. Its paired `Provenance` links that representation to the
SHA-256 digest of its canonical source and records when the export was created.
The API checks the full case chain before selecting visible events. The export
omits free text, clinical data, patient notices and concern reviews.
Before returning the file, it records the preparing clinician, visible event
count and digest of the canonical JSON bundle in the case audit history.
[FHIR R4 AuditEvent](https://hl7.org/fhir/R4/auditevent.html) and
[FHIR R4 Provenance](https://hl7.org/fhir/R4/provenance.html)

## Risk monitoring and review

Use a facility reviewer credential with `GET /v1/review/risk-alerts`.
The queue reads the facility's verified cases and
discovery history. It shows the account, event times and contributing cases
where applicable. Seven rules apply per facility and account.

| Signal | Synthetic threshold |
| --- | --- |
| Repeated emergency token denials | 3 denied uses within 10 minutes |
| Repeated emergency fallback | 2 distinct cases activated within 24 hours |
| High emergency case volume | 5 distinct original cases opened within 60 minutes |
| Repeated scope expansion | 3 expansion requests within 30 minutes |
| Repeated fingerprint candidate search | 5 distinct captures searched or verified within 10 minutes |
| Outside configured duty hours | First original case opening outside the requester's scheduled UTC hours, grouped within a rolling hour |
| Repeated cross-facility case lookup | 3 denied lookups of another facility's case detail within 10 minutes |

Duty hours are optional. For a synthetic overnight shift, set
`ECHIAS_CLINICIAN_1_DUTY_UTC=22:00-06:00` in the API environment or the Compose
credentials file and restart the API. The opening event records the applicable
window so an operator can review a legitimate call-in after the schedule changes.
Cross-facility observations cover authenticated `GET /cases/{case_id}` requests.
The review stays with the requester's facility and omits the other facility and case ID.
If the observation write fails, the API logs an operational warning and still
returns the same generic case-lookup refusal.

Linked scope requests are excluded from the case count. The first crossing
opens an alert. Continued activity above the threshold keeps that alert's
original evidence. A later crossing can produce a new alert after the count
drops below the threshold. The queue includes existing case histories, so
an operator can inspect alerts after a restart. Pending audit recovery
pauses review until the canonical history is complete.

A facility reviewer who took no part in the contributing clinical cases can
validate an alert for follow-up or dismiss it with a reason. Validations can
be overturned, and dismissed or overturned alerts can be validated on new
information. Each decision retains its author and reason in the private
review history. A case-based decision has a receipt in the source case. A pre-case
fingerprint decision is recorded in the facility discovery chain. Search and
verification on the same capture count once. This chain holds a pseudonymous
capture digest and staff attribution. Patient keys and templates are omitted.
Clinical access continues to use the existing authorization policy.

The reviewer API exposes `GET /review/risk-alerts`, `GET /review/risk-alerts/{id}`
and `POST /review/risk-alerts/{id}/decisions`. A decision includes the
current revision, outcome and reason. Run `python -m risk.evaluate` for
episode-level precision, recall, alert burden and individual results on
eight labeled synthetic scenarios, including justified surges and missed activity.
For the five-rule comparison against a statistical model on 1,000 held-out
synthetic shifts, run `python -m evaluation.risk`.
