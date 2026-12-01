#!/usr/bin/env python3
"""Index every decoded video frame and flag possible shot boundaries."""

import argparse
import csv
import hashlib
import json
import re
import subprocess
from contextlib import contextmanager
from fractions import Fraction
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory


FRAME_HEADER = re.compile(r"^frame:\s*(\d+)\s+pts:\s*(-?\d+)\s+pts_time:")
FRAME_FIELDS = [
    "frame", "pts", "source_time_s", "relative_time_s", "duration_pts",
    "scdet_score", "scdet_mafd",
]
CANDIDATE_FIELDS = [
    "previous_frame", "previous_pts", "previous_relative_time_s", *FRAME_FIELDS,
]
OUTPUTS = ("frames.csv", "candidates.csv", "scan.json")


def run_tool(command, output_path):
    with output_path.open("wb") as output:
        result = subprocess.run(command, stdout=output, stderr=subprocess.PIPE)
    if result.returncode or result.stderr.strip():
        detail = result.stderr.decode("utf-8", errors="replace").strip()[-4000:]
        raise RuntimeError(f"{command[0]} exited with {result.returncode}: {detail}")


@contextmanager
def output_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / ".scan-in-progress"
    try:
        lock.touch(exist_ok=False)
    except FileExistsError as error:
        raise ValueError(f"A scan already has a lock in {directory}.") from error
    try:
        if any((directory / name).exists() for name in OUTPUTS):
            raise ValueError(f"One or more scan outputs already exist in {directory}.")
        yield
    finally:
        lock.unlink(missing_ok=True)


def probe_frames(path):
    with path.open(encoding="utf-8") as rows:
        for line in rows:
            if not line.startswith("frame|"):
                continue
            fields = dict(field.split("=", 1) for field in line.rstrip().split("|")[1:]
                          if "=" in field)
            pts = fields.get("best_effort_timestamp")
            if pts in (None, "N/A"):
                pts = fields.get("pts")
            if pts in (None, "N/A"):
                raise ValueError("ffprobe returned a decoded frame without a usable PTS.")
            duration = fields.get("duration")
            if duration in (None, "N/A"):
                duration = fields.get("pkt_duration")
            yield int(pts), int(duration) if duration not in (None, "N/A") else None


def scene_frames(path):
    row = None
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            if line.startswith("frame:"):
                if row is not None:
                    yield row
                header = FRAME_HEADER.match(line)
                if not header:
                    raise ValueError(f"Unusable FFmpeg frame header: {line.rstrip()}")
                row = {
                    "frame": int(header.group(1)),
                    "pts": int(header.group(2)),
                    "candidate": False,
                }
                continue
            key, _, value = line.rstrip().partition("=")
            if row is not None and key == "lavfi.scd.score":
                row["scdet_score"] = value
            if row is not None and key == "lavfi.scd.mafd":
                row["scdet_mafd"] = value
            if row is not None and key == "lavfi.scd.time":
                row["candidate"] = True
    if row is not None:
        yield row


def seconds(ticks, time_base):
    return f"{float(ticks * time_base):.9f}"


def write_scan(work, time_base):
    with (
        (work / "frames.csv").open("w", encoding="utf-8", newline="") as frames_file,
        (work / "candidates.csv").open("w", encoding="utf-8", newline="") as cuts_file,
    ):
        frames = csv.DictWriter(frames_file, FRAME_FIELDS)
        cuts = csv.DictWriter(cuts_file, CANDIDATE_FIELDS)
        frames.writeheader()
        cuts.writeheader()
        paired = zip_longest(probe_frames(work / "probe.txt"), scene_frames(work / "scene.txt"))
        previous = None
        first_pts = None
        non_increasing = 0
        candidate_count = 0
        for index, (probe, scene) in enumerate(paired):
            if probe is None or scene is None:
                raise ValueError(f"Independent decodes have different frame counts at frame {index}.")
            pts, duration = probe
            if scene["frame"] != index or scene["pts"] != pts:
                raise ValueError(
                    f"Decoded frame alignment disagrees at frame {index}: "
                    f"ffprobe PTS {pts}, FFmpeg frame {scene['frame']} PTS {scene['pts']}."
                )
            if first_pts is None:
                first_pts = pts
            candidate = scene.pop("candidate")
            scene["duration_pts"] = duration if duration is not None and duration > 0 else None
            scene["source_time_s"] = seconds(pts, time_base)
            scene["relative_time_s"] = seconds(pts - first_pts, time_base)
            if not {"scdet_score", "scdet_mafd"}.issubset(scene):
                raise ValueError(f"Missing scene detector metadata at frame {index}.")
            frames.writerow(scene)
            if previous is not None:
                non_increasing += pts <= previous["pts"]
                if candidate:
                    cuts.writerow({
                        "previous_frame": previous["frame"],
                        "previous_pts": previous["pts"],
                        "previous_relative_time_s": previous["relative_time_s"],
                        **scene,
                    })
                    candidate_count += 1
            previous = scene

    if previous is None:
        raise ValueError("No video frames were decoded.")
    end_pts = (
        previous["pts"] + previous["duration_pts"]
        if previous["duration_pts"] is not None
        else None
    )
    return {
        "decoded_frames": previous["frame"] + 1,
        "independent_decode_agreement": "frame count and integer PTS match",
        "candidate_count": candidate_count,
        "first_pts": first_pts,
        "last_pts": previous["pts"],
        "end_pts_exclusive": end_pts,
        "non_increasing_pts_intervals": non_increasing,
    }


