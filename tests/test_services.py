"""Business rules: total participation, the keys and references the triple store no longer enforces,
validation and duplicate reports. Same expectations as Milestone 4, now over SPARQL."""
import unittest

from support import DatabaseTestCase, new_area

from biz.services import (
    DuplicateReportWarning,
    NotFoundError,
    ValidationError,
)
from cmn.models import FloodEvent, Report

BHOTEKOSHI, KERALA = 1, 3
RASUWA, IDUKKI = 1, 10
SEARCH_AND_RESCUE, ROAD_REPAIR = 1, 6
ARMY = 1


def event(name="Test Flood", start="2025-06-01", end=None) -> FloodEvent:
    return FloodEvent(name=name, start_date=start, end_date=end)


def report(**fields) -> Report:
    values = dict(flood_event_id=BHOTEKOSHI, source_id=1, term_id=1, impact_id=1, affected_area_id=RASUWA,
                  report_date="2026-07-30", quantity=5.0, unit="people")
    return Report(**(values | fields))


class CreateEventTests(DatabaseTestCase):
    def test_saves_event_area_location_and_cause_together(self):
        before = self.counts()
        event_id = self.service.create_event(event(), [new_area()], [1], "Test cause")
        after = self.counts()
        self.assertEqual(after["FloodEvent"], before["FloodEvent"] + 1)
        self.assertEqual(after["Location"], before["Location"] + 1)
        self.assertEqual(after["AffectedArea"], before["AffectedArea"] + 1)
        self.assertEqual(after["Affects"], before["Affects"] + 1)
        self.assertEqual(after["Cause"], before["Cause"] + 1)
        self.assertEqual(after["Causes"], before["Causes"] + 2)
        detail = self.service.event_detail(event_id)
        self.assertEqual(detail["areas"][0]["Name"], "Testville")
        self.assertEqual(len(detail["causes"]), 2)

    def test_requires_an_area(self):
        with self.assertRaisesRegex(ValidationError, "at least one area"):
            self.service.create_event(event(), [], [1])

    def test_requires_a_cause(self):
        with self.assertRaisesRegex(ValidationError, "at least one cause"):
            self.service.create_event(event(), [new_area()], [])

    def test_reuses_existing_location_and_area_ignoring_case(self):
        before = self.counts()
        self.service.create_event(event(), [new_area("rasuwa", location_name="bagmati province", country="NEPAL")], [1])
        after = self.counts()
        self.assertEqual(after["Location"], before["Location"])
        self.assertEqual(after["AffectedArea"], before["AffectedArea"])
        self.assertEqual(after["Affects"], before["Affects"] + 1)

    def test_failure_part_way_leaves_nothing_behind(self):
        before = self.counts()
        with self.assertRaisesRegex(ValidationError, "already linked"):
            self.service.create_event(event(), [new_area(), new_area()], [1])
        self.assertEqual(self.counts(), before)

    def test_duplicate_name_and_start_date_is_refused(self):
        with self.assertRaisesRegex(ValidationError, "already exists"):
            self.service.create_event(event("Kerala Floods", "2018-08-08"), [new_area()], [1])

    def test_rejects_bad_input(self):
        cases = [
            (event(name=None), new_area(), "Event name is required"),
            (FloodEvent(name="X", start_date=None), new_area(), "Start date is required"),
            (event(start="2025-02-30"), new_area(), "real date"),
            (event(start="01/06/2025"), new_area(), "real date"),
            (event(start="2025-6-1"), new_area(), "real date"),
            (event(start="2025-06-10", end="2025-06-01"), new_area(), "on or after"),
            (event(), new_area(latitude=91.0), "Latitude"),
            (event(), new_area(longitude=-181.0), "Longitude"),
            (event(), new_area(flooded_from="2025-06-10", flooded_until="2025-06-01"), "on or after"),
            (event(), new_area(location_name=""), "Location for area"),
        ]
        before = self.counts()
        for flood, area, message in cases:
            with self.subTest(message=message, flood=flood, area=area):
                with self.assertRaisesRegex(ValidationError, message):
                    self.service.create_event(flood, [area], [1])
        self.assertEqual(self.counts(), before)


