#!/usr/bin/env python3
"""Real-app low storage journeys on a small volume (scratch CI harness, safest round).

drive.py save --app BIN --volume DIR --out DIR --tag NAME [--env JSON] [--pause-at S --resume-at S]
              [--audio-stimulus] [--recover-after] [--start-free-mib N]
drive.py watch|fill|unfill ...

Every app launch uses an isolated profile under --out and a recordings
folder on --volume. Free space on the volume is set with a filler file that
is only ever written after checking the volume is a mount point (or S: on
Windows), and never past the volume size.
"""

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

MIB = 1024 * 1024
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+)Z")
MEDIA_EXT = (".mp4", ".m4a", ".ogg", ".wav", ".aac", ".mp3", ".mov", ".webm", ".flac", ".opus")


def now():
    return time.strftime("%H:%M:%S")


def log_time(line):
    match = STAMP.match(line)
    if not match:
        return None
    text = match.group(1)
    head, frac = text.split(".")
    stamp = datetime.strptime(head, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    return stamp + float("0." + frac)


class Sampler:
    """Free space on the volume every 50 ms, in memory, for the save peak."""

    def __init__(self, volume):
        self.volume = volume
        self.rows = []
        self.stop_flag = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def loop(self):
        while not self.stop_flag.is_set():
            try:
                self.rows.append((time.time(), shutil.disk_usage(self.volume).free))
            except OSError:
                pass
            time.sleep(0.05)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.stop_flag.set()
        self.thread.join(5)

    def free_at(self, t):
        best = None
        for stamp, free in self.rows:
            if stamp <= t:
                best = free
            else:
                break
        return best

    def min_between(self, a, b):
        values = [free for stamp, free in self.rows if a <= stamp <= b]
        return min(values) if values else None

    def dump(self, path):
        with open(path, "w") as handle:
            handle.write("t,free_bytes\n")
            for stamp, free in self.rows:
                handle.write(f"{stamp:.3f},{free}\n")


class Run:
    def __init__(self, args):
        self.args = args
        self.out = os.path.abspath(args.out)
        os.makedirs(self.out, exist_ok=True)
        self.volume = args.volume
        self.events = open(os.path.join(self.out, "events.jsonl"), "a")
        self.shot_index = 0

    def event(self, kind, **fields):
        fields.update(kind=kind, t=time.time(), clock=now())
        line = json.dumps(fields)
        print("EVENT " + line, flush=True)
        self.events.write(line + "\n")
        self.events.flush()

    def check_volume(self):
        if IS_WIN:
            ok = os.path.splitdrive(os.path.abspath(self.volume))[0].upper() == "S:"
        else:
            ok = os.path.ismount(self.volume)
        if not ok:
            raise SystemExit(f"refusing to fill {self.volume}: not the small volume")

    def free(self):
        return shutil.disk_usage(self.volume).free

    def total(self):
        return shutil.disk_usage(self.volume).total

    def filler(self):
        return os.path.join(self.volume, "filler.bin")

    def filler_size(self):
        return os.path.getsize(self.filler()) if os.path.exists(self.filler()) else 0

    def fill_to(self, target_free):
        self.check_volume()
        path = self.filler()
        size = self.filler_size()
        current = self.free()
        if current > target_free:
            grow = current - target_free
            if size + grow > self.total():
                raise SystemExit("filler would exceed the volume")
            chunk = b"\x5a" * (8 * MIB)
            with open(path, "ab") as handle:
                left = grow
                while left > 0:
                    n = min(left, len(chunk))
                    handle.write(chunk[:n])
                    left -= n
                handle.flush()
                os.fsync(handle.fileno())
        elif current < target_free and size > 0:
            shrink = min(size, target_free - current)
            with open(path, "r+b") as handle:
                handle.truncate(size - shrink)
                os.fsync(handle.fileno())
        time.sleep(1)
        self.event("fill", target_mib=target_free // MIB, free_mib=self.free() // MIB,
                   filler_mib=self.filler_size() // MIB)

    def unfill(self):
        if os.path.exists(self.filler()):
            os.remove(self.filler())
        time.sleep(1)
        self.event("unfill", free_mib=self.free() // MIB)

    def screenshot(self, label):
        self.shot_index += 1
        name = f"{self.shot_index:03d}-{label}.png"
        path = os.path.join(self.out, "shots", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            if IS_MAC:
                subprocess.run(["screencapture", "-x", path], timeout=20, check=False)
            elif IS_LINUX:
                subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "x11grab",
                                "-i", os.environ.get("DISPLAY", ":78"), "-frames:v", "1", path],
                               timeout=20, check=False)
            else:
                script = (
                    "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
                    "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
                    "$i=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
                    "$g=[System.Drawing.Graphics]::FromImage($i);"
                    "$g.CopyFromScreen($b.Left,$b.Top,0,0,$i.Size);"
                    f"$i.Save('{path}')"
                )
                subprocess.run(["powershell", "-NoProfile", "-Command", script], timeout=30, check=False)
        except Exception as error:
            print(f"screenshot failed: {error}", flush=True)
        self.event("shot", label=label, file=name)
        return name

    def profile(self, name):
        root = os.path.join(self.out, name)
        os.makedirs(os.path.join(root, "logs"), exist_ok=True)
        store = os.path.join(root, "store")
        if not os.path.exists(store):
            general = {
                "enableNotifications": False,
                "hasCompletedOnboarding": True,
                "hasCompletedStartup": True,
                "recordingCountdown": 0,
                "enableTelemetry": False,
                "disableAutoOpenLinks": True,
            }
            if self.args.general:
                general.update(json.loads(self.args.general))
            with open(store, "w") as handle:
                json.dump({
                    "general_settings": general,
                    "recording_start_safety": {"confirmBeforeRecordingWithoutMicrophone": False},
                }, handle)
        return root

    def recordings(self):
        path = os.path.join(self.volume, "recordings")
        os.makedirs(path, exist_ok=True)
        return path

    def launch(self, profile, tag, extra, app=None):
        log_path = os.path.join(profile, f"{tag}.log")
        env = dict(os.environ)
        env.update({
            "CAP_GPUI_APP_DATA_DIR": profile,
            "CAP_GPUI_RECORDINGS_DIR": self.recordings(),
            "CAP_GPUI_LOG_DIR": os.path.join(profile, "logs"),
            "CAP_GPUI_NO_TRAY": "1",
            "CAP_GPUI_NO_MENUS": "1",
            "CAP_GPUI_AUTO_NO_MIC": "1",
            "CAP_GPUI_MUTE_AUDIO": "1",
            "CAP_GPUI_LOCALE": "en",
            "RUST_LOG": "cap_gpui=info,cap_recording=info,cap_utils=info",
        })
        for key, value in extra.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        handle = open(log_path, "w")
        process = subprocess.Popen([app or self.args.app], env=env, stdout=handle, stderr=subprocess.STDOUT)
        self.event("launch", tag=tag, pid=process.pid, env=extra, app=app or self.args.app)
        return process, log_path

    def kill(self, process, tag):
        if process.poll() is None:
            process.kill()
            try:
                process.wait(20)
            except subprocess.TimeoutExpired:
                pass
        self.event("kill", tag=tag, code=process.returncode)
        time.sleep(2)

    @staticmethod
    def read_log(path):
        try:
            with open(path, errors="replace") as handle:
                return ANSI.sub("", handle.read())
        except FileNotFoundError:
            return ""

    def projects(self):
        return sorted(glob.glob(os.path.join(self.recordings(), "*.cap")))

    @staticmethod
    def tree_bytes(path):
        total = 0
        for root, _, files in os.walk(path):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
        return total

    def wait_log(self, process, log_path, patterns, timeout, sample=None, shot_every=None, label="wait"):
        started = time.time()
        last_shot = 0
        while True:
            text = self.read_log(log_path)
            for pattern in patterns:
                if pattern in text:
                    return pattern
            if process.poll() is not None:
                self.event("exited", label=label, code=process.returncode)
                return None
            if time.time() - started > timeout:
                self.event("timeout", label=label)
                return None
            if sample:
                sample()
            if shot_every and time.time() - last_shot >= shot_every:
                self.screenshot(label)
                last_shot = time.time()
            time.sleep(2)

    # Media checks -------------------------------------------------------------

    @staticmethod
    def probe_streams(path):
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-count_packets", "-count_frames",
             "-show_entries",
             "stream=index,codec_type,codec_name,nb_read_frames,nb_read_packets,width,height,avg_frame_rate,sample_rate,channels,duration"
             ":format=duration,format_name", "-of", "json", path],
            capture_output=True, text=True)
        try:
            data = json.loads(result.stdout)
            return {
                "format": data.get("format", {}).get("format_name"),
                "duration": float(data.get("format", {}).get("duration") or 0),
                "streams": [{k: s.get(k) for k in ("index", "codec_type", "codec_name", "nb_read_frames",
                                                   "nb_read_packets", "width", "height", "avg_frame_rate",
                                                   "sample_rate", "channels", "duration")}
                            for s in data.get("streams", [])],
            }
        except Exception:
            return {"error": (result.stderr or "")[-400:]}

    @staticmethod
    def decode_errors(path):
        result = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0", "-f", "null", "-"],
                                capture_output=True, text=True)
        lines = result.stderr.strip().splitlines()
        return {"count": len(lines), "tail": lines[-5:], "exit": result.returncode}

    def tracks_check(self, project):
        """Every media file in the saved project: streams, frames or audio
        frames read, and decode errors."""
        files = []
        for root, _, names in os.walk(os.path.join(project, "content")):
            for name in sorted(names):
                if not name.lower().endswith(MEDIA_EXT):
                    continue
                path = os.path.join(root, name)
                entry = {"path": os.path.relpath(path, project), "bytes": os.path.getsize(path)}
                entry.update(self.probe_streams(path))
                entry["decode_errors"] = self.decode_errors(path)
                files.append(entry)
        meta_paths = []
        try:
            with open(os.path.join(project, "recording-meta.json")) as handle:
                meta = json.load(handle)

            def walk(node, key=None):
                if isinstance(node, dict):
                    for k, v in node.items():
                        walk(v, k)
                elif isinstance(node, list):
                    for v in node:
                        walk(v, key)
                elif isinstance(node, str) and key == "path":
                    full = os.path.join(project, node)
                    meta_paths.append({"path": node, "exists": os.path.exists(full),
                                       "is_dir": os.path.isdir(full)})
            walk(meta)
            segments = meta.get("segments") or meta.get("inner", {}).get("segments") or []
            segment_count = len(segments)
        except Exception as error:
            meta = None
            segment_count = None
            meta_paths.append({"error": str(error)})
        return {"files": files, "meta_paths": meta_paths, "meta_segments": segment_count, "meta": meta}

    def fragments_check(self, project, scratch):
        report = []
        for display in sorted(glob.glob(os.path.join(project, "content", "segments", "*", "*"))):
            if not os.path.isdir(display):
                continue
            init = os.path.join(display, "init.mp4")
            segments = sorted(glob.glob(os.path.join(display, "segment_*.m4s")),
                              key=lambda p: int(re.findall(r"segment_(\d+)", p)[-1]))
            if not os.path.exists(init) or not segments:
                report.append({"track": os.path.relpath(display, project),
                               "files": sorted(os.listdir(display))[:20]})
                continue
            joined = os.path.join(scratch, "joined-" + os.path.basename(os.path.dirname(display)) + "-"
                                  + os.path.basename(display) + ".mp4")
            with open(joined, "wb") as out:
                for part in [init] + segments:
                    with open(part, "rb") as handle:
                        shutil.copyfileobj(handle, out, 16 * MIB)
            probe = self.probe_streams(joined)
            probe.update(track=os.path.relpath(display, project), fragments=len(segments),
                         decode_errors=self.decode_errors(joined),
                         respawn=sorted(os.path.basename(p) for p in glob.glob(os.path.join(display, "respawn-*"))))
            os.remove(joined)
            report.append(probe)
        return report

    def meta_status(self, project):
        try:
            with open(os.path.join(project, "recording-meta.json")) as handle:
                meta = json.load(handle)
            text = json.dumps(meta)
            match = re.search(r'"status":\s*(\{[^}]*\}|"[A-Za-z]+")', text)
            return match.group(1) if match else "none"
        except Exception as error:
            return f"error: {error}"

    def listing(self, project):
        rows = []
        for root, _, files in os.walk(project):
            for name in files:
                path = os.path.join(root, name)
                try:
                    rows.append((os.path.relpath(path, project), os.path.getsize(path)))
                except OSError:
                    pass
        rows.sort()
        return rows


