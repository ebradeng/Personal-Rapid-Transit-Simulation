"""Tracked metrics
---------------
Trip level
  - Dispatch time (step when pod was sent out)
  - Time to pickup arrival
  - Time to destination arrival
  - Total trip duration (dispatch → destination)
  - Per-pod trip count and cumulative active time

Platoon level
  - Platoons created, avg size
  - Gap samples (every 50 steps) → violation count + avg gap

Blockage level
  - Block / unblock events with timestamps
  - Total time each edge was blocked
  - Reroute events triggered by block/unblock

Fleet level
  - Per-pod idle vs active step counts → utilization %
  - Simulation step range
"""

import os
import time as _time
from collections import defaultdict

# ── roundabout edge sets ──────────────────────────────────────────────────────

ROUNDABOUT_1 = {"E81", "E81.18", "E81.8", "E97", "E98", "E100", "E121"}
ROUNDABOUT_2 = {"E91", "E95", "E99", "E104", "E107", "E108", "E115", "E116"}

# ── internal state ────────────────────────────────────────────────────────────

_sim_start_step  = 0
_sim_end_step    = 0
_real_start_time = _time.time()

# trip records  pod -> list of dicts
_trips = defaultdict(list)          # each dict = one trip's data
_active_trip = {}                   # pod -> current open trip dict

# fleet utilisation  pod -> {"idle": int, "active": int}
_fleet_steps = defaultdict(lambda: {"idle": 0, "active": 0})

# platoon records
_platoon_records = []               # list of dicts

# gap samples  list of {"step", "platoon_id", "follower", "gap"}
_gap_samples     = []
_gap_violations  = 0                # gap > PLATOON_GAP * 1.5

# blockage records
_block_events    = []               # {"edge", "blocked_step", "unblocked_step" or None}
_open_blocks     = {}               # edge -> blocked_step
_reroute_events  = []               # {"pod", "reason", "step"}

# route computation timing
_route_compute_times = []           # wall-clock seconds per compute_route call
_route_compute_fails = 0
_route_compute_by_method = defaultdict(list)  # method -> list of durations

# roundabout throughput tracking
_roundabout_1_entries = 0
_roundabout_2_entries = 0
_pod_last_edge = {}                 # pod_id -> last known edge

# ── public log functions ───────────────────────────────────────────────────────

def set_sim_start(step: int):
    global _sim_start_step, _real_start_time
    _sim_start_step  = step
    _real_start_time = _time.time()


def set_sim_end(step: int):
    global _sim_end_step
    _sim_end_step = step


def log_fleet_step(pod_id: str, status: str):
    """
    Call once per sim step per pod with its current status string
    ("idle", "active", "waiting_spawn").
    Used to compute utilisation %.
    """
    if status == "active":
        _fleet_steps[pod_id]["active"] += 1
    else:
        _fleet_steps[pod_id]["idle"] += 1


def log_trip_dispatched(pod_id: str, req_stop: str, dest_stop: str, step: int):
    """Call when a pod is assigned a new route (single or platoon member)."""
    trip = {
        "pod":            pod_id,
        "req_stop":       req_stop,
        "dest_stop":      dest_stop,
        "dispatch_step":  step,
        "pickup_step":    None,
        "dest_step":      None,
        "complete_step":  None,
        "platoon_id":     None,
    }
    _active_trip[pod_id] = trip


def log_platoon_tag(pod_id: str, platoon_id: str):
    """Tag the current open trip for this pod with a platoon id."""
    if pod_id in _active_trip:
        _active_trip[pod_id]["platoon_id"] = platoon_id


def log_stop_arrived(pod_id: str, stop_type: str, step: int):
    """
    Call when a pod arrives at a stop.
    stop_type: "pickup" | "dest"
    """
    trip = _active_trip.get(pod_id)
    if trip is None:
        return
    if stop_type == "pickup" and trip["pickup_step"] is None:
        trip["pickup_step"] = step
    elif stop_type == "dest" and trip["dest_step"] is None:
        trip["dest_step"] = step


def log_trip_completed(pod_id: str, step: int):
    """Call when a pod completes its trip (despawns or goes idle)."""
    trip = _active_trip.pop(pod_id, None)
    if trip is None:
        return
    trip["complete_step"] = step
    _trips[pod_id].append(trip)


def log_platoon_created(platoon_id: str, members: list, req_stop: str,
                        dest_stop: str, step: int):
    """Call once per platoon when it is created."""
    _platoon_records.append({
        "platoon_id": platoon_id,
        "size":       len(members),
        "members":    list(members),
        "req_stop":   req_stop,
        "dest_stop":  dest_stop,
        "step":       step,
    })