class UpdateAndDeleteEventTests(DatabaseTestCase):
    def test_update(self):
        self.service.update_event(FloodEvent(id=KERALA, name="Kerala Floods 2018", start_date="2018-08-08",
                                             end_date="2018-08-27", description="Edited"))
        updated = self.service.get_event(KERALA)
        self.assertEqual((updated.name, updated.end_date, updated.description),
                         ("Kerala Floods 2018", "2018-08-27", "Edited"))

    def test_update_refuses_reversed_dates(self):
        with self.assertRaisesRegex(ValidationError, "on or after"):
            self.service.update_event(FloodEvent(id=KERALA, name="K", start_date="2018-08-08", end_date="2018-01-01"))
        self.assertEqual(self.service.get_event(KERALA).name, "Kerala Floods")

    def test_update_refuses_missing_event(self):
        with self.assertRaises(NotFoundError):
            self.service.update_event(FloodEvent(id=999, name="X", start_date="2020-01-01"))

    def test_delete_blocked_while_reports_exist(self):
        before = self.counts()
        with self.assertRaisesRegex(ValidationError, "8 report"):
            self.service.delete_event(BHOTEKOSHI)
        self.assertEqual(self.counts(), before)

    def test_delete_removes_links_and_orphans_but_keeps_shared_rows(self):
        before = self.counts()
        event_id = self.service.create_event(event(), [new_area(), new_area("Rasuwa", location_name="Bagmati Province",
                                                                            country="Nepal")], [1])
        self.service.add_response(event_id, None, "Test response", ARMY, None, None, None, None)
        self.service.add_response(event_id, SEARCH_AND_RESCUE, None, None, None, None, None, None)

        self.service.delete_event(event_id)

        after = self.counts()
        # Location stays: the rules don't require a location to have an area. Everything else returns to the start.
        self.assertEqual(after["Location"], before["Location"] + 1)
        self.assertEqual(after | {"Location": before["Location"]}, before)


