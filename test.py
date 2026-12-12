"""Automatic tests for the Thanjavur Restaurants app.

Run from the same folder as app.py:
    python -m unittest test_app -v

The tests use a TEMPORARY database, so your real thanjavur.db is never touched.
"""
import os
import sqlite3
import tempfile
import unittest

import app as app_module
import area_report
import clusters
import recommender

SCHEMA = """
CREATE TABLE RESTAURANTS (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL, address TEXT NOT NULL, area TEXT NOT NULL, cuisine TEXT NOT NULL,
    cost REAL NOT NULL, rating REAL NOT NULL, review TEXT, specialty TEXT, diet TEXT
)
"""


class AppTestCase(unittest.TestCase):
    def setUp(self):
        # make a fresh empty database for every single test
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        with sqlite3.connect(self.tmp.name) as conn:
            conn.execute(SCHEMA)
        self.original_path = app_module.DB_PATH
        app_module.DB_PATH = self.tmp.name          # app now uses the temporary database
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

    def tearDown(self):
        app_module.DB_PATH = self.original_path
        os.remove(self.tmp.name)

    # ---------- helpers ----------
    def add(self, **changes):
        data = dict(name="Test Mess", address="Gandhiji Road, Thanjavur", area="Gandhiji Road",
                    cuisine="South Indian", diet="Veg", specialty="dosa", cost="200",
                    rating="4.0", review="good")
        data.update(changes)
        return self.client.post("/add", data=data)

    def rows(self):
        with sqlite3.connect(self.tmp.name) as conn:
            return conn.execute("SELECT id, name, cost, rating, diet FROM RESTAURANTS").fetchall()

    # ---------- pages ----------
    def test_main_pages_open(self):
        for url in ("/", "/add", "/restaurants", "/set-diet"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    # ---------- add ----------
    def test_add_saves_restaurant(self):
        response = self.add()
        self.assertIn("Saved: Test Mess", response.get_data(as_text=True))
        self.assertEqual(len(self.rows()), 1)
        self.assertIn("Test Mess", self.client.get("/restaurants").get_data(as_text=True))

    def test_duplicate_is_blocked(self):
        self.add()
        response = self.add(name="test mess", address="gandhiji road, thanjavur")   # same, different case
        self.assertIn("already saved", response.get_data(as_text=True))
        self.assertEqual(len(self.rows()), 1)

    def test_area_not_in_list_is_rejected(self):
        self.add(area="Mars")
        self.assertEqual(len(self.rows()), 0)

    def test_cuisine_not_in_list_is_rejected(self):
        self.add(cuisine="Pizza Land")
        self.assertEqual(len(self.rows()), 0)

    def test_diet_is_required(self):
        self.add(diet="")
        self.assertEqual(len(self.rows()), 0)

    def test_rating_out_of_range_is_rejected(self):
        self.add(rating="9")
        self.assertEqual(len(self.rows()), 0)

    def test_cost_must_be_a_number(self):
        self.add(cost="abc")
        self.assertEqual(len(self.rows()), 0)

    # ---------- edit and delete ----------
    def test_edit_changes_only_the_fields_sent(self):
        self.add()
        self.client.post("/edit/1", data={"cost": "250"})
        row = self.rows()[0]
        self.assertEqual(row[2], 250.0)      # cost changed
        self.assertEqual(row[3], 4.0)        # rating untouched
        self.assertEqual(row[1], "Test Mess")

    def test_edit_rejects_bad_rating(self):
        self.add()
        self.assertEqual(self.client.post("/edit/1", data={"rating": "9"}).status_code, 400)
        self.assertEqual(self.rows()[0][3], 4.0)

    def test_delete_removes_row(self):
        self.add()
        self.client.post("/delete/1")
        self.assertEqual(self.rows(), [])

    def test_delete_needs_post_not_get(self):
        self.add()
        self.assertEqual(self.client.get("/delete/1").status_code, 405)
        self.assertEqual(len(self.rows()), 1)

    # ---------- search and filter ----------
    def test_search_and_filters(self):
        self.add(name="Cheap Veg", address="a1", cost="150", rating="3.8", diet="Veg")
        self.add(name="Rich Biryani", address="a2", cuisine="Biryani", diet="Non-Veg",
                 cost="900", rating="4.6", specialty="biryani")
        page = lambda q: self.client.get("/restaurants" + q).get_data(as_text=True)

        self.assertIn("Rich Biryani", page("?q=biryani"))
        self.assertNotIn("Cheap Veg", page("?q=biryani"))
        self.assertNotIn("Rich Biryani", page("?max_cost=300"))
        self.assertIn("Rich Biryani", page("?min_rating=4.5"))
        self.assertNotIn("Cheap Veg", page("?min_rating=4.5"))
        self.assertNotIn("Rich Biryani", page("?diet=Veg"))
        self.assertIn("No restaurants match", page("?q=zzzz"))

    def test_sql_injection_text_does_not_break_anything(self):
        self.add()
        response = self.client.get("/restaurants?q=%27%3B+DROP+TABLE+RESTAURANTS%3B+--")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.rows()), 1)           # table and row still there

    # ---------- set Veg / Non-Veg in bulk ----------
    def test_set_diet_fills_blank_but_never_overwrites(self):
        with sqlite3.connect(self.tmp.name) as conn:
            conn.execute("INSERT INTO RESTAURANTS (name,address,area,cuisine,cost,rating,diet) "
                         "VALUES ('Blank One','x','Gandhiji Road','South Indian',200,4,NULL)")
            conn.execute("INSERT INTO RESTAURANTS (name,address,area,cuisine,cost,rating,diet) "
                         "VALUES ('Already Veg','y','Gandhiji Road','South Indian',200,4,'Veg')")
        self.client.post("/set-diet", data={"diet_1": "Non-Veg", "diet_2": "Non-Veg"})
        diets = {r[1]: r[4] for r in self.rows()}
        self.assertEqual(diets["Blank One"], "Non-Veg")       # blank got filled
        self.assertEqual(diets["Already Veg"], "Veg")         # existing value kept

    # ---------- recommender ----------
    def test_veg_never_gets_non_veg_and_the_reverse(self):
        self.add(name="Veg A", address="1", diet="Veg")
        self.add(name="Veg B", address="2", diet="Veg")
        self.add(name="Nonveg C", address="3", cuisine="Biryani", diet="Non-Veg", specialty="biryani")
        _, matches, _ = recommender.get_similar(self.tmp.name, 1)
        self.assertEqual([m["name"] for m in matches], ["Veg B"])
        _, matches, _ = recommender.get_similar(self.tmp.name, 3)
        self.assertEqual(matches, [])

    def test_sweet_shops_and_hotels_never_mix(self):
        self.add(name="Hotel A", address="1", diet="Veg")
        self.add(name="Sweets B", address="2", cuisine="Bakery & Sweets", diet="Veg", specialty="mysore pak")
        _, matches, _ = recommender.get_similar(self.tmp.name, 1)
        self.assertEqual(matches, [])                         # hotel gets no sweet shop
        _, matches, _ = recommender.get_similar(self.tmp.name, 2)
        self.assertEqual(matches, [])                         # sweet shop gets no hotel

    def test_closer_cost_gives_higher_score(self):
        self.add(name="Me", address="1", cost="200")
        self.add(name="Near", address="2", cost="220")
        self.add(name="Far", address="3", cost="900")
        _, matches, _ = recommender.get_similar(self.tmp.name, 1)
        self.assertEqual(matches[0]["name"], "Near")
        self.assertGreater(matches[0]["score"], matches[1]["score"])

    def test_same_dish_spelled_differently_still_matches(self):
        self.add(name="Me", address="1", cuisine="Biryani", diet="Non-Veg", specialty="Briyani")
        self.add(name="Other", address="2", cuisine="Biryani", diet="Non-Veg", specialty="biriyani")
        _, matches, _ = recommender.get_similar(self.tmp.name, 1)
        self.assertTrue(any("biryani" in r for r in matches[0]["reasons"]))

    def test_similar_page_for_missing_restaurant_is_404(self):
        self.assertEqual(self.client.get("/similar/999").status_code, 404)

    def test_similar_page_opens(self):
        self.add(name="A", address="1")
        self.add(name="B", address="2")
        self.assertEqual(self.client.get("/similar/1").status_code, 200)


    # ---------- restaurant groups (K-Means) ----------
    def test_groups_page_asks_for_more_data_when_few_restaurants(self):
        self.add(name="A", address="1")
        response = self.client.get("/groups")
        self.assertEqual(response.status_code, 200)
        self.assertIn("at least 8 restaurants", response.get_data(as_text=True))

    def test_every_restaurant_lands_in_exactly_one_group(self):
        samples = [("South Indian", "Veg", "150"), ("South Indian", "Veg", "200"), ("South Indian", "Veg", "250"),
                   ("Biryani", "Non-Veg", "700"), ("Biryani", "Non-Veg", "800"), ("Biryani", "Non-Veg", "900"),
                   ("Cafe", "Non-Veg", "300"), ("Cafe", "Non-Veg", "350"),
                   ("Bakery & Sweets", "Veg", "100"), ("Bakery & Sweets", "Veg", "120"),
                   ("Chinese", "Non-Veg", "500"), ("Chinese", "Non-Veg", "550")]
        for n, (cuisine, diet, cost) in enumerate(samples):
            self.add(name=f"Place {n}", address=str(n), cuisine=cuisine, diet=diet, cost=cost)
        result = clusters.build_groups(self.tmp.name)
        ids = [m["id"] for g in result["groups"] for m in g["members"]]
        self.assertEqual(sorted(ids), sorted(r[0] for r in self.rows()))   # nobody missing, nobody twice
        self.assertGreaterEqual(result["k"], 3)
        self.assertEqual(self.client.get("/groups").status_code, 200)

    def test_groups_are_the_same_every_time(self):
        for n in range(10):
            self.add(name=f"P{n}", address=str(n), cost=str(100 + n * 90), cuisine="South Indian" if n % 2 else "Biryani")
        first = clusters.build_groups(self.tmp.name)["label_of"]
        second = clusters.build_groups(self.tmp.name)["label_of"]
        self.assertEqual(first, second)


    # ---------- find best restaurant (area + Veg / Non-Veg) ----------
    def test_best_page_opens_and_shows_nothing_until_you_search(self):
        response = self.client.get("/best")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Top Picks", response.get_data(as_text=True))

    def test_best_ranks_by_rating_and_value_inside_the_chosen_area_and_diet(self):
        self.add(name="Great Veg", address="1", area="Gandhiji Road", diet="Veg", rating="4.8", cost="300")
        self.add(name="Okay Veg", address="2", area="Gandhiji Road", diet="Veg", rating="3.8", cost="300")
        self.add(name="Other Area", address="3", area="New Bus Stand", diet="Veg", rating="5.0", cost="100")
        self.add(name="Nonveg Place", address="4", area="Gandhiji Road", cuisine="Biryani", diet="Non-Veg", rating="5.0")
        html = self.client.get("/best?area=Gandhiji+Road&diet=Veg").get_data(as_text=True)
        self.assertLess(html.index("Great Veg"), html.index("Okay Veg"))
        self.assertNotIn("Other Area", html)           # different area
        self.assertNotIn("Nonveg Place", html)         # different diet

    def test_best_gives_a_cheaper_restaurant_credit_for_value(self):
        self.add(name="Pricey 4.5", address="1", rating="4.5", cost="900")
        self.add(name="Cheap 4.4", address="2", rating="4.4", cost="150")
        html = self.client.get("/best?area=Gandhiji+Road&diet=Veg").get_data(as_text=True)
        self.assertLess(html.index("Cheap 4.4"), html.index("Pricey 4.5"))   # slightly lower rating, far cheaper

    def test_best_skips_unknown_rating_and_filters_by_cuisine(self):
        self.add(name="Unknown Rating", address="1", rating="0")
        self.add(name="Dosa Place", address="2", rating="4.2")
        self.add(name="Cafe Place", address="3", cuisine="Cafe", rating="4.9")
        html = self.client.get("/best?area=Gandhiji+Road&diet=Veg").get_data(as_text=True)
        self.assertNotIn("Unknown Rating", html)
        html = self.client.get("/best?area=Gandhiji+Road&diet=Veg&cuisine=South+Indian").get_data(as_text=True)
        self.assertIn("Dosa Place", html)
        self.assertNotIn("Cafe Place", html)

    def test_best_shows_at_most_five_and_a_message_when_nothing_matches(self):
        for n in range(8):
            self.add(name=f"Mess {n}", address=str(n), rating=str(3 + n * 0.2))
        html = self.client.get("/best?area=Gandhiji+Road&diet=Veg").get_data(as_text=True)
        self.assertEqual(html.count('class="match"'), 5)
        html = self.client.get("/best?area=Old+Bus+Stand&diet=Non-Veg").get_data(as_text=True)
        self.assertIn("No Non-Veg restaurants found", html)

    def test_best_ignores_bad_area_value(self):
        self.assertEqual(self.client.get("/best?area=Mars&diet=Veg").status_code, 200)

    # ---------- area report (Good / Average / Poor percentages) ----------
    def test_percentages_always_add_up_to_100(self):
        for counts in ({"Good": 7, "Average": 2, "Poor": 1}, {"Good": 1, "Average": 1, "Poor": 1},
                       {"Good": 5, "Average": 0, "Poor": 0}, {"Good": 2, "Average": 3, "Poor": 8}):
            self.assertEqual(sum(area_report.percentages(counts).values()), 100, counts)
        self.assertEqual(sum(area_report.percentages({"Good": 0, "Average": 0, "Poor": 0}).values()), 0)

    def test_rating_classes_use_the_agreed_limits(self):
        self.assertEqual(area_report.rating_class(4.1), "Good")
        self.assertEqual(area_report.rating_class(4.0), "Average")      # exactly 4.0 is Average
        self.assertEqual(area_report.rating_class(3.6), "Average")
        self.assertEqual(area_report.rating_class(3.5), "Poor")         # exactly 3.5 is Poor

    def test_area_report_counts_and_percentages(self):
        # New Bus Stand: 7 Good, 2 Average, 1 Poor  ->  70% / 20% / 10%
        ratings = ["4.5"] * 7 + ["3.8", "3.7", "3.0"]
        for n, rating in enumerate(ratings):
            self.add(name=f"NBS {n}", address=f"a{n}", area="New Bus Stand", rating=rating)
        self.add(name="Elsewhere", address="z", area="Gandhiji Road", rating="2.0")
        self.add(name="No Rating", address="y", area="New Bus Stand", rating="0")   # must not count
        nbs = [s for s in area_report.summarize(self.tmp.name) if s["area"] == "New Bus Stand"][0]
        self.assertEqual(nbs["counts"], {"Good": 7, "Average": 2, "Poor": 1})
        self.assertEqual(nbs["percent"], {"Good": 70, "Average": 20, "Poor": 10})
        self.assertEqual(nbs["rated"], 10)
        self.assertEqual(nbs["unknown"], 1)

    def test_area_report_pages(self):
        self.add(name="One", address="1", area="New Bus Stand", rating="4.5")
        self.assertEqual(self.client.get("/area-report").status_code, 200)
        page = self.client.get("/area-report?area=New+Bus+Stand").get_data(as_text=True)
        self.assertIn("100% Good", page)
        self.assertIn("No restaurants found", self.client.get("/area-report?area=Mars").get_data(as_text=True))

    def test_area_report_with_empty_database(self):
        response = self.client.get("/area-report")
        self.assertEqual(response.status_code, 200)
        self.assertIn("No restaurants yet", response.get_data(as_text=True))

    def test_best_page_explains_restaurants_hidden_by_missing_diet(self):
        with sqlite3.connect(self.tmp.name) as conn:
            conn.execute("INSERT INTO RESTAURANTS (name,address,area,cuisine,cost,rating,diet) "
                         "VALUES ('Hidden One','x','Gandhiji Road','South Indian',200,4.5,NULL)")
        html = self.client.get("/best?area=Gandhiji+Road&diet=Veg").get_data(as_text=True)
        self.assertNotIn("Hidden One", html)
        self.assertIn("have no Veg / Non-Veg set", html)

if __name__ == "__main__":
    unittest.main()