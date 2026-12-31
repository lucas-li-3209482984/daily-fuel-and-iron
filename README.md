# Daily Fuel & Iron

A foolproof, zero-dependency local web app combining **dinners & fridge matching**, **hands-free Cook Mode**, **auto-merged weekly grocery lists**, **desk posture & hydration resets**, and a **kg-based gym/workout logger with visual form posters, posture diagrams, muscle maps, and automatic progression targets**.

## Run It (1 Click)

- **Windows:** Double-click `start.bat`
- **Or via terminal:**
  ```powershell
  python download_assets.py   # optional, one-time: downloads 44 exercise Start/Peak photos locally
  python server.py
  ```
Then open `http://127.0.0.1:8761`.

No npm, pip installs, cloud logins, or API keys required. Everything is stored locally in `data/app.db` (SQLite).

## How to Use It in 3 Easy Steps

1. **Pick Dinners:** Open **Week Plan** and hit **Auto-Fill Week** (biases easier, high-protein dinners onto your gym days), or open **Dinners & Fridge** and type what you already have in the fridge. Click **Start Cook Mode** when cooking for step-by-step checkoffs + 1-tap kitchen timers.
2. **Shop Easily:** Open **Grocery List** — ingredients across the whole week are automatically combined (e.g. `400 g + 700 g -> 1.1 kg`), sorted by supermarket aisle, and stocked pantry staples are hidden automatically.
3. **Train Safely:** Open **Gym & Templates** (or hit **Start Workout** on Today). Every single exercise includes:
   - **Illustrated Form Posters** (`static/img/`) for foundational patterns (Bench, Squat, RDL, Pull/Row, Overhead Press, Desk Posture Reset)
   - **2-Phase Start → Finish Posture & Alignment SVG Diagrams**
   - **Front & Back Highlighted Muscle Map SVGs**
   - **Setup & Posture Checklist**, **Step-by-Step Execution & Breathing**, **Common Mistakes to Avoid**, and **Easy / Home Swaps**
   - Accessible mid-workout anytime via the **`? Form & Posture`** button without losing your logged sets!

## Desk Posture & Hydration Built-In

- Today view includes a simple **8-cup daily water counter** and a **3-Min Desk Posture Reset** walking through **Chin Tucks**, **Wall Angels**, **Thoracic Desk Opener**, and **Kneeling Hip Flexor Stretch** with diagrams and timers.
- Plus a full **10-Min Desk Posture & Spine Reset** routine inside **Gym & Templates**.

## Run Automated Tests

```powershell
python -m unittest discover -s tests -v
```

## Assets & Attribution

- **Anatomical Muscle SVGs (`static/img/wger/`):** Sourced from [wger Workout Manager](https://github.com/wger-project/wger) under CC-BY-SA (see `static/img/wger/ATTRIBUTION.txt`).
- **Exercise Demonstration Photos (`static/img/exercises/`):** Downloaded via `python download_assets.py` from [yuhonas/free-exercise-db](https://github.com/yuhonas/free-exercise-db). Note: upstream photo assets may carry separate copyright terms; review before commercial or public redistribution.

