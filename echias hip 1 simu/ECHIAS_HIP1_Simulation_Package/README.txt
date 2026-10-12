ECHIAS HIP-1 prototype with demo simulation controls

Run:
  python -m pip install fastapi uvicorn
  python -m uvicorn main:app --host 127.0.0.1 --port 8001
Swagger: http://127.0.0.1:8001/docs

Demo:
- GET /health, GET /patients, GET /documents
- POST /simulation/latency/2000, then GET /patients (about 2 sec delay)
- POST /simulation/latency/0 to clear delay
- POST /simulation/outage/true, then GET /patients (HTTP 503)
- GET /health stays available during simulated outage
- POST /simulation/outage/false to restore; GET /patients should return HTTP 200

Controls are unauthenticated and strictly for localhost demo. Keep server bound to
127.0.0.1; never expose to a public network. Settings reset on restart. Synthetic
data only. This does not implement production HIP/ABDM integration or ECHIAS's
full security/safe-fallback workflow.
