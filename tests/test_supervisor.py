import base64
from concurrent.futures import ThreadPoolExecutor
from database.db import Database
from web.hosted import create_app

ORIGIN = "http://127.0.0.1:5000"


def test_database_seed_and_conservative_matching(tmp_path):
    path = tmp_path / "salon.db"
    first = Database(path)
    before = first.get_knowledge_base()
    second = Database(path)
    assert len(before) == len(second.get_knowledge_base()) == 12
    with second._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM knowledge_base").fetchone()[0] == 12
    assert second.get_answer("WHAT are your hours?!")
    assert second.get_answer("what are your holiday hours") is None
    assert second.get_answer("hours") is None
    assert second.get_answer("") is None


def test_atomic_resolve_and_learn(tmp_path):
    path = tmp_path / "salon.db"
    db = Database(path)
    question = "Do you offer bridal trials?"
    req = db.create_help_request(question, "test")
    assert db.get_answer(question) is None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda a: Database(path).resolve_request(req, a), ["First", "Second"]))
    assert sorted(results) == [False, True]
    assert db.get_answer(question) == db.get_all_requests()[0]["supervisor_answer"]
    assert len(db.get_knowledge_base()) == 13
    assert not db.resolve_request("missing", "bad")
    assert not db.resolve_request(req, "bad")


def session(client):
    response = client.post("/api/session", json={}, headers={"Origin": ORIGIN})
    assert response.status_code == 201
    return response.json


def act(client, token, **data):
    return client.post("/api/action", json=data, headers={"Origin": ORIGIN, "Authorization": "Bearer " + token})


def test_end_to_end():
    app = create_app()
    client = app.test_client()
    assert client.get("/").status_code == 200
    assert client.get("/health").json["status"] == "ok"
    a, b = session(client), session(client)
    token = a["token"]
    known = act(client, token, action="ask", scenario="hours").json
    assert known["conversation"][-1]["source"] == "Knowledge base"
    assert known["requests"] == []
    unknown = act(client, token, action="ask", scenario="bridal").json
    assert unknown["conversation"][-1]["source"] == "Escalated"
    req = unknown["requests"][0]
    assert req["status"] == "pending"
    assert len(act(client, token, action="ask", scenario="bridal").json["requests"]) == 1
    assert act(client, b["token"], action="resolve", id=req["id"]).status_code == 409
    approved = act(client, token, action="resolve", id=req["id"]).json
    assert approved["requests"][0]["status"] == "resolved"
    assert "no message sent" in approved["conversation"][-1]["source"]
    assert len(approved["knowledge"]) == 13
    assert act(client, token, action="resolve", id=req["id"]).status_code == 409
    learned = act(client, token, action="ask", scenario="bridal").json
    assert learned["conversation"][-1]["source"] == "Knowledge base"
    assert learned["conversation"][-1]["reply"] == req["proposed"]
    assert len(act(client, b["token"], action="ask", scenario="bridal").json["knowledge"]) == 12
    reset = act(client, token, action="reset").json
    assert not reset["requests"] and not reset["conversation"] and len(reset["knowledge"]) == 12


def test_public_controls():
    c = create_app().test_client()
    token = session(c)["token"]
    assert c.post("/api/session", json={}, headers={"Origin":"https://other.test"}).status_code == 400
    assert c.post("/api/action", json={"action":"reset"}, headers={"Origin":"https://other.test"}).status_code == 403
    assert act(c, "wrong", action="reset").status_code == 401
    assert act(c, token, action="ask", scenario="arbitrary customer information").status_code == 400
    assert act(c, token, action="ask", scenario="hours", text="extra").status_code == 400
    for name in ("/debug/kb-check", "/api/knowledge", "/api/requests"):
        assert c.get(name).status_code == 404
    assert "frame-ancestors 'none'" in c.get("/").headers["Content-Security-Policy"]
    assert c.get("/").headers["Cache-Control"] == "no-store"


def test_expiry_and_capacity():
    now = [10]
    c = create_app(ttl=5, capacity=1, clock=lambda: now[0]).test_client()
    token = session(c)["token"]
    assert c.post("/api/session", json={}, headers={"Origin":ORIGIN}).status_code == 429
    now[0] += 5
    assert act(c, token, action="reset").status_code == 401
    assert session(c)["token"] != token


def test_local_dashboard(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from web import dashboard
    monkeypatch.setattr(dashboard, "db", Database(tmp_path / "private.db"))
    c = dashboard.app.test_client()
    monkeypatch.delenv("SUPERVISOR_PASSWORD", raising=False)
    assert c.get("/").status_code == 503
    password = "test-password-123456"
    monkeypatch.setenv("SUPERVISOR_PASSWORD", password)
    assert c.get("/").status_code == 401
    h = {"Authorization": "Basic " + base64.b64encode(("supervisor:" + password).encode()).decode()}
    assert c.get("/", headers=h).status_code == 200
    assert c.get("/", headers=h, environ_overrides={"REMOTE_ADDR":"192.0.2.10"}).status_code == 403
    req = dashboard.db.create_help_request("Example request?", "test")
    url = "/api/requests/" + req + "/answer"
    assert c.post(url, json={"answer":"Example answer"}, headers=h).status_code == 403
    h["Origin"] = "http://localhost"
    response = c.post(url, json={"answer":"Example answer"}, headers=h)
    assert response.status_code == 200 and response.json["sms"]["status"] == "simulated"
    assert dashboard.db.get_answer("Example request?") == "Example answer"
    assert c.post(url, json={"answer":"Changed"}, headers=h).status_code == 409
