"""Similar-restaurant recommender (content-based).

For one chosen restaurant, every other restaurant gets a similarity score (0 to 100%)
made of five parts. Bigger weight = that part matters more.
"""
import re
import sqlite3

import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

WEIGHTS = {"cuisine": 3.0, "cost": 3.0, "rating": 1.5, "specialty": 1.5, "area": 1.0}

# Shops (sweets, bakery, juice) are never matched with hotels / restaurants, and the other way round.
# To change what counts as a shop, edit this set.
SHOP_CUISINES = {"Bakery & Sweets", "Juices & Desserts"}

# Same dish spelled in different ways, so "briyani" and "biryani" count as the same word.
# Add more pairs here whenever you notice a new spelling.
SPELLING = {
    "briyani": "biryani", "biriyani": "biryani", "biryani": "biryani",
    "idli": "idly", "idlis": "idly", "idiyapam": "idiyappam", "idiyappam": "idiyappam",
    "parotta": "parotta", "paratha": "parotta", "porotta": "parotta", "paraoto": "parotta",
    "paratoo": "parotta", "baroto": "parotta", "barota": "parotta", "parota": "parotta",
    "dosai": "dosa", "tiffen": "tiffin", "tiffens": "tiffin", "tiffins": "tiffin",
}
# Words that say nothing about the food
STOP_WORDS = {"and", "the", "with", "for", "all", "types", "type", "variety", "varieties",
              "different", "differnt", "special", "basically", "mini", "food", "dishes",
              "other", "some", "chilly", "chilli"}


def tokens(text):
    """Lower-case words of the specialty text, spelling-normalised, without filler words."""
    words = re.findall(r"[a-z]{3,}", (text or "").lower())
    words = [SPELLING.get(w, w) for w in words]
    return [w for w in words if w not in STOP_WORDS]


def load_restaurants(db_path):
    with sqlite3.connect(db_path) as conn:
        df = pd.read_sql(
            "SELECT id, name, address, area, cuisine, COALESCE(specialty, '') AS specialty, "
            "cost, rating, COALESCE(diet, '') AS diet FROM RESTAURANTS", conn)
    df["specialty_clean"] = df["specialty"].apply(lambda t: " ".join(tokens(t)))
    return df


def specialty_similarity(df):
    """Cosine similarity between the specialty words of every pair of restaurants."""
    try:
        matrix = TfidfVectorizer(token_pattern=r"[a-z]+").fit_transform(df["specialty_clean"])
    except ValueError:                      # nobody has any specialty words yet
        return None
    return cosine_similarity(matrix)


