"""HTTP server and REST API for Daily Fuel & Iron (zero external dependencies)."""

from __future__ import annotations

import base64
import binascii
import csv
import io
import json
import mimetypes
import re
import secrets
import sqlite3
import sys
import traceback
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
CUSTOM_MEDIA_DIR = STATIC_DIR / "img" / "custom"
MAX_MEDIA_BYTES = 5 * 1024 * 1024  # 5 MB decoded
MAX_JSON_BODY_BYTES = 10 * 1024 * 1024  # 10 MB safety cap (fits 5 MB base64)
ALLOWED_MEDIA_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
ALLOWED_MEDIA_MIMES = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
}
sys.path.insert(0, str(BASE_DIR))

from app_db import (
    DEFAULT_DB_PATH,
    default_muscles_for_group,
    default_wger_for_group,
    get_conn,
    init_db,
    normalize_ingredient_list,
    serialize_exercise,
    serialize_recipe,
    serialize_template,
)
from logic import (
    AISLE_ORDER,
    auto_fill_week,
    build_grocery_list,
    current_week_start,
    detect_deload_signals,
    estimate_e1rm,
    guess_aisle,
    match_recipes_to_pantry,
    normalize_name,
    suggest_progression,
)

VALID_METRIC_TYPES = ("weight_reps", "weighted_bw", "timed_sec", "per_side_sec")
VALID_LOAD_MODES = (
    "barbell_20kg",
    "per_dumbbell",
    "single_dumbbell",
    "cable_stack",
    "machine_stack",
    "bodyweight",
)


def _parse_optional_macro(val: Any, allow_zero: bool = False) -> int | None:
    if val in (None, ""):
        return None
    iv = int(val)
    if allow_zero:
        return iv if iv >= 0 else None
    return iv if iv > 0 else None


def _compute_day_macros(recipes_for_day: list[dict[str, Any]]) -> dict[str, int]:
    totals = {"kcal": 0, "protein_g": 0, "carbs_g": 0, "fat_g": 0}
    for rec in recipes_for_day:
        if not rec:
            continue
        for k in totals:
            v = rec.get(k)
            if v is not None:
                totals[k] += int(v)
    return totals


def _detect_image_magic(raw: bytes) -> str | None:
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    return None


def _remove_custom_media_file(rel_path: str | None) -> None:
    if not rel_path:
        return
    try:
        candidate = (STATIC_DIR / rel_path.lstrip("/")).resolve()
        custom_root = CUSTOM_MEDIA_DIR.resolve()
        if candidate.is_relative_to(custom_root) and candidate.is_file():
            candidate.unlink()
    except OSError:
        pass


_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_CUSTOM_MEDIA_RE = re.compile(r"^img/custom/[A-Za-z0-9._-]+$")


def _csv_safe(val: Any) -> Any:
    if isinstance(val, str) and val.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + val
    return val


def _validate_custom_media(val: Any) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    if ".." in s or not _CUSTOM_MEDIA_RE.fullmatch(s):
        raise ValueError(f"Invalid custom_media path: {s}")
    return s


def _validate_iso_date(val: Any, label: str = "date") -> str:
    s = str(val or "").strip()
    if not s:
        raise ValueError(f"Missing required {label}")
    try:
        date.fromisoformat(s)
    except ValueError as exc:
        raise ValueError(f"Invalid {label}: expected YYYY-MM-DD, got '{s}'") from exc
    return s


def _validate_workout_set_values(weight_raw: Any, reps_raw: Any, rpe_raw: Any) -> tuple[float, int, float | None]:
    weight = float(weight_raw or 0)
    reps = int(reps_raw or 0)
    if weight < 0:
        raise ValueError("weight_kg cannot be negative")
    if reps < 0:
        raise ValueError("reps cannot be negative")
    rpe_val: float | None = None
    if rpe_raw not in (None, ""):
        rpe_val = float(rpe_raw)
        if not (0.0 <= rpe_val <= 10.0):
            raise ValueError("rpe must be between 0 and 10")
    return weight, reps, rpe_val


def _host_without_port(host_header: str) -> str:
    h = (host_header or "").strip().lower()
    if not h:
        return ""
    if h.startswith("["):
        end = h.find("]")
        return h[1:end] if end != -1 else h
    return h.split(":", 1)[0]


def _pick_json_field(obj: dict[str, Any], primary_key: str, fallback_key: str, default: Any) -> str:
    val = obj[primary_key] if obj.get(primary_key) is not None else obj.get(fallback_key)
    return _to_json_str(val, default)


