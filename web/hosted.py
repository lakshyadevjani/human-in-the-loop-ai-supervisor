"""Public, fictional text lab using the same SQLite escalation/learning engine.

One worker is intentional: each guest database is process-local and expires.
No provider SDKs, customer data, external messages, or phone access.
"""
import os
import secrets
import time
from collections import OrderedDict
from threading import RLock

from flask import Flask, jsonify, render_template, request
from database.db import Database

SCENARIOS = {
    "hours": ("What are your hours?", None),
    "haircut": ("How much is a haircut?", None),
    "services": ("What services do you offer?", None),
    "bridal": ("Do you offer bridal hair trials?", "In this fictional salon, bridal trials are offered by appointment."),
    "access": ("Is there a quiet appointment option?", "In this fictional salon, quiet appointments can be requested in advance."),
    "consult": ("Do you offer virtual consultations?", "In this fictional salon, virtual consultations are available by reservation."),
}


def create_app(*, origin=None, ttl=1800, capacity=64, clock=time.monotonic):
    app = Flask(__name__, template_folder="templates", static_folder="static")
    public_origin = (origin or os.getenv("SUPERVISOR_PUBLIC_ORIGIN", "http://127.0.0.1:5000")).rstrip("/")
    app.config["MAX_CONTENT_LENGTH"] = 2048
    guests = OrderedDict()
    lock = RLock()
    creations = []

    @app.after_request
    def headers(response):
        response.headers.update({
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        })
        return response

    @app.errorhandler(413)
    def too_large(_):
        return jsonify(error="Request too large"), 413

    def prune():
        now = clock()
        for key, guest in list(guests.items()):
            if now - guest["seen"] >= ttl:
                guests.pop(key)["db"].close()

    def state(guest):
        db = guest["db"]
        return {
            "conversation": guest["conversation"],
            "requests": [
                {"id": r["id"], "question": r["question"], "status": r["status"],
                 "answer": r["supervisor_answer"],
                 "proposed": next((a for q, a in SCENARIOS.values() if q == r["question"]), None)}
                for r in db.get_all_requests()
            ],
            "knowledge": db.get_knowledge_base(),
        }

    def valid_post():
        return request.headers.get("Origin") == public_origin and request.is_json

    @app.get("/")
    def index():
        return render_template("hosted.html", scenarios=SCENARIOS)

    @app.get("/health")
    def health():
        return jsonify(status="ok", mode="fictional-text")

    @app.post("/api/session")
    def session():
        if not valid_post() or request.get_json(silent=True) != {}:
            return jsonify(error="Invalid session request"), 400
        with lock:
            prune()
            now = clock()
            creations[:] = [stamp for stamp in creations if now - stamp < 60]
            if len(creations) >= 120 or len(guests) >= capacity:
                return jsonify(error="Lab is busy. Please try again later."), 429
            creations.append(now)
            token = secrets.token_urlsafe(32)
            guest = {"db": Database(":memory:"), "seen": now, "conversation": []}
            guests[token] = guest
            return jsonify(token=token, **state(guest)), 201

    @app.post("/api/action")
    def action():
        if not valid_post():
            return jsonify(error="Invalid origin or content type"), 403
        token = request.headers.get("Authorization", "")
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get("action"), str):
            return jsonify(error="Invalid action"), 400
        with lock:
            prune()
            key = token.removeprefix("Bearer ") if token.startswith("Bearer ") else ""
            guest = guests.get(key)
            if guest is None:
                return jsonify(error="Session expired. Start a new session."), 401
            db = guest["db"]
            operation = data["action"]
            if operation == "reset" and set(data) == {"action"}:
                db.close()
                guest["db"] = Database(":memory:")
                guest["conversation"] = []
            elif operation == "ask" and set(data) == {"action", "scenario"}:
                scenario = data["scenario"]
                if not isinstance(scenario, str) or scenario not in SCENARIOS:
                    return jsonify(error="Choose a predefined fictional question"), 400
                if len(guest["conversation"]) >= 60:
                    return jsonify(error="Conversation limit reached; reset the lab"), 429
                question, _ = SCENARIOS[scenario]
                answer = db.get_answer(question)
                if answer is None:
                    pending = next((r for r in db.get_pending_requests() if r["question"] == question), None)
                    if not pending:
                        db.create_help_request(question, "fictional-caller")
                    answer = "I need to check with my supervisor. Your question is in the review queue."
                    source = "Escalated"
                else:
                    source = "Knowledge base"
                guest["conversation"].append({"question": question, "reply": answer, "source": source})
            elif operation == "resolve" and set(data) == {"action", "id"} and isinstance(data["id"], str):
                req = next((r for r in db.get_pending_requests() if r["id"] == data["id"]), None)
                if req is None:
                    return jsonify(error="Request is no longer pending"), 409
                answer = next((a for q, a in SCENARIOS.values() if q == req["question"]), None)
                if not answer or not db.resolve_request(req["id"], answer):
                    return jsonify(error="Request is no longer pending"), 409
                guest["conversation"].append({"question": req["question"], "reply": answer,
                                              "source": "Supervisor callback preview · no message sent"})
            else:
                return jsonify(error="Invalid action"), 400
            guest["seen"] = clock()
            return jsonify(**state(guest))

    return app
