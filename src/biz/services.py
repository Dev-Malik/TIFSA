"""Business rules. The UI calls these; these call dal.repositories, which speaks SPARQL to the triple store.

A triple store enforces none of the relational constraints: there are no foreign keys, UNIQUE or CHECK
constraints, and OWL's Open World Assumption treats a missing link as "not known yet" rather than an error.
So every rule is checked here, before anything is written:
- keys: no second event with the same name and start date, no second term with the same label, no link
  (area, cause, response) made twice;
- references: a chosen source, term, impact, cause, response, provider or concept must exist, and a term
  that reports use can't be deleted;
- values: real dates, end dates not before start dates, coordinates in range, quantity not negative;
- total participation (from the ERD): an event, area, response or concept is only ever created together
  with the link it needs; an event's last area or last cause can't be removed; removing the last link of an
  area, response or concept removes that individual too.
Each operation's writes are sent to the store as one SPARQL Update request, only after all its checks pass.
"""
import math
import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import date

from cmn.models import AffectedArea, AreaEntry, FloodEvent, Location, Report
from dal import repositories as repo
from dal.store import Session, StoreError, graph_from_environment, session, store_from_environment

__all__ = ["CONTRIBUTION_CHOICES", "DuplicateReportWarning", "FloodService", "NotFoundError", "StoreError",
           "ValidationError", "check_date", "check_date_range", "parse_number"]

# How much a cause mattered to a flood: the stored value and what the user reads.
# The stored values are the ones the ontology allows for :contribution.
CONTRIBUTION_CHOICES = [
    ("Primary", "Primary (the main cause)"),
    ("Contributing", "Contributing (made it worse)"),
    ("Minor", "Minor (small effect)"),
]


class ValidationError(ValueError):
    """Input the app refuses. The message is written for the person using the app."""


class NotFoundError(LookupError):
    pass


class DuplicateReportWarning(ValidationError):
    """An identical report exists. Saving is still allowed once the user confirms."""


def check_date(value: str | None, label: str) -> None:
    """The store would accept any text typed as xsd:date, so the app checks it is a real date."""
    if not value:
        return
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError
        date.fromisoformat(value)
    except ValueError:
        raise ValidationError(f"{label} must be a real date in the form YYYY-MM-DD.") from None


def check_date_range(start: str | None, end: str | None, start_label: str = "Start date",
                     end_label: str = "End date") -> None:
    check_date(start, start_label)
    check_date(end, end_label)
    if start and end and end < start:
        raise ValidationError(f"{end_label} must be on or after {start_label.lower()}.")


def parse_number(value: str | None, label: str) -> float | None:
    """Turn a form value into a number. Blank means no value."""
    if value is None or not value.strip():
        return None
    try:
        number = float(value)
    except ValueError:
        raise ValidationError(f"{label} must be a number.") from None
    if not math.isfinite(number):
        raise ValidationError(f"{label} must be a number.")
    return number


def _required(value: str | None, label: str) -> None:
    if not value:
        raise ValidationError(f"{label} is required.")


def _require(found: bool, message: str) -> None:
    """A reference to something that doesn't exist: what a foreign key used to catch."""
    if not found:
        raise ValidationError(message)


def _check_contribution(value: str | None) -> None:
    if value and value not in {stored for stored, _ in CONTRIBUTION_CHOICES}:
        raise ValidationError("Choose a contribution from the list.")


def _check_event(event: FloodEvent) -> None:
    _required(event.name, "Event name")
    _required(event.start_date, "Start date")
    check_date_range(event.start_date, event.end_date)


def _check_area(entry: AreaEntry) -> None:
    _required(entry.name, "Area name")
    _required(entry.location_name, f"Location for area '{entry.name}'")
    _required(entry.country, f"Country for area '{entry.name}'")
    check_date_range(entry.flooded_from, entry.flooded_until, "Flooded-from date", "Flooded-until date")
    if entry.latitude is not None and not -90 <= entry.latitude <= 90:
        raise ValidationError("Latitude must be between -90 and 90.")
    if entry.longitude is not None and not -180 <= entry.longitude <= 180:
        raise ValidationError("Longitude must be between -180 and 180.")