def get_similar(db_path, restaurant_id, top_n=5):
    """Return (selected_restaurant, matches, notes) or None if the id does not exist."""
    df = load_restaurants(db_path).reset_index(drop=True)
    hit = df.index[df["id"] == restaurant_id]
    if len(hit) == 0:
        return None
    i = hit[0]
    me = df.loc[i]

    cost_range = (df["cost"].max() - df["cost"].min()) or 1.0
    spec_sim = specialty_similarity(df)
    total_weight = sum(WEIGHTS.values())

    notes = []
    if not me["diet"]:
        notes.append("This restaurant has no Veg / Non-Veg set, so food type was not used. "
                     "Set it with Edit for better results.")
    me_is_shop = me["cuisine"] in SHOP_CUISINES
    skipped_unknown = 0

    matches = []
    for j, other in df.iterrows():
        if j == i:
            continue
        # Hard rule 1: shops and hotels never mix
        if (other["cuisine"] in SHOP_CUISINES) != me_is_shop:
            continue
        # Hard rule 2: Veg only matches Veg, Non-Veg only matches Non-Veg
        if me["diet"]:
            if not other["diet"]:
                skipped_unknown += 1
                continue
            if other["diet"] != me["diet"]:
                continue
        sims = {
            "cuisine": 1.0 if other["cuisine"] == me["cuisine"] else 0.0,
            "area": 1.0 if other["area"] == me["area"] else 0.0,
            "cost": max(0.0, 1 - abs(other["cost"] - me["cost"]) / cost_range),
            "rating": max(0.0, 1 - abs(other["rating"] - me["rating"]) / 2.0),
            "specialty": float(spec_sim[i][j]) if spec_sim is not None else 0.0,
        }
        score = sum(WEIGHTS[k] * sims[k] for k in WEIGHTS) / total_weight

        reasons = []
        if me["diet"] and other["diet"] == me["diet"]:
            reasons.append(f"Same food type: {other['diet']}")
        if sims["cuisine"]:
            reasons.append(f"Same cuisine: {other['cuisine']}")
        if sims["area"]:
            reasons.append(f"Same area: {other['area']}")
        if abs(other["cost"] - me["cost"]) <= 100:
            reasons.append(f"Similar cost: Rs {other['cost']:.0f} vs Rs {me['cost']:.0f}")
        if abs(other["rating"] - me["rating"]) <= 0.3:
            reasons.append(f"Similar rating: {other['rating']:.1f} vs {me['rating']:.1f}")
        shared = sorted(set(tokens(other["specialty"])) & set(tokens(me["specialty"])))
        if shared:
            reasons.append("Both known for: " + ", ".join(shared))

        matches.append({
            "id": int(other["id"]), "name": other["name"], "area": other["area"],
            "cuisine": other["cuisine"], "diet": other["diet"], "specialty": other["specialty"],
            "cost": float(other["cost"]), "rating": float(other["rating"]),
            "score": round(score * 100), "reasons": reasons,
        })
         

    if skipped_unknown:
        notes.append(f"{skipped_unknown} restaurant(s) were skipped because their Veg / Non-Veg is not set. "
                     "Set it with Edit.")
    matches.sort(key=lambda m: (-m["score"], -m["rating"]))
    selected = {"id": int(me["id"]), "name": me["name"], "area": me["area"],
                "cuisine": me["cuisine"], "diet": me["diet"], "specialty": me["specialty"],
                "cost": float(me["cost"]), "rating": float(me["rating"])}
    return selected, matches[:top_n], notes

def get_best_restaurants(db_path, area, diet, cuisine="", top_n=3):
    """Rank restaurants in a given area + diet (+ optional cuisine) by Rating & Cost balance."""
    df = load_restaurants(db_path)
    if df.empty:
        return []

    # 1. Filter by Area and Veg/Non-Veg
    filtered = df[(df["area"] == area) & (df["diet"] == diet)].copy()

    # 2. Optional Cuisine / Category filter
    if cuisine:
        filtered = filtered[filtered["cuisine"] == cuisine]

    if filtered.empty:
        return []

    # 3. Data Science Scoring: Rating (70%) + Budget-friendliness (30%)
    max_cost = filtered["cost"].max()
    min_cost = filtered["cost"].min()
    cost_span = (max_cost - min_cost) or 1.0

    filtered["rating_score"] = filtered["rating"] / 5.0
    filtered["cost_score"] = 1.0 - ((filtered["cost"] - min_cost) / cost_span)
    filtered["best_score"] = ((0.7 * filtered["rating_score"]) + (0.3 * filtered["cost_score"])) * 100

    # Sort by highest score, then highest rating, then lowest cost
    filtered = filtered.sort_values(by=["best_score", "rating", "cost"], ascending=[False, False, True])

    results = []
    for rank, (_, row) in enumerate(filtered.head(top_n).iterrows(), start=1):
        results.append({
            "rank": rank,
            "id": int(row["id"]),
            "name": row["name"],
            "address": row["address"],
            "area": row["area"],
            "cuisine": row["cuisine"],
            "diet": row["diet"],
            "specialty": row["specialty"],
            "cost": float(row["cost"]),
            "rating": float(row["rating"]),
            "best_score": round(row["best_score"], 1),
        })
    return results
    