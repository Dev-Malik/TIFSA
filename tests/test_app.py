"""The web app through real HTTP requests: every page and form, and how errors reach the user."""
from support import DatabaseTestCase

from ui.app import create_app

NEW_EVENT = {
    "name": "Test Flood", "start_date": "2025-06-01", "end_date": "2025-06-05", "description": "A test.",
    "area_name": "Testville", "area_type": "District", "location_name": "Test Province", "country": "Testland",
    "latitude": "12.5", "longitude": "45", "flooded_from": "2025-06-01", "flooded_until": "2025-06-03",
    "severity": "Severe", "cause_id": ["1"], "new_cause_type": "",
}
NEW_REPORT = {
    "source_id": "1", "term_id": "1", "impact_id": "1", "affected_area_id": "1", "report_date": "2026-07-30",
    "quantity": "5", "unit": "people", "description": "A test.",
}


class AppTestCase(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.client = create_app(self.service).test_client()

    def post(self, url: str, data: dict | None = None):
        return self.client.post(url, data=data or {}, follow_redirects=True)


class PageTests(AppTestCase):
    def test_every_page_opens(self):
        for url in ("/", "/events", "/events/new", "/events/1", "/events/1/edit", "/events/1/reports/new", "/terms"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_stylesheet_loads(self):
        response = self.client.get("/static/style.css")
        self.addCleanup(response.close)
        self.assertEqual(response.status_code, 200)

    def test_every_page_says_the_data_is_invented(self):
        for url in ("/", "/events", "/events/1", "/terms"):
            with self.subTest(url=url):
                self.assertIn("figures credited to them are invented", self.client.get(url).text)

    def test_home_shows_tables_and_rules(self):
        page = self.client.get("/").text
        self.assertIn("Reports", page)
        self.assertIn("<td class=\"num\">26</td>", page)
        self.assertNotIn("Broken by", page)

    def test_missing_records_give_a_friendly_404(self):
        for url in ("/events/999", "/events/999/edit", "/events/999/reports/new"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 404)
                self.assertIn("doesn&#39;t exist", response.text)
        self.assertEqual(self.client.post("/events/999/delete").status_code, 404)

    def test_changes_are_not_possible_with_get(self):
        for url in ("/events/1/delete", "/terms/1/delete", "/events/1/reports/1/delete"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 405)


class SearchTests(AppTestCase):
    def test_search_filters_results(self):
        page = self.client.get("/events", query_string={"location": "kerala"}).text
        self.assertIn("Kerala Floods", page)
        self.assertNotIn("Bhotekoshi", page)
        self.assertIn('value="kerala"', page)

    def test_no_results_message(self):
        self.assertIn("No flood events match", self.client.get("/events", query_string={"source": "zzz"}).text)


class AddEventTests(AppTestCase):
    def test_add_with_area_and_cause(self):
        response = self.post("/events/new", NEW_EVENT)
        self.assertEqual(response.status_code, 200)
        for expected in ("Flood event added", "Test Flood", "Testville", "Test Province, Testland", "Glacial lake outburst"):
            self.assertIn(expected, response.text)
        self.assertEqual(self.count("FloodEvent"), 4)

    def test_add_with_several_areas_skips_blank_rows(self):
        data = NEW_EVENT | {field: [NEW_EVENT[field], other, ""] for field, other in {
            "area_name": "Second", "area_type": "", "location_name": "Test Province", "country": "Testland",
            "latitude": "", "longitude": "", "flooded_from": "", "flooded_until": "", "severity": ""}.items()}
        self.assertIn("Affected areas (2)", self.post("/events/new", data).text)

    def test_missing_area_keeps_what_was_typed(self):
        data = NEW_EVENT | {"area_name": "", "area_type": "", "location_name": "", "country": "", "latitude": "",
                            "longitude": "", "flooded_from": "", "flooded_until": "", "severity": ""}
        response = self.post("/events/new", data)
        self.assertEqual(response.status_code, 400)
        self.assertIn("at least one area", response.text)
        self.assertIn('value="Test Flood"', response.text)
        self.assertRegex(response.text, r'value="1"\s+checked')
        self.assertEqual(self.count("FloodEvent"), 3)

    def test_errors_are_shown_on_the_form(self):
        cases = [
            ({"cause_id": []}, "at least one cause"),
            ({"name": "  "}, "Event name is required"),
            ({"start_date": "not a date"}, "real date"),
            ({"end_date": "2025-05-01"}, "on or after"),
            ({"latitude": "abc"}, "Latitude must be a number"),
            ({"latitude": "nan"}, "Latitude must be a number"),
            ({"longitude": "500"}, "Longitude must be between"),
            ({"name": "Kerala Floods", "start_date": "2018-08-08", "end_date": ""}, "already exists"),
        ]
        for fields, message in cases:
            with self.subTest(fields=fields):
                response = self.post("/events/new", NEW_EVENT | fields)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, response.text)
        self.assertEqual(self.count("FloodEvent"), 3)

    def test_html_in_input_is_escaped(self):
        page = self.post("/events/new", NEW_EVENT | {"name": "<script>alert(1)</script>"}).text
        self.assertNotIn("<script>alert(1)", page)
        self.assertIn("&lt;script&gt;alert(1)", page)


class EditAndDeleteEventTests(AppTestCase):
    def test_edit_form_is_filled_in(self):
        self.assertIn('value="Kerala Floods"', self.client.get("/events/3/edit").text)

    def test_edit(self):
        page = self.post("/events/3/edit", {"name": "Renamed Flood", "start_date": "2018-08-08", "end_date": ""}).text
        self.assertIn("Flood event updated", page)
        self.assertIn("Renamed Flood", page)
        self.assertIn("ongoing", page)

    def test_edit_refuses_bad_dates_and_keeps_data(self):
        response = self.post("/events/3/edit", {"name": "X", "start_date": "2018-08-08", "end_date": "2018-01-01"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("on or after", response.text)
        self.assertEqual(self.service.get_event(3).name, "Kerala Floods")

    def test_delete_blocked_by_reports_shows_message(self):
        page = self.post("/events/1/delete").text
        self.assertIn("still has 8 report(s)", page)
        self.assertEqual(self.count("FloodEvent"), 3)

    def test_delete(self):
        self.post("/events/new", NEW_EVENT)
        event_id = self.service.search_events(location="Testland")[0]["Id"]
        page = self.post(f"/events/{event_id}/delete").text
        self.assertIn("Flood event deleted", page)
        self.assertNotIn("Test Flood", page)
        self.assertEqual(self.count("FloodEvent"), 3)


class EventPartsTests(AppTestCase):
    def test_add_and_remove_area(self):
        page = self.post("/events/1/areas", {"area_name": "New Area", "area_type": "", "location_name": "Bagmati Province",
                                             "country": "Nepal", "latitude": "", "longitude": "", "flooded_from": "",
                                             "flooded_until": "", "severity": ""}).text
        self.assertIn("Area added", page)
        self.assertIn("New Area", page)
        area_id = next(a["Id"] for a in self.service.event_detail(1)["areas"] if a["Name"] == "New Area")
        self.assertIn("Area removed", self.post(f"/events/1/areas/{area_id}/remove").text)

    def test_blank_area_form_shows_message(self):
        self.assertIn("Area name is required", self.post("/events/1/areas", {}).text)

    def test_area_with_bad_number_shows_message(self):
        page = self.post("/events/1/areas", {"area_name": "A", "area_type": "", "location_name": "B", "country": "C",
                                             "latitude": "abc", "longitude": "", "flooded_from": "",
                                             "flooded_until": "", "severity": ""}).text
        self.assertIn("Latitude must be a number", page)

    def test_remove_area_with_reports_shows_message(self):
        self.assertIn("report(s) refer to this area", self.post("/events/1/areas/1/remove").text)

    def test_add_and_remove_cause(self):
        self.assertIn("Cause added", self.post("/events/1/causes", {"new_cause_type": "New Cause"}).text)
        self.assertIn("Cause removed", self.post("/events/1/causes/5/remove").text)

    def test_edit_contribution(self):
        page = self.post("/events/1/causes/1/contribution", {"contribution": "Minor"}).text
        self.assertIn("Contribution updated", page)
        self.assertIn('<option value="Minor" selected>', page)

    def test_contribution_entered_with_a_new_event(self):
        page = self.post("/events/new", NEW_EVENT | {"contribution_1": "Primary", "contribution_2": "Minor",
                                                     "new_cause_type": "Test cause",
                                                     "new_cause_contribution": "Contributing"}).text
        self.assertIn('<option value="Primary" selected>', page)
        self.assertIn('<option value="Contributing" selected>', page)
        self.assertNotIn('<option value="Minor" selected>', page)  # cause 2 wasn't ticked
        self.assertNotIn("Heavy monsoon rainfall</td>", page)

    def test_contribution_kept_when_the_form_is_rejected(self):
        page = self.post("/events/new", NEW_EVENT | {"name": "", "contribution_1": "Primary",
                                                     "new_cause_contribution": "Minor"}).text
        self.assertIn('<option value="Primary" selected>', page)
        self.assertIn('<option value="Minor" selected>', page)

    def test_contribution_is_a_dropdown_that_explains_itself(self):
        for url in ("/events/new", "/events/1"):
            with self.subTest(url=url):
                page = self.client.get(url).text
                self.assertIn("Primary (the main cause)", page)
                self.assertNotIn('<input name="contribution', page)

    def test_contribution_not_in_the_list_is_refused(self):
        self.assertIn("from the list", self.post("/events/1/causes/1/contribution", {"contribution": "Made up"}).text)

    def test_location_and_country_are_plain_text_boxes(self):
        for url in ("/events/new", "/events/1"):
            with self.subTest(url=url):
                page = self.client.get(url).text
                self.assertNotIn("<datalist", page)
                self.assertNotIn(" list=", page)

    def test_add_response_without_provider_shows_message(self):
        page = self.post("/events/1/responses", {"new_response_type": "New Response"}).text
        self.assertIn("at least one assistance provider", page)
        self.assertEqual(self.count("EmergencyResponse"), 6)

    def test_add_and_remove_response(self):
        page = self.post("/events/1/responses", {"new_response_type": "New Response", "provider_id": "1", "role": "Lead",
                                                 "start_date": "2026-07-09", "end_date": ""}).text
        self.assertIn("Response added", page)
        self.assertIn("New Response", page)
        self.assertIn("Response removed", self.post("/events/1/responses/7/remove").text)


class ReportTests(AppTestCase):
    def test_add_and_delete(self):
        page = self.post("/events/1/reports/new", NEW_REPORT).text
        self.assertIn("Report added", page)
        self.assertEqual(self.count("Reports"), 27)
        self.assertIn("Report deleted", self.post("/events/1/reports/27/delete").text)
        self.assertEqual(self.count("Reports"), 26)

    def test_quantities_are_shown_in_full(self):
        for entered, shown in (("1234567", ">1234567<"), ("2.5", ">2.5<"), ("", '<td class="num"></td>')):
            with self.subTest(entered=entered):
                self.assertIn(shown, self.post("/events/2/reports/new", NEW_REPORT | {
                    "affected_area_id": "4", "quantity": entered, "report_date": "2024-12-01"}).text)

    def test_removing_something_already_gone_says_so(self):
        for url in ("/events/1/reports/999/delete", "/events/1/causes/2/remove", "/events/3/responses/6/remove"):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url).status_code, 404)

    def test_duplicate_asks_for_confirmation(self):
        self.post("/events/1/reports/new", NEW_REPORT)
        response = self.post("/events/1/reports/new", NEW_REPORT)
        self.assertEqual(response.status_code, 400)
        self.assertIn("identical report already exists", response.text)
        self.assertIn("Save anyway", response.text)
        self.assertEqual(self.count("Reports"), 27)
        self.post("/events/1/reports/new", NEW_REPORT | {"confirm_duplicate": "1"})
        self.assertEqual(self.count("Reports"), 28)

    def test_errors_keep_the_form_filled_in(self):
        response = self.post("/events/1/reports/new", NEW_REPORT | {"quantity": "abc", "unit": "boats"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Quantity must be a number", response.text)
        self.assertIn('value="boats"', response.text)
        self.assertIn('<option value="1" selected>', response.text)

    def test_blank_form_shows_message(self):
        self.assertIn("Source is required", self.post("/events/1/reports/new", {}).text)


class TermTests(AppTestCase):
    def test_add_map_and_delete(self):
        self.assertIn("Term added", self.post("/terms", {"label": "test term", "new_concept_label": "Test concept"}).text)
        page = self.post("/terms/14/map", {"concept_id": "1"}).text
        self.assertIn("Term mapping updated", page)
        self.assertEqual(self.count("CommonConcept"), 5)
        self.assertIn("Term deleted", self.post("/terms/14/delete").text)

    def test_map_to_a_new_concept(self):
        page = self.post("/terms/13/map", {"new_concept_label": "Missing persons"}).text
        self.assertIn("Missing persons", page)
        self.assertEqual(self.count("CommonConcept"), 6)

    def test_deleting_a_term_used_by_reports_shows_message(self):
        self.assertIn("3 report(s) depend on it", self.post("/terms/1/delete").text)
        self.assertEqual(self.count("Term"), 13)

    def test_blank_term_shows_message(self):
        self.assertIn("Term label is required", self.post("/terms", {"label": " "}).text)