class AreaAndCauseLinkTests(DatabaseTestCase):
    def test_last_area_cannot_be_removed(self):
        event_id = self.service.create_event(event(), [new_area()], [1])
        area_id = self.service.event_detail(event_id)["areas"][0]["Id"]
        with self.assertRaisesRegex(ValidationError, "last area"):
            self.service.remove_area(event_id, area_id)

    def test_area_with_reports_cannot_be_removed(self):
        with self.assertRaisesRegex(ValidationError, "report"):
            self.service.remove_area(BHOTEKOSHI, RASUWA)

    def test_removing_only_link_removes_the_area(self):
        event_id = self.service.create_event(event(), [new_area("A"), new_area("B")], [1])
        before = self.counts()
        area_id = next(a["Id"] for a in self.service.event_detail(event_id)["areas"] if a["Name"] == "A")
        self.service.remove_area(event_id, area_id)
        self.assertEqual(self.count("AffectedArea"), before["AffectedArea"] - 1)

    def test_removing_shared_area_keeps_the_area(self):
        event_id = self.service.create_event(event(), [new_area()], [1])
        self.service.add_area(event_id, new_area("Rasuwa", location_name="Bagmati Province", country="Nepal"))
        before = self.count("AffectedArea")
        self.service.remove_area(event_id, RASUWA)
        self.assertEqual(self.count("AffectedArea"), before)

    def test_removing_area_not_linked_is_not_found(self):
        with self.assertRaises(NotFoundError):
            self.service.remove_area(BHOTEKOSHI, IDUKKI)

    def test_area_cannot_be_linked_twice(self):
        with self.assertRaisesRegex(ValidationError, "already linked"):
            self.service.add_area(BHOTEKOSHI, new_area("Rasuwa", location_name="Bagmati Province", country="Nepal"))

    def test_last_cause_cannot_be_removed(self):
        event_id = self.service.create_event(event(), [new_area()], [1])
        with self.assertRaisesRegex(ValidationError, "last cause"):
            self.service.remove_cause(event_id, 1)

    def test_add_and_remove_cause(self):
        event_id = self.service.create_event(event(), [new_area()], [1])
        self.service.add_cause(event_id, None, "Test cause", "Primary")
        causes = self.service.event_detail(event_id)["causes"]
        self.assertEqual([c["Contribution"] for c in causes if c["CauseType"] == "Test cause"], ["Primary"])
        self.service.remove_cause(event_id, 1)
        self.assertEqual(len(self.service.event_detail(event_id)["causes"]), 1)

    def test_removing_a_cause_not_linked_is_not_found(self):
        with self.assertRaises(NotFoundError):
            self.service.remove_cause(BHOTEKOSHI, 2)

    def test_contributions_are_saved_with_a_new_event(self):
        event_id = self.service.create_event(event(), [new_area()], [1, 2], "Test cause", {1: "Primary", 2: None},
                                             "Contributing")
        saved = {c["CauseType"]: c["Contribution"] for c in self.service.event_detail(event_id)["causes"]}
        self.assertEqual(saved, {"Glacial lake outburst": "Primary", "Heavy monsoon rainfall": None,
                                 "Test cause": "Contributing"})

    def test_update_and_clear_contribution(self):
        def contribution():
            return next(c["Contribution"] for c in self.service.event_detail(BHOTEKOSHI)["causes"] if c["Id"] == 1)
        self.service.update_cause_contribution(BHOTEKOSHI, 1, "Minor")
        self.assertEqual(contribution(), "Minor")
        self.service.update_cause_contribution(BHOTEKOSHI, 1, None)
        self.assertIsNone(contribution())

    def test_updating_contribution_only_changes_that_event(self):
        self.service.update_cause_contribution(BHOTEKOSHI, 5, "Minor")  # Landslide is also a cause of Kerala
        kerala = next(c for c in self.service.event_detail(KERALA)["causes"] if c["Id"] == 5)
        self.assertEqual(kerala["Contribution"], "Contributing")

    def test_contribution_must_come_from_the_list(self):
        with self.assertRaisesRegex(ValidationError, "from the list"):
            self.service.update_cause_contribution(BHOTEKOSHI, 1, "Made up")
        with self.assertRaisesRegex(ValidationError, "from the list"):
            self.service.add_cause(BHOTEKOSHI, 2, None, "Made up")
        with self.assertRaisesRegex(ValidationError, "from the list"):
            self.service.create_event(event(), [new_area()], [1], None, {1: "Made up"})
        with self.assertRaisesRegex(ValidationError, "from the list"):
            self.service.create_event(event(), [new_area()], [], "Test cause", None, "Made up")

    def test_updating_contribution_of_a_cause_not_linked_is_not_found(self):
        with self.assertRaises(NotFoundError):
            self.service.update_cause_contribution(BHOTEKOSHI, 2, "Primary")

    def test_add_cause_needs_a_choice(self):
        with self.assertRaisesRegex(ValidationError, "Choose a cause"):
            self.service.add_cause(BHOTEKOSHI, None, None, None)

    def test_cause_cannot_be_linked_twice(self):
        with self.assertRaisesRegex(ValidationError, "already linked"):
            self.service.add_cause(BHOTEKOSHI, 1, None, None)


