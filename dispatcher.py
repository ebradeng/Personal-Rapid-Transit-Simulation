import re
import traci
import traci.constants as tc
import random
import time
import sys
import threading
import uuid
import heapq
from queue import Queue
import kpi_logger as kpi
import flask_bridge

def _simstep():
    try:
        return int(traci.simulation.getTime() / STEP_SIZE)
    except Exception:
        return 0

SUMO_BINARY = "sumo-gui"
CONFIG_FILE  = "osm.sumocfg"

BUS_STOPS = {
    "north_oshawa_trellis_stop":        "-E0",
    "north_oshawa_costco_stop_1":       "E5",
    "north_oshawa_costco_stop_2":       "E8",
    "uc_tower_stop_1":                  "E41",
    "uc_tower_stop_2":                  "E33",
    "campus_ice_center_stop":           "E175",
    "northern_dancer_stop":             "E63",
    "britannia_west_stop_1":            "E67",
    "britannia_west_stop_2":            "E70",
    "campus_farm_stop":                 "E83",
    "sirc_stop":                        "-E141",
    "ub_stop":                          "E194",
    "durham_college_stop":              "E74",
    "campus_library_stop":              "E162",
    "campus_rec_stop_1":                "E209",
    "campus_rec_stop_2":                "E212",
    "south_village_stop":               "E204",
    "windfields_farm_stop":             "E220",
    "britannia_east_stop":              "E224",
    "northern_dancer_ps_stop":          "E229",
    "conlin_stevenson_stop_1":          "E236",
    "conlin_stevenson_stop_2":          "E239",
    "sikorski_hall_stop":               "E273",
    "taunton_stevenson_stop_1":         "E278",
    "taunton_stevenson_stop_2":         "E281",
    "taunton_thornton_stop_1":          "E323",
    "taunton_thornton_stop_2":          "E326",
    "ummah_foundation_stop_1":          "E332",
    "ummah_foundation_stop_2":          "E335",
    "conlin_simcoe_stop_1":             "E354",
    "conlin_simcoe_stop_2":             "E351",
    "east_residence_stop_1":            "E378",
    "east_residence_stop_2":            "E375",
    "taunton_simcoe_stop_1":            "E412",
    "taunton_simcoe_stop_2":            "E408",
    "taunton_somerville_stop":          "E424",
    "conlin_ritson_stop":               "E511",
    "conlin_riverton_stop_1":           "E570",
    "conlin_riverton_stop_2":           "E573",
    "delpark_stop_1":                   "E581",
    "delpark_stop_2":                   "E578",
    "jeanne_sauve_ps_stop_1":           "E605",
    "jeanne_sauve_ps_stop_2":           "E608",
    "coldstream_ritson_stop_1":         "E622",
    "coldstream_ritson_stop_2":         "E619",
    "taunton_ritson_stop_1":            "E216",
    "taunton_ritson_stop_2":            "E180",
    "smart_centers_plaza_north_stop_1": "E540",
    "smart_centers_plaza_north_stop_2": "E537",
    "smart_centers_plaza_west_stop_1":  "E649",
    "smart_centers_plaza_west_stop_2":  "E646",
    "taunton_wilson_stop":              "E699",
    "nebs_stop_1":                      "E705",
    "nebs_stop_2":                      "E708",
    "taunton_clearbrook_stop_1":        "E717",
    "taunton_clearbrook_stop_2":        "E714",
    "taunton_harmony_stop_1":           "E742",
    "taunton_harmony_stop_2":           "E746",
    "smart_centers_plaza_south_stop_1": "E763",
    "smart_centers_plaza_south_stop_2": "E767",
    "taunton_grandview_stop_1":         "E793",
    "taunton_grandview_stop_2":         "E790",
    "coldstream_park_stop":             "E827",
    "townline_trellis_stop":            "E850"
}

POD_COUNT = 50
PODS = [f"pod{i}" for i in range(1, POD_COUNT + 1)]
SPAWN_EDGES = ["E850", "E0"]

ALL_EDGES = set()

PLATOON_GAP               = 3.0
PLATOON_DELAY             = 0.3
PLATOON_MAX_CATCHUP_BONUS = 1.5
PLATOON_ACCEL_STEP        = 0.3
PLATOON_DECEL_STEP        = 0.8
STOP_DURATION             = 5.0
PLATOON_SLOW_SPEED        = 2.0
STEP_SIZE                 = 0.1

BIDI_TRACK_EDGES = {"E204"}

blocked_edges = set()
request_queue = Queue()

pod_states = {}

platoons = {}

_edge_graph  = {}
_edge_coords = {}
_bidi_entry_edges = set()
_bidi_exit_edges  = set()

def build_edge_graph():
    global _edge_graph, _edge_coords
    _edge_graph  = {}
    _edge_coords = {}
    try:
        for lane_id in traci.lane.getIDList():
            edge_id = lane_id.rsplit('_', 1)[0]
            if edge_id not in _edge_graph:
                _edge_graph[edge_id] = set()
            for link in traci.lane.getLinks(lane_id):
                target_edge = link[0].rsplit('_', 1)[0]
                _edge_graph[edge_id].add(target_edge)
            if edge_id not in _edge_coords:
                try:
                    shape = traci.lane.getShape(lane_id)
                    if shape:
                        mx = sum(p[0] for p in shape) / len(shape)
                        my = sum(p[1] for p in shape) / len(shape)
                        _edge_coords[edge_id] = (mx, my)
                except Exception:
                    pass
        _edge_graph = {k: list(v) for k, v in _edge_graph.items()}
        ALL_EDGES.update(_edge_graph.keys())
        print(f"[GRAPH] Built edge graph: {len(_edge_graph)} edges, "
              f"{sum(len(v) for v in _edge_graph.values())} connections")
    except Exception as e:
        print(f"[WARNING] Could not build edge graph: {e}")
        _edge_graph  = {}
        _edge_coords = {}

def init_bidi_tracking():
    global _bidi_entry_edges, _bidi_exit_edges
    _bidi_entry_edges = set()
    _bidi_exit_edges  = set()
    for edge, neighbors in _edge_graph.items():
        if any(t in BIDI_TRACK_EDGES for t in neighbors):
            _bidi_entry_edges.add(edge)
    for track_edge in BIDI_TRACK_EDGES:
        for neighbor in _edge_graph.get(track_edge, []):
            _bidi_exit_edges.add(neighbor)
    print(f"[BIDI] Tracking bidi track edges : {BIDI_TRACK_EDGES}")
    print(f"[BIDI] Discovered entry edges    : {_bidi_entry_edges}")
    print(f"[BIDI] Discovered exit edges     : {_bidi_exit_edges}")

def _is_passenger_stop(pod, edge):
    req_info = pod_states[pod].get("request")
    if not req_info:
        return False
    req_edge  = BUS_STOPS.get(req_info[0], "")
    dest_edge = BUS_STOPS.get(req_info[1], "")
    return edge == req_edge or edge == dest_edge

