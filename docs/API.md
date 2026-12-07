# API Reference

Base URL: `http://localhost:8000/api` · Content type: `application/json` · Interactive docs: `http://localhost:8000/docs`

Ready-made requests: [`api-collection.http`](api-collection.http) (VS Code REST Client) and
[`postman_collection.json`](postman_collection.json) (import into Postman, set variable `base_url`).

## Conventions
| Code | Meaning |
|---|---|
| 200 / 201 | Success |
| 404 | Junction not found |
| 409 | Request is valid but refused by a rule (operator conflict, emergency active, degraded, duplicate junction id) |
| 422 | Malformed payload. The body lists each invalid field |

Unknown fields are rejected (`extra="forbid"`). Directions: `NORTH SOUTH EAST WEST`.
Vehicle types (priority high to low): `EMERGENCY TRUCK FORKLIFT EMPLOYEE_VEHICLE`.
Modes: `AUTOMATIC MANUAL EMERGENCY DEGRADED`. Signals: `RED YELLOW GREEN UNKNOWN`.

---

## GET /health
`200` `{"status": "ok"}`

## GET /junctions
List junctions. `200` `[{"junction_id": "A", "name": "Junction A", "mode": "AUTOMATIC"}]`

## POST /junctions
Create a junction at runtime. Starts in fail-safe ALL_RED and begins cycling once the controller confirms.

| Field | Type | Rules |
|---|---|---|
| `junction_id` | string | required, `[A-Za-z0-9_-]`, 1–32 chars, unique |
| `name` | string | required, 1–80 chars |
| `config` | object | optional. All fields optional |

`config` fields (seconds): `yellow_s` (default 5, **min 5**), `all_red_s` (2, **min 2**), `min_green_s` (10),
`max_green_s` (45, must be ≥ min_green_s), `ack_timeout_s` (3), `manual_default_s` (30),
`manual_max_s` (300), `emergency_max_hold_s` (30), `starvation_s` (60).

```json
{ "junction_id": "B", "name": "Junction B", "config": { "min_green_s": 8 } }
```
`201` returns the junction snapshot (see below). `409` if the id exists. `422` if e.g. `yellow_s` < 5.

## GET /junctions/{id}
Live snapshot. `404` if unknown.

| Field | Description |
|---|---|
| `mode`, `stage` | Current mode; stage is `GREEN`, `YELLOW` or `ALL_RED` |
| `active_axis`, `next_axis` | `NS` / `EW` or null |
| `desired_signals`, `actual_signals` | Signal per direction. `actual` only changes on controller ACK |
| `in_sync` | `desired == actual` |
| `controller_status` | `ONLINE`, `OFFLINE`, `NACK`, `TIMEOUT` |
| `pending_command` | Unconfirmed command: `command_id`, `purpose`, `signals`, `age_s`, `timeout_in_s`, or null |
| `stage_remaining_s` | Seconds left in YELLOW/ALL_RED. Null while waiting for an ACK |
| `queues` | Per direction: `count`, `oldest_wait_s`, `by_type`, `vehicles[]` (`vehicle_id`, `vehicle_type`, `wait_s`, `last_seq`) |
| `scores` | Phase score per axis |
| `manual` / `emergency` | Details while in that mode, else null |
| `degraded_reason` | Cause when DEGRADED |
| `controller_behavior` | Current simulator mode |
| `config`, `server_time` | Effective config, epoch seconds |

---

## POST /telemetry/events
Idempotent ingestion of vehicle events.

| Field | Type | Rules |
|---|---|---|
| `event_id` | string | required, unique per event, used for de-duplication |
| `event_type` | enum | `VEHICLE_ARRIVED` or `VEHICLE_CLEARED` |
| `junction_id` | string | must exist |
| `direction` | enum | approach the vehicle is on |
| `vehicle_id` | string | required |
| `vehicle_type` | enum | see above |
| `sequence_no` | integer | ≥ 0. Ordering is **per vehicle_id** |
| `timestamp` | ISO-8601 datetime | recorded in the audit log. Scheduling uses server receive time |

```json
{ "event_id": "evt-1", "event_type": "VEHICLE_ARRIVED", "junction_id": "A", "direction": "NORTH",
  "vehicle_id": "truck-7", "vehicle_type": "TRUCK", "sequence_no": 1, "timestamp": "2026-12-06T09:00:00Z" }
```
Response `200`: `{"event_id": "evt-1", "status": "...", "detail": "..."}`

