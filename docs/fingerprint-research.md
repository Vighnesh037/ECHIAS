# Synthetic fingerprint identification

In the dashboard's **Request and retrieve** tab, open **Synthetic fingerprint research**.
Choose an enrolled synthetic patient such as P5, capture and search, then verify with
the independent birth date (1988-01-15 for P5). Enter the reason and evidence categories
and select **Open case for verified candidate**. The independent approver can select
the case in **Pending request** or enter the case ID. Unresolved searches can use the identifier form.

API callers generate a capture with `POST /identity/fingerprint/captures`, then use its
`capture_id` in `POST /identity/fingerprint/candidates`. For an emergency case, send
`capture_id`, the selected `patient_key`, `birth_date` and `purpose="emergency_care"`
to `POST /identity/fingerprint/verify`. A unique match corroborated by the birth date
returns an opaque `case_handoff`. Submit that value, `reason` and `categories` to
`POST /emergency-cases/from-fingerprint`. The registry supplies the patient identity.

The handoff expires with the 90-second capture. It is bound to the requester, facility,
dataset location, registry revision and emergency purpose. Its hash and pseudonymous
patient key live in the existing SQLite state. Opening the pending case, auditing it
and consuming the handoff form one transaction. A retry with identical case fields
returns the existing case during the handoff lifetime. The next handoff issuance
prunes expired rows. Capture pixels, birth dates and handles are omitted from case
audit events. The facility risk monitor counts distinct searched captures.

## Reproduce the image study

```powershell
python -m evaluation.fingerprints --images --seed 42 --trials 100 --gallery-sizes 5 100 500 1000 --no-timing
```

The image study generates its own 64×64 grayscale ridge fields in memory. Each identity
has a seeded orientation, curvature and spacing. Independent impressions vary pose,
phase, pressure and pixel noise. Every third trial also includes a missing strip.
The descriptor pools normalized grayscale gradient orientations in 8×8 pixel blocks.
Matching uses mean absolute descriptor distance with an ambiguity margin of 0.025.
The distance threshold minimizes the sum of four development errors. The selected
threshold is then frozen for a disjoint test population. Each trial includes an
enrolled search, an unenrolled search, a genuine verification and a wrong-identity
verification. Omitting `--no-timing` adds extraction and gallery-search latency.

In the simulated identity-resolution comparison, every third enrolled encounter
has a usable identifier and four in five have independent birth-date evidence.
Pairs of neighboring enrollment IDs share a synthetic birthday. Unenrolled
subjects also receive in-gallery birthdays. The report counts correct, wrong and
unresolved links for both workflows.

With seed 42, 100 identities per gallery and 100 trials, the held-out study returned
90 correct unique identifications, 20 unenrolled probes within candidate distance,
7 false non-matches and 1 false match. Across 200 simulated encounters, identifier
and birth date resolved 27 correctly, while fingerprint assistance resolved 70
correctly with zero wrong links observed in this run.

The five-identity gallery produced two wrong links in 200 assisted encounters.
The 500- and 1,000-identity galleries produced 57 and 56 correct links respectively,
with zero wrong links observed in those runs. Each gallery had its own development
threshold. The resulting error rates depend on the generated cohort and gallery size.
The full comparison is available in the [image study results](../evaluation/results/fingerprints.json).

The dashboard uses the existing generated-vector simulator. The offline image study
is a separate research baseline for procedural ridge patterns. Field accuracy,
minutiae matching on acquired prints and physical-sensor presentation-attack
detection require separate validation.