def _release_bidi_stop(pod, label):
    try:
        stops = traci.vehicle.getStops(pod)
        if stops:
            stop      = stops[0]
            stop_edge = stop.lane.split('_')[0]
            traci.vehicle.setStop(pod, stop_edge, pos=0, duration=0, flags=2)
            print(f"[BIDI] Released {pod} from {label} stop on {stop_edge}")
    except Exception as e:
        print(f"[BIDI] Error releasing {pod} from {label}: {e}")

def manage_bidi_signals(current_vehicles):
    pods_on_track = [
        pod for pod in PODS
        if pod in current_vehicles
        and traci.vehicle.getRoadID(pod).split('_')[0] in BIDI_TRACK_EDGES
    ]

    for pod in PODS:
        if pod not in current_vehicles:
            continue
        if not traci.vehicle.isStopped(pod):
            continue
        road = traci.vehicle.getRoadID(pod).split('_')[0]
        if road not in _bidi_exit_edges:
            continue
        if _is_passenger_stop(pod, road):
            continue
        _release_bidi_stop(pod, "exit")

    if pods_on_track:
        return

    for pod in PODS:
        if pod not in current_vehicles:
            continue
        if not traci.vehicle.isStopped(pod):
            continue
        road = traci.vehicle.getRoadID(pod).split('_')[0]
        if road not in _bidi_entry_edges:
            continue
        if _is_passenger_stop(pod, road):
            continue
        _release_bidi_stop(pod, "entry")

def _heuristic(edge_a, edge_b):
    ca = _edge_coords.get(edge_a)
    cb = _edge_coords.get(edge_b)
    if ca is None or cb is None:
        return 0.0
    return ((ca[0] - cb[0]) ** 2 + (ca[1] - cb[1]) ** 2) ** 0.5

def astar_route(from_edge, to_edge):
    if not _edge_graph:
        return []
    if from_edge == to_edge:
        return [from_edge]
    if from_edge in blocked_edges or to_edge in blocked_edges:
        return []
    open_set = []
    heapq.heappush(open_set, (_heuristic(from_edge, to_edge), 0, from_edge, [from_edge]))
    visited = {}
    while open_set:
        f, g, current, path = heapq.heappop(open_set)
        if current in visited and visited[current] <= g:
            continue
        visited[current] = g
        for neighbour in _edge_graph.get(current, []):
            if neighbour in blocked_edges:
                continue
            new_g = g + 1
            if neighbour in visited and visited[neighbour] <= new_g:
                continue
            new_path = path + [neighbour]
            if neighbour == to_edge:
                return new_path
            heapq.heappush(open_set, (new_g + _heuristic(neighbour, to_edge), new_g, neighbour, new_path))
    return []

def compute_route(from_edge, to_edge):
    import time as _wall
    _t0 = _wall.perf_counter()
    if blocked_edges:
        route = astar_route(from_edge, to_edge)
        kpi.log_route_compute(_wall.perf_counter() - _t0, method="astar", success=bool(route))
        if route:
            return route
        print(f"[WARNING] A* found no route from {from_edge} → {to_edge} "
              f"(blocked: {blocked_edges})")
        return []
    try:
        route = traci.simulation.findRoute(from_edge, to_edge, vType="cable_car").edges
        kpi.log_route_compute(_wall.perf_counter() - _t0, method="findRoute", success=bool(route))
        if route:
            return list(route)
        print(f"[WARNING] findRoute returned empty for {from_edge} → {to_edge}")
        return []
    except Exception as e:
        kpi.log_route_compute(_wall.perf_counter() - _t0, method="findRoute", success=False)
        print(f"[WARNING] Route calculation from {from_edge} to {to_edge} failed: {e}")
        return []

def get_vehicle_edge(pod_id):
    try:
        edge = traci.vehicle.getRoadID(pod_id)
        if not edge or edge.startswith(':'):
            route = traci.vehicle.getRoute(pod_id)
            return route[0] if route else SPAWN_EDGES[0]
        return edge
    except Exception as e:
        print(f"[WARNING] Could not get edge for {pod_id}: {e}")
        try:
            route = traci.vehicle.getRoute(pod_id)
            if route:
                for edge in route:
                    if not edge.startswith('-') and not edge.startswith(':'):
                        return edge
                return route[0]
        except:
            pass
        return SPAWN_EDGES[0]

def normalize_stop_name(user_input):
    user_input_lower = user_input.lower().replace(" ", "_")
    for stop in BUS_STOPS.keys():
        if stop.lower() == user_input_lower:
            return stop
    if not user_input_lower.endswith("_stop"):
        with_stop = user_input_lower + "_stop"
        for stop in BUS_STOPS.keys():
            if stop.lower() == with_stop:
                return stop
    candidates = [s for s in BUS_STOPS.keys()
                  if s.lower().startswith(user_input_lower)]
    if not candidates:
        candidates = [s for s in BUS_STOPS.keys()
                      if user_input_lower in s.lower()]
    if not candidates:
        return None
    bases = set()
    for c in candidates:
        base = re.sub(r'_[12]$', '', c)
        bases.add(base)
    if len(bases) == 1 and len(candidates) > 1:
        base = next(iter(bases))
        return f"AMBIGUOUS:{base}"
    return candidates[0]

def resolve_directional_stop(ambiguous: str, from_edge: str) -> str:
    base = ambiguous.replace("AMBIGUOUS:", "")
    variants = sorted([s for s in BUS_STOPS.keys()
                       if re.match(rf'^{re.escape(base)}_[12]$', s)])
    if not variants:
        if base in BUS_STOPS:
            return base
        print(f"[WARN] Could not resolve ambiguous stop '{base}'")
        return base
    if len(variants) == 1:
        return variants[0]
    best_stop   = None
    best_length = float('inf')
    for stop in variants:
        edge  = BUS_STOPS[stop]
        route = compute_route(from_edge, edge)
        if route and len(route) < best_length:
            best_length = len(route)
            best_stop   = stop
    if best_stop:
        print(f"[DIRECTION] Resolved '{base}' → '{best_stop}' "
              f"(route length {best_length} from {from_edge})")
        return best_stop
    print(f"[WARN] Could not route to any variant of '{base}', defaulting to {variants[0]}")
    return variants[0]

def resolve_stops_for_request(pod_id: str, pickup: str, destination: str) -> tuple:
    try:
        from_edge = get_vehicle_edge(pod_id)
        if '_' in from_edge:
            from_edge = from_edge.split('_')[0]
        if from_edge in SPAWN_EDGES or from_edge.startswith(':'):
            from_edge = SPAWN_EDGES[0]
    except Exception:
        from_edge = SPAWN_EDGES[0]
    if isinstance(pickup, str) and pickup.startswith("AMBIGUOUS:"):
        pickup = resolve_directional_stop(pickup, from_edge)
    pickup_edge = BUS_STOPS.get(pickup, from_edge)
    if isinstance(destination, str) and destination.startswith("AMBIGUOUS:"):
        destination = resolve_directional_stop(destination, pickup_edge)
    return pickup, destination

