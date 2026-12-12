import os
import sqlite3
from flask import Flask, render_template, request, redirect, url_for, abort
from recommender import get_similar
from clusters import build_groups
from area_report import summarize, GOOD_ABOVE, POOR_UP_TO

app = Flask(__name__)

# Database file is created next to this app.py
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "thanjavur.db")

# ---- Fixed lists for the dropdowns. To add a new area or cuisine, add it here. ----
AREAS = [
    "Big Temple Area", "Gandhiji Road", "Medical College Road", "New Bus Stand",
    "Old Bus Stand", "Pudukkottai Road", "Rajappa Nagar", "Railway Station",
    "Shivaji Nagar",
]
DIETS = ["Veg", "Non-Veg"]          # Non-Veg = serves non-veg (may serve veg also)
CUISINES = [
    "South Indian", "North Indian", "Biryani", "Non-Veg Meals", "Chinese",
    "BBQ & Grill", "Fast Food", "Cafe", "Bakery & Sweets", "Juices & Desserts",
    "Street Food", "Arabian",
]


@app.route('/')
@app.route('/home')
def index():
    return render_template('index.html')


with sqlite3.connect(DB_PATH) as connect:
    connect.execute('''
        CREATE TABLE IF NOT EXISTS RESTAURANTS (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        address TEXT NOT NULL,
        area TEXT NOT NULL,
        cuisine TEXT NOT NULL,
        cost REAL NOT NULL,
        rating REAL NOT NULL,
        review TEXT
        )
    ''')
    # Older database files do not have the specialty column yet. Add it, keep all rows.
    columns = [row[1] for row in connect.execute("PRAGMA table_info(RESTAURANTS)")]
    if "specialty" not in columns:
        connect.execute("ALTER TABLE RESTAURANTS ADD COLUMN specialty TEXT")
    if "diet" not in columns:
        connect.execute("ALTER TABLE RESTAURANTS ADD COLUMN diet TEXT")


def render_add(message=None, error=None):
    with sqlite3.connect(DB_PATH) as conn:
        total = conn.execute("SELECT COUNT(*) FROM RESTAURANTS").fetchone()[0]
    return render_template('add.html', message=message, error=error,
                           areas=AREAS, cuisines=CUISINES, diets=DIETS, total=total)


