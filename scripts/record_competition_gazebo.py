"""Record chassis world pose and wheel odometry from a Gazebo Harmonic experiment."""
from __future__ import annotations

import argparse
from bisect import bisect_left
from contextlib import ExitStack
from hashlib import file_digest, sha256
import json
from math import atan2, hypot, isfinite, pi, remainder, sqrt
from pathlib import Path
import re
import subprocess
import tempfile
import time

from generate_campus_gazebo import Campus, construct
from export_garden_odometry import BLOCK, NUMBER


ROOT = Path(__file__).resolve().parents[1]
SCENE_TOPIC = "/world/campus_test/dynamic_pose/info"
ODOM_TOPIC = "/model/cdr01/odometry"
SOURCE = "gazebo_harmonic_world_pose"
SCHEMA = "cdr-gazebo-competition-v1"


def value(name: str, message: str) -> float:
    match = NUMBER(name, message)
    return float(match.group(1)) if match else 0.0


def decode(raw: str, *, scene: bool) -> list[dict]:
    frames = []
    for message in re.split(r"(?=^header\s*\{)", raw, flags=re.M):
        stamp = BLOCK("stamp", message)
        if not stamp:
            continue
        t = value("sec", stamp[1]) + value("nsec", stamp[1]) * 1e-9
        if scene:
            models = re.split(r"(?=^pose\s*\{)", message, flags=re.M)[1:]
            message = next((pose for pose in models if re.search(r'^\s*name:\s*"cdr01"', pose, re.M)), "")
        pos, ori = BLOCK("position", message), BLOCK("orientation", message)
        if not pos or not ori:
            continue
        x, y, z, w = (value(axis, ori[1]) for axis in "xyzw")
        norm2 = x*x + y*y + z*z + w*w
        if norm2 < .5 or norm2 > 1.5:
            raise ValueError("Invalid orientation in Gazebo message")
        yaw = atan2(2*(w*z+x*y), norm2-2*(y*y+z*z))
        frame = dict(time_s=t, x_m=value("x", pos[1]), y_m=value("y", pos[1]),
                     z_m=value("z", pos[1]), yaw_rad=yaw)
        if not all(isfinite(v) for v in frame.values()):
            raise ValueError("Nonfinite Gazebo pose")
        if not frames or t > frames[-1]["time_s"]:
            frames.append(frame)
    if len(frames) < 10:
        raise ValueError("Insufficient recorded Gazebo messages")
    return frames


def path_length(frames: list[dict]) -> float:
    return sum(hypot(b["x_m"]-a["x_m"], b["y_m"]-a["y_m"]) for a, b in zip(frames, frames[1:]))


def summarize(scene: list[dict], odom: list[dict]) -> dict:
    time_index = [point["time_s"] for point in odom]
    world_origin, odom_origin = scene[0], odom[0]
    errors = []
    for pose in scene:
        index = bisect_left(time_index, pose["time_s"])
        nearby = time_index[max(0, index-1):index+1]
        t = min(nearby, key=lambda stamp: abs(stamp-pose["time_s"]))
        if abs(t-pose["time_s"]) > .075:
            continue
        measured = odom[bisect_left(time_index, t)]
        errors.append(sum(((pose[k]-world_origin[k])-(measured[k]-odom_origin[k]))**2 for k in ("x_m", "y_m")))
    last_t = scene[-1]["time_s"]
    tail = [pose for pose in scene if pose["time_s"] >= last_t-2]
    duration = tail[-1]["time_s"]-tail[0]["time_s"]
    if len(errors) < 10 or duration < 1.8:
        raise ValueError("Insufficient common Gazebo timestamps or stationary observation window")
    distance = path_length(scene)
    turn = max(abs(remainder(pose["yaw_rad"]-world_origin["yaw_rad"],2*pi)) for pose in scene)
    stop_speed = path_length(tail)/duration
    tail_turn = abs(remainder(tail[-1]["yaw_rad"]-tail[0]["yaw_rad"],2*pi))/duration
    summary = {
        "world_pose_travel_m": round(distance, 4),
        "max_yaw_displacement_rad": round(turn, 4),
        "final_mean_speed_mps": round(stop_speed, 4),
        "final_mean_yaw_rate_radps": round(tail_turn, 4),
        "position_odometry_rmse_m": round(sqrt(sum(errors)/len(errors)), 5),
        "matched_samples": len(errors),
        "passed": distance >= .5 and .8 <= turn <= 2.1 and stop_speed <= .03 and tail_turn <= .03,
    }
    return summary


