"""Unit and live HTTP integration tests for Daily Fuel & Iron."""

from __future__ import annotations

import base64
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app_db import get_conn, init_db, serialize_exercise, serialize_recipe
from logic import (
    auto_fill_week,
    build_grocery_list,
    calculate_barbell_plates,
    calculate_warmup_sets,
    estimate_e1rm,
    guess_aisle,
    match_recipes_to_pantry,
    normalize_name,
    suggest_progression,
)
from server import make_handler


def _http_json(url: str, method: str = "GET", payload: dict | str | None = None) -> tuple[int, dict]:
    data = None
    headers = {}
    if payload is not None:
        data = payload.encode("utf-8") if isinstance(payload, str) else json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.loads(err.read().decode("utf-8"))
        finally:
            err.close()


class TestLogicAndDB(unittest.TestCase):
    def test_normalize_aliases_and_plurals(self):
        self.assertEqual(normalize_name("Spring Onions"), "green onion")
        self.assertEqual(normalize_name("Fresh garlic cloves"), "garlic")
        self.assertEqual(normalize_name("Capsicum"), "bell pepper")
        self.assertEqual(normalize_name("Greek Yoghurt"), "greek yogurt")
        self.assertEqual(normalize_name("asparagus"), "asparagus")
        self.assertEqual(normalize_name("couscous"), "couscous")
        self.assertEqual(normalize_name("hummus"), "hummus")
        self.assertEqual(normalize_name("oats"), "oats")
        self.assertEqual(normalize_name("berries"), "berry")
        self.assertEqual(normalize_name("cherries"), "cherry")

    def test_guess_aisle(self):
        self.assertEqual(guess_aisle("Chicken thigh"), "Meat & Seafood")
        self.assertEqual(guess_aisle("Soy sauce"), "Spices & Sauces")
        self.assertEqual(guess_aisle("Garlic powder"), "Spices & Sauces")
        self.assertEqual(guess_aisle("Frozen peas"), "Frozen")
        self.assertEqual(guess_aisle("Canned tomatoes"), "Pantry & Dry Goods")
        self.assertEqual(guess_aisle("Broccoli"), "Produce")

    def test_fridge_matcher_ranking_and_broad_cut(self):
        recipes = [
            {
                "id": 1,
                "title": "Egg Fried Rice",
                "effort": "lazy",
                "prep_min": 5,
                "cook_min": 10,
                "ingredients": [
                    {"name": "Eggs"},
                    {"name": "Jasmine rice"},
                    {"name": "Soy sauce"},
                ],
            },
            {
                "id": 2,
                "title": "Chicken Bowl",
                "effort": "lazy",
                "prep_min": 5,
                "cook_min": 15,
                "ingredients": [
                    {"name": "Chicken thigh"},
                    {"name": "Garlic"},
                ],
            },
            {
                "id": 3,
                "title": "Steak Dinner",
                "effort": "weekend",
                "prep_min": 15,
                "cook_min": 25,
                "ingredients": [
                    {"name": "Steak"},
                    {"name": "Sweet potato"},
                    {"name": "Parsley"},
                ],
            },
        ]
        matched = match_recipes_to_pantry(recipes, ["eggs"], pantry_items=["jasmine rice", "soy sauce"])
        self.assertEqual(matched[0]["title"], "Egg Fried Rice")
        self.assertEqual(matched[0]["match"]["status"], "ready")
        self.assertEqual(matched[0]["match"]["missing_count"], 0)
        self.assertEqual(matched[-1]["match"]["status"], "need_shop")

        # Broad fridge token "chicken" matches "Chicken thigh", while pantry "Garlic powder" does NOT match "Garlic"
        broad_res = match_recipes_to_pantry([recipes[1]], ["chicken"], pantry_items=["garlic powder"])
        self.assertEqual(broad_res[0]["match"]["matched_user"], ["Chicken thigh"])
        self.assertEqual(broad_res[0]["match"]["missing"], ["Garlic"])

    def test_compound_pantry_never_hides_whole_ingredients_in_grocery(self):
        recipes_by_id = {
            1: {
                "id": 1,
                "title": "Fresh Dinner",
                "servings": 2,
                "ingredients": [
                    {"name": "Garlic", "qty": 3, "unit": "clove", "aisle": "Produce"},
                    {"name": "Onion", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                    {"name": "Potato", "qty": 400, "unit": "g", "aisle": "Produce"},
                    {"name": "Milk", "qty": 200, "unit": "ml", "aisle": "Dairy & Eggs"},
                    {"name": "Rice", "qty": 1, "unit": "cup", "aisle": "Pantry & Dry Goods"},
                    {"name": "Chicken", "qty": 400, "unit": "g", "aisle": "Meat & Seafood"},
                ],
            }
        }
        pantry = [
            {"name": "Garlic powder", "in_stock": 1},
            {"name": "Green onion", "in_stock": 1},
            {"name": "Sweet potato", "in_stock": 1},
            {"name": "Coconut milk", "in_stock": 1},
            {"name": "Rice vinegar", "in_stock": 1},
            {"name": "Chicken stock", "in_stock": 1},
        ]
        res = build_grocery_list([{"recipe_id": 1, "servings": 2}], recipes_by_id, pantry, [], set(), hide_pantry=True)
        names = {item["name"] for bucket in res["aisles"] for item in bucket["items"]}
        self.assertEqual(names, {"Garlic", "Onion", "Potato", "Milk", "Rice", "Chicken"})
        self.assertEqual(res["skipped_pantry"], [])

    def test_grocery_merge_pantry_deduction_and_leftovers_skip(self):
        recipes_by_id = {
            1: {
                "id": 1,
                "title": "Bowl A",
                "servings": 2,
                "ingredients": [
                    {"name": "Chicken thigh", "qty": 400, "unit": "g", "aisle": "Meat & Seafood"},
                    {"name": "Soy sauce", "qty": 2, "unit": "tbsp", "aisle": "Spices & Sauces"},
                ],
            },
            2: {
                "id": 2,
                "title": "Bowl B",
                "servings": 2,
                "ingredients": [
                    {"name": "Chicken thigh", "qty": 700, "unit": "g", "aisle": "Meat & Seafood"},
                    {"name": "Broccoli", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                ],
            },
        }
        plan = [
            {"recipe_id": 1, "servings": 2, "is_leftover": 0},
            {"recipe_id": 2, "servings": 2, "is_leftover": 0},
            {"recipe_id": 2, "servings": 2, "is_leftover": 1},  # Leftover night must NOT double shopping!
        ]
        pantry = [{"name": "Soy sauce", "in_stock": 1}]
        manual = [{"id": 9, "name": "Bananas", "qty": 1, "unit": "bunch", "aisle": "Produce", "checked": 0}]
        res = build_grocery_list(plan, recipes_by_id, pantry, manual, set(), hide_pantry=True)

        self.assertEqual(res["total_items"], 3)
        self.assertEqual(len(res["skipped_pantry"]), 1)
        meat = next(a for a in res["aisles"] if a["aisle"] == "Meat & Seafood")
        self.assertEqual(meat["items"][0]["amount"], "1.1 kg")
        prod = next(a for a in res["aisles"] if a["aisle"] == "Produce")
        broc = next(i for i in prod["items"] if i["name"] == "Broccoli")
        self.assertEqual(broc["amount"], "1 pcs")

    def test_auto_fill_week_covers_seven_days(self):
        recipes = [
            {
                "id": i,
                "title": f"Meal {i}",
                "effort": "lazy" if i % 2 == 0 else "weekend",
                "prep_min": 5,
                "cook_min": 15,
                "protein_g": 40 if i % 2 == 0 else 20,
                "tags": [],
            }
            for i in range(1, 10)
        ]
        plan = auto_fill_week(recipes, "2026-12-28", training_days={0, 2, 4})
        self.assertEqual(len(plan), 7)
        self.assertEqual(len({p["recipe_id"] for p in plan}), 7)

    def test_progression_rpe_aware_and_timed(self):
        # Clean progression at RPE <= 8.5 -> bump weight
        up = suggest_progression(
            target_sets=3,
            rep_min=6,
            rep_max=8,
            last_working_sets=[
                {"weight_kg": 60, "reps": 8, "rpe": 8.0},
                {"weight_kg": 60, "reps": 8, "rpe": 8.5},
                {"weight_kg": 60, "reps": 8, "rpe": 8.5},
            ],
            increment_kg=2.5,
        )
        self.assertEqual(up["action"], "increase_weight")
        self.assertEqual(up["suggested_weight"], 62.5)

        # Grind at RPE >= 9.5 -> consolidate load instead of auto-bumping!
        grind = suggest_progression(
            target_sets=3,
            rep_min=6,
            rep_max=8,
            last_working_sets=[
                {"weight_kg": 60, "reps": 8, "rpe": 8.5},
                {"weight_kg": 60, "reps": 8, "rpe": 9.0},
                {"weight_kg": 60, "reps": 8, "rpe": 9.5},
            ],
            increment_kg=2.5,
        )
        self.assertEqual(grind["action"], "consolidate")
        self.assertEqual(grind["suggested_weight"], 60.0)

        # Timed hold hit rep_max -> +5s
        timed_up = suggest_progression(
            target_sets=2,
            rep_min=30,
            rep_max=45,
            last_working_sets=[{"weight_kg": 0, "reps": 45}, {"weight_kg": 0, "reps": 45}],
            is_bodyweight=True,
            metric_type="timed_sec",
        )
        self.assertEqual(timed_up["action"], "add_seconds")
        self.assertEqual(timed_up["suggested_reps"], 50)

        # Timed hold building seconds
        timed_build = suggest_progression(
            target_sets=2,
            rep_min=30,
            rep_max=45,
            last_working_sets=[{"weight_kg": 0, "reps": 35}, {"weight_kg": 0, "reps": 30}],
            is_bodyweight=True,
            metric_type="timed_sec",
        )
        self.assertEqual(timed_build["action"], "build_seconds")
        self.assertEqual(timed_build["suggested_reps"], 35)

        # Standard build reps & bodyweight add reps
        hold = suggest_progression(
            target_sets=3,
            rep_min=6,
            rep_max=8,
            last_working_sets=[{"weight_kg": 60, "reps": 8}, {"weight_kg": 60, "reps": 7}, {"weight_kg": 60, "reps": 6}],
            increment_kg=2.5,
        )
        self.assertEqual(hold["action"], "build_reps")
        self.assertEqual(hold["suggested_weight"], 60)

        bw = suggest_progression(
            target_sets=3,
            rep_min=6,
            rep_max=10,
            last_working_sets=[{"weight_kg": 0, "reps": 10}, {"weight_kg": 0, "reps": 10}, {"weight_kg": 0, "reps": 10}],
            is_bodyweight=True,
        )
        self.assertEqual(bw["action"], "add_reps")
        self.assertEqual(bw["suggested_reps"], 11)

    def test_warmup_sets_and_barbell_plates(self):
        ramp = calculate_warmup_sets(80)
        self.assertEqual(len(ramp), 4)
        self.assertEqual([(s["weight_kg"], s["reps"]) for s in ramp], [(20.0, 10), (40.0, 5), (57.5, 3), (70.0, 1)])

        plates = calculate_barbell_plates(72.5)
        self.assertEqual(plates["bar_weight_kg"], 20.0)
        self.assertEqual(plates["per_side_kg"], 26.25)
        self.assertEqual(plates["plates_per_side"], [25, 1.25])
        self.assertEqual(plates["achieved_weight_kg"], 72.5)
        self.assertEqual(plates["remainder_kg"], 0.0)

    def test_e1rm(self):
        self.assertEqual(estimate_e1rm(100, 1), 100.0)
        self.assertEqual(estimate_e1rm(100, 6), 120.0)
        self.assertEqual(estimate_e1rm(0, 10), 0.0)

    def test_deload_detector_flags_stalled_high_rpe(self):
        from logic import detect_deload_signals
        signals = detect_deload_signals([
            {
                "exercise_id": 1,
                "exercise_name": "Barbell Bench Press",
                "sessions": [
                    {"date": "2026-12-01", "best_e1rm": 80.0, "top_weight": 65.0, "max_rpe": 8.5},
                    {"date": "2026-12-08", "best_e1rm": 79.0, "top_weight": 65.0, "max_rpe": 9.5},
                    {"date": "2026-12-15", "best_e1rm": 79.0, "top_weight": 65.0, "max_rpe": 9.5},
                ],
            },
            {
                "exercise_id": 2,
                "exercise_name": "Barbell Back Squat",
                "sessions": [
                    {"date": "2026-12-01", "best_e1rm": 100.0, "top_weight": 80.0, "max_rpe": 8.0},
                    {"date": "2026-12-08", "best_e1rm": 105.0, "top_weight": 82.5, "max_rpe": 8.0},
                    {"date": "2026-12-15", "best_e1rm": 107.5, "top_weight": 85.0, "max_rpe": 8.0},
                ],
            },
        ])
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0]["exercise_name"], "Barbell Bench Press")
        self.assertTrue(signals[0]["high_rpe"])

    def test_authentic_assets_and_22_exercise_coaching_metadata(self):
        # Verify all 32 Wger SVGs exist on disk
        wger_dir = ROOT / "static" / "img" / "wger"
        self.assertTrue((wger_dir / "muscular_system_front.svg").is_file())
        self.assertTrue((wger_dir / "muscular_system_back.svg").is_file())
        for mid in range(1, 16):
            self.assertTrue((wger_dir / "main" / f"muscle-{mid}.svg").is_file(), f"Missing main/muscle-{mid}.svg")
            self.assertTrue((wger_dir / "secondary" / f"muscle-{mid}.svg").is_file(), f"Missing secondary/muscle-{mid}.svg")

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.db"
            init_db(db, seed_demo=True)
            with get_conn(db) as conn:
                recipes = [serialize_recipe(r) for r in conn.execute("SELECT * FROM recipes").fetchall()]
                self.assertGreaterEqual(len(recipes), 14)

                exercises = [serialize_exercise(r) for r in conn.execute("SELECT * FROM exercises").fetchall()]
                self.assertEqual(len(exercises), 22)

                patterns = set()
                by_name = {}
                for ex in exercises:
                    by_name[ex["name"]] = ex
                    self.assertTrue(ex["posture_cues"], f"Missing posture_cues on {ex['name']}")
                    self.assertTrue(ex["execution_steps"], f"Missing execution_steps on {ex['name']}")
                    self.assertTrue(ex["common_mistakes"], f"Missing common_mistakes on {ex['name']}")
                    self.assertTrue(ex["tempo"], f"Missing tempo on {ex['name']}")
                    self.assertTrue(ex["target_rir"], f"Missing target_rir on {ex['name']}")
                    self.assertTrue(ex["rom_landmarks"].get("stretch"), f"Missing rom stretch on {ex['name']}")
                    self.assertTrue(ex["rom_landmarks"].get("lockout"), f"Missing rom lockout on {ex['name']}")
                    self.assertTrue(ex["wger_primary"], f"Missing wger_primary on {ex['name']}")
                    self.assertEqual(ex["image_slug"], "", f"Stale image_slug on {ex['name']}")
                    self.assertNotEqual(ex["movement_pattern"], "general", f"Generic pattern on {ex['name']}")
                    patterns.add(ex["movement_pattern"])

                    slug = ex["demo_slug"]
                    self.assertTrue(slug, f"Missing demo_slug on {ex['name']}")
                    self.assertTrue((ROOT / "static" / "img" / "exercises" / slug / "0.jpg").is_file(), f"Missing {slug}/0.jpg")
                    self.assertTrue((ROOT / "static" / "img" / "exercises" / slug / "1.jpg").is_file(), f"Missing {slug}/1.jpg")

                # All 22 seeded exercises have distinct biomechanical patterns
                self.assertEqual(len(patterns), 22)

                # Enforce anatomical accuracy spot checks
                self.assertNotIn(9, by_name["Lateral Raise"]["wger_primary"])
                self.assertNotIn(9, by_name["Lateral Raise"]["wger_secondary"])
                self.assertNotIn(4, by_name["Wall Angels"]["wger_primary"])
                self.assertNotIn(4, by_name["Wall Angels"]["wger_secondary"])
                self.assertEqual(by_name["Standing Calf Raise"]["tempo"], "2-2-1-1")
                self.assertEqual(by_name["Plank"]["metric_type"], "timed_sec")
                self.assertEqual(by_name["Kneeling Hip Flexor Stretch"]["metric_type"], "per_side_sec")
                self.assertTrue(by_name["Kneeling Hip Flexor Stretch"]["is_unilateral"])
                self.assertTrue(by_name["Walking Lunge"]["is_unilateral"])
                self.assertEqual(by_name["Walking Lunge"]["load_mode"], "per_dumbbell")

                tpl_names = [r["name"] for r in conn.execute("SELECT name FROM workout_templates").fetchall()]
                self.assertEqual(len(tpl_names), 5)
                self.assertIn("10-Min Desk Posture & Spine Reset", tpl_names)

    def test_legacy_db_migration_upgrades_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "legacy.db"
            # Simulate an old pre-upgrade schema lacking new columns
            with get_conn(db) as conn:
                conn.executescript(
                    """
                    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE recipes (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, description TEXT DEFAULT '', effort TEXT NOT NULL DEFAULT 'normal', prep_min INTEGER NOT NULL DEFAULT 10, cook_min INTEGER NOT NULL DEFAULT 20, servings INTEGER NOT NULL DEFAULT 2, protein_g INTEGER, tags_json TEXT NOT NULL DEFAULT '[]', ingredients_json TEXT NOT NULL DEFAULT '[]', steps_json TEXT NOT NULL DEFAULT '[]', notes TEXT DEFAULT '', is_demo INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT (datetime('now')));
                    CREATE TABLE pantry_items (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, norm_name TEXT NOT NULL UNIQUE, aisle TEXT NOT NULL DEFAULT 'Pantry & Dry Goods', in_stock INTEGER NOT NULL DEFAULT 1, is_staple INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL DEFAULT (datetime('now')));
                    CREATE TABLE meal_plan (id INTEGER PRIMARY KEY AUTOINCREMENT, plan_date TEXT NOT NULL, slot TEXT NOT NULL DEFAULT 'dinner', recipe_id INTEGER, servings INTEGER NOT NULL DEFAULT 2, note TEXT DEFAULT '', cooked INTEGER NOT NULL DEFAULT 0, UNIQUE(plan_date, slot));
                    CREATE TABLE grocery_manual (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, qty REAL DEFAULT 0, unit TEXT DEFAULT '', aisle TEXT NOT NULL DEFAULT 'Other', checked INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT (datetime('now')));
                    CREATE TABLE grocery_checks (item_key TEXT PRIMARY KEY, checked_at TEXT NOT NULL DEFAULT (datetime('now')));
                    CREATE TABLE exercises (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, muscle_group TEXT NOT NULL, equipment TEXT DEFAULT 'Barbell', is_bodyweight INTEGER NOT NULL DEFAULT 0, increment_kg REAL NOT NULL DEFAULT 2.5, notes TEXT DEFAULT '', movement_pattern TEXT NOT NULL DEFAULT 'general', primary_muscles_json TEXT NOT NULL DEFAULT '[]', secondary_muscles_json TEXT NOT NULL DEFAULT '[]', posture_cues_json TEXT NOT NULL DEFAULT '[]', execution_steps_json TEXT NOT NULL DEFAULT '[]', common_mistakes_json TEXT NOT NULL DEFAULT '[]', easy_swap TEXT DEFAULT '', image_slug TEXT DEFAULT 'bench_press');
                    CREATE TABLE workout_templates (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, day_hint TEXT DEFAULT '', focus TEXT DEFAULT '', est_minutes INTEGER NOT NULL DEFAULT 45, exercises_json TEXT NOT NULL DEFAULT '[]', is_demo INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT (datetime('now')));
                    CREATE TABLE workout_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, template_id INTEGER, name TEXT NOT NULL, session_date TEXT NOT NULL, duration_min INTEGER DEFAULT 0, notes TEXT DEFAULT '', is_demo INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT (datetime('now')));
                    CREATE TABLE workout_sets (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, exercise_id INTEGER NOT NULL, set_order INTEGER NOT NULL DEFAULT 1, set_type TEXT NOT NULL DEFAULT 'working', weight_kg REAL NOT NULL DEFAULT 0, reps INTEGER NOT NULL DEFAULT 0, rpe REAL, done INTEGER NOT NULL DEFAULT 1);
                    INSERT INTO exercises (name, muscle_group, image_slug, posture_cues_json) VALUES ('Barbell Bench Press', 'Chest', 'bench_press', '["Old cue"]');
                    """
                )
            init_db(db, seed_demo=True)
            with get_conn(db) as conn:
                bench = serialize_exercise(
                    conn.execute("SELECT * FROM exercises WHERE name = 'Barbell Bench Press'").fetchone()
                )
                self.assertEqual(bench["demo_slug"], "bench_press")
                self.assertEqual(bench["image_slug"], "")
                self.assertEqual(bench["wger_primary"], [4])
                self.assertEqual(bench["movement_pattern"], "barbell_bench")

    def test_live_http_endpoints_crud_and_edge_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "http_test.db"
            init_db(db, seed_demo=True)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(db))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"

                # Dashboard & templates
                code, dash = _http_json(f"{base}/api/dashboard")
                self.assertEqual(code, 200)
                self.assertEqual(len(dash["days"]), 7)
                self.assertEqual(dash["settings"]["unit"], "kg")

                code, tpls = _http_json(f"{base}/api/workouts/templates")
                self.assertEqual(code, 200)
                self.assertEqual(len(tpls["templates"]), 5)
                first_ex = tpls["templates"][0]["exercises"][0]
                self.assertIn("tempo", first_ex)
                self.assertIn("wger_primary", first_ex)
                self.assertIn("demo_slug", first_ex)
                self.assertIn("suggestion", first_ex)

                # Create, Edit, Duplicate 409, and Delete Exercise
                code, created = _http_json(
                    f"{base}/api/exercises",
                    method="POST",
                    payload={
                        "name": "Bulgarian Split Squat",
                        "muscle_group": "Legs",
                        "equipment": "Dumbbell",
                        "load_mode": "per_dumbbell",
                        "is_unilateral": True,
                        "wger_primary": [10, 8],
                        "tempo": "3-1-1-0",
                    },
                )
                self.assertEqual(code, 201)
                ex_id = created["exercise"]["id"]
                self.assertTrue(created["exercise"]["is_unilateral"])

                # Duplicate exercise name -> HTTP 409 (NOT 500)
                dup_code, _ = _http_json(
                    f"{base}/api/exercises",
                    method="POST",
                    payload={"name": "Bulgarian Split Squat", "muscle_group": "Legs"},
                )
                self.assertEqual(dup_code, 409)

                # Invalid JSON -> HTTP 400 (NOT 500)
                bad_code, _ = _http_json(f"{base}/api/exercises", method="POST", payload="{bad json")
                self.assertEqual(bad_code, 400)

                # PUT /api/exercises/<id>
                code, edited = _http_json(
                    f"{base}/api/exercises/{ex_id}",
                    method="PUT",
                    payload={"tempo": "3-2-1-0", "target_rir": "0–1 RIR"},
                )
                self.assertEqual(code, 200)
                self.assertEqual(edited["exercise"]["tempo"], "3-2-1-0")
                self.assertEqual(edited["exercise"]["target_rir"], "0–1 RIR")

                # PUT /api/workouts/templates/<id>
                tpl_id = tpls["templates"][0]["id"]
                code, updated_tpl = _http_json(
                    f"{base}/api/workouts/templates/{tpl_id}",
                    method="PUT",
                    payload={
                        "name": "Push Day Updated",
                        "day_hint": "Mon",
                        "focus": "Pressing",
                        "est_minutes": 48,
                        "exercises": [
                            {"exercise_id": first_ex["exercise_id"], "target_sets": 4, "rep_min": 6, "rep_max": 8, "rest_sec": 150}
                        ],
                    },
                )
                self.assertEqual(code, 200)
                self.assertEqual(updated_tpl["template"]["name"], "Push Day Updated")
                self.assertEqual(updated_tpl["template"]["exercises"][0]["target_sets"], 4)

                # POST + PUT /api/workouts/sessions/<id> & volume calculation
                code, sess_create = _http_json(
                    f"{base}/api/workouts/sessions",
                    method="POST",
                    payload={
                        "name": "Leg Session Test",
                        "duration_min": 40,
                        "notes": "Initial note",
                        "exercises": [
                            {
                                "exercise_id": ex_id,
                                "sets": [{"set_type": "working", "weight_kg": 10, "reps": 10, "rpe": 8.0, "done": True}],
                            }
                        ],
                    },
                )
                self.assertEqual(code, 201)
                sid = sess_create["id"]

                code, sess_upd = _http_json(
                    f"{base}/api/workouts/sessions/{sid}",
                    method="PUT",
                    payload={
                        "notes": "Edited note",
                        "exercises": [
                            {
                                "exercise_id": ex_id,
                                "sets": [{"set_type": "working", "weight_kg": 12.5, "reps": 10, "rpe": 8.5, "done": True}],
                            }
                        ],
                    },
                )
                self.assertEqual(code, 200)
                self.assertEqual(sess_upd["session"]["notes"], "Edited note")
                # per_dumbbell (x2) * is_unilateral (x2) = x4 -> 12.5 * 10 * 4 = 500.0 kg
                self.assertEqual(sess_upd["session"]["total_volume_kg"], 500.0)

                # Verify session exercise order preserves logged order (not sorted by exercise_id)
                ex_all = _http_json(f"{base}/api/exercises")[1]["exercises"]
                ex_high = max(e["id"] for e in ex_all)
                ex_low = min(e["id"] for e in ex_all)
                self.assertGreater(ex_high, ex_low)
                code, ord_sess = _http_json(
                    f"{base}/api/workouts/sessions",
                    method="POST",
                    payload={
                        "name": "Order Preservation Test",
                        "duration_min": 25,
                        "exercises": [
                            {"exercise_id": ex_high, "sets": [{"set_type": "working", "weight_kg": 20, "reps": 10, "done": True}]},
                            {"exercise_id": ex_low, "sets": [{"set_type": "working", "weight_kg": 30, "reps": 10, "done": True}]},
                        ],
                    },
                )
                self.assertEqual(code, 201)
                _, all_sess = _http_json(f"{base}/api/workouts/sessions")
                logged = next(s for s in all_sess["sessions"] if s["id"] == ord_sess["id"])
                self.assertEqual([e["exercise_id"] for e in logged["exercises"]], [ex_high, ex_low])

                # Verify user-created custom template rotates into next_template (not skipped by templates[:3])
                code, custom_tpl = _http_json(
                    f"{base}/api/workouts/templates",
                    method="POST",
                    payload={
                        "name": "Custom Upper Power",
                        "day_hint": "Wed",
                        "focus": "Strength",
                        "est_minutes": 40,
                        "exercises": [{"exercise_id": ex_low, "target_sets": 3, "rep_min": 6, "rep_max": 8, "rest_sec": 120}],
                    },
                )
                self.assertEqual(code, 201)
                # Ensure all earlier non-posture demo templates have recent session dates so custom_tpl is least-recently-used
                for tpl in tpls["templates"]:
                    if "posture" not in tpl["name"].lower():
                        _http_json(
                            f"{base}/api/workouts/sessions",
                            method="POST",
                            payload={
                                "template_id": tpl["id"],
                                "name": tpl["name"],
                                "session_date": "2026-12-30",
                                "exercises": [{"exercise_id": ex_low, "sets": [{"weight_kg": 40, "reps": 8, "done": True}]}],
                            },
                        )
                _, dash_rot = _http_json(f"{base}/api/dashboard")
                self.assertEqual(dash_rot["next_template"]["id"], custom_tpl["template"]["id"])

                # DELETE /api/exercises/<id>
                code, del_res = _http_json(f"{base}/api/exercises/{ex_id}", method="DELETE")
                self.assertEqual(code, 200)
                self.assertTrue(del_res["deleted"])

                # Clearing protein_g to null via PUT /api/recipes/<id>
                code, recs = _http_json(f"{base}/api/recipes")
                rid = recs["recipes"][0]["id"]
                code, rec_upd = _http_json(
                    f"{base}/api/recipes/{rid}",
                    method="PUT",
                    payload={"protein_g": None},
                )
                self.assertEqual(code, 200)
                self.assertIsNone(rec_upd["recipe"]["protein_g"])

                # Week-scoped grocery checks: checking item in week A does NOT check it in week B
                wk_a = "2027-02-01"
                wk_b = "2027-02-08"
                _http_json(f"{base}/api/plan", method="POST", payload={"plan_date": wk_a, "recipe_id": rid, "servings": 2})
                _http_json(f"{base}/api/plan", method="POST", payload={"plan_date": wk_b, "recipe_id": rid, "servings": 2})
                code, g_a = _http_json(f"{base}/api/grocery?week_start={wk_a}")
                first_auto = next(i for b in g_a["aisles"] for i in b["items"] if i["key"].startswith("auto:"))
                _http_json(
                    f"{base}/api/grocery/check",
                    method="POST",
                    payload={"key": first_auto["key"], "checked": True, "week_start": wk_a},
                )
                _, g_a2 = _http_json(f"{base}/api/grocery?week_start={wk_a}")
                _, g_b2 = _http_json(f"{base}/api/grocery?week_start={wk_b}")
                item_a = next(i for b in g_a2["aisles"] for i in b["items"] if i["key"] == first_auto["key"])
                item_b = next(i for b in g_b2["aisles"] for i in b["items"] if i["key"] == first_auto["key"])
                self.assertTrue(item_a["checked"])
                self.assertFalse(item_b["checked"])

                # Leftovers toggle via PUT /api/plan/<id> removes recipe ingredients from grocery list
                _, plan_a = _http_json(f"{base}/api/plan?week_start={wk_a}")
                plan_id = plan_a["entries"][0]["id"]
                code, lo_res = _http_json(f"{base}/api/plan/{plan_id}", method="PUT", payload={"is_leftover": True})
                self.assertEqual(code, 200)
                self.assertTrue(lo_res["is_leftover"])
                _, g_a_lo = _http_json(f"{base}/api/grocery?week_start={wk_a}")
                auto_after_lo = [i for b in g_a_lo["aisles"] for i in b["items"] if i["key"].startswith("auto:")]
                self.assertEqual(auto_after_lo, [])

                # Static assets & JS served
                html = urllib.request.urlopen(f"{base}/").read().decode()
                self.assertIn("diagrams.js", html)
                js_diag = urllib.request.urlopen(f"{base}/diagrams.js").read().decode()
                self.assertIn("renderMuscleMapSVG", js_diag)
                self.assertIn("renderRealDemoHTML", js_diag)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

    def test_v2_macros_migration_and_day_macros(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "v2_macros.db"
            # Legacy schema without kcal/carbs_g/fat_g or custom_media
            with get_conn(db) as conn:
                conn.executescript(
                    """
                    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE recipes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL,
                        description TEXT DEFAULT '',
                        effort TEXT NOT NULL DEFAULT 'normal',
                        prep_min INTEGER NOT NULL DEFAULT 10,
                        cook_min INTEGER NOT NULL DEFAULT 20,
                        servings INTEGER NOT NULL DEFAULT 2,
                        protein_g INTEGER,
                        tags_json TEXT NOT NULL DEFAULT '[]',
                        ingredients_json TEXT NOT NULL DEFAULT '[]',
                        steps_json TEXT NOT NULL DEFAULT '[]',
                        notes TEXT DEFAULT '',
                        is_demo INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL DEFAULT (datetime('now'))
                    );
                    CREATE TABLE exercises (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL UNIQUE,
                        muscle_group TEXT NOT NULL,
                        equipment TEXT DEFAULT 'Barbell',
                        is_bodyweight INTEGER NOT NULL DEFAULT 0,
                        increment_kg REAL NOT NULL DEFAULT 2.5,
                        notes TEXT DEFAULT ''
                    );
                    CREATE TABLE meal_plan (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        plan_date TEXT NOT NULL,
                        slot TEXT NOT NULL DEFAULT 'dinner',
                        recipe_id INTEGER,
                        servings INTEGER NOT NULL DEFAULT 2,
                        note TEXT DEFAULT '',
                        cooked INTEGER NOT NULL DEFAULT 0,
                        UNIQUE(plan_date, slot)
                    );
                    CREATE TABLE grocery_checks (item_key TEXT PRIMARY KEY, checked_at TEXT NOT NULL DEFAULT (datetime('now')));
                    INSERT INTO recipes (title, protein_g, is_demo) VALUES ('Honey Garlic Chicken Rice Bowl', 46, 1);
                    INSERT INTO exercises (name, muscle_group) VALUES ('User Custom Lift', 'Legs');
                    """
                )
            init_db(db, seed_demo=True)

            # Verify migrated columns and backfill
            with get_conn(db) as conn:
                rec = serialize_recipe(conn.execute("SELECT * FROM recipes WHERE title = 'Honey Garlic Chicken Rice Bowl'").fetchone())
                self.assertEqual(rec["kcal"], 560)
                self.assertEqual(rec["carbs_g"], 56)
                self.assertEqual(rec["fat_g"], 15)
                ex = serialize_exercise(conn.execute("SELECT * FROM exercises WHERE name = 'User Custom Lift'").fetchone())
                self.assertEqual(ex["custom_media"], "")

            # Fresh seeded DB: all 14 seeded recipes have sensible macros & show_macros defaults false
            db2 = Path(tmp) / "v2_fresh.db"
            init_db(db2, seed_demo=True)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(db2))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                code, settings = _http_json(f"{base}/api/settings")
                self.assertEqual(code, 200)
                self.assertFalse(settings["show_macros"])

                code, recs = _http_json(f"{base}/api/recipes")
                self.assertEqual(code, 200)
                self.assertEqual(len(recs["recipes"]), 14)
                for r in recs["recipes"]:
                    self.assertIsNotNone(r["kcal"], f"Missing kcal on {r['title']}")
                    self.assertIsNotNone(r["carbs_g"], f"Missing carbs_g on {r['title']}")
                    self.assertIsNotNone(r["fat_g"], f"Missing fat_g on {r['title']}")

                # Toggle show_macros on
                code, s_upd = _http_json(f"{base}/api/settings", method="PUT", payload={"show_macros": True})
                self.assertEqual(code, 200)
                self.assertTrue(s_upd["show_macros"])

                # Create & edit recipe macros, including clearing to null
                code, created = _http_json(
                    f"{base}/api/recipes",
                    method="POST",
                    payload={"title": "Macro Test Bowl", "kcal": 610, "protein_g": 45, "carbs_g": 55, "fat_g": 20},
                )
                self.assertEqual(code, 201)
                rid = created["recipe"]["id"]
                self.assertEqual(created["recipe"]["kcal"], 610)
                self.assertEqual(created["recipe"]["carbs_g"], 55)
                self.assertEqual(created["recipe"]["fat_g"], 20)

                code, cleared = _http_json(
                    f"{base}/api/recipes/{rid}",
                    method="PUT",
                    payload={"kcal": None, "carbs_g": None, "fat_g": None},
                )
                self.assertEqual(code, 200)
                self.assertIsNone(cleared["recipe"]["kcal"])
                self.assertIsNone(cleared["recipe"]["carbs_g"])
                self.assertIsNone(cleared["recipe"]["fat_g"])

                # Plan and check day_macros on /api/dashboard and /api/plan
                code, dash = _http_json(f"{base}/api/dashboard")
                self.assertEqual(code, 200)
                self.assertIn("day_macros", dash)
                self.assertIn("kcal", dash["day_macros"])
                ws = dash["week_start"]
                code, plan = _http_json(f"{base}/api/plan?week_start={ws}")
                self.assertEqual(code, 200)
                self.assertIn("day_macros", plan)
                self.assertTrue(plan["day_macros"])
                first_day_m = next(iter(plan["day_macros"].values()))
                self.assertGreater(first_day_m["kcal"], 0)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

    def test_v2_mark_cooked_pantry_decay(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "v2_cooked.db"
            init_db(db, seed_demo=True)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(db))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                # Ensure "Garlic" starts in_stock = 1 and "Chicken thigh" is not yet in pantry
                _, pantry_before = _http_json(f"{base}/api/pantry")
                garlic = next(p for p in pantry_before["items"] if p["norm_name"] == "garlic")
                self.assertEqual(garlic["in_stock"], 1)

                _, dash = _http_json(f"{base}/api/dashboard")
                ws = dash["week_start"]
                _, plan = _http_json(f"{base}/api/plan?week_start={ws}")
                pid = plan["entries"][0]["id"]

                code, res = _http_json(
                    f"{base}/api/plan/{pid}/mark-cooked",
                    method="POST",
                    payload={"cooked": True, "used_out_of_stock": ["Garlic", "Chicken thigh"]},
                )
                self.assertEqual(code, 200)
                self.assertTrue(res["ok"])
                self.assertTrue(res["cooked"])
                self.assertEqual(res["marked_out_of_stock"], ["Garlic", "Chicken thigh"])

                # Verify meal_plan.cooked = 1
                _, plan_after = _http_json(f"{base}/api/plan?week_start={ws}")
                entry = next(e for e in plan_after["entries"] if e["id"] == pid)
                self.assertTrue(entry["cooked"])

                # Verify Garlic updated to in_stock = 0 and Chicken thigh inserted with is_staple = 0, in_stock = 0
                _, pantry_after = _http_json(f"{base}/api/pantry")
                by_norm = {p["norm_name"]: p for p in pantry_after["items"]}
                self.assertEqual(by_norm["garlic"]["in_stock"], 0)
                self.assertIn("chicken thigh", by_norm)
                self.assertEqual(by_norm["chicken thigh"]["in_stock"], 0)
                self.assertEqual(by_norm["chicken thigh"]["is_staple"], 0)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

    def test_v2_custom_exercise_media_upload_and_delete(self):
        # Minimal valid 1x1 PNG and 1x1 GIF bytes
        png_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
        )
        gif_bytes = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
        custom_dir = ROOT / "static" / "img" / "custom"
        created_files: list[Path] = []

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "v2_media.db"
            init_db(db, seed_demo=True)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(db))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                _, ex_list = _http_json(f"{base}/api/exercises")
                ex_id = ex_list["exercises"][0]["id"]

                # Reject invalid extension
                code, _ = _http_json(
                    f"{base}/api/exercises/{ex_id}/media",
                    method="POST",
                    payload={
                        "filename": "notes.txt",
                        "data_url": "data:text/plain;base64," + base64.b64encode(b"hello").decode(),
                    },
                )
                self.assertEqual(code, 400)

                # Reject fake magic bytes (.png extension with text payload)
                code, _ = _http_json(
                    f"{base}/api/exercises/{ex_id}/media",
                    method="POST",
                    payload={
                        "filename": "fake.png",
                        "data_url": "data:image/png;base64," + base64.b64encode(b"NOT_A_REAL_PNG").decode(),
                    },
                )
                self.assertEqual(code, 400)

                # Reject oversized payload (> 5 MB decoded)
                oversized = b"\x89PNG\r\n\x1a\n" + (b"\x00" * (5 * 1024 * 1024 + 64))
                code, _ = _http_json(
                    f"{base}/api/exercises/{ex_id}/media",
                    method="POST",
                    payload={
                        "filename": "huge.png",
                        "data_url": "data:image/png;base64," + base64.b64encode(oversized).decode(),
                    },
                )
                self.assertEqual(code, 400)

                # Valid PNG upload (with path traversal in filename safely stripped)
                code, up_png = _http_json(
                    f"{base}/api/exercises/{ex_id}/media",
                    method="POST",
                    payload={
                        "filename": "../../evil_lift.png",
                        "data_url": "data:image/png;base64," + base64.b64encode(png_bytes).decode(),
                    },
                )
                self.assertEqual(code, 201)
                png_rel = up_png["custom_media"]
                self.assertTrue(png_rel.startswith(f"img/custom/ex-{ex_id}-"))
                self.assertTrue(png_rel.endswith(".png"))
                self.assertNotIn("..", png_rel)
                png_path = ROOT / "static" / png_rel
                created_files.append(png_path)
                self.assertTrue(png_path.is_file())

                # Served via static route
                served = urllib.request.urlopen(f"{base}/{png_rel}").read()
                self.assertEqual(served, png_bytes)

                # Overwrite with valid GIF -> old PNG removed, GIF saved & served
                code, up_gif = _http_json(
                    f"{base}/api/exercises/{ex_id}/media",
                    method="POST",
                    payload={
                        "filename": "my_lift.gif",
                        "data_url": "data:image/gif;base64," + base64.b64encode(gif_bytes).decode(),
                    },
                )
                self.assertEqual(code, 201)
                gif_rel = up_gif["custom_media"]
                self.assertTrue(gif_rel.endswith(".gif"))
                gif_path = ROOT / "static" / gif_rel
                created_files.append(gif_path)
                self.assertFalse(png_path.exists())
                self.assertTrue(gif_path.is_file())
                served_gif = urllib.request.urlopen(f"{base}/{gif_rel}").read()
                self.assertEqual(served_gif, gif_bytes)

                # Delete custom media
                code, del_res = _http_json(f"{base}/api/exercises/{ex_id}/media", method="DELETE")
                self.assertEqual(code, 200)
                self.assertEqual(del_res["exercise"]["custom_media"], "")
                self.assertFalse(gif_path.exists())
            finally:
                for p in created_files:
                    if p.exists():
                        p.unlink()
                if custom_dir.exists() and not any(custom_dir.iterdir()):
                    custom_dir.rmdir()
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

    def test_v4_backups_csv_export_and_pwa_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "v4_backup.db"
            init_db(db, seed_demo=True)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(db))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                # Initially empty backups
                code, listed = _http_json(f"{base}/api/backups")
                self.assertEqual(code, 200)
                self.assertEqual(listed["backups"], [])

                # Create WAL-safe snapshot
                code, created = _http_json(f"{base}/api/backup", method="POST", payload={})
                self.assertEqual(code, 201)
                self.assertTrue(created["backup"]["filename"].startswith("app-"))
                self.assertGreater(created["backup"]["size_kb"], 0)
                self.assertEqual(len(created["backups"]), 1)

                # Export workouts CSV
                csv_resp = urllib.request.urlopen(f"{base}/api/export/workouts.csv")
                self.assertEqual(csv_resp.status, 200)
                csv_text = csv_resp.read().decode("utf-8")
                self.assertTrue(csv_text.startswith("date,workout,exercise,muscle_group,set_order,set_type,weight_kg,reps,rpe,done,e1rm_kg"))

                # PWA manifest, icon, service worker served cleanly
                manifest = json.loads(urllib.request.urlopen(f"{base}/manifest.json").read().decode("utf-8"))
                self.assertEqual(manifest["short_name"], "Fuel & Iron")
                sw = urllib.request.urlopen(f"{base}/sw.js").read().decode("utf-8")
                self.assertIn("dfi-shell", sw)
                icon = urllib.request.urlopen(f"{base}/icon.svg").read().decode("utf-8")
                self.assertIn("<svg", icon)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

    def test_v5_critic_audit_regressions(self):
        # 1. Fixed guess_aisle() substring collisions
        self.assertEqual(guess_aisle("eggplant"), "Produce")
        self.assertEqual(guess_aisle("butternut squash"), "Produce")
        self.assertEqual(guess_aisle("peanut butter"), "Spices & Sauces")
        self.assertEqual(guess_aisle("ice cream"), "Frozen")
        self.assertEqual(guess_aisle("pepperoni"), "Meat & Seafood")
        self.assertEqual(guess_aisle("popcorn"), "Drinks & Snacks")

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "v5_regress.db"
            init_db(db, seed_demo=True)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(db))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                # 2. Dead do_GET clones removed -> clean 404 (never 500 NameError)
                c1, _ = _http_json(f"{base}/api/plan/1/mark-cooked")
                c2, _ = _http_json(f"{base}/api/exercises/1/media")
                self.assertEqual(c1, 404)
                self.assertEqual(c2, 404)

                # 3. Missing static asset returns real 404
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base}/img/does-not-exist-xyz.png")
                self.assertEqual(ctx.exception.code, 404)
                ctx.exception.close()

                # 4. Manual grocery check is week-scoped & restock-checked adds manual items to pantry
                _, added = _http_json(f"{base}/api/grocery/manual", method="POST", payload={"name": "Smoked Paprika"})
                mid = added["item"]["id"]
                _http_json(
                    f"{base}/api/grocery/check",
                    method="POST",
                    payload={"key": f"manual:{mid}", "checked": True, "week_start": "2026-12-28"},
                )
                _, g_next = _http_json(f"{base}/api/grocery?week_start=2027-01-04")
                flat_next = [it for b in g_next["aisles"] for it in b["items"]]
                paprika_next = next(x for x in flat_next if x["key"] == f"manual:{mid}")
                self.assertFalse(paprika_next["checked"])

                _, restocked = _http_json(
                    f"{base}/api/grocery/restock-checked",
                    method="POST",
                    payload={"week_start": "2026-12-28"},
                )
                self.assertGreaterEqual(restocked["restocked"], 1)
                _, pantry = _http_json(f"{base}/api/pantry")
                by_norm = {p["norm_name"]: p for p in pantry["items"]}
                self.assertIn("smoked paprika", by_norm)
                self.assertEqual(by_norm["smoked paprika"]["name"], "Smoked Paprika")

                # 5. User-edited exercise sets is_customized=1 and survives init_db() restart
                _, exs = _http_json(f"{base}/api/exercises")
                ex0 = exs["exercises"][0]
                code, up = _http_json(
                    f"{base}/api/exercises/{ex0['id']}",
                    method="PUT",
                    payload={"tempo": "4-2-1-0", "movement_pattern": "custom_test_pattern"},
                )
                self.assertEqual(code, 200)
                init_db(db, seed_demo=True)  # simulate restart
                _, exs_after = _http_json(f"{base}/api/exercises")
                ex0_after = next(e for e in exs_after["exercises"] if e["id"] == ex0["id"])
                self.assertEqual(ex0_after["tempo"], "4-2-1-0")
                self.assertEqual(ex0_after["movement_pattern"], "custom_test_pattern")

                # 6. Export includes grocery_checks
                _, exp = _http_json(f"{base}/api/export")
                self.assertIn("grocery_checks", exp)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

    def test_v6_import_roundtrip_merge_replace_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "v6_import.db"
            init_db(db, seed_demo=True)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(db))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"

                # 1. Customize an exercise, add a recipe, manual grocery item & grocery_check
                _, exs = _http_json(f"{base}/api/exercises")
                ex0 = exs["exercises"][0]
                code, _ = _http_json(
                    f"{base}/api/exercises/{ex0['id']}",
                    method="PUT",
                    payload={"tempo": "3-2-1-0", "notes": "v6 custom cue"},
                )
                self.assertEqual(code, 200)

                code, rec_res = _http_json(
                    f"{base}/api/recipes",
                    method="POST",
                    payload={
                        "title": "V6 Roundtrip Chili",
                        "effort": "normal",
                        "prep_min": 10,
                        "cook_min": 25,
                        "servings": 4,
                        "protein_g": 42,
                        "ingredients": [{"name": "black beans", "qty": 2, "unit": "can", "aisle": "Pantry & Dry Goods"}],
                        "steps": ["Simmer everything together."],
                    },
                )
                self.assertEqual(code, 201)

                _, added_gm = _http_json(f"{base}/api/grocery/manual", method="POST", payload={"name": "Tahini Jar"})
                mid = added_gm["item"]["id"]
                code, _ = _http_json(
                    f"{base}/api/grocery/check",
                    method="POST",
                    payload={"key": f"manual:{mid}", "checked": True, "week_start": "2026-12-28"},
                )
                self.assertEqual(code, 200)

                # Export full snapshot
                code, exported = _http_json(f"{base}/api/export")
                self.assertEqual(code, 200)
                self.assertEqual(exported["app"], "daily-fuel-and-iron")
                self.assertTrue(len(exported["grocery_checks"]) >= 1)
                ex0_exp = next(e for e in exported["exercises"] if e["id"] == ex0["id"])
                self.assertTrue(ex0_exp["is_customized"])

                # 2. Invalid payloads return HTTP 400
                for bad in (
                    {},
                    {"app": "other-app"},
                    {"app": "daily-fuel-and-iron", "mode": "wipe"},
                    {"app": "daily-fuel-and-iron", "recipes": "not-a-list"},
                    {"app": "daily-fuel-and-iron", "recipes": [{"title": ""}]},
                    {"app": "daily-fuel-and-iron", "exercises": [{"name": "No Group"}]},
                ):
                    code, err = _http_json(f"{base}/api/import", method="POST", payload=bad)
                    self.assertEqual(code, 400, f"Expected 400 for payload={bad}, got {code}: {err}")

                # 3. Raw malformed JSON returns HTTP 400
                req = urllib.request.Request(
                    f"{base}/api/import",
                    data=b"{not-valid-json",
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req)
                try:
                    self.assertEqual(ctx.exception.code, 400)
                finally:
                    ctx.exception.close()

                # 4. Safe MERGE mode skips duplicates & preserves is_customized=1 + does not double sets
                before_recipes = len(exported["recipes"])
                before_exercises = len(exported["exercises"])
                before_sets = len(exported["workout_sets"])

                merge_payload = {
                    **exported,
                    "mode": "merge",
                    "recipes": [
                        *exported["recipes"],
                        {
                            "title": "Brand New Merge Taco Bowl",
                            "effort": "lazy",
                            "prep_min": 5,
                            "cook_min": 10,
                            "servings": 2,
                            "ingredients": [],
                            "steps": ["Assemble and serve."],
                        },
                    ],
                }
                code, mres = _http_json(f"{base}/api/import", method="POST", payload=merge_payload)
                self.assertEqual(code, 200)
                self.assertEqual(mres["mode"], "merge")
                self.assertEqual(mres["imported"]["recipes"], 1)
                self.assertEqual(mres["skipped"]["recipes"], before_recipes)
                self.assertEqual(mres["imported"]["exercises"], 0)
                self.assertEqual(mres["skipped"]["exercises"], before_exercises)
                self.assertEqual(mres["imported"]["workout_sets"], 0)

                _, after_merge = _http_json(f"{base}/api/export")
                self.assertEqual(len(after_merge["recipes"]), before_recipes + 1)
                self.assertEqual(len(after_merge["exercises"]), before_exercises)
                self.assertEqual(len(after_merge["workout_sets"]), before_sets)
                ex0_m = next(e for e in after_merge["exercises"] if e["id"] == ex0["id"])
                self.assertTrue(ex0_m["is_customized"])
                self.assertEqual(ex0_m["tempo"], "3-2-1-0")

                # 5. Atomic rollback check: failing REPLACE leaves existing data intact
                broken_replace = {
                    **exported,
                    "mode": "replace",
                    "workout_sets": [
                        {
                            "session_id": 999999,
                            "exercise_id": ex0["id"],
                            "set_order": 1,
                            "set_type": "working",
                            "weight_kg": 100,
                            "reps": 5,
                            "done": 1,
                        }
                    ],
                }
                code, _ = _http_json(f"{base}/api/import", method="POST", payload=broken_replace)
                self.assertIn(code, (400, 409))
                _, after_failed = _http_json(f"{base}/api/export")
                self.assertEqual(len(after_failed["recipes"]), before_recipes + 1)
                self.assertEqual(len(after_failed["workout_sets"]), before_sets)

                # 6. Full REPLACE mode restores exact export round-trip incl. grocery_checks & is_customized
                code, rres = _http_json(f"{base}/api/import", method="POST", payload={**exported, "mode": "replace"})
                self.assertEqual(code, 200)
                self.assertEqual(rres["mode"], "replace")
                self.assertEqual(rres["imported"]["recipes"], before_recipes)
                self.assertEqual(rres["imported"]["grocery_checks"], len(exported["grocery_checks"]))

                # Simulate server restart to verify is_customized survives _upgrade_existing_exercises()
                init_db(db, seed_demo=True)
                _, restored = _http_json(f"{base}/api/export")
                titles = {r["title"] for r in restored["recipes"]}
                self.assertIn("V6 Roundtrip Chili", titles)
                self.assertNotIn("Brand New Merge Taco Bowl", titles)
                self.assertEqual(
                    {gc["item_key"] for gc in restored["grocery_checks"]},
                    {gc["item_key"] for gc in exported["grocery_checks"]},
                )
                self.assertEqual(len(restored["workout_sets"]), before_sets)
                ex0_restored = next(e for e in restored["exercises"] if e["id"] == ex0["id"])
                self.assertTrue(ex0_restored["is_customized"])
                self.assertEqual(ex0_restored["tempo"], "3-2-1-0")
                self.assertEqual(ex0_restored["notes"], "v6 custom cue")
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

    def test_v7_security_and_reliability_regressions(self):
        # 1. Aisle fixes: pepperoni -> Meat & Seafood, egg noodle -> Pantry, garlic bread -> Bakery, cayenne/white pepper -> Spices
        self.assertEqual(guess_aisle("pepperoni"), "Meat & Seafood")
        self.assertEqual(guess_aisle("salami"), "Meat & Seafood")
        self.assertEqual(guess_aisle("prosciutto"), "Meat & Seafood")
        self.assertEqual(guess_aisle("chorizo"), "Meat & Seafood")
        self.assertEqual(guess_aisle("egg noodles"), "Pantry & Dry Goods")
        self.assertEqual(guess_aisle("garlic bread"), "Bakery")
        self.assertEqual(guess_aisle("cayenne pepper"), "Spices & Sauces")
        self.assertEqual(guess_aisle("white pepper"), "Spices & Sauces")

        g = build_grocery_list(
            plan_entries=[{"plan_date": "2026-12-28", "slot": "dinner", "recipe_id": 1, "servings": 2}],
            recipes_by_id={
                1: {
                    "id": 1,
                    "title": "Pepperoni Skillet",
                    "servings": 2,
                    "ingredients": [{"name": "pepperoni", "qty": 100, "unit": "g"}],
                }
            },
            pantry_items=[],
            manual_items=[],
            checked_keys=set(),
        )
        aisles = {b["aisle"]: [it["name"] for it in b["items"]] for b in g["aisles"]}
        self.assertIn("pepperoni", aisles.get("Meat & Seafood", []))
        self.assertNotIn("Other", aisles)

        # 2. suggest_progression() with increment_kg == 0 does not suggest bumping to same weight
        sug = suggest_progression(
            target_sets=3,
            rep_min=6,
            rep_max=8,
            last_working_sets=[
                {"set_type": "working", "weight_kg": 60, "reps": 8},
                {"set_type": "working", "weight_kg": 60, "reps": 8},
                {"set_type": "working", "weight_kg": 60, "reps": 8},
            ],
            increment_kg=0.0,
        )
        self.assertNotEqual(sug["action"], "increase_weight")
        self.assertNotIn("bump to 60 kg", sug["summary"].lower())

        # 3. DB + Live HTTP security & validation regressions
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "v7.db"
            init_db(db, seed_demo=True)

            # is_customized=1 survives init_db() even when demo_slug is cleared to empty string
            with get_conn(db) as conn:
                conn.execute(
                    "UPDATE exercises SET demo_slug = '', tempo = '4-2-1-0', is_customized = 1 WHERE name = 'Barbell Bench Press'"
                )
            init_db(db, seed_demo=True)
            with get_conn(db) as conn:
                row = conn.execute(
                    "SELECT tempo, demo_slug, is_customized FROM exercises WHERE name = 'Barbell Bench Press'"
                ).fetchone()
                self.assertEqual(row["is_customized"], 1)
                self.assertEqual(row["tempo"], "4-2-1-0")
                self.assertEqual(row["demo_slug"], "")

            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(db))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            base = f"http://127.0.0.1:{port}"
            try:
                # CSV formula injection neutralization
                _, ex_list = _http_json(f"{base}/api/exercises")
                ex_id = ex_list["exercises"][0]["id"]
                code, _ = _http_json(
                    f"{base}/api/workouts/sessions",
                    method="POST",
                    payload={
                        "name": "=CMD|' /C calc'!A0",
                        "session_date": "2026-12-28",
                        "duration_min": 30,
                        "exercises": [
                            {"exercise_id": ex_id, "sets": [{"weight_kg": 50, "reps": 8, "done": True}]}
                        ],
                    },
                )
                self.assertEqual(code, 201)
                with urllib.request.urlopen(f"{base}/api/export/workouts.csv") as resp:
                    csv_text = resp.read().decode("utf-8")
                self.assertIn("'=CMD|", csv_text)

                # Invalid import payloads rejected (custom_media, plan_date, metric_type)
                for bad in (
                    {"app": "daily-fuel-and-iron", "exercises": [{"name": "X", "muscle_group": "Chest", "custom_media": "../secret.png"}]},
                    {"app": "daily-fuel-and-iron", "exercises": [{"name": "X", "muscle_group": "Chest", "custom_media": "https://evil.com/a.png"}]},
                    {"app": "daily-fuel-and-iron", "exercises": [{"name": "X", "muscle_group": "Chest", "metric_type": "bogus"}]},
                    {"app": "daily-fuel-and-iron", "meal_plan": [{"plan_date": "not-a-date"}]},
                ):
                    code, _ = _http_json(f"{base}/api/import", method="POST", payload=bad)
                    self.assertEqual(code, 400, f"Expected 400 for {bad}, got {code}")

                # tags: null must NOT shadow tags_json in import
                code, _ = _http_json(
                    f"{base}/api/import",
                    method="POST",
                    payload={
                        "app": "daily-fuel-and-iron",
                        "mode": "merge",
                        "recipes": [
                            {
                                "title": "Null Tags Fallback Dish",
                                "effort": "lazy",
                                "prep_min": -5,
                                "cook_min": -3,
                                "servings": 2,
                                "tags": None,
                                "tags_json": '["Quick"]',
                                "ingredients": [],
                                "steps": ["Cook."],
                            }
                        ],
                    },
                )
                self.assertEqual(code, 200)
                _, recs_res = _http_json(f"{base}/api/recipes")
                nt = next(r for r in recs_res["recipes"] if r["title"] == "Null Tags Fallback Dish")
                self.assertEqual(nt["tags"], ["Quick"])
                self.assertEqual(nt["prep_min"], 0)
                self.assertEqual(nt["cook_min"], 0)

                # Negative reps / negative weight_kg / out-of-range RPE rejected
                for bad_set in (
                    {"weight_kg": 50, "reps": -1, "done": True},
                    {"weight_kg": -10, "reps": 5, "done": True},
                    {"weight_kg": 50, "reps": 5, "rpe": 11, "done": True},
                    {"weight_kg": 50, "reps": 5, "rpe": -0.5, "done": True},
                ):
                    code, _ = _http_json(
                        f"{base}/api/workouts/sessions",
                        method="POST",
                        payload={
                            "name": "Bad Set",
                            "session_date": "2026-12-28",
                            "exercises": [{"exercise_id": ex_id, "sets": [bad_set]}],
                        },
                    )
                    self.assertEqual(code, 400, f"Expected 400 for {bad_set}, got {code}")

                # Invalid PUT /api/settings rejected
                for bad_settings in (
                    {"training_days": "mon,tue"},
                    {"training_days": [0, 9]},
                    {"default_servings": "two"},
                    {"default_servings": True},
                    {"water_glasses": -1},
                    {"unit": "stone"},
                    {"theme": "neon"},
                    {"show_macros": "yes"},
                ):
                    code, _ = _http_json(f"{base}/api/settings", method="PUT", payload=bad_settings)
                    self.assertEqual(code, 400, f"Expected 400 for {bad_settings}, got {code}")

                # Cross-origin Origin header rejected with 403 on POST/PUT/DELETE
                for method, path in (
                    ("POST", "/api/pantry"),
                    ("PUT", "/api/settings"),
                    ("DELETE", "/api/pantry/999999"),
                ):
                    req = urllib.request.Request(
                        f"{base}{path}",
                        data=b"{}" if method != "DELETE" else None,
                        method=method,
                        headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(req)
                    try:
                        self.assertEqual(ctx.exception.code, 403)
                    finally:
                        ctx.exception.close()

                # Static path traversal rejected
                for bad_path in ("/../server.py", "/%2e%2e/server.py", "/img/../../../app_db.py"):
                    req = urllib.request.Request(f"{base}{bad_path}")
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(req)
                    try:
                        self.assertEqual(ctx.exception.code, 404)
                    finally:
                        ctx.exception.close()

                # Invalid week_start in POST /api/grocery/check rejected
                code, _ = _http_json(
                    f"{base}/api/grocery/check",
                    method="POST",
                    payload={"key": "auto:milk", "checked": True, "week_start": "bad-date"},
                )
                self.assertEqual(code, 400)

                # Non-localhost Host header rejected with 403 on mutating requests
                req = urllib.request.Request(
                    f"{base}/api/pantry",
                    data=b"{}",
                    method="POST",
                    headers={"Content-Type": "application/json", "Host": "evil.example:8761"},
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req)
                try:
                    self.assertEqual(ctx.exception.code, 403)
                finally:
                    ctx.exception.close()

                # Tightened DELETE /api/grocery/manual/{id} only removes exact manual:{id} or *|manual:{id}
                _, gm1 = _http_json(f"{base}/api/grocery/manual", method="POST", payload={"name": "Item 1"})
                m1 = gm1["item"]["id"]
                with get_conn(db) as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO grocery_checks (item_key, week_start) VALUES (?, ?), (?, ?), (?, ?)",
                        (
                            f"manual:{m1}", "2026-12-28",
                            f"2026-12-28|manual:{m1}", "2026-12-28",
                            f"2026-12-28|foo-manual:{m1}", "2026-12-28",
                        ),
                    )
                code, _ = _http_json(f"{base}/api/grocery/manual/{m1}", method="DELETE")
                self.assertEqual(code, 200)
                with get_conn(db) as conn:
                    rem_keys = {r["item_key"] for r in conn.execute("SELECT item_key FROM grocery_checks").fetchall()}
                self.assertNotIn(f"manual:{m1}", rem_keys)
                self.assertNotIn(f"2026-12-28|manual:{m1}", rem_keys)
                self.assertIn(f"2026-12-28|foo-manual:{m1}", rem_keys)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
