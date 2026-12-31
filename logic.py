"""Pure deterministic business logic for Daily Fuel & Iron.

Covers ingredient normalization, fridge-to-recipe matching, smart grocery list
merging with aisle categorization and pantry deduction, week auto-planning,
workout progression / estimated 1RM, warm-up ramps, and barbell plate loading.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

# Canonical supermarket aisles in walk order
AISLE_ORDER = [
    "Produce",
    "Meat & Seafood",
    "Dairy & Eggs",
    "Bakery",
    "Pantry & Dry Goods",
    "Spices & Sauces",
    "Frozen",
    "Drinks & Snacks",
    "Household",
    "Other",
]

# Synonym / alias normalization for smarter fridge matching & grocery merging
INGREDIENT_ALIASES = {
    "scallion": "green onion",
    "scallions": "green onion",
    "spring onion": "green onion",
    "spring onions": "green onion",
    "green onions": "green onion",
    "garlic clove": "garlic",
    "garlic cloves": "garlic",
    "clove garlic": "garlic",
    "cloves garlic": "garlic",
    "egg": "eggs",
    "chicken breasts": "chicken breast",
    "chicken thighs": "chicken thigh",
    "beef mince": "ground beef",
    "minced beef": "ground beef",
    "mince": "ground beef",
    "coriander": "cilantro",
    "bell peppers": "bell pepper",
    "capsicum": "bell pepper",
    "red capsicum": "bell pepper",
    "tomatoes": "tomato",
    "cherry tomatoes": "cherry tomato",
    "potatoes": "potato",
    "sweet potatoes": "sweet potato",
    "onions": "onion",
    "yellow onion": "onion",
    "brown onion": "onion",
    "red onions": "red onion",
    "carrots": "carrot",
    "mushrooms": "mushroom",
    "avocados": "avocado",
    "limes": "lime",
    "lemons": "lemon",
    "tortillas": "tortilla",
    "wraps": "tortilla",
    "noodles": "noodle",
    "soya sauce": "soy sauce",
    "evoo": "olive oil",
    "extra virgin olive oil": "olive oil",
    "greek yoghurt": "greek yogurt",
    "yoghurt": "greek yogurt",
    "tinned tomatoes": "canned tomato",
    "canned tomatoes": "canned tomato",
    "crushed tomatoes": "canned tomato",
    "diced tomatoes": "canned tomato",
    "black beans": "canned black beans",
    "chickpeas": "canned chickpeas",
    "rolled oats": "oats",
}

UNIT_ALIASES = {
    "g": "g",
    "gram": "g",
    "grams": "g",
    "kg": "kg",
    "kilogram": "kg",
    "ml": "ml",
    "milliliter": "ml",
    "l": "l",
    "liter": "l",
    "litre": "l",
    "tbsp": "tbsp",
    "tablespoon": "tbsp",
    "tablespoons": "tbsp",
    "tsp": "tsp",
    "teaspoon": "tsp",
    "teaspoons": "tsp",
    "cup": "cup",
    "cups": "cup",
    "clove": "clove",
    "cloves": "clove",
    "can": "can",
    "cans": "can",
    "tin": "can",
    "tins": "can",
    "pack": "pack",
    "packet": "pack",
    "bunch": "bunch",
    "slice": "slice",
    "slices": "slice",
    "piece": "pcs",
    "pieces": "pcs",
    "pcs": "pcs",
    "pc": "pcs",
    "whole": "pcs",
    "large": "pcs",
    "medium": "pcs",
    "small": "pcs",
    "pinch": "pinch",
    "": "",
}

# Unit conversion into a common base within compatible dimensions
UNIT_CONVERSION = {
    "kg": ("g", 1000.0),
    "g": ("g", 1.0),
    "l": ("ml", 1000.0),
    "ml": ("ml", 1.0),
}

# Broad single-word protein/grain/veg tokens allowed to match a specific cut in Fridge Matcher
BROAD_FRIDGE_PARENTS = {
    "chicken",
    "beef",
    "pork",
    "lamb",
    "turkey",
    "salmon",
    "tuna",
    "fish",
    "shrimp",
    "prawn",
    "tofu",
    "steak",
    "rice",
    "pasta",
    "noodle",
    "tomato",
    "mushroom",
    "pepper",
    "broccoli",
    "avocado",
    "cheese",
    "yogurt",
    "bean",
    "bread",
}

# Modifiers that change an ingredient into a completely different item (never broad-matched)
TRANSFORMING_MODIFIERS = {
    "powder",
    "sauce",
    "oil",
    "vinegar",
    "stock",
    "broth",
    "paste",
    "flakes",
    "flake",
    "seasoning",
    "salt",
    "syrup",
    "extract",
    "milk",
    "cream",
    "butter",
    "water",
    "juice",
    "sweet",
    "green",
    "spring",
    "black",
    "coconut",
    "sesame",
    "olive",
    "peanut",
    "oyster",
    "soy",
    "chili",
    "chilli",
    "garam",
    "curry",
}

AISLE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    (
        "Meat & Seafood",
        (
            "chicken",
            "beef",
            "pork",
            "lamb",
            "turkey",
            "salmon",
            "tuna",
            "shrimp",
            "prawn",
            "fish",
            "bacon",
            "sausage",
            "steak",
            "mince",
            "tofu",
            "tempeh",
        ),
    ),
    (
        "Dairy & Eggs",
        (
            "milk",
            "cheese",
            "butter",
            "yogurt",
            "yoghurt",
            "cream",
            "eggs",
            "egg",
            "parmesan",
            "mozzarella",
            "feta",
            "cheddar",
            "halloumi",
            "sour cream",
        ),
    ),
    (
        "Produce",
        (
            "onion",
            "garlic",
            "ginger",
            "tomato",
            "potato",
            "carrot",
            "broccoli",
            "spinach",
            "lettuce",
            "cucumber",
            "pepper",
            "capsicum",
            "zucchini",
            "courgette",
            "mushroom",
            "avocado",
            "lemon",
            "lime",
            "banana",
            "apple",
            "berry",
            "berries",
            "cilantro",
            "coriander",
            "parsley",
            "basil",
            "chilli",
            "chili",
            "jalapeno",
            "cabbage",
            "bok choy",
            "green bean",
            "asparagus",
            "corn",
            "celery",
            "scallion",
            "herb",
            "edamame",
        ),
    ),
    (
        "Bakery",
        (
            "bread",
            "sourdough",
            "bun",
            "roll",
            "tortilla",
            "wrap",
            "pita",
            "naan",
            "bagel",
            "english muffin",
        ),
    ),
    (
        "Frozen",
        (
            "frozen",
            "ice cream",
            "dumpling",
            "gyoza",
            "frozen pea",
            "frozen berry",
        ),
    ),
    (
        "Spices & Sauces",
        (
            "soy sauce",
            "fish sauce",
            "oyster sauce",
            "sriracha",
            "hot sauce",
            "olive oil",
            "sesame oil",
            "oil",
            "vinegar",
            "honey",
            "maple",
            "salt",
            "peppercorn",
            "black pepper",
            "paprika",
            "cumin",
            "oregano",
            "thyme",
            "curry powder",
            "curry paste",
            "chili flakes",
            "chilli flakes",
            "garam masala",
            "cinnamon",
            "mustard",
            "mayo",
            "mayonnaise",
            "ketchup",
            "pesto",
            "salsa",
            "miso",
            "gochujang",
            "tahini",
            "peanut butter",
            "stock",
            "broth",
            "bbq",
            "worcestershire",
            "teriyaki",
        ),
    ),
    (
        "Pantry & Dry Goods",
        (
            "rice",
            "pasta",
            "spaghetti",
            "penne",
            "noodle",
            "ramen",
            "udon",
            "oats",
            "flour",
            "sugar",
            "bean",
            "chickpea",
            "lentil",
            "canned",
            "coconut milk",
            "quinoa",
            "couscous",
            "breadcrumb",
            "panko",
            "nut",
            "almond",
            "walnut",
            "cashew",
            "seed",
            "sesame",
            "chia",
            "protein powder",
            "whey",
            "granola",
            "cracker",
            "cereal",
            "passata",
            "tomato paste",
        ),
    ),
    (
        "Drinks & Snacks",
        (
            "coffee",
            "tea",
            "juice",
            "sparkling",
            "soda",
            "water",
            "chip",
            "chocolate",
            "popcorn",
            "bar",
        ),
    ),
    (
        "Household",
        (
            "paper towel",
            "toilet paper",
            "dish soap",
            "sponge",
            "foil",
            "wrap film",
            "laundry",
            "bin bag",
            "trash bag",
            "toothpaste",
            "shampoo",
            "detergent",
        ),
    ),
]


def normalize_name(raw: str) -> str:
    """Normalize an ingredient name for matching and deduplication."""
    s = (raw or "").strip().lower()
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[^a-z0-9\s-]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if s in INGREDIENT_ALIASES:
        return INGREDIENT_ALIASES[s]
    # Remove simple leading adjectives for matching only
    s_stripped = re.sub(
        r"^(fresh|dried|frozen|chopped|diced|sliced|minced|large|small|medium|ripe|lean|boneless|skinless)\s+",
        "",
        s,
    )
    if s_stripped in INGREDIENT_ALIASES:
        return INGREDIENT_ALIASES[s_stripped]
    # Handle -ies -> -y plurals (berries -> berry, cherries -> cherry)
    if s_stripped.endswith("ies") and len(s_stripped) > 4:
        singular = s_stripped[:-3] + "y"
        if singular in INGREDIENT_ALIASES:
            return INGREDIENT_ALIASES[singular]
        return singular
    # Basic singular fallback for trailing 's', preserving -ss/-us/-is/-os and oats
    if (
        s_stripped.endswith("s")
        and len(s_stripped) > 4
        and not s_stripped.endswith(("ss", "us", "is", "os"))
        and not re.search(r"\boats$", s_stripped)
    ):
        singular = s_stripped[:-1]
        if singular in INGREDIENT_ALIASES:
            return INGREDIENT_ALIASES[singular]
        return singular
    return s_stripped or s


def normalize_unit(unit: str) -> str:
    u = (unit or "").strip().lower().rstrip(".")
    return UNIT_ALIASES.get(u, u)


def guess_aisle(name: str, explicit_aisle: str | None = None) -> str:
    if explicit_aisle and explicit_aisle in AISLE_ORDER:
        return explicit_aisle
    low = (name or "").lower().strip()
    if not low:
        return "Other"
    # Check specific compound categories before generic substrings ("peanut butter", "ice cream", "eggplant", "butternut squash", "pepperoni", "popcorn")
    if any(re.search(r"\b" + re.escape(tok) + r"\b", low) for tok in ("frozen", "ice cream", "gelato", "sorbet", "edamame")):
        return "Frozen"
    if any(re.search(r"\b" + re.escape(tok) + r"\b", low) for tok in ("peanut butter", "almond butter", "tahini", "nutella", "jam", "honey", "maple syrup", "mayo", "mayonnaise", "mustard", "ketchup")):
        return "Spices & Sauces"
    if any(re.search(r"\b" + re.escape(tok) + r"\b", low) for tok in ("eggplant", "aubergine", "butternut", "squash", "sweet potato")):
        return "Produce"
    if any(re.search(r"\b" + re.escape(tok) + r"\b", low) for tok in ("pepperoni", "salami", "prosciutto", "chorizo")):
        return "Meat & Seafood"
    if any(re.search(r"\b" + re.escape(tok) + r"\b", low) for tok in ("egg noodle", "egg noodles")):
        return "Pantry & Dry Goods"
    if re.search(r"\bgarlic bread\b", low):
        return "Bakery"
    if any(re.search(r"\b" + re.escape(tok) + r"\b", low) for tok in ("cayenne pepper", "white pepper")):
        return "Spices & Sauces"
    if any(re.search(r"\b" + re.escape(tok) + r"\b", low) for tok in ("popcorn", "chips", "crackers", "pretzels", "nuts", "almonds", "chocolate")):
        return "Drinks & Snacks"
    if any(
        tok in low
        for tok in (
            "sauce",
            "oil",
            "powder",
            "paste",
            "vinegar",
            "seasoning",
            "flakes",
            "dried ",
            "ground cumin",
            "black pepper",
            "stock",
            "broth",
        )
    ):
        return "Spices & Sauces"
    if any(tok in low for tok in ("canned", "tinned", "tin ")):
        return "Pantry & Dry Goods"
    for aisle, keywords in AISLE_KEYWORDS:
        for kw in keywords:
            if re.search(r"\b" + re.escape(kw) + r"\b", low):
                return aisle
    return "Other"


def _ingredient_matches(have_norm: str, need_norm: str, allow_broad_have: bool = True) -> bool:
    """Match an available ingredient against a required recipe ingredient.

    Exact normalized matches always succeed. Broad fridge tokens (e.g. "chicken"
    matching "chicken thigh") are only allowed when `allow_broad_have=True`, the
    `have_norm` is a broad protein/grain/veg parent word, and `need_norm` does
    not contain transforming modifiers (e.g. "stock", "powder", "vinegar").
    Compound pantry items (e.g. "garlic powder", "green onion", "sweet potato")
    NEVER match simpler whole ingredients ("garlic", "onion", "potato").
    """
    if not have_norm or not need_norm:
        return False
    if have_norm == need_norm:
        return True
    if not allow_broad_have:
        return False
    have_tokens = set(have_norm.split())
    need_tokens = set(need_norm.split())
    if (
        len(have_tokens) == 1
        and have_norm in BROAD_FRIDGE_PARENTS
        and have_tokens.issubset(need_tokens)
    ):
        extra_need = need_tokens - have_tokens
        if extra_need and not (extra_need & TRANSFORMING_MODIFIERS):
            return True
    return False


def match_recipes_to_pantry(
    recipes: list[dict[str, Any]],
    have_items: list[str],
    pantry_items: list[str] | None = None,
    max_minutes: int | None = None,
    effort: str | None = None,
) -> list[dict[str, Any]]:
    """Rank recipes by how well they match what the user currently has."""
    combined_have = [normalize_name(x) for x in (have_items or []) if x and x.strip()]
    pantry_norms = [normalize_name(x) for x in (pantry_items or []) if x and x.strip()]

    results: list[dict[str, Any]] = []
    for recipe in recipes:
        total_min = int(recipe.get("prep_min", 0)) + int(recipe.get("cook_min", 0))
        if max_minutes is not None and total_min > max_minutes:
            continue
        if effort and effort != "all" and recipe.get("effort") != effort:
            continue

        ings = [ing for ing in recipe.get("ingredients", []) if not ing.get("optional")]
        if not ings:
            continue

        matched_user: list[str] = []
        matched_pantry: list[str] = []
        missing: list[str] = []

        for ing in ings:
            raw_name = str(ing.get("name", "")).strip()
            norm = normalize_name(raw_name)
            if any(_ingredient_matches(h, norm, allow_broad_have=True) for h in combined_have):
                matched_user.append(raw_name)
            elif any(_ingredient_matches(p, norm, allow_broad_have=False) for p in pantry_norms):
                matched_pantry.append(raw_name)
            else:
                missing.append(raw_name)

        total_required = len(ings)
        matched_count = len(matched_user) + len(matched_pantry)
        coverage = matched_count / total_required if total_required else 0.0

        # Non-pantry ingredients needed — rewards recipes using items user typed in fridge
        non_pantry_needed = len(matched_user) + len(missing)
        user_hit_ratio = (len(matched_user) / non_pantry_needed) if non_pantry_needed else 1.0

        if len(missing) == 0:
            status = "ready"
        elif len(missing) <= 2:
            status = "almost"
        else:
            status = "need_shop"

        results.append(
            {
                **recipe,
                "total_min": total_min,
                "match": {
                    "status": status,
                    "coverage_pct": round(coverage * 100),
                    "user_hit_count": len(matched_user),
                    "pantry_hit_count": len(matched_pantry),
                    "missing_count": len(missing),
                    "matched_user": matched_user,
                    "matched_pantry": matched_pantry,
                    "missing": missing,
                    "sort_score": (
                        0 if status == "ready" else (1 if status == "almost" else 2),
                        len(missing),
                        -user_hit_ratio,
                        -coverage,
                        total_min,
                    ),
                },
            }
        )

    # Sort best matches first (strip tuple before returning JSON)
    results.sort(key=lambda r: r["match"]["sort_score"])
    for r in results:
        r["match"].pop("sort_score", None)
    return results


def _format_qty(qty: float) -> str:
    if qty <= 0:
        return ""
    if abs(qty - round(qty)) < 0.01:
        return str(int(round(qty)))
    rounded = round(qty, 2)
    return f"{rounded:g}"


def _format_amount_parts(parts: list[tuple[float, str]]) -> str:
    """Combine compatible quantities and format cleanly for display."""
    by_unit: dict[str, float] = defaultdict(float)
    uncounted = False
    for qty, raw_unit in parts:
        unit = normalize_unit(raw_unit)
        if qty is None or qty <= 0:
            uncounted = True
            continue
        if unit in UNIT_CONVERSION:
            base_unit, factor = UNIT_CONVERSION[unit]
            by_unit[base_unit] += float(qty) * factor
        else:
            by_unit[unit] += float(qty)

    tokens: list[str] = []
    for unit, total in by_unit.items():
        if unit == "g" and total >= 1000:
            tokens.append(f"{_format_qty(total / 1000)} kg")
        elif unit == "ml" and total >= 1000:
            tokens.append(f"{_format_qty(total / 1000)} L")
        elif unit == "":
            tokens.append(_format_qty(total))
        else:
            tokens.append(f"{_format_qty(total)} {unit}")
    if not tokens and uncounted:
        return ""
    return " + ".join(tokens)


def build_grocery_list(
    plan_entries: list[dict[str, Any]],
    recipes_by_id: dict[int, dict[str, Any]],
    pantry_items: list[dict[str, Any]],
    manual_items: list[dict[str, Any]],
    checked_keys: set[str],
    hide_pantry: bool = True,
) -> dict[str, Any]:
    """Merge meal-plan ingredients + manual items into an aisle-grouped shopping list."""
    pantry_available = {
        normalize_name(p["name"])
        for p in pantry_items
        if p.get("in_stock", 1)
    }

    grouped: dict[str, dict[str, Any]] = {}
    skipped_pantry: list[dict[str, Any]] = []

    for entry in plan_entries:
        if entry.get("is_leftover"):
            continue
        recipe_id = entry.get("recipe_id")
        if not recipe_id or recipe_id not in recipes_by_id:
            continue
        recipe = recipes_by_id[recipe_id]
        base_servings = max(1, int(recipe.get("servings") or 1))
        planned_servings = max(1, int(entry.get("servings") or base_servings))
        scale = planned_servings / base_servings
        recipe_title = recipe.get("title", "Meal")

        for ing in recipe.get("ingredients", []):
            raw_name = str(ing.get("name", "")).strip()
            if not raw_name:
                continue
            norm = normalize_name(raw_name)
            is_in_pantry = any(_ingredient_matches(p, norm, allow_broad_have=False) for p in pantry_available)
            aisle = guess_aisle(raw_name, ing.get("aisle"))
            qty = float(ing.get("qty") or 0) * scale
            unit = str(ing.get("unit") or "").strip()

            key = f"auto:{norm}"
            if is_in_pantry and hide_pantry:
                skipped_pantry.append(
                    {
                        "key": key,
                        "name": raw_name,
                        "norm": norm,
                        "recipe": recipe_title,
                    }
                )
                continue

            if key not in grouped:
                grouped[key] = {
                    "key": key,
                    "name": raw_name,
                    "norm": norm,
                    "aisle": aisle,
                    "parts": [],
                    "sources": defaultdict(int),
                    "is_manual": False,
                    "manual_id": None,
                    "in_pantry": is_in_pantry,
                    "checked": key in checked_keys,
                    "optional": bool(ing.get("optional")),
                }
            else:
                if not ing.get("optional"):
                    grouped[key]["optional"] = False
            grouped[key]["parts"].append((qty, unit))
            grouped[key]["sources"][recipe_title] += 1

    # Add manual items
    for m in manual_items:
        mid = m["id"]
        raw_name = str(m["name"]).strip()
        key = f"manual:{mid}"
        qty = float(m.get("qty") or 0)
        unit = str(m.get("unit") or "").strip()
        aisle = guess_aisle(raw_name, m.get("aisle"))
        grouped[key] = {
            "key": key,
            "name": raw_name,
            "norm": normalize_name(raw_name),
            "aisle": aisle,
            "parts": [(qty, unit)] if (qty > 0 or unit) else [],
            "sources": {"Added manually": 1},
            "is_manual": True,
            "manual_id": mid,
            "in_pantry": False,
            "checked": key in checked_keys,
            "optional": False,
        }

    # Format into aisle buckets
    buckets: dict[str, list[dict[str, Any]]] = {a: [] for a in AISLE_ORDER}
    total_items = 0
    checked_count = 0

    for item in grouped.values():
        amount_display = _format_amount_parts(item["parts"])
        source_labels = [
            f"{title} ×{cnt}" if cnt > 1 else title
            for title, cnt in item["sources"].items()
        ]
        out = {
            "key": item["key"],
            "name": item["name"],
            "aisle": item["aisle"],
            "amount": amount_display,
            "sources": source_labels,
            "is_manual": item["is_manual"],
            "manual_id": item["manual_id"],
            "in_pantry": item["in_pantry"],
            "checked": item["checked"],
            "optional": item["optional"],
        }
        aisle = item["aisle"] if item["aisle"] in buckets else "Other"
        buckets[aisle].append(out)
        total_items += 1
        if out["checked"]:
            checked_count += 1

    # Deduplicate skipped pantry preview
    unique_skipped: dict[str, dict[str, Any]] = {}
    for s in skipped_pantry:
        if s["norm"] not in unique_skipped:
            unique_skipped[s["norm"]] = {"name": s["name"], "recipes": [s["recipe"]]}
        elif s["recipe"] not in unique_skipped[s["norm"]]["recipes"]:
            unique_skipped[s["norm"]]["recipes"].append(s["recipe"])

    aisles_out = []
    for aisle_name in AISLE_ORDER:
        items = sorted(buckets[aisle_name], key=lambda x: (x["checked"], x["name"].lower()))
        if items:
            aisles_out.append({"aisle": aisle_name, "items": items})

    return {
        "aisles": aisles_out,
        "total_items": total_items,
        "checked_count": checked_count,
        "remaining_count": total_items - checked_count,
        "skipped_pantry": list(unique_skipped.values()),
    }


def current_week_start(today: date | None = None) -> date:
    d = today or date.today()
    return d - timedelta(days=d.weekday())  # Monday


def auto_fill_week(
    recipes: list[dict[str, Any]],
    week_start: str,
    training_days: set[int] | None = None,
    prefer_high_protein_on_gym_days: bool = True,
    max_effort_on_weekdays: bool = True,
) -> list[dict[str, Any]]:
    """Generate a balanced 7-day dinner plan matching training rhythm."""
    if not recipes:
        return []
    training_days = training_days if training_days is not None else {0, 1, 3, 4}  # Mon, Tue, Thu, Fri
    start = date.fromisoformat(week_start)
    used_ids: set[int] = set()
    plan: list[dict[str, Any]] = []

    for offset in range(7):
        day = start + timedelta(days=offset)
        is_weekend = offset >= 5
        is_gym = offset in training_days

        candidates = [r for r in recipes if r["id"] not in used_ids] or list(recipes)

        def score(r: dict[str, Any]) -> tuple:
            eff = r.get("effort", "normal")
            tags = [t.lower() for t in r.get("tags", [])]
            high_prot = ("high protein" in tags) or (int(r.get("protein_g") or 0) >= 35)
            eff_penalty = 0
            if not is_weekend and max_effort_on_weekdays:
                if eff == "weekend":
                    eff_penalty = 3
                elif is_gym and eff == "lazy":
                    eff_penalty = -1
            elif is_weekend and eff == "weekend":
                eff_penalty = -1
            prot_penalty = -1 if (prefer_high_protein_on_gym_days and is_gym and high_prot) else 0
            return (eff_penalty + prot_penalty, int(r.get("cook_min") or 0) + int(r.get("prep_min") or 0), r["id"])

        ranked = sorted(candidates, key=score)
        week_seed = start.isocalendar().week
        pick = ranked[(offset + week_seed) % min(3, len(ranked))]
        used_ids.add(pick["id"])
        plan.append(
            {
                "plan_date": day.isoformat(),
                "slot": "dinner",
                "recipe_id": pick["id"],
                "servings": int(pick.get("servings") or 2),
                "note": "High-protein pick for gym day"
                if (is_gym and prefer_high_protein_on_gym_days and int(pick.get("protein_g") or 0) >= 35)
                else "",
            }
        )
    return plan


def estimate_e1rm(weight: float, reps: int) -> float:
    """Epley estimated 1-rep max (returns 0 for invalid / pure bodyweight zero)."""
    if weight <= 0 or reps <= 0:
        return 0.0
    if reps == 1:
        return round(weight, 1)
    return round(weight * (1.0 + reps / 30.0), 1)


def suggest_progression(
    target_sets: int,
    rep_min: int,
    rep_max: int,
    last_working_sets: list[dict[str, Any]],
    increment_kg: float = 2.5,
    is_bodyweight: bool = False,
    metric_type: str = "weight_reps",
) -> dict[str, Any]:
    """Deterministic RPE-aware double-progression suggestion.

    Rules:
    - Timed holds (`timed_sec` / `per_side_sec`): +5s when all working sets hit >= rep_max
      at manageable effort; otherwise hold/build seconds.
    - Strength lifts:
      - No previous data -> baseline at rep_min.
      - All working sets hit >= rep_max, but any top set had RPE >= 9.5 -> consolidate load
        until reps feel <= RPE 8.5–9.
      - All working sets hit >= rep_max cleanly -> bump weight (or +1 rep for pure bodyweight).
      - Otherwise -> hold weight and build reps.
    """
    working = [s for s in last_working_sets if s.get("set_type", "working") == "working"]

    if metric_type in ("timed_sec", "per_side_sec"):
        per_side_txt = " per side" if metric_type == "per_side_sec" else ""
        if not working:
            return {
                "action": "baseline",
                "suggested_weight": 0.0,
                "suggested_reps": rep_min,
                "summary": f"First time logging — aim for {target_sets}×{rep_min}–{rep_max}s{per_side_txt}.",
            }
        secs_list = [int(s.get("reps") or 0) for s in working]
        min_secs = min(secs_list)
        rpes = [float(s["rpe"]) for s in working if s.get("rpe") not in (None, "")]
        max_rpe = max(rpes) if rpes else None
        all_hit_top = len(secs_list) >= target_sets and min_secs >= rep_max
        if all_hit_top:
            if max_rpe is not None and max_rpe >= 9.5:
                return {
                    "action": "consolidate",
                    "suggested_weight": 0.0,
                    "suggested_reps": rep_max,
                    "summary": f"Hit {target_sets}×{rep_max}s at RPE {max_rpe:g} — hold {rep_max}s{per_side_txt} until breathing stays controlled (≤ RPE 8.5–9).",
                }
            next_secs = rep_max + 5
            return {
                "action": "add_seconds",
                "suggested_weight": 0.0,
                "suggested_reps": next_secs,
                "summary": f"Held all {target_sets}×{rep_max}s cleanly → progress to {next_secs}s{per_side_txt} (+5s).",
            }
        target_s = min(rep_max, min_secs + 5)
        return {
            "action": "build_seconds",
            "suggested_weight": 0.0,
            "suggested_reps": target_s,
            "summary": f"Maintain tight alignment and build from {min_secs}s → {target_s}s{per_side_txt}.",
        }

    if not working:
        return {
            "action": "baseline",
            "suggested_weight": 0.0,
            "suggested_reps": rep_min,
            "summary": f"First time logging — pick a comfortable weight for {target_sets}×{rep_min}–{rep_max}.",
        }

    weights = [float(s.get("weight_kg") or 0) for s in working]
    reps_list = [int(s.get("reps") or 0) for s in working]
    top_weight = max(weights) if weights else 0.0
    top_sets = [s for s in working if abs(float(s.get("weight_kg") or 0) - top_weight) < 0.01]
    sets_at_top = [int(s.get("reps") or 0) for s in top_sets]
    top_rpes = [float(s["rpe"]) for s in top_sets if s.get("rpe") not in (None, "")]
    max_rpe = max(top_rpes) if top_rpes else None

    min_reps = min(sets_at_top) if sets_at_top else min(reps_list)
    avg_reps = sum(sets_at_top) / len(sets_at_top) if sets_at_top else 0
    all_hit_top = len(sets_at_top) >= target_sets and min_reps >= rep_max

    if all_hit_top and max_rpe is not None and max_rpe >= 9.5:
        load_str = f"{_format_qty(top_weight)} kg" if top_weight > 0 else "bodyweight"
        return {
            "action": "consolidate",
            "suggested_weight": top_weight,
            "suggested_reps": rep_max,
            "summary": f"Hit {target_sets}×{rep_max} at RPE {max_rpe:g} — hold {load_str} until reps feel ≤ RPE 8.5–9 before adding load.",
        }

    if is_bodyweight and top_weight == 0:
        if all_hit_top:
            next_reps = rep_max + 1
            return {
                "action": "add_reps",
                "suggested_weight": 0.0,
                "suggested_reps": next_reps,
                "summary": f"You hit all {target_sets}×{rep_max} bodyweight! Aim for {next_reps} reps or add a small load.",
            }
        target_r = min(rep_max, min_reps + 1)
        return {
            "action": "build_reps",
            "suggested_weight": 0.0,
            "suggested_reps": target_r,
            "summary": f"Hold bodyweight and push your lowest set from {min_reps} → {target_r} reps.",
        }

    if all_hit_top:
        if increment_kg <= 0:
            next_reps = rep_max + 1
            load_str = f"{_format_qty(top_weight)} kg" if top_weight > 0 else "current load"
            return {
                "action": "add_reps",
                "suggested_weight": top_weight,
                "suggested_reps": next_reps,
                "summary": f"Cleared {target_sets}×{rep_max} @ {load_str} — push to {next_reps} reps or set a weight increment in Exercise Editor.",
            }
        next_weight = round((top_weight + increment_kg) / 0.5) * 0.5
        return {
            "action": "increase_weight",
            "suggested_weight": next_weight,
            "suggested_reps": rep_min,
            "summary": f"Cleared {target_sets}×{rep_max} @ {_format_qty(top_weight)} kg → bump to {_format_qty(next_weight)} kg for {rep_min}+ reps.",
        }

    if any(r < rep_min for r in sets_at_top) and top_weight > 0:
        return {
            "action": "consolidate",
            "suggested_weight": top_weight,
            "suggested_reps": rep_min,
            "summary": f"Hold {_format_qty(top_weight)} kg and bring every working set cleanly up to {rep_min} reps.",
        }

    target_r = min(rep_max, int(math.floor(avg_reps)) + 1)
    return {
        "action": "build_reps",
        "suggested_weight": top_weight,
        "suggested_reps": target_r,
        "summary": f"Hold {_format_qty(top_weight)} kg and aim for {target_r} reps across your sets.",
    }


def calculate_warmup_sets(working_weight_kg: float, bar_weight_kg: float = 20.0) -> list[dict[str, Any]]:
    """Generate a plate-friendly warm-up ramp for heavy working sets.

    When working_weight_kg >= 35kg (with standard 20kg bar):
    empty bar x 10, ~50% x 5, ~72% x 3, ~86% x 1 (rounded to nearest 2.5kg).
    """
    working = float(working_weight_kg or 0)
    bar = float(bar_weight_kg or 0)
    if working <= 0:
        return []

    def round_step(val: float, step: float = 2.5) -> float:
        return round(val / step) * step

    if bar > 0:
        if working < 35.0:
            if working > bar:
                return [{"weight_kg": bar, "reps": 8, "pct": round((bar / working) * 100), "label": "Empty bar"}]
            return []
        ramp: list[dict[str, Any]] = [
            {"weight_kg": bar, "reps": 10, "pct": round((bar / working) * 100), "label": "Empty bar"}
        ]
        prev = bar
        for frac, reps, label in ((0.50, 5, "50% groove"), (0.72, 3, "72% prime"), (0.86, 1, "86% opener")):
            w = max(bar, round_step(working * frac, 2.5))
            if prev < w < working:
                ramp.append({"weight_kg": w, "reps": reps, "pct": round(frac * 100), "label": label})
                prev = w
        return ramp

    # Non-barbell (dumbbells / cable / machine): lighter 2-step ramp
    if working < 10.0:
        return []
    step = 1.0 if working < 25.0 else 2.5
    ramp = []
    prev = 0.0
    for frac, reps, label in ((0.50, 8, "50% groove"), (0.75, 3, "75% prime")):
        w = max(step, round_step(working * frac, step))
        if prev < w < working:
            ramp.append({"weight_kg": w, "reps": reps, "pct": round(frac * 100), "label": label})
            prev = w
    return ramp


def calculate_barbell_plates(total_weight_kg: float, bar_weight_kg: float = 20.0) -> dict[str, Any]:
    """Greedy per-side plate decomposition for a standard barbell (kg)."""
    total = float(total_weight_kg or 0)
    bar = float(bar_weight_kg or 20.0)
    if total <= bar:
        return {
            "total_weight_kg": total,
            "bar_weight_kg": bar,
            "per_side_kg": 0.0,
            "plates_per_side": [],
            "achieved_weight_kg": bar,
            "remainder_kg": 0.0,
        }

    per_side = (total - bar) / 2.0
    rem = round(per_side, 4)
    plates: list[int | float] = []
    for p in (25, 20, 15, 10, 5, 2.5, 1.25):
        while rem + 1e-6 >= p:
            plates.append(p)
            rem = round(rem - p, 4)

    achieved = round(bar + 2.0 * sum(plates), 2)
    remainder_total = round(max(0.0, total - achieved), 2)
    return {
        "total_weight_kg": total,
        "bar_weight_kg": bar,
        "per_side_kg": round(sum(plates), 2),
        "plates_per_side": plates,
        "achieved_weight_kg": achieved,
        "remainder_kg": remainder_total,
    }


def detect_deload_signals(
    exercise_histories: list[dict[str, Any]],
    min_stalled_sessions: int = 2,
) -> list[dict[str, Any]]:
    """Detect lifts that have plateaued across consecutive recent sessions.

    Expects items like:
    {"exercise_id": int, "exercise_name": str, "sessions": [{"date": str, "best_e1rm": float, "top_weight": float, "max_rpe": float|None}, ...]}
    ordered oldest -> newest.
    """
    signals: list[dict[str, Any]] = []
    for hist in exercise_histories:
        sessions = hist.get("sessions") or []
        if len(sessions) < min_stalled_sessions + 1:
            continue
        recent = sessions[-(min_stalled_sessions + 1) :]
        baseline = recent[0]
        base_val = float(baseline.get("best_e1rm") or baseline.get("top_weight") or 0)
        if base_val <= 0:
            continue
        stalled = all(
            float(s.get("best_e1rm") or s.get("top_weight") or 0) <= base_val + 0.01
            for s in recent[1:]
        )
        if not stalled:
            continue
        high_rpe = any(s.get("max_rpe") is not None and float(s["max_rpe"]) >= 9.0 for s in recent[1:])
        signals.append(
            {
                "exercise_id": hist["exercise_id"],
                "exercise_name": hist["exercise_name"],
                "stalled_sessions": min_stalled_sessions,
                "baseline_e1rm": round(base_val, 1),
                "high_rpe": high_rpe,
                "advice": (
                    "High effort plateau — consider a 1-week deload (-15% load, -1 set) to recover."
                    if high_rpe
                    else "Flat across recent sessions — check sleep/food or try a slight deload (-10–15% load for 1 week)."
                ),
            }
        )
    return signals

