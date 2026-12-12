"""Restaurant groups using K-Means clustering (unsupervised machine learning).

K-Means looks at all restaurants and puts the similar ones in the same group, without anybody
telling it the right answer. The number of groups (k) is chosen automatically: we try k = 3 to 6
and keep the one with the best silhouette score (a number from -1 to 1, higher = cleaner groups).
"""
import sqlite3

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import MinMaxScaler

# How strongly each feature pulls restaurants together (bigger = matters more)
FEATURE_WEIGHTS = {"cost": 2.0, "cuisine": 1.0, "diet": 1.0, "rating": 1.0, "area": 0.5}
K_RANGE = range(3, 7)
MIN_RESTAURANTS = 8          # fewer than this is too little data for groups


def load(db_path):
    with sqlite3.connect(db_path) as conn:
        return pd.read_sql("SELECT id, name, area, cuisine, COALESCE(diet, '') AS diet, cost, rating "
                           "FROM RESTAURANTS", conn)

 
def build_features(df):
    """Turn every restaurant into a row of numbers (K-Means only understands numbers)."""
    parts = []
    for col in ("cuisine", "diet", "area"):                    # text -> 0/1 columns (one-hot)
        parts.append(pd.get_dummies(df[col]).to_numpy(dtype=float) * FEATURE_WEIGHTS[col])
    for col in ("cost", "rating"):                             # numbers -> squeezed into 0 to 1
        values = df[col].astype(float)
        if col == "rating":                                    # rating 0 means "not known"
            values = values.where(values > 0, values[values > 0].median())
        parts.append(MinMaxScaler().fit_transform(values.to_frame()) * FEATURE_WEIGHTS[col])
    return np.hstack(parts)


def choose_k(X):
    """Try several k values and keep the best silhouette score."""
    best = None
    for k in K_RANGE:
        if k >= len(X):
            break
        labels = KMeans(n_clusters=k, n_init=10, random_state=0).fit_predict(X)
        if len(set(labels)) < 2:
            continue
        score = silhouette_score(X, labels)
        if best is None or score > best[0]:
            best = (score, k, labels)
    return best


def cost_word(median_cost):
    if median_cost < 250:
        return "Budget"
    if median_cost < 500:
        return "Mid-range"
    return "Premium"


def build_groups(db_path):
    """Return the groups, or None when there are too few restaurants."""
    df = load(db_path)
    if len(df) < MIN_RESTAURANTS:
        return None
    best = choose_k(build_features(df))
    if best is None:
        return None
    score, k, labels = best
    df["raw"] = labels

    # number the groups 1..k from cheapest to costliest, so numbering stays easy to read
    order = df.groupby("raw")["cost"].median().sort_values().index.tolist()
    df["group_no"] = df["raw"].map({raw: i + 1 for i, raw in enumerate(order)})

    groups, label_of = [], {}
    for no in sorted(df["group_no"].unique()):
        g = df[df["group_no"] == no]
        cuisines = g["cuisine"].value_counts()
        diets = g["diet"].replace("", "Not set").value_counts()
        if set(diets.index) == {"Veg"}:
            diet_word = "Veg"
        elif set(diets.index) == {"Non-Veg"}:
            diet_word = "Non-Veg"
        else:
            diet_word = "Mixed"
        label = f"Group {no}: {cost_word(g['cost'].median())} {cuisines.index[0]} ({diet_word})"
        for rid in g["id"]:
            label_of[int(rid)] = label
        groups.append({
            "no": int(no), "label": label, "size": len(g),
            "avg_cost": round(g["cost"].mean()), "avg_rating": round(g["rating"][g["rating"] > 0].mean(), 2),
            "cuisines": [(c, int(n)) for c, n in cuisines.items()],
            "diets": {d: int(n) for d, n in diets.items()},
            "members": [{"id": int(r.id), "name": r["name"], "area": r.area, "cuisine": r.cuisine,
                         "cost": float(r.cost), "rating": float(r.rating)} for _, r in g.iterrows()],
        })
    return {"groups": groups, "k": int(k), "silhouette": round(float(score), 2),
            "total": len(df), "label_of": label_of} 