def assign_pod_route(pod_id, req_stop, dest_stop):
    current_edge = get_vehicle_edge(pod_id)
    if '_' in current_edge:
        current_edge = current_edge.split('_')[0]
    req_edge  = BUS_STOPS[req_stop]
    dest_edge = BUS_STOPS[dest_stop]
    r1 = compute_route(current_edge, req_edge)
    if not r1:
        print(f"[ERROR] No route from {current_edge} to {req_edge}")
        return False
    r2 = compute_route(req_edge, dest_edge)
    if not r2:
        print(f"[ERROR] No route from {req_edge} to {dest_edge}")
        return False
    if r2 and r1 and r2[0] == r1[-1]:
        r2 = r2[1:]
    final_route = r1 + r2
    if not final_route:
        print(f"[ERROR] Empty route for {pod_id}")
        return False
    final_route = [e.split('_')[0] if '_' in e else e for e in final_route]
    deduped = []
    for e in final_route:
        if not deduped or e != deduped[-1]:
            deduped.append(e)
    final_route = deduped
    for label, edge in [("pickup", req_edge), ("dest", dest_edge)]:
        if edge not in final_route:
            print(f"[ERROR] {label} edge {edge} not in computed route")
            return False
    try:
        for stop in traci.vehicle.getStops(pod_id):
            try:
                stop_edge = stop.lane.split('_')[0]
                traci.vehicle.setStop(pod_id, stop_edge, pos=0, duration=0, flags=2)
            except:
                pass
        traci.vehicle.setRoute(pod_id, final_route)
    except Exception as e:
        print(f"[ERROR] Failed to set route: {e}")
        import traceback
        traceback.print_exc()
        return False
    try:
        traci.vehicle.setStop(pod_id, req_edge,  pos=5, duration=5, flags=0)
        traci.vehicle.setStop(pod_id, dest_edge, pos=5, duration=5, flags=0)
    except Exception as e:
        print(f"[ERROR] Failed to set stops: {e}")
        return False
    return True

def respawn_pod(pod_id, req_stop, dest_stop):
    try:
        req_edge  = BUS_STOPS[req_stop]
        dest_edge = BUS_STOPS[dest_stop]
        if pod_id in traci.vehicle.getIDList():
            try:
                traci.vehicle.remove(pod_id)
            except Exception:
                pass
        spawn_edge   = None
        route_to_req = []
        for candidate in SPAWN_EDGES:
            r = compute_route(candidate, req_edge)
            if r:
                spawn_edge   = candidate
                route_to_req = r
                break
        if spawn_edge is None:
            print(f"[ERROR] No spawn edge can reach {req_edge}")
            return False
        route_to_dest = compute_route(req_edge, dest_edge)
        if not route_to_dest:
            print(f"[ERROR] No route from {req_edge} to {dest_edge}")
            return False
        if route_to_dest and route_to_req and route_to_dest[0] == route_to_req[-1]:
            route_to_dest = route_to_dest[1:]
        full_route = route_to_req + route_to_dest
        full_route  = [e.split('_')[0] if '_' in e else e for e in full_route]
        deduped = []
        for e in full_route:
            if not deduped or e != deduped[-1]:
                deduped.append(e)
        full_route = deduped
        if req_edge not in full_route or dest_edge not in full_route:
            print(f"[ERROR] Stop edges missing from spawn route for {pod_id}")
            return False
        temp_route_id = f"r_{pod_id}_{uuid.uuid4().hex[:6]}"
        try:
            traci.route.add(temp_route_id, full_route)
        except Exception as e:
            print(f"[ERROR] Could not create route for {pod_id}: {e}")
            return False
        try:
            traci.vehicle.add(
                vehID=pod_id,
                routeID=temp_route_id,
                typeID="cable_car",
                depart="now",
                departLane="best",
                departPos="random_free",
                departSpeed="0"
            )
        except Exception as e:
            print(f"[ERROR] vehicle.add failed for {pod_id}: {e}")
            return False
        pod_states[pod_id]["status"]     = "spawning"
        pod_states[pod_id]["request"]    = (req_stop, dest_stop)
        pod_states[pod_id]["spawn_info"] = (req_edge, dest_edge)
        pod_states[pod_id]["spawn_wait"] = 0
        print(f"✓ {pod_id} spawn queued from {spawn_edge}")
        return True
    except Exception as e:
        print(f"[ERROR] Exception during respawn of {pod_id}: {e}")
        return False

def start_circulation(pod_id):
    try:
        try:
            current_edge = get_vehicle_edge(pod_id)
            if '_' in current_edge:
                current_edge = current_edge.split('_')[0]
            if current_edge.startswith(':') or current_edge not in _edge_graph:
                current_edge = random.choice(SPAWN_EDGES)
        except Exception:
            current_edge = random.choice(SPAWN_EDGES)
        candidates = [
            e for e in _edge_graph.keys()
            if e != current_edge
            and (e.startswith('E') or e.startswith('-E'))
            and e not in blocked_edges
        ]
        dest_edge = None
        route     = []
        random.shuffle(candidates)
        for candidate in candidates[:20]:
            r = compute_route(current_edge, candidate)
            if r and len(r) > 3:
                dest_edge = candidate
                route     = r
                break
        if not route:
            for fallback in SPAWN_EDGES:
                if fallback != current_edge and fallback not in blocked_edges:
                    route = compute_route(current_edge, fallback)
                    if route:
                        dest_edge = fallback
                        break
        if not route:
            pod_states[pod_id]["status"] = "idle"
            return False
        try:
            for stop in traci.vehicle.getStops(pod_id):
                stop_edge = stop.lane.split('_')[0]
                traci.vehicle.setStop(pod_id, stop_edge, pos=0, duration=0, flags=2)
        except Exception:
            pass
        traci.vehicle.setRoute(pod_id, route)
        traci.vehicle.setSpeed(pod_id, -1)
        pod_states[pod_id]["status"] = "circulating"
        print(f"[CIRCULATE] {pod_id} {current_edge} -> {dest_edge}")
        return True
    except Exception as e:
        print(f"[ERROR] start_circulation {pod_id}: {e}")
        pod_states[pod_id]["status"] = "idle"
        return False

def repark_as_circulating(pod_id):
    try:
        pod_states[pod_id]["request"]    = None
        pod_states[pod_id]["platoon_id"] = None
        return start_circulation(pod_id)
    except Exception as e:
        print(f"[ERROR] repark_as_circulating {pod_id}: {e}")
        pod_states[pod_id]["status"] = "idle"
        return False