@app.route('/add', methods=['GET', 'POST'])
def add():
    if request.method == 'GET':
        return render_add()

    name = request.form['name'].strip()
    address = request.form['address'].strip()
    area = request.form['area'].strip()
    cuisine = request.form['cuisine'].strip()
    diet = request.form['diet'].strip()
    specialty = request.form['specialty'].strip()
    review = request.form['review'].strip()
    try:
        cost = float(request.form['cost'])
        rating = float(request.form['rating'])
    except ValueError:
        return render_add(error="Cost and rating must be numbers.")

    if area not in AREAS or cuisine not in CUISINES or diet not in DIETS:
        return render_add(error="Please choose the area, cuisine and Veg / Non-Veg from the lists.")
    if not 0 <= rating <= 5 or cost < 0:
        return render_add(error="Rating must be 0 to 5 and cost cannot be negative.")

    with sqlite3.connect(DB_PATH) as conn:
        exists = conn.execute(
            "SELECT 1 FROM RESTAURANTS WHERE LOWER(name)=LOWER(?) AND LOWER(address)=LOWER(?)",
            (name, address)).fetchone()
        if exists:
            return render_add(error=f"{name} ({address}) is already saved. Not added again.")
        conn.execute(
            "INSERT INTO RESTAURANTS (name, address, area, cuisine, diet, specialty, cost, rating, review) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (name, address, area, cuisine, diet, specialty, cost, rating, review))
    return render_add(message=f"Saved: {name}. You can add the next one.")


SORT_OPTIONS = {
    "": ("Newest first", "id DESC"),
    "rating_desc": ("Rating: high to low", "rating DESC, name COLLATE NOCASE"),
    "cost_asc": ("Cost: low to high", "cost ASC, name COLLATE NOCASE"),
    "cost_desc": ("Cost: high to low", "cost DESC, name COLLATE NOCASE"),
    "name": ("Name: A to Z", "name COLLATE NOCASE ASC"),
}


def to_number(text):
    """Return a float, or None if the box was empty or not a number."""
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


@app.route('/restaurants')
def restaurants():
    # Values typed in the filter bar (they come in the URL as ?q=...&area=...)
    f = {
        "q": request.args.get("q", "").strip(),
        "area": request.args.get("area", ""),
        "cuisine": request.args.get("cuisine", ""),
        "diet": request.args.get("diet", ""),
        "max_cost": request.args.get("max_cost", "").strip(),
        "min_rating": request.args.get("min_rating", "").strip(),
        "sort": request.args.get("sort", ""),
    }

    where, params = [], []
    if f["q"]:
        where.append("(name LIKE ? OR specialty LIKE ? OR address LIKE ?)")
        params += [f"%{f['q']}%"] * 3
    if f["area"]:
        where.append("area = ?")
        params.append(f["area"])
    if f["cuisine"]:
        where.append("cuisine = ?")
        params.append(f["cuisine"])
    if f["diet"]:
        where.append("diet = ?")
        params.append(f["diet"])
    max_cost = to_number(f["max_cost"])
    if max_cost is not None:
        where.append("cost <= ?")
        params.append(max_cost)
    min_rating = to_number(f["min_rating"])
    if min_rating is not None:
        where.append("rating >= ?")
        params.append(min_rating)

    # ORDER BY text comes from our own SORT_OPTIONS list, never from the user directly
    order_by = SORT_OPTIONS.get(f["sort"], SORT_OPTIONS[""])[1]
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    connect = sqlite3.connect(DB_PATH)
    cursor = connect.cursor()
    cursor.execute('SELECT id, name, address, area, cuisine, COALESCE(specialty, ""), cost, rating, '
                   'COALESCE(review, ""), COALESCE(diet, "") FROM RESTAURANTS' + where_sql + ' ORDER BY ' + order_by, params)
    data = cursor.fetchall()
    total = cursor.execute("SELECT COUNT(*) FROM RESTAURANTS").fetchone()[0]
    unset_diet = cursor.execute("SELECT COUNT(*) FROM RESTAURANTS WHERE diet IS NULL OR diet = ''").fetchone()[0]
    connect.close()
    return render_template("restaurants.html", data=data, total=total, unset_diet=unset_diet, f=f,
                           areas=AREAS, cuisines=CUISINES, diets=DIETS, sort_options=SORT_OPTIONS)


@app.route('/set-diet', methods=['GET', 'POST'])
def set_diet():
    if request.method == 'POST':
        saved = 0
        with sqlite3.connect(DB_PATH) as conn:
            for key, value in request.form.items():
                if not key.startswith("diet_") or value not in DIETS:
                    continue
                try:
                    rid = int(key[len("diet_"):])
                except ValueError:
                    continue
                # only fill restaurants that have no value yet, never overwrite
                cur = conn.execute("UPDATE RESTAURANTS SET diet=? WHERE id=? AND (diet IS NULL OR diet='')",
                                   (value, rid))
                saved += cur.rowcount
        return redirect(url_for('set_diet', saved=saved))

    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("SELECT id, name, cuisine, COALESCE(specialty, ''), area FROM RESTAURANTS "
                            "WHERE diet IS NULL OR diet = '' ORDER BY id").fetchall()
    return render_template('set_diet.html', rows=rows, diets=DIETS, saved=request.args.get('saved'))


# Best restaurant score = how good the rating is (80%) + how cheap it is compared with the
# other restaurants in the same search (20%). Change these two numbers to change the ranking.
BEST_RATING_WEIGHT = 0.8
BEST_VALUE_WEIGHT = 0.2


@app.route('/best')
def best():
    area = request.args.get("area", "")
    diet = request.args.get("diet", "")
    cuisine = request.args.get("cuisine", "")
    searched = bool(area and diet)        # area and Veg / Non-Veg are compulsory
    top_list = []
    unset_in_area = 0

    if searched and area in AREAS and diet in DIETS and (not cuisine or cuisine in CUISINES):
        where, params = ["rating > 0", "area = ?", "diet = ?"], [area, diet]    # rating 0 = not known
        if cuisine:
            where.append("cuisine = ?")
            params.append(cuisine)
        with sqlite3.connect(DB_PATH) as conn:
            unset_in_area = conn.execute("SELECT COUNT(*) FROM RESTAURANTS WHERE area = ? AND "
                                         "(diet IS NULL OR diet = '')", (area,)).fetchone()[0]
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT id, name, address, cuisine, COALESCE(specialty, '') AS specialty, "
                                "cost, rating FROM RESTAURANTS WHERE " + " AND ".join(where), params).fetchall()

        if rows:
            costs = [r["cost"] for r in rows]
            cheapest, costliest = min(costs), max(costs)
            for r in rows:
                rating_points = r["rating"] / 5 * 100
                value_points = 100.0 if costliest == cheapest else (costliest - r["cost"]) / (costliest - cheapest) * 100
                top_list.append({**dict(r),
                                 "best_score": round(BEST_RATING_WEIGHT * rating_points
                                                     + BEST_VALUE_WEIGHT * value_points, 1)})
            top_list.sort(key=lambda r: (-r["best_score"], -r["rating"], r["cost"]))
            top_list = top_list[:5]
            for number, r in enumerate(top_list, start=1):
                r["rank"] = number

    return render_template('best.html', areas=AREAS, diets=DIETS, cuisines=CUISINES,
                           selected_area=area, selected_diet=diet, selected_cuisine=cuisine,
                           searched=searched, top_list=top_list, unset_in_area=unset_in_area)


