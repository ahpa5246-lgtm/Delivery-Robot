"""Loopback-only diagnostic dashboard for offline campus replay; never controls motors."""
from __future__ import annotations

import json
import math
import hashlib
from functools import lru_cache
import os
import re
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cdr_sim.campus import Campus, ReplayOptions, replay

REPO_ROOT = Path(__file__).resolve().parents[1]
ROOT = REPO_ROOT / "dashboard"
# ZIP is intentionally not committed; 113 MiB exceeds ordinary GitHub per-file limit.
# Codespaces: upload once to assets/gaussian-garden.zip, no unzip needed.
GARDEN_ZIP = Path(os.environ.get("CDR_GARDEN_ZIP", str(REPO_ROOT / "assets" / "gaussian-garden.zip")))
GARDEN_ENTRY = re.compile(
    r"(?:lod-meta\.json|license\.txt|[0-9]+_[0-9]+/(?:meta\.json|"
    r"(?:means_l|means_u|quats|scales|sh0|shN_labels|shN_centroids)\.webp))\Z"
)
MAX_GARDEN_FILE_SIZE = 4 * 1024 * 1024
GARDEN_REPLAY = REPO_ROOT / "experiments" / "garden_gazebo" / "latest_run.json"

def gazebo_garden_resource() -> tuple[int, str, bytes]:
    """Read only a bounded, independently generated real Gazebo recording."""
    if not GARDEN_REPLAY.is_file():
        return 404, "application/json", b'{"error":"No recorded Garden flat-proxy Gazebo run. Execute scripts/run_garden_gazebo.sh"}'
    if GARDEN_REPLAY.stat().st_size > 3 * 1024 * 1024:
        return 413, "application/json", b'{"error":"Gazebo recording too large"}'
    try:
        data = json.loads(GARDEN_REPLAY.read_text(encoding="utf-8"))
        if (data.get("schema") != "cdr-garden-gazebo-replay-v1" or
            data.get("source") != "recorded_gazebo_harmonic_odometry" or
            data.get("contact_mesh_validated") is not False or
            data.get("physics_world") != "flat_contact_proxy_not_real_garden_terrain" or
            not isinstance(data.get("frames"), list) or len(data["frames"]) < 2):
            raise ValueError("invalid Gazebo experiment provenance")
        return 200, "application/json", json.dumps(data).encode("utf-8")
    except (ValueError, OSError, TypeError):
        return 422, "application/json", b'{"error":"Invalid Gazebo experiment recording"}'


def competition_recording(theme: str) -> tuple[int, str, bytes]:
    """Serve the captured physics run for this exact map, when available."""
    media = "application/json"
    if theme not in {"campus", "warehouse"}:
        return 400, media, b'{"error":"Invalid Gazebo recording world"}'
    path = REPO_ROOT / "experiments" / "competition_gazebo" / theme / "latest_run.json"
    if not path.is_file():
        path = REPO_ROOT / "experiments" / "gazebo_competition_reference" / (theme + ".json")
    if not path.is_file():
        return 404, media, b'{"error":"No Gazebo recording available for this world"}'
    try:
        if path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("Gazebo recording too large")
        data = json.loads(path.read_bytes())
        frames = data["frames"]
        if (data["schema"] != "cdr-gazebo-competition-v1" or
                data["source"] != "gazebo_harmonic_world_pose" or data["world"] != theme or
                len(frames) < 10 or not data["metrics"]["passed"]):
            raise ValueError("Gazebo recording did not pass the motion criteria")
        if data["layout_sha256"] != hashlib.sha256((REPO_ROOT / "world" / "campus_layout.json").read_bytes()).hexdigest():
            raise ValueError("Gazebo recording belongs to a different map revision")
        keys = ("time_s", "x_m", "y_m", "z_m", "speed_mps", "yaw_rad")
        if (not all(all(type(frame[key]) in (int, float) and math.isfinite(frame[key])
                        for key in keys) for frame in frames)
                or any(a["time_s"] >= b["time_s"] for a, b in zip(frames, frames[1:]))
                or frames[0]["time_s"] != 0 or data["duration_sim_s"] != frames[-1]["time_s"]):
            raise ValueError("Invalid Gazebo timestamps or poses")
        return 200, media, json.dumps(data, allow_nan=False).encode()
    except (TypeError, ValueError, KeyError, OSError, OverflowError):
        return 422, media, b'{"error":"Gazebo recording invalid, outdated, or outside acceptance limits"}'


def garden_resource(name: str) -> tuple[int, str, bytes]:
    """Serve *only* known harmless LOD files from the uploaded archive."""
    if not GARDEN_ENTRY.fullmatch(name):
        return 404, "application/json", b'{"error":"invalid Garden asset"}'
    if not GARDEN_ZIP.is_file():
        return 404, "application/json", b'{"error":"Garden archive is not installed"}'
    try:
        with zipfile.ZipFile(GARDEN_ZIP) as archive:
            info = archive.getinfo(name)
            if info.is_dir() or info.file_size > MAX_GARDEN_FILE_SIZE:
                return 413, "application/json", b'{"error":"Garden entry too large"}'
            kind = ("application/json" if name.endswith(".json") else
                    "image/webp" if name.endswith(".webp") else
                    "text/plain; charset=utf-8")
            return 200, kind, archive.read(info)
    except (KeyError, zipfile.BadZipFile, OSError, RuntimeError):
        return 404, "application/json", b'{"error":"Garden archive entry unavailable"}'