def smart_reroute(pod_id, current_vehicles):
    if pod_id not in current_vehicles:
        return False
    req_info = pod_states[pod_id].get("request")
    if not req_info:
        return False
    req_stop, dest_stop = req_info
    req_edge  = BUS_STOPS[req_stop]
    dest_edge = BUS_STOPS[dest_stop]
    try:
        remaining_stops = [s.lane.split('_')[0] for s in traci.vehicle.getStops(pod_id)]
    except Exception:
        remaining_stops = []
    has_pickup = req_edge  in remaining_stops
    has_dest   = dest_edge in remaining_stops
    current_edge = get_vehicle_edge(pod_id)
    if '_' in current_edge:
        current_edge = current_edge.split('_')[0]
    if current_edge in SPAWN_EDGES:
        current_edge = SPAWN_EDGES[0]
    waypoints = []
    if has_pickup:
        waypoints.append(("pickup", req_edge))
    if has_dest:
        waypoints.append(("dest", dest_edge))
    if not waypoints:
        return True
    final_route = []
    prev_edge   = current_edge
    stop_edges  = []
    for label, edge in waypoints:
        seg = compute_route(prev_edge, edge)
        if not seg:
            print(f"[ERROR] No route from {prev_edge} to {edge} ({label})")
            return False
        if final_route and seg[0] == final_route[-1]:
            seg = seg[1:]
        final_route.extend(seg)
        stop_edges.append(edge)
        prev_edge = edge
    if not final_route:
        print(f"[ERROR] Empty reroute for {pod_id}")
        return False
    final_route = [e.split('_')[0] if '_' in e else e for e in final_route]
    deduped = []
    for e in final_route:
        if not deduped or e != deduped[-1]:
            deduped.append(e)
    final_route = deduped
    for edge in stop_edges:
        if edge not in final_route:
            print(f"[ERROR] Stop edge {edge} not in rerouted path")
            return False
    try:
        for stop in traci.vehicle.getStops(pod_id):
            try:
                stop_edge = stop.lane.split('_')[0]
                traci.vehicle.setStop(pod_id, stop_edge, pos=0, duration=0, flags=2)
            except:
                pass
        traci.vehicle.setRoute(pod_id, final_route)
    except Exception as e:
        print(f"[ERROR] Failed to set reroute for {pod_id}: {e}")
        return False
    try:
        for edge in stop_edges:
            traci.vehicle.setStop(pod_id, edge, pos=5, duration=5, flags=0)
        print(f"✓ {pod_id} rerouted successfully")
        return True
    except Exception as e:
        print(f"[ERROR] Failed to set stops after reroute for {pod_id}: {e}")
        return False

def reroute_all_active_pods(current_vehicles, reason=""):
    if reason:
        print(f"\n[REROUTE] Triggered by: {reason}")
    for pod in PODS:
        if pod not in current_vehicles:
            continue
        if pod_states[pod]["status"] == "active":
            if not pod_states[pod].get("request"):
                continue
            try:
                smart_reroute(pod, current_vehicles)
                kpi.log_reroute(pod, reason, _simstep())
            except Exception as e:
                print(f"[WARNING] Could not reroute {pod}: {e}")
        elif pod_states[pod]["status"] == "circulating":
            try:
                current_route = list(traci.vehicle.getRoute(pod))
                if any(e in blocked_edges for e in current_route):
                    print(f"[REROUTE] {pod} circulation route hits blocked edge, re-routing")
                    start_circulation(pod)
            except Exception as e:
                print(f"[WARNING] Could not reroute circulating {pod}: {e}")

def _dispatch_follower_via_leader(follower, leader_edge, req_stop, dest_stop):
    follower_edge = get_vehicle_edge(follower).split('_')[0]
    req_edge  = BUS_STOPS[req_stop]
    dest_edge = BUS_STOPS[dest_stop]
    r1 = compute_route(follower_edge, leader_edge)
    r2 = compute_route(leader_edge, req_edge)
    r3 = compute_route(req_edge, dest_edge)
    if not r1 or not r2 or not r3:
        print(f"[PLATOON] Cannot route {follower} via leader {leader_edge}, using direct route")
        return assign_pod_route(follower, req_stop, dest_stop)
    full_route = r1[:]
    for seg in [r2, r3]:
        if seg and seg[0] == full_route[-1]:
            seg = seg[1:]
        full_route.extend(seg)
    full_route = [e.split('_')[0] if '_' in e else e for e in full_route]
    deduped = []
    for e in full_route:
        if not deduped or e != deduped[-1]:
            deduped.append(e)
    full_route = deduped
    for label, edge in [("leader", leader_edge), ("pickup", req_edge), ("dest", dest_edge)]:
        if edge not in full_route:
            print(f"[PLATOON] {label} edge {edge} missing from follower route, using direct")
            return assign_pod_route(follower, req_stop, dest_stop)
    try:
        for stop in traci.vehicle.getStops(follower):
            try:
                stop_edge = stop.lane.split('_')[0]
                traci.vehicle.setStop(follower, stop_edge, pos=0, duration=0, flags=2)
            except:
                pass
        traci.vehicle.setRoute(follower, full_route)
    except Exception as e:
        print(f"[ERROR] Failed to set follower {follower} route: {e}")
        return False
    try:
        traci.vehicle.setStop(follower, leader_edge, pos=5, duration=1, flags=0)
        traci.vehicle.setStop(follower, req_edge,    pos=5, duration=5, flags=0)
        traci.vehicle.setStop(follower, dest_edge,   pos=5, duration=5, flags=0)
    except Exception as e:
        print(f"[ERROR] Failed to set follower {follower} stops: {e}")
        return False
    return True