def log_gap_sample(platoon_id: str, follower: str, gap: float,
                   step: int, gap_threshold: float = 2.5):
    """
    Call every 50 steps (or so) for each follower in a platoon.
    Increments violation counter if gap > 1.5× target.
    """
    global _gap_violations
    _gap_samples.append({
        "step":       step,
        "platoon_id": platoon_id,
        "follower":   follower,
        "gap":        round(gap, 2),
    })
    if gap > gap_threshold * 1.5:
        _gap_violations += 1


def log_block(edge: str, step: int):
    """Call when an edge is blocked."""
    _open_blocks[edge] = step
    # Remove any old unresolved record for this edge
    _block_events[:] = [e for e in _block_events if not (e["edge"] == edge and e["unblocked_step"] is None)]
    _block_events.append({"edge": edge, "blocked_step": step, "unblocked_step": None})


def log_unblock(edge: str, step: int):
    """Call when an edge is unblocked."""
    blocked_step = _open_blocks.pop(edge, None)
    for rec in _block_events:
        if rec["edge"] == edge and rec["unblocked_step"] is None:
            rec["unblocked_step"] = step
            break


def log_reroute(pod_id: str, reason: str, step: int):
    """Call every time smart_reroute is invoked for a pod."""
    _reroute_events.append({"pod": pod_id, "reason": reason, "step": step})


def log_vehicle_edge(pod_id: str, current_edge: str):
    """
    Call every sim step with the pod's current edge.
    Counts an entry into a roundabout when the pod transitions
    from outside the set onto one of the roundabout edges.
    """
    global _roundabout_1_entries, _roundabout_2_entries
    prev_edge = _pod_last_edge.get(pod_id)
    if prev_edge is not None and prev_edge != current_edge:
        if prev_edge not in ROUNDABOUT_1 and current_edge in ROUNDABOUT_1:
            _roundabout_1_entries += 1
        if prev_edge not in ROUNDABOUT_2 and current_edge in ROUNDABOUT_2:
            _roundabout_2_entries += 1
    _pod_last_edge[pod_id] = current_edge


def log_route_compute(elapsed_s: float, method: str = "findRoute", success: bool = True):
    """Call after every compute_route call with wall-clock elapsed time in seconds."""
    global _route_compute_fails
    _route_compute_times.append(elapsed_s)
    _route_compute_by_method[method].append(elapsed_s)
    if not success:
        _route_compute_fails += 1


# ── internal helpers ──────────────────────────────────────────────────────────

def _steps_to_seconds(steps: int, step_size: float = 0.1) -> float:
    return round(steps * step_size, 1)


def _fmt(steps, step_size=0.1):
    if steps is None:
        return "n/a"
    return f"{_steps_to_seconds(steps, step_size):.1f}s"


def _avg(values):
    return sum(values) / len(values) if values else None


# ── report writer ─────────────────────────────────────────────────────────────