| `status` | Meaning |
|---|---|
| `ACCEPTED` | Applied |
| `DUPLICATE` | `event_id` already processed. No state change |
| `STALE` | `sequence_no` ≤ last applied for that vehicle. Ignored |

A `VEHICLE_CLEARED` for an unknown vehicle is accepted but cannot make a queue negative.
An emergency arrival triggers preemption immediately.

---

## POST /junctions/{id}/commands
Operator intents. Clients never write signal states.

| Field | Type | Rules |
|---|---|---|
| `command_type` | enum | `MANUAL_GREEN_REQUEST` or `RETURN_TO_AUTOMATIC` |
| `direction` | enum | required for `MANUAL_GREEN_REQUEST` (its axis gets green) |
| `duration_s` | number | optional, hold time, capped by `manual_max_s` |
| `operator_id` | string | optional, default `operator` |

Response `200`: `{"status": "ACCEPTED" | "NOOP", "detail": "..."}`

`409` is returned when:
- an emergency is active (manual refused; `RETURN_TO_AUTOMATIC` refused too),
- the junction is `DEGRADED` (manual refused),
- another operator holds manual control.

`RETURN_TO_AUTOMATIC` from `MANUAL` releases control. From `DEGRADED` it starts recovery through ALL_RED.
Every rejection is written to the audit log as `COMMAND_REJECTED`.

---

## GET /junctions/{id}/history
Immutable audit log, newest first.

Query: `event_type`, `direction`, `mode` (exact match, all optional), `limit` (1–1000, default 200),
`before_id` (return rows with id lower than this, for paging).

```json
[{ "id": 42, "junction_id": "A", "ts": 1796547600.1, "event_type": "COMMAND_SENT",
   "direction": null, "mode": "AUTOMATIC", "actor": "engine",
   "details": { "command_id": "9f1c2a", "purpose": "YELLOW", "signals": { "NORTH": "YELLOW", "...": "..." } } }]
```
`mode` is the junction mode at the time of the entry. Event types:
`VEHICLE_ARRIVED VEHICLE_CLEARED EVENT_DUPLICATE EVENT_STALE COMMAND_SENT ACK_RECEIVED ACK_IGNORED
COMMAND_TIMEOUT CONTROLLER_NACK CONTROLLER_OFFLINE STATE_DIVERGENCE DEGRADED RECOVERED_FROM_DEGRADED
STAGE_CHANGED EMERGENCY_PREEMPT EMERGENCY_CLEARED EMERGENCY_HOLD_TIMEOUT MANUAL_GREEN_REQUESTED
MANUAL_RELEASED MANUAL_EXPIRED MANUAL_CANCELLED_BY_EMERGENCY COMMAND_REJECTED ENGINE_STARTED INVARIANT_VIOLATION`

---

## POST /controller/ack
Simulates the controller answering the junction's **pending** command.

| Field | Type | Rules |
|---|---|---|
| `junction_id` | string | required |
| `status` | enum | `ACK`, `NACK`, `OFFLINE`, `DELAYED_ACK` |
| `command_id` | string | optional. Defaults to the pending command |
| `delay_seconds` | number | for `DELAYED_ACK`, 0–60, default 3 |

Response `200`: `{"status": "ACCEPTED" | "IGNORED" | "SCHEDULED", "detail": "...", "command_id": "..."}`

- `ACK`: `actual` becomes the commanded state and the clearance timer starts.
- `NACK` / `OFFLINE`: junction enters `DEGRADED` (fail-safe all-red).
- `DELAYED_ACK`: ACK is sent after the delay. If that is later than `ack_timeout_s`, the junction has already degraded and the late ACK is logged as `ACK_IGNORED`.
- `IGNORED`: no pending command, or `command_id` does not match (late or duplicate).

## PUT /controller/behavior
Sets how the simulated controller answers **future** commands.

| Field | Type | Rules |
|---|---|---|
| `junction_id` | string | required |
| `mode` | enum | `AUTO_ACK` (default), `HOLD` (waits for `/controller/ack`), `NACK`, `OFFLINE` (never answers, so a timeout), `DIVERGE` (ACKs but reports all-red) |
| `delay_seconds` | number | reply delay, 0–30, default 0.2 |

Response `200`: `{"mode": "HOLD", "delay_s": 0.2}`