KEY_LINES = (
    "Recording storage",
    "Not enough storage",
    "recording finished",
    "recording failed to stop cleanly",
    "recording stop task died",
    "Studio capture",
    "Studio stop remux complete",
    "studio finalize",
    "Low storage",
    "incomplete recording",
    "Incomplete",
    "recovering an interrupted recording",
    "failed seek validation",
    "passed after normalization",
    "scratch hook",
    "Validating finalized",
    "auto-selecting",
    "auto-record microphone",
    "pause",
    "resume",
    "Paused",
    "Resumed",
    "camera",
    "system audio",
    "System audio",
    "editor project validated",
    "editor instance ready",
    "panicked at",
    " ERROR ",
    "cap-muxer",
    "respawn",
    "Recovered",
    "recovered",
)


def key_lines(text, limit=400):
    out = []
    for line in text.splitlines():
        if any(key in line for key in KEY_LINES):
            out.append(line.strip()[:600])
    return out[-limit:]


def parse_storage_line(line):
    fields = {}
    for key in ("available_bytes", "recording_bytes", "finalization_bytes"):
        match = re.search(key + r"=(\d+)", line)
        if match:
            fields[key] = int(match.group(1))
    return fields


def deep_link(run, profile, action):
    env = dict(os.environ)
    env.update({
        "CAP_GPUI_APP_DATA_DIR": profile,
        "CAP_GPUI_RECORDINGS_DIR": run.recordings(),
        "CAP_GPUI_LOG_DIR": os.path.join(profile, "logs"),
        "CAP_GPUI_NO_TRAY": "1",
        "CAP_GPUI_NO_MENUS": "1",
    })
    url = f"cap-desktop://action?value=%22{action}%22"
    with open(os.path.join(profile, f"deeplink-{action}.log"), "a") as handle:
        try:
            code = subprocess.run([run.args.app, url], env=env, stdout=handle, stderr=subprocess.STDOUT,
                                  timeout=30).returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
    run.event("deep-link", action=action, code=code)