def write_report(output_dir: str = "output", step_size: float = 0.1):
    """
    Write a full Markdown KPI report to output_dir/KPI.md.
    Call this at simulation end (or anytime for a mid-run snapshot).
    """
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, "KPI.md")

    real_elapsed = _time.time() - _real_start_time
    sim_steps    = _sim_end_step - _sim_start_step
    sim_seconds  = _steps_to_seconds(sim_steps, step_size)

    # ── compile all completed trips ──
    all_trips = [t for trips in _trips.values() for t in trips]

    def _dur(trip, a, b):
        sa, sb = trip.get(a), trip.get(b)
        if sa is not None and sb is not None:
            return sb - sa
        return None

    time_to_pickup = [_dur(t, "dispatch_step", "pickup_step") for t in all_trips]
    time_to_pickup = [x for x in time_to_pickup if x is not None]

    time_to_dest   = [_dur(t, "dispatch_step", "dest_step")   for t in all_trips]
    time_to_dest   = [x for x in time_to_dest if x is not None]

    total_times    = [_dur(t, "dispatch_step", "complete_step") for t in all_trips]
    total_times    = [x for x in total_times if x is not None]

    # ── gap stats ──
    gap_values = [s["gap"] for s in _gap_samples]
    avg_gap    = _avg(gap_values)
    max_gap    = max(gap_values) if gap_values else None

    # ── blockage stats ──
    block_durations = []
    for rec in _block_events:
        if rec["unblocked_step"] is not None:
            block_durations.append(rec["unblocked_step"] - rec["blocked_step"])
        elif _sim_end_step > rec["blocked_step"]:
            block_durations.append(_sim_end_step - rec["blocked_step"])

    # ── fleet utilisation ──
    util_rows = []
    for pod, counts in sorted(_fleet_steps.items()):
        total = counts["active"] + counts["idle"]
        pct   = (counts["active"] / total * 100) if total > 0 else 0
        util_rows.append((pod, counts["active"], counts["idle"], pct))

    overall_active = sum(r[1] for r in util_rows)
    overall_total  = sum(r[1] + r[2] for r in util_rows)
    overall_util   = (overall_active / overall_total * 100) if overall_total > 0 else 0

    # ────────────────────────────────────────────────────────────────────────
    lines = []
    lines.append("# Autonomous Pod Dispatcher — KPI Report\n")
    lines.append(f"*Generated at simulation end — "
                 f"sim time {sim_seconds:.1f}s over {sim_steps} steps, "
                 f"real elapsed {real_elapsed:.1f}s*\n")

    # ── 1. Summary ──
    lines.append("---\n")
    lines.append("## 1. Simulation Summary\n")
    lines.append(f"| Metric | Value |")
    lines.append(f"|--------|-------|")
    lines.append(f"| Simulation steps | {sim_steps} |")
    lines.append(f"| Simulation time | {sim_seconds:.1f} s |")
    lines.append(f"| Real-world elapsed | {real_elapsed:.1f} s |")
    lines.append(f"| Total trips completed | {len(all_trips)} |")
    lines.append(f"| Platoons created | {len(_platoon_records)} |")
    lines.append(f"| Block events | {len(_block_events)} |")
    lines.append(f"| Reroutes triggered | {len(_reroute_events)} |")
    lines.append("")

    # ── 2. Trip Timing ──
    lines.append("---\n")
    lines.append("## 2. Trip Timing\n")
    lines.append("| Metric | Min | Avg | Max |")
    lines.append("|--------|-----|-----|-----|")

    def _stat_row(label, values):
        if not values:
            return f"| {label} | n/a | n/a | n/a |"
        mn = _fmt(min(values), step_size)
        av = _fmt(int(_avg(values)), step_size)
        mx = _fmt(max(values), step_size)
        return f"| {label} | {mn} | {av} | {mx} |"

    lines.append(_stat_row("Dispatch → Pickup arrival", time_to_pickup))
    lines.append(_stat_row("Dispatch → Destination arrival", time_to_dest))
    lines.append(_stat_row("Full trip (dispatch → destination)", total_times))
    lines.append("")

    # Per-pod trip table
    lines.append("### Per-Pod Trip Summary\n")
    lines.append("| Pod | Trips | Avg dispatch→pickup | Avg dispatch→dest |")
    lines.append("|-----|-------|---------------------|-------------------|")
    for pod in sorted(_trips.keys()):
        pod_trips = _trips[pod]
        n = len(pod_trips)
        p2p = [_dur(t, "dispatch_step", "pickup_step") for t in pod_trips]
        p2p = [x for x in p2p if x is not None]
        full = [_dur(t, "dispatch_step", "complete_step") for t in pod_trips]
        full = [x for x in full if x is not None]
        avg_p2p  = _fmt(int(_avg(p2p)),  step_size) if p2p  else "n/a"
        avg_full = _fmt(int(_avg(full)), step_size) if full else "n/a"
        lines.append(f"| {pod} | {n} | {avg_p2p} | {avg_full} |")
    lines.append("")

    # Detailed trip log
    lines.append("### Detailed Trip Log\n")
    lines.append("| Pod | Platoon | Pickup stop | Dest stop | "
                 "Dispatch→Pickup | Dispatch→Dest | Full trip |")
    lines.append("|-----|---------|-------------|-----------|"
                 "----------------|---------------|-----------|")
    for t in sorted(all_trips, key=lambda x: x["dispatch_step"]):
        p2p  = _fmt(_dur(t, "dispatch_step", "pickup_step"),   step_size)
        p2d  = _fmt(_dur(t, "dispatch_step", "dest_step"),     step_size)
        full = _fmt(_dur(t, "dispatch_step", "complete_step"), step_size)
        pid  = t["platoon_id"] or "—"
        lines.append(f"| {t['pod']} | {pid} | {t['req_stop']} | "
                     f"{t['dest_stop']} | {p2p} | {p2d} | {full} |")
    lines.append("")

    # ── 3. Fleet Utilisation ──
    lines.append("---\n")
    lines.append("## 3. Fleet Utilisation\n")
    lines.append(f"Overall fleet utilisation: **{overall_util:.1f}%**\n")
    lines.append("| Pod | Active steps | Idle steps | Utilisation % |")
    lines.append("|-----|-------------|------------|---------------|")
    for pod, active, idle, pct in util_rows:
        lines.append(f"| {pod} | {active} | {idle} | {pct:.1f}% |")
    lines.append("")

    # ── 4. Platooning ──
    lines.append("---\n")
    lines.append("## 4. Platooning\n")
    if _platoon_records:
        sizes = [r["size"] for r in _platoon_records]
        lines.append(f"| Metric | Value |")
        lines.append(f"|--------|-------|")
        lines.append(f"| Platoons created | {len(_platoon_records)} |")
        lines.append(f"| Average platoon size | {_avg(sizes):.1f} |")
        lines.append(f"| Gap samples collected | {len(_gap_samples)} |")
        lines.append(f"| Average inter-pod gap | "
                     f"{'n/a' if avg_gap is None else f'{avg_gap:.2f} m'} |")
        lines.append(f"| Max inter-pod gap recorded | "
                     f"{'n/a' if max_gap is None else f'{max_gap:.2f} m'} |")
        lines.append(f"| Gap violations (>1.5× target) | {_gap_violations} |")
        lines.append("")

        lines.append("### Platoon Log\n")
        lines.append("| Platoon ID | Size | Route | Created at |")
        lines.append("|------------|------|-------|------------|")
        for r in _platoon_records:
            lines.append(f"| {r['platoon_id']} | {r['size']} | "
                         f"{r['req_stop']} → {r['dest_stop']} | "
                         f"step {r['step']} |")
        lines.append("")
    else:
        lines.append("*No platoons were created this session.*\n")

    # ── 5. Blockages ──
    lines.append("---\n")
    lines.append("## 5. Blockages & Rerouting\n")
    if _block_events:
        lines.append(f"| Metric | Value |")
        lines.append(f"|--------|-------|")
        lines.append(f"| Total block events | {len(_block_events)} |")
        lines.append(f"| Total reroutes triggered | {len(_reroute_events)} |")
        if block_durations:
            lines.append(f"| Avg block duration | "
                         f"{_steps_to_seconds(int(_avg(block_durations)), step_size):.1f}s |")
            lines.append(f"| Max block duration | "
                         f"{_steps_to_seconds(max(block_durations), step_size):.1f}s |")
        lines.append("")

        lines.append("### Block Event Log\n")
        lines.append("| Edge | Blocked at | Unblocked at | Duration |")
        lines.append("|------|-----------|--------------|----------|")
        for rec in _block_events:
            b = f"step {rec['blocked_step']}"
            u = f"step {rec['unblocked_step']}" if rec["unblocked_step"] else "still blocked"
            if rec["unblocked_step"]:
                dur = _fmt(rec["unblocked_step"] - rec["blocked_step"], step_size)
            else:
                dur = "ongoing"
            lines.append(f"| {rec['edge']} | {b} | {u} | {dur} |")
        lines.append("")

        lines.append("### Reroute Log\n")
        lines.append("| Pod | Triggered by | Step |")
        lines.append("|-----|--------------|------|")
        for r in _reroute_events:
            lines.append(f"| {r['pod']} | {r['reason']} | {r['step']} |")
        lines.append("")
    else:
        lines.append("*No blockages were recorded this session.*\n")

    # ── 6. Roundabout Throughput ──
    lines.append("---\n")
    lines.append("## 6. Roundabout Throughput\n")
    lines.append("| Roundabout | Edges | Entries | Sim Time (s) | Throughput (pods/s) |")
    lines.append("|------------|-------|---------|--------------|---------------------|")
    for rb_name, edges, entries in [
        ("Roundabout 1", "E81, E81.18, E81.8, E97, E98, E100, E121", _roundabout_1_entries),
        ("Roundabout 2", "E91, E95, E99, E104, E107, E108, E115, E116", _roundabout_2_entries),
    ]:
        sim_t = f"{sim_seconds:.1f}"
        if sim_seconds > 0:
            throughput = f"{entries / sim_seconds:.4f}"
        else:
            throughput = "n/a"
        lines.append(f"| {rb_name} | {edges} | {entries} | {sim_t} | {throughput} |")
    lines.append("")

    # ── 7. Route Computation ──
    lines.append("---\n")
    lines.append("## 7. Route Computation Performance\n")
    if _route_compute_times:
        total_calls = len(_route_compute_times)
        avg_ms  = _avg(_route_compute_times) * 1000
        min_ms  = min(_route_compute_times) * 1000
        max_ms  = max(_route_compute_times) * 1000
        lines.append("| Metric | Value |")
        lines.append("|--------|-------|")
        lines.append(f"| Total route computations | {total_calls} |")
        lines.append(f"| Failed computations | {_route_compute_fails} |")
        lines.append(f"| Avg compute time | {avg_ms:.3f} ms |")
        lines.append(f"| Min compute time | {min_ms:.3f} ms |")
        lines.append(f"| Max compute time | {max_ms:.3f} ms |")
        lines.append("")
        lines.append("### By Method\n")
        lines.append("| Method | Calls | Avg (ms) | Max (ms) |")
        lines.append("|--------|-------|----------|----------|")
        for method, times in sorted(_route_compute_by_method.items()):
            lines.append(f"| {method} | {len(times)} | "
                         f"{_avg(times)*1000:.3f} | {max(times)*1000:.3f} |")
        lines.append("")
    else:
        lines.append("*No route computations were recorded.*\n")

    # ── write file ──
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print(f"\n[KPI] Report written to {path}")
    return path