class ResponseTests(DatabaseTestCase):
    def test_new_response_needs_a_provider(self):
        before = self.counts()
        with self.assertRaisesRegex(ValidationError, "at least one assistance provider"):
            self.service.add_response(BHOTEKOSHI, None, "Test response", None, None, None, None, None)
        self.assertEqual(self.counts(), before)

    def test_new_response_with_new_provider(self):
        self.service.add_response(BHOTEKOSHI, None, "Test response", None, "Test Provider", "Lead",
                                  "2026-07-09", "2026-07-10")
        response = next(r for r in self.service.event_detail(BHOTEKOSHI)["responses"]
                        if r["ResponseType"] == "Test response")
        self.assertEqual(response["Providers"], "Test Provider")

    def test_existing_response_keeps_its_providers(self):
        before = self.count("Provides")
        self.service.add_response(KERALA, ROAD_REPAIR, None, None, None, None, None, None)
        self.assertEqual(self.count("Provides"), before)

    def test_adding_a_provider_already_linked_changes_nothing(self):
        before = self.count("Provides")
        self.service.add_response(KERALA, ROAD_REPAIR, None, 2, None, "New role", None, None)
        self.assertEqual(self.count("Provides"), before)

    def test_response_cannot_be_linked_twice(self):
        with self.assertRaisesRegex(ValidationError, "already linked"):
            self.service.add_response(BHOTEKOSHI, SEARCH_AND_RESCUE, None, None, None, None, None, None)

    def test_reversed_dates_refused(self):
        with self.assertRaisesRegex(ValidationError, "on or after"):
            self.service.add_response(KERALA, ROAD_REPAIR, None, None, None, None, "2018-09-01", "2018-08-01")

    def test_removing_last_link_removes_response_and_its_providers(self):
        before = self.counts()
        self.service.remove_response(BHOTEKOSHI, ROAD_REPAIR)  # only used by this event, one provider
        self.assertEqual(self.count("EmergencyResponse"), before["EmergencyResponse"] - 1)
        self.assertEqual(self.count("Provides"), before["Provides"] - 1)
        self.assertEqual(self.count("AssistanceProvider"), before["AssistanceProvider"])

    def test_removing_a_response_not_linked_is_not_found(self):
        with self.assertRaises(NotFoundError):
            self.service.remove_response(KERALA, ROAD_REPAIR)

    def test_removing_shared_response_keeps_it(self):
        before = self.count("EmergencyResponse")
        self.service.remove_response(BHOTEKOSHI, SEARCH_AND_RESCUE)  # also used by Kerala
        self.assertEqual(self.count("EmergencyResponse"), before)


class ReportTests(DatabaseTestCase):
    def test_add_and_delete(self):
        report_id = self.service.add_report(report())
        self.assertEqual(self.count("Reports"), 27)
        self.service.delete_report(BHOTEKOSHI, report_id)
        self.assertEqual(self.count("Reports"), 26)

    def test_deleting_a_report_already_gone_or_of_another_event_is_not_found(self):
        report_id = self.service.add_report(report())
        with self.assertRaises(NotFoundError):
            self.service.delete_report(KERALA, report_id)
        self.service.delete_report(BHOTEKOSHI, report_id)
        with self.assertRaises(NotFoundError):
            self.service.delete_report(BHOTEKOSHI, report_id)

    def test_identical_report_warns_then_saves_when_confirmed(self):
        self.service.add_report(report())
        with self.assertRaises(DuplicateReportWarning):
            self.service.add_report(report())
        self.assertEqual(self.count("Reports"), 27)
        self.service.add_report(report(), confirm_duplicate=True)
        self.assertEqual(self.count("Reports"), 28)

    def test_identical_report_with_blank_quantity_also_warns(self):
        self.service.add_report(report(quantity=None, unit=None))
        with self.assertRaises(DuplicateReportWarning):
            self.service.add_report(report(quantity=None, unit=None))

    def test_changed_figure_is_not_a_duplicate(self):
        self.service.add_report(report())
        self.service.add_report(report(quantity=6.0))
        self.service.add_report(report(report_date="2026-07-31"))
        self.assertEqual(self.count("Reports"), 29)

    def test_area_must_belong_to_the_event(self):
        with self.assertRaisesRegex(ValidationError, "areas this flood event affected"):
            self.service.add_report(report(affected_area_id=IDUKKI))

    def test_rejects_bad_input(self):
        cases = [
            (dict(quantity=-1.0), "negative"),
            (dict(report_date="2026-13-01"), "real date"),
            (dict(report_date=None), "Report date is required"),
            (dict(source_id=None), "Source is required"),
            (dict(source_id=999), "doesn't exist"),
            (dict(term_id=999), "doesn't exist"),
            (dict(impact_id=999), "doesn't exist"),
        ]
        for fields, message in cases:
            with self.subTest(fields=fields):
                with self.assertRaisesRegex(ValidationError, message):
                    self.service.add_report(report(**fields))
        self.assertEqual(self.count("Reports"), 26)