def scan(source, output, ffmpeg, ffprobe, threshold):
    if not source.is_file():
        raise ValueError(f"Source must be an existing local file: {source}")
    original = source.stat()
    digest = hashlib.sha256()
    with source.open("rb") as data:
        for block in iter(lambda: data.read(1024 * 1024), b""):
            digest.update(block)

    with output_lock(output), TemporaryDirectory(prefix=".scan-", dir=output) as scratch:
        work = Path(scratch)
        probe_command = [ffprobe, "-v", "error", "-select_streams", "V:0"]
        run_tool(
            [*probe_command, "-show_streams", "-show_format", "-of", "json", str(source)],
            work / "source.json",
        )
        metadata = json.loads((work / "source.json").read_text(encoding="utf-8"))
        if not metadata.get("streams"):
            raise ValueError("No usable video stream was found.")
        stream = metadata["streams"][0]
        time_base = Fraction(stream["time_base"])
        if time_base <= 0:
            raise ValueError(f"Invalid video stream time base: {time_base}")
        run_tool([
            *probe_command, "-show_frames", "-show_entries",
            "frame=best_effort_timestamp,pts,duration,pkt_duration",
            "-of", "compact", str(source),
        ], work / "probe.txt")
        run_tool([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-xerror", "-copyts", "-noautorotate",
            "-i", str(source), "-map", "0:V:0",
            "-vf", f"scdet=threshold={threshold:g},metadata=mode=print:file=-",
            "-fps_mode", "passthrough", "-f", "null", "-",
        ], work / "scene.txt")
        summary = write_scan(work, time_base)

        current = source.stat()
        if (original.st_size, original.st_mtime_ns) != (current.st_size, current.st_mtime_ns):
            raise ValueError("The source file changed during scanning. Retry with a stable source.")
        report = {
            "source": str(source),
            "size_bytes": original.st_size,
            "sha256": digest.hexdigest(),
            "stream": stream,
            "format_name": metadata.get("format", {}).get("format_name"),
            "time_base": stream["time_base"],
            "scdet_threshold": threshold,
            **summary,
            "coverage": "machine scan of each decoded video frame",
            "timing": "integer PTS in stream time base; relative zero is first decoded frame",
            "limitations": [
                "Candidates require visual verification and continuous review for missed edits.",
                "Scene change scores do not classify camera movement, transitions, or audio.",
                "End PTS is unavailable when the final decoded frame has no positive duration.",
            ],
        }
        (work / "scan.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        published = []
        try:
            for name in OUTPUTS:
                published.append((work / name).rename(output / name))
        except OSError:
            for path in published:
                path.unlink(missing_ok=True)
            raise
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--threshold", type=float, default=10.0)
    args = parser.parse_args()
    if not 0 <= args.threshold <= 100:
        parser.error("--threshold must be between 0 and 100.")
    try:
        result = scan(args.source.resolve(), args.output.resolve(),
                      args.ffmpeg, args.ffprobe, args.threshold)
    except (KeyError, OSError, RuntimeError, ValueError, ZeroDivisionError) as error:
        parser.exit(1, f"Scan failed: {error}\n")
    print(f"{result['decoded_frames']} frames, {result['candidate_count']} candidate cuts. "
          f"Results in {args.output.resolve()}")


if __name__ == "__main__":
    main()
