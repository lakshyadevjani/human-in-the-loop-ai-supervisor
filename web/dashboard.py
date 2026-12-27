from flask import Flask, render_template, request, jsonify, redirect, url_for, abort, Response
from secrets import compare_digest
import logging
import sys
import os
from datetime import datetime

# Add parent directory to path so imports work when run from web/ subdirectory
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from database.db import Database

logger = logging.getLogger(__name__)

# Configure Flask to look for templates in parent directory's templates folder
app = Flask(__name__, template_folder=os.path.join(os.path.dirname(__file__), '..', 'supervisor', 'templates'))
db = Database()

# This private dashboard is only for the local voice operator.
app.config.update(MAX_CONTENT_LENGTH=16384, TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"])

@app.before_request
def protect_local_dashboard():
    if request.remote_addr not in {"127.0.0.1", "::1"}:
        abort(403)
    password = os.environ.get("SUPERVISOR_PASSWORD", "")
    if len(password) < 16:
        return Response("Set SUPERVISOR_PASSWORD (at least 16 characters) before using the local dashboard.", 503)
    auth = request.authorization
    if not auth or not compare_digest((auth.username or "").encode(), b"supervisor") or not compare_digest((auth.password or "").encode(), password.encode()):
        return Response("Authentication required", 401, {"WWW-Authenticate": 'Basic realm="Local supervisor"'})
    if request.method == "POST" and request.headers.get("Origin") != request.host_url.rstrip("/"):
        abort(403)

@app.after_request
def local_headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response

def simulate_sms_callback(phone_number, question, answer):
    """Preview only; never dispatch or log customer content."""
    return {"status": "simulated", "message": "Callback preview only; no SMS sent."}

@app.route('/')
def dashboard():
    """Main supervisor dashboard"""
    try:
        # Get all pending requests - show ALL pending
        pending_requests = db.get_pending_requests()
        
        # Get stats - count both 'resolved' and 'delivered' as resolved
        all_requests = db.get_all_requests()
        resolved_count = len([r for r in all_requests if r.get('status') in ('resolved', 'delivered')])
        pending_count = len([r for r in all_requests if r.get('status') == 'pending'])
        
        stats = {
            'total_requests': len(all_requests),
            'resolved_requests': resolved_count,
            'pending_requests': pending_count,
            'resolution_rate': (resolved_count / len(all_requests) * 100) if all_requests else 0
        }
        
        logger.info(f"📊 Dashboard stats: Total={len(all_requests)}, Resolved={resolved_count}, Pending={pending_count}, Rate={stats['resolution_rate']:.1f}%")
        
        knowledge_base = db.get_knowledge_base()
        return render_template('dashboard.html', 
                             pending_requests=pending_requests,
                             stats=stats,
                             knowledge_base=knowledge_base,
                             app_name='Glamour Salon Supervisor')
    except Exception as e:
        logger.error("Local dashboard operation failed")
        return render_template('error.html', error='Error loading dashboard'), 500

@app.route('/request/<request_id>', methods=['GET', 'POST'])
def request_detail(request_id):
    """Display a single help request for answering"""
    try:
        # Handle POST
        if request.method == 'POST':
            answer = request.form.get('answer')
            if not answer or not answer.strip() or len(answer) > 4000:
                return render_template('error.html', error='Answer cannot be empty'), 400
            
            if not db.resolve_request(request_id, answer):
                return render_template('error.html', error='Request is no longer pending'), 409

            # Redirect back to dashboard
            return redirect(url_for('dashboard'))
        
        # Handle GET
        all_requests = db.get_all_requests()
        help_request = next((r for r in all_requests if r['id'] == request_id), None)
        
        if not help_request:
            return render_template('error.html', error='Request not found'), 404
        
        return render_template('request_detail.html',
                             request=help_request,
                             app_name='Glamour Salon Supervisor')
    except Exception as e:
        logger.error("Local dashboard operation failed")
        return render_template('error.html', error='Internal error'), 500

@app.route('/api/requests', methods=['GET'])
def get_requests():
    """API endpoint to get pending requests that need supervisor attention"""
    try:
        pending = db.get_pending_requests()
        return jsonify([dict(r) for r in pending])
    except Exception as e:
        logger.error("Local dashboard operation failed")
        return jsonify({'error': 'Internal error'}), 500

@app.route('/api/requests/<request_id>/answer', methods=['POST'])
def answer_request(request_id):
    """API endpoint to answer a request"""
    try:
        data = request.get_json(silent=True)
        answer = data.get("answer") if isinstance(data, dict) else None
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 4000:
            return jsonify({"error": "A non-empty answer of at most 4000 characters is required"}), 400
        if not db.resolve_request(request_id, answer):
            return jsonify({"error": "Request is no longer pending"}), 409
        return jsonify({"status": "success", "sms": simulate_sms_callback(None, None, None)})

    except Exception as e:
        logger.error("Local dashboard operation failed")
        return jsonify({'error': 'Internal error'}), 500

@app.route('/api/knowledge', methods=['GET'])
def get_knowledge():
    """Get all knowledge base entries"""
    try:
        kb = db.get_knowledge_base()
        return jsonify([{'question': q, 'answer': a} for q, a in kb.items()])
    except Exception as e:
        logger.error("Local dashboard operation failed")
        return jsonify({'error': 'Internal error'}), 500

@app.route('/history')
def history():
    """View history of all requests"""
    try:
        all_requests = db.get_all_requests()
        
        # Debug: Log what we're getting
        logger.info(f"📋 All requests from DB: {len(all_requests)}")
        for req in all_requests:
            logger.info(f"  - ID: {req.get('id')}, Status: {req.get('status')}")
        
        # Separate by status - NO FILTERING, show everything
        resolved = [r for r in all_requests if r.get('status') == 'resolved']
        pending = [r for r in all_requests if r.get('status') == 'pending']
        delivered = [r for r in all_requests if r.get('status') == 'delivered']
        
        # Count resolved + delivered as "resolved"
        total_resolved = len(resolved) + len(delivered)
        
        stats = {
            'total_requests': len(all_requests),
            'resolved_requests': total_resolved,
            'pending_requests': len(pending),
            'resolution_rate': (total_resolved / len(all_requests) * 100) if all_requests else 0
        }
        
        logger.info(f"📊 History stats: Total={len(all_requests)}, Resolved={total_resolved} (resolved={len(resolved)}, delivered={len(delivered)}), Pending={len(pending)}")
        
        # Combine resolved and delivered for display
        all_resolved = resolved + delivered
        
        return render_template('history.html',
                             resolved_requests=all_resolved,
                             pending_requests=pending,
                             stats=stats,
                             app_name='Glamour Salon Supervisor')
    except Exception as e:
        logger.error("Local dashboard operation failed")
        return render_template('error.html', error='Internal error'), 500

@app.route('/api/history')
def get_history():
    """API endpoint to get all requests"""
    try:
        all_requests = db.get_all_requests()
        
        resolved = [dict(r) for r in all_requests if r.get('status') == 'resolved']
        pending = [dict(r) for r in all_requests if r.get('status') == 'pending']
        
        return jsonify({
            'total': len(all_requests),
            'resolved': resolved,
            'pending': pending
        })
    except Exception as e:
        logger.error("Local dashboard operation failed")
        return jsonify({'error': 'Internal error'}), 500

def run_web_server():
    """Run the web server"""
    logging.basicConfig(level=logging.INFO)
    logger.info("🌐 Starting supervisor dashboard on http://localhost:5000")
    app.run(host='127.0.0.1', port=5000, debug=False)

if __name__ == '__main__':
    run_web_server()