@app.route('/area-report')
def area_report():
    area = request.args.get("area", "")
    summaries = summarize(DB_PATH)
    selected = next((s for s in summaries if s["area"] == area), None)
    return render_template('area_report.html', summaries=summaries, selected=selected, area=area,
                           good_above=GOOD_ABOVE, poor_up_to=POOR_UP_TO)


@app.route('/similar/<int:id>')
def similar(id):
    result = get_similar(DB_PATH, id)
    if result is None:
        abort(404)
    selected, matches, notes = result
    found = build_groups(DB_PATH)
    group_label = found["label_of"] if found else {}
    return render_template('similar.html', selected=selected, matches=matches, notes=notes,
                           group_label=group_label)


@app.route('/groups')
def groups():
    found = build_groups(DB_PATH)
    return render_template('groups.html', found=found)


EDITABLE = ["name", "address", "area", "cuisine", "diet", "specialty", "cost", "rating", "review"]
OPTIONAL = ("specialty", "review")


@app.route('/edit/<int:id>', methods=['POST'])
def edit(id):
    # Update ONLY the fields that were sent. Other columns stay as they are.
    updates = {}
    for field in EDITABLE:
        if field not in request.form:
            continue
        value = request.form[field].strip()
        if field in ("cost", "rating"):
            try:
                value = float(value)
            except ValueError:
                abort(400)
            if field == "rating" and not 0 <= value <= 5:
                abort(400)
            if field == "cost" and value < 0:
                abort(400)
        elif field in ("area", "cuisine", "diet"):
            if value == "":
                continue            # old value not fixed yet: leave it as it is
            allowed = {"area": AREAS, "cuisine": CUISINES, "diet": DIETS}[field]
            if value not in allowed:
                abort(400)
        elif field not in OPTIONAL and value == "":
            abort(400)              # name and address cannot be blank
        updates[field] = value

    if updates:
        set_clause = ", ".join(f"{col}=?" for col in updates)   # column names come from our own list
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(f"UPDATE RESTAURANTS SET {set_clause} WHERE id=?",
                         (*updates.values(), id))
    return redirect(url_for('restaurants'))


@app.route('/delete/<int:id>', methods=['POST'])
def delete(id):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM RESTAURANTS WHERE id=?", (id,))
    return redirect(url_for('restaurants'))


if __name__ == '__main__':
    app.run(debug=False)