def stop_process(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def command(linear: float, angular: float) -> None:
    subprocess.run(["gz", "topic", "-t", "/model/cdr01/cmd_vel", "-m", "gz.msgs.Twist",
                    "-p", f"linear: {{x: {linear}}} angular: {{z: {angular}}}"],
                   check=True, timeout=5, stdout=subprocess.DEVNULL)


def record(theme: str, directory: Path) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    world = construct(theme)
    subprocess.run(["gz", "sdf", "-k", str(world)], check=True, timeout=30)
    with ExitStack() as stack:
        log = stack.enter_context((directory/"server.log").open("w"))
        server = subprocess.Popen(["gz", "sim", "-s", "-r", "-v", "3", str(world)], stdout=log, stderr=subprocess.STDOUT)
        stack.callback(stop_process, server)
        for _ in range(30):
            topics = subprocess.run(["gz", "topic", "-l"], capture_output=True, text=True, timeout=5, check=True).stdout.splitlines()
            if SCENE_TOPIC in topics and ODOM_TOPIC in topics:
                break
            if server.poll() is not None:
                raise RuntimeError("Gazebo stopped before publishing pose and odometry")
            time.sleep(.5)
        else:
            raise RuntimeError("Gazebo scene or odometry topic unavailable")
        for filename, topic in (("scene.txt", SCENE_TOPIC), ("odom.txt", ODOM_TOPIC)):
            handle = stack.enter_context((directory/filename).open("w"))
            subscriber = subprocess.Popen(["gz", "topic", "-e", "-t", topic], stdout=handle)
            stack.callback(stop_process, subscriber)
        time.sleep(2)
        try:
            for linear, angular, seconds in ((.30, 0, 3.1), (0, 0, 1.3), (0, .45, 3.5),
                                              (0, 0, .8), (.24, 0, 2.8), (0, 0, 3.5)):
                command(linear, angular)
                time.sleep(seconds)
        finally:
            command(0, 0)
    scene = decode((directory/"scene.txt").read_text(), scene=True)
    odom = decode((directory/"odom.txt").read_text(), scene=False)
    metrics = summarize(scene, odom)
    campus = Campus(theme=theme)
    clearance = min(campus.clearance((pose["x_m"], pose["y_m"])) for pose in scene)
    metrics["minimum_map_clearance_m"] = round(clearance, 4)
    metrics["passed"] = metrics["passed"] and clearance > 0
    with world.open("rb") as stream:
        world_hash = file_digest(stream, "sha256").hexdigest()
    initial = scene[0]["time_s"]
    for a, b in zip(scene, scene[1:]):
        b["speed_mps"] = hypot(b["x_m"]-a["x_m"], b["y_m"]-a["y_m"])/(b["time_s"]-a["time_s"])
    scene[0]["speed_mps"] = 0.0
    for pose in scene:
        pose["time_s"] = round(pose["time_s"]-initial, 7)
    layout_hash = sha256((ROOT/"world"/"campus_layout.json").read_bytes()).hexdigest()
    result = {"layout_sha256": layout_hash, "schema": SCHEMA, "source": SOURCE, "world": theme, "sdf_sha256": world_hash,
              "duration_sim_s": scene[-1]["time_s"], "metrics": metrics, "frames": scene}
    # Commit a complete JSON recording atomically, even if an acceptance limit fails.
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as stream:
        json.dump(result, stream, allow_nan=False, separators=(",", ":"))
        temporary = Path(stream.name)
    temporary.chmod(0o644)
    temporary.replace(directory/"latest_run.json")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("world", choices=("campus", "warehouse"))
    args = parser.parse_args()
    result = record(args.world, ROOT/"experiments"/"competition_gazebo"/args.world)
    print(json.dumps(result["metrics"], indent=2))
    if not result["metrics"]["passed"]:
        raise SystemExit("Gazebo motion acceptance thresholds failed")
