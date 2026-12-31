"""SQLite database layer and realistic seed data for Daily Fuel & Iron."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterator

from logic import current_week_start, guess_aisle, normalize_name

DEFAULT_DB_PATH = Path(__file__).parent / "data" / "app.db"


def _safe_json_loads(raw: Any, default: Any) -> Any:
    if raw in (None, ""):
        return default
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


@contextlib.contextmanager
def get_conn(db_path: Path = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_schema_migrations(conn: sqlite3.Connection) -> None:
    ex_cols = {r["name"] for r in conn.execute("PRAGMA table_info(exercises)").fetchall()}
    ex_additions = [
        ("movement_pattern", "TEXT NOT NULL DEFAULT 'general'"),
        ("primary_muscles_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("secondary_muscles_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("posture_cues_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("execution_steps_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("common_mistakes_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("easy_swap", "TEXT DEFAULT ''"),
        ("image_slug", "TEXT DEFAULT ''"),
        ("demo_slug", "TEXT DEFAULT ''"),
        ("wger_primary_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("wger_secondary_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("stabilizers_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("tempo", "TEXT DEFAULT '2-0-1-0'"),
        ("target_rir", "TEXT DEFAULT '1–2 RIR'"),
        ("metric_type", "TEXT NOT NULL DEFAULT 'weight_reps'"),
        ("load_mode", "TEXT NOT NULL DEFAULT 'barbell_20kg'"),
        ("is_unilateral", "INTEGER NOT NULL DEFAULT 0"),
        ("rom_landmarks_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("custom_media", "TEXT NOT NULL DEFAULT ''"),
        ("is_customized", "INTEGER NOT NULL DEFAULT 0"),
    ]
    for col, spec in ex_additions:
        if col not in ex_cols:
            conn.execute(f"ALTER TABLE exercises ADD COLUMN {col} {spec}")

    rec_cols = {r["name"] for r in conn.execute("PRAGMA table_info(recipes)").fetchall()}
    for col in ("kcal", "carbs_g", "fat_g"):
        if col not in rec_cols:
            conn.execute(f"ALTER TABLE recipes ADD COLUMN {col} INTEGER")

    mp_cols = {r["name"] for r in conn.execute("PRAGMA table_info(meal_plan)").fetchall()}
    if "is_leftover" not in mp_cols:
        conn.execute("ALTER TABLE meal_plan ADD COLUMN is_leftover INTEGER NOT NULL DEFAULT 0")

    gc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(grocery_checks)").fetchall()}
    if "week_start" not in gc_cols:
        conn.execute("ALTER TABLE grocery_checks ADD COLUMN week_start TEXT NOT NULL DEFAULT ''")


def init_db(db_path: Path = DEFAULT_DB_PATH, seed_demo: bool = True) -> None:
    with get_conn(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS recipes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                effort TEXT NOT NULL DEFAULT 'normal', -- lazy | normal | weekend
                prep_min INTEGER NOT NULL DEFAULT 10,
                cook_min INTEGER NOT NULL DEFAULT 20,
                servings INTEGER NOT NULL DEFAULT 2,
                protein_g INTEGER,
                kcal INTEGER,
                carbs_g INTEGER,
                fat_g INTEGER,
                tags_json TEXT NOT NULL DEFAULT '[]',
                ingredients_json TEXT NOT NULL DEFAULT '[]',
                steps_json TEXT NOT NULL DEFAULT '[]',
                notes TEXT DEFAULT '',
                is_demo INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS pantry_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                norm_name TEXT NOT NULL UNIQUE,
                aisle TEXT NOT NULL DEFAULT 'Pantry & Dry Goods',
                in_stock INTEGER NOT NULL DEFAULT 1,
                is_staple INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS meal_plan (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plan_date TEXT NOT NULL,
                slot TEXT NOT NULL DEFAULT 'dinner', -- dinner | lunch
                recipe_id INTEGER REFERENCES recipes(id) ON DELETE CASCADE,
                servings INTEGER NOT NULL DEFAULT 2,
                note TEXT DEFAULT '',
                cooked INTEGER NOT NULL DEFAULT 0,
                is_leftover INTEGER NOT NULL DEFAULT 0,
                UNIQUE(plan_date, slot)
            );

            CREATE TABLE IF NOT EXISTS grocery_manual (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                qty REAL DEFAULT 0,
                unit TEXT DEFAULT '',
                aisle TEXT NOT NULL DEFAULT 'Other',
                checked INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS grocery_checks (
                item_key TEXT PRIMARY KEY,
                week_start TEXT NOT NULL DEFAULT '',
                checked_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS exercises (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                muscle_group TEXT NOT NULL,
                equipment TEXT DEFAULT 'Barbell',
                is_bodyweight INTEGER NOT NULL DEFAULT 0,
                increment_kg REAL NOT NULL DEFAULT 2.5,
                notes TEXT DEFAULT '',
                movement_pattern TEXT NOT NULL DEFAULT 'general',
                primary_muscles_json TEXT NOT NULL DEFAULT '[]',
                secondary_muscles_json TEXT NOT NULL DEFAULT '[]',
                posture_cues_json TEXT NOT NULL DEFAULT '[]',
                execution_steps_json TEXT NOT NULL DEFAULT '[]',
                common_mistakes_json TEXT NOT NULL DEFAULT '[]',
                easy_swap TEXT DEFAULT '',
                image_slug TEXT DEFAULT '',
                demo_slug TEXT DEFAULT '',
                wger_primary_json TEXT NOT NULL DEFAULT '[]',
                wger_secondary_json TEXT NOT NULL DEFAULT '[]',
                stabilizers_json TEXT NOT NULL DEFAULT '[]',
                tempo TEXT DEFAULT '2-0-1-0',
                target_rir TEXT DEFAULT '1–2 RIR',
                metric_type TEXT NOT NULL DEFAULT 'weight_reps',
                load_mode TEXT NOT NULL DEFAULT 'barbell_20kg',
                is_unilateral INTEGER NOT NULL DEFAULT 0,
                rom_landmarks_json TEXT NOT NULL DEFAULT '{}',
                custom_media TEXT NOT NULL DEFAULT '',
                is_customized INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS workout_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                day_hint TEXT DEFAULT '',
                focus TEXT DEFAULT '',
                est_minutes INTEGER NOT NULL DEFAULT 45,
                exercises_json TEXT NOT NULL DEFAULT '[]',
                is_demo INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS workout_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                template_id INTEGER REFERENCES workout_templates(id) ON DELETE SET NULL,
                name TEXT NOT NULL,
                session_date TEXT NOT NULL,
                duration_min INTEGER DEFAULT 0,
                notes TEXT DEFAULT '',
                is_demo INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS workout_sets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL REFERENCES workout_sessions(id) ON DELETE CASCADE,
                exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
                set_order INTEGER NOT NULL DEFAULT 1,
                set_type TEXT NOT NULL DEFAULT 'working', -- warmup | working | amrap
                weight_kg REAL NOT NULL DEFAULT 0,
                reps INTEGER NOT NULL DEFAULT 0,
                rpe REAL,
                done INTEGER NOT NULL DEFAULT 1
            );
            """
        )

        _ensure_schema_migrations(conn)

        today_str = date.today().isoformat()
        defaults = {
            "unit": "kg",
            "theme": "light",
            "training_days": json.dumps([0, 1, 3, 4]),  # Mon, Tue, Thu, Fri
            "default_servings": "2",
            "hide_pantry_in_grocery": "true",
            "show_macros": "false",
            "water_date": today_str,
            "water_glasses": "0",
            "posture_resets_today": "0",
        }
        for k, v in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
            )

        if seed_demo:
            r_count = conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
            e_count = conn.execute("SELECT COUNT(*) FROM exercises").fetchone()[0]
            if r_count == 0:
                _seed_recipes_and_pantry(conn)
            _backfill_recipe_macros(conn)
            if e_count == 0:
                _seed_workouts(conn)
            else:
                _upgrade_existing_exercises(conn)


SEED_RECIPE_MACROS: dict[str, tuple[int, int, int]] = {
    "Honey Garlic Chicken Rice Bowl": (560, 56, 15),
    "15-Min Tuna Avocado Rice Bowl": (520, 48, 19),
    "Spicy Beef & Zucchini Stir-Fry": (540, 44, 20),
    "Egg Fried Rice with Leftover Veggies": (490, 62, 16),
    "Crispy Chicken Pesto Pasta": (680, 66, 23),
    "Garlic Lemon Salmon & Roasted Potatoes": (590, 42, 27),
    "Loaded Chicken Burrito Wraps": (620, 58, 22),
    "Gochujang Tofu & Broccoli Bowls": (510, 64, 16),
    "Creamy Garlic Mushroom Chicken": (530, 12, 33),
    "15-Min Chilli Garlic Udon Noodles": (470, 74, 11),
    "Steak, Chimichurri & Crispy Sweet Potato": (660, 44, 30),
    "Slow-Simmered Beef & Tomato Ragù": (640, 68, 22),
    "Greek Yogurt Chicken Tikka Bowls": (540, 52, 14),
    "Shakshuka (Baked Eggs in Spiced Tomato)": (480, 42, 22),
}


def _backfill_recipe_macros(conn: sqlite3.Connection) -> None:
    """Populate realistic macro estimates for seeded recipes where currently NULL."""
    for title, (kcal, carbs_g, fat_g) in SEED_RECIPE_MACROS.items():
        conn.execute(
            """
            UPDATE recipes
            SET kcal = COALESCE(kcal, ?),
                carbs_g = COALESCE(carbs_g, ?),
                fat_g = COALESCE(fat_g, ?)
            WHERE title = ? AND is_demo = 1 AND (kcal IS NULL OR carbs_g IS NULL OR fat_g IS NULL)
            """,
            (kcal, carbs_g, fat_g, title),
        )