def _create_sqlite_backup(db_path: Path, prefix: str = "app", keep: int = 12) -> dict[str, Any]:
    backup_dir = db_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = backup_dir / f"{prefix}-{ts}.db"
    counter = 1
    while dest.exists():
        dest = backup_dir / f"{prefix}-{ts}-{counter}.db"
        counter += 1
    src_conn = sqlite3.connect(str(db_path))
    dst_conn = sqlite3.connect(str(dest))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    # Prune oldest snapshots beyond `keep`
    snaps = sorted(backup_dir.glob(f"{prefix}-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in snaps[keep:]:
        try:
            old.unlink()
        except OSError:
            pass
    return {
        "filename": dest.name,
        "size_kb": round(dest.stat().st_size / 1024, 1),
        "created_at": datetime.fromtimestamp(dest.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
    }


def _list_sqlite_backups(db_path: Path, prefix: str = "app") -> list[dict[str, Any]]:
    backup_dir = db_path.parent / "backups"
    if not backup_dir.is_dir():
        return []
    snaps = sorted(backup_dir.glob(f"{prefix}-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [
        {
            "filename": p.name,
            "size_kb": round(p.stat().st_size / 1024, 1),
            "created_at": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        }
        for p in snaps
    ]


ALLOWED_SETTINGS_KEYS = {
    "unit",
    "theme",
    "training_days",
    "default_servings",
    "hide_pantry_in_grocery",
    "show_macros",
    "water_date",
    "water_glasses",
    "posture_resets_today",
}


def _to_json_str(value: Any, fallback: Any) -> str:
    if isinstance(value, str):
        # Validate JSON string parses cleanly
        json.loads(value)
        return value
    if value is None:
        return json.dumps(fallback)
    return json.dumps(value)


def _setting_value_to_str(val: Any) -> str:
    if isinstance(val, (list, dict)):
        return json.dumps(val)
    if val is True:
        return "true"
    if val is False:
        return "false"
    return str(val)


def _remap_grocery_check_key(item_key: str, manual_id_map: dict[int, int]) -> str:
    if ":manual:" in item_key:
        prefix, raw_id = item_key.rsplit(":manual:", 1)
        if raw_id.isdigit():
            old_id = int(raw_id)
            if old_id in manual_id_map:
                return f"{prefix}:manual:{manual_id_map[old_id]}"
    return item_key


def _import_backup_data(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict) or payload.get("app") != "daily-fuel-and-iron":
        raise ValueError("Invalid backup file: expected app='daily-fuel-and-iron'")

    mode = str(payload.get("mode") or "merge").strip().lower()
    if mode not in ("merge", "replace"):
        raise ValueError("Invalid import mode: expected 'merge' or 'replace'")

    collection_keys = (
        "recipes",
        "pantry_items",
        "meal_plan",
        "grocery_manual",
        "grocery_checks",
        "exercises",
        "workout_templates",
        "workout_sessions",
        "workout_sets",
    )
    collections: dict[str, list[dict[str, Any]]] = {}
    for key in collection_keys:
        raw = payload.get(key)
        if raw is None:
            collections[key] = []
            continue
        if not isinstance(raw, list):
            raise ValueError(f"Invalid backup field '{key}': expected a list")
        if not all(isinstance(item, dict) for item in raw):
            raise ValueError(f"Invalid backup field '{key}': every entry must be an object")
        collections[key] = raw

    settings_raw = payload.get("settings")
    if settings_raw is not None and not isinstance(settings_raw, dict):
        raise ValueError("Invalid backup field 'settings': expected an object")

    # Pre-validate required fields before any mutating SQL (especially for replace mode)
    for r in collections["recipes"]:
        if not str(r.get("title", "")).strip():
            raise ValueError("Recipe entry missing required 'title'")
    for p in collections["pantry_items"]:
        if not str(p.get("name", "")).strip():
            raise ValueError("Pantry entry missing required 'name'")
    for ex in collections["exercises"]:
        if not str(ex.get("name", "")).strip():
            raise ValueError("Exercise entry missing required 'name'")
        if not str(ex.get("muscle_group", "")).strip():
            raise ValueError(f"Exercise '{ex.get('name')}' missing required 'muscle_group'")
        _validate_custom_media(ex.get("custom_media"))
        mt = str(ex.get("metric_type") or "weight_reps").strip()
        if mt not in VALID_METRIC_TYPES:
            raise ValueError(f"Exercise '{ex.get('name')}' has invalid metric_type '{mt}'")
        lm = str(ex.get("load_mode") or "barbell_20kg").strip()
        if lm not in VALID_LOAD_MODES:
            raise ValueError(f"Exercise '{ex.get('name')}' has invalid load_mode '{lm}'")
    for mp in collections["meal_plan"]:
        _validate_iso_date(mp.get("plan_date"), "meal_plan.plan_date")
    for gm in collections["grocery_manual"]:
        if not str(gm.get("name", "")).strip():
            raise ValueError("Manual grocery entry missing required 'name'")
    for gc in collections["grocery_checks"]:
        if not str(gc.get("item_key", "")).strip():
            raise ValueError("Grocery check entry missing required 'item_key'")
    for tpl in collections["workout_templates"]:
        if not str(tpl.get("name", "")).strip():
            raise ValueError("Workout template entry missing required 'name'")
    for ws in collections["workout_sessions"]:
        if not str(ws.get("name", "")).strip():
            raise ValueError("Workout session entry missing required 'name'")
        _validate_iso_date(ws.get("session_date"), "workout_session.session_date")
    for st in collections["workout_sets"]:
        _validate_workout_set_values(st.get("weight_kg"), st.get("reps"), st.get("rpe"))

    imported = {k: 0 for k in collection_keys}
    skipped = {k: 0 for k in collection_keys}

    def _safe_int_id(val: Any) -> int | None:
        if isinstance(val, bool) or val is None:
            return None
        try:
            iv = int(val)
            return iv if iv > 0 else None
        except (TypeError, ValueError):
            return None

    recipe_id_map: dict[int, int] = {}
    exercise_id_map: dict[int, int] = {}
    manual_id_map: dict[int, int] = {}
    template_id_map: dict[int, int] = {}
    session_id_map: dict[int, int] = {}
    new_session_old_ids: set[int] = set()
    new_session_new_ids: set[int] = set()

    if mode == "replace":
        # Atomic wipe + restore inside caller's SQLite transaction (rolls back on any error)
        conn.execute("DELETE FROM workout_sets")
        conn.execute("DELETE FROM workout_sessions")
        conn.execute("DELETE FROM workout_templates")
        conn.execute("DELETE FROM grocery_checks")
        conn.execute("DELETE FROM grocery_manual")
        conn.execute("DELETE FROM meal_plan")
        conn.execute("DELETE FROM pantry_items")
        conn.execute("DELETE FROM recipes")
        conn.execute("DELETE FROM exercises")
        if settings_raw is not None:
            conn.execute("DELETE FROM settings")
            for k, v in settings_raw.items():
                if k in ALLOWED_SETTINGS_KEYS:
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (k, _setting_value_to_str(v)),
                    )

        for r in collections["recipes"]:
            old_id = _safe_int_id(r.get("id"))
            title = str(r["title"]).strip()
            tags_json = _pick_json_field(r, "tags", "tags_json", [])
            ings_json = _pick_json_field(r, "ingredients", "ingredients_json", [])
            steps_json = _pick_json_field(r, "steps", "steps_json", [])
            effort = str(r.get("effort") or "normal").strip() or "normal"
            prep_min = max(0, int(r.get("prep_min") or 0))
            cook_min = max(0, int(r.get("cook_min") or 0))
            if old_id is not None:
                cur = conn.execute(
                    """
                    INSERT INTO recipes (id, title, description, effort, prep_min, cook_min, servings,
                                         protein_g, kcal, carbs_g, fat_g, tags_json, ingredients_json,
                                         steps_json, notes, is_demo)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        old_id, title, str(r.get("description") or "").strip(), effort,
                        prep_min, cook_min, max(1, int(r.get("servings") or 2)),
                        _parse_optional_macro(r.get("protein_g")),
                        _parse_optional_macro(r.get("kcal")),
                        _parse_optional_macro(r.get("carbs_g"), allow_zero=True),
                        _parse_optional_macro(r.get("fat_g"), allow_zero=True),
                        tags_json, ings_json, steps_json, str(r.get("notes") or "").strip(),
                        int(bool(r.get("is_demo"))),
                    ),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO recipes (title, description, effort, prep_min, cook_min, servings,
                                         protein_g, kcal, carbs_g, fat_g, tags_json, ingredients_json,
                                         steps_json, notes, is_demo)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        title, str(r.get("description") or "").strip(), effort,
                        prep_min, cook_min, max(1, int(r.get("servings") or 2)),
                        _parse_optional_macro(r.get("protein_g")),
                        _parse_optional_macro(r.get("kcal")),
                        _parse_optional_macro(r.get("carbs_g"), allow_zero=True),
                        _parse_optional_macro(r.get("fat_g"), allow_zero=True),
                        tags_json, ings_json, steps_json, str(r.get("notes") or "").strip(),
                        int(bool(r.get("is_demo"))),
                    ),
                )
            if old_id is not None:
                recipe_id_map[old_id] = cur.lastrowid
            imported["recipes"] += 1

        for p in collections["pantry_items"]:
            old_id = _safe_int_id(p.get("id"))
            name = str(p["name"]).strip()
            norm = normalize_name(str(p.get("norm_name") or name))
            aisle = str(p.get("aisle") or guess_aisle(name)).strip() or "Pantry & Dry Goods"
            in_stock = int(bool(p.get("in_stock", 1)))
            is_staple = int(bool(p.get("is_staple", 1)))
            if old_id is not None:
                conn.execute(
                    """
                    INSERT INTO pantry_items (id, name, norm_name, aisle, in_stock, is_staple)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (old_id, name, norm, aisle, in_stock, is_staple),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO pantry_items (name, norm_name, aisle, in_stock, is_staple)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (name, norm, aisle, in_stock, is_staple),
                )
            imported["pantry_items"] += 1

        for ex in collections["exercises"]:
            old_id = _safe_int_id(ex.get("id"))
            name = str(ex["name"]).strip()
            group = str(ex["muscle_group"]).strip()
            prim_def, sec_def = default_muscles_for_group(group)
            wp_def, ws_def = default_wger_for_group(group)
            params = (
                name,
                group,
                str(ex.get("equipment") or "Barbell").strip() or "Barbell",
                int(bool(ex.get("is_bodyweight"))),
                max(0.0, float(ex.get("increment_kg") if ex.get("increment_kg") is not None else 2.5)),
                str(ex.get("notes") or "").strip(),
                str(ex.get("movement_pattern") or "general").strip() or "general",
                _pick_json_field(ex, "primary_muscles", "primary_muscles_json", prim_def),
                _pick_json_field(ex, "secondary_muscles", "secondary_muscles_json", sec_def),
                _pick_json_field(ex, "posture_cues", "posture_cues_json", []),
                _pick_json_field(ex, "execution_steps", "execution_steps_json", []),
                _pick_json_field(ex, "common_mistakes", "common_mistakes_json", []),
                str(ex.get("easy_swap") or "").strip(),
                str(ex.get("image_slug") or "").strip(),
                str(ex.get("demo_slug") or "").strip(),
                _pick_json_field(ex, "wger_primary", "wger_primary_json", wp_def),
                _pick_json_field(ex, "wger_secondary", "wger_secondary_json", ws_def),
                _pick_json_field(ex, "stabilizers", "stabilizers_json", []),
                str(ex.get("tempo") or "2-0-1-0").strip() or "2-0-1-0",
                str(ex.get("target_rir") or "1–2 RIR").strip() or "1–2 RIR",
                str(ex.get("metric_type") or "weight_reps").strip() or "weight_reps",
                str(ex.get("load_mode") or "barbell_20kg").strip() or "barbell_20kg",
                int(bool(ex.get("is_unilateral"))),
                _pick_json_field(ex, "rom_landmarks", "rom_landmarks_json", {}),
                _validate_custom_media(ex.get("custom_media")),
                int(bool(ex.get("is_customized"))),
            )
            if old_id is not None:
                cur = conn.execute(
                    """
                    INSERT INTO exercises (
                        id, name, muscle_group, equipment, is_bodyweight, increment_kg, notes,
                        movement_pattern, primary_muscles_json, secondary_muscles_json,
                        posture_cues_json, execution_steps_json, common_mistakes_json,
                        easy_swap, image_slug, demo_slug, wger_primary_json, wger_secondary_json,
                        stabilizers_json, tempo, target_rir, metric_type, load_mode,
                        is_unilateral, rom_landmarks_json, custom_media, is_customized
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (old_id, *params),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO exercises (
                        name, muscle_group, equipment, is_bodyweight, increment_kg, notes,
                        movement_pattern, primary_muscles_json, secondary_muscles_json,
                        posture_cues_json, execution_steps_json, common_mistakes_json,
                        easy_swap, image_slug, demo_slug, wger_primary_json, wger_secondary_json,
                        stabilizers_json, tempo, target_rir, metric_type, load_mode,
                        is_unilateral, rom_landmarks_json, custom_media, is_customized
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    params,
                )
            if old_id is not None:
                exercise_id_map[old_id] = cur.lastrowid
            imported["exercises"] += 1

        for mp in collections["meal_plan"]:
            old_rid = _safe_int_id(mp.get("recipe_id"))
            mapped_rid = recipe_id_map.get(old_rid, old_rid) if old_rid is not None else None
            if old_rid is not None and mapped_rid is None:
                raise ValueError(f"Meal plan references unknown recipe_id {old_rid}")
            slot = str(mp.get("slot") or "dinner").strip() or "dinner"
            conn.execute(
                """
                INSERT INTO meal_plan (plan_date, slot, recipe_id, servings, note, cooked, is_leftover)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(mp["plan_date"]).strip(),
                    slot,
                    mapped_rid,
                    max(1, int(mp.get("servings") or 2)),
                    str(mp.get("note") or "").strip(),
                    int(bool(mp.get("cooked"))),
                    int(bool(mp.get("is_leftover"))),
                ),
            )
            imported["meal_plan"] += 1

        for gm in collections["grocery_manual"]:
            old_id = _safe_int_id(gm.get("id"))
            name = str(gm["name"]).strip()
            aisle = str(gm.get("aisle") or guess_aisle(name)).strip() or "Other"
            if old_id is not None:
                cur = conn.execute(
                    """
                    INSERT INTO grocery_manual (id, name, qty, unit, aisle, checked)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (old_id, name, float(gm.get("qty") or 0), str(gm.get("unit") or "").strip(), aisle, int(bool(gm.get("checked")))),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO grocery_manual (name, qty, unit, aisle, checked)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (name, float(gm.get("qty") or 0), str(gm.get("unit") or "").strip(), aisle, int(bool(gm.get("checked")))),
                )
            if old_id is not None:
                manual_id_map[old_id] = cur.lastrowid
            imported["grocery_manual"] += 1

        for gc in collections["grocery_checks"]:
            item_key = _remap_grocery_check_key(str(gc["item_key"]).strip(), manual_id_map)
            week_start = str(gc.get("week_start") or "").strip()
            checked_at = str(gc.get("checked_at") or datetime.now().isoformat(sep=" ", timespec="seconds")).strip()
            conn.execute(
                """
                INSERT OR REPLACE INTO grocery_checks (item_key, week_start, checked_at)
                VALUES (?, ?, ?)
                """,
                (item_key, week_start, checked_at),
            )
            imported["grocery_checks"] += 1

        for tpl in collections["workout_templates"]:
            old_id = _safe_int_id(tpl.get("id"))
            raw_ex = tpl.get("exercises", tpl.get("exercises_json", "[]"))
            ex_list = json.loads(raw_ex) if isinstance(raw_ex, str) else (raw_ex or [])
            remapped_ex = []
            for item in ex_list:
                if not isinstance(item, dict):
                    continue
                eid = _safe_int_id(item.get("exercise_id"))
                mapped_eid = exercise_id_map.get(eid, eid) if eid is not None else None
                if mapped_eid is not None:
                    remapped_ex.append({**item, "exercise_id": mapped_eid})
            ex_json = json.dumps(remapped_ex)
            if old_id is not None:
                cur = conn.execute(
                    """
                    INSERT INTO workout_templates (id, name, day_hint, focus, est_minutes, exercises_json, is_demo)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        old_id, str(tpl["name"]).strip(), str(tpl.get("day_hint") or "").strip(),
                        str(tpl.get("focus") or "").strip(), int(tpl.get("est_minutes") or 45),
                        ex_json, int(bool(tpl.get("is_demo"))),
                    ),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO workout_templates (name, day_hint, focus, est_minutes, exercises_json, is_demo)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(tpl["name"]).strip(), str(tpl.get("day_hint") or "").strip(),
                        str(tpl.get("focus") or "").strip(), int(tpl.get("est_minutes") or 45),
                        ex_json, int(bool(tpl.get("is_demo"))),
                    ),
                )
            if old_id is not None:
                template_id_map[old_id] = cur.lastrowid
            imported["workout_templates"] += 1

        for ws in collections["workout_sessions"]:
            old_id = _safe_int_id(ws.get("id"))
            old_tid = _safe_int_id(ws.get("template_id"))
            mapped_tid = template_id_map.get(old_tid) if old_tid is not None else None
            if old_id is not None:
                cur = conn.execute(
                    """
                    INSERT INTO workout_sessions (id, template_id, name, session_date, duration_min, notes, is_demo)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        old_id, mapped_tid, str(ws["name"]).strip(), str(ws["session_date"]).strip(),
                        int(ws.get("duration_min") or 0), str(ws.get("notes") or "").strip(),
                        int(bool(ws.get("is_demo"))),
                    ),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO workout_sessions (template_id, name, session_date, duration_min, notes, is_demo)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mapped_tid, str(ws["name"]).strip(), str(ws["session_date"]).strip(),
                        int(ws.get("duration_min") or 0), str(ws.get("notes") or "").strip(),
                        int(bool(ws.get("is_demo"))),
                    ),
                )
            if old_id is not None:
                session_id_map[old_id] = cur.lastrowid
            imported["workout_sessions"] += 1

        for st in collections["workout_sets"]:
            old_sid = _safe_int_id(st.get("session_id"))
            old_eid = _safe_int_id(st.get("exercise_id"))
            sid = session_id_map.get(old_sid, old_sid) if old_sid is not None else None
            eid = exercise_id_map.get(old_eid, old_eid) if old_eid is not None else None
            if sid is None or eid is None:
                raise ValueError("Workout set missing valid 'session_id' or 'exercise_id'")
            rpe_raw = st.get("rpe")
            rpe_val = float(rpe_raw) if rpe_raw not in (None, "") else None
            conn.execute(
                """
                INSERT INTO workout_sets (session_id, exercise_id, set_order, set_type, weight_kg, reps, rpe, done)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid, eid, int(st.get("set_order") or 1),
                    str(st.get("set_type") or "working").strip() or "working",
                    float(st.get("weight_kg") or 0), int(st.get("reps") or 0),
                    rpe_val, int(bool(st.get("done", 1))),
                ),
            )
            imported["workout_sets"] += 1

    else:
        # Safe MERGE mode: preserve existing items by normalized name and skip duplicates cleanly
        if settings_raw:
            for k, v in settings_raw.items():
                if k in ALLOWED_SETTINGS_KEYS:
                    conn.execute(
                        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                        (k, _setting_value_to_str(v)),
                    )

        recipe_by_title = {
            row["title"].strip().lower(): row["id"]
            for row in conn.execute("SELECT id, title FROM recipes").fetchall()
        }
        for r in collections["recipes"]:
            old_id = _safe_int_id(r.get("id"))
            title = str(r["title"]).strip()
            tkey = title.lower()
            if tkey in recipe_by_title:
                if old_id is not None:
                    recipe_id_map[old_id] = recipe_by_title[tkey]
                skipped["recipes"] += 1
                continue
            cur = conn.execute(
                """
                INSERT INTO recipes (title, description, effort, prep_min, cook_min, servings,
                                     protein_g, kcal, carbs_g, fat_g, tags_json, ingredients_json,
                                     steps_json, notes, is_demo)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title, str(r.get("description") or "").strip(),
                    str(r.get("effort") or "normal").strip() or "normal",
                    max(0, int(r.get("prep_min") or 0)), max(0, int(r.get("cook_min") or 0)), max(1, int(r.get("servings") or 2)),
                    _parse_optional_macro(r.get("protein_g")),
                    _parse_optional_macro(r.get("kcal")),
                    _parse_optional_macro(r.get("carbs_g"), allow_zero=True),
                    _parse_optional_macro(r.get("fat_g"), allow_zero=True),
                    _pick_json_field(r, "tags", "tags_json", []),
                    _pick_json_field(r, "ingredients", "ingredients_json", []),
                    _pick_json_field(r, "steps", "steps_json", []),
                    str(r.get("notes") or "").strip(),
                    int(bool(r.get("is_demo"))),
                ),
            )
            new_id = cur.lastrowid
            recipe_by_title[tkey] = new_id
            if old_id is not None:
                recipe_id_map[old_id] = new_id
            imported["recipes"] += 1

        pantry_by_norm = {
            row["norm_name"]: row["id"]
            for row in conn.execute("SELECT id, norm_name FROM pantry_items").fetchall()
        }
        pantry_by_name = {
            row["name"].strip().lower(): row["id"]
            for row in conn.execute("SELECT id, name FROM pantry_items").fetchall()
        }
        for p in collections["pantry_items"]:
            name = str(p["name"]).strip()
            norm = normalize_name(str(p.get("norm_name") or name))
            if norm in pantry_by_norm or name.lower() in pantry_by_name:
                skipped["pantry_items"] += 1
                continue
            aisle = str(p.get("aisle") or guess_aisle(name)).strip() or "Pantry & Dry Goods"
            cur = conn.execute(
                """
                INSERT INTO pantry_items (name, norm_name, aisle, in_stock, is_staple)
                VALUES (?, ?, ?, ?, ?)
                """,
                (name, norm, aisle, int(bool(p.get("in_stock", 1))), int(bool(p.get("is_staple", 1)))),
            )
            pantry_by_norm[norm] = cur.lastrowid
            pantry_by_name[name.lower()] = cur.lastrowid
            imported["pantry_items"] += 1

        ex_by_name = {
            row["name"].strip().lower(): row["id"]
            for row in conn.execute("SELECT id, name FROM exercises").fetchall()
        }
        for ex in collections["exercises"]:
            old_id = _safe_int_id(ex.get("id"))
            name = str(ex["name"]).strip()
            ekey = name.lower()
            if ekey in ex_by_name:
                if old_id is not None:
                    exercise_id_map[old_id] = ex_by_name[ekey]
                # Never allow an existing customized exercise to lose is_customized = 1
                if ex.get("is_customized"):
                    conn.execute(
                        "UPDATE exercises SET is_customized = 1 WHERE id = ?",
                        (ex_by_name[ekey],),
                    )
                skipped["exercises"] += 1
                continue
            group = str(ex["muscle_group"]).strip()
            prim_def, sec_def = default_muscles_for_group(group)
            wp_def, ws_def = default_wger_for_group(group)
            cur = conn.execute(
                """
                INSERT INTO exercises (
                    name, muscle_group, equipment, is_bodyweight, increment_kg, notes,
                    movement_pattern, primary_muscles_json, secondary_muscles_json,
                    posture_cues_json, execution_steps_json, common_mistakes_json,
                    easy_swap, image_slug, demo_slug, wger_primary_json, wger_secondary_json,
                    stabilizers_json, tempo, target_rir, metric_type, load_mode,
                    is_unilateral, rom_landmarks_json, custom_media, is_customized
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name, group,
                    str(ex.get("equipment") or "Barbell").strip() or "Barbell",
                    int(bool(ex.get("is_bodyweight"))),
                    max(0.0, float(ex.get("increment_kg") if ex.get("increment_kg") is not None else 2.5)),
                    str(ex.get("notes") or "").strip(),
                    str(ex.get("movement_pattern") or "general").strip() or "general",
                    _pick_json_field(ex, "primary_muscles", "primary_muscles_json", prim_def),
                    _pick_json_field(ex, "secondary_muscles", "secondary_muscles_json", sec_def),
                    _pick_json_field(ex, "posture_cues", "posture_cues_json", []),
                    _pick_json_field(ex, "execution_steps", "execution_steps_json", []),
                    _pick_json_field(ex, "common_mistakes", "common_mistakes_json", []),
                    str(ex.get("easy_swap") or "").strip(),
                    str(ex.get("image_slug") or "").strip(),
                    str(ex.get("demo_slug") or "").strip(),
                    _pick_json_field(ex, "wger_primary", "wger_primary_json", wp_def),
                    _pick_json_field(ex, "wger_secondary", "wger_secondary_json", ws_def),
                    _pick_json_field(ex, "stabilizers", "stabilizers_json", []),
                    str(ex.get("tempo") or "2-0-1-0").strip() or "2-0-1-0",
                    str(ex.get("target_rir") or "1–2 RIR").strip() or "1–2 RIR",
                    str(ex.get("metric_type") or "weight_reps").strip() or "weight_reps",
                    str(ex.get("load_mode") or "barbell_20kg").strip() or "barbell_20kg",
                    int(bool(ex.get("is_unilateral"))),
                    _pick_json_field(ex, "rom_landmarks", "rom_landmarks_json", {}),
                    _validate_custom_media(ex.get("custom_media")),
                    int(bool(ex.get("is_customized"))),
                ),
            )
            new_id = cur.lastrowid
            ex_by_name[ekey] = new_id
            if old_id is not None:
                exercise_id_map[old_id] = new_id
            imported["exercises"] += 1

        existing_plan = {
            (row["plan_date"], row["slot"])
            for row in conn.execute("SELECT plan_date, slot FROM meal_plan").fetchall()
        }
        for mp in collections["meal_plan"]:
            plan_date = str(mp["plan_date"]).strip()
            slot = str(mp.get("slot") or "dinner").strip() or "dinner"
            if (plan_date, slot) in existing_plan:
                skipped["meal_plan"] += 1
                continue
            old_rid = _safe_int_id(mp.get("recipe_id"))
            mapped_rid = recipe_id_map.get(old_rid) if old_rid is not None else None
            if old_rid is not None and mapped_rid is None:
                skipped["meal_plan"] += 1
                continue
            conn.execute(
                """
                INSERT INTO meal_plan (plan_date, slot, recipe_id, servings, note, cooked, is_leftover)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan_date, slot, mapped_rid, max(1, int(mp.get("servings") or 2)),
                    str(mp.get("note") or "").strip(), int(bool(mp.get("cooked"))),
                    int(bool(mp.get("is_leftover"))),
                ),
            )
            existing_plan.add((plan_date, slot))
            imported["meal_plan"] += 1

        manual_by_key = {
            (row["name"].strip().lower(), (row["unit"] or "").strip().lower(), row["aisle"]): row["id"]
            for row in conn.execute("SELECT id, name, unit, aisle FROM grocery_manual").fetchall()
        }
        for gm in collections["grocery_manual"]:
            old_id = _safe_int_id(gm.get("id"))
            name = str(gm["name"]).strip()
            unit = str(gm.get("unit") or "").strip()
            aisle = str(gm.get("aisle") or guess_aisle(name)).strip() or "Other"
            mkey = (name.lower(), unit.lower(), aisle)
            if mkey in manual_by_key:
                if old_id is not None:
                    manual_id_map[old_id] = manual_by_key[mkey]
                skipped["grocery_manual"] += 1
                continue
            cur = conn.execute(
                """
                INSERT INTO grocery_manual (name, qty, unit, aisle, checked)
                VALUES (?, ?, ?, ?, ?)
                """,
                (name, float(gm.get("qty") or 0), unit, aisle, int(bool(gm.get("checked")))),
            )
            manual_by_key[mkey] = cur.lastrowid
            if old_id is not None:
                manual_id_map[old_id] = cur.lastrowid
            imported["grocery_manual"] += 1

        for gc in collections["grocery_checks"]:
            item_key = _remap_grocery_check_key(str(gc["item_key"]).strip(), manual_id_map)
            week_start = str(gc.get("week_start") or "").strip()
            checked_at = str(gc.get("checked_at") or datetime.now().isoformat(sep=" ", timespec="seconds")).strip()
            cur = conn.execute(
                "INSERT OR IGNORE INTO grocery_checks (item_key, week_start, checked_at) VALUES (?, ?, ?)",
                (item_key, week_start, checked_at),
            )
            if cur.rowcount:
                imported["grocery_checks"] += 1
            else:
                skipped["grocery_checks"] += 1

        tpl_by_name = {
            row["name"].strip().lower(): row["id"]
            for row in conn.execute("SELECT id, name FROM workout_templates").fetchall()
        }
        for tpl in collections["workout_templates"]:
            old_id = _safe_int_id(tpl.get("id"))
            name = str(tpl["name"]).strip()
            tkey = name.lower()
            if tkey in tpl_by_name:
                if old_id is not None:
                    template_id_map[old_id] = tpl_by_name[tkey]
                skipped["workout_templates"] += 1
                continue
            raw_ex = tpl.get("exercises", tpl.get("exercises_json", "[]"))
            ex_list = json.loads(raw_ex) if isinstance(raw_ex, str) else (raw_ex or [])
            remapped_ex = []
            for item in ex_list:
                if not isinstance(item, dict):
                    continue
                eid = _safe_int_id(item.get("exercise_id"))
                mapped_eid = exercise_id_map.get(eid) if eid is not None else None
                if mapped_eid is not None:
                    remapped_ex.append({**item, "exercise_id": mapped_eid})
            cur = conn.execute(
                """
                INSERT INTO workout_templates (name, day_hint, focus, est_minutes, exercises_json, is_demo)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    name, str(tpl.get("day_hint") or "").strip(), str(tpl.get("focus") or "").strip(),
                    int(tpl.get("est_minutes") or 45), json.dumps(remapped_ex), int(bool(tpl.get("is_demo"))),
                ),
            )
            tpl_by_name[tkey] = cur.lastrowid
            if old_id is not None:
                template_id_map[old_id] = cur.lastrowid
            imported["workout_templates"] += 1

        session_by_key = {
            (row["session_date"], row["name"].strip().lower(), int(row["duration_min"] or 0)): row["id"]
            for row in conn.execute("SELECT id, session_date, name, duration_min FROM workout_sessions").fetchall()
        }
        for ws in collections["workout_sessions"]:
            old_id = _safe_int_id(ws.get("id"))
            name = str(ws["name"]).strip()
            sdate = str(ws["session_date"]).strip()
            dur = int(ws.get("duration_min") or 0)
            skey = (sdate, name.lower(), dur)
            if skey in session_by_key:
                if old_id is not None:
                    session_id_map[old_id] = session_by_key[skey]
                skipped["workout_sessions"] += 1
                continue
            old_tid = _safe_int_id(ws.get("template_id"))
            mapped_tid = template_id_map.get(old_tid) if old_tid is not None else None
            cur = conn.execute(
                """
                INSERT INTO workout_sessions (template_id, name, session_date, duration_min, notes, is_demo)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (mapped_tid, name, sdate, dur, str(ws.get("notes") or "").strip(), int(bool(ws.get("is_demo")))),
            )
            new_sid = cur.lastrowid
            session_by_key[skey] = new_sid
            new_session_new_ids.add(new_sid)
            if old_id is not None:
                session_id_map[old_id] = new_sid
                new_session_old_ids.add(old_id)
            imported["workout_sessions"] += 1

        for st in collections["workout_sets"]:
            old_sid = _safe_int_id(st.get("session_id"))
            old_eid = _safe_int_id(st.get("exercise_id"))
            if old_sid is None or old_sid not in new_session_old_ids:
                skipped["workout_sets"] += 1
                continue
            sid = session_id_map.get(old_sid)
            eid = exercise_id_map.get(old_eid) if old_eid is not None else None
            if sid not in new_session_new_ids or eid is None:
                skipped["workout_sets"] += 1
                continue
            rpe_raw = st.get("rpe")
            rpe_val = float(rpe_raw) if rpe_raw not in (None, "") else None
            conn.execute(
                """
                INSERT INTO workout_sets (session_id, exercise_id, set_order, set_type, weight_kg, reps, rpe, done)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid, eid, int(st.get("set_order") or 1),
                    str(st.get("set_type") or "working").strip() or "working",
                    float(st.get("weight_kg") or 0), int(st.get("reps") or 0),
                    rpe_val, int(bool(st.get("done", 1))),
                ),
            )
            imported["workout_sets"] += 1

    return {"ok": True, "mode": mode, "imported": imported, "skipped": skipped}


