#!/usr/bin/env python3
"""Build the silent 1:50 screen cut from a real recorded take.

The pitch video's 2:00 demo = 0:10 founder face intro (human) + this 1:50
screen cut. Nothing here fakes the product: every frame comes from the real
Playwright take, and the only speed change is the plan segment, labelled on
screen and matched by the narration ("three times").

Usage:
    python web/scripts/edit-demo.py /tmp/opencode/demo-raw/take-1

Outputs in the take directory:
    cut/seg-XX.mp4          normalized segments
    alan-demo-screen-cut.mp4
    edit-timeline.md        source → output mapping for the human editor
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

WIDTH = 1920
HEIGHT = 1080
FPS = 30
BITRATE = "10M"
FONT = "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf"
FONT_REGULAR = "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Regular.ttf"

PLAN_SPEED = 3.0  # label and narration must both say "three times"

SYNTHETIC_LABEL = "SYNTHETIC DATA  ·  NO REAL STUDENT OR PARENT RECORDS"
SPEED_LABEL = f"{int(PLAN_SPEED)}× REAL TIME  ·  REAL FREE MODEL  ·  NO RESPONSES PRE-RECORDED"


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd))
    subprocess.run(cmd, check=True)


def load_marks(take: Path) -> dict:
    data = json.loads((take / "marks.json").read_text())
    marks = {}
    for mark in data["marks"]:
        marks[mark["name"]] = mark["offsetMs"] / 1000.0
    return marks


def segment(
    take: Path,
    out: Path,
    start: float,
    end: float,
    speed: float,
    label: str | None,
    source: Path | None = None,
) -> Path:
    """Cut [start, end] from the raw take, optionally speed it up, burn a label."""
    if end <= start:
        raise SystemExit(f"empty segment: {start}..{end}")
    source = source or (take / "alan-demo-screen-raw.webm")
    filters = [
        f"setpts=(PTS-STARTPTS)/{speed}",
        f"fps={FPS}",
        f"scale={WIDTH}:{HEIGHT}:flags=lanczos",
        "setsar=1",
    ]
    if label:
        escaped = label.replace(":", r"\:").replace("'", r"\'")
        filters.append(
            "drawtext="
            f"fontfile={FONT_REGULAR}:"
            f"text='{escaped}':"
            "x=w-tw-48:y=h-72:"
            "fontsize=26:fontcolor=white:"
            "box=1:boxcolor=black@0.62:boxborderw=14"
        )
    target = out / f"seg-{start:07.2f}-{end:07.2f}.mp4"
    run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-to",
            f"{end:.3f}",
            "-i",
            str(source),
            "-vf",
            ",".join(filters),
            "-an",
            "-c:v",
            "libopenh264",
            "-b:v",
            BITRATE,
            "-pix_fmt",
            "yuv420p",
            "-video_track_timescale",
            "90000",
            str(target),
        ]
    )
    return target


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=nw=1:nk=1", str(path),
        ],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return float(out)


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    take = Path(sys.argv[1]).resolve()
    if not (take / "alan-demo-screen-raw.webm").exists():
        raise SystemExit(f"missing raw take in {take}")
    m = load_marks(take)
    required = [
        "goal_sent", "plan_visible", "outcome_visible", "artifact_panel",
        "artifact_closed", "new_thread", "refusal_sent", "refusal_done",
        "direct_send_sent", "direct_send_done", "approvals", "approval_open", "end",
    ]
    missing = [name for name in required if name not in m]
    if missing:
        raise SystemExit(f"marks missing: {missing}")

    cut = take / "cut"
    if cut.exists():
        shutil.rmtree(cut)
    cut.mkdir()

    # Source ranges. The screen cut starts on the home screen (the 10-second
    # face intro is added by the founder before this clip). The plan segment
    # runs from Send to the outcome, so the labelled 3× covers the whole real
    # wait — including the model's first planning turn.
    plan_start = max(m["goal_sent"] + 0.6, 0)
    plan_end = m["outcome_visible"] + 0.6
    refused_answer = max(m["refusal_done"] - 2.0, m["refusal_sent"] + 1.0)
    direct_answer = max(m["direct_send_done"] - 1.0, m["direct_send_sent"] + 0.6)

    # The approval panel and the document panel were re-shot as clean inserts
    # (the live take closed them too early). Use the inserts when present; the
    # UI, the run and the artifact are the same.
    insert = take / "approvals-raw.webm"
    if insert.exists():
        approvals_seg = ("approvals", 0.0, probe_duration(insert), 1.0, None, insert)
    else:
        approvals_seg = (
            "approvals", m["approvals"],
            min(m["approval_open"] + 6.0, m["end"]), 1.0, None, None,
        )

    artifact_insert = take / "artifact-raw.webm"
    artifact_marks_path = take / "artifact-marks.json"
    if artifact_insert.exists() and artifact_marks_path.exists():
        artifact_marks = {
            row["name"]: row["offsetMs"] / 1000.0
            for row in json.loads(artifact_marks_path.read_text())["marks"]
        }
        artifact_seg = (
            "artifact",
            artifact_marks.get("panel", 0.0) + 0.8,
            artifact_marks.get("end", probe_duration(artifact_insert)),
            1.0,
            None,
            artifact_insert,
        )
    else:
        artifact_seg = (
            "artifact", m["artifact_panel"], m["artifact_closed"] - 0.1,
            1.0, None, None,
        )

    segments = [
        ("home and goal", 0.0, m["goal_sent"] + 0.6, 1.0, None, None),
        ("plan, three times", plan_start, plan_end, PLAN_SPEED, SPEED_LABEL, None),
        ("outcome", m["outcome_visible"], m["artifact_panel"] - 0.1, 1.0, None, None),
        artifact_seg,
        ("refusal question", m["new_thread"], m["refusal_sent"] + 3.0, 1.0, None, None),
        ("refusal answer", refused_answer, m["refusal_done"] + 2.5, 1.0, None, None),
        ("direct send", m["direct_send_sent"] - 0.8, direct_answer + 3.0, 1.0, None, None),
        approvals_seg,
    ]

    rendered: list[Path] = []
    rows = []
    for name, start, end, speed, label, source in segments:
        path = segment(take, cut, start, end, speed, label, source)
        rendered.append(path)
        rows.append((name, start, end, speed, probe_duration(path)))

    concat_list = cut / "concat.txt"
    concat_list.write_text("".join(f"file '{p}'\n" for p in rendered))
    joined = cut / "joined.mp4"
    run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-c", "copy", str(joined),
    ])

    synthetic = SYNTHETIC_LABEL.replace(":", r"\:").replace("'", r"\'")
    final = take / "alan-demo-screen-cut.mp4"
    run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(joined),
        "-vf",
        "drawtext="
        f"fontfile={FONT}:"
        f"text='{synthetic}':"
        "x=48:y=h-72:"
        "fontsize=26:fontcolor=white:"
        "box=1:boxcolor=black@0.62:boxborderw=14",
        "-an",
        "-c:v", "libopenh264",
        "-b:v", BITRATE,
        "-pix_fmt", "yuv420p",
        str(final),
    ])

    total = sum(r[4] for r in rows)
    lines = [
        "# Screen cut timeline",
        "",
        f"Raw take: `{take / 'alan-demo-screen-raw.webm'}`",
        f"Silent screen cut: `{final}`",
        f"Duration: **{total:.1f}s** (add the face intro and close to reach 2:00)",
        f"Plan segment speed: **{PLAN_SPEED:g}×** (label burned in)",
        "",
        "| Segment | Source in | Source out | Speed | Output |",
        "|---|---|---|---|---|",
    ]
    for name, start, end, speed, dur in rows:
        lines.append(
            f"| {name} | {start:.2f}s | {end:.2f}s | {speed:g}× | {dur:.1f}s |"
        )
    lines += [
        "",
        "The refusal wait is a hard cut from the question (with the working state) "
        "to the returned `NO_EVIDENCE`; no answer was pre-recorded.",
        "",
    ]
    (take / "edit-timeline.md").write_text("\n".join(lines))
    print(f"\nfinal: {final} ({total:.1f}s)")
    print(f"timeline: {take / 'edit-timeline.md'}")


if __name__ == "__main__":
    main()
