"""Area report: how many restaurants of each area are Good / Average / Poor.

Rating groups (same rule everywhere in the project):
    Good    : rating above 4.0
    Average : rating above 3.5 up to 4.0
    Poor    : rating 3.5 or below
A rating of 0 means "not known", so those restaurants are left out of the percentages.
"""
import sqlite3

GOOD_ABOVE = 4.0
POOR_UP_TO = 3.5
CLASSES = ["Good", "Average", "Poor"]


def rating_class(rating):
    if rating > GOOD_ABOVE:
        return "Good"
    if rating > POOR_UP_TO:
        return "Average"
    return "Poor"


def percentages(counts):
    """Whole-number percentages that always add up to exactly 100 (largest remainder method)."""
    total = sum(counts.values())
    if total == 0:
        return {name: 0 for name in counts}
    exact = {name: counts[name] * 100 / total for name in counts}
    result = {name: int(value) for name, value in exact.items()}
    leftover = 100 - sum(result.values())
    for name in sorted(exact, key=lambda n: exact[n] - result[n], reverse=True)[:leftover]:
        result[name] += 1
    return result


def summarize(db_path):
    """One summary per area, best areas first."""
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT id, name, area, cuisine, COALESCE(diet, ''), cost, rating "
                            "FROM RESTAURANTS").fetchall()

    by_area = {}
    for rid, name, area, cuisine, diet, cost, rating in rows:
        by_area.setdefault(area, []).append(                           
            {"id": rid, "name": name, "cuisine": cuisine, "diet": diet, "cost": cost, "rating": rating})

    summaries = []
    for area, items in by_area.items():
        rated = [r for r in items if r["rating"] > 0]
        counts = {c: 0 for c in CLASSES}
        members = {c: [] for c in CLASSES}
        for r in rated:
            c = rating_class(r["rating"])
            counts[c] += 1
            members[c].append(r)
        for c in CLASSES:
            members[c].sort(key=lambda r: -r["rating"])
        cuisines = {}
        for r in items:
            cuisines[r["cuisine"]] = cuisines.get(r["cuisine"], 0) + 1
        diets = {"Veg": 0, "Non-Veg": 0, "Not set": 0}
        for r in items:
            diets[r["diet"] if r["diet"] in ("Veg", "Non-Veg") else "Not set"] += 1
        summaries.append({
            "area": area, "total": len(items), "rated": len(rated), "unknown": len(items) - len(rated),
            "counts": counts, "percent": percentages(counts), "members": members,
            "avg_rating": round(sum(r["rating"] for r in rated) / len(rated), 2) if rated else None,
            "avg_cost": round(sum(r["cost"] for r in items) / len(items)) if items else None,
            "cuisines": sorted(cuisines.items(), key=lambda kv: -kv[1]),
            "diets": diets,
        })
    summaries.sort(key=lambda s: (-s["percent"]["Good"], -s["rated"], s["area"]))
    return summaries