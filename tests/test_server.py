from fastapi.testclient import TestClient

from call_companion.server import app


def test_companion_websocket_round_trip():
    client = TestClient(app)
    sid = client.post("/api/sessions", json={"flow_id": "visit"}).json()["session_id"]
    assert client.get(f"/c/{sid}").status_code == 200
    assert client.get("/flows/visit/views/app.html").status_code == 200
    assert client.get("/flows/visit/flow.yaml").status_code == 404  # only declared views are served
    assert client.get("/flows/visit/../../pyproject.toml").status_code == 404

    with client.websocket_connect(f"/ws/call/{sid}") as console, client.websocket_connect(f"/ws/companion/{sid}") as phone:
        assert console.receive_json()["state"]["link"]["opened"] is False
        assert phone.receive_json()["state"]["page"] == "service"

        phone.send_json({"type": "opened"})
        event = phone.receive_json()
        assert event["state"]["link"]["opened"] is True
        assert console.receive_json()["cause"] == {"kind": "link_opened", "first": True}

        token = event["state"]["page_token"]
        phone.send_json({"type": "action", "req": "r1", "page": "service", "page_token": token,
                         "action": "choose_service", "inputs": {"service": "Follow-up"}})
        got = {m["type"]: m for m in (phone.receive_json(), phone.receive_json())}
        assert got["state"]["state"]["page"] == "time"
        assert got["result"]["req"] == "r1" and got["result"]["status"] == "ok"

        # A second tap from the old screen is rejected, not applied twice.
        phone.send_json({"type": "action", "req": "r2", "page": "service", "page_token": token,
                         "action": "choose_service", "inputs": {"service": "Consultation"}})
        assert phone.receive_json()["status"] == "stale"

        # Typed caller input needs a running call.
        console.receive_json(); console.receive_json()  # state + screen_action
        console.send_json({"type": "say", "text": "hello"})
        while (msg := console.receive_json())["type"] != "error":
            pass
        assert "Start the call" in msg["message"]

    assert client.post("/api/offer", json={"sdp": "x", "type": "offer", "request_data": {"session_id": sid}}).status_code in (400, 404)