def create_platoon(num_pods, req_stop, dest_stop):
    platoon_id = str(uuid.uuid4())[:8]
    print(f"\n{'='*60}")
    print(f"CREATING PLATOON: {platoon_id}")
    print(f"Pods requested: {num_pods}")
    print(f"Route: {req_stop} → {dest_stop}")
    print(f"{'='*60}")
    available_pods = [
        pod for pod in PODS
        if pod_states[pod]["status"] in ("circulating", "idle")
        and pod_states[pod].get("platoon_id") is None
    ]
    if len(available_pods) < num_pods:
        print(f"[ERROR] Not enough idle pods. Need {num_pods}, have {len(available_pods)}")
        return False
    leader = get_idle_pod(req_stop)
    if leader is None:
        print(f"[ERROR] Could not determine leader pod")
        return False
    others = [p for p in available_pods if p != leader]
    platoon_members = [leader] + others[:num_pods - 1]
    print(f"\nPlatoon members: {platoon_members}")
    print(f"Leader: {leader} (closest to {req_stop})")
    platoons[platoon_id] = {
        "leader":         leader,
        "members":        platoon_members,
        "route":          (req_stop, dest_stop),
        "was_stopped":    {},
        "slowdown_until": {},
        "gathering":      True,
    }
    print(f"\n>>> Dispatching leader: {leader} <<<")
    current_vehicles = traci.vehicle.getIDList()
    if leader in current_vehicles:
        if not assign_pod_route(leader, req_stop, dest_stop):
            print(f"[ERROR] Failed to dispatch leader {leader}")
            return False
    else:
        if not respawn_pod(leader, req_stop, dest_stop):
            print(f"[ERROR] Failed to respawn leader {leader}")
            return False
    pod_states[leader]["status"]     = "active"
    pod_states[leader]["request"]    = (req_stop, dest_stop)
    pod_states[leader]["platoon_id"] = platoon_id
    kpi.log_trip_dispatched(leader, req_stop, dest_stop, _simstep())
    try:
        traci.vehicle.setSpeedMode(leader, 31)
        traci.vehicle.setLaneChangeMode(leader, 0)
    except:
        pass
    leader_edge = get_vehicle_edge(leader).split('_')[0]
    if leader_edge.startswith(':') or leader_edge not in _edge_graph:
        leader_edge = BUS_STOPS.get(req_stop, SPAWN_EDGES[0])
    print(f"[PLATOON] Leader rendezvous edge for followers: {leader_edge}")
    delay_steps = int(PLATOON_DELAY / STEP_SIZE)
    for i, follower in enumerate(platoon_members[1:], 1):
        print(f"\n>>> Dispatching follower {i}/{num_pods-1}: {follower} <<<")
        for _ in range(delay_steps):
            traci.simulationStep()
        current_vehicles = traci.vehicle.getIDList()
        if follower in current_vehicles:
            if not _dispatch_follower_via_leader(follower, leader_edge, req_stop, dest_stop):
                print(f"[ERROR] Failed to dispatch follower {follower}")
                continue
        else:
            if not respawn_pod(follower, req_stop, dest_stop):
                print(f"[ERROR] Failed to respawn follower {follower}")
                continue
        pod_states[follower]["status"]     = "active"
        pod_states[follower]["request"]    = (req_stop, dest_stop)
        pod_states[follower]["platoon_id"] = platoon_id
        kpi.log_trip_dispatched(follower, req_stop, dest_stop, _simstep())
        try:
            traci.vehicle.setSpeedMode(follower, 31)
            traci.vehicle.setLaneChangeMode(follower, 0)
            traci.vehicle.setTau(follower, 1)
            traci.vehicle.setMinGap(follower, 2.0)
            traci.vehicle.setImperfection(follower, 0.0)
        except Exception as e:
            print(f"[WARNING] Could not configure platooning for {follower}: {e}")
    print(f"\n✓ Platoon {platoon_id} created successfully!")
    print(f"  Members: {len(platoon_members)} pods")
    print(f"  Route: {req_stop} → {dest_stop}")
    kpi.log_platoon_created(platoon_id, platoon_members, req_stop, dest_stop, _simstep())
    for pod in platoon_members:
        kpi.log_platoon_tag(pod, platoon_id)
    return True

def print_available_stops():
    print("\n" + "="*60)
    print("AVAILABLE STOPS:")
    print("="*60)
    seen = set()
    display = []
    for stop in BUS_STOPS.keys():
        base = re.sub(r'_[12]$', '', stop)
        if base not in seen:
            seen.add(base)
            display.append(re.sub(r'_stop$', '', base))
    for i, name in enumerate(sorted(display), 1):
        print(f"{i:2d}. {name}")
    print("="*60 + "\n")

def print_available_edges():
    print("\n" + "="*60)
    print("AVAILABLE EDGES:")
    print("="*60)
    print("Forward edges:")
    for i, edge in enumerate([e for e in sorted(ALL_EDGES) if not e.startswith('-')], 1):
        status = " [BLOCKED]" if edge in blocked_edges else ""
        print(f"{i:2d}. {edge}{status}")
    print("\nReverse edges:")
    for i, edge in enumerate([e for e in sorted(ALL_EDGES) if e.startswith('-')], 1):
        status = " [BLOCKED]" if edge in blocked_edges else ""
        print(f"{i:2d}. {edge}{status}")
    print("="*60 + "\n")

def print_blocked_edges():
    print("\n" + "-"*60)
    print("BLOCKED EDGES:")
    print("-"*60)
    if blocked_edges:
        for edge in sorted(blocked_edges):
            print(f"  {edge}")
        print(f"\nTotal: {len(blocked_edges)} blocked edge(s)")
    else:
        print("  No edges currently blocked")
    print("-"*60 + "\n")

def print_pod_status():
    print("\n" + "-"*60)
    print("POD STATUS:")
    print("-"*60)
    for pod in PODS:
        status     = pod_states[pod]["status"]
        req_info   = pod_states[pod].get("request")
        platoon_id = pod_states[pod].get("platoon_id")
        status_str = f"{pod}: {status:15s}"
        if req_info:
            req, dest = req_info
            status_str += f" | Route: {req} → {dest}"
        if platoon_id:
            status_str += f" | Platoon: {platoon_id}"
        elif not req_info:
            status_str += " | Waiting for request..."
        print(status_str)
    print("-"*60 + "\n")

def print_platoons():
    print("\n" + "-"*60)
    print("ACTIVE PLATOONS:")
    print("-"*60)
    if platoons:
        for platoon_id, info in platoons.items():
            print(f"Platoon {platoon_id}:")
            print(f"  Leader:  {info['leader']}")
            print(f"  Members: {', '.join(info['members'])} ({len(info['members'])} pods)")
            print(f"  Route:   {info['route'][0]} → {info['route'][1]}")
            print()
    else:
        print("  No active platoons")
    print("-"*60 + "\n")

def _display_stop(s):
    if isinstance(s, str) and s.startswith("AMBIGUOUS:"):
        s = s[len("AMBIGUOUS:"):]
    return re.sub(r'_stop$', '', s)

