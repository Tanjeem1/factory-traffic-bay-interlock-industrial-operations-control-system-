from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.main import create_app


def event(eid="e1", vid="v1", seq=1, etype="VEHICLE_ARRIVED", direction="NORTH", vtype="TRUCK"):
    return {"event_id": eid, "event_type": etype, "junction_id": "A", "direction": direction,
            "vehicle_id": vid, "vehicle_type": vtype, "sequence_no": seq,
            "timestamp": datetime.now(timezone.utc).isoformat()}


def test_end_to_end(tmp_path):
    with TestClient(create_app(str(tmp_path / "t.db"))) as c:
        assert c.get("/api/junctions").json()[0]["junction_id"] == "A"
        assert c.post("/api/telemetry/events", json=event()).json()["status"] == "ACCEPTED"
        assert c.post("/api/telemetry/events", json=event()).json()["status"] == "DUPLICATE"
        assert c.post("/api/telemetry/events", json={"event_id": "x"}).status_code == 422
        assert c.post("/api/telemetry/events", json={**event("e9"), "junction_id": "ZZ"}).status_code == 404

        man = {"command_type": "MANUAL_GREEN_REQUEST", "direction": "EAST", "operator_id": "alice"}
        assert c.post("/api/junctions/A/commands", json=man).status_code == 200
        assert c.post("/api/junctions/A/commands", json={**man, "operator_id": "bob"}).status_code == 409
        assert c.post("/api/junctions/A/commands", json={"command_type": "MANUAL_GREEN_REQUEST"}).status_code == 422

        assert c.post("/api/junctions", json={"junction_id": "B", "name": "Junction B"}).status_code == 201
        assert c.post("/api/junctions", json={"junction_id": "B", "name": "dup"}).status_code == 409
        assert c.post("/api/junctions", json={"junction_id": "C", "name": "x", "config": {"yellow_s": 1}}).status_code == 422

        hist = c.get("/api/junctions/A/history", params={"event_type": "VEHICLE_ARRIVED"}).json()
        assert len(hist) == 1 and hist[0]["direction"] == "NORTH"
        assert c.post("/api/controller/ack", json={"junction_id": "A", "status": "ACK"}).status_code == 200


def test_state_and_audit_survive_restart(tmp_path):
    db = str(tmp_path / "r.db")
    with TestClient(create_app(db)) as c:
        c.post("/api/telemetry/events", json=event("e1", "v1"))
        c.post("/api/junctions", json={"junction_id": "B", "name": "Junction B"})
    with TestClient(create_app(db)) as c:
        ids = [j["junction_id"] for j in c.get("/api/junctions").json()]
        assert ids == ["A", "B"]
        assert c.get("/api/junctions/A").json()["queues"]["NORTH"]["count"] == 1
        assert c.post("/api/telemetry/events", json=event("e1", "v1")).json()["status"] == "DUPLICATE"
        types = {h["event_type"] for h in c.get("/api/junctions/A/history").json()}
        assert {"VEHICLE_ARRIVED", "ENGINE_STARTED"} <= types
