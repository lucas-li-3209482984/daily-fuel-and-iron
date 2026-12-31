"""Download verified authentic exercise photos (free-exercise-db) and
medical-grade anatomical muscle SVGs (wger) locally for 100% offline use.
"""

from __future__ import annotations

import time
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).parent
IMG_DIR = BASE_DIR / "static" / "img"
EX_DIR = IMG_DIR / "exercises"
WGER_DIR = IMG_DIR / "wger"

FREE_EX_BASE = "https://raw.githubusercontent.com/yuhonas/free-exercise-db/main/exercises"
WGER_BASE = "https://raw.githubusercontent.com/wger-project/wger/master/wger/core/static/images/muscles"

EXERCISE_PHOTO_MAP: dict[str, str] = {
    "bench_press": "Barbell_Bench_Press_-_Medium_Grip",
    "incline_db_press": "Incline_Dumbbell_Press",
    "overhead_press": "Standing_Military_Press",
    "lateral_raise": "Side_Lateral_Raise",
    "tricep_pushdown": "Triceps_Pushdown_-_Rope_Attachment",
    "pull_up": "Pullups",
    "barbell_row": "Bent_Over_Barbell_Row",
    "lat_pulldown": "Wide-Grip_Lat_Pulldown",
    "face_pull": "Face_Pull",
    "hammer_curl": "Hammer_Curls",
    "back_squat": "Barbell_Squat",
    "rdl": "Romanian_Deadlift",
    "walking_lunge": "Dumbbell_Lunges",
    "leg_curl": "Lying_Leg_Curls",
    "calf_raise": "Standing_Calf_Raises",
    "plank": "Plank",
    "push_up": "Pushups",
    "goblet_squat": "Goblet_Squat",
    "chin_tuck": "Isometric_Neck_Exercise_-_Front_And_Back",
    "wall_angels": "Elbows_Back",
    "thoracic_opener": "Chair_Upper_Body_Stretch",
    "hip_flexor_stretch": "Kneeling_Hip_Flexor",
}

OLD_AI_POSTERS = [
    "bench_press.jpg",
    "squat.jpg",
    "rdl_hinge.jpg",
    "pull_row.jpg",
    "overhead_press.jpg",
    "posture_reset.jpg",
]


def _fetch(url: str, dest: Path, retries: int = 2) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size > 200:
        return dest.stat().st_size
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "DailyFuelAndIron/1.5"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read()
            if len(data) < 200:
                raise RuntimeError(f"Unexpected tiny response ({len(data)} bytes) for {url}")
            dest.write_bytes(data)
            return len(data)
        except Exception as err:
            last_err = err
            if attempt < retries:
                time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"Failed downloading {url}: {last_err}")


def main() -> None:
    print("Downloading 32 Wger anatomical muscle SVGs...")
    wger_count = 0
    for base_name in ("muscular_system_front.svg", "muscular_system_back.svg"):
        _fetch(f"{WGER_BASE}/{base_name}", WGER_DIR / base_name)
        wger_count += 1
    for layer in ("main", "secondary"):
        for mid in range(1, 16):
            _fetch(f"{WGER_BASE}/{layer}/muscle-{mid}.svg", WGER_DIR / layer / f"muscle-{mid}.svg")
            wger_count += 1

    (WGER_DIR / "ATTRIBUTION.txt").write_text(
        "Anatomical muscular system SVGs sourced from wger Workout Manager (https://github.com/wger-project/wger)\n"
        "Licensed under Creative Commons Attribution-ShareAlike (CC-BY-SA).\n",
        encoding="utf-8",
    )
    print(f"OK: {wger_count} Wger anatomical SVG files ready in {WGER_DIR}")

    print("Downloading 44 real human Start/Peak exercise demonstration photos...")
    ex_count = 0
    for slug, remote_id in EXERCISE_PHOTO_MAP.items():
        for frame in ("0.jpg", "1.jpg"):
            _fetch(f"{FREE_EX_BASE}/{remote_id}/{frame}", EX_DIR / slug / frame)
            ex_count += 1
    print(f"OK: {ex_count} real exercise photos ready in {EX_DIR}")

    # Remove old mismatched AI raster posters so they can never appear
    removed = 0
    for old_name in OLD_AI_POSTERS:
        p = IMG_DIR / old_name
        if p.is_file():
            p.unlink()
            removed += 1
    print(f"Removed {removed} old mismatched AI raster poster(s).")


if __name__ == "__main__":
    main()