def input_thread():
    print("\n" + "="*60)
    print("INTERACTIVE DISPATCHER - USER INPUT GUIDE")
    print("="*60)
    print("Single pod:   PICKUP DESTINATION")
    print("  Example: SHA vaso  or  SHA_stop vaso_stop")
    print("\nPlatoon:      platoon N PICKUP DESTINATION")
    print("  Example: platoon 3 SHA_stop vaso_stop")
    print("\nBlockage:")
    print("  block E4      - Block edge E4")
    print("  unblock E4    - Unblock edge E4")
    print("\nCommands:")
    print("  stops    - Show available stops")
    print("  edges    - Show all available edges")
    print("  blocks   - Show currently blocked edges")
    print("  status   - Show pod status")
    print("  platoons - Show active platoons")
    print("  help     - Show this help message")
    print("  quit     - Exit simulation")
    print("="*60 + "\n")
    print_available_stops()
    while True:
        try:
            user_input = input("\nEnter request or command: ").strip()
            if not user_input:
                continue
            lower = user_input.lower()
            if lower == 'quit':
                print("Exiting simulation...")
                request_queue.put(('QUIT', None, None, None))
                break
            elif lower == 'stops':
                print_available_stops();   continue
            elif lower == 'edges':
                print_available_edges();   continue
            elif lower == 'blocks':
                print_blocked_edges();     continue
            elif lower == 'status':
                print_pod_status();        continue
            elif lower == 'platoons':
                print_platoons();          continue
            elif lower == 'help':
                print("\nSingle pod:   PICKUP DESTINATION")
                print("Platoon:      platoon N PICKUP DESTINATION")
                print("block E4 / unblock E4")
                print("stops / edges / blocks / status / platoons / quit\n")
                continue
            parts = user_input.split()
            if len(parts) == 2 and parts[0].lower() == 'block':
                edge = parts[1]
                if edge in ALL_EDGES:
                    request_queue.put(('BLOCK', edge, None, None))
                    print(f"✓ Block request queued for edge {edge}")
                else:
                    print(f"[ERROR] '{edge}' is not a valid edge. Type 'edges' to see all edges.")
                continue
            elif len(parts) == 2 and parts[0].lower() == 'unblock':
                edge = parts[1]
                if edge in ALL_EDGES:
                    request_queue.put(('UNBLOCK', edge, None, None))
                    print(f"✓ Unblock request queued for edge {edge}")
                else:
                    print(f"[ERROR] '{edge}' is not a valid edge. Type 'edges' to see all edges.")
                continue
            if len(parts) >= 4 and parts[0].lower() == 'platoon':
                try:
                    num_pods    = int(parts[1])
                    pickup_raw  = parts[2]
                    dest_raw    = parts[3]
                    if num_pods < 2:
                        print("[ERROR] Platoon must have at least 2 pods"); continue
                    if num_pods > len(PODS):
                        print(f"[ERROR] Cannot create platoon of {num_pods} (only {len(PODS)} available)"); continue
                    pickup = normalize_stop_name(pickup_raw)
                    destination = normalize_stop_name(dest_raw)
                    if pickup is None:
                        print(f"[ERROR] '{pickup_raw}' is not a valid stop"); continue
                    if destination is None:
                        print(f"[ERROR] '{dest_raw}' is not a valid stop"); continue
                    def _base(s): return s.replace("AMBIGUOUS:", "") if s.startswith("AMBIGUOUS:") else s
                    if _base(pickup) == _base(destination):
                        print("[ERROR] Pickup and destination must be different"); continue
                    request_queue.put(('PLATOON', num_pods, pickup, destination))
                    print(f"✓ Platoon request added: {num_pods} pods, {_display_stop(pickup)} → {_display_stop(destination)}")
                except ValueError:
                    print("[ERROR] Invalid platoon format. Use: platoon N PICKUP DESTINATION")
                continue
            if len(parts) < 2:
                print("[ERROR] Invalid format. Provide both pickup and destination.")
                continue
            pickup      = normalize_stop_name(parts[0])
            destination = normalize_stop_name(parts[1])
            if pickup is None:
                print(f"[ERROR] '{parts[0]}' is not a valid stop. Type 'stops' to see options."); continue
            if destination is None:
                print(f"[ERROR] '{parts[1]}' is not a valid stop. Type 'stops' to see options."); continue
            if pickup == destination:
                print("[ERROR] Pickup and destination must be different."); continue
            def _base(s): return s.replace("AMBIGUOUS:", "") if s.startswith("AMBIGUOUS:") else s
            if _base(pickup) == _base(destination):
                print("[ERROR] Pickup and destination must be different."); continue
            request_queue.put(('REQUEST', pickup, destination, None))
            print(f"✓ Request added: {_display_stop(pickup)} → {_display_stop(destination)}")
        except EOFError:
            break
        except KeyboardInterrupt:
            print("\nExiting simulation...")
            request_queue.put(('QUIT', None, None, None))
            break
        except Exception as e:
            print(f"[ERROR] Input error: {e}")

def get_idle_pod(req_stop=None):
    candidates = [
        pod for pod in PODS
        if pod_states[pod]["status"] in ("circulating", "idle")
        and pod_states[pod].get("platoon_id") is None
    ]
    if not candidates:
        return None
    if req_stop is None or not _edge_coords:
        for pod in PODS:
            if pod_states[pod]["status"] == "circulating" and pod_states[pod].get("platoon_id") is None:
                return pod
        return candidates[0]
    if isinstance(req_stop, str) and req_stop.startswith("AMBIGUOUS:"):
        base = req_stop.replace("AMBIGUOUS:", "")
        pickup_edges = [BUS_STOPS[s] for s in BUS_STOPS
                        if re.match(rf'^{re.escape(base)}_[12]$', s) and s in BUS_STOPS]
    else:
        edge = BUS_STOPS.get(req_stop)
        pickup_edges = [edge] if edge else []
    if not pickup_edges:
        for pod in PODS:
            if pod_states[pod]["status"] == "circulating" and pod_states[pod].get("platoon_id") is None:
                return pod
        return candidates[0]
    pickup_coords = [_edge_coords[e] for e in pickup_edges if e in _edge_coords]
    if not pickup_coords:
        for pod in PODS:
            if pod_states[pod]["status"] == "circulating" and pod_states[pod].get("platoon_id") is None:
                return pod
        return candidates[0]
    best_pod  = None
    best_dist = float('inf')
    for pod in candidates:
        try:
            pod_edge   = get_vehicle_edge(pod).split('_')[0]
            pod_coord  = _edge_coords.get(pod_edge)
            if pod_coord is None:
                continue
            dist = min(
                ((pod_coord[0] - pc[0]) ** 2 + (pod_coord[1] - pc[1]) ** 2) ** 0.5
                for pc in pickup_coords
            )
            if dist < best_dist:
                best_dist = dist
                best_pod  = pod
        except Exception:
            pass
    return best_pod if best_pod else candidates[0]