def _parse_int_id(path: str) -> int:
    raw = path.rsplit("/", 1)[-1]
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid ID: {raw}") from exc


def _get_settings(conn) -> dict[str, Any]:
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    raw = {r["key"]: r["value"] for r in rows}
    today_str = date.today().isoformat()
    water_date = raw.get("water_date", today_str)

    def _safe_int(val: Any, default: int) -> int:
        try:
            return int(val)
        except (TypeError, ValueError):
            return default

    try:
        training_days = json.loads(raw.get("training_days", "[0, 1, 3, 4]"))
        if not isinstance(training_days, list) or not all(isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6 for d in training_days):
            training_days = [0, 1, 3, 4]
    except (TypeError, ValueError):
        training_days = [0, 1, 3, 4]

    water_glasses = max(0, _safe_int(raw.get("water_glasses", "0"), 0)) if water_date == today_str else 0
    posture_resets = max(0, _safe_int(raw.get("posture_resets_today", "0"), 0)) if water_date == today_str else 0
    return {
        "unit": raw.get("unit", "kg"),
        "theme": raw.get("theme", "light"),
        "training_days": training_days,
        "default_servings": max(1, _safe_int(raw.get("default_servings", "2"), 2)),
        "hide_pantry_in_grocery": raw.get("hide_pantry_in_grocery", "true") == "true",
        "show_macros": raw.get("show_macros", "false") == "true",
        "water_date": today_str,
        "water_glasses": water_glasses,
        "posture_resets_today": posture_resets,
    }


def _get_checked_keys_for_week(conn, ws_str: str) -> set[str]:
    rows = conn.execute(
        "SELECT item_key, week_start FROM grocery_checks WHERE week_start = ? OR item_key LIKE ?",
        (ws_str, f"{ws_str}|%"),
    ).fetchall()
    checked: set[str] = set()
    for r in rows:
        k = r["item_key"]
        if "|" in k:
            wk, raw_k = k.split("|", 1)
            if wk == ws_str:
                checked.add(raw_k)
        elif r["week_start"] == ws_str:
            checked.add(k)
    return checked


def _is_posture_template(tpl: dict[str, Any]) -> bool:
    name_low = (tpl.get("name") or "").lower()
    if "posture" in name_low or "spine reset" in name_low:
        return True
    exs = tpl.get("exercises") or []
    return bool(exs) and all((e.get("muscle_group") or "").lower() == "posture" for e in exs)


def _get_exercise_last_working_sets(conn, exercise_id: int) -> tuple[list[dict[str, Any]], str | None]:
    row = conn.execute(
        """
        SELECT ws.id, ws.session_date
        FROM workout_sessions ws
        JOIN workout_sets wset ON wset.session_id = ws.id
        WHERE wset.exercise_id = ? AND wset.set_type = 'working' AND wset.done = 1
        ORDER BY ws.session_date DESC, ws.id DESC
        LIMIT 1
        """,
        (exercise_id,),
    ).fetchone()
    if not row:
        return [], None
    sets = conn.execute(
        """
        SELECT set_order, set_type, weight_kg, reps, rpe
        FROM workout_sets
        WHERE session_id = ? AND exercise_id = ? AND set_type = 'working' AND done = 1
        ORDER BY set_order ASC, id ASC
        """,
        (row["id"], exercise_id),
    ).fetchall()
    return [dict(s) for s in sets], row["session_date"]