@lru_cache(maxsize=2)
def verified_garden_source(path: str, size: int, mtime_ns: int) -> bool:
    # Stat keys invalidate the digest when an uploaded archive changes.
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() == (
            'e2c82908d3c871c47dc4e6498529944afaebd7d01cf130b65aa0bf01202086c3')


def garden_status() -> dict:
    """Public diagnostic only; never leak server filesystem or credentials."""
    if not GARDEN_ZIP.is_file():
        return {"installed": False, "format": "multi-file 3DGS LOD zip"}
    try:
        with zipfile.ZipFile(GARDEN_ZIP) as z:
            names = set(z.namelist())
            metadata = json.loads(z.read("lod-meta.json"))
            valid = (metadata.get("lodLevels") == 4 and
                     isinstance(metadata.get("filenames"), list) and
                     bool(metadata["filenames"]) and
                     all(n in names for n in metadata["filenames"]))
            stat = GARDEN_ZIP.stat()
            return {"installed": valid,
                    "source_verified": valid and verified_garden_source(str(GARDEN_ZIP), stat.st_size, stat.st_mtime_ns),
                    "format": "multi-file 3DGS LOD zip",
                    "entries": len(names),
                    "lod_levels": metadata.get("lodLevels")}
    except (ValueError, zipfile.BadZipFile, KeyError, OSError):
        return {"installed": False, "format": "invalid Garden archive"}