class TermTests(DatabaseTestCase):
    def term(self, label: str) -> dict:
        return next(t for t in self.service.term_overview()["terms"] if t["Label"] == label)

    def test_term_can_be_unmapped(self):
        self.service.add_term("test term", None, None)
        self.assertIsNone(self.term("test term")["CommonConceptId"])

    def test_new_concept_is_created_with_its_term(self):
        before = self.count("CommonConcept")
        self.service.add_term("test term", None, "Test concept")
        self.assertEqual(self.term("test term")["ConceptLabel"], "Test concept")
        self.assertEqual(self.count("CommonConcept"), before + 1)

    def test_duplicate_label_refused(self):
        with self.assertRaisesRegex(ValidationError, "already exists"):
            self.service.add_term("deaths", None, None)

    def test_map_an_unmapped_term(self):
        self.service.map_term(self.term("missing")["Id"], 1, None)
        self.assertEqual(self.term("missing")["ConceptLabel"], "Fatality")

    def test_map_to_a_new_concept(self):
        self.service.map_term(self.term("missing")["Id"], None, "Missing persons")
        self.assertEqual(self.term("missing")["ConceptLabel"], "Missing persons")

    def test_term_used_by_reports_cannot_be_deleted(self):
        with self.assertRaisesRegex(ValidationError, "depend on it"):
            self.service.delete_term(self.term("deaths")["Id"])
        self.assertEqual(self.term("deaths")["Label"], "deaths")

    def test_deleting_a_concepts_last_term_removes_the_concept(self):
        self.service.add_term("test term", None, "Test concept")
        before = self.count("CommonConcept")
        self.service.delete_term(self.term("test term")["Id"])
        self.assertEqual(self.count("CommonConcept"), before - 1)

    def test_remapping_a_concepts_last_term_removes_the_concept(self):
        self.service.add_term("test term", None, "Test concept")
        before = self.count("CommonConcept")
        self.service.map_term(self.term("test term")["Id"], None, None)
        self.assertEqual(self.count("CommonConcept"), before - 1)

    def test_missing_term_is_not_found(self):
        with self.assertRaises(NotFoundError):
            self.service.delete_term(999)


class SearchTests(DatabaseTestCase):
    def names(self, **filters) -> list[str]:
        return [e["Name"] for e in self.service.search_events(**filters)]

    def test_no_filter_returns_every_event_newest_first(self):
        self.assertEqual(self.names(), ["Bhotekoshi River Flood", "Bangladesh Eastern Floods", "Kerala Floods"])

    def test_by_location_country_or_area_ignoring_case(self):
        self.assertEqual(self.names(location="KERALA"), ["Kerala Floods"])
        self.assertEqual(self.names(location="nepal"), ["Bhotekoshi River Flood"])
        self.assertEqual(self.names(location="Cumilla"), ["Bangladesh Eastern Floods"])

    def test_by_impact(self):
        self.assertEqual(self.names(impact="Hydropower"), ["Bhotekoshi River Flood"])

    def test_by_source(self):
        self.assertEqual(self.names(source="daily star"), ["Bangladesh Eastern Floods"])
        self.assertEqual(self.names(source="Situation"), ["Bangladesh Eastern Floods", "Kerala Floods"])

    def test_filters_combine(self):
        self.assertEqual(self.names(location="India", source="The Hindu"), ["Kerala Floods"])
        self.assertEqual(self.names(location="India", impact="Hydropower"), [])

    def test_wildcards_and_sql_are_treated_as_plain_text(self):
        self.assertEqual(self.names(location="%"), [])
        self.assertEqual(self.names(location="_"), [])
        self.assertEqual(self.names(location="' OR 1=1 --"), [])
        self.assertEqual(self.count("FloodEvent"), 3)

    def test_counts_are_not_inflated_by_joins(self):
        kerala = self.service.search_events(location="Kerala")[0]
        self.assertEqual((kerala["AreaCount"], kerala["ReportCount"]), (4, 9))


if __name__ == "__main__":
    unittest.main()