def _link_area(conn: Session, event_id: int, entry: AreaEntry) -> None:
    """Link an area to an event, reusing the location and area if they already exist."""
    location_id = repo.find_location_id(conn, entry.location_name, entry.country)
    if location_id is None:
        location_id = repo.insert_location(conn, Location(
            name=entry.location_name, country=entry.country, latitude=entry.latitude, longitude=entry.longitude))
    area_id = repo.find_area_id(conn, entry.name, location_id)
    if area_id is None:
        area_id = repo.insert_area(conn, AffectedArea(
            name=entry.name, location_id=location_id, area_type=entry.area_type))
    if repo.is_area_of_event(conn, event_id, area_id):
        raise ValidationError("That area is already linked to this flood event.")
    repo.insert_affects(conn, event_id, area_id, entry)


def _find_or_create_cause(conn: Session, cause_type: str) -> int:
    return repo.find_cause_id(conn, cause_type) or repo.insert_cause(conn, cause_type)


# Writes are only visible once the operation is sent, so these count the links that will remain.

def _remove_area_if_unlinked(conn: Session, area_id: int, unlinked_event: int) -> None:
    if repo.count_events_of_area(conn, area_id, excluding_event=unlinked_event) == 0:
        repo.delete_area(conn, area_id)


def _remove_response_if_unlinked(conn: Session, response_id: int, unlinked_event: int) -> None:
    if repo.count_events_of_response(conn, response_id, excluding_event=unlinked_event) == 0:
        repo.delete_provides_of_response(conn, response_id)
        repo.delete_response(conn, response_id)


def _remove_concept_if_unused(conn: Session, concept_id: int | None, term_id: int) -> None:
    if concept_id is not None and repo.count_terms_of_concept(conn, concept_id, excluding_term=term_id) == 0:
        repo.delete_concept(conn, concept_id)