def record(run, profile, tag, extra_env, app=None, max_secs=7200, shot_every=30):
    """Records Studio until the app stops itself, sampling free space every
    50 ms. Returns the log text and timing facts."""
    a = run.args
    extra = {"CAP_GPUI_AUTO_RECORD": f"studio:{max_secs}"}
    extra.update(json.loads(os.environ.get("PROOF_TARGET_ENV", "{}")))
    extra.update(extra_env)
    stimuli = []
    if os.environ.get("PROOF_STIMULUS"):
        stimuli.append(subprocess.Popen(json.loads(os.environ["PROOF_STIMULUS"]), stdout=subprocess.DEVNULL,
                                        stderr=open(os.path.join(run.out, f"{tag}-stimulus.log"), "w")))
    if a.audio_stimulus and os.environ.get("PROOF_AUDIO_STIMULUS"):
        stimuli.append(subprocess.Popen(json.loads(os.environ["PROOF_AUDIO_STIMULUS"]), stdout=subprocess.DEVNULL,
                                        stderr=open(os.path.join(run.out, f"{tag}-audio-stimulus.log"), "w")))
    if stimuli:
        time.sleep(4)
        run.event("stimulus", pids=[s.pid for s in stimuli])
    sampler = Sampler(run.volume).start()
    free_before = run.free()
    process, log_path = run.launch(profile, tag, extra, app=app)
    seen = set()
    samples = open(os.path.join(run.out, f"{tag}-samples.csv"), "w")
    samples.write("t,free_bytes,recording_bytes\n")
    started = time.time()
    capture_started = None
    last_shot = 0
    paused = resumed = False
    muxer_killed = squeezed = False
    crashed = False
    terminal = ("recording finished", "recording failed to stop cleanly", "recording stop task died")
    reserve = 512 * MIB
    while True:
        text = run.read_log(log_path)
        projects = run.projects()
        recording = run.tree_bytes(projects[-1]) if projects else 0
        if capture_started is None and recording > 0:
            capture_started = time.time()
            run.event("capture-started")
        free = run.free()
        stopping = "stopping to save the recording" in text or "Studio capture pipelines stopped" in text \
            or "Studio capture stopped" in text
        headroom = free - a.copies * recording - reserve
        if a.kill_muxer_margin_mib and not muxer_killed and recording > 0 and not stopping \
                and headroom <= a.kill_muxer_margin_mib * MIB:
            if IS_WIN:
                code = subprocess.run(["taskkill", "/F", "/IM", "cap-muxer.exe"], capture_output=True,
                                      text=True).returncode
            else:
                code = subprocess.run(["pkill", "-9", "-x", "cap-muxer"], capture_output=True, text=True).returncode
            muxer_killed = True
            run.event("muxer-killed", code=code, recording_mib=recording / MIB, free_mib=free / MIB,
                      headroom_mib=headroom / MIB)
        if a.kill_app_margin_mib and recording > 0 and not stopping and headroom <= a.kill_app_margin_mib * MIB:
            process.kill()
            try:
                process.wait(20)
            except subprocess.TimeoutExpired:
                pass
            crashed = True
            time.sleep(2)
            run.event("app-killed", code=process.returncode, recording_mib=recording / MIB, free_mib=free / MIB,
                      headroom_mib=headroom / MIB, tree_after_mib=run.tree_bytes(projects[-1]) / MIB,
                      free_after_mib=run.free() / MIB)
            break
        if a.squeeze_at_mib and not squeezed and recording >= a.squeeze_at_mib * MIB and not stopping:
            target = int(a.squeeze_ratio * run.tree_bytes(projects[-1]))
            run.fill_to(target)
            squeezed = True
            rec_now = run.tree_bytes(projects[-1])
            free_now = run.free()
            run.event("squeezed", recording_mib=rec_now / MIB, free_mib=free_now / MIB,
                      ratio=round(free_now / rec_now, 3))
            deep_link(run, profile, "stop_recording")
            rec_now = run.tree_bytes(projects[-1])
            free_now = run.free()
            run.event("manual-stop", recording_mib=rec_now / MIB, free_mib=free_now / MIB,
                      ratio=round(free_now / rec_now, 3),
                      auto_stop_before=("stopping to save the recording" in run.read_log(log_path)))
        samples.write(f"{time.time() - started:.1f},{free},{recording}\n")
        samples.flush()
        for line in key_lines(text, limit=100000):
            if ("Recording storage" in line or "Not enough storage" in line or "Low storage" in line) and line not in seen:
                seen.add(line)
                run.event("log", tag=tag, line=line, free_mib=free // MIB, recording_mib=recording // MIB)
                run.screenshot(f"{tag}-transition")
                last_shot = time.time()
        if any(key in text for key in terminal):
            break
        if process.poll() is not None:
            run.event("exited", tag=tag, code=process.returncode)
            break
        if capture_started and a.pause_at and not paused and time.time() - capture_started >= a.pause_at:
            deep_link(run, profile, "pause_recording")
            paused = True
            run.event("paused", recording_mib=recording // MIB, free_mib=free // MIB)
            time.sleep(2)
            run.screenshot(f"{tag}-paused")
        if paused and a.resume_at and not resumed and time.time() - capture_started >= a.resume_at:
            deep_link(run, profile, "resume_recording")
            resumed = True
            run.event("resumed", recording_mib=recording // MIB, free_mib=free // MIB)
        if time.time() - last_shot >= shot_every:
            run.screenshot(tag)
            last_shot = time.time()
        if time.time() - started > max_secs + 600:
            run.event("timeout", tag=tag)
            break
        time.sleep(2)
    run.capture_secs = (time.time() - capture_started) if capture_started else None
    run.event("loop-ended", crashed=crashed, capture_secs=run.capture_secs)
    run.screenshot(f"{tag}-stopping")
    for stimulus in stimuli:
        stimulus.kill()
    if not crashed:
        for delay in (1, 3, 6):
            time.sleep(delay)
            run.screenshot(f"{tag}-after-stop")
        run.wait_log(process, log_path, ["auto-record main window after the recording"], 60, label=f"{tag}-settle")
        time.sleep(3)
        run.screenshot(f"{tag}-settled")
    sampler.stop()
    sampler.dump(os.path.join(run.out, f"{tag}-fast-samples.csv"))
    text = run.read_log(log_path)
    run.kill(process, tag)
    run.crashed = crashed
    return text, sampler, free_before


def timing(text, sampler, free_before):
    """Stop point and save peak from the app log timestamps and the 50 ms
    free-space samples. Used space = free_before - free (the filler is fixed
    for the whole recording)."""
    facts = {"free_before_mib": free_before // MIB}
    stop_line = None
    marks = {}
    for line in text.splitlines():
        stamp = log_time(line)
        if stamp is None:
            continue
        if "Recording storage is low; stopping to save" in line and "stop_decision" not in marks:
            marks["stop_decision"] = stamp
            stop_line = line
        if "Recording storage is low; stopping soon" in line and "warning" not in marks:
            marks["warning"] = stamp
            facts["warning_line"] = parse_storage_line(line)
        if ("Studio capture pipelines stopped" in line or "Studio capture stopped" in line) and "capture_stopped" not in marks \
                and ("stop_decision" in marks or "Recording storage is low; stopping to save" not in text):
            marks["capture_stopped"] = stamp
        if "auto-record stop requested" in line and "auto_stop_requested" not in marks:
            marks["auto_stop_requested"] = stamp
        if "Studio stop remux complete" in line and "remux_complete" not in marks:
            marks["remux_complete"] = stamp
        if ("recording finished" in line or "recording failed to stop cleanly" in line) and "finished" not in marks:
            marks["finished"] = stamp
        if "Not enough storage to save" in line and "refused" not in marks:
            marks["refused"] = stamp
            facts["refused_line"] = parse_storage_line(line)
    facts["marks"] = marks
    if stop_line:
        facts["stop_line"] = parse_storage_line(stop_line)
    stopped = marks.get("capture_stopped") or marks.get("stop_decision")
    end = marks.get("finished") or marks.get("remux_complete")
    if stopped:
        free_at_stop = sampler.free_at(stopped + 0.05)
        if free_at_stop is not None:
            facts["free_at_capture_stop_mib"] = free_at_stop / MIB
            facts["recording_at_capture_stop_mib"] = (free_before - free_at_stop) / MIB
            if end:
                low = sampler.min_between(stopped, end + 0.5)
                if low is not None:
                    peak = free_at_stop - low
                    rec = free_before - free_at_stop
                    facts["lowest_free_during_save_mib"] = low / MIB
                    facts["peak_extra_during_save_mib"] = peak / MIB
                    facts["peak_extra_multiple"] = round(peak / rec, 3) if rec > 0 else None
                after = sampler.free_at(end + 0.5)
                if after is not None:
                    facts["free_after_save_mib"] = after / MIB
            if end and stopped:
                facts["save_secs"] = round(end - stopped, 3)
    return facts


def scenario_save(run):
    a = run.args
    report = {"tag": a.tag, "volume": run.volume, "total_mib": run.total() // MIB, "app": a.save_app or a.app}
    for project in run.projects():
        shutil.rmtree(project, ignore_errors=True)
    run.fill_to(a.start_free_mib * MIB)
    profile = run.profile(a.tag)
    extra_env = json.loads(a.env) if a.env else {}
    text, sampler, free_before = record(run, profile, a.tag, extra_env, app=a.save_app)
    report["timing"] = timing(text, sampler, free_before)
    report["log"] = key_lines(text)
    report["normalization"] = {
        "validating": sum(1 for l in text.splitlines() if "Validating finalized" in l),
        "normalizing": sum(1 for l in text.splitlines() if "failed seek validation, normalizing via remux" in l),
    }
    projects = run.projects()
    report["projects"] = [os.path.basename(p) for p in projects]
    if not projects:
        return report
    project = projects[-1]
    report["status_after_stop"] = run.meta_status(project)
    report["crashed"] = getattr(run, "crashed", False)
    report["capture_secs"] = getattr(run, "capture_secs", None)
    report["respawn_dirs"] = sorted(os.path.relpath(p, project)
                                    for p in glob.glob(os.path.join(project, "content", "**", "respawn-*"),
                                                       recursive=True))
    report["free_after_stop_mib"] = run.free() // MIB
    report["recording_bytes_after_stop"] = run.tree_bytes(project)
    report["listing"] = run.listing(project)[:80]
    report["listing_count"] = len(run.listing(project))
    report["filler_mib"] = run.filler_size() // MIB
    if "Complete" in report["status_after_stop"]:
        report["tracks"] = run.tracks_check(project)
    else:
        roomy = os.path.join(run.out, "roomy")
        os.makedirs(roomy, exist_ok=True)
        report["fragments"] = run.fragments_check(project, roomy)

    if a.recover_in_place and "Complete" not in report["status_after_stop"]:
        before = run.free()
        rec_before = run.tree_bytes(project)
        low = [before]
        recover_sampler = Sampler(run.volume).start()
        process, log_path = run.launch(profile, "recover-in-place", {"CAP_GPUI_AUTO_RECOVER": "1", **extra_env},
                                       app=a.recover_app or a.save_app)

        def sample_low():
            low[0] = min(low[0], run.free())

        found = run.wait_log(process, log_path, ["incomplete recording action failed", "editor project validated",
                                                 "editor instance ready"], 1200, sample=sample_low, label="recover")
        recover_sampler.stop()
        recover_sampler.dump(os.path.join(run.out, f"{a.tag}-recover-fast-samples.csv"))
        fast_low = min([free for _, free in recover_sampler.rows] or [before])
        time.sleep(4)
        run.screenshot(f"{a.tag}-recover-result")
        rtext = run.read_log(log_path)
        run.kill(process, "recover")
        lowest = min(low[0], fast_low)
        report["recover_in_place"] = {
            "free_before_mib": before / MIB,
            "recording_before_mib": rec_before / MIB,
            "free_before_multiple": round(before / rec_before, 3) if rec_before else None,
            "lowest_free_mib": lowest / MIB,
            "peak_extra_mib": (before - lowest) / MIB,
            "peak_extra_multiple": round((before - lowest) / rec_before, 3) if rec_before else None,
            "outcome": found,
            "status_after": run.meta_status(project),
            "free_after_mib": run.free() / MIB,
            "normalizing": sum(1 for l in rtext.splitlines() if "failed seek validation, normalizing via remux" in l),
            "lines": key_lines(rtext)[-60:],
        }
        if "Complete" in run.meta_status(project):
            report["recover_in_place"]["tracks"] = run.tracks_check(project)
        report["status_after_recover"] = run.meta_status(project)
    process, log_path = run.launch(profile, "relaunch", {})
    run.wait_log(process, log_path, ["__never__"], 14, label="relaunch")
    run.screenshot(f"{a.tag}-relaunch-main-window")
    relaunch = run.read_log(log_path)
    report["relaunch_lines"] = [l[:400] for l in relaunch.splitlines() if "ncomplete" in l or "recover" in l.lower()][-20:]
    run.kill(process, "relaunch")
    process, log_path = run.launch(profile, "library", {"CAP_GPUI_AUTO_LIBRARY": "home"})
    run.wait_log(process, log_path, ["__never__"], 14, label="library")
    run.screenshot(f"{a.tag}-library-window")
    for extra_wait in (16, 30):
        time.sleep(extra_wait)
        run.screenshot(f"{a.tag}-library-window-later")
    visuals_cache = os.path.join(profile, "thumbnail-cache", "library-visuals.json")
    if os.path.exists(visuals_cache):
        shutil.copy(visuals_cache, os.path.join(run.out, f"library-visuals-{a.tag}.json"))
    report["library_visuals"] = open(visuals_cache).read()[:4000] if os.path.exists(visuals_cache) else None
    library = run.read_log(log_path)
    report["library_lines"] = [l[:400] for l in library.splitlines() if "ncomplete" in l or "library" in l.lower()][-20:]
    run.kill(process, "library")

    if a.recover_after and "Complete" not in run.meta_status(project):
        report["filler_before_recover_mib"] = run.filler_size() // MIB
        run.unfill()
        before = run.free()
        low = [before]
        process, log_path = run.launch(profile, "recover", {"CAP_GPUI_AUTO_RECOVER": "1"})

        def sample():
            low[0] = min(low[0], run.free())

        found = run.wait_log(process, log_path, ["incomplete recording action failed", "editor project validated",
                                                 "editor instance ready"], 900, sample=sample, label="recover")
        time.sleep(4)
        run.screenshot(f"{a.tag}-recover-result")
        rtext = run.read_log(log_path)
        run.kill(process, "recover")
        report["recover"] = {
            "free_before_mib": before // MIB,
            "lowest_free_mib": low[0] // MIB,
            "outcome": found,
            "status_after": run.meta_status(project),
            "lines": key_lines(rtext)[-40:],
        }
        if "Complete" in run.meta_status(project):
            report["recover"]["tracks"] = run.tracks_check(project)
    report["status_final"] = run.meta_status(project)
    return report


def scenario_fill(run):
    run.fill_to(run.args.start_free_mib * MIB)
    return {"free_mib": run.free() // MIB}


def scenario_watch(run):
    samples = open(os.path.join(run.out, "watch-samples.csv"), "w")
    samples.write("epoch,free_bytes,recording_bytes\n")
    last_shot = 0
    last_tree = 0
    recording = 0
    lowest = run.free()
    for _ in range(6 * 3600 * 10):
        if os.path.exists(run.args.until_file):
            break
        free = run.free()
        if time.time() - last_tree >= 1:
            projects = run.projects()
            recording = run.tree_bytes(projects[-1]) if projects else 0
            last_tree = time.time()
        lowest = min(lowest, free)
        samples.write(f"{time.time():.3f},{free},{recording}\n")
        if time.time() - last_shot >= 10:
            samples.flush()
            run.screenshot("watch")
            last_shot = time.time()
        time.sleep(0.1)
    samples.close()
    return {"lowest_free_mib": lowest // MIB}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario", choices=["save", "fill", "watch", "unfill"])
    parser.add_argument("--app", required=True)
    parser.add_argument("--save-app", default=None)
    parser.add_argument("--volume", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--tag", default="floor")
    parser.add_argument("--env", default="")
    parser.add_argument("--pause-at", type=int, default=0)
    parser.add_argument("--resume-at", type=int, default=0)
    parser.add_argument("--audio-stimulus", action="store_true")
    parser.add_argument("--recover-after", action="store_true")
    parser.add_argument("--start-free-mib", type=int, default=2300)
    parser.add_argument("--until-file", default="")
    parser.add_argument("--general", default="")
    parser.add_argument("--copies", type=int, default=3)
    parser.add_argument("--kill-app-margin-mib", type=int, default=0)
    parser.add_argument("--kill-muxer-margin-mib", type=int, default=0)
    parser.add_argument("--squeeze-at-mib", type=int, default=0)
    parser.add_argument("--squeeze-ratio", type=float, default=0.0)
    parser.add_argument("--recover-in-place", action="store_true")
    parser.add_argument("--recover-app", default=None)
    args = parser.parse_args()
    run = Run(args)
    run.check_volume()
    run.event("start", scenario=args.scenario, tag=args.tag, free_mib=run.free() // MIB, total_mib=run.total() // MIB)
    if args.scenario == "unfill":
        for project in run.projects():
            shutil.rmtree(project, ignore_errors=True)
        run.unfill()
        return
    report = {"save": scenario_save, "fill": scenario_fill, "watch": scenario_watch}[args.scenario](run)
    name = f"report-{args.tag}.json" if args.scenario == "save" else f"report-{args.scenario}.json"
    with open(os.path.join(run.out, name), "w") as handle:
        json.dump(report, handle, indent=2)
    summary = {k: report.get(k) for k in ("tag", "timing", "status_after_stop", "status_final", "normalization",
                                          "crashed", "capture_secs", "respawn_dirs")}
    if report.get("recover_in_place"):
        summary["recover_in_place"] = {k: v for k, v in report["recover_in_place"].items()
                                       if k not in ("lines", "tracks")}
    print("REPORT " + json.dumps(summary)[:6000], flush=True)
    if args.scenario == "save":
        for project in run.projects():
            shutil.rmtree(project, ignore_errors=True)
        run.unfill()


if __name__ == "__main__":
    main()