def _serialize_session(conn, s_row: sqlite3.Row, ex_by_id: dict[int, dict[str, Any]]) -> dict[str, Any]:
    sets = conn.execute(
        """
        SELECT * FROM workout_sets
        WHERE session_id = ?
        ORDER BY id ASC
        """,
        (s_row["id"],),
    ).fetchall()

    # Preserve actual logged order of exercises by MIN(workout_sets.id)
    grouped_ex: dict[int, dict[str, Any]] = {}
    total_volume = 0.0
    for st in sets:
        eid = st["exercise_id"]
        ex = ex_by_id.get(
            eid,
            {
                "name": f"Exercise {eid}",
                "muscle_group": "Other",
                "is_bodyweight": False,
                "load_mode": "barbell_20kg",
                "metric_type": "weight_reps",
                "is_unilateral": False,
            },
        )
        if st["set_type"] == "working" and st["done"]:
            vol_mult = (2.0 if ex.get("load_mode") == "per_dumbbell" else 1.0) * (
                2.0 if ex.get("is_unilateral") else 1.0
            )
            total_volume += float(st["weight_kg"] or 0) * int(st["reps"] or 0) * vol_mult
        if eid not in grouped_ex:
            grouped_ex[eid] = {
                "exercise_id": eid,
                "exercise_name": ex["name"],
                "muscle_group": ex["muscle_group"],
                "is_bodyweight": bool(ex.get("is_bodyweight")),
                "load_mode": ex.get("load_mode", "barbell_20kg"),
                "metric_type": ex.get("metric_type", "weight_reps"),
                "is_unilateral": bool(ex.get("is_unilateral")),
                "sets": [],
            }
        grouped_ex[eid]["sets"].append(
            {
                "id": st["id"],
                "set_order": st["set_order"],
                "set_type": st["set_type"],
                "weight_kg": st["weight_kg"],
                "reps": st["reps"],
                "rpe": st["rpe"],
                "done": bool(st["done"]),
            }
        )

    for block in grouped_ex.values():
        block["sets"].sort(key=lambda x: (x["set_order"], x["id"]))

    return {
        "id": s_row["id"],
        "template_id": s_row["template_id"],
        "name": s_row["name"],
        "session_date": s_row["session_date"],
        "duration_min": s_row["duration_min"],
        "notes": s_row["notes"] or "",
        "is_demo": bool(s_row["is_demo"]),
        "total_volume_kg": round(total_volume, 1),
        "working_sets_count": sum(1 for st in sets if st["set_type"] == "working" and st["done"]),
        "exercises": list(grouped_ex.values()),
    }


def _clean_template_exercises(raw_exercises: list[Any]) -> list[dict[str, Any]]:
    clean_ex = []
    for item in raw_exercises or []:
        if not isinstance(item, dict) or not item.get("exercise_id"):
            continue
        rep_min = max(1, int(item.get("rep_min") or 8))
        rep_max = max(rep_min, int(item.get("rep_max") or max(12, rep_min)))
        clean_ex.append(
            {
                "exercise_id": int(item["exercise_id"]),
                "target_sets": max(1, int(item.get("target_sets") or 3)),
                "rep_min": rep_min,
                "rep_max": rep_max,
                "rest_sec": max(15, int(item.get("rest_sec") or 90)),
                "note": str(item.get("note", "")).strip(),
            }
        )
    return clean_ex


def _clean_exercise_payload(body: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
    name = str(body.get("name", existing["name"] if existing else "")).strip()
    if not name:
        raise ValueError("Exercise name required")
    muscle_group = str(body.get("muscle_group", existing["muscle_group"] if existing else "Other")).strip() or "Other"
    equipment = str(body.get("equipment", existing["equipment"] if existing else "Dumbbell")).strip() or "Dumbbell"

    metric_type = str(body.get("metric_type", existing["metric_type"] if existing else "weight_reps")).strip()
    if metric_type not in VALID_METRIC_TYPES:
        raise ValueError(f"Invalid metric_type: {metric_type}")

    load_mode = str(body.get("load_mode", existing["load_mode"] if existing else "barbell_20kg")).strip()
    if load_mode not in VALID_LOAD_MODES:
        raise ValueError(f"Invalid load_mode: {load_mode}")

    is_bw_default = existing["is_bodyweight"] if existing else (load_mode == "bodyweight")
    is_bodyweight = 1 if body.get("is_bodyweight", is_bw_default) else 0
    is_unilateral = 1 if body.get("is_unilateral", existing["is_unilateral"] if existing else False) else 0

    inc_raw = body.get("increment_kg", existing["increment_kg"] if existing else (0.0 if is_bodyweight else 2.5))
    increment_kg = max(0.0, float(inc_raw if inc_raw not in (None, "") else 0.0))

    prim_def, sec_def = default_muscles_for_group(muscle_group)
    wger_p_def, wger_s_def = default_wger_for_group(muscle_group)

    def _str_list(key: str, fallback: list[str]) -> list[str]:
        if key not in body:
            return existing[key] if existing else fallback
        raw = body[key]
        if isinstance(raw, str):
            return [x.strip() for x in raw.splitlines() if x.strip()]
        if isinstance(raw, list):
            return [str(x).strip() for x in raw if str(x).strip()]
        return fallback

    def _int_list(key: str, fallback: list[int]) -> list[int]:
        if key not in body:
            return existing[key] if existing else fallback
        raw = body[key]
        if not isinstance(raw, list):
            raise ValueError(f"{key} must be a list of Wger muscle IDs")
        out = []
        for x in raw:
            iv = int(x)
            if 1 <= iv <= 15 and iv not in out:
                out.append(iv)
        return out

    wger_primary = _int_list("wger_primary", wger_p_def)
    wger_secondary = [x for x in _int_list("wger_secondary", wger_s_def) if x not in wger_primary]

    rom_raw = body.get("rom_landmarks", existing["rom_landmarks"] if existing else {})
    if not isinstance(rom_raw, dict):
        raise ValueError("rom_landmarks must be an object")
    rom_landmarks = {
        "stretch": str(rom_raw.get("stretch", "")).strip(),
        "lockout": str(rom_raw.get("lockout", "")).strip(),
    }

    return {
        "name": name,
        "muscle_group": muscle_group,
        "equipment": equipment,
        "is_bodyweight": is_bodyweight,
        "increment_kg": increment_kg,
        "notes": str(body.get("notes", existing["notes"] if existing else "")).strip(),
        "movement_pattern": str(
            body.get("movement_pattern", existing["movement_pattern"] if existing else "general")
        ).strip()
        or "general",
        "primary_muscles": _str_list("primary_muscles", prim_def),
        "secondary_muscles": _str_list("secondary_muscles", sec_def),
        "posture_cues": _str_list(
            "posture_cues",
            [
                "Keep spine straight and neutral — brace your core lightly before moving.",
                "Control both lifting and lowering phases smoothly.",
            ],
        ),
        "execution_steps": _str_list(
            "execution_steps",
            [
                "Set up comfortably with light weight first to feel the movement.",
                "Exhale on the effort phase, inhale slowly as you return to start.",
            ],
        ),
        "common_mistakes": _str_list(
            "common_mistakes",
            ["Using momentum or swinging your back to move heavier weight."],
        ),
        "easy_swap": str(body.get("easy_swap", existing["easy_swap"] if existing else "")).strip(),
        "image_slug": str(body.get("image_slug", existing["image_slug"] if existing else "")).strip(),
        "demo_slug": str(body.get("demo_slug", existing["demo_slug"] if existing else "")).strip(),
        "wger_primary": wger_primary,
        "wger_secondary": wger_secondary,
        "stabilizers": _str_list("stabilizers", []),
        "tempo": str(body.get("tempo", existing["tempo"] if existing else "2-0-1-0")).strip() or "2-0-1-0",
        "target_rir": str(body.get("target_rir", existing["target_rir"] if existing else "1–2 RIR")).strip()
        or "1–2 RIR",
        "metric_type": metric_type,
        "load_mode": load_mode,
        "is_unilateral": is_unilateral,
        "rom_landmarks": rom_landmarks,
    }


def _build_dashboard(conn, week_start_str: str | None = None) -> dict[str, Any]:
    today = date.today()
    ws = date.fromisoformat(week_start_str) if week_start_str else current_week_start(today)
    we = ws + timedelta(days=6)
    ws_str = ws.isoformat()
    settings = _get_settings(conn)

    # Recipes & pantry
    recipes_rows = conn.execute("SELECT * FROM recipes ORDER BY id ASC").fetchall()
    recipes = [serialize_recipe(r) for r in recipes_rows]
    recipes_by_id = {r["id"]: r for r in recipes}

    pantry_rows = [dict(r) for r in conn.execute("SELECT * FROM pantry_items ORDER BY aisle, name").fetchall()]
    manual_rows = [dict(r) for r in conn.execute("SELECT * FROM grocery_manual ORDER BY id DESC").fetchall()]
    checked_keys = _get_checked_keys_for_week(conn, ws_str)

    # Week plan
    plan_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM meal_plan WHERE plan_date BETWEEN ? AND ? ORDER BY plan_date ASC, slot ASC",
            (ws_str, we.isoformat()),
        ).fetchall()
    ]
    grocery = build_grocery_list(
        plan_rows,
        recipes_by_id,
        pantry_rows,
        manual_rows,
        checked_keys,
        hide_pantry=settings["hide_pantry_in_grocery"],
    )

    # Workouts this week
    week_sessions = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM workout_sessions WHERE session_date BETWEEN ? AND ? ORDER BY session_date DESC, id DESC",
            (ws_str, we.isoformat()),
        ).fetchall()
    ]
    workout_dates = {s["session_date"] for s in week_sessions}

    # Templates
    ex_rows = conn.execute("SELECT * FROM exercises ORDER BY muscle_group, name").fetchall()
    ex_by_id = {r["id"]: serialize_exercise(r) for r in ex_rows}
    tpl_rows = conn.execute("SELECT * FROM workout_templates ORDER BY id ASC").fetchall()
    templates = [serialize_template(t, ex_by_id) for t in tpl_rows]

    # Pick a smart next workout across ALL non-posture routines (rotates user-created routines too!)
    last_tpl_use = {
        r["template_id"]: r["last_date"]
        for r in conn.execute(
            """
            SELECT template_id, MAX(session_date) AS last_date
            FROM workout_sessions
            WHERE template_id IS NOT NULL
            GROUP BY template_id
            """
        ).fetchall()
    }
    next_template = None
    if templates:
        rotatable = [t for t in templates if not _is_posture_template(t)] or templates
        next_template = min(
            rotatable,
            key=lambda t: (last_tpl_use.get(t["id"], "0000-00-00"), t["id"]),
        )

    training_days = set(settings["training_days"])
    days = []
    for i in range(7):
        d = ws + timedelta(days=i)
        d_str = d.isoformat()
        day_plans = [p for p in plan_rows if p["plan_date"] == d_str]
        day_recipes = [recipes_by_id[p["recipe_id"]] for p in day_plans if p.get("recipe_id") in recipes_by_id]
        day_macros = _compute_day_macros(day_recipes)
        dinner = next((p for p in day_plans if p["slot"] == "dinner"), None)
        recipe = recipes_by_id.get(dinner["recipe_id"]) if dinner and dinner.get("recipe_id") else None
        days.append(
            {
                "date": d_str,
                "label": d.strftime("%a"),
                "day_num": d.day,
                "is_today": d == today,
                "is_training_day": i in training_days,
                "workout_done": d_str in workout_dates,
                "day_macros": day_macros,
                "dinner": {
                    "plan_id": dinner["id"],
                    "recipe_id": recipe["id"],
                    "title": recipe["title"],
                    "effort": recipe["effort"],
                    "total_min": recipe["total_min"],
                    "protein_g": recipe["protein_g"],
                    "kcal": recipe.get("kcal"),
                    "carbs_g": recipe.get("carbs_g"),
                    "fat_g": recipe.get("fat_g"),
                    "servings": dinner["servings"],
                    "cooked": bool(dinner["cooked"]),
                    "is_leftover": bool(dinner.get("is_leftover")),
                }
                if (dinner and recipe)
                else None,
            }
        )

    today_plan = next((d for d in days if d["is_today"]), None)
    if today_plan is None:
        raw_today_all = conn.execute(
            "SELECT * FROM meal_plan WHERE plan_date = ?",
            (today.isoformat(),),
        ).fetchall()
        today_macros = _compute_day_macros(
            [recipes_by_id[r["recipe_id"]] for r in raw_today_all if r["recipe_id"] in recipes_by_id]
        )
        raw_today = next((r for r in raw_today_all if r["slot"] == "dinner"), None)
        if raw_today and raw_today["recipe_id"] in recipes_by_id:
            rec = recipes_by_id[raw_today["recipe_id"]]
            today_dinner = {
                "plan_id": raw_today["id"],
                "recipe_id": rec["id"],
                "title": rec["title"],
                "effort": rec["effort"],
                "total_min": rec["total_min"],
                "protein_g": rec["protein_g"],
                "kcal": rec.get("kcal"),
                "carbs_g": rec.get("carbs_g"),
                "fat_g": rec.get("fat_g"),
                "servings": raw_today["servings"],
                "cooked": bool(raw_today["cooked"]),
                "is_leftover": bool(raw_today["is_leftover"]),
            }
        else:
            today_dinner = None
    else:
        today_dinner = today_plan["dinner"]
        today_macros = today_plan["day_macros"]

    return {
        "today": today.isoformat(),
        "week_start": ws_str,
        "week_end": we.isoformat(),
        "settings": settings,
        "days": days,
        "day_macros": today_macros,
        "today_dinner": today_dinner,
        "today_is_training_day": today.weekday() in training_days,
        "today_workout_done": today.isoformat() in workout_dates,
        "next_template": next_template,
        "week_workouts_count": len(week_sessions),
        "week_workouts_target": len(training_days),
        "grocery_remaining": grocery["remaining_count"],
        "grocery_total": grocery["total_items"],
        "recipes_count": len(recipes),
        "pantry_in_stock": sum(1 for p in pantry_rows if p["in_stock"]),
    }


