"""Dependency-free campus route planning and delivery *kinematic* replay.

A deterministic software testbed, NOT a ROS/Gazebo controller. Known buildings
form an offline map; a scripted construction closure is revealed to the planner
only on the simulated detection event. The source of simulated truth is not fed
to a live robot. No physical actuation occurs here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from heapq import heappop, heappush
from math import atan2, cos, hypot, isfinite, pi, remainder, sin, sqrt
from pathlib import Path
from functools import lru_cache
import json
import random


Point = tuple[float, float]
Cell = tuple[int, int]
Box = tuple[float, float, float, float]


@lru_cache(maxsize=1)
def shared_world() -> dict:
    """Read one authoritative map for the offline planner and both browser scenes."""
    src = Path(__file__).resolve().parents[1] / "world" / "campus_layout.json"
    spec = json.loads(src.read_text(encoding="utf-8"))
    if spec.get("schema") != "cdr-shared-collision-world-v4":
        raise ValueError("unsupported world collision schema")
    if set(spec["worlds"]) != {"campus", "warehouse"}:
        raise ValueError("world themes require both declared collision maps")
    return spec


def swept_rect_intersects(a: Point, b: Point, rect: Box, padding: float) -> bool:
    """Exact 2-D segment vs axis-aligned robot-inflated rectangle (slab test)."""
    x0, y0, x1, y1 = rect
    lo, hi = 0.0, 1.0
    for origin, delta, lower, upper in (
        (a[0], b[0]-a[0], x0-padding, x1+padding),
        (a[1], b[1]-a[1], y0-padding, y1+padding),
    ):
        if abs(delta) < 1e-12:
            if not lower <= origin <= upper:
                return False
        else:
            ta, tb = (lower-origin)/delta, (upper-origin)/delta
            if ta > tb:
                ta, tb = tb, ta
            lo, hi = max(lo, ta), min(hi, tb)
            if lo > hi:
                return False
    return True


def distance_to_box(point: Point, rect: Box) -> float:
    """Unsigned Euclidean distance to the physical footprint, zero when inside."""
    x0, y0, x1, y1 = rect
    return hypot(max(x0-point[0], 0, point[0]-x1),
                 max(y0-point[1], 0, point[1]-y1))



@dataclass(frozen=True)
class Campus:
    width: float = 32.0
    height: float = 20.0
    resolution: float = 0.5
    robot_radius: float = field(default_factory=lambda: float(shared_world()["map"]["robot_radius_m"]))
    theme: str = "campus"
    safety_margin: float = 0.10
    buildings: tuple[Box, ...] = field(default_factory=lambda: tuple(
        tuple(b["footprint_m"]) for b in shared_world()["buildings"]))
    stops: dict[str, Point] = field(default_factory=lambda: {
        k: tuple(v) for k, v in shared_world()["stops"].items()})

    def __post_init__(self):
        spec = shared_world()
        if self.theme not in spec["worlds"]:
            raise ValueError("unsupported world theme")
        if not (isfinite(self.safety_margin) and self.safety_margin >= 0):
            raise ValueError("invalid clearance margin")
        # Freeze precomputed collision rectangles once for this exact world.
        # A* invokes free()/visible() millions of times in the seed stress trial;
        # rebuilding obstacle tuples at every call is unnecessary allocation.
        m=spec["map"]
        if (abs(self.width-m["width_m"]) <= 1e-7 and
                abs(self.height-m["height_m"]) <= 1e-7):
            fixtures=tuple(spec["worlds"][self.theme]["fixtures"])
        else:
            fixtures=()  # Custom miniature test maps do not inherit campus props.
        object.__setattr__(self, "_fixtures", fixtures)
        object.__setattr__(self, "_obstacles", self.buildings + tuple(
            tuple(f["footprint_m"]) for f in fixtures))

    @property
    def fixtures(self) -> tuple[dict, ...]:
        return self._fixtures

    @property
    def obstacles(self) -> tuple[Box, ...]:
        return self._obstacles

    def clearance(self, point: Point) -> float:
        return min((distance_to_box(point, b) for b in self.obstacles),
                   default=float("inf")) - self.robot_radius

    def segment_safe(self, a: Point, b: Point) -> bool:
        # Independent continuous check (supercover alone is not enough at sub-cell edges).
        if not all(isfinite(v) for v in (*a, *b)):
            return False
        pad = self.robot_radius + self.safety_margin
        return not any(swept_rect_intersects(a, b, box, pad) for box in self.obstacles)

    @property
    def shape(self) -> tuple[int, int]:
        return (round(self.width / self.resolution), round(self.height / self.resolution))

    def cell(self, point: Point) -> Cell:
        return (int(point[0] / self.resolution), int(point[1] / self.resolution))

    def center(self, cell: Cell) -> Point:
        return ((cell[0] + 0.5) * self.resolution, (cell[1] + 0.5) * self.resolution)

    def free(self, cell: Cell, closure: frozenset[Cell] = frozenset()) -> bool:
        nx, ny = self.shape
        x, y = self.center(cell)
        pad = self.robot_radius + self.safety_margin
        if not (0 <= cell[0] < nx and 0 <= cell[1] < ny):
            return False
        if x < pad or y < pad or x > self.width - pad or y > self.height - pad:
            return False
        if cell in closure:
            return False
        return all(not (x0-pad <= x <= x1+pad and y0-pad <= y <= y1+pad)
                   for x0, y0, x1, y1 in self.obstacles)

    def disk_cells(self, point: Point, radius: float) -> frozenset[Cell]:
        if radius <= 0 or not isfinite(radius):
            raise ValueError("radius must be positive and finite")
        cx, cy = self.cell(point)
        reach = int((radius + self.resolution) / self.resolution) + 1
        return frozenset(
            (i, j)
            for i in range(cx-reach, cx+reach+1)
            for j in range(cy-reach, cy+reach+1)
            if hypot(*(a-b for a, b in zip(self.center((i, j)), point))) <= radius+self.robot_radius
        )

    def visible(self, a: Point, b: Point, closure: frozenset[Cell] = frozenset()) -> bool:
        """Supercover cell traversal: *every* grid square touched must be free.

        A grid sample test can skip a thin occupied sliver between samples,
        leading to false-free straight-line shortcuts. Explicit cell traversal
        uses boundary crossing times (2-D DDA) and checks corner neighbors.
        """
        from math import inf
        start, target = self.cell(a), self.cell(b)
        if not self.free(start, closure) or not self.free(target, closure):
            return False
        if not self.segment_safe(a, b):
            return False
        if start == target:
            return True
        dx, dy = b[0]-a[0], b[1]-a[1]
        step_x = (1 if dx > 0 else -1) if dx else 0
        step_y = (1 if dy > 0 else -1) if dy else 0
        delta_x = abs(self.resolution/dx) if dx else inf
        delta_y = abs(self.resolution/dy) if dy else inf
        x, y = start
        bound_x = (x+1 if dx > 0 else x)*self.resolution
        bound_y = (y+1 if dy > 0 else y)*self.resolution
        t_x = (bound_x-a[0])/dx if dx else inf
        t_y = (bound_y-a[1])/dy if dy else inf
        # A segment cannot traverse more grid cells than the map perimeter.
        for _ in range(sum(self.shape)+5):
            if (x, y) == target:
                return True
            if t_x < t_y-1e-12:
                x += step_x
                t_x += delta_x
            elif t_y < t_x-1e-12:
                y += step_y
                t_y += delta_y
            else:
                if not (self.free((x+step_x,y),closure)
                        and self.free((x,y+step_y),closure)):
                    return False
                x += step_x
                y += step_y
                t_x += delta_x
                t_y += delta_y
            if not self.free((x,y),closure):
                return False
        return False

    def as_dict(self) -> dict:
        return {"width_m": self.width, "height_m": self.height,
                "resolution_m": self.resolution, "robot_radius_m": self.robot_radius,
                "safety_margin_m": self.safety_margin, "world": self.theme,
                "geometry_schema": "cdr-shared-collision-world-v4",
                "buildings": [list(r) for r in self.buildings],
                "fixtures": list(self.fixtures),
                "collision_objects": len(self.buildings) + len(self.fixtures),
                "stops": {k: list(v) for k, v in self.stops.items()}}


class NoRoute(Exception):
    """Destination cannot be reached within the known occupancy grid."""


# Safe only for obstacle-free initial-route queries. Dynamic construction closures
# are NEVER reused from this cache, and every caller receives a mutable copy.
_NOMINAL_ROUTE_CACHE: dict[tuple, tuple[Point, ...]] = {}


def astar(campus: Campus, start: Point, goal: Point,
          closure: frozenset[Cell] = frozenset()) -> list[Point]:
    """Inflated 8-connected A*; rejects diagonal corner-cutting and blocked goals."""
    key = (campus.width, campus.height, campus.resolution,
           campus.robot_radius, campus.safety_margin, campus.obstacles,
           start, goal) if not closure else None
    if key is not None and key in _NOMINAL_ROUTE_CACHE:
        return list(_NOMINAL_ROUTE_CACHE[key])
    s, g = campus.cell(start), campus.cell(goal)
    if not campus.free(s, closure) or not campus.free(g, closure):
        raise NoRoute("blocked start or goal")
    neighbors = ((1, 0), (0, 1), (-1, 0), (0, -1),
                 (1, 1), (1, -1), (-1, 1), (-1, -1))
    queue = [(hypot(g[0]-s[0], g[1]-s[1]), 0.0, s)]
    cost = {s: 0.0}
    parent: dict[Cell, Cell] = {}
    while queue:
        _, current_cost, cell = heappop(queue)
        if current_cost > cost[cell] + 1e-8:
            continue
        if cell == g:
            chain = [g]
            while chain[-1] != s:
                chain.append(parent[chain[-1]])
            chain.reverse()
            # Keep both start and goal cell centers. Arbitrary world points
            # may lie on grid boundaries; skipping their cell centers can
            # create diagonal shortcuts not certified by the A* grid path.
            vertices = [start] + [campus.center(p) for p in chain] + [goal]
            for a, b in zip(vertices, vertices[1:]):
                if not campus.visible(a, b, closure):
                    raise NoRoute("grid edge failed conservative supercover check")
            # Greedy shortcut through known free cells; never prune a segment
            # unless the supercover checker certifies it.
            points = [vertices[0]]
            i = 0
            while i < len(vertices)-1:
                j = len(vertices)-1
                while j>i+1 and not campus.visible(vertices[i], vertices[j], closure):
                    j-=1
                if not campus.visible(vertices[i], vertices[j], closure):
                    raise NoRoute("grid route was not segment-safe")
                points.append(vertices[j])
                i=j
            if key is not None:
                if len(_NOMINAL_ROUTE_CACHE) >= 96:
                    _NOMINAL_ROUTE_CACHE.clear()
                _NOMINAL_ROUTE_CACHE[key] = tuple(points)
            return points
        for dx, dy in neighbors:
            nxt = (cell[0]+dx, cell[1]+dy)
            if not campus.free(nxt, closure):
                continue
            if dx and dy and (not campus.free((cell[0]+dx, cell[1]), closure)
                              or not campus.free((cell[0], cell[1]+dy), closure)):
                continue
            # Cell-centre occupancy alone can miss the inflated corner of a
            # thin fixture. Reject unsafe edges DURING search; otherwise A*
            # may pick one shortest grid path and falsely reject a world
            # with another genuinely traversable corridor.
            if not campus.segment_safe(campus.center(cell), campus.center(nxt)):
                continue
            candidate = current_cost + hypot(dx, dy)
            if candidate + 1e-8 < cost.get(nxt, float("inf")):
                cost[nxt] = candidate
                parent[nxt] = cell
                h = hypot(g[0]-nxt[0], g[1]-nxt[1])
                heappush(queue, (candidate + h, candidate, nxt))
    raise NoRoute("no free corridor to destination")


def path_length(route: list[Point]) -> float:
    return sum(hypot(b[0]-a[0], b[1]-a[1]) for a, b in zip(route, route[1:]))


@dataclass(frozen=True)
class RestToRest:
    """Exact trapezoidal profile, triangular when the leg is too short to cruise."""
    distance: float
    limit: float
    acceleration: float

    @property
    def peak(self) -> float:
        return min(self.limit, sqrt(self.distance * self.acceleration))

    @property
    def ramp_s(self) -> float:
        return self.peak / self.acceleration

    @property
    def duration_s(self) -> float:
        return self.ramp_s + self.distance / self.peak

    def sample(self, elapsed: float) -> tuple[float, float]:
        remaining = self.duration_s - elapsed
        if remaining <= 1e-9:
            return self.distance, 0.0
        if remaining < self.ramp_s:
            speed = self.acceleration * remaining
            return self.distance - speed * remaining / 2, speed
        if elapsed < self.ramp_s:
            speed = self.acceleration * elapsed
            return speed * elapsed / 2, speed
        return self.peak * (elapsed - self.ramp_s / 2), self.peak


@dataclass(frozen=True)
class ReplayOptions:
    seed: int = 0
    destination: str = "library"
    scenario: str = "clear"
    initial_soc: float = 0.85
    authorized_handover: bool = True
    # Kinematic limits, deliberately NOT a validated motor or contact model.
    speed_mps: float = 0.65
    accel_mps2: float = 0.30
    dt_s: float = 0.2
    battery_wh: float = 480.0
    base_power_w: float = 22.0
    drive_wh_per_m: float = 0.075
    reserve_soc: float = 0.20
    max_duration_s: float = 600.0

    def __post_init__(self):
        if self.scenario not in {"clear", "construction", "sensor_dropout", "estop"}:
            raise ValueError("unknown scenario")
        values = (self.initial_soc, self.speed_mps, self.accel_mps2, self.dt_s,
                  self.battery_wh, self.base_power_w, self.drive_wh_per_m,
                  self.reserve_soc, self.max_duration_s)
        if not all(isfinite(v) for v in values):
            raise ValueError("nonfinite replay option")
        if not (0 <= self.initial_soc <= 1 and 0 <= self.reserve_soc < 1):
            raise ValueError("invalid state of charge")
        if min(self.speed_mps, self.accel_mps2, self.dt_s,
               self.battery_wh, self.max_duration_s) <= 0:
            raise ValueError("invalid kinematics or battery")
        if self.base_power_w < 0 or self.drive_wh_per_m < 0 or self.seed < 0:
            raise ValueError("invalid energy or seed")


def replay(options: ReplayOptions = ReplayOptions(), campus: Campus | None = None) -> dict:
    """Simulate pickup -> destination -> explicitly authorized handover -> dock.

    Returns timed poses/event log for an operator dashboard. Never sends commands
    to ROS or Gazebo. Closure detection and stale-sensor event are scripted.
    """
    world = campus or Campus()
    if options.destination not in world.stops or options.destination == "depot":
        raise ValueError("invalid delivery destination")
    home, goal = world.stops["depot"], world.stops[options.destination]
    rng = random.Random(options.seed)
    position = home
    time_s = 0.0
    velocity = 0.0
    yaw = yaw_rate = 0.0
    wheel_travel = [0.0, 0.0]
    motion = None
    motion_start = 0.0
    swept_safe = True
    stop_request = None
    pending_closure = frozenset()
    distance = 0.0
    energy = 0.0
    replans = 0
    closure: frozenset[Cell] = frozenset()
    events: list[dict] = []
    frames: list[dict] = []
    phase = "VALIDATING"
    status = "RUNNING"
    reason = None
    injected = False
    route: list[Point] = []
    planned_routes: list[dict] = []

    def soc() -> float:
        return max(0.0, options.initial_soc-energy/options.battery_wh)

    def event(name: str, description: str) -> None:
        events.append({"time_s": round(time_s, 2), "state": name, "detail": description})

    def frame() -> None:
        sample = {"time_s": round(time_s, 9), "x_m": round(position[0], 6),
                  "y_m": round(position[1], 6), "speed_mps": round(velocity, 6),
                  "yaw_rad": round(remainder(yaw, 2*pi), 7),
                  "yaw_rate_radps": round(yaw_rate, 7),
                  "wheel_angle_rad": [round(angle, 6) for angle in wheel_travel],
                  "soc": round(soc(), 6), "energy_estimated_wh": round(energy, 4),
                  "distance_m": round(distance, 3), "phase": phase}
        if frames and frames[-1]["time_s"] == sample["time_s"]:
            frames[-1] = sample
        else:
            frames.append(sample)

    # Clearances use the conservative planner radius; keep the full swept check
    # for scripted braking legs as well as waypoint travel.
    def advance(dt: float, point: Point, speed: float,
                heading: float, turn_rate: float) -> None:
        nonlocal time_s, position, velocity, yaw, yaw_rate, distance, energy, swept_safe
        step = hypot(point[0] - position[0], point[1] - position[1])
        if step > 1e-9:
            swept_safe = swept_safe and world.segment_safe(position, point)
        yaw_step = heading - yaw
        # Track and radius match the SDF drive wheel geometry.
        for index, side in enumerate((-1, 1)):
            wheel_travel[index] += (step + side * 0.19 * yaw_step) / 0.12
        position, velocity, yaw, yaw_rate = point, speed, heading, turn_rate
        distance += step
        time_s += dt
        energy += step * options.drive_wh_per_m + options.base_power_w * dt / 3600
        frame()

    def plan(destination: Point) -> list[Point]:
        candidate = astar(world, position, destination, closure)
        planned_routes.append({"time_s": round(time_s, 2),
                               "points": [[round(x, 3), round(y, 3)] for x, y in candidate]})
        return candidate

    def enough_energy(length_m: float) -> bool:
        # Conservative baseline for base load during the approximate trip duration.
        estimate = 1.5 * (length_m * options.drive_wh_per_m +
                          length_m / options.speed_mps * options.base_power_w / 3600)
        return soc()*options.battery_wh - estimate >= options.reserve_soc*options.battery_wh

    event("VALIDATING", "Checking route and modeled battery reserve")
    frame()
    try:
        outward = plan(goal)
        backward = astar(world, goal, home)
    except NoRoute:
        status, reason, phase = "REJECTED", "NO_ROUTE", "REJECTED"
    else:
        if not enough_energy(path_length(outward)+path_length(backward)):
            status, reason, phase = "REJECTED", "LOW_BATTERY_RESERVE", "REJECTED"
        else:
            phase = "PICKUP"
            event(phase, "Synthetic cargo loaded; compartment closed and locked")
            phase = "OUTBOUND"
            event(phase, "Autonomous kinematic route replay started")
            route = outward

    if status == "RUNNING":
        while time_s < options.max_duration_s:
            # Synthetic sensors reveal new information at this point. Scripted fault
            # injection is NOT a substitute for a real proximity or freshness monitor.
            if not injected and distance >= 4.0 and options.scenario != "clear":
                injected = True
                stop_request = {"estop": "ESTOP_LATCHED", "sensor_dropout": "SENSOR_STALE",
                                "construction": "REPLANNING"}[options.scenario]
                if stop_request == "REPLANNING":
                    ahead = route[min(len(route)-2, max(1, len(route)//2))]
                    if hypot(ahead[0]-position[0], ahead[1]-position[1]) < 2.0:
                        ahead = (min(world.width-2, position[0]+3.0), position[1])
                    pending_closure = world.disk_cells(ahead, 0.95+rng.uniform(0.0, 0.15))
                event("BRAKING", stop_request)
            dt = min(options.dt_s, options.max_duration_s - time_s)
            if stop_request:
                if velocity > 1e-9 or abs(yaw_rate) > 1e-9:
                    if velocity > 1e-9:
                        dt = min(dt, velocity/options.accel_mps2)
                        speed = max(0.0, velocity-options.accel_mps2*dt)
                        travel = (velocity+speed)*dt/2
                        point = (position[0]+travel*cos(yaw), position[1]+travel*sin(yaw))
                        advance(dt, point, speed, yaw, 0.0)
                    else:
                        dt = min(dt, abs(yaw_rate))
                        rate = yaw_rate - (dt if yaw_rate > 0 else -dt)
                        advance(dt, position, 0.0, yaw+(yaw_rate+rate)*dt/2, rate)
                    continue
                if stop_request != "REPLANNING":
                    status, reason, phase = "PAUSED_SAFE", stop_request, "PAUSED_SAFE"
                    event(phase, reason)
                    break
                closure = pending_closure
                stop_request = None
                motion = None
                event("REPLANNING", "Scripted construction blockage revealed after braking")
                try:
                    route = plan(goal if phase == "OUTBOUND" else home)
                    replans += 1
                except NoRoute:
                    status, reason, phase = "PAUSED_SAFE", "ROUTE_BLOCKED", "PAUSED_SAFE"
                    event(phase, reason)
                    break
                try:
                    return_length = (path_length(astar(world, goal, home, closure))
                                     if phase == "OUTBOUND" else 0.0)
                except NoRoute:
                    status, reason, phase = "PAUSED_SAFE", "RETURN_ROUTE_BLOCKED", "PAUSED_SAFE"
                    event(phase, reason)
                    break
                if not enough_energy(path_length(route) + return_length):
                    status, reason, phase = "PAUSED_SAFE", "LOW_BATTERY_RESERVE", "PAUSED_SAFE"
                    event(phase, reason)
                    break
                event(phase, "New route selected")

            destination = goal if phase == "OUTBOUND" else home
            if motion is None and hypot(position[0]-destination[0], position[1]-destination[1]) <= 1e-7:
                if phase == "OUTBOUND":
                    phase = "AWAITING_HANDOVER"
                    event(phase, "Arrived with synthetic locked cargo")
                    if not options.authorized_handover:
                        status, reason = "AWAITING_HANDOVER", "AUTHORIZATION_REQUIRED"
                        break
                    phase = "HANDOVER_OPEN"
                    event(phase, "Authorized synthetic handover; drive held at zero")
                    frame()
                    hold = min(3.0, options.max_duration_s - time_s)
                    advance(hold, position, 0.0, yaw, 0.0)
                    if hold < 3.0:
                        continue
                    event("DELIVERED", "Authorized synthetic recipient removed cargo")
                    phase = "RETURNING"
                    event(phase, "Returning empty compartment to depot")
                    try:
                        route = plan(home)
                    except NoRoute:
                        status, reason, phase = "PAUSED_SAFE", "RETURN_ROUTE_BLOCKED", "PAUSED_SAFE"
                        event(phase, reason)
                        break
                    continue
                phase, status = "DOCKED", "COMPLETED"
                event(phase, "Returned to depot; simulated mission complete")
                break

            if motion is None:
                while len(route) > 1 and hypot(position[0]-route[1][0], position[1]-route[1][1]) < 1e-7:
                    route.pop(0)
                if len(route) <= 1 or not world.visible(position, route[1], closure):
                    status, reason, phase = "PAUSED_SAFE", "OBSTACLE_PROXIMITY", "PAUSED_SAFE"
                    event(phase, reason)
                    break
                dx, dy = route[1][0]-position[0], route[1][1]-position[1]
                angle = remainder(atan2(dy, dx)-yaw, 2*pi)
                if abs(angle) > 1e-7:
                    profile = RestToRest(abs(angle), 0.8, 1.0)
                    motion = (profile, position, yaw, 1 if angle > 0 else -1, True)
                else:
                    profile = RestToRest(hypot(dx, dy), options.speed_mps, options.accel_mps2)
                    # Translate on the approved straight segment after rotating in place.
                    motion = (profile, position, atan2(dy, dx), 1, False)
                motion_start = time_s

            profile, origin, heading, sign, turning = motion
            elapsed = time_s-motion_start
            dt = min(dt, profile.duration_s-elapsed)
            travel, speed = profile.sample(elapsed+dt)
            if turning:
                advance(dt, origin, 0.0, heading+sign*travel, sign*speed)
            else:
                point = (origin[0]+cos(heading)*travel, origin[1]+sin(heading)*travel)
                advance(dt, point, speed, yaw, 0.0)
            if speed == 0:
                motion = None
            if soc() < options.reserve_soc and stop_request is None:
                stop_request = "BATTERY_RESERVE_REACHED"
                event("BRAKING", stop_request)
        else:
            status, reason, phase = "FAILED", "REPLAY_TIMEOUT", "FAILED"
            event(phase, reason)
    frame()
    return {
        "model": "campus-kinematic-replay-v1", "hardware_verified": False,
        "gazebo_verified": False, "ros_navigation_verified": False,
        "seed": options.seed, "scenario": options.scenario,
        "destination": options.destination, "status": status, "reason": reason,
        "phase": phase, "duration_sim_s": round(time_s, 2),
        "distance_m": round(distance, 3), "energy_estimated_wh": round(energy, 4),
        "final_soc_estimated": round(soc(), 6), "replans": replans,
        "collision_detected_in_known_map": any(world.clearance((f["x_m"], f["y_m"])) < 0 for f in frames),
        "world": world.theme, "geometry_schema": "cdr-shared-collision-world-v4",
        "collision_objects": len(world.obstacles),
        "collision_checked": swept_safe,
        "minimum_sampled_clearance_m": round(min(
            (world.clearance((f["x_m"], f["y_m"])) for f in frames), default=0), 4) if world.obstacles else None,
        "final_pose_m": [round(x, 3) for x in position],
        "closure_cells": [list(c) for c in sorted(closure)],
        "routes": planned_routes, "events": events, "frames": frames
    }