def generate_routes_file():
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '',
        '<!-- generated on 2026-03-24 14:42:43 by Eclipse SUMO netedit Version 1.24.0',
        '-->',
        '',
        '<routes xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:noNamespaceSchemaLocation="http://sumo.dlr.de/xsd/routes_file.xsd">',
        '    <!-- Routes -->',
        '    <route id="dummy" edges="E0"/>',
        '    <!-- Vehicles, persons and containers (sorted by depart) -->',
    ]
    for i in range(1, POD_COUNT + 1):
        lines.append(f'    <vehicle id="pod{i}" type="cable_car" depart="{i:.2f}" route="dummy"/>')
    lines.append('</routes>')
    with open("routes.rou.xml", "w", encoding="UTF-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    generate_routes_file()
    print("*** Starting Interactive Dispatcher ***")
    traci.start([SUMO_BINARY, "-c", CONFIG_FILE, "--step-length", "0.1"])
    print("SUMO connected.\n")
    build_edge_graph()
    init_bidi_tracking()
    for pod in PODS:
        pod_states[pod] = {
            "status":     "waiting_spawn",
            "request":    None,
            "platoon_id": None
        }
    input_handler = threading.Thread(target=input_thread, daemon=True)
    input_handler.start()
    flask_bridge.init(request_queue, normalize_stop_name)
    flask_bridge.start_flask_thread(port=5000)
    print("\n" + "="*60)
    print("Simulation started. Pods spawning and beginning circulation...")
    print("="*60 + "\n")
    for _ in range(60):
        traci.simulationStep()
        _init_vehicles = traci.vehicle.getIDList()
        for pod in PODS:
            if pod_states[pod]["status"] == "waiting_spawn" and pod in _init_vehicles:
                start_circulation(pod)
    loaded_vehicles = traci.vehicle.getIDList()
    circ_count = sum(1 for p in PODS if pod_states[p]["status"] == "circulating")
    print(f"Circulating pods: {circ_count}/{len(PODS)}\n")
    step = 60
    kpi.set_sim_start(_simstep())
    try:
        while step < 999999:
            traci.simulationStep()
            step += 1
            try:
                delay_ms = traci.gui.getDelay("View #0")
                if delay_ms > 0:
                    time.sleep(delay_ms / 1000.0)
            except Exception:
                pass
            current_vehicles = traci.vehicle.getIDList()
            for pod in PODS:
                if pod in current_vehicles:
                    try:
                        road = traci.vehicle.getRoadID(pod).split('_')[0]
                        kpi.log_vehicle_edge(pod, road)
                    except Exception:
                        pass
            for pod in PODS:
                if pod_states[pod]["status"] == "waiting_spawn" and pod in current_vehicles:
                    start_circulation(pod)
            for pod in PODS:
                if pod_states[pod]["status"] == "circulating":
                    if pod not in current_vehicles:
                        print(f"[CIRCULATE] {pod} disappeared unexpectedly, re-initialising")
                        pod_states[pod]["status"] = "waiting_spawn"
                    else:
                        try:
                            remaining = traci.vehicle.getRoute(pod)
                            current_road = traci.vehicle.getRoadID(pod)
                            if current_road in remaining:
                                idx = list(remaining).index(current_road)
                                edges_left = len(remaining) - idx
                            else:
                                edges_left = len(remaining)
                            if edges_left <= 2:
                                start_circulation(pod)
                        except Exception:
                            pass
            for pod in PODS:
                if pod_states[pod]["status"] == "spawning":
                    if pod in current_vehicles:
                        req_edge, dest_edge = pod_states[pod]["spawn_info"]
                        try:
                            traci.vehicle.setStop(pod, req_edge,  pos=5, duration=5, flags=0)
                            traci.vehicle.setStop(pod, dest_edge, pos=5, duration=5, flags=0)
                            pod_states[pod]["status"] = "active"
                            print(f"✓ {pod} appeared and dispatched")
                        except Exception as e:
                            print(f"[ERROR] Could not configure {pod} after spawn: {e}")
                            pod_states[pod]["status"] = "idle"
                    else:
                        pod_states[pod]["spawn_wait"] = pod_states[pod].get("spawn_wait", 0) + 1
                        if pod_states[pod]["spawn_wait"] > 100:
                            print(f"[ERROR] {pod} never appeared after 100 steps, giving up")
                            pod_states[pod]["status"] = "idle"
            for pod in PODS:
                kpi.log_fleet_step(pod, pod_states[pod]["status"])
            for pod in PODS:
                if pod_states[pod]["status"] == "active" and pod in current_vehicles:
                    try:
                        road = traci.vehicle.getRoadID(pod).split('_')[0]
                        req_info = pod_states[pod].get("request")
                        if req_info:
                            req_edge = BUS_STOPS[req_info[0]]
                            dest_edge = BUS_STOPS[req_info[1]]
                            ride_state = flask_bridge.get_ride_state()
                            if road == req_edge and ride_state.get("assigned_pod") == pod and ride_state.get("status") == "pickup":
                                kpi.log_stop_arrived(pod, "pickup", _simstep())
                                flask_bridge.update_ride_state(
                                    status="dropoff",
                                    message=f'Pod Enroute to "{req_info[1].replace("AMBIGUOUS:", "")}"',
                                )
                            elif road == dest_edge and ride_state.get("assigned_pod") == pod and ride_state.get("status") == "dropoff":
                                kpi.log_stop_arrived(pod, "dest", _simstep())
                                flask_bridge.update_ride_state(
                                    status="completed",
                                    message="Thank you for riding with us",
                                    assigned_pod=None,
                                )
                    except Exception as e:
                        print(f"[STATUS UPDATE ERROR] {pod}: {e}")
            for pod in PODS:
                if pod_states[pod]["status"] == "active":
                    if pod not in current_vehicles:
                        kpi.log_trip_completed(pod, _simstep())
                        if flask_bridge.get_ride_state().get("assigned_pod") == pod:
                            flask_bridge.update_ride_state(
                                status="completed",
                                message="Thank you for riding with us",
                                assigned_pod=None,
                            )
                        repark_as_circulating(pod)
                    else:
                        try:
                            if len(traci.vehicle.getStops(pod)) == 0:
                                kpi.log_trip_completed(pod, _simstep())
                                if flask_bridge.get_ride_state().get("assigned_pod") == pod:
                                    flask_bridge.update_ride_state(
                                        status="completed",
                                        message="Thank you for riding with us",
                                        assigned_pod=None,
                                    )
                                repark_as_circulating(pod)
                        except:
                            pass
            for platoon_id, pinfo in list(platoons.items()):
                members   = pinfo["members"]
                n         = len(members)
                req_stop, dest_stop = pinfo["route"]
                req_edge  = BUS_STOPS.get(req_stop, "")
                leader_id = pinfo["leader"]
                if leader_id in current_vehicles:
                    curr_stopped = traci.vehicle.isStopped(leader_id)
                    was_stopped  = pinfo["was_stopped"].get(leader_id, False)
                    if was_stopped and not curr_stopped:
                        try:
                            stops_done = traci.vehicle.getStops(leader_id)
                            on_req = traci.vehicle.getRoadID(leader_id).split('_')[0] == req_edge
                        except Exception:
                            on_req = False
                        if on_req or (not stops_done):
                            pinfo["slow_until"] = step + int(30.0 / STEP_SIZE)
                    pinfo["was_stopped"][leader_id] = curr_stopped
                if pinfo.get("gathering"):
                    leader_id = pinfo["leader"]
                    if leader_id not in current_vehicles:
                        pinfo["gathering"] = False
                    else:
                        if not traci.vehicle.isStopped(leader_id):
                            try:
                                traci.vehicle.setSpeed(leader_id, PLATOON_SLOW_SPEED)
                            except Exception:
                                pass
                        try:
                            l_edge   = traci.vehicle.getRoadID(leader_id).split('_')[0]
                            l_coords = _edge_coords.get(l_edge)
                        except Exception:
                            l_coords = None
                        all_close = True
                        for follower in members[1:]:
                            if follower not in current_vehicles:
                                all_close = False
                                break
                            try:
                                f_edge   = traci.vehicle.getRoadID(follower).split('_')[0]
                                f_coords = _edge_coords.get(f_edge)
                            except Exception:
                                f_coords = None
                            if l_coords and f_coords:
                                dist = ((l_coords[0] - f_coords[0]) ** 2 +
                                        (l_coords[1] - f_coords[1]) ** 2) ** 0.5
                                if dist > PLATOON_GAP * 4:
                                    all_close = False
                                    break
                            else:
                                all_close = False
                                break
                        if all_close:
                            pinfo["gathering"] = False
                            for _m in members:
                                if _m in current_vehicles:
                                    try:
                                        traci.vehicle.setSpeed(_m, -1)
                                    except Exception:
                                        pass
                    continue
                for i, pod in enumerate(members):
                    if pod not in current_vehicles:
                        continue
                    if traci.vehicle.isStopped(pod):
                        traci.vehicle.setSpeed(pod, -1)
                        continue
                    try:
                        current_spd = traci.vehicle.getSpeed(pod)
                        max_spd     = traci.vehicle.getMaxSpeed(pod)
                        if i == 0:
                            if step < pinfo.get("slow_until", 0):
                                traci.vehicle.setSpeed(pod, PLATOON_SLOW_SPEED)
                            else:
                                traci.vehicle.setSpeed(pod, -1)
                            continue
                        preceding = members[i - 1]
                        if preceding not in current_vehicles:
                            traci.vehicle.setSpeed(pod, -1)
                            continue
                        pos_pod = traci.vehicle.getPosition(pod)
                        pos_pre = traci.vehicle.getPosition(preceding)
                        gap     = ((pos_pod[0] - pos_pre[0]) ** 2 +
                                   (pos_pod[1] - pos_pre[1]) ** 2) ** 0.5
                        if step % 50 == 0:
                            kpi.log_gap_sample(platoon_id, pod, gap, _simstep(), PLATOON_GAP)
                        pre_spd = traci.vehicle.getSpeed(preceding)
                        if gap > PLATOON_GAP:
                            excess  = gap - PLATOON_GAP
                            bonus   = min(excess * 0.5, PLATOON_MAX_CATCHUP_BONUS)
                            target  = min(pre_spd + bonus, max_spd)
                            new_spd = min(current_spd + PLATOON_ACCEL_STEP, target)
                            traci.vehicle.setSpeed(pod, new_spd)
                        elif gap < PLATOON_GAP * 0.5:
                            target  = max(pre_spd - 0.5, 0.0)
                            new_spd = max(current_spd - PLATOON_DECEL_STEP, target)
                            traci.vehicle.setSpeed(pod, new_spd)
                        else:
                            traci.vehicle.setSpeed(pod, -1)
                    except Exception:
                        pass
            manage_bidi_signals(current_vehicles)
            while not request_queue.empty():
                command, arg1, arg2, arg3 = request_queue.get()
                if command == 'QUIT':
                    print("Quit command received. Stopping simulation...")
                    raise KeyboardInterrupt
                elif command == 'BLOCK':
                    blocked_edges.add(arg1)
                    print(f"✓ Edge {arg1} is now BLOCKED")
                    print_blocked_edges()
                    kpi.log_block(arg1, _simstep())
                    reroute_all_active_pods(current_vehicles, reason=f"block {arg1}")
                elif command == 'UNBLOCK':
                    if arg1 in blocked_edges:
                        blocked_edges.remove(arg1)
                        print(f"✓ Edge {arg1} is now UNBLOCKED")
                        print_blocked_edges()
                        kpi.log_unblock(arg1, _simstep())
                        reroute_all_active_pods(current_vehicles, reason=f"unblock {arg1}")
                elif command == 'PLATOON':
                    num_pods, pickup, destination = arg1, arg2, arg3
                    print(f"\n>>> Creating platoon: {num_pods} pods <<<")
                    try:
                        ref_pod = get_idle_pod(pickup)
                        if ref_pod:
                            pickup, destination = resolve_stops_for_request(
                                ref_pod, pickup, destination)
                        create_platoon(num_pods, pickup, destination)
                    except Exception as e:
                        print(f"[ERROR] Failed to create platoon: {e}")
                        import traceback; traceback.print_exc()
                elif command == 'REQUEST':
                    pickup, destination = arg1, arg2
                    idle_pod = get_idle_pod(pickup)
                    if idle_pod:
                        pickup, destination = resolve_stops_for_request(
                            idle_pod, pickup, destination)
                        print(f"\n>>> Assigning request to {idle_pod} <<<")
                        print(f"Route: {pickup} → {destination}")
                        on_valid_edge = False
                        if idle_pod in current_vehicles:
                            pod_edge = get_vehicle_edge(idle_pod)
                            if not pod_edge.startswith(':'):
                                on_valid_edge = True
                        if on_valid_edge:
                            try:
                                if assign_pod_route(idle_pod, pickup, destination):
                                    pod_states[idle_pod]["status"]     = "active"
                                    pod_states[idle_pod]["request"]    = (pickup, destination)
                                    pod_states[idle_pod]["platoon_id"] = None
                                    kpi.log_trip_dispatched(idle_pod, pickup, destination, _simstep())
                                    flask_bridge.update_ride_state(
                                        assigned_pod=idle_pod,
                                        status="pickup",
                                        message=f'Pod Enroute to "{pickup.replace("AMBIGUOUS:", "")}" For Pickup',
                                    )
                                    print(f"✓ {idle_pod} dispatched successfully")
                                else:
                                    print(f"[ERROR] Failed to dispatch {idle_pod}")
                                    pod_states[idle_pod]["status"] = "idle"
                            except Exception as e:
                                print(f"[ERROR] Failed to assign route: {e}")
                                pod_states[idle_pod]["status"] = "idle"
                        else:
                            try:
                                if respawn_pod(idle_pod, pickup, destination):
                                    pod_states[idle_pod]["platoon_id"] = None
                                    kpi.log_trip_dispatched(idle_pod, pickup, destination, _simstep())
                                    flask_bridge.update_ride_state(
                                        assigned_pod=idle_pod,
                                        status="pickup",
                                        message=f'Pod Enroute to "{pickup.replace("AMBIGUOUS:", "")}" For Pickup',
                                    )
                                    print(f"✓ {idle_pod} spawn queued, will dispatch on appearance")
                                else:
                                    print(f"[ERROR] Failed to respawn {idle_pod}")
                                    pod_states[idle_pod]["status"] = "idle"
                            except Exception as e:
                                print(f"[ERROR] Exception during respawn: {e}")
                                pod_states[idle_pod]["status"] = "idle"
                    else:
                        print(f"\n[WARNING] No idle pods available. Request queued.")
                        request_queue.put((command, arg1, arg2, arg3))
                        time.sleep(0.1)
                        break
        print("Dispatcher finished.")
    except traci.exceptions.FatalTraCIError as e:
        print(f"TraCI connection lost: {e}")
        print("SUMO closed unexpectedly.")
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
    except Exception as e:
        print(f"Unexpected error: {e}")
        import traceback; traceback.print_exc()
    finally:
        kpi.set_sim_end(step)
        kpi.write_report(output_dir="output", step_size=STEP_SIZE)
        try:
            traci.close()
            print("SUMO closed cleanly.")
        except:
            print("SUMO was already closed.")

if __name__ == "__main__":
    main()