STATIC = {"/garden-pose.js": ("garden-pose.js", "text/javascript; charset=utf-8"),
          "/": ("index.html", "text/html; charset=utf-8"),
          "/studio": ("lichtblick-studio.html", "text/html; charset=utf-8"),
          "/lichtblick-studio.css": ("lichtblick-studio.css", "text/css; charset=utf-8"),
          "/black-studio.css": ("black-studio.css", "text/css; charset=utf-8"),
          "/lichtblick-studio.js": ("lichtblick-studio.js", "text/javascript; charset=utf-8"),
          "/robot-garden": ("robot-garden.html", "text/html; charset=utf-8"),
          "/robot-garden.js": ("robot-garden.js", "text/javascript; charset=utf-8"),
          "/robot-garden.css": ("robot-garden.css", "text/css; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/scene3d.js": ("scene3d.js", "text/javascript; charset=utf-8"),
          "/vendor/three.min.js": ("vendor/three.min.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8"),
          "/vendor/STLLoader.js": ("vendor/STLLoader.js", "text/javascript; charset=utf-8"),
          "/vendor/ColladaLoader.js": ("vendor/ColladaLoader.js", "text/javascript; charset=utf-8"),
          "/command-center.css": ("command-center.css", "text/css; charset=utf-8"),
          "/cad-enhancement.js": ("cad-enhancement.js", "text/javascript; charset=utf-8"),
          "/analytics.js": ("analytics.js", "text/javascript; charset=utf-8"),
          "/environment-detail.js": ("environment-detail.js", "text/javascript; charset=utf-8"),
          "/engineering-audit.js": ("engineering-audit.js", "text/javascript; charset=utf-8"),
          "/v3.css": ("v3.css", "text/css; charset=utf-8"),
          "/v4.css": ("v4.css", "text/css; charset=utf-8"),
          "/collision-debug.js": ("collision-debug.js", "text/javascript; charset=utf-8"),
          "/garden-splat.js": ("garden-splat.js", "text/javascript; charset=utf-8"),
          "/garden-splat.css": ("garden-splat.css", "text/css; charset=utf-8")}
# Asset paths are fixed and reviewed. Never allow arbitrary file system traversal.
for _name in (
    "robot/rbot-wheel.stl", "robot/rbot-camera.stl", "robot/delivery-cad-part.stl",
    "robot/rbot-chassis.stl", "robot/mecanum-chassis.stl",
    "world/warehouse-shelf.dae", "world/warehouse-lamp.dae",
    "world/warehouse-cargo.dae", "world/warehouse-roof.dae",
    "world/cafe-table.dae", "world/clearpath-office.dae",
):
    STATIC["/assets/" + _name] = ("assets/" + _name,
        "model/stl" if _name.endswith(".stl") else "model/vnd.collada+xml")
for _name in ("Maple.jpg", "Wood_Floor_Dark.jpg"):
    _asset = "assets/world/" + _name
    STATIC["/" + _asset] = (_asset,"image/jpeg")
for _name in (
    "ShelfD_01","ShelfD_02","ShelfD_03","ShelfD_04",
    "Lamp_01","RoofB_01","ClutteringA_01","ClutteringA_02","ClutteringA_03"
):
    _asset = "assets/materials/textures/aws_robomaker_warehouse_" + _name + ".png"
    STATIC["/" + _asset] = (_asset,"image/png")


def response_for(path: str) -> tuple[int, str, bytes]:
    parsed = urlsplit(path)
    if parsed.path.startswith("/garden-assets/"):
        return garden_resource(parsed.path[len("/garden-assets/"):])
    if parsed.path == "/api/competition-gazebo":
        options = parse_qs(parsed.query)
        themes = options.get("world", [])
        return competition_recording(themes[0] if len(themes) == 1 else "")
    if parsed.path == "/api/garden-asset":
        return 200, "application/json", json.dumps(garden_status()).encode("utf-8")
    if parsed.path == "/api/garden-gazebo-run":
        return gazebo_garden_resource()
    if parsed.path in STATIC:
        filename, media_type = STATIC[parsed.path]
        return 200, media_type, (ROOT / filename).read_bytes()
    if parsed.path == "/api/references":
        catalog = Path(__file__).resolve().parents[1] / "integrations/reference_catalog.json"
        return 200, "application/json", catalog.read_bytes()
    if parsed.path == "/api/gazebo-evidence":
        # Archived physics-engine odometry from an identified historical CI run.
        # Never label these values as current, live or hardware measurements.
        evidence = Path(__file__).resolve().parents[1] / "experiments/gazebo_smoke/motion_summary.json"
        return 200, "application/json", evidence.read_bytes()
    if parsed.path in ("/api/map", "/api/occupancy"):
        try:
            query = parse_qs(parsed.query, strict_parsing=True)
            if set(query) - {"world"} or any(len(v) != 1 for v in query.values()):
                raise ValueError("unknown or duplicate map option")
            theme = query.get("world", ["campus"])[0]
            world = Campus(theme=theme)
            if parsed.path == "/api/map":
                return 200, "application/json", json.dumps(world.as_dict()).encode()
            nx, ny = world.shape
            cells = [[i, j] for i in range(nx) for j in range(ny) if not world.free((i, j))]
            return 200, "application/json", json.dumps({
                "geometry_schema": "cdr-shared-collision-world-v4",
                "world": theme, "width": nx, "height": ny,
                "resolution_m": world.resolution,
                "blocked_cells": cells,
                "robot_radius_m": world.robot_radius,
                "safety_margin_m": world.safety_margin
            }).encode()
        except ValueError as exc:
            return 400, "application/json", json.dumps({"error": str(exc)}).encode()
    if parsed.path == "/api/run":
        try:
            query = parse_qs(parsed.query, strict_parsing=True)
            if any(len(v) != 1 for v in query.values()):
                raise ValueError("duplicate options not allowed")
            unknown = set(query)-{"destination", "scenario", "seed", "handover", "world"}
            if unknown:
                raise ValueError("unknown option")
            seed = int(query.get("seed", ["7"])[0])
            if not 0 <= seed <= 1000000:
                raise ValueError("seed out of range")
            handover = query.get("handover", ["authorized"])[0]
            if handover not in ("authorized", "denied"):
                raise ValueError("invalid handover")
            options = ReplayOptions(
                seed=seed, destination=query.get("destination", ["library"])[0],
                scenario=query.get("scenario", ["construction"])[0],
                authorized_handover=(handover == "authorized"))
            world = Campus(theme=query.get("world", ["campus"])[0])
            return 200, "application/json", json.dumps(replay(options, campus=world)).encode()
        except (TypeError, ValueError) as exc:
            return 400, "application/json", json.dumps({"error": str(exc)}).encode()
    return 404, "application/json", b'{"error":"not found"}'


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        code, media_type, body = response_for(self.path)
        self.send_response(code)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        # Only the first-party Garden renderer can be framed, by this same origin.
        is_garden_lab = urlsplit(self.path).path == "/robot-garden"
        self.send_header("X-Frame-Options", "SAMEORIGIN" if is_garden_lab else "DENY")
        if is_garden_lab:
            # CDN modules are pinned to versions. Only this experimental lab
            # can load the PlayCanvas viewer and local Gaussian asset blobs.
            policy = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                      "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                      "connect-src 'self' blob: https:; "
                      "img-src 'self' data: blob: https:; "
                      "font-src 'self' data: https://cdn.jsdelivr.net; "
                      "worker-src 'self' blob:; object-src 'none'; frame-ancestors 'self'")
        else:
            policy = ("default-src 'self'; script-src 'self'; style-src 'self'; "
                      "img-src 'self' data:; connect-src 'self'; frame-src 'self'; "
                      "object-src 'none'; frame-ancestors 'none'")
        self.send_header("Content-Security-Policy", policy)
        self.end_headers()
        self.wfile.write(body)


def main():
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=8765)
    args = p.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        print(f"Campus diagnostic console: http://127.0.0.1:{server.server_port}")
        server.serve_forever()


if __name__ == "__main__":
    main()