def _seed_recipes_and_pantry(conn: sqlite3.Connection) -> None:
    pantry_seed = [
        ("Olive oil", "Spices & Sauces", 1, 1),
        ("Soy sauce", "Spices & Sauces", 1, 1),
        ("Sesame oil", "Spices & Sauces", 1, 1),
        ("Salt", "Spices & Sauces", 1, 1),
        ("Black pepper", "Spices & Sauces", 1, 1),
        ("Garlic powder", "Spices & Sauces", 1, 1),
        ("Paprika", "Spices & Sauces", 1, 1),
        ("Chili flakes", "Spices & Sauces", 1, 1),
        ("Honey", "Spices & Sauces", 1, 1),
        ("Jasmine rice", "Pantry & Dry Goods", 1, 1),
        ("Oats", "Pantry & Dry Goods", 1, 1),
        ("Eggs", "Dairy & Eggs", 1, 0),
        ("Garlic", "Produce", 1, 0),
        ("Onion", "Produce", 1, 0),
    ]
    for name, aisle, in_stock, is_staple in pantry_seed:
        conn.execute(
            """
            INSERT OR IGNORE INTO pantry_items (name, norm_name, aisle, in_stock, is_staple)
            VALUES (?, ?, ?, ?, ?)
            """,
            (name, normalize_name(name), aisle, in_stock, is_staple),
        )

    recipes = [
        {
            "title": "Honey Garlic Chicken Rice Bowl",
            "description": "Crispy pan-seared chicken thighs glazed in sticky honey-soy garlic over rice and broccoli.",
            "effort": "lazy",
            "prep_min": 5,
            "cook_min": 15,
            "servings": 2,
            "protein_g": 46,
            "tags": ["High Protein", "Weeknight", "Meal Prep"],
            "ingredients": [
                {"name": "Chicken thigh", "qty": 450, "unit": "g", "aisle": "Meat & Seafood"},
                {"name": "Broccoli", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                {"name": "Jasmine rice", "qty": 1, "unit": "cup", "aisle": "Pantry & Dry Goods"},
                {"name": "Garlic", "qty": 3, "unit": "clove", "aisle": "Produce"},
                {"name": "Soy sauce", "qty": 3, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Honey", "qty": 2, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Sesame oil", "qty": 1, "unit": "tsp", "aisle": "Spices & Sauces"},
                {"name": "Green onion", "qty": 2, "unit": "pcs", "aisle": "Produce", "optional": True},
            ],
            "steps": [
                "Start the rice (cook 12 minutes, or microwave a pouch if tired).",
                "Cut chicken thighs into bite-sized chunks and season with salt and pepper.",
                "Sear chicken in a hot pan for 6–7 minutes until golden brown.",
                "Toss in minced garlic, soy sauce, honey, and sesame oil; simmer 2 minutes until glossy.",
                "Steam or pan-char broccoli for 4 minutes, then plate everything over warm rice.",
            ],
        },
        {
            "title": "15-Min Tuna Avocado Rice Bowl",
            "description": "Zero-cooking-stress post-gym bowl with sriracha mayo, crunchy cucumber, and warm rice.",
            "effort": "lazy",
            "prep_min": 10,
            "cook_min": 5,
            "servings": 2,
            "protein_g": 38,
            "tags": ["High Protein", "No-Fuss", "Quick"],
            "ingredients": [
                {"name": "Canned tuna", "qty": 2, "unit": "can", "aisle": "Pantry & Dry Goods"},
                {"name": "Jasmine rice", "qty": 1, "unit": "cup", "aisle": "Pantry & Dry Goods"},
                {"name": "Avocado", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                {"name": "Cucumber", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                {"name": "Soy sauce", "qty": 2, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Mayo", "qty": 2, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Sriracha", "qty": 1, "unit": "tbsp", "aisle": "Spices & Sauces", "optional": True},
                {"name": "Sesame oil", "qty": 1, "unit": "tsp", "aisle": "Spices & Sauces"},
            ],
            "steps": [
                "Warm rice (microwave 2 minutes if pre-cooked, or boil fresh).",
                "Drain tuna well and mix in a bowl with mayo, a squeeze of sriracha, and soy sauce.",
                "Dice cucumber and slice avocado cleanly.",
                "Pile onto warm rice, drizzle sesame oil, and finish with chili flakes if you like heat.",
            ],
        },
        {
            "title": "Spicy Beef & Zucchini Stir-Fry",
            "description": "Fast minced beef skillet with crisp zucchini, garlic, and ginger over rice.",
            "effort": "lazy",
            "prep_min": 7,
            "cook_min": 13,
            "servings": 2,
            "protein_g": 44,
            "tags": ["High Protein", "One-Pan", "Weeknight"],
            "ingredients": [
                {"name": "Ground beef", "qty": 400, "unit": "g", "aisle": "Meat & Seafood"},
                {"name": "Zucchini", "qty": 2, "unit": "pcs", "aisle": "Produce"},
                {"name": "Garlic", "qty": 3, "unit": "clove", "aisle": "Produce"},
                {"name": "Ginger", "qty": 1, "unit": "tbsp", "aisle": "Produce"},
                {"name": "Soy sauce", "qty": 3, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Chili flakes", "qty": 1, "unit": "tsp", "aisle": "Spices & Sauces"},
                {"name": "Jasmine rice", "qty": 1, "unit": "cup", "aisle": "Pantry & Dry Goods"},
                {"name": "Eggs", "qty": 2, "unit": "pcs", "aisle": "Dairy & Eggs", "optional": True},
            ],
            "steps": [
                "Brown lean beef mince over high heat without stirring for 3 minutes so it gets crispy edges.",
                "Add sliced zucchini, garlic, ginger, and chili flakes; toss 4 minutes until tender-crisp.",
                "Splash in soy sauce and sesame oil; stir 1 minute. Top with a fried egg if you want extra protein.",
            ],
        },
        {
            "title": "Egg Fried Rice with Leftover Veggies",
            "description": "Clean-out-the-fridge classic that tastes way better than takeout.",
            "effort": "lazy",
            "prep_min": 5,
            "cook_min": 10,
            "servings": 2,
            "protein_g": 24,
            "tags": ["Budget", "Fridge Clear-Out", "Quick"],
            "ingredients": [
                {"name": "Jasmine rice", "qty": 2, "unit": "cup", "aisle": "Pantry & Dry Goods"},
                {"name": "Eggs", "qty": 4, "unit": "pcs", "aisle": "Dairy & Eggs"},
                {"name": "Frozen peas", "qty": 1, "unit": "cup", "aisle": "Frozen"},
                {"name": "Carrot", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                {"name": "Garlic", "qty": 2, "unit": "clove", "aisle": "Produce"},
                {"name": "Soy sauce", "qty": 2, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Sesame oil", "qty": 1, "unit": "tsp", "aisle": "Spices & Sauces"},
                {"name": "Green onion", "qty": 2, "unit": "pcs", "aisle": "Produce", "optional": True},
            ],
            "steps": [
                "Scramble eggs in a hot oiled pan for 2 minutes and move to a plate.",
                "Stir-fry diced carrot, peas, and garlic for 3 minutes.",
                "Add cold rice, break up clumps, drizzle soy sauce + sesame oil, fry 3 minutes, fold eggs back in.",
            ],
        },
        {
            "title": "Crispy Chicken Pesto Pasta",
            "description": "Golden pan-seared chicken breast tossed with pasta, jar pesto, cherry tomatoes, and spinach.",
            "effort": "normal",
            "prep_min": 10,
            "cook_min": 18,
            "servings": 2,
            "protein_g": 49,
            "tags": ["High Protein", "Comfort", "Crowd-Pleaser"],
            "ingredients": [
                {"name": "Chicken breast", "qty": 400, "unit": "g", "aisle": "Meat & Seafood"},
                {"name": "Penne", "qty": 220, "unit": "g", "aisle": "Pantry & Dry Goods"},
                {"name": "Pesto", "qty": 4, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Cherry tomato", "qty": 200, "unit": "g", "aisle": "Produce"},
                {"name": "Spinach", "qty": 2, "unit": "cup", "aisle": "Produce"},
                {"name": "Parmesan", "qty": 40, "unit": "g", "aisle": "Dairy & Eggs"},
                {"name": "Olive oil", "qty": 1, "unit": "tbsp", "aisle": "Spices & Sauces"},
            ],
            "steps": [
                "Boil pasta in salted water for 10 minutes until al dente; save half a cup of pasta water.",
                "Sear diced, seasoned chicken breast in olive oil for 7 minutes until golden brown.",
                "Blister halved cherry tomatoes for 2 minutes, then wilt spinach in the pan.",
                "Toss pasta off-heat with pesto, splashes of pasta water, chicken, and parmesan.",
            ],
        },
        {
            "title": "Garlic Lemon Salmon & Roasted Potatoes",
            "description": "Sheet-pan dinner: crispy baby potatoes, tender asparagus, and flaky salmon.",
            "effort": "normal",
            "prep_min": 10,
            "cook_min": 25,
            "servings": 2,
            "protein_g": 41,
            "tags": ["High Protein", "Sheet Pan", "Healthy"],
            "ingredients": [
                {"name": "Salmon", "qty": 2, "unit": "pcs", "aisle": "Meat & Seafood"},
                {"name": "Potato", "qty": 400, "unit": "g", "aisle": "Produce"},
                {"name": "Asparagus", "qty": 1, "unit": "bunch", "aisle": "Produce"},
                {"name": "Lemon", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                {"name": "Garlic", "qty": 2, "unit": "clove", "aisle": "Produce"},
                {"name": "Olive oil", "qty": 2, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Paprika", "qty": 1, "unit": "tsp", "aisle": "Spices & Sauces"},
            ],
            "steps": [
                "Halve potatoes, toss with olive oil, salt, paprika, and roast at 210°C for 15 minutes.",
                "Add salmon fillets and asparagus to the tray, rub with minced garlic and lemon slices.",
                "Roast another 12 minutes until salmon flakes cleanly with a fork.",
            ],
        },
        {
            "title": "Loaded Chicken Burrito Wraps",
            "description": "Toasted high-protein wraps packed with spiced chicken, black beans, salsa, and avocado.",
            "effort": "lazy",
            "prep_min": 10,
            "cook_min": 10,
            "servings": 2,
            "protein_g": 45,
            "tags": ["High Protein", "Lunch Ready", "Quick"],
            "ingredients": [
                {"name": "Chicken breast", "qty": 350, "unit": "g", "aisle": "Meat & Seafood"},
                {"name": "Tortilla", "qty": 4, "unit": "pcs", "aisle": "Bakery"},
                {"name": "Canned black beans", "qty": 1, "unit": "can", "aisle": "Pantry & Dry Goods"},
                {"name": "Avocado", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                {"name": "Salsa", "qty": 4, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Cheddar", "qty": 60, "unit": "g", "aisle": "Dairy & Eggs"},
                {"name": "Greek yogurt", "qty": 3, "unit": "tbsp", "aisle": "Dairy & Eggs"},
                {"name": "Paprika", "qty": 1, "unit": "tsp", "aisle": "Spices & Sauces"},
            ],
            "steps": [
                "Cook sliced chicken with paprika, garlic powder, salt, and pepper for 6 minutes.",
                "Warm drained black beans in the same pan for 2 minutes.",
                "Fill tortillas with chicken, beans, cheese, salsa, avocado, and a dollop of yogurt.",
                "Toast seam-side down in a dry pan for 2 minutes per side until crisp.",
            ],
        },
        {
            "title": "Gochujang Tofu & Broccoli Bowls",
            "description": "Sweet-spicy crispy tofu tossed in Korean chili glaze over rice.",
            "effort": "normal",
            "prep_min": 12,
            "cook_min": 20,
            "servings": 2,
            "protein_g": 28,
            "tags": ["Vegetarian", "Bold Flavor", "Meal Prep"],
            "ingredients": [
                {"name": "Tofu", "qty": 400, "unit": "g", "aisle": "Meat & Seafood"},
                {"name": "Broccoli", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                {"name": "Gochujang", "qty": 2, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Soy sauce", "qty": 2, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Honey", "qty": 1, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Garlic", "qty": 2, "unit": "clove", "aisle": "Produce"},
                {"name": "Jasmine rice", "qty": 1, "unit": "cup", "aisle": "Pantry & Dry Goods"},
            ],
            "steps": [
                "Press tofu briefly with paper towel, tear into chunky pieces, toss with oil and salt.",
                "Pan-fry or air-fry tofu at 200°C for 15 minutes until crisp.",
                "Whisk gochujang, soy, honey, garlic, and a splash of water; glaze tofu in pan for 2 minutes.",
                "Serve with steamed broccoli and warm rice.",
            ],
        },
        {
            "title": "Creamy Garlic Mushroom Chicken",
            "description": "Cozy skillet chicken in a light garlic-mushroom sauce — great with mash, pasta, or toast.",
            "effort": "normal",
            "prep_min": 10,
            "cook_min": 22,
            "servings": 2,
            "protein_g": 45,
            "tags": ["High Protein", "Comfort"],
            "ingredients": [
                {"name": "Chicken thigh", "qty": 450, "unit": "g", "aisle": "Meat & Seafood"},
                {"name": "Mushroom", "qty": 250, "unit": "g", "aisle": "Produce"},
                {"name": "Garlic", "qty": 3, "unit": "clove", "aisle": "Produce"},
                {"name": "Spinach", "qty": 2, "unit": "cup", "aisle": "Produce"},
                {"name": "Cream", "qty": 120, "unit": "ml", "aisle": "Dairy & Eggs"},
                {"name": "Parmesan", "qty": 30, "unit": "g", "aisle": "Dairy & Eggs"},
                {"name": "Butter", "qty": 1, "unit": "tbsp", "aisle": "Dairy & Eggs"},
            ],
            "steps": [
                "Sear seasoned chicken thighs 6 minutes until golden; set aside on a plate.",
                "Sauté sliced mushrooms in butter for 6 minutes until deeply browned, then add garlic.",
                "Pour in cream + a splash of water, stir in parmesan and spinach.",
                "Return chicken and simmer 7 minutes until cooked through.",
            ],
        },
        {
            "title": "15-Min Chilli Garlic Udon Noodles",
            "description": "Chewy stir-fried udon noodles with mushrooms, bok choy, and a glossy soy glaze.",
            "effort": "lazy",
            "prep_min": 5,
            "cook_min": 10,
            "servings": 2,
            "protein_g": 18,
            "tags": ["Vegetarian", "Quick", "Weeknight"],
            "ingredients": [
                {"name": "Udon", "qty": 2, "unit": "pack", "aisle": "Pantry & Dry Goods"},
                {"name": "Bok choy", "qty": 2, "unit": "pcs", "aisle": "Produce"},
                {"name": "Mushroom", "qty": 150, "unit": "g", "aisle": "Produce"},
                {"name": "Garlic", "qty": 3, "unit": "clove", "aisle": "Produce"},
                {"name": "Soy sauce", "qty": 3, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Oyster sauce", "qty": 1, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Sesame oil", "qty": 1, "unit": "tsp", "aisle": "Spices & Sauces"},
                {"name": "Chili flakes", "qty": 1, "unit": "tsp", "aisle": "Spices & Sauces"},
            ],
            "steps": [
                "Loosen udon noodles in a bowl of hot tap water for 2 minutes.",
                "Stir-fry sliced mushrooms and bok choy stems with garlic for 4 minutes.",
                "Add drained udon, bok choy leaves, soy, oyster sauce, and chili flakes; toss 3 minutes.",
            ],
        },
        {
            "title": "Steak, Chimichurri & Crispy Sweet Potato",
            "description": "Proper weekend-level steak dinner that still takes under 40 minutes.",
            "effort": "weekend",
            "prep_min": 15,
            "cook_min": 25,
            "servings": 2,
            "protein_g": 52,
            "tags": ["High Protein", "Weekend", "Treat"],
            "ingredients": [
                {"name": "Steak", "qty": 450, "unit": "g", "aisle": "Meat & Seafood"},
                {"name": "Sweet potato", "qty": 450, "unit": "g", "aisle": "Produce"},
                {"name": "Parsley", "qty": 1, "unit": "bunch", "aisle": "Produce"},
                {"name": "Garlic", "qty": 2, "unit": "clove", "aisle": "Produce"},
                {"name": "Olive oil", "qty": 4, "unit": "tbsp", "aisle": "Spices & Sauces"},
                {"name": "Lemon", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                {"name": "Green bean", "qty": 200, "unit": "g", "aisle": "Produce"},
            ],
            "steps": [
                "Roast cubed sweet potato at 220°C for 25 minutes until crisp.",
                "Mix chopped parsley, minced garlic, olive oil, lemon juice, salt, and chili flakes for chimichurri.",
                "Sear steak hard in a hot pan (3 minutes per side for medium-rare); rest 5 minutes before slicing.",
                "Quickly char green beans in the steak pan for 3 minutes and serve together.",
            ],
        },
        {
            "title": "Slow-Simmered Beef & Tomato Ragù",
            "description": "Rich weekend pot of pasta sauce that makes epic Monday/Tuesday leftovers.",
            "effort": "weekend",
            "prep_min": 15,
            "cook_min": 50,
            "servings": 4,
            "protein_g": 36,
            "tags": ["High Protein", "Meal Prep", "Weekend", "Batch Cook"],
            "ingredients": [
                {"name": "Ground beef", "qty": 600, "unit": "g", "aisle": "Meat & Seafood"},
                {"name": "Canned tomato", "qty": 2, "unit": "can", "aisle": "Pantry & Dry Goods"},
                {"name": "Onion", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                {"name": "Carrot", "qty": 2, "unit": "pcs", "aisle": "Produce"},
                {"name": "Garlic", "qty": 4, "unit": "clove", "aisle": "Produce"},
                {"name": "Spaghetti", "qty": 400, "unit": "g", "aisle": "Pantry & Dry Goods"},
                {"name": "Parmesan", "qty": 60, "unit": "g", "aisle": "Dairy & Eggs"},
                {"name": "Olive oil", "qty": 2, "unit": "tbsp", "aisle": "Spices & Sauces"},
            ],
            "steps": [
                "Finely dice onion and carrot; soften gently in olive oil for 8 minutes.",
                "Add beef mince and brown thoroughly for 6 minutes, then stir in garlic.",
                "Pour in canned tomatoes + half a can of water; simmer uncovered 35 minutes.",
                "Toss with boiled spaghetti and plenty of parmesan.",
            ],
        },
        {
            "title": "Greek Yogurt Chicken Tikka Bowls",
            "description": "Juicy spiced chicken over rice with cucumber-tomato salad and cooling yogurt sauce.",
            "effort": "normal",
            "prep_min": 12,
            "cook_min": 18,
            "servings": 2,
            "protein_g": 48,
            "tags": ["High Protein", "Meal Prep", "Flavorful"],
            "ingredients": [
                {"name": "Chicken thigh", "qty": 450, "unit": "g", "aisle": "Meat & Seafood"},
                {"name": "Greek yogurt", "qty": 150, "unit": "g", "aisle": "Dairy & Eggs"},
                {"name": "Garam masala", "qty": 2, "unit": "tsp", "aisle": "Spices & Sauces"},
                {"name": "Paprika", "qty": 1, "unit": "tsp", "aisle": "Spices & Sauces"},
                {"name": "Jasmine rice", "qty": 1, "unit": "cup", "aisle": "Pantry & Dry Goods"},
                {"name": "Cucumber", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                {"name": "Tomato", "qty": 2, "unit": "pcs", "aisle": "Produce"},
                {"name": "Lemon", "qty": 1, "unit": "pcs", "aisle": "Produce"},
            ],
            "steps": [
                "Coat diced chicken with half the yogurt, garam masala, paprika, salt, and lemon juice.",
                "Pan-fry or roast at 220°C for 16 minutes until lightly charred.",
                "Dice cucumber and tomato; mix remaining yogurt with lemon and salt.",
                "Assemble over warm rice.",
            ],
        },
        {
            "title": "Shakshuka (Baked Eggs in Spiced Tomato)",
            "description": "One-pan tomato, capsicum, and runny egg dinner with crusty sourdough.",
            "effort": "normal",
            "prep_min": 8,
            "cook_min": 20,
            "servings": 2,
            "protein_g": 26,
            "tags": ["Vegetarian", "One-Pan", "Comfort"],
            "ingredients": [
                {"name": "Eggs", "qty": 5, "unit": "pcs", "aisle": "Dairy & Eggs"},
                {"name": "Canned tomato", "qty": 1, "unit": "can", "aisle": "Pantry & Dry Goods"},
                {"name": "Bell pepper", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                {"name": "Onion", "qty": 1, "unit": "pcs", "aisle": "Produce"},
                {"name": "Garlic", "qty": 3, "unit": "clove", "aisle": "Produce"},
                {"name": "Cumin", "qty": 1, "unit": "tsp", "aisle": "Spices & Sauces"},
                {"name": "Paprika", "qty": 1, "unit": "tsp", "aisle": "Spices & Sauces"},
                {"name": "Feta", "qty": 60, "unit": "g", "aisle": "Dairy & Eggs"},
                {"name": "Sourdough", "qty": 4, "unit": "slice", "aisle": "Bakery"},
            ],
            "steps": [
                "Soften sliced onion and capsicum in olive oil for 6 minutes, add garlic, cumin, and paprika.",
                "Pour in canned tomatoes and simmer 8 minutes until thickened.",
                "Crack eggs into wells, crumble feta on top, cover and cook 6 minutes until whites set.",
                "Serve straight from the pan with toasted sourdough.",
            ],
        },
    ]

    recipe_ids: list[int] = []
    for r in recipes:
        cur = conn.execute(
            """
            INSERT INTO recipes (title, description, effort, prep_min, cook_min, servings, protein_g, tags_json, ingredients_json, steps_json, is_demo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                r["title"],
                r["description"],
                r["effort"],
                r["prep_min"],
                r["cook_min"],
                r["servings"],
                r["protein_g"],
                json.dumps(r["tags"]),
                json.dumps(r["ingredients"]),
                json.dumps(r["steps"]),
            ),
        )
        recipe_ids.append(cur.lastrowid)

    ws = current_week_start()
    sample_indices = [0, 4, 2, 5, 9, 10, 13]
    for offset, idx in enumerate(sample_indices):
        day = (ws + timedelta(days=offset)).isoformat()
        conn.execute(
            """
            INSERT OR IGNORE INTO meal_plan (plan_date, slot, recipe_id, servings, note)
            VALUES (?, 'dinner', ?, 2, ?)
            """,
            (day, recipe_ids[idx], "Quick post-gym meal" if offset in (0, 2) else ""),
        )

    conn.execute(
        "INSERT INTO grocery_manual (name, qty, unit, aisle, checked) VALUES (?, ?, ?, ?, 0)",
        ("Greek yogurt", 1, "pack", "Dairy & Eggs"),
    )
    conn.execute(
        "INSERT INTO grocery_manual (name, qty, unit, aisle, checked) VALUES (?, ?, ?, ?, 0)",
        ("Bananas", 1, "bunch", "Produce"),
    )


EXERCISE_LIBRARY: list[dict[str, Any]] = [
    {
        "name": "Barbell Bench Press",
        "muscle_group": "Chest",
        "equipment": "Barbell",
        "is_bodyweight": 0,
        "increment_kg": 2.5,
        "notes": "Touch lower chest cleanly, pause briefly.",
        "movement_pattern": "barbell_bench",
        "demo_slug": "bench_press",
        "wger_primary": [4],
        "wger_secondary": [2, 5],
        "stabilizers": ["Mid/Lower Traps", "Lats", "Core"],
        "tempo": "2-1-1-0",
        "target_rir": "1–2 RIR",
        "metric_type": "weight_reps",
        "load_mode": "barbell_20kg",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Light pause at lower sternum (xiphoid)",
            "lockout": "Soft lockout stacked over shoulders (J-curve path)",
        },
        "primary_muscles": ["chest"],
        "secondary_muscles": ["front_delts", "triceps"],
        "posture_cues": [
            "Eyes directly under the bar before unracking.",
            "Pull shoulder blades gently back and down into the bench — keep them pinned.",
            "Plant both feet flat and firm on the floor with a natural small arch under your lower back.",
            "Keep wrists straight (knuckles pointing toward ceiling, not bent backward).",
        ],
        "execution_steps": [
            "Grip slightly wider than shoulder-width, inhale deeply to brace your chest, and unrack over your shoulders.",
            "Lower the bar with control toward your lower sternum (xiphoid) with elbows tucked ~45° from your torso.",
            "Pause lightly (no bouncing!) on your chest while keeping your shoulders pinned.",
            "Exhale as you drive the bar up and slightly back in a J-curve over your shoulders until elbows lock softly.",
        ],
        "common_mistakes": [
            "Flaring elbows out 90° like a T — puts sharp strain on shoulder joints.",
            "Bouncing the bar off your sternum instead of controlling the bottom.",
            "Lifting your hips off the bench or letting your wrists fold backward.",
        ],
        "easy_swap": "Incline Dumbbell Press or Push-Up",
        "image_slug": "",
    },
    {
        "name": "Incline Dumbbell Press",
        "muscle_group": "Chest",
        "equipment": "Dumbbell",
        "is_bodyweight": 0,
        "increment_kg": 2.0,
        "notes": "30° bench angle, full stretch at bottom.",
        "movement_pattern": "incline_db_press",
        "demo_slug": "incline_db_press",
        "wger_primary": [4, 2],
        "wger_secondary": [5],
        "stabilizers": ["Serratus Anterior", "Rotator Cuff", "Core"],
        "tempo": "3-1-1-0",
        "target_rir": "1–2 RIR",
        "metric_type": "weight_reps",
        "load_mode": "per_dumbbell",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Dumbbells level with outer upper chest for full pec stretch",
            "lockout": "Pressed over upper chest without clanking bells together",
        },
        "primary_muscles": ["chest", "front_delts"],
        "secondary_muscles": ["triceps"],
        "posture_cues": [
            "Set bench to a low incline (~30°, usually 1–2 notches up, not steep 45°+).",
            "Keep head, upper back, and glutes planted firmly on the pad.",
            "Keep feet flat on the floor for steady balance.",
        ],
        "execution_steps": [
            "Kick dumbbells up to your shoulders as you lean back onto the bench.",
            "Inhale and lower the dumbbells slowly (3s) toward the outer edges of your upper chest, elbows ~45° tucked.",
            "Pause 1 second in the deep stretch at the bottom.",
            "Exhale and press up in a gentle arc until dumbbells nearly meet over your upper chest.",
        ],
        "common_mistakes": [
            "Setting the bench too upright (turns it into a shoulder press).",
            "Clanking the dumbbells together at the top and losing tension.",
            "Dropping the weights too fast without control.",
        ],
        "easy_swap": "Barbell Bench Press or Push-Up",
        "image_slug": "",
    },
    {
        "name": "Overhead Press",
        "muscle_group": "Shoulders",
        "equipment": "Barbell",
        "is_bodyweight": 0,
        "increment_kg": 2.5,
        "notes": "Brace core and glutes, press straight up.",
        "movement_pattern": "overhead_press",
        "demo_slug": "overhead_press",
        "wger_primary": [2],
        "wger_secondary": [5, 9, 3],
        "stabilizers": ["Core / Abs", "Glutes", "Spinal Erectors"],
        "tempo": "2-0-1-0",
        "target_rir": "1–2 RIR",
        "metric_type": "weight_reps",
        "load_mode": "barbell_20kg",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Bar at collarbone/anterior delts with vertical forearms",
            "lockout": "Full overhead stack over mid-foot, head 'through the window'",
        },
        "primary_muscles": ["front_delts", "side_delts"],
        "secondary_muscles": ["triceps", "core", "upper_back"],
        "posture_cues": [
            "Stand shoulder-width apart and squeeze glutes + abs tightly so your lower back does NOT arch.",
            "Rest bar on front shoulders with elbows slightly in front of the bar so forearms stay vertical.",
            "Keep ribs stacked directly over your pelvis throughout the rep.",
        ],
        "execution_steps": [
            "Inhale, tighten your stomach like you're about to cough, and tilt your chin slightly back to clear the path.",
            "Press the bar straight up close to your face.",
            "Once the bar clears your forehead, push your head gently forward ('peek through the window') so the bar stacks directly over mid-foot.",
            "Exhale at the top, then lower slowly back to collarbone control.",
        ],
        "common_mistakes": [
            "Leaning backward and arching the lower back to muscle up heavy weight.",
            "Pressing the bar forward in a rainbow arc instead of straight vertical.",
            "Flaring elbows wide out to the sides at the bottom.",
        ],
        "easy_swap": "Incline Dumbbell Press or Seated Dumbbell Press",
        "image_slug": "",
    },
    {
        "name": "Lateral Raise",
        "muscle_group": "Shoulders",
        "equipment": "Dumbbell",
        "is_bodyweight": 0,
        "increment_kg": 1.0,
        "notes": "Control eccentric, slight lean forward in scapular plane.",
        "movement_pattern": "lateral_raise",
        "demo_slug": "lateral_raise",
        "wger_primary": [2],
        "wger_secondary": [],
        "stabilizers": ["Side Delts (Lateral Head)", "Core"],
        "tempo": "2-0-1-1",
        "target_rir": "0–1 RIR",
        "metric_type": "weight_reps",
        "load_mode": "per_dumbbell",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Dumbbells beside outer thighs with traps relaxed down",
            "lockout": "Elbows & hands at shoulder height in 20–30° scapular plane",
        },
        "primary_muscles": ["side_delts"],
        "secondary_muscles": ["front_delts"],
        "posture_cues": [
            "Stand tall with a tiny ~10° forward lean and shoulders relaxed DOWN away from your ears.",
            "Keep a slight soft bend in your elbows (don't lock arms stiff).",
            "Raise arms slightly in front of your torso (~20–30° forward of pure sideways — the scapular plane).",
        ],
        "execution_steps": [
            "Hold light dumbbells at your sides with thumbs pointing forward/slightly up.",
            "Exhale and lead the movement with your elbows, raising arms smoothly to shoulder height.",
            "Pause for 1 second at shoulder level without shrugging your neck.",
            "Inhale and take 2 full seconds to lower back down smoothly.",
        ],
        "common_mistakes": [
            "Using weights too heavy and swinging your hips for momentum.",
            "Shrugging your traps up toward your ears.",
            "Twisting thumbs sharply downward ('pouring water'), which can pinch shoulders.",
        ],
        "easy_swap": "Cable Lateral Raise or Light Resistance Band Raise",
        "image_slug": "",
    },
    {
        "name": "Cable Tricep Pushdown",
        "muscle_group": "Arms",
        "equipment": "Cable",
        "is_bodyweight": 0,
        "increment_kg": 2.5,
        "notes": "Pin elbows to sides, full lockout.",
        "movement_pattern": "cable_pushdown",
        "demo_slug": "tricep_pushdown",
        "wger_primary": [5],
        "wger_secondary": [],
        "stabilizers": ["Core", "Lats (Elbow Pin)", "Forearms"],
        "tempo": "2-0-1-1",
        "target_rir": "0–1 RIR",
        "metric_type": "weight_reps",
        "load_mode": "cable_stack",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Forearms just past 90° bend with upper arms glued to ribs",
            "lockout": "Full elbow extension beside thighs with 1s tricep squeeze",
        },
        "primary_muscles": ["triceps"],
        "secondary_muscles": ["forearms", "core"],
        "posture_cues": [
            "Stand tall with chest up and shoulders pulled slightly back.",
            "Pin your upper arms glued to your ribcage — only your forearms should move.",
            "Keep wrists neutral, not bent backward.",
        ],
        "execution_steps": [
            "Grab the rope or straight bar at chest height and brace your abs.",
            "Exhale and push straight down until elbows lock cleanly (spread rope slightly apart at bottom).",
            "Squeeze the back of your arms for 1 second.",
            "Inhale and control the handle back up just past 90° elbow bend without letting elbows drift forward.",
        ],
        "common_mistakes": [
            "Leaning your whole body weight over the bar to press it down.",
            "Letting elbows swing forward and backward like a ski pole.",
            "Cutting the bottom lockout short.",
        ],
        "easy_swap": "Bench Dips or Resistance Band Pushdown",
        "image_slug": "",
    },
    {
        "name": "Pull-Up",
        "muscle_group": "Back",
        "equipment": "Bodyweight",
        "is_bodyweight": 1,
        "increment_kg": 2.5,
        "notes": "Dead hang start, chin clearly over bar.",
        "movement_pattern": "pull_up",
        "demo_slug": "pull_up",
        "wger_primary": [12, 9],
        "wger_secondary": [1, 13, 6],
        "stabilizers": ["Rear Delts", "Lower Traps", "Forearms"],
        "tempo": "3-0-1-1",
        "target_rir": "1–2 RIR",
        "metric_type": "weighted_bw",
        "load_mode": "bodyweight",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Full dead hang with straight elbows and packed shoulders",
            "lockout": "Chin clearly over bar with elbows driven to ribs",
        },
        "primary_muscles": ["lats", "upper_back"],
        "secondary_muscles": ["biceps", "rear_delts", "core", "forearms"],
        "posture_cues": [
            "Grip just outside shoulder width, palms facing away.",
            "Start every rep by pulling shoulder blades DOWN away from your ears before bending elbows.",
            "Keep legs straight or gently crossed with abs braced (no kipping/swinging).",
        ],
        "execution_steps": [
            "Hang fully with straight arms, take a breath, and pull shoulders down.",
            "Exhale and think about driving your elbows DOWN into your back pockets.",
            "Pull until your chin clearly passes over the bar (chest aiming toward bar).",
            "Inhale and lower smoothly for 3 seconds back to a full dead hang.",
        ],
        "common_mistakes": [
            "Doing half-reps and never straightening arms at the bottom.",
            "Craning your chin up while shoulders hunch into your ears.",
            "Swinging legs violently to bounce over the bar.",
        ],
        "easy_swap": "Lat Pulldown or Band-Assisted Pull-Up",
        "image_slug": "",
    },
    {
        "name": "Barbell Row",
        "muscle_group": "Back",
        "equipment": "Barbell",
        "is_bodyweight": 0,
        "increment_kg": 2.5,
        "notes": "Flat torso around 45°, drive elbows back.",
        "movement_pattern": "barbell_row",
        "demo_slug": "barbell_row",
        "wger_primary": [12, 9],
        "wger_secondary": [1, 13, 11],
        "stabilizers": ["Spinal Erectors", "Rear Delts", "Core"],
        "tempo": "2-0-1-1",
        "target_rir": "1–2 RIR",
        "metric_type": "weight_reps",
        "load_mode": "barbell_20kg",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Arms fully extended below shoulders at fixed ~45° torso angle",
            "lockout": "Bar contacts lower ribs/upper belly with blades squeezed",
        },
        "primary_muscles": ["upper_back", "lats"],
        "secondary_muscles": ["rear_delts", "biceps", "lower_back", "hamstrings"],
        "posture_cues": [
            "Hinge at your hips to about a 45° torso angle with a completely FLAT, neutral spine.",
            "Keep knees softly bent and weight balanced over mid-foot.",
            "Look at the floor ~1.5 meters ahead so your neck stays straight with your spine.",
        ],
        "execution_steps": [
            "Grip bar slightly outside knees, brace core tightly, and let arms hang straight.",
            "Exhale and pull the bar smoothly toward your belly button / lower ribs by driving elbows back.",
            "Squeeze your shoulder blades together for 1 second at the top without jerking your torso upright.",
            "Inhale and lower the bar slowly until arms are fully extended again.",
        ],
        "common_mistakes": [
            "Rounding the lower back like a cat under load.",
            "Standing almost upright and using body english to heave the bar.",
            "Pulling purely with biceps instead of squeezing shoulder blades.",
        ],
        "easy_swap": "Lat Pulldown or Chest-Supported Dumbbell Row",
        "image_slug": "",
    },
    {
        "name": "Lat Pulldown",
        "muscle_group": "Back",
        "equipment": "Cable",
        "is_bodyweight": 0,
        "increment_kg": 2.5,
        "notes": "Pull bar to upper chest without swinging.",
        "movement_pattern": "lat_pulldown",
        "demo_slug": "lat_pulldown",
        "wger_primary": [12],
        "wger_secondary": [9, 1, 13],
        "stabilizers": ["Rear Delts", "Lower Traps", "Core"],
        "tempo": "2-1-1-1",
        "target_rir": "1–2 RIR",
        "metric_type": "weight_reps",
        "load_mode": "cable_stack",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Full overhead arm stretch letting shoulder blades elevate cleanly",
            "lockout": "Bar brought smoothly to upper chest/collarbone",
        },
        "primary_muscles": ["lats"],
        "secondary_muscles": ["upper_back", "biceps", "rear_delts"],
        "posture_cues": [
            "Lock thighs snugly under the knee pad.",
            "Sit tall with a slight ~15° lean back and chest lifted.",
            "Keep neck neutral — don't poke chin forward as the bar comes down.",
        ],
        "execution_steps": [
            "Grip bar slightly wider than shoulders and let arms stretch fully overhead.",
            "Pull shoulders down first, then exhale and drive elbows straight down toward your ribs.",
            "Bring the bar smoothly to your upper chest / collarbone and squeeze lats for 1 second.",
            "Inhale and let the bar glide back up with control until you feel a clean lat stretch.",
        ],
        "common_mistakes": [
            "Leaning almost flat horizontal and turning it into a seated row.",
            "Pulling the bar behind the neck (needless shoulder strain).",
            "Letting the stack slam down uncontrolled.",
        ],
        "easy_swap": "Pull-Up or Resistance Band Pulldown",
        "image_slug": "",
    },
    {
        "name": "Face Pull",
        "muscle_group": "Shoulders",
        "equipment": "Cable",
        "is_bodyweight": 0,
        "increment_kg": 2.5,
        "notes": "External rotate at the end, squeeze rear delts.",
        "movement_pattern": "face_pull",
        "demo_slug": "face_pull",
        "wger_primary": [9],
        "wger_secondary": [2, 1],
        "stabilizers": ["Rear Delts", "Rotator Cuff", "Core"],
        "tempo": "2-0-1-2",
        "target_rir": "1–2 RIR",
        "metric_type": "weight_reps",
        "load_mode": "cable_stack",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Arms extended forward at eye-level cable height",
            "lockout": "Hands externally rotated beside ears in 90/90 double-bicep pose",
        },
        "primary_muscles": ["rear_delts", "upper_back"],
        "secondary_muscles": ["side_delts", "biceps"],
        "posture_cues": [
            "Set cable pulley around upper-chest to eye height.",
            "Stand staggered (one foot slightly back) so you don't lean backward.",
            "Keep ribs down and neck long — shoulders stay away from ears.",
        ],
        "execution_steps": [
            "Hold the rope with thumbs pointing back toward you.",
            "Exhale and pull the center of the rope directly toward your forehead/nose while pulling the handles apart.",
            "Rotate forearms back at the finish so your knuckles face behind you (like a double-bicep pose).",
            "Hold 2 seconds squeezing between your shoulder blades, then slowly return.",
        ],
        "common_mistakes": [
            "Going too heavy and leaning your body back to move the stack.",
            "Letting elbows stay higher than hands instead of rotating hands back.",
            "Rushing reps — this is a posture & shoulder-health movement, not an ego lift.",
        ],
        "easy_swap": "Wall Angels or Resistance Band Pull-Apart",
        "image_slug": "",
    },
    {
        "name": "Dumbbell Hammer Curl",
        "muscle_group": "Arms",
        "equipment": "Dumbbell",
        "is_bodyweight": 0,
        "increment_kg": 1.0,
        "notes": "No hip sway, steady tempo.",
        "movement_pattern": "hammer_curl",
        "demo_slug": "hammer_curl",
        "wger_primary": [1, 13],
        "wger_secondary": [],
        "stabilizers": ["Brachioradialis (Forearms)", "Core"],
        "tempo": "3-0-1-1",
        "target_rir": "0–1 RIR",
        "metric_type": "weight_reps",
        "load_mode": "per_dumbbell",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Full elbow extension at sides with neutral palms-in grip",
            "lockout": "Thumbs reach front shoulders with elbows pinned to ribs",
        },
        "primary_muscles": ["biceps", "forearms"],
        "secondary_muscles": ["front_delts"],
        "posture_cues": [
            "Stand tall with abs gently braced and knees unlocked.",
            "Hold dumbbells with neutral 'hammer' grip (palms facing each other).",
            "Keep elbows pinned quietly by your sides.",
        ],
        "execution_steps": [
            "Start with arms fully extended at your sides.",
            "Exhale and curl dumbbells smoothly toward your front shoulders without rocking your torso.",
            "Squeeze forearms and biceps for 1 second at the top.",
            "Inhale and lower smoothly over 3 seconds to full arm extension.",
        ],
        "common_mistakes": [
            "Swinging lower back backward to heave dumbbells up.",
            "Letting elbows drift way forward at the top.",
            "Dropping the weights straight down with gravity.",
        ],
        "easy_swap": "Resistance Band Hammer Curl or Cable Rope Curl",
        "image_slug": "",
    },
    {
        "name": "Barbell Back Squat",
        "muscle_group": "Legs",
        "equipment": "Barbell",
        "is_bodyweight": 0,
        "increment_kg": 2.5,
        "notes": "Break parallel with controlled descent.",
        "movement_pattern": "back_squat",
        "demo_slug": "back_squat",
        "wger_primary": [10, 8],
        "wger_secondary": [11, 6],
        "stabilizers": ["Adductors", "Spinal Erectors"],
        "tempo": "3-0-1-0",
        "target_rir": "1–2 RIR",
        "metric_type": "weight_reps",
        "load_mode": "barbell_20kg",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Hip crease cleanly below top of knee (below parallel), heels flat",
            "lockout": "Tall upright hip & knee lockout stacked over mid-foot",
        },
        "primary_muscles": ["quads", "glutes"],
        "secondary_muscles": ["hamstrings", "core", "lower_back"],
        "posture_cues": [
            "Rest bar comfortably across your upper-back meat (traps), NEVER on your neck bone.",
            "Feet shoulder-width apart, toes turned gently out 15–30°.",
            "Keep chest proud and spine straight/neutral — imagine a straight plumb line from bar down to mid-foot.",
            "Track knees directly over your middle toes (do not let knees cave inward).",
        ],
        "execution_steps": [
            "Take a big breath into your belly and brace your core tightly before bending.",
            "Sit hips back and down together between your knees over a controlled 3s descent.",
            "Descend until your hip crease drops clearly below knee level (keep whole foot glued to floor).",
            "Drive hard through mid-foot/heels and exhale past the hardest midpoint to stand tall.",
        ],
        "common_mistakes": [
            "Heels lifting off the ground (fix: widen stance slightly or elevate heels on small 2.5kg plates).",
            "Knees collapsing inward toward each other on the way up.",
            "Looking straight up at the ceiling (keep gaze slightly downward ~2m ahead).",
        ],
        "easy_swap": "Goblet Squat or Bodyweight Box Squat",
        "image_slug": "",
    },
    {
        "name": "Romanian Deadlift",
        "muscle_group": "Legs",
        "equipment": "Barbell",
        "is_bodyweight": 0,
        "increment_kg": 5.0,
        "notes": "Hinge hips back, feel hamstring stretch.",
        "movement_pattern": "rdl",
        "demo_slug": "rdl",
        "wger_primary": [11, 8],
        "wger_secondary": [9, 12],
        "stabilizers": ["Spinal Erectors", "Forearms"],
        "tempo": "3-1-1-0",
        "target_rir": "1–2 RIR",
        "metric_type": "weight_reps",
        "load_mode": "barbell_20kg",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Bar mid-shin / below knees when hips stop moving back",
            "lockout": "Glutes squeezed tall without hyperextending lower back",
        },
        "primary_muscles": ["hamstrings", "glutes"],
        "secondary_muscles": ["lower_back", "upper_back", "forearms"],
        "posture_cues": [
            "Keep a slight ~15° soft bend in your knees and FREEZE vertical shins throughout.",
            "Spine stays completely flat and neutral from tailbone to head — zero rounding.",
            "Keep lats engaged ('squeeze oranges in your armpits') so the bar stays touching your thighs/shins.",
        ],
        "execution_steps": [
            "Stand tall holding the bar at hip height, inhale and brace your core.",
            "Push your hips straight BACKWARD over 3s (like closing a car door with your butt) while keeping the bar glued to your legs.",
            "Pause 1 second as soon as hips stop traveling back (deep hamstring stretch just below knees).",
            "Exhale and drive hips forward by squeezing glutes to stand tall (don't lean backward at top).",
        ],
        "common_mistakes": [
            "Bending knees more and turning it into a squat.",
            "Letting the bar drift forward away from your legs (loads lower back heavily).",
            "Reaching all the way to the floor by rounding your lower back.",
        ],
        "easy_swap": "Leg Curl or Dumbbell RDL",
        "image_slug": "",
    },
    {
        "name": "Walking Lunge",
        "muscle_group": "Legs",
        "equipment": "Dumbbell",
        "is_bodyweight": 0,
        "increment_kg": 2.0,
        "notes": "Long stride, steady knee tracking — log reps per leg.",
        "movement_pattern": "walking_lunge",
        "demo_slug": "walking_lunge",
        "wger_primary": [10, 8],
        "wger_secondary": [11, 7],
        "stabilizers": ["Adductors", "Core"],
        "tempo": "2-0-1-0",
        "target_rir": "1–2 RIR",
        "metric_type": "weight_reps",
        "load_mode": "per_dumbbell",
        "is_unilateral": 1,
        "rom_landmarks": {
            "stretch": "Back knee hovers 2–3 cm above floor in balanced 90/90 stride",
            "lockout": "Strong push through full front foot into upright hip extension",
        },
        "primary_muscles": ["quads", "glutes"],
        "secondary_muscles": ["hamstrings", "core", "calves"],
        "posture_cues": [
            "Step forward onto 'train tracks' (hip-width apart), NOT a tightrope, so you don't wobble.",
            "Keep torso upright or slightly leaned (~10°) with chest tall.",
            "Front knee tracks smoothly over your front toes; keep front heel planted.",
        ],
        "execution_steps": [
            "Hold dumbbells at your sides and step forward into a comfortable long stride.",
            "Inhale and lower your back knee smoothly until it hovers 2–3 cm above the floor.",
            "Exhale and push strongly through your front foot to stand and step into the next stride.",
        ],
        "common_mistakes": [
            "Taking tiny short steps that push weight onto the front toes.",
            "Slamming the back knee hard into the floor.",
            "Feet lined up directly in front of each other causing balance wobbles.",
        ],
        "easy_swap": "Goblet Squat or Stationary Split Squat",
        "image_slug": "",
    },
    {
        "name": "Leg Curl",
        "muscle_group": "Legs",
        "equipment": "Machine",
        "is_bodyweight": 0,
        "increment_kg": 2.5,
        "notes": "Pause at full squeeze, slow release.",
        "movement_pattern": "leg_curl",
        "demo_slug": "leg_curl",
        "wger_primary": [11],
        "wger_secondary": [7],
        "stabilizers": ["Glutes (Hip Pin)", "Core"],
        "tempo": "3-0-1-1",
        "target_rir": "0–1 RIR",
        "metric_type": "weight_reps",
        "load_mode": "machine_stack",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Controlled knee extension just shy of resting the weight stack",
            "lockout": "Heels curled toward glutes while hips stay glued flat to pad",
        },
        "primary_muscles": ["hamstrings"],
        "secondary_muscles": ["calves"],
        "posture_cues": [
            "Line up your knee joint directly with the machine's pivot dot.",
            "Keep hips pressed flat against the seat/pad — don't pop your butt up.",
            "Grip the side handles firmly to stay locked in place.",
        ],
        "execution_steps": [
            "Adjust ankle pad just above your heels.",
            "Exhale and curl heels smoothly all the way in toward your glutes.",
            "Hold the peak squeeze for 1 full second.",
            "Inhale and extend legs slowly back out over 3 seconds.",
        ],
        "common_mistakes": [
            "Hips lifting off the pad when curling heavy weight.",
            "Using fast jerky kicks instead of smooth hamstring contraction.",
        ],
        "easy_swap": "Romanian Deadlift or Swiss Ball Hamstring Curl",
        "image_slug": "",
    },
    {
        "name": "Standing Calf Raise",
        "muscle_group": "Legs",
        "equipment": "Machine",
        "is_bodyweight": 0,
        "increment_kg": 2.5,
        "notes": "Mandatory 2s stretch at bottom every rep.",
        "movement_pattern": "calf_raise",
        "demo_slug": "calf_raise",
        "wger_primary": [7, 15],
        "wger_secondary": [],
        "stabilizers": ["Foot Intrinsics", "Core"],
        "tempo": "2-2-1-1",
        "target_rir": "0–1 RIR",
        "metric_type": "weight_reps",
        "load_mode": "machine_stack",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Heels dropped maximally below step with mandatory 2s dead pause",
            "lockout": "Full plantarflexion high onto big-toe ball with 1s peak hold",
        },
        "primary_muscles": ["calves"],
        "secondary_muscles": ["core"],
        "posture_cues": [
            "Place balls of your feet securely on the edge of the step.",
            "Keep knees nearly straight (tiny unlock, don't bend knees to bounce).",
            "Keep posture tall with weight even across big and little toes.",
        ],
        "execution_steps": [
            "Drop heels all the way down into a deep stretch and PAUSE 2 full seconds (kills Achilles bounce).",
            "Exhale and press up as high onto your tiptoes as possible.",
            "Hold the top squeeze for 1 second, then lower slowly over 2 seconds back to the stretch.",
        ],
        "common_mistakes": [
            "Bouncing fast up and down (your tendon does all the work instead of the calf muscle).",
            "Rolling outward onto your pinky toes.",
        ],
        "easy_swap": "Single-Leg Bodyweight Calf Raise on a Stair",
        "image_slug": "",
    },
    {
        "name": "Plank",
        "muscle_group": "Core",
        "equipment": "Bodyweight",
        "is_bodyweight": 1,
        "increment_kg": 0.0,
        "notes": "Hold tight — log seconds held.",
        "movement_pattern": "plank",
        "demo_slug": "plank",
        "wger_primary": [6, 14],
        "wger_secondary": [8, 2],
        "stabilizers": ["Transverse Abdominis", "Serratus Anterior", "Quads"],
        "tempo": "Isometric Hold",
        "target_rir": "1–2 RIR",
        "metric_type": "timed_sec",
        "load_mode": "bodyweight",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Rigid ear-shoulder-hip-heel line with slight pelvic tuck",
            "lockout": "End set as soon as hips sag or lumbar spine arches",
        },
        "primary_muscles": ["core"],
        "secondary_muscles": ["glutes", "front_delts", "quads"],
        "posture_cues": [
            "Form a single straight line from ears → shoulders → hips → heels.",
            "Tuck your tailbone slightly under (squeeze glutes) so your lower back stays flat, NOT sagging.",
            "Elbows directly underneath shoulders; look at the floor between your hands.",
        ],
        "execution_steps": [
            "Set forearms on the floor and step feet back hip-width apart.",
            "Pull elbows gently toward your toes mentally (without moving them) to fire up your abs immediately.",
            "Breathe steadily through your nose while holding tension — stop the timer as soon as hips sag.",
        ],
        "common_mistakes": [
            "Letting hips sag toward the floor (creates lower-back ache).",
            "Piking hips way up in an upside-down V shape.",
            "Holding your breath until your face turns red.",
        ],
        "easy_swap": "Incline Plank (forearms on bench) or Dead Bug",
        "image_slug": "",
    },
    {
        "name": "Push-Up",
        "muscle_group": "Chest",
        "equipment": "Bodyweight",
        "is_bodyweight": 1,
        "increment_kg": 0.0,
        "notes": "Full chest-to-floor range of motion.",
        "movement_pattern": "push_up",
        "demo_slug": "push_up",
        "wger_primary": [4],
        "wger_secondary": [5, 2, 3, 6],
        "stabilizers": ["Core / Glutes", "Serratus Anterior"],
        "tempo": "2-1-1-0",
        "target_rir": "1–2 RIR",
        "metric_type": "weighted_bw",
        "load_mode": "bodyweight",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Chest lightly grazes floor while hips stay locked in straight plank",
            "lockout": "Full elbow extension with slight shoulder protraction at top",
        },
        "primary_muscles": ["chest", "triceps"],
        "secondary_muscles": ["front_delts", "core"],
        "posture_cues": [
            "Hands slightly wider than shoulders, fingers spread gripping the floor.",
            "Body forms one rigid plank line — squeeze glutes and abs.",
            "Keep elbows angled ~45° back from shoulders like an arrow, NOT wide like a T.",
        ],
        "execution_steps": [
            "Inhale and lower your entire body together in one piece until your chest lightly grazes the floor.",
            "Pause lightly at the bottom with head neutral (don't poke your chin down).",
            "Exhale and push the floor away strongly until arms lock out smoothly.",
        ],
        "common_mistakes": [
            "Hips sagging before the chest reaches the ground.",
            "Flaring elbows straight out 90°.",
            "Bobbing just the head down for tiny 5cm half-reps.",
        ],
        "easy_swap": "Barbell Bench Press or Incline Push-Up (hands on bench)",
        "image_slug": "",
    },
    {
        "name": "Goblet Squat",
        "muscle_group": "Legs",
        "equipment": "Dumbbell",
        "is_bodyweight": 0,
        "increment_kg": 2.0,
        "notes": "Single DB cupped vertically at sternum — great for express sessions.",
        "movement_pattern": "goblet_squat",
        "demo_slug": "goblet_squat",
        "wger_primary": [10, 8],
        "wger_secondary": [6, 9],
        "stabilizers": ["Adductors", "Upper Back", "Biceps"],
        "tempo": "3-1-1-0",
        "target_rir": "1–2 RIR",
        "metric_type": "weight_reps",
        "load_mode": "single_dumbbell",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Elbows brush inside knees at full below-parallel squat depth",
            "lockout": "Stand tall with chest proud and DB hugged against sternum",
        },
        "primary_muscles": ["quads", "glutes"],
        "secondary_muscles": ["core", "upper_back"],
        "posture_cues": [
            "Cup one dumbbell vertically right against your sternum with elbows tucked down.",
            "Stand shoulder-width with toes angled slightly out.",
            "Keep chest tall and spine straight throughout the squat.",
        ],
        "execution_steps": [
            "Inhale, brace your stomach, and sit down smoothly over 3 seconds between your knees.",
            "Pause 1 second at the bottom while elbows gently brush the inside of your knees.",
            "Exhale and drive smoothly up through flat feet to standing.",
        ],
        "common_mistakes": [
            "Holding the dumbbell far out in front of your chest (tires shoulders and pulls you forward).",
            "Heels peeling off the floor at the bottom.",
        ],
        "easy_swap": "Barbell Back Squat or Bodyweight Box Squat",
        "image_slug": "",
    },
    # 4 Dedicated Desk Posture & Mobility Exercises
    {
        "name": "Chin Tuck",
        "muscle_group": "Posture",
        "equipment": "Bodyweight",
        "is_bodyweight": 1,
        "increment_kg": 0.0,
        "notes": "Fixes tech-neck / forward head posture from screens.",
        "movement_pattern": "posture_chin_tuck",
        "demo_slug": "chin_tuck",
        "wger_primary": [9],
        "wger_secondary": [],
        "stabilizers": ["Deep Neck Flexors", "Upper Cervical Extensors"],
        "tempo": "1-0-1-5",
        "target_rir": "Easy Mobility",
        "metric_type": "weighted_bw",
        "load_mode": "bodyweight",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Neutral eyes-forward start with shoulders relaxed down",
            "lockout": "Horizontal glide stacking ears over shoulders — hold 5s",
        },
        "primary_muscles": ["neck_posture"],
        "secondary_muscles": ["upper_back"],
        "posture_cues": [
            "Sit or stand tall with shoulders dropped away from ears.",
            "Keep eyes level on a point straight ahead — do NOT look down or tilt chin up.",
            "Imagine a string pulling the crown of your head gently toward the ceiling.",
        ],
        "execution_steps": [
            "Place one finger lightly on your chin as a guide.",
            "Glide your chin and head straight BACK horizontally (making a gentle 'double chin') so ears align directly over shoulders.",
            "Hold cleanly for 5 seconds while breathing calmly — feel a soft stretch at the base of your skull.",
            "Relax smoothly and repeat 8–10 slow reps.",
        ],
        "common_mistakes": [
            "Nodding your chin down toward your chest instead of gliding straight back.",
            "Jutting your jaw tightly or shrugging shoulders up.",
        ],
        "easy_swap": "Lying Chin Tuck (back of head resting flat on floor/bed)",
        "image_slug": "",
    },
    {
        "name": "Wall Angels",
        "muscle_group": "Posture",
        "equipment": "Bodyweight",
        "is_bodyweight": 1,
        "increment_kg": 0.0,
        "notes": "Opens rounded shoulders and wakes up lower traps & rotator cuff.",
        "movement_pattern": "posture_wall_angel",
        "demo_slug": "wall_angels",
        "wger_primary": [9],
        "wger_secondary": [2, 3],
        "stabilizers": ["Rear Delts", "Rotator Cuff", "Lower Traps"],
        "tempo": "3-0-3-2",
        "target_rir": "Easy Mobility",
        "metric_type": "weighted_bw",
        "load_mode": "bodyweight",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Goalpost W against wall with head, upper back & low back pinned",
            "lockout": "High Y glide overhead without ribs flaring off wall",
        },
        "primary_muscles": ["upper_back", "rear_delts"],
        "secondary_muscles": ["front_delts", "core"],
        "posture_cues": [
            "Stand with heels 15 cm forward from a wall, knees slightly bent.",
            "Press your lower back gently flat against the wall (no huge arch!), plus upper back and back of head.",
            "Bring elbows and backs of wrists toward the wall in a 'goalpost' W shape.",
        ],
        "execution_steps": [
            "Exhale and keep ribs tucked down so your lower back stays touching the wall.",
            "Slowly slide arms upward along the wall into a wide Y shape, only going as high as you can without your ribs popping forward.",
            "Pause 2 seconds at the top, then pull elbows smoothly back down into a W squeezing between shoulder blades.",
        ],
        "common_mistakes": [
            "Arching the lower back hugely away from the wall just to force hands higher.",
            "Shrugging shoulders up into your ears.",
        ],
        "easy_swap": "Face Pull or Floor Angels (lying flat on back)",
        "image_slug": "",
    },
    {
        "name": "Thoracic Desk Opener",
        "muscle_group": "Posture",
        "equipment": "Bodyweight",
        "is_bodyweight": 1,
        "increment_kg": 0.0,
        "notes": "Undoes hunched mid-back stiffness after long coding/study blocks.",
        "movement_pattern": "posture_thoracic",
        "demo_slug": "thoracic_opener",
        "wger_primary": [12, 9],
        "wger_secondary": [4, 6],
        "stabilizers": ["Thoracic Erectors", "Serratus Anterior"],
        "tempo": "Slow Breath Hold",
        "target_rir": "Easy Mobility",
        "metric_type": "timed_sec",
        "load_mode": "bodyweight",
        "is_unilateral": 0,
        "rom_landmarks": {
            "stretch": "Elbows on desk/bench, chest melts gently down on each exhale",
            "lockout": "Hold 30–45s with braced abs and relaxed neck",
        },
        "primary_muscles": ["upper_back", "lats"],
        "secondary_muscles": ["chest", "core"],
        "posture_cues": [
            "Kneel or stand facing a sturdy desk, chair back, or bench.",
            "Place elbows or hands shoulder-width apart on the surface and step knees/hips back.",
            "Keep neck relaxed between your arms — don't crane your head up.",
        ],
        "execution_steps": [
            "Take a slow breath in, then exhale and gently melt your chest toward the floor.",
            "Feel a smooth opening across your upper back, armpits, and chest — zero sharp pinching.",
            "Hold for 5 slow deep breaths (30–45 seconds), sinking slightly further on each exhale.",
        ],
        "common_mistakes": [
            "Dumping all the bend into your lower back instead of keeping abs lightly braced.",
            "Forcing painful shoulder depth too fast.",
        ],
        "easy_swap": "Seated Chair-Back Extension",
        "image_slug": "",
    },
    {
        "name": "Kneeling Hip Flexor Stretch",
        "muscle_group": "Posture",
        "equipment": "Bodyweight",
        "is_bodyweight": 1,
        "increment_kg": 0.0,
        "notes": "Releases tight sitting hips that tug on the lower back.",
        "movement_pattern": "posture_hip_flexor",
        "demo_slug": "hip_flexor_stretch",
        "wger_primary": [10],
        "wger_secondary": [8, 6],
        "stabilizers": ["Iliopsoas (Hip Flexors)", "Back-Leg Glute", "Core"],
        "tempo": "Static Hold",
        "target_rir": "Easy Mobility",
        "metric_type": "per_side_sec",
        "load_mode": "bodyweight",
        "is_unilateral": 1,
        "rom_landmarks": {
            "stretch": "Back glute squeezed + pelvis tucked under, 3–5 cm forward shift",
            "lockout": "Hold tall 30–45s per side without overarching lower back",
        },
        "primary_muscles": ["hip_flexors"],
        "secondary_muscles": ["glutes", "quads", "core"],
        "posture_cues": [
            "Kneel on a soft mat/folded towel in a 90/90 half-kneeling stance.",
            "Stand torso straight up tall — do NOT lean forward or arch your lower back.",
            "THE SECRET: squeeze the glute of your back kneeling leg and tuck your pelvis gently under first.",
        ],
        "execution_steps": [
            "Keep that back glute squeezed and pelvis tucked under.",
            "Shift your whole body forward just 3–5 cm until you feel a clear stretch right in the front of your back hip.",
            "Optional: raise the arm on your kneeling side overhead and breathe deeply for 30–45 seconds per side.",
        ],
        "common_mistakes": [
            "Lunging way forward with an arched lower back (skips the hip flexor completely).",
            "Forgetting to squeeze the back glute.",
        ],
        "easy_swap": "Standing Split-Stance Hip Flexor Stretch",
        "image_slug": "",
    },
]


def _upgrade_existing_exercises(conn: sqlite3.Connection) -> None:
    """Populate new authentic coaching, Wger & demo_slug fields on existing DBs idempotently."""
    for ex in EXERCISE_LIBRARY:
        row = conn.execute(
            """
            SELECT id, posture_cues_json, demo_slug, image_slug, wger_primary_json,
                   movement_pattern, is_customized
            FROM exercises WHERE name = ?
            """,
            (ex["name"],),
        ).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO exercises (
                    name, muscle_group, equipment, is_bodyweight, increment_kg, notes,
                    movement_pattern, primary_muscles_json, secondary_muscles_json,
                    posture_cues_json, execution_steps_json, common_mistakes_json,
                    easy_swap, image_slug, demo_slug, wger_primary_json, wger_secondary_json,
                    stabilizers_json, tempo, target_rir, metric_type, load_mode,
                    is_unilateral, rom_landmarks_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ex["name"],
                    ex["muscle_group"],
                    ex["equipment"],
                    ex["is_bodyweight"],
                    ex["increment_kg"],
                    ex["notes"],
                    ex["movement_pattern"],
                    json.dumps(ex["primary_muscles"]),
                    json.dumps(ex["secondary_muscles"]),
                    json.dumps(ex["posture_cues"]),
                    json.dumps(ex["execution_steps"]),
                    json.dumps(ex["common_mistakes"]),
                    ex["easy_swap"],
                    "",
                    ex["demo_slug"],
                    json.dumps(ex["wger_primary"]),
                    json.dumps(ex["wger_secondary"]),
                    json.dumps(ex["stabilizers"]),
                    ex["tempo"],
                    ex["target_rir"],
                    ex["metric_type"],
                    ex["load_mode"],
                    ex["is_unilateral"],
                    json.dumps(ex["rom_landmarks"]),
                ),
            )
        elif (
            not (dict(row).get("is_customized"))
            and (
                not row["demo_slug"]
                or row["image_slug"]
                or row["wger_primary_json"] in (None, "", "[]")
            )
        ):
            conn.execute(
                """
                UPDATE exercises
                SET movement_pattern = ?, primary_muscles_json = ?, secondary_muscles_json = ?,
                    posture_cues_json = ?, execution_steps_json = ?, common_mistakes_json = ?,
                    easy_swap = ?, image_slug = '', demo_slug = ?,
                    wger_primary_json = ?, wger_secondary_json = ?, stabilizers_json = ?,
                    tempo = ?, target_rir = ?, metric_type = ?, load_mode = ?,
                    is_unilateral = ?, rom_landmarks_json = ?
                WHERE id = ?
                """,
                (
                    ex["movement_pattern"],
                    json.dumps(ex["primary_muscles"]),
                    json.dumps(ex["secondary_muscles"]),
                    json.dumps(ex["posture_cues"]),
                    json.dumps(ex["execution_steps"]),
                    json.dumps(ex["common_mistakes"]),
                    ex["easy_swap"],
                    ex["demo_slug"],
                    json.dumps(ex["wger_primary"]),
                    json.dumps(ex["wger_secondary"]),
                    json.dumps(ex["stabilizers"]),
                    ex["tempo"],
                    ex["target_rir"],
                    ex["metric_type"],
                    ex["load_mode"],
                    ex["is_unilateral"],
                    json.dumps(ex["rom_landmarks"]),
                    row["id"],
                ),
            )

    # Ensure 5th desk posture template exists
    has_posture_tpl = conn.execute(
        "SELECT id FROM workout_templates WHERE name = '10-Min Desk Posture & Spine Reset'"
    ).fetchone()
    if not has_posture_tpl:
        ex_map = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM exercises").fetchall()}
        posture_names = [
            ("Chin Tuck", 2, 8, 10, 30, "5-second hold each rep"),
            ("Wall Angels", 2, 8, 12, 30, "Slow glide, keep lower back flat"),
            ("Thoracic Desk Opener", 2, 30, 45, 30, "Log seconds held"),
            ("Kneeling Hip Flexor Stretch", 2, 30, 45, 30, "Seconds per side — squeeze back glute"),
            ("Face Pull", 2, 12, 15, 45, "Optional cable or band finish"),
        ]
        items = [
            {"exercise_id": ex_map[n], "target_sets": ts, "rep_min": rmin, "rep_max": rmax, "rest_sec": rs, "note": nt}
            for n, ts, rmin, rmax, rs, nt in posture_names
            if n in ex_map
        ]
        if items:
            conn.execute(
                """
                INSERT INTO workout_templates (name, day_hint, focus, est_minutes, exercises_json, is_demo)
                VALUES (?, ?, ?, ?, ?, 1)
                """,
                (
                    "10-Min Desk Posture & Spine Reset",
                    "Daily / Desk Break",
                    "Undo screen hunch, neck tension & tight hips",
                    10,
                    json.dumps(items),
                ),
            )


def _seed_workouts(conn: sqlite3.Connection) -> None:
    ex_map: dict[str, int] = {}
    for ex in EXERCISE_LIBRARY:
        conn.execute(
            """
            INSERT OR IGNORE INTO exercises (
                name, muscle_group, equipment, is_bodyweight, increment_kg, notes,
                movement_pattern, primary_muscles_json, secondary_muscles_json,
                posture_cues_json, execution_steps_json, common_mistakes_json,
                easy_swap, image_slug, demo_slug, wger_primary_json, wger_secondary_json,
                stabilizers_json, tempo, target_rir, metric_type, load_mode,
                is_unilateral, rom_landmarks_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ex["name"],
                ex["muscle_group"],
                ex["equipment"],
                ex["is_bodyweight"],
                ex["increment_kg"],
                ex["notes"],
                ex["movement_pattern"],
                json.dumps(ex["primary_muscles"]),
                json.dumps(ex["secondary_muscles"]),
                json.dumps(ex["posture_cues"]),
                json.dumps(ex["execution_steps"]),
                json.dumps(ex["common_mistakes"]),
                ex["easy_swap"],
                "",
                ex["demo_slug"],
                json.dumps(ex["wger_primary"]),
                json.dumps(ex["wger_secondary"]),
                json.dumps(ex["stabilizers"]),
                ex["tempo"],
                ex["target_rir"],
                ex["metric_type"],
                ex["load_mode"],
                ex["is_unilateral"],
                json.dumps(ex["rom_landmarks"]),
            ),
        )
        row = conn.execute("SELECT id FROM exercises WHERE name = ?", (ex["name"],)).fetchone()
        ex_map[ex["name"]] = row["id"]

    templates = [
        {
            "name": "Push Day (Chest, Shoulders, Triceps)",
            "day_hint": "Mon / Thu",
            "focus": "Pressing strength + side delts",
            "est_minutes": 50,
            "exercises": [
                {"exercise_id": ex_map["Barbell Bench Press"], "target_sets": 3, "rep_min": 6, "rep_max": 8, "rest_sec": 150, "note": "Main compound"},
                {"exercise_id": ex_map["Incline Dumbbell Press"], "target_sets": 3, "rep_min": 8, "rep_max": 12, "rest_sec": 120, "note": ""},
                {"exercise_id": ex_map["Overhead Press"], "target_sets": 3, "rep_min": 6, "rep_max": 10, "rest_sec": 120, "note": ""},
                {"exercise_id": ex_map["Lateral Raise"], "target_sets": 3, "rep_min": 12, "rep_max": 15, "rest_sec": 75, "note": "Strict form"},
                {"exercise_id": ex_map["Cable Tricep Pushdown"], "target_sets": 3, "rep_min": 10, "rep_max": 14, "rest_sec": 75, "note": ""},
            ],
        },
        {
            "name": "Pull Day (Back, Rear Delts, Biceps)",
            "day_hint": "Tue / Fri",
            "focus": "Vertical & horizontal pulling",
            "est_minutes": 50,
            "exercises": [
                {"exercise_id": ex_map["Pull-Up"], "target_sets": 3, "rep_min": 6, "rep_max": 10, "rest_sec": 150, "note": "Use band or add belt if needed"},
                {"exercise_id": ex_map["Barbell Row"], "target_sets": 3, "rep_min": 8, "rep_max": 10, "rest_sec": 120, "note": ""},
                {"exercise_id": ex_map["Lat Pulldown"], "target_sets": 3, "rep_min": 10, "rep_max": 12, "rest_sec": 90, "note": ""},
                {"exercise_id": ex_map["Face Pull"], "target_sets": 3, "rep_min": 12, "rep_max": 15, "rest_sec": 60, "note": "Great for desk posture"},
                {"exercise_id": ex_map["Dumbbell Hammer Curl"], "target_sets": 3, "rep_min": 10, "rep_max": 14, "rest_sec": 75, "note": ""},
            ],
        },
        {
            "name": "Legs & Core",
            "day_hint": "Sat",
            "focus": "Quads, hamstrings, stability",
            "est_minutes": 55,
            "exercises": [
                {"exercise_id": ex_map["Barbell Back Squat"], "target_sets": 3, "rep_min": 5, "rep_max": 8, "rest_sec": 180, "note": "Controlled depth"},
                {"exercise_id": ex_map["Romanian Deadlift"], "target_sets": 3, "rep_min": 8, "rep_max": 10, "rest_sec": 150, "note": ""},
                {"exercise_id": ex_map["Walking Lunge"], "target_sets": 2, "rep_min": 10, "rep_max": 12, "rest_sec": 90, "note": "Per leg"},
                {"exercise_id": ex_map["Leg Curl"], "target_sets": 3, "rep_min": 10, "rep_max": 14, "rest_sec": 75, "note": ""},
                {"exercise_id": ex_map["Standing Calf Raise"], "target_sets": 3, "rep_min": 12, "rep_max": 15, "rest_sec": 60, "note": ""},
            ],
        },
        {
            "name": "30-Min Express Full Body",
            "day_hint": "Busy days",
            "focus": "Minimum effective dose when time is tight",
            "est_minutes": 30,
            "exercises": [
                {"exercise_id": ex_map["Goblet Squat"], "target_sets": 3, "rep_min": 10, "rep_max": 12, "rest_sec": 90, "note": ""},
                {"exercise_id": ex_map["Push-Up"], "target_sets": 3, "rep_min": 10, "rep_max": 20, "rest_sec": 75, "note": ""},
                {"exercise_id": ex_map["Barbell Row"], "target_sets": 3, "rep_min": 8, "rep_max": 12, "rest_sec": 90, "note": ""},
                {"exercise_id": ex_map["Face Pull"], "target_sets": 2, "rep_min": 12, "rep_max": 15, "rest_sec": 60, "note": ""},
            ],
        },
        {
            "name": "10-Min Desk Posture & Spine Reset",
            "day_hint": "Daily / Desk Break",
            "focus": "Undo screen hunch, neck tension & tight hips",
            "est_minutes": 10,
            "exercises": [
                {"exercise_id": ex_map["Chin Tuck"], "target_sets": 2, "rep_min": 8, "rep_max": 10, "rest_sec": 30, "note": "5-second hold each rep"},
                {"exercise_id": ex_map["Wall Angels"], "target_sets": 2, "rep_min": 8, "rep_max": 12, "rest_sec": 30, "note": "Slow glide, keep lower back flat"},
                {"exercise_id": ex_map["Thoracic Desk Opener"], "target_sets": 2, "rep_min": 30, "rep_max": 45, "rest_sec": 30, "note": "Log seconds held"},
                {"exercise_id": ex_map["Kneeling Hip Flexor Stretch"], "target_sets": 2, "rep_min": 30, "rep_max": 45, "rest_sec": 30, "note": "Seconds per side — squeeze back glute"},
                {"exercise_id": ex_map["Face Pull"], "target_sets": 2, "rep_min": 12, "rep_max": 15, "rest_sec": 45, "note": "Optional cable or band finish"},
            ],
        },
    ]

    tpl_ids: list[int] = []
    for t in templates:
        cur = conn.execute(
            """
            INSERT INTO workout_templates (name, day_hint, focus, est_minutes, exercises_json, is_demo)
            VALUES (?, ?, ?, ?, ?, 1)
            """,
            (t["name"], t["day_hint"], t["focus"], t["est_minutes"], json.dumps(t["exercises"])),
        )
        tpl_ids.append(cur.lastrowid)

    today = date.today()
    demo_sessions = [
        (
            tpl_ids[0],
            "Push Day (Demo)",
            (today - timedelta(days=10)).isoformat(),
            48,
            "Felt solid, elbows happy.",
            [
                ("Barbell Bench Press", [(60, 8), (60, 8), (60, 7)]),
                ("Incline Dumbbell Press", [(20, 10), (20, 10), (20, 9)]),
                ("Overhead Press", [(35, 8), (35, 8), (35, 7)]),
                ("Lateral Raise", [(8, 14), (8, 13), (8, 12)]),
                ("Cable Tricep Pushdown", [(22.5, 12), (22.5, 12), (22.5, 11)]),
            ],
        ),
        (
            tpl_ids[1],
            "Pull Day (Demo)",
            (today - timedelta(days=7)).isoformat(),
            47,
            "Good lat pump.",
            [
                ("Pull-Up", [(0, 8), (0, 7), (0, 6)]),
                ("Barbell Row", [(55, 10), (55, 10), (55, 10)]),
                ("Lat Pulldown", [(50, 11), (50, 10), (50, 10)]),
                ("Face Pull", [(17.5, 15), (17.5, 15), (17.5, 14)]),
                ("Dumbbell Hammer Curl", [(12, 12), (12, 12), (12, 11)]),
            ],
        ),
        (
            tpl_ids[0],
            "Push Day (Demo)",
            (today - timedelta(days=3)).isoformat(),
            51,
            "Hit all 3x8 on bench — ready to move up!",
            [
                ("Barbell Bench Press", [(60, 8), (60, 8), (60, 8)]),
                ("Incline Dumbbell Press", [(20, 11), (20, 11), (20, 10)]),
                ("Overhead Press", [(37.5, 7), (37.5, 7), (37.5, 6)]),
                ("Lateral Raise", [(8, 15), (8, 15), (8, 14)]),
                ("Cable Tricep Pushdown", [(25, 12), (25, 11), (25, 10)]),
            ],
        ),
        (
            tpl_ids[2],
            "Legs & Core (Demo)",
            (today - timedelta(days=1)).isoformat(),
            54,
            "Squats felt deep and smooth.",
            [
                ("Barbell Back Squat", [(80, 7), (80, 7), (80, 6)]),
                ("Romanian Deadlift", [(70, 9), (70, 9), (70, 8)]),
                ("Walking Lunge", [(14, 12), (14, 11)]),
                ("Leg Curl", [(40, 12), (40, 12), (40, 11)]),
                ("Standing Calf Raise", [(45, 15), (45, 15), (45, 15)]),
            ],
        ),
    ]

    for tpl_id, s_name, s_date, dur, note, blocks in demo_sessions:
        cur = conn.execute(
            """
            INSERT INTO workout_sessions (template_id, name, session_date, duration_min, notes, is_demo)
            VALUES (?, ?, ?, ?, ?, 1)
            """,
            (tpl_id, s_name, s_date, dur, note),
        )
        sid = cur.lastrowid
        for ex_name, sets in blocks:
            eid = ex_map[ex_name]
            for idx, (w, r) in enumerate(sets, start=1):
                conn.execute(
                    """
                    INSERT INTO workout_sets (session_id, exercise_id, set_order, set_type, weight_kg, reps, done)
                    VALUES (?, ?, ?, 'working', ?, ?, 1)
                    """,
                    (sid, eid, idx, w, r),
                )


def serialize_recipe(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    return {
        "id": d["id"],
        "title": d["title"],
        "description": d.get("description") or "",
        "effort": d["effort"],
        "prep_min": d["prep_min"],
        "cook_min": d["cook_min"],
        "total_min": (d.get("prep_min") or 0) + (d.get("cook_min") or 0),
        "servings": d["servings"],
        "protein_g": d.get("protein_g"),
        "kcal": d.get("kcal"),
        "carbs_g": d.get("carbs_g"),
        "fat_g": d.get("fat_g"),
        "tags": _safe_json_loads(d.get("tags_json"), []),
        "ingredients": _safe_json_loads(d.get("ingredients_json"), []),
        "steps": _safe_json_loads(d.get("steps_json"), []),
        "notes": d.get("notes") or "",
        "is_demo": bool(d.get("is_demo")),
    }


def default_muscles_for_group(group: str) -> tuple[list[str], list[str]]:
    g = (group or "").lower()
    mapping = {
        "chest": (["chest"], ["front_delts", "triceps"]),
        "back": (["lats", "upper_back"], ["biceps", "rear_delts"]),
        "shoulders": (["front_delts", "side_delts"], ["triceps", "upper_back"]),
        "legs": (["quads", "glutes"], ["hamstrings", "calves"]),
        "arms": (["biceps", "triceps"], ["forearms"]),
        "core": (["core"], ["glutes"]),
        "posture": (["upper_back", "neck_posture"], ["rear_delts"]),
    }
    return mapping.get(g, (["core"], []))


def default_wger_for_group(group: str) -> tuple[list[int], list[int]]:
    g = (group or "").lower()
    mapping = {
        "chest": ([4], [2, 5]),
        "back": ([12, 9], [1, 13]),
        "shoulders": ([2], [5, 9]),
        "legs": ([10, 8], [11, 7]),
        "arms": ([1, 5], [13]),
        "core": ([6, 14], [8]),
        "posture": ([9], [2, 3]),
    }
    return mapping.get(g, ([6], []))


def serialize_exercise(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    prim = _safe_json_loads(d.get("primary_muscles_json"), [])
    sec = _safe_json_loads(d.get("secondary_muscles_json"), [])
    if not isinstance(prim, list):
        prim = []
    if not isinstance(sec, list):
        sec = []
    if not prim:
        prim, sec = default_muscles_for_group(d.get("muscle_group", ""))
    wger_prim = _safe_json_loads(d.get("wger_primary_json"), [])
    wger_sec = _safe_json_loads(d.get("wger_secondary_json"), [])
    if not isinstance(wger_prim, list):
        wger_prim = []
    if not isinstance(wger_sec, list):
        wger_sec = []
    if not wger_prim and not wger_sec:
        wger_prim, wger_sec = default_wger_for_group(d.get("muscle_group", ""))
    rom = _safe_json_loads(d.get("rom_landmarks_json"), {})
    if not isinstance(rom, dict):
        rom = {}
    posture_cues = _safe_json_loads(d.get("posture_cues_json"), [])
    execution_steps = _safe_json_loads(d.get("execution_steps_json"), [])
    common_mistakes = _safe_json_loads(d.get("common_mistakes_json"), [])
    stabilizers = _safe_json_loads(d.get("stabilizers_json"), [])
    safe_wp: list[int] = []
    for x in wger_prim:
        try:
            safe_wp.append(int(x))
        except (TypeError, ValueError):
            pass
    safe_ws: list[int] = []
    for x in wger_sec:
        try:
            safe_ws.append(int(x))
        except (TypeError, ValueError):
            pass
    return {
        "id": d["id"],
        "name": d["name"],
        "muscle_group": d["muscle_group"],
        "equipment": d.get("equipment") or "Bodyweight",
        "is_bodyweight": bool(d.get("is_bodyweight")),
        "increment_kg": float(d.get("increment_kg") or 0.0),
        "notes": d.get("notes") or "",
        "movement_pattern": d.get("movement_pattern") or "general",
        "primary_muscles": prim,
        "secondary_muscles": sec,
        "posture_cues": posture_cues if isinstance(posture_cues, list) else [],
        "execution_steps": execution_steps if isinstance(execution_steps, list) else [],
        "common_mistakes": common_mistakes if isinstance(common_mistakes, list) else [],
        "easy_swap": d.get("easy_swap") or "",
        "image_slug": d.get("image_slug") or "",
        "demo_slug": d.get("demo_slug") or "",
        "wger_primary": safe_wp,
        "wger_secondary": safe_ws,
        "stabilizers": stabilizers if isinstance(stabilizers, list) else [],
        "tempo": d.get("tempo") or "2-0-1-0",
        "target_rir": d.get("target_rir") or "1–2 RIR",
        "metric_type": d.get("metric_type") or "weight_reps",
        "load_mode": d.get("load_mode") or "barbell_20kg",
        "is_unilateral": bool(d.get("is_unilateral")),
        "rom_landmarks": rom,
        "custom_media": d.get("custom_media") or "",
        "is_customized": bool(d.get("is_customized")),
    }


def serialize_template(row: sqlite3.Row, ex_by_id: dict[int, dict[str, Any]]) -> dict[str, Any]:
    raw_items = _safe_json_loads(row["exercises_json"], [])
    if not isinstance(raw_items, list):
        raw_items = []
    enriched = []
    for item in raw_items:
        eid = item.get("exercise_id")
        ex = ex_by_id.get(eid)
        if not ex:
            continue
        enriched.append(
            {
                **item,
                "exercise_name": ex["name"],
                "muscle_group": ex["muscle_group"],
                "equipment": ex["equipment"],
                "is_bodyweight": bool(ex["is_bodyweight"]),
                "increment_kg": ex["increment_kg"],
                "movement_pattern": ex.get("movement_pattern", "general"),
                "primary_muscles": ex.get("primary_muscles", []),
                "secondary_muscles": ex.get("secondary_muscles", []),
                "posture_cues": ex.get("posture_cues", []),
                "execution_steps": ex.get("execution_steps", []),
                "common_mistakes": ex.get("common_mistakes", []),
                "easy_swap": ex.get("easy_swap", ""),
                "image_slug": ex.get("image_slug", ""),
                "demo_slug": ex.get("demo_slug", ""),
                "wger_primary": ex.get("wger_primary", []),
                "wger_secondary": ex.get("wger_secondary", []),
                "stabilizers": ex.get("stabilizers", []),
                "tempo": ex.get("tempo", "2-0-1-0"),
                "target_rir": ex.get("target_rir", "1–2 RIR"),
                "metric_type": ex.get("metric_type", "weight_reps"),
                "load_mode": ex.get("load_mode", "barbell_20kg"),
                "is_unilateral": bool(ex.get("is_unilateral")),
                "rom_landmarks": ex.get("rom_landmarks", {}),
                "custom_media": ex.get("custom_media", ""),
            }
        )
    return {
        "id": row["id"],
        "name": row["name"],
        "day_hint": row["day_hint"] or "",
        "focus": row["focus"] or "",
        "est_minutes": row["est_minutes"],
        "exercises": enriched,
        "is_demo": bool(row["is_demo"]),
    }


def normalize_ingredient_list(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned = []
    for ing in items or []:
        name = str(ing.get("name", "")).strip()
        if not name:
            continue
        try:
            qty = float(ing.get("qty") or 0)
        except (TypeError, ValueError):
            qty = 0.0
        unit = str(ing.get("unit") or "").strip()
        aisle = guess_aisle(name, ing.get("aisle"))
        cleaned.append(
            {
                "name": name,
                "qty": qty,
                "unit": unit,
                "aisle": aisle,
                "optional": bool(ing.get("optional")),
            }
        )
    return cleaned