class FloodService:
    def __init__(self, store=None, graph: str | None = None):
        """store: a dal.store store (Virtuoso by default, from the environment); graph: the named graph IRI."""
        self.store = store if store is not None else store_from_environment()
        self.graph = graph or graph_from_environment()

    @contextmanager
    def _transaction(self) -> Iterator[Session]:
        """Reads go to the store at once; writes are sent together at the end, or not at all on an error."""
        with session(self.store, self.graph) as conn:
            yield conn

    def store_description(self) -> str:
        return f"{self.store.describe()}, named graph <{self.graph}>"

    # ------------------------------------------------------------ Overview

    def overview(self) -> dict:
        with self._transaction() as conn:
            counts = repo.count_individuals(conn)
            return {
                "classes": [{"name": repo.TABLE_TO_CLASS[table], "table": table, "count": n}
                            for table, n in counts.items()],
                "counts": counts,
                "triples": repo.count_triples(conn),
                "store": self.store_description(),
                "events": repo.search_flood_events(conn, "", "", ""),
                "rules": repo.check_rules(conn),
            }

    def counts(self) -> dict[str, int]:
        """Individuals per class, keyed by the Milestone 4 table name."""
        with self._transaction() as conn:
            return repo.count_individuals(conn)

    def rule_violations(self) -> list[dict]:
        with self._transaction() as conn:
            return [r for r in repo.check_rules(conn) if r["violations"]]

    # ------------------------------------------------------------ Flood events

    def search_events(self, location: str = "", impact: str = "", source: str = "") -> list[dict]:
        with self._transaction() as conn:
            return repo.search_flood_events(conn, location.strip(), impact.strip(), source.strip())

    def get_event(self, event_id: int) -> FloodEvent:
        with self._transaction() as conn:
            return self._require_event(conn, event_id)

    def event_detail(self, event_id: int) -> dict:
        with self._transaction() as conn:
            return {
                "event": self._require_event(conn, event_id),
                "areas": repo.list_event_areas(conn, event_id),
                "causes": repo.list_event_causes(conn, event_id),
                "responses": repo.list_event_responses(conn, event_id),
                "reports": repo.list_event_reports(conn, event_id),
                "all_causes": repo.list_causes(conn),
                "all_responses": repo.list_responses(conn),
                "all_providers": repo.list_providers(conn),
            }

    def new_event_options(self) -> dict:
        with self._transaction() as conn:
            return {"all_causes": repo.list_causes(conn)}

    def create_event(self, event: FloodEvent, areas: list[AreaEntry], cause_ids: Iterable[int] = (),
                     new_cause_type: str | None = None, contributions: dict[int, str | None] | None = None,
                     new_cause_contribution: str | None = None) -> int:
        """Save the event, its areas and its causes together, or nothing at all."""
        _check_event(event)
        if not areas:
            raise ValidationError("A flood event must affect at least one area.")
        for entry in areas:
            _check_area(entry)
        cause_ids = list(cause_ids)
        if not cause_ids and not new_cause_type:
            raise ValidationError("A flood event must have at least one cause.")
        for contribution in [*(contributions or {}).values(), new_cause_contribution]:
            _check_contribution(contribution)

        with self._transaction() as conn:
            self._check_event_key(conn, event)
            for cause_id in cause_ids:
                _require(repo.cause_exists(conn, cause_id), "The chosen cause doesn't exist.")
            event_id = repo.insert_flood_event(conn, event)
            for entry in areas:
                _link_area(conn, event_id, entry)
            all_cause_ids = set(cause_ids)
            all_contributions = dict(contributions or {})
            if new_cause_type:
                new_cause_id = _find_or_create_cause(conn, new_cause_type)
                all_cause_ids.add(new_cause_id)
                if new_cause_contribution:
                    all_contributions[new_cause_id] = new_cause_contribution
            for cause_id in sorted(all_cause_ids):
                repo.insert_causes(conn, cause_id, event_id, all_contributions.get(cause_id))
            return event_id

    def update_event(self, event: FloodEvent) -> None:
        _check_event(event)
        with self._transaction() as conn:
            self._require_event(conn, event.id)
            self._check_event_key(conn, event)
            repo.update_flood_event(conn, event)

    def delete_event(self, event_id: int) -> None:
        """Reports must go first: they are the record of who said what, so they aren't deleted implicitly."""
        with self._transaction() as conn:
            self._require_event(conn, event_id)
            reports = repo.count_reports_of_event(conn, event_id)
            if reports:
                raise ValidationError(
                    f"This flood event still has {reports} report(s). Delete them first, then delete the event.")
            for area in repo.list_event_areas(conn, event_id):
                repo.delete_affects(conn, event_id, area["Id"])
                _remove_area_if_unlinked(conn, area["Id"], event_id)
            repo.delete_all_causes_of_event(conn, event_id)
            for response_id in repo.list_response_ids_of_event(conn, event_id):
                repo.delete_responds_to(conn, response_id, event_id)
                _remove_response_if_unlinked(conn, response_id, event_id)
            repo.delete_flood_event(conn, event_id)

    # ------------------------------------------------------------ Areas of an event

    def add_area(self, event_id: int, entry: AreaEntry) -> None:
        _check_area(entry)
        with self._transaction() as conn:
            self._require_event(conn, event_id)
            _link_area(conn, event_id, entry)

    def remove_area(self, event_id: int, area_id: int) -> None:
        with self._transaction() as conn:
            if not repo.is_area_of_event(conn, event_id, area_id):
                raise NotFoundError("That area isn't linked to this flood event.")
            if repo.count_areas_of_event(conn, event_id) == 1:
                raise ValidationError("A flood event must affect at least one area, so its last area can't be removed.")
            reports = repo.count_reports_of_event_area(conn, event_id, area_id)
            if reports:
                raise ValidationError(f"{reports} report(s) refer to this area. Delete them first.")
            repo.delete_affects(conn, event_id, area_id)
            _remove_area_if_unlinked(conn, area_id, event_id)

    # ------------------------------------------------------------ Causes of an event

    def add_cause(self, event_id: int, cause_id: int | None, new_cause_type: str | None,
                  contribution: str | None) -> None:
        if not cause_id and not new_cause_type:
            raise ValidationError("Choose a cause or enter a new one.")
        _check_contribution(contribution)
        with self._transaction() as conn:
            self._require_event(conn, event_id)
            if new_cause_type:
                cause_id = _find_or_create_cause(conn, new_cause_type)
            else:
                _require(repo.cause_exists(conn, cause_id), "The chosen cause doesn't exist.")
            if repo.is_cause_of_event(conn, cause_id, event_id):
                raise ValidationError("That cause is already linked to this flood event.")
            repo.insert_causes(conn, cause_id, event_id, contribution)

    def update_cause_contribution(self, event_id: int, cause_id: int, contribution: str | None) -> None:
        """A blank contribution clears the value."""
        _check_contribution(contribution)
        with self._transaction() as conn:
            if not repo.update_causes_contribution(conn, cause_id, event_id, contribution):
                raise NotFoundError("That cause isn't linked to this flood event.")

    def remove_cause(self, event_id: int, cause_id: int) -> None:
        with self._transaction() as conn:
            if not repo.is_cause_of_event(conn, cause_id, event_id):
                raise NotFoundError("That cause isn't linked to this flood event.")
            if repo.count_causes_of_event(conn, event_id) == 1:
                raise ValidationError("A flood event must have at least one cause, so its last cause can't be removed.")
            repo.delete_causes(conn, cause_id, event_id)

    # ------------------------------------------------------------ Responses to an event

    def add_response(self, event_id: int, response_id: int | None, new_response_type: str | None,
                     provider_id: int | None, new_provider_name: str | None, role: str | None,
                     start_date: str | None, end_date: str | None) -> None:
        """Link a response to the event. A response must end up with a provider, so a new one needs one."""
        check_date_range(start_date, end_date, "Response start date", "Response end date")
        if not response_id and not new_response_type:
            raise ValidationError("Choose a response or enter a new one.")
        with self._transaction() as conn:
            self._require_event(conn, event_id)
            new_response = False
            if new_response_type:
                found = repo.find_response_id(conn, new_response_type)
                new_response = found is None
                response_id = found or repo.insert_response(conn, new_response_type)
            else:
                _require(repo.response_exists(conn, response_id), "The chosen response doesn't exist.")
            if not new_response and repo.is_response_of_event(conn, response_id, event_id):
                raise ValidationError("That response is already linked to this flood event.")
            if new_provider_name:
                provider_id = repo.find_provider_id(conn, new_provider_name) or repo.insert_provider(conn, new_provider_name)
            elif provider_id:
                _require(repo.provider_exists(conn, provider_id), "The chosen provider doesn't exist.")
            if provider_id:
                repo.insert_provides_if_missing(conn, provider_id, response_id, role)
            elif new_response or repo.count_providers_of_response(conn, response_id) == 0:
                raise ValidationError("An emergency response must have at least one assistance provider.")
            repo.insert_responds_to(conn, response_id, event_id, start_date, end_date)

    def remove_response(self, event_id: int, response_id: int) -> None:
        with self._transaction() as conn:
            if not repo.is_response_of_event(conn, response_id, event_id):
                raise NotFoundError("That response isn't linked to this flood event.")
            repo.delete_responds_to(conn, response_id, event_id)
            _remove_response_if_unlinked(conn, response_id, event_id)

    # ------------------------------------------------------------ Reports

    def report_options(self, event_id: int) -> dict:
        with self._transaction() as conn:
            return {
                "event": self._require_event(conn, event_id),
                "areas": repo.list_event_areas(conn, event_id),
                "sources": repo.list_sources(conn),
                "terms": repo.list_terms(conn),
                "impacts": repo.list_impacts(conn),
            }

    def add_report(self, report: Report, confirm_duplicate: bool = False) -> int:
        for value, label in ((report.source_id, "Source"), (report.term_id, "Term"), (report.impact_id, "Impact"),
                             (report.affected_area_id, "Area"), (report.report_date, "Report date")):
            _required(value, label)
        check_date(report.report_date, "Report date")
        if report.quantity is not None and report.quantity < 0:
            raise ValidationError("Quantity cannot be negative.")

        with self._transaction() as conn:
            self._require_event(conn, report.flood_event_id)
            _require(repo.source_exists(conn, report.source_id), "The chosen source doesn't exist.")
            _require(repo.get_term(conn, report.term_id) is not None, "The chosen term doesn't exist.")
            _require(repo.impact_exists(conn, report.impact_id), "The chosen impact doesn't exist.")
            if not repo.is_area_of_event(conn, report.flood_event_id, report.affected_area_id):
                raise ValidationError("A report's area must be one of the areas this flood event affected.")
            if not confirm_duplicate and repo.count_identical_reports(conn, report):
                raise DuplicateReportWarning(
                    "An identical report already exists (same source, term, impact, area, date, quantity and unit).")
            return repo.insert_report(conn, report)

    def delete_report(self, event_id: int, report_id: int) -> None:
        with self._transaction() as conn:
            if not repo.report_belongs_to_event(conn, event_id, report_id):
                raise NotFoundError("That report doesn't exist for this flood event.")
            repo.delete_report(conn, report_id)

    # ------------------------------------------------------------ Terms and concepts

    def term_overview(self) -> dict:
        with self._transaction() as conn:
            return {"terms": repo.list_terms(conn), "concepts": repo.list_concepts(conn)}

    def add_term(self, label: str | None, concept_id: int | None, new_concept_label: str | None) -> None:
        """A concept can only be created here, while mapping a term to it."""
        _required(label, "Term label")
        with self._transaction() as conn:
            if repo.find_term_id(conn, label) is not None:
                raise ValidationError("A term with this label already exists.")
            repo.insert_term(conn, label, self._resolve_concept(conn, concept_id, new_concept_label))

    def map_term(self, term_id: int, concept_id: int | None, new_concept_label: str | None) -> None:
        with self._transaction() as conn:
            term = self._require_term(conn, term_id)
            new_concept = self._resolve_concept(conn, concept_id, new_concept_label)
            repo.update_term_concept(conn, term_id, new_concept)
            if term.common_concept_id != new_concept:
                _remove_concept_if_unused(conn, term.common_concept_id, term_id)

    def delete_term(self, term_id: int) -> None:
        with self._transaction() as conn:
            term = self._require_term(conn, term_id)
            reports = repo.count_reports_of_term(conn, term_id)
            if reports:
                raise ValidationError(f"This term can't be deleted: {reports} report(s) depend on it.")
            repo.delete_term(conn, term_id)
            _remove_concept_if_unused(conn, term.common_concept_id, term_id)

    # ------------------------------------------------------------ Helpers

    @staticmethod
    def _resolve_concept(conn: Session, concept_id: int | None, new_label: str | None) -> int | None:
        if new_label:
            return repo.find_concept_id(conn, new_label) or repo.insert_concept(conn, new_label)
        if concept_id is not None:
            _require(repo.concept_exists(conn, concept_id), "The chosen concept doesn't exist.")
        return concept_id

    @staticmethod
    def _check_event_key(conn: Session, event: FloodEvent) -> None:
        """Name and start date identify an event (the relational UNIQUE key), so no two may share them."""
        other = repo.find_flood_event_id(conn, event.name, event.start_date)
        if other is not None and other != event.id:
            raise ValidationError("A flood event with this name and start date already exists.")

    @staticmethod
    def _require_event(conn: Session, event_id: int) -> FloodEvent:
        event = repo.get_flood_event(conn, event_id)
        if event is None:
            raise NotFoundError("That flood event doesn't exist.")
        return event

    @staticmethod
    def _require_term(conn: Session, term_id: int):
        term = repo.get_term(conn, term_id)
        if term is None:
            raise NotFoundError("That term doesn't exist.")
        return term
