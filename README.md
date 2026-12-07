# Factory Floor Traffic & Bay Interlock SystemAn internal logistics and bay-interlock system for a manufacturing plant. Forklifts, AGVs, trucks and emergency vehicles share narrow corridors; this system decides who gets the green, while guaranteeing
the junction can never show conflicting signals, even when events race, controllers fail or the server restarts.

Built for the CSI Smart Tech Backend Developer Intern Assessment (V3).
Primary focus: event-driven backend, concurrency, fault tolerance. Secondary: operator dashboard.

**Stack:** Python 3.11+, FastAPI, SQLite · React 18, Vite


Live demo: https://factory-traffic-bay-interlock-industrial.onrender.com/

## Quick start

Requirements: Python 3.11+, Node.js 18+.

```bash
# Terminal 1: backend  (run a single worker, see "Concurrency")
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --port 8000   # API: http://localhost:8000  ·  Swagger: http://localhost:8000/docs

# Terminal 2: operator console
cd frontend
npm install
npm run dev                        # http://localhost:5173 (proxies /api to port 8000)
```

Run the tests: `cd backend && pytest -q` (13 tests, about 1 second).

Junction **A** is created on first start. Data lives in `backend/interlock.db`
(change with the `INTERLOCK_DB` environment variable; delete the file to reset).

**Try it in the console (about 2 minutes)**
1. Press *Vehicle arrives* a few times on north and east, and watch the queues and the automatic cycle
   (green → yellow → all-red → green).
2. Press *Emergency east* while north is green: the junction runs the safe yellow → all-red sequence and gives east the green.
3. Set the controller simulator to *Hold*, wait for a command to appear, then press *NACK* or leave it
   unanswered: the junction goes to **Degraded** (all-red). Press *Return to automatic* to recover.
4. Press *Concurrent stress test* and look at the result list and the audit log.
5. Stop the backend (Ctrl+C) and restart it: queues and audit history are still there.

## Documentation
- **API reference:** [`docs/API.md`](docs/API.md) (every endpoint, fields, status codes, examples)
- **Postman collection:** [`docs/postman_collection.json`](docs/postman_collection.json) (import it; variable `base_url`)
- **VS Code REST Client:** [`docs/api-collection.http`](docs/api-collection.http)
- **Swagger UI:** `http://localhost:8000/docs` while the backend runs

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/telemetry/events` | Idempotent vehicle arrival/clear ingestion |
| GET / POST | `/api/junctions` | List / create a junction dynamically |
| GET | `/api/junctions/{id}` | Live snapshot (desired vs actual, queues, mode) |
| POST | `/api/junctions/{id}/commands` | `MANUAL_GREEN_REQUEST`, `RETURN_TO_AUTOMATIC` |
| GET | `/api/junctions/{id}/history` | Filterable immutable audit log |
| POST | `/api/controller/ack` | Simulate ACK / NACK / OFFLINE / delayed ACK |
| PUT | `/api/controller/behavior` | Set how the simulated controller answers future commands |


AI / Tool Usage
Claude (Anthropic) was used to design the architecture and to generate the backend (domain engine, persistence, runtime, API), the React operator console, the automated tests, and the documentation