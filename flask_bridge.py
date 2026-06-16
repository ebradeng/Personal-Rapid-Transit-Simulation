import logging
from flask import Flask, request, jsonify
from threading import Lock, Thread

logging.getLogger("werkzeug").setLevel(logging.ERROR)

app = Flask(__name__)

ride_lock = Lock()

ride_state = {
    "status": "idle",
    "message": "No active ride request.",
    "pickup": None,
    "dropoff": None,
    "assigned_pod": None,
    "cancel_requested": False,
}

_request_queue  = None
_normalize_stop = None

def init(request_queue, normalize_stop_name):
    global _request_queue, _normalize_stop
    _request_queue  = request_queue
    _normalize_stop = normalize_stop_name

def update_ride_state(**kwargs):
    with ride_lock:
        ride_state.update(kwargs)

def get_ride_state():
    with ride_lock:
        return dict(ride_state)

def reset_ride_state():
    with ride_lock:
        ride_state.update({
            "status": "idle",
            "message": "No active ride request.",
            "pickup": None,
            "dropoff": None,
            "assigned_pod": None,
            "cancel_requested": False,
        })

def start_flask_thread(port=5000):
    t = Thread(
        target=lambda: app.run(host="0.0.0.0", port=port, use_reloader=False),
        daemon=True
    )
    t.start()
    print(f"[FLASK] Server running on http://0.0.0.0:{port}")

def _base(s):
    return s.replace("AMBIGUOUS:", "") if isinstance(s, str) and s.startswith("AMBIGUOUS:") else s

@app.route('/request_ride', methods=['POST'])
def request_ride():
    data    = request.get_json() or {}
    pickup  = data.get('pickup_station')
    dropoff = data.get('dropoff_station')
    if not pickup or not dropoff:
        return jsonify({"success": False, "error": "pickup_station and dropoff_station are required"}), 400
    if pickup == dropoff:
        return jsonify({"success": False, "error": "Pickup and dropoff must be different"}), 400
    normalized_pickup  = _normalize_stop(pickup)
    normalized_dropoff = _normalize_stop(dropoff)
    if normalized_pickup is None:
        return jsonify({"success": False, "error": f"Invalid pickup stop: {pickup}"}), 400
    if normalized_dropoff is None:
        return jsonify({"success": False, "error": f"Invalid dropoff stop: {dropoff}"}), 400
    if _base(normalized_pickup) == _base(normalized_dropoff):
        return jsonify({"success": False, "error": "Pickup and dropoff must be different"}), 400
    update_ride_state(
        status="pickup",
        message=f'Pod Enroute to "{_base(normalized_pickup)}" For Pickup',
        pickup=normalized_pickup,
        dropoff=normalized_dropoff,
        assigned_pod=None,
        cancel_requested=False,
    )
    _request_queue.put(('REQUEST', normalized_pickup, normalized_dropoff, None))
    return jsonify({"success": True}), 200

@app.route('/ride_status', methods=['GET'])
def ride_status():
    return jsonify(get_ride_state()), 200

@app.route('/cancel_ride', methods=['POST'])
def cancel_ride():
    update_ride_state(
        status="cancelled",
        message="Ride request cancelled.",
        cancel_requested=True,
    )
    return jsonify({"success": True}), 200

@app.route('/review', methods=['POST'])
def review():
    data = request.get_json() or {}
    print("[REVIEW]", data)
    return jsonify({"success": True}), 200