def make_handler(db_path: Path = DEFAULT_DB_PATH):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _send_json(self, payload: Any, status: int = 200) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > MAX_JSON_BODY_BYTES:
                raise ValueError("Request body exceeds maximum allowed size")
            body = self.rfile.read(length).decode("utf-8")
            if not body.strip():
                return {}
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError as exc:
                raise ValueError("Invalid JSON request body") from exc
            if not isinstance(parsed, dict):
                raise ValueError("JSON body must be an object")
            return parsed

        def _check_local_origin(self) -> bool:
            host = _host_without_port(self.headers.get("Host") or "")
            if host and host not in _LOCAL_HOSTS:
                self._send_json({"error": "Forbidden host"}, 403)
                return False
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                parsed_origin = urlparse(origin)
                if parsed_origin.scheme not in ("http", "https") or (parsed_origin.hostname or "").lower() not in _LOCAL_HOSTS:
                    self._send_json({"error": "Forbidden cross-origin request"}, 403)
                    return False
            return True

        def _serve_static(self, path: str) -> None:
            rel = path.lstrip("/")
            if not rel or rel == "/":
                rel = "index.html"
            static_root = STATIC_DIR.resolve()
            target = (STATIC_DIR / rel).resolve()
            if not target.is_relative_to(static_root) or not target.is_file():
                # Return real 404 for missing static assets with extensions so images/SW never cache HTML as 200
                if Path(rel).suffix:
                    self._send_json({"error": "Asset not found"}, 404)
                    return
                target = (STATIC_DIR / "index.html").resolve()
                if not target.is_file():
                    self._send_json({"error": "Not found"}, 404)
                    return
            mime, _ = mimetypes.guess_type(str(target))
            if not mime and target.suffix.lower() == ".webp":
                mime = "image/webp"
            data = target.read_bytes()
            self.send_response(200)
            self.send_header(
                "Content-Type",
                f"{mime or 'application/octet-stream'}; charset=utf-8"
                if (mime or "").startswith(("text/", "application/javascript", "application/json"))
                else (mime or "application/octet-stream"),
            )
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            try:
                parsed = urlparse(self.path)
                path = unquote(parsed.path)
                qs = parse_qs(parsed.query)

                if not path.startswith("/api/"):
                    self._serve_static(path)
                    return

                with get_conn(db_path) as conn:
                    if path == "/api/health":
                        self._send_json({"status": "ok", "app": "daily-fuel-and-iron"})
                        return

                    if path == "/api/dashboard":
                        ws = qs.get("week_start", [None])[0]
                        self._send_json(_build_dashboard(conn, ws))
                        return

                    if path == "/api/settings":
                        self._send_json(_get_settings(conn))
                        return

                    if path == "/api/aisles":
                        self._send_json({"aisles": AISLE_ORDER})
                        return

                    if path == "/api/recipes":
                        rows = conn.execute("SELECT * FROM recipes ORDER BY effort ASC, title ASC").fetchall()
                        recipes = [serialize_recipe(r) for r in rows]
                        effort = qs.get("effort", [None])[0]
                        search = (qs.get("q", [""])[0] or "").strip().lower()
                        if effort and effort != "all":
                            recipes = [r for r in recipes if r["effort"] == effort]
                        if search:
                            recipes = [
                                r
                                for r in recipes
                                if search in r["title"].lower()
                                or search in r["description"].lower()
                                or any(search in t.lower() for t in r["tags"])
                                or any(search in i.get("name", "").lower() for i in r["ingredients"])
                            ]
                        self._send_json({"recipes": recipes})
                        return

                    if path == "/api/pantry":
                        rows = [dict(r) for r in conn.execute("SELECT * FROM pantry_items ORDER BY aisle, name").fetchall()]
                        self._send_json({"items": rows})
                        return

                    if path == "/api/plan":
                        ws_str = qs.get("week_start", [None])[0] or current_week_start().isoformat()
                        ws = date.fromisoformat(ws_str)
                        we = ws + timedelta(days=6)
                        rows = [
                            dict(r)
                            for r in conn.execute(
                                "SELECT * FROM meal_plan WHERE plan_date BETWEEN ? AND ? ORDER BY plan_date ASC, slot ASC",
                                (ws.isoformat(), we.isoformat()),
                            ).fetchall()
                        ]
                        r_rows = conn.execute("SELECT * FROM recipes").fetchall()
                        recipes_by_id = {r["id"]: serialize_recipe(r) for r in r_rows}
                        enriched = []
                        by_day: dict[str, list[dict[str, Any]]] = {}
                        for row in rows:
                            rec = recipes_by_id.get(row["recipe_id"])
                            if rec:
                                by_day.setdefault(row["plan_date"], []).append(rec)
                            enriched.append(
                                {
                                    **row,
                                    "cooked": bool(row["cooked"]),
                                    "is_leftover": bool(row.get("is_leftover")),
                                    "recipe": rec,
                                }
                            )
                        day_macros = {d: _compute_day_macros(recs) for d, recs in by_day.items()}
                        self._send_json(
                            {
                                "week_start": ws.isoformat(),
                                "week_end": we.isoformat(),
                                "entries": enriched,
                                "day_macros": day_macros,
                            }
                        )
                        return

                    if path == "/api/grocery":
                        ws_str = qs.get("week_start", [None])[0] or current_week_start().isoformat()
                        ws = date.fromisoformat(ws_str)
                        we = ws + timedelta(days=6)
                        settings = _get_settings(conn)
                        hide_pantry = (
                            qs.get("hide_pantry", [str(settings["hide_pantry_in_grocery"]).lower()])[0] == "true"
                        )

                        plan_rows = [
                            dict(r)
                            for r in conn.execute(
                                "SELECT * FROM meal_plan WHERE plan_date BETWEEN ? AND ?",
                                (ws.isoformat(), we.isoformat()),
                            ).fetchall()
                        ]
                        recipes_by_id = {
                            r["id"]: serialize_recipe(r) for r in conn.execute("SELECT * FROM recipes").fetchall()
                        }
                        pantry_rows = [dict(r) for r in conn.execute("SELECT * FROM pantry_items").fetchall()]
                        manual_rows = [
                            dict(r) for r in conn.execute("SELECT * FROM grocery_manual ORDER BY id DESC").fetchall()
                        ]
                        checked_keys = _get_checked_keys_for_week(conn, ws.isoformat())

                        res = build_grocery_list(
                            plan_rows, recipes_by_id, pantry_rows, manual_rows, checked_keys, hide_pantry=hide_pantry
                        )
                        res["week_start"] = ws.isoformat()
                        res["week_end"] = we.isoformat()
                        res["hide_pantry"] = hide_pantry
                        self._send_json(res)
                        return

                    if path == "/api/exercises":
                        rows = conn.execute("SELECT * FROM exercises ORDER BY muscle_group, name").fetchall()
                        self._send_json({"exercises": [serialize_exercise(r) for r in rows]})
                        return

                    if path == "/api/workouts/templates":
                        ex_by_id = {
                            r["id"]: serialize_exercise(r) for r in conn.execute("SELECT * FROM exercises").fetchall()
                        }
                        rows = conn.execute("SELECT * FROM workout_templates ORDER BY id ASC").fetchall()
                        templates = []
                        for t in rows:
                            tpl = serialize_template(t, ex_by_id)
                            for ex in tpl["exercises"]:
                                last_sets, last_date = _get_exercise_last_working_sets(conn, ex["exercise_id"])
                                ex["last_date"] = last_date
                                ex["last_sets"] = last_sets
                                ex["suggestion"] = suggest_progression(
                                    int(ex.get("target_sets", 3)),
                                    int(ex.get("rep_min", 8)),
                                    int(ex.get("rep_max", 12)),
                                    last_sets,
                                    float(ex.get("increment_kg") or 2.5),
                                    bool(ex.get("is_bodyweight")),
                                    metric_type=str(ex.get("metric_type") or "weight_reps"),
                                )
                            templates.append(tpl)
                        self._send_json({"templates": templates})
                        return

                    if path == "/api/workouts/sessions":
                        rows = conn.execute(
                            "SELECT * FROM workout_sessions ORDER BY session_date DESC, id DESC LIMIT 50"
                        ).fetchall()
                        ex_by_id = {
                            r["id"]: serialize_exercise(r) for r in conn.execute("SELECT * FROM exercises").fetchall()
                        }
                        sessions = [_serialize_session(conn, s, ex_by_id) for s in rows]
                        self._send_json({"sessions": sessions})
                        return

                    if path == "/api/workouts/progress":
                        eid_raw = qs.get("exercise_id", [None])[0]
                        if not eid_raw:
                            rows = conn.execute(
                                """
                                SELECT e.id, e.name, e.muscle_group, e.is_bodyweight, e.metric_type,
                                       COUNT(DISTINCT ws.id) AS sessions_count,
                                       MAX(CASE WHEN wset.set_type = 'working' THEN wset.weight_kg ELSE 0 END) AS max_weight,
                                       MAX(CASE WHEN wset.set_type = 'working' THEN wset.reps ELSE 0 END) AS max_reps
                                FROM exercises e
                                JOIN workout_sets wset ON wset.exercise_id = e.id AND wset.done = 1
                                JOIN workout_sessions ws ON ws.id = wset.session_id
                                GROUP BY e.id
                                ORDER BY sessions_count DESC, e.name ASC
                                """
                            ).fetchall()
                            hist_rows = conn.execute(
                                """
                                SELECT wset.exercise_id, e.name AS exercise_name, ws.id AS session_id, ws.session_date,
                                       wset.weight_kg, wset.reps, wset.rpe
                                FROM workout_sets wset
                                JOIN workout_sessions ws ON ws.id = wset.session_id
                                JOIN exercises e ON e.id = wset.exercise_id
                                WHERE wset.set_type = 'working' AND wset.done = 1 AND e.is_bodyweight = 0
                                ORDER BY wset.exercise_id ASC, ws.session_date ASC, ws.id ASC
                                """
                            ).fetchall()
                            hist_map: dict[int, dict[str, Any]] = {}
                            for hr in hist_rows:
                                eid_h = hr["exercise_id"]
                                entry = hist_map.setdefault(
                                    eid_h, {"exercise_id": eid_h, "exercise_name": hr["exercise_name"], "by_sess": {}}
                                )
                                s_entry = entry["by_sess"].setdefault(
                                    hr["session_id"], {"date": hr["session_date"], "top_weight": 0.0, "best_e1rm": 0.0, "max_rpe": None}
                                )
                                w_h = float(hr["weight_kg"] or 0)
                                r_h = int(hr["reps"] or 0)
                                s_entry["top_weight"] = max(s_entry["top_weight"], w_h)
                                s_entry["best_e1rm"] = max(s_entry["best_e1rm"], estimate_e1rm(w_h, r_h))
                                if hr["rpe"] is not None:
                                    rpe_v = float(hr["rpe"])
                                    s_entry["max_rpe"] = rpe_v if s_entry["max_rpe"] is None else max(s_entry["max_rpe"], rpe_v)
                            histories = [
                                {"exercise_id": h["exercise_id"], "exercise_name": h["exercise_name"], "sessions": list(h["by_sess"].values())}
                                for h in hist_map.values()
                            ]
                            self._send_json({"exercises": [dict(r) for r in rows], "deload_signals": detect_deload_signals(histories)})
                            return

                        eid = int(eid_raw)
                        ex_row = conn.execute("SELECT * FROM exercises WHERE id = ?", (eid,)).fetchone()
                        if not ex_row:
                            self._send_json({"error": "Exercise not found"}, 404)
                            return
                        ex = serialize_exercise(ex_row)
                        rows = conn.execute(
                            """
                            SELECT ws.id AS session_id, ws.session_date, wset.weight_kg, wset.reps, wset.set_type
                            FROM workout_sets wset
                            JOIN workout_sessions ws ON ws.id = wset.session_id
                            WHERE wset.exercise_id = ? AND wset.set_type = 'working' AND wset.done = 1
                            ORDER BY ws.session_date ASC, ws.id ASC, wset.set_order ASC
                            """,
                            (eid,),
                        ).fetchall()
                        vol_mult = (2.0 if ex.get("load_mode") == "per_dumbbell" else 1.0) * (
                            2.0 if ex.get("is_unilateral") else 1.0
                        )
                        by_session: dict[int, dict[str, Any]] = {}
                        for r in rows:
                            sid = r["session_id"]
                            if sid not in by_session:
                                by_session[sid] = {
                                    "date": r["session_date"],
                                    "top_weight": 0.0,
                                    "top_reps": 0,
                                    "best_e1rm": 0.0,
                                    "volume": 0.0,
                                }
                            w = float(r["weight_kg"] or 0)
                            reps = int(r["reps"] or 0)
                            by_session[sid]["top_weight"] = max(by_session[sid]["top_weight"], w)
                            by_session[sid]["top_reps"] = max(by_session[sid]["top_reps"], reps)
                            by_session[sid]["best_e1rm"] = max(by_session[sid]["best_e1rm"], estimate_e1rm(w, reps))
                            by_session[sid]["volume"] += w * reps * vol_mult
                        points = list(by_session.values())
                        for p in points:
                            p["volume"] = round(p["volume"], 1)
                        self._send_json({"exercise": ex, "points": points})
                        return

                    if path == "/api/backups":
                        self._send_json({"backups": _list_sqlite_backups(db_path, "app")})
                        return

                    if path == "/api/export/workouts.csv":
                        rows = conn.execute(
                            """
                            SELECT ws.session_date, ws.name AS workout_name,
                                   e.name AS exercise_name, e.muscle_group,
                                   wset.set_order, wset.set_type,
                                   wset.weight_kg, wset.reps, wset.rpe, wset.done
                            FROM workout_sets wset
                            JOIN workout_sessions ws ON ws.id = wset.session_id
                            JOIN exercises e ON e.id = wset.exercise_id
                            ORDER BY ws.session_date DESC, ws.id DESC, wset.id ASC
                            """
                        ).fetchall()
                        buf = io.StringIO()
                        writer = csv.writer(buf)
                        writer.writerow([
                            "date", "workout", "exercise", "muscle_group",
                            "set_order", "set_type", "weight_kg", "reps", "rpe", "done", "e1rm_kg",
                        ])
                        for r in rows:
                            w = float(r["weight_kg"] or 0)
                            reps = int(r["reps"] or 0)
                            e1rm = round(estimate_e1rm(w, reps), 1) if (w > 0 and reps > 0 and r["set_type"] == "working") else ""
                            writer.writerow([
                                _csv_safe(r["session_date"]), _csv_safe(r["workout_name"]), _csv_safe(r["exercise_name"]), _csv_safe(r["muscle_group"]),
                                r["set_order"], _csv_safe(r["set_type"]), w, reps, r["rpe"] if r["rpe"] is not None else "",
                                int(bool(r["done"])), e1rm,
                            ])
                        data = buf.getvalue().encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/csv; charset=utf-8")
                        self.send_header("Content-Disposition", 'attachment; filename="daily-fuel-workouts.csv"')
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(data)
                        return

                    if path == "/api/export":
                        data = {
                            "app": "daily-fuel-and-iron",
                            "exported_at": date.today().isoformat(),
                            "settings": _get_settings(conn),
                            "recipes": [serialize_recipe(r) for r in conn.execute("SELECT * FROM recipes").fetchall()],
                            "pantry_items": [dict(r) for r in conn.execute("SELECT * FROM pantry_items").fetchall()],
                            "meal_plan": [dict(r) for r in conn.execute("SELECT * FROM meal_plan").fetchall()],
                            "grocery_manual": [dict(r) for r in conn.execute("SELECT * FROM grocery_manual").fetchall()],
                            "grocery_checks": [dict(r) for r in conn.execute("SELECT * FROM grocery_checks").fetchall()],
                            "exercises": [serialize_exercise(r) for r in conn.execute("SELECT * FROM exercises").fetchall()],
                            "workout_templates": [dict(r) for r in conn.execute("SELECT * FROM workout_templates").fetchall()],
                            "workout_sessions": [dict(r) for r in conn.execute("SELECT * FROM workout_sessions").fetchall()],
                            "workout_sets": [dict(r) for r in conn.execute("SELECT * FROM workout_sets").fetchall()],
                        }
                        self._send_json(data)
                        return

                self._send_json({"error": "Endpoint not found"}, 404)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"error": str(exc)}, 500)

        def do_POST(self) -> None:
            if not self._check_local_origin():
                return
            try:
                path = unquote(urlparse(self.path).path)
                body = self._read_json()
                media_to_remove: str | None = None
                post_response: tuple[dict[str, Any], int] | None = None

                if re.fullmatch(r"/api/exercises/\d+/media", path):
                    eid = int(path.split("/")[3])
                    filename = str(body.get("filename") or "").strip()
                    data_url = str(body.get("data_url") or "").strip()
                    ext = Path(filename).suffix.lower()
                    if ext not in ALLOWED_MEDIA_EXTS:
                        self._send_json(
                            {"error": f"Unsupported image extension '{ext or '(none)'}'. Allowed: .jpg, .jpeg, .png, .webp, .gif"},
                            400,
                        )
                        return
                    if not data_url.startswith("data:") or ";base64," not in data_url:
                        self._send_json({"error": "Invalid data_url: expected base64 data URI"}, 400)
                        return
                    header, b64_part = data_url.split(";base64,", 1)
                    mime = header[5:].split(";", 1)[0].strip().lower()
                    if mime not in ALLOWED_MEDIA_MIMES:
                        self._send_json({"error": f"Unsupported MIME type '{mime}'"}, 400)
                        return
                    b64_compact = "".join(b64_part.split())
                    if len(b64_compact) > ((MAX_MEDIA_BYTES * 4) // 3) + 16:
                        self._send_json({"error": "Image exceeds maximum allowed size of 5 MB"}, 400)
                        return
                    try:
                        raw_bytes = base64.b64decode(b64_compact, validate=True)
                    except (binascii.Error, ValueError):
                        self._send_json({"error": "Invalid base64 image payload"}, 400)
                        return
                    if not raw_bytes:
                        self._send_json({"error": "Uploaded image is empty"}, 400)
                        return
                    if len(raw_bytes) > MAX_MEDIA_BYTES:
                        self._send_json({"error": "Image exceeds maximum allowed size of 5 MB"}, 400)
                        return
                    detected = _detect_image_magic(raw_bytes)
                    expected_kind = "jpg" if ext in (".jpg", ".jpeg") else ext.lstrip(".")
                    if not detected or detected != expected_kind or ALLOWED_MEDIA_MIMES[mime] != detected:
                        self._send_json(
                            {"error": "File contents do not match a valid image matching the file extension"},
                            400,
                        )
                        return
                    saved_ext = ".jpg" if ext == ".jpeg" else ext
                    saved_name = f"ex-{eid}-{secrets.token_hex(4)}{saved_ext}"
                    rel_path = f"img/custom/{saved_name}"
                    target = (CUSTOM_MEDIA_DIR / saved_name).resolve()
                    try:
                        with get_conn(db_path) as conn:
                            ex_row = conn.execute("SELECT * FROM exercises WHERE id = ?", (eid,)).fetchone()
                            if not ex_row:
                                self._send_json({"error": "Exercise not found"}, 404)
                                return
                            CUSTOM_MEDIA_DIR.mkdir(parents=True, exist_ok=True)
                            target.write_bytes(raw_bytes)
                            media_to_remove = dict(ex_row).get("custom_media") or ""
                            conn.execute("UPDATE exercises SET custom_media = ? WHERE id = ?", (rel_path, eid))
                            updated = conn.execute("SELECT * FROM exercises WHERE id = ?", (eid,)).fetchone()
                            post_response = (
                                {"ok": True, "custom_media": rel_path, "exercise": serialize_exercise(updated)},
                                201,
                            )
                    except Exception:
                        if target.is_file():
                            try:
                                target.unlink()
                            except OSError:
                                pass
                        raise
                    if media_to_remove:
                        _remove_custom_media_file(media_to_remove)
                    self._send_json(post_response[0], post_response[1])
                    return

                with get_conn(db_path) as conn:
                    if path == "/api/recipes":
                        title = str(body.get("title", "")).strip()
                        if not title:
                            self._send_json({"error": "Recipe title is required"}, 400)
                            return
                        ings = normalize_ingredient_list(body.get("ingredients", []))
                        steps = [str(s).strip() for s in body.get("steps", []) if str(s).strip()]
                        tags = [str(t).strip() for t in body.get("tags", []) if str(t).strip()]
                        effort = body.get("effort", "normal")
                        if effort not in ("lazy", "normal", "weekend"):
                            effort = "normal"
                        protein_g = _parse_optional_macro(body.get("protein_g"), allow_zero=False)
                        kcal = _parse_optional_macro(body.get("kcal"), allow_zero=False)
                        carbs_g = _parse_optional_macro(body.get("carbs_g"), allow_zero=True)
                        fat_g = _parse_optional_macro(body.get("fat_g"), allow_zero=True)
                        cur = conn.execute(
                            """
                            INSERT INTO recipes (title, description, effort, prep_min, cook_min, servings, protein_g, kcal, carbs_g, fat_g, tags_json, ingredients_json, steps_json, notes, is_demo)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                            """,
                            (
                                title,
                                str(body.get("description", "")).strip(),
                                effort,
                                max(0, int(body.get("prep_min") or 0)),
                                max(0, int(body.get("cook_min") or 0)),
                                max(1, int(body.get("servings") or 2)),
                                protein_g,
                                kcal,
                                carbs_g,
                                fat_g,
                                json.dumps(tags),
                                json.dumps(ings),
                                json.dumps(steps),
                                str(body.get("notes", "")).strip(),
                            ),
                        )
                        row = conn.execute("SELECT * FROM recipes WHERE id = ?", (cur.lastrowid,)).fetchone()
                        self._send_json({"recipe": serialize_recipe(row)}, 201)
                        return

                    if path == "/api/recipes/match":
                        have_items = body.get("have_items", [])
                        if isinstance(have_items, str):
                            have_items = [x.strip() for x in have_items.replace("\n", ",").split(",") if x.strip()]
                        include_pantry = bool(body.get("include_pantry", True))
                        max_minutes = body.get("max_minutes")
                        max_minutes = int(max_minutes) if max_minutes not in (None, "", 0) else None
                        effort = body.get("effort", "all")

                        recipes = [serialize_recipe(r) for r in conn.execute("SELECT * FROM recipes").fetchall()]
                        pantry_names = (
                            [r["name"] for r in conn.execute("SELECT name FROM pantry_items WHERE in_stock = 1").fetchall()]
                            if include_pantry
                            else []
                        )
                        matched = match_recipes_to_pantry(
                            recipes, have_items, pantry_names, max_minutes=max_minutes, effort=effort
                        )
                        self._send_json({"matches": matched})
                        return

                    if path == "/api/pantry":
                        name = str(body.get("name", "")).strip()
                        if not name:
                            self._send_json({"error": "Name required"}, 400)
                            return
                        norm = normalize_name(name)
                        aisle = guess_aisle(name, body.get("aisle"))
                        in_stock = 1 if body.get("in_stock", True) else 0
                        is_staple = 1 if body.get("is_staple", True) else 0
                        conn.execute(
                            """
                            INSERT INTO pantry_items (name, norm_name, aisle, in_stock, is_staple, updated_at)
                            VALUES (?, ?, ?, ?, ?, datetime('now'))
                            ON CONFLICT(norm_name) DO UPDATE SET
                                name = excluded.name,
                                in_stock = excluded.in_stock,
                                aisle = excluded.aisle,
                                updated_at = datetime('now')
                            """,
                            (name, norm, aisle, in_stock, is_staple),
                        )
                        row = conn.execute("SELECT * FROM pantry_items WHERE norm_name = ?", (norm,)).fetchone()
                        self._send_json({"item": dict(row)}, 201)
                        return

                    if path.startswith("/api/plan/") and path.endswith("/mark-cooked"):
                        m = re.fullmatch(r"/api/plan/(\d+)/mark-cooked", path)
                        if not m:
                            self._send_json({"error": "Invalid plan ID"}, 400)
                            return
                        pid = int(m.group(1))
                        existing = conn.execute("SELECT * FROM meal_plan WHERE id = ?", (pid,)).fetchone()
                        if not existing:
                            self._send_json({"error": "Plan entry not found"}, 404)
                            return
                        cooked = bool(body.get("cooked", True))
                        used_out = body.get("used_out_of_stock") or []
                        if not isinstance(used_out, list):
                            raise ValueError("used_out_of_stock must be a list of ingredient names")
                        conn.execute("UPDATE meal_plan SET cooked = ? WHERE id = ?", (1 if cooked else 0, pid))
                        marked_out: list[str] = []
                        if cooked:
                            for raw_name in used_out:
                                name = str(raw_name).strip()
                                if not name:
                                    continue
                                norm = normalize_name(name)
                                if not norm:
                                    continue
                                aisle = guess_aisle(name)
                                conn.execute(
                                    """
                                    INSERT INTO pantry_items (name, norm_name, aisle, in_stock, is_staple, updated_at)
                                    VALUES (?, ?, ?, 0, 0, datetime('now'))
                                    ON CONFLICT(norm_name) DO UPDATE SET
                                        in_stock = 0,
                                        updated_at = datetime('now')
                                    """,
                                    (name, norm, aisle),
                                )
                                marked_out.append(name)
                        self._send_json(
                            {
                                "ok": True,
                                "id": pid,
                                "cooked": cooked,
                                "marked_out_of_stock": marked_out,
                            }
                        )
                        return

                    if path.startswith("/api/exercises/") and path.endswith("/media"):
                        self._send_json({"error": "Invalid exercise ID"}, 400)
                        return

                    if path == "/api/plan":
                        plan_date = str(body.get("plan_date", "")).strip()
                        slot = str(body.get("slot", "dinner")).strip()
                        if not plan_date:
                            self._send_json({"error": "plan_date is required"}, 400)
                            return
                        # Validate date format
                        date.fromisoformat(plan_date)
                        recipe_id = body.get("recipe_id")
                        if recipe_id in (None, "", 0):
                            conn.execute("DELETE FROM meal_plan WHERE plan_date = ? AND slot = ?", (plan_date, slot))
                            self._send_json({"deleted": True})
                            return
                        servings = max(1, int(body.get("servings") or 2))
                        note = str(body.get("note", "")).strip()
                        cooked = 1 if body.get("cooked", False) else 0
                        is_leftover = 1 if body.get("is_leftover", False) else 0
                        conn.execute(
                            """
                            INSERT INTO meal_plan (plan_date, slot, recipe_id, servings, note, cooked, is_leftover)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(plan_date, slot) DO UPDATE SET
                                recipe_id = excluded.recipe_id,
                                servings = excluded.servings,
                                note = excluded.note,
                                cooked = excluded.cooked,
                                is_leftover = excluded.is_leftover
                            """,
                            (plan_date, slot, int(recipe_id), servings, note, cooked, is_leftover),
                        )
                        self._send_json({"ok": True})
                        return

                    if path == "/api/plan/autofill":
                        ws_str = body.get("week_start") or current_week_start().isoformat()
                        settings = _get_settings(conn)
                        recipes = [serialize_recipe(r) for r in conn.execute("SELECT * FROM recipes").fetchall()]
                        generated = auto_fill_week(
                            recipes,
                            ws_str,
                            training_days=set(settings["training_days"]),
                            prefer_high_protein_on_gym_days=bool(body.get("prefer_high_protein", True)),
                            max_effort_on_weekdays=bool(body.get("easy_weekdays", True)),
                        )
                        for entry in generated:
                            conn.execute(
                                """
                                INSERT INTO meal_plan (plan_date, slot, recipe_id, servings, note, cooked, is_leftover)
                                VALUES (?, ?, ?, ?, ?, 0, 0)
                                ON CONFLICT(plan_date, slot) DO UPDATE SET
                                    recipe_id = excluded.recipe_id,
                                    servings = excluded.servings,
                                    note = excluded.note,
                                    cooked = 0,
                                    is_leftover = 0
                                """,
                                (entry["plan_date"], entry["slot"], entry["recipe_id"], entry["servings"], entry["note"]),
                            )
                        self._send_json({"ok": True, "filled": len(generated)})
                        return

                    if path == "/api/grocery/manual":
                        name = str(body.get("name", "")).strip()
                        if not name:
                            self._send_json({"error": "Item name required"}, 400)
                            return
                        try:
                            qty = float(body.get("qty") or 0)
                        except (TypeError, ValueError):
                            qty = 0.0
                        unit = str(body.get("unit") or "").strip()
                        aisle = guess_aisle(name, body.get("aisle"))
                        cur = conn.execute(
                            "INSERT INTO grocery_manual (name, qty, unit, aisle, checked) VALUES (?, ?, ?, ?, 0)",
                            (name, qty, unit, aisle),
                        )
                        row = conn.execute("SELECT * FROM grocery_manual WHERE id = ?", (cur.lastrowid,)).fetchone()
                        self._send_json({"item": dict(row)}, 201)
                        return

                    if path == "/api/grocery/check":
                        key = str(body.get("key", "")).strip()
                        checked = bool(body.get("checked", True))
                        ws_str = _validate_iso_date(body.get("week_start") or current_week_start().isoformat(), "week_start")
                        if not key:
                            self._send_json({"error": "key required"}, 400)
                            return
                        if key.startswith("manual:"):
                            mid = int(key.split(":", 1)[1])
                            conn.execute("UPDATE grocery_manual SET checked = ? WHERE id = ?", (1 if checked else 0, mid))
                        scoped_key = key if "|" in key else f"{ws_str}|{key}"
                        if checked:
                            conn.execute(
                                """
                                INSERT INTO grocery_checks (item_key, week_start, checked_at)
                                VALUES (?, ?, datetime('now'))
                                ON CONFLICT(item_key) DO UPDATE SET
                                    week_start = excluded.week_start,
                                    checked_at = datetime('now')
                                """,
                                (scoped_key, ws_str),
                            )
                        else:
                            conn.execute(
                                "DELETE FROM grocery_checks WHERE item_key = ? OR (item_key = ? AND week_start = ?)",
                                (scoped_key, key, ws_str),
                            )
                        self._send_json({"ok": True, "key": key, "week_start": ws_str, "checked": checked})
                        return

                    if path == "/api/grocery/clear-checked":
                        ws_str = str(body.get("week_start") or "").strip()
                        if ws_str:
                            checked_keys = _get_checked_keys_for_week(conn, ws_str)
                            manual_ids: list[int] = []
                            for ck in checked_keys:
                                if ck.startswith("manual:"):
                                    try:
                                        manual_ids.append(int(ck.split(":", 1)[1]))
                                    except ValueError:
                                        pass
                            if manual_ids:
                                ph = ",".join("?" for _ in manual_ids)
                                conn.execute(f"DELETE FROM grocery_manual WHERE id IN ({ph})", manual_ids)
                            conn.execute(
                                "DELETE FROM grocery_checks WHERE week_start = ? OR item_key LIKE ?",
                                (ws_str, f"{ws_str}|%"),
                            )
                        else:
                            conn.execute("DELETE FROM grocery_manual WHERE checked = 1")
                            conn.execute("DELETE FROM grocery_checks")
                        self._send_json({"ok": True})
                        return

                    if path == "/api/grocery/restock-checked":
                        ws_str = str(body.get("week_start") or current_week_start().isoformat()).strip()
                        checked_keys = _get_checked_keys_for_week(conn, ws_str)
                        manual_rows = {
                            int(r["id"]): str(r["name"]).strip()
                            for r in conn.execute("SELECT id, name FROM grocery_manual").fetchall()
                        }
                        restocked = 0
                        manual_ids_to_delete: list[int] = []
                        for ck in checked_keys:
                            display = ""
                            norm = ""
                            if ck.startswith("auto:"):
                                norm = ck.split(":", 1)[1].strip()
                                display = " ".join(w.capitalize() for w in norm.split()) if norm else ""
                            elif ck.startswith("manual:"):
                                try:
                                    mid = int(ck.split(":", 1)[1])
                                except ValueError:
                                    mid = -1
                                raw_name = manual_rows.get(mid, "")
                                if raw_name:
                                    display = raw_name
                                    norm = normalize_name(raw_name)
                                    manual_ids_to_delete.append(mid)
                            if not norm or not display:
                                continue
                            aisle = guess_aisle(display)
                            conn.execute(
                                """
                                INSERT INTO pantry_items (name, norm_name, aisle, in_stock, is_staple, updated_at)
                                VALUES (?, ?, ?, 1, 0, datetime('now'))
                                ON CONFLICT(norm_name) DO UPDATE SET
                                    in_stock = 1,
                                    updated_at = datetime('now')
                                """,
                                (display, norm, aisle),
                            )
                            restocked += 1
                        if manual_ids_to_delete:
                            placeholders = ",".join("?" for _ in manual_ids_to_delete)
                            conn.execute(f"DELETE FROM grocery_manual WHERE id IN ({placeholders})", manual_ids_to_delete)
                        conn.execute("DELETE FROM grocery_manual WHERE checked = 1")
                        conn.execute(
                            "DELETE FROM grocery_checks WHERE week_start = ? OR item_key LIKE ?",
                            (ws_str, f"{ws_str}|%"),
                        )
                        self._send_json({"ok": True, "restocked": restocked})
                        return

                    if path == "/api/exercises":
                        clean = _clean_exercise_payload(body)
                        cur = conn.execute(
                            """
                            INSERT INTO exercises (
                                name, muscle_group, equipment, is_bodyweight, increment_kg, notes,
                                movement_pattern, primary_muscles_json, secondary_muscles_json,
                                posture_cues_json, execution_steps_json, common_mistakes_json,
                                easy_swap, image_slug, demo_slug, wger_primary_json, wger_secondary_json,
                                stabilizers_json, tempo, target_rir, metric_type, load_mode,
                                is_unilateral, rom_landmarks_json
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                clean["name"],
                                clean["muscle_group"],
                                clean["equipment"],
                                clean["is_bodyweight"],
                                clean["increment_kg"],
                                clean["notes"],
                                clean["movement_pattern"],
                                json.dumps(clean["primary_muscles"]),
                                json.dumps(clean["secondary_muscles"]),
                                json.dumps(clean["posture_cues"]),
                                json.dumps(clean["execution_steps"]),
                                json.dumps(clean["common_mistakes"]),
                                clean["easy_swap"],
                                clean["image_slug"],
                                clean["demo_slug"],
                                json.dumps(clean["wger_primary"]),
                                json.dumps(clean["wger_secondary"]),
                                json.dumps(clean["stabilizers"]),
                                clean["tempo"],
                                clean["target_rir"],
                                clean["metric_type"],
                                clean["load_mode"],
                                clean["is_unilateral"],
                                json.dumps(clean["rom_landmarks"]),
                            ),
                        )
                        row = conn.execute("SELECT * FROM exercises WHERE id = ?", (cur.lastrowid,)).fetchone()
                        self._send_json({"exercise": serialize_exercise(row)}, 201)
                        return

                    if path == "/api/workouts/templates":
                        name = str(body.get("name", "")).strip()
                        if not name:
                            self._send_json({"error": "Template name required"}, 400)
                            return
                        clean_ex = _clean_template_exercises(body.get("exercises", []))
                        cur = conn.execute(
                            """
                            INSERT INTO workout_templates (name, day_hint, focus, est_minutes, exercises_json, is_demo)
                            VALUES (?, ?, ?, ?, ?, 0)
                            """,
                            (
                                name,
                                str(body.get("day_hint", "")).strip(),
                                str(body.get("focus", "")).strip(),
                                max(5, int(body.get("est_minutes") or 45)),
                                json.dumps(clean_ex),
                            ),
                        )
                        ex_by_id = {
                            r["id"]: serialize_exercise(r) for r in conn.execute("SELECT * FROM exercises").fetchall()
                        }
                        row = conn.execute("SELECT * FROM workout_templates WHERE id = ?", (cur.lastrowid,)).fetchone()
                        self._send_json({"template": serialize_template(row, ex_by_id)}, 201)
                        return

                    if path == "/api/workouts/sessions":
                        name = str(body.get("name", "Workout Session")).strip() or "Workout Session"
                        session_date = str(body.get("session_date") or date.today().isoformat()).strip()
                        date.fromisoformat(session_date)
                        tpl_id = body.get("template_id")
                        tpl_id = int(tpl_id) if tpl_id not in (None, "", 0) else None
                        duration_min = max(0, int(body.get("duration_min") or 0))
                        notes = str(body.get("notes", "")).strip()
                        exercises = body.get("exercises", [])

                        cur = conn.execute(
                            """
                            INSERT INTO workout_sessions (template_id, name, session_date, duration_min, notes, is_demo)
                            VALUES (?, ?, ?, ?, ?, 0)
                            """,
                            (tpl_id, name, session_date, duration_min, notes),
                        )
                        sid = cur.lastrowid
                        saved_sets = 0
                        for ex_block in exercises:
                            eid = int(ex_block["exercise_id"])
                            for idx, st in enumerate(ex_block.get("sets", []), start=1):
                                if not st.get("done", True):
                                    continue
                                weight, reps, rpe = _validate_workout_set_values(
                                    st.get("weight_kg"), st.get("reps"), st.get("rpe")
                                )
                                if reps <= 0 and weight <= 0:
                                    continue
                                st_type = st.get("set_type", "working")
                                if st_type not in ("warmup", "working", "amrap"):
                                    st_type = "working"
                                conn.execute(
                                    """
                                    INSERT INTO workout_sets (session_id, exercise_id, set_order, set_type, weight_kg, reps, rpe, done)
                                    VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                                    """,
                                    (sid, eid, idx, st_type, weight, reps, rpe),
                                )
                                saved_sets += 1
                        self._send_json({"id": sid, "saved_sets": saved_sets}, 201)
                        return

                    if path == "/api/backup":
                        info = _create_sqlite_backup(db_path, "app", keep=12)
                        self._send_json({"backup": info, "backups": _list_sqlite_backups(db_path, "app")}, 201)
                        return

                    if path == "/api/import":
                        result = _import_backup_data(conn, body)
                        self._send_json(result, 200)
                        return

                    if path == "/api/demo/clear":
                        conn.execute("DELETE FROM workout_sessions WHERE is_demo = 1")
                        self._send_json({"ok": True})
                        return

                self._send_json({"error": "Endpoint not found"}, 404)
            except sqlite3.IntegrityError as exc:
                self._send_json({"error": f"Duplicate or conflicting record: {exc}"}, 409)
            except (ValueError, TypeError) as exc:
                self._send_json({"error": str(exc)}, 400)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"error": str(exc)}, 500)

        def do_PUT(self) -> None:
            if not self._check_local_origin():
                return
            try:
                path = unquote(urlparse(self.path).path)
                body = self._read_json()
                with get_conn(db_path) as conn:
                    if path == "/api/settings":
                        allowed = {
                            "unit",
                            "theme",
                            "training_days",
                            "default_servings",
                            "hide_pantry_in_grocery",
                            "show_macros",
                            "water_glasses",
                            "posture_resets_today",
                        }
                        validated_updates: list[tuple[str, str]] = []
                        for k, v in body.items():
                            if k not in allowed:
                                continue
                            if k == "unit":
                                s = str(v).strip().lower()
                                if s not in ("kg", "lb"):
                                    raise ValueError("unit must be 'kg' or 'lb'")
                                val = s
                            elif k == "theme":
                                s = str(v).strip().lower()
                                if s not in ("light", "dark"):
                                    raise ValueError("theme must be 'light' or 'dark'")
                                val = s
                            elif k == "training_days":
                                if not isinstance(v, list) or not all(
                                    isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6 for d in v
                                ):
                                    raise ValueError("training_days must be a list of integers from 0 to 6")
                                val = json.dumps(sorted(set(v)))
                            elif k == "default_servings":
                                if isinstance(v, bool) or not isinstance(v, int) or not (1 <= v <= 16):
                                    raise ValueError("default_servings must be an integer between 1 and 16")
                                val = str(v)
                            elif k in ("water_glasses", "posture_resets_today"):
                                if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                                    raise ValueError(f"{k} must be a non-negative integer")
                                val = str(v)
                            elif k in ("hide_pantry_in_grocery", "show_macros"):
                                if not isinstance(v, bool):
                                    raise ValueError(f"{k} must be a boolean")
                                val = "true" if v else "false"
                            else:
                                val = _setting_value_to_str(v)
                            validated_updates.append((k, val))

                        if "water_glasses" in body or "posture_resets_today" in body:
                            conn.execute(
                                "INSERT INTO settings (key, value) VALUES ('water_date', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                                (date.today().isoformat(),),
                            )
                        for k, val in validated_updates:
                            conn.execute(
                                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                                (k, val),
                            )
                        self._send_json(_get_settings(conn))
                        return

                    if path.startswith("/api/recipes/"):
                        rid = _parse_int_id(path)
                        existing = conn.execute("SELECT * FROM recipes WHERE id = ?", (rid,)).fetchone()
                        if not existing:
                            self._send_json({"error": "Recipe not found"}, 404)
                            return
                        title = str(body.get("title", existing["title"])).strip()
                        if not title:
                            self._send_json({"error": "Recipe title is required"}, 400)
                            return
                        ings = normalize_ingredient_list(
                            body.get("ingredients", json.loads(existing["ingredients_json"]))
                        )
                        steps = [
                            str(s).strip()
                            for s in body.get("steps", json.loads(existing["steps_json"]))
                            if str(s).strip()
                        ]
                        tags = [
                            str(t).strip()
                            for t in body.get("tags", json.loads(existing["tags_json"]))
                            if str(t).strip()
                        ]
                        effort = body.get("effort", existing["effort"])
                        if effort not in ("lazy", "normal", "weekend"):
                            effort = existing["effort"]
                        existing_d = dict(existing)
                        protein_g = (
                            _parse_optional_macro(body["protein_g"], allow_zero=False)
                            if "protein_g" in body
                            else existing_d.get("protein_g")
                        )
                        kcal = (
                            _parse_optional_macro(body["kcal"], allow_zero=False)
                            if "kcal" in body
                            else existing_d.get("kcal")
                        )
                        carbs_g = (
                            _parse_optional_macro(body["carbs_g"], allow_zero=True)
                            if "carbs_g" in body
                            else existing_d.get("carbs_g")
                        )
                        fat_g = (
                            _parse_optional_macro(body["fat_g"], allow_zero=True)
                            if "fat_g" in body
                            else existing_d.get("fat_g")
                        )

                        conn.execute(
                            """
                            UPDATE recipes
                            SET title = ?, description = ?, effort = ?, prep_min = ?, cook_min = ?,
                                servings = ?, protein_g = ?, kcal = ?, carbs_g = ?, fat_g = ?,
                                tags_json = ?, ingredients_json = ?, steps_json = ?, notes = ?, is_demo = 0
                            WHERE id = ?
                            """,
                            (
                                title,
                                str(body.get("description", existing["description"])).strip(),
                                effort,
                                max(0, int(body.get("prep_min", existing["prep_min"]))),
                                max(0, int(body.get("cook_min", existing["cook_min"]))),
                                max(1, int(body.get("servings", existing["servings"]))),
                                protein_g,
                                kcal,
                                carbs_g,
                                fat_g,
                                json.dumps(tags),
                                json.dumps(ings),
                                json.dumps(steps),
                                str(body.get("notes", existing["notes"] or "")).strip(),
                                rid,
                            ),
                        )
                        row = conn.execute("SELECT * FROM recipes WHERE id = ?", (rid,)).fetchone()
                        self._send_json({"recipe": serialize_recipe(row)})
                        return

                    if path.startswith("/api/pantry/"):
                        pid = _parse_int_id(path)
                        in_stock = 1 if body.get("in_stock", True) else 0
                        conn.execute(
                            "UPDATE pantry_items SET in_stock = ?, updated_at = datetime('now') WHERE id = ?",
                            (in_stock, pid),
                        )
                        row = conn.execute("SELECT * FROM pantry_items WHERE id = ?", (pid,)).fetchone()
                        if not row:
                            self._send_json({"error": "Not found"}, 404)
                            return
                        self._send_json({"item": dict(row)})
                        return

                    if path.startswith("/api/plan/"):
                        pid = _parse_int_id(path)
                        existing = conn.execute("SELECT * FROM meal_plan WHERE id = ?", (pid,)).fetchone()
                        if not existing:
                            self._send_json({"error": "Plan entry not found"}, 404)
                            return
                        cooked = (1 if body["cooked"] else 0) if "cooked" in body else existing["cooked"]
                        is_leftover = (
                            (1 if body["is_leftover"] else 0) if "is_leftover" in body else existing["is_leftover"]
                        )
                        servings = max(1, int(body["servings"])) if "servings" in body else existing["servings"]
                        note = str(body["note"]).strip() if "note" in body else (existing["note"] or "")
                        conn.execute(
                            "UPDATE meal_plan SET cooked = ?, is_leftover = ?, servings = ?, note = ? WHERE id = ?",
                            (cooked, is_leftover, servings, note, pid),
                        )
                        self._send_json(
                            {
                                "ok": True,
                                "id": pid,
                                "cooked": bool(cooked),
                                "is_leftover": bool(is_leftover),
                                "servings": servings,
                            }
                        )
                        return

                    if path.startswith("/api/exercises/"):
                        eid = _parse_int_id(path)
                        ex_row = conn.execute("SELECT * FROM exercises WHERE id = ?", (eid,)).fetchone()
                        if not ex_row:
                            self._send_json({"error": "Exercise not found"}, 404)
                            return
                        existing = serialize_exercise(ex_row)
                        clean = _clean_exercise_payload(body, existing=existing)
                        conn.execute(
                            """
                            UPDATE exercises
                            SET name = ?, muscle_group = ?, equipment = ?, is_bodyweight = ?, increment_kg = ?,
                                notes = ?, movement_pattern = ?, primary_muscles_json = ?, secondary_muscles_json = ?,
                                posture_cues_json = ?, execution_steps_json = ?, common_mistakes_json = ?,
                                easy_swap = ?, image_slug = ?, demo_slug = ?, wger_primary_json = ?,
                                wger_secondary_json = ?, stabilizers_json = ?, tempo = ?, target_rir = ?,
                                metric_type = ?, load_mode = ?, is_unilateral = ?, rom_landmarks_json = ?,
                                is_customized = 1
                            WHERE id = ?
                            """,
                            (
                                clean["name"],
                                clean["muscle_group"],
                                clean["equipment"],
                                clean["is_bodyweight"],
                                clean["increment_kg"],
                                clean["notes"],
                                clean["movement_pattern"],
                                json.dumps(clean["primary_muscles"]),
                                json.dumps(clean["secondary_muscles"]),
                                json.dumps(clean["posture_cues"]),
                                json.dumps(clean["execution_steps"]),
                                json.dumps(clean["common_mistakes"]),
                                clean["easy_swap"],
                                clean["image_slug"],
                                clean["demo_slug"],
                                json.dumps(clean["wger_primary"]),
                                json.dumps(clean["wger_secondary"]),
                                json.dumps(clean["stabilizers"]),
                                clean["tempo"],
                                clean["target_rir"],
                                clean["metric_type"],
                                clean["load_mode"],
                                clean["is_unilateral"],
                                json.dumps(clean["rom_landmarks"]),
                                eid,
                            ),
                        )
                        updated = conn.execute("SELECT * FROM exercises WHERE id = ?", (eid,)).fetchone()
                        self._send_json({"exercise": serialize_exercise(updated)})
                        return

                    if path.startswith("/api/workouts/templates/"):
                        tid = _parse_int_id(path)
                        existing = conn.execute("SELECT * FROM workout_templates WHERE id = ?", (tid,)).fetchone()
                        if not existing:
                            self._send_json({"error": "Template not found"}, 404)
                            return
                        name = str(body.get("name", existing["name"])).strip()
                        if not name:
                            self._send_json({"error": "Template name required"}, 400)
                            return
                        clean_ex = (
                            _clean_template_exercises(body["exercises"])
                            if "exercises" in body
                            else json.loads(existing["exercises_json"] or "[]")
                        )
                        conn.execute(
                            """
                            UPDATE workout_templates
                            SET name = ?, day_hint = ?, focus = ?, est_minutes = ?, exercises_json = ?, is_demo = 0
                            WHERE id = ?
                            """,
                            (
                                name,
                                str(body.get("day_hint", existing["day_hint"] or "")).strip(),
                                str(body.get("focus", existing["focus"] or "")).strip(),
                                max(5, int(body.get("est_minutes", existing["est_minutes"]))),
                                json.dumps(clean_ex),
                                tid,
                            ),
                        )
                        ex_by_id = {
                            r["id"]: serialize_exercise(r) for r in conn.execute("SELECT * FROM exercises").fetchall()
                        }
                        row = conn.execute("SELECT * FROM workout_templates WHERE id = ?", (tid,)).fetchone()
                        self._send_json({"template": serialize_template(row, ex_by_id)})
                        return

                    if path.startswith("/api/workouts/sessions/"):
                        sid = _parse_int_id(path)
                        existing = conn.execute("SELECT * FROM workout_sessions WHERE id = ?", (sid,)).fetchone()
                        if not existing:
                            self._send_json({"error": "Workout session not found"}, 404)
                            return
                        name = str(body.get("name", existing["name"])).strip() or existing["name"]
                        session_date = str(body.get("session_date", existing["session_date"])).strip()
                        date.fromisoformat(session_date)
                        duration_min = max(0, int(body.get("duration_min", existing["duration_min"] or 0)))
                        notes = str(body.get("notes", existing["notes"] or "")).strip()

                        conn.execute(
                            """
                            UPDATE workout_sessions
                            SET name = ?, session_date = ?, duration_min = ?, notes = ?, is_demo = 0
                            WHERE id = ?
                            """,
                            (name, session_date, duration_min, notes, sid),
                        )

                        saved_sets = None
                        if "exercises" in body:
                            conn.execute("DELETE FROM workout_sets WHERE session_id = ?", (sid,))
                            saved_sets = 0
                            for ex_block in body.get("exercises", []):
                                eid = int(ex_block["exercise_id"])
                                for idx, st in enumerate(ex_block.get("sets", []), start=1):
                                    if not st.get("done", True):
                                        continue
                                    weight, reps, rpe = _validate_workout_set_values(
                                        st.get("weight_kg"), st.get("reps"), st.get("rpe")
                                    )
                                    if reps <= 0 and weight <= 0:
                                        continue
                                    st_type = st.get("set_type", "working")
                                    if st_type not in ("warmup", "working", "amrap"):
                                        st_type = "working"
                                    conn.execute(
                                        """
                                        INSERT INTO workout_sets (session_id, exercise_id, set_order, set_type, weight_kg, reps, rpe, done)
                                        VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                                        """,
                                        (sid, eid, idx, st_type, weight, reps, rpe),
                                    )
                                    saved_sets += 1

                        ex_by_id = {
                            r["id"]: serialize_exercise(r) for r in conn.execute("SELECT * FROM exercises").fetchall()
                        }
                        s_row = conn.execute("SELECT * FROM workout_sessions WHERE id = ?", (sid,)).fetchone()
                        session_obj = _serialize_session(conn, s_row, ex_by_id)
                        self._send_json(
                            {
                                "id": sid,
                                "saved_sets": saved_sets if saved_sets is not None else session_obj["working_sets_count"],
                                "session": session_obj,
                            }
                        )
                        return

                self._send_json({"error": "Endpoint not found"}, 404)
            except sqlite3.IntegrityError as exc:
                self._send_json({"error": f"Duplicate or conflicting record: {exc}"}, 409)
            except (ValueError, TypeError) as exc:
                self._send_json({"error": str(exc)}, 400)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"error": str(exc)}, 500)

        def do_DELETE(self) -> None:
            if not self._check_local_origin():
                return
            try:
                path = unquote(urlparse(self.path).path)
                media_to_remove: str | None = None
                del_response: tuple[dict[str, Any], int] | None = None
                with get_conn(db_path) as conn:
                    if path.startswith("/api/recipes/"):
                        rid = _parse_int_id(path)
                        conn.execute("DELETE FROM recipes WHERE id = ?", (rid,))
                        self._send_json({"deleted": True})
                        return
                    if path.startswith("/api/pantry/"):
                        pid = _parse_int_id(path)
                        conn.execute("DELETE FROM pantry_items WHERE id = ?", (pid,))
                        self._send_json({"deleted": True})
                        return
                    if path.startswith("/api/grocery/manual/"):
                        mid = _parse_int_id(path)
                        conn.execute("DELETE FROM grocery_manual WHERE id = ?", (mid,))
                        conn.execute(
                            "DELETE FROM grocery_checks WHERE item_key = ? OR item_key LIKE ?",
                            (f"manual:{mid}", f"%|manual:{mid}"),
                        )
                        self._send_json({"deleted": True})
                        return
                    if path.startswith("/api/exercises/") and path.endswith("/media"):
                        m = re.fullmatch(r"/api/exercises/(\d+)/media", path)
                        if not m:
                            self._send_json({"error": "Invalid exercise ID"}, 400)
                            return
                        eid = int(m.group(1))
                        ex_row = conn.execute("SELECT * FROM exercises WHERE id = ?", (eid,)).fetchone()
                        if not ex_row:
                            self._send_json({"error": "Exercise not found"}, 404)
                            return
                        media_to_remove = dict(ex_row).get("custom_media") or ""
                        conn.execute("UPDATE exercises SET custom_media = '' WHERE id = ?", (eid,))
                        updated = conn.execute("SELECT * FROM exercises WHERE id = ?", (eid,)).fetchone()
                        del_response = ({"ok": True, "deleted": True, "exercise": serialize_exercise(updated)}, 200)
                    elif path.startswith("/api/exercises/"):
                        eid = _parse_int_id(path)
                        ex_row = conn.execute("SELECT * FROM exercises WHERE id = ?", (eid,)).fetchone()
                        if not ex_row:
                            self._send_json({"error": "Exercise not found"}, 404)
                            return
                        prev_media = dict(ex_row).get("custom_media") or ""
                        cur = conn.execute("DELETE FROM exercises WHERE id = ?", (eid,))
                        if cur.rowcount == 0:
                            self._send_json({"error": "Exercise not found"}, 404)
                            return
                        media_to_remove = prev_media
                        del_response = ({"deleted": True}, 200)
                    elif path.startswith("/api/workouts/templates/"):
                        tid = _parse_int_id(path)
                        conn.execute("DELETE FROM workout_templates WHERE id = ?", (tid,))
                        self._send_json({"deleted": True})
                        return
                    elif path.startswith("/api/workouts/sessions/"):
                        sid = _parse_int_id(path)
                        conn.execute("DELETE FROM workout_sessions WHERE id = ?", (sid,))
                        self._send_json({"deleted": True})
                        return
                if del_response is not None:
                    if media_to_remove:
                        _remove_custom_media_file(media_to_remove)
                    self._send_json(del_response[0], del_response[1])
                    return
                self._send_json({"error": "Endpoint not found"}, 404)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"error": str(exc)}, 500)

    return Handler


def run_server(port: int = 8761, db_path: Path = DEFAULT_DB_PATH) -> None:
    init_db(db_path)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(db_path))
    print(f"Daily Fuel & Iron running at http://127.0.0.1:{port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        server.server_close()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8761
    run_server(port)
