"""Data access: one function per SPARQL operation the app needs, against the named graph of a Session.

Reads run at once and return plain values (ids as int). Writes are queued on the session and sent together
when the business operation finishes (see dal.store.Session).

Individuals are named <kind>_<number>, e.g. flood_event_3, so the app can keep integer ids in its URLs;
relationship individuals are named after both ends, e.g. area_flooding_3_7 (event 3, area 7). Never put
user text into a query except through _text(), which escapes it as a SPARQL string literal.
"""
from decimal import Decimal

from cmn.models import (
    AffectedArea,
    AreaEntry,
    AssistanceProvider,
    Cause,
    CommonConcept,
    EmergencyResponse,
    FloodEvent,
    Impact,
    Location,
    Report,
    Source,
    Term,
)
from dal.store import NS, XSD, Session

OWL_NAMED_INDIVIDUAL = "<http://www.w3.org/2002/07/owl#NamedIndividual>"

# Relational table (as named in Milestone 4) -> ontology class. Kept so counts read the same as before.
TABLE_TO_CLASS = {
    "FloodEvent": "FloodEvent", "Location": "Location", "AffectedArea": "AffectedArea", "Cause": "Cause",
    "Impact": "Impact", "EmergencyResponse": "EmergencyResponse", "AssistanceProvider": "AssistanceProvider",
    "Source": "Source", "CommonConcept": "CommonConcept", "Term": "Term", "Affects": "AreaFlooding",
    "Causes": "CauseContribution", "RespondsTo": "ResponseActivity", "Provides": "Provision", "Reports": "Report",
}


# ---------------------------------------------------------------- Building SPARQL


def iri(kind: str, *ids: int) -> str:
    return f"<{NS}{kind}_{'_'.join(str(int(i)) for i in ids)}>"


def _p(name: str) -> str:
    """An ontology term as a full IRI (updates are sent without PREFIX lines)."""
    return f"<{NS}{name}>"


def _id(uri: str) -> int:
    return int(uri.rsplit("_", 1)[1])


def _text(value: str) -> str:
    """A string literal. Escapes everything SPARQL treats specially, so user text can't change the query."""
    escaped = (value.replace("\\", "\\\\").replace('"', '\\"')
               .replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t"))
    return f'"{escaped}"'


def _date(value: str) -> str:
    return f"{_text(value)}^^<{XSD}date>"


def _decimal(value: float) -> str:
    text = format(Decimal(repr(float(value))), "f")  # exact, never scientific notation
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return f'"{text}"^^<{XSD}decimal>'


def _same_text(variable: str, value: str) -> str:
    """Case-insensitive equality, like COLLATE NOCASE in the relational version."""
    return f"LCASE(STR({variable})) = LCASE({_text(value)})"


def _contains(variable: str, value: str) -> str:
    """Case-insensitive 'contains'. The text is a plain string, so % and _ have no special meaning."""
    return f"CONTAINS(LCASE(STR({variable})), LCASE({_text(value)}))"


def _insert(s: Session, subject: str, class_name: str | None, values: list[tuple[str, str | None]]) -> None:
    """Insert one individual (when class_name is given) or extra values. None values are left out."""
    lines = [f"{subject} a {_p(class_name)}, {OWL_NAMED_INDIVIDUAL} ."] if class_name else []
    lines += [f"{subject} {_p(prop)} {value} ." for prop, value in values if value is not None]
    if lines:
        s.write(f"INSERT DATA {{ GRAPH {s.g} {{ {' '.join(lines)} }} }}")


def _delete_individual(s: Session, subject: str) -> None:
    s.write(f"DELETE {{ GRAPH {s.g} {{ {subject} ?p ?o }} }} WHERE {{ GRAPH {s.g} {{ {subject} ?p ?o }} }}")


def _delete_values(s: Session, subject: str, props: list[str]) -> None:
    for prop in props:
        s.write(f"DELETE {{ GRAPH {s.g} {{ {subject} {_p(prop)} ?o }} }} "
                f"WHERE {{ GRAPH {s.g} {{ {subject} {_p(prop)} ?o }} }}")


def _delete_where(s: Session, pattern: str) -> None:
    """Delete every individual ?x matching the pattern, with all its values."""
    s.write(f"DELETE {{ GRAPH {s.g} {{ ?x ?p ?o }} }} WHERE {{ GRAPH {s.g} {{ {pattern} ?x ?p ?o }} }}")


def _count(s: Session, pattern: str) -> int:
    rows = s.select(f"SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH {s.g} {{ {pattern} }} }}")
    return rows[0]["n"] if rows else 0


def _exists(s: Session, subject: str, class_name: str) -> bool:
    return _count(s, f"{subject} a :{class_name} .") > 0


def _find(s: Session, class_name: str, conditions: str) -> int | None:
    rows = s.select(f"SELECT ?x WHERE {{ GRAPH {s.g} {{ ?x a :{class_name} . {conditions} }} }}")
    return min((_id(r["x"]) for r in rows), default=None)


def _new(s: Session, kind: str, class_name: str) -> tuple[int, str]:
    number = s.new_id(kind, class_name)
    return number, iri(kind, number)


def _order(rows: list[dict], *keys: str) -> list[dict]:
    """Sort in Python so every store returns the same order (missing values first, like SQL NULLs)."""
    return sorted(rows, key=lambda r: tuple((r.get(k) is not None, r.get(k) or "") for k in keys))


# ---------------------------------------------------------------- Overview


def count_individuals(s: Session) -> dict[str, int]:
    """Individuals per class, keyed by the Milestone 4 table name (e.g. Affects for AreaFlooding)."""
    rows = s.select(f"""
        SELECT ?c (COUNT(?x) AS ?n) WHERE {{ GRAPH {s.g} {{ ?x a ?c . FILTER(STRSTARTS(STR(?c), "{NS}")) }} }}
        GROUP BY ?c""")
    by_class = {r["c"][len(NS):]: r["n"] for r in rows}
    return {table: by_class.get(cls, 0) for table, cls in TABLE_TO_CLASS.items()}


def count_triples(s: Session) -> int:
    return _count(s, "?s ?p ?o .")


# ---------------------------------------------------------------- FloodEvent


def insert_flood_event(s: Session, event: FloodEvent) -> int:
    number, subject = _new(s, "flood_event", "FloodEvent")
    _insert(s, subject, "FloodEvent", [
        ("name", _text(event.name)), ("startDate", _date(event.start_date)),
        ("endDate", _date(event.end_date) if event.end_date else None),
        ("description", _text(event.description) if event.description else None),
    ])
    return number


def get_flood_event(s: Session, event_id: int) -> FloodEvent | None:
    e = iri("flood_event", event_id)
    rows = s.select(f"""
        SELECT ?name ?start ?end ?description WHERE {{ GRAPH {s.g} {{
            {e} a :FloodEvent ; :name ?name ; :startDate ?start .
            OPTIONAL {{ {e} :endDate ?end }} OPTIONAL {{ {e} :description ?description }} }} }}""")
    if not rows:
        return None
    r = rows[0]
    return FloodEvent(id=event_id, name=r["name"], start_date=r["start"], end_date=r.get("end"),
                      description=r.get("description"))


def find_flood_event_id(s: Session, name: str, start_date: str) -> int | None:
    """The event with exactly this name and start date: the key from the relational schema."""
    return _find(s, "FloodEvent", f"?x :name ?n ; :startDate ?d . "
                                  f"FILTER(STR(?n) = {_text(name)} && ?d = {_date(start_date)})")


def update_flood_event(s: Session, event: FloodEvent) -> None:
    subject = iri("flood_event", event.id)
    _delete_values(s, subject, ["name", "startDate", "endDate", "description"])
    _insert(s, subject, None, [
        ("name", _text(event.name)), ("startDate", _date(event.start_date)),
        ("endDate", _date(event.end_date) if event.end_date else None),
        ("description", _text(event.description) if event.description else None),
    ])


def delete_flood_event(s: Session, event_id: int) -> None:
    _delete_individual(s, iri("flood_event", event_id))


def search_flood_events(s: Session, location: str, impact: str, source: str) -> list[dict]:
    """Events matching every non-empty filter. Each filter is a case-insensitive 'contains'."""
    filters = []
    if location:
        filters.append(f"""FILTER EXISTS {{ ?af a :AreaFlooding ; :forEvent ?e ; :forArea ?a .
            ?a :name ?an ; :locatedIn ?l . ?l :name ?ln ; :country ?lc .
            FILTER({_contains('?an', location)} || {_contains('?ln', location)} || {_contains('?lc', location)}) }}""")
    if impact:
        filters.append(f"""FILTER EXISTS {{ ?r a :Report ; :forEvent ?e ; :aboutImpact ?i . ?i :name ?in .
            FILTER({_contains('?in', impact)}) }}""")
    if source:
        filters.append(f"""FILTER EXISTS {{ ?r2 a :Report ; :forEvent ?e ; :fromSource ?src . ?src :name ?sn .
            FILTER({_contains('?sn', source)}) }}""")
    events = s.select(f"""
        SELECT ?e ?name ?start ?end WHERE {{ GRAPH {s.g} {{
            ?e a :FloodEvent ; :name ?name ; :startDate ?start . OPTIONAL {{ ?e :endDate ?end }}
            {' '.join(filters)} }} }}""")
    if not events:
        return []

    places: dict[int, list[str]] = {}
    for r in _order(s.select(f"""
            SELECT ?e ?ln ?lc WHERE {{ GRAPH {s.g} {{
                ?af a :AreaFlooding ; :forEvent ?e ; :forArea ?a . ?a :locatedIn ?l . ?l :name ?ln ; :country ?lc }} }}"""),
            "ln", "lc"):
        place = f"{r['ln']} ({r['lc']})"
        places.setdefault(_id(r["e"]), [])
        if place not in places[_id(r["e"])]:
            places[_id(r["e"])].append(place)
    area_counts = _counts_by_event(s, ":AreaFlooding")
    report_counts = _counts_by_event(s, ":Report")

    rows = [{
        "Id": _id(r["e"]), "Name": r["name"], "StartDate": r["start"], "EndDate": r.get("end"),
        "Locations": ", ".join(places.get(_id(r["e"]), [])) or None,
        "AreaCount": area_counts.get(_id(r["e"]), 0), "ReportCount": report_counts.get(_id(r["e"]), 0),
    } for r in events]
    rows.sort(key=lambda r: r["Name"])
    rows.sort(key=lambda r: r["StartDate"], reverse=True)  # newest first, then by name
    return rows


def _counts_by_event(s: Session, class_name: str) -> dict[int, int]:
    rows = s.select(f"""
        SELECT ?e (COUNT(?x) AS ?n) WHERE {{ GRAPH {s.g} {{ ?x a {class_name} ; :forEvent ?e }} }} GROUP BY ?e""")
    return {_id(r["e"]): r["n"] for r in rows}


# ---------------------------------------------------------------- Location and AffectedArea


def find_location_id(s: Session, name: str, country: str) -> int | None:
    key = ("location", name.lower(), country.lower())
    if key in s.created:
        return s.created[key]
    return _find(s, "Location", f"?x :name ?n ; :country ?c . "
                                f"FILTER({_same_text('?n', name)} && {_same_text('?c', country)})")


def insert_location(s: Session, location: Location) -> int:
    number, subject = _new(s, "location", "Location")
    _insert(s, subject, "Location", [
        ("name", _text(location.name)), ("country", _text(location.country)),
        ("latitude", _decimal(location.latitude) if location.latitude is not None else None),
        ("longitude", _decimal(location.longitude) if location.longitude is not None else None),
    ])
    s.created[("location", location.name.lower(), location.country.lower())] = number
    return number


def find_area_id(s: Session, name: str, location_id: int) -> int | None:
    key = ("area", name.lower(), location_id)
    if key in s.created:
        return s.created[key]
    return _find(s, "AffectedArea", f"?x :name ?n ; :locatedIn {iri('location', location_id)} . "
                                    f"FILTER({_same_text('?n', name)})")


def insert_area(s: Session, area: AffectedArea) -> int:
    number, subject = _new(s, "area", "AffectedArea")
    _insert(s, subject, "AffectedArea", [
        ("name", _text(area.name)), ("locatedIn", iri("location", area.location_id)),
        ("areaType", _text(area.area_type) if area.area_type else None),
        ("description", _text(area.description) if area.description else None),
    ])
    s.created[("area", area.name.lower(), area.location_id)] = number
    return number


def delete_area(s: Session, area_id: int) -> None:
    _delete_individual(s, iri("area", area_id))


# ---------------------------------------------------------------- AreaFlooding (Affects)


def insert_affects(s: Session, event_id: int, area_id: int, entry: AreaEntry) -> None:
    subject = iri("area_flooding", event_id, area_id)
    _insert(s, subject, "AreaFlooding", [
        ("forEvent", iri("flood_event", event_id)), ("forArea", iri("area", area_id)),
        ("floodedFrom", _date(entry.flooded_from) if entry.flooded_from else None),
        ("floodedUntil", _date(entry.flooded_until) if entry.flooded_until else None),
        ("severity", _text(entry.severity) if entry.severity else None),
    ])
    s.created[("affects", event_id, area_id)] = 1


def delete_affects(s: Session, event_id: int, area_id: int) -> None:
    _delete_individual(s, iri("area_flooding", event_id, area_id))


def list_event_areas(s: Session, event_id: int) -> list[dict]:
    rows = s.select(f"""
        SELECT ?a ?name ?type ?lname ?country ?from ?until ?severity WHERE {{ GRAPH {s.g} {{
            ?af a :AreaFlooding ; :forEvent {iri('flood_event', event_id)} ; :forArea ?a .
            ?a :name ?name ; :locatedIn ?l . ?l :name ?lname ; :country ?country .
            OPTIONAL {{ ?a :areaType ?type }} OPTIONAL {{ ?af :floodedFrom ?from }}
            OPTIONAL {{ ?af :floodedUntil ?until }} OPTIONAL {{ ?af :severity ?severity }} }} }}""")
    return _order([{
        "Id": _id(r["a"]), "Name": r["name"], "AreaType": r.get("type"), "LocationName": r["lname"],
        "Country": r["country"], "FloodedFrom": r.get("from"), "FloodedUntil": r.get("until"),
        "Severity": r.get("severity"),
    } for r in rows], "Name")


def count_areas_of_event(s: Session, event_id: int) -> int:
    return _count(s, f"?af a :AreaFlooding ; :forEvent {iri('flood_event', event_id)} .")


def count_events_of_area(s: Session, area_id: int, excluding_event: int | None = None) -> int:
    pattern = f"?af a :AreaFlooding ; :forArea {iri('area', area_id)} ; :forEvent ?e ."
    if excluding_event is not None:
        pattern += f" FILTER(?e != {iri('flood_event', excluding_event)})"
    return _count(s, pattern)


def is_area_of_event(s: Session, event_id: int, area_id: int) -> bool:
    return ("affects", event_id, area_id) in s.created or _exists(
        s, iri("area_flooding", event_id, area_id), "AreaFlooding")


# ---------------------------------------------------------------- Cause and CauseContribution (Causes)


def list_causes(s: Session) -> list[Cause]:
    rows = s.select(f"""SELECT ?c ?type ?description WHERE {{ GRAPH {s.g} {{
        ?c a :Cause ; :causeType ?type . OPTIONAL {{ ?c :description ?description }} }} }}""")
    return [Cause(id=_id(r["c"]), cause_type=r["type"], description=r.get("description"))
            for r in _order(rows, "type")]


def cause_exists(s: Session, cause_id: int) -> bool:
    return _exists(s, iri("cause", cause_id), "Cause")


def find_cause_id(s: Session, cause_type: str) -> int | None:
    key = ("cause", cause_type.lower())
    if key in s.created:
        return s.created[key]
    return _find(s, "Cause", f"?x :causeType ?t . FILTER({_same_text('?t', cause_type)})")


def insert_cause(s: Session, cause_type: str) -> int:
    number, subject = _new(s, "cause", "Cause")
    _insert(s, subject, "Cause", [("causeType", _text(cause_type))])
    s.created[("cause", cause_type.lower())] = number
    return number


def insert_causes(s: Session, cause_id: int, event_id: int, contribution: str | None) -> None:
    _insert(s, iri("cause_contribution", event_id, cause_id), "CauseContribution", [
        ("forEvent", iri("flood_event", event_id)), ("forCause", iri("cause", cause_id)),
        ("contribution", _text(contribution) if contribution else None),
    ])
    s.created[("causes", event_id, cause_id)] = 1


def is_cause_of_event(s: Session, cause_id: int, event_id: int) -> bool:
    return ("causes", event_id, cause_id) in s.created or _exists(
        s, iri("cause_contribution", event_id, cause_id), "CauseContribution")


def update_causes_contribution(s: Session, cause_id: int, event_id: int, contribution: str | None) -> bool:
    if not is_cause_of_event(s, cause_id, event_id):
        return False
    subject = iri("cause_contribution", event_id, cause_id)
    _delete_values(s, subject, ["contribution"])
    _insert(s, subject, None, [("contribution", _text(contribution) if contribution else None)])
    return True


def delete_causes(s: Session, cause_id: int, event_id: int) -> None:
    _delete_individual(s, iri("cause_contribution", event_id, cause_id))


def delete_all_causes_of_event(s: Session, event_id: int) -> None:
    _delete_where(s, f"?x a {_p('CauseContribution')} ; {_p('forEvent')} {iri('flood_event', event_id)} .")


def list_event_causes(s: Session, event_id: int) -> list[dict]:
    rows = s.select(f"""SELECT ?c ?type ?contribution WHERE {{ GRAPH {s.g} {{
        ?cc a :CauseContribution ; :forEvent {iri('flood_event', event_id)} ; :forCause ?c . ?c :causeType ?type .
        OPTIONAL {{ ?cc :contribution ?contribution }} }} }}""")
    return _order([{"Id": _id(r["c"]), "CauseType": r["type"], "Contribution": r.get("contribution")}
                   for r in rows], "CauseType")


def count_causes_of_event(s: Session, event_id: int) -> int:
    return _count(s, f"?cc a :CauseContribution ; :forEvent {iri('flood_event', event_id)} .")


# ---------------------------------------------------------------- EmergencyResponse, ResponseActivity, Provision


def list_responses(s: Session) -> list[EmergencyResponse]:
    rows = s.select(f"""SELECT ?r ?type ?description WHERE {{ GRAPH {s.g} {{
        ?r a :EmergencyResponse ; :responseType ?type . OPTIONAL {{ ?r :description ?description }} }} }}""")
    return [EmergencyResponse(id=_id(r["r"]), response_type=r["type"], description=r.get("description"))
            for r in _order(rows, "type")]


def response_exists(s: Session, response_id: int) -> bool:
    return _exists(s, iri("response", response_id), "EmergencyResponse")


def find_response_id(s: Session, response_type: str) -> int | None:
    key = ("response", response_type.lower())
    if key in s.created:
        return s.created[key]
    return _find(s, "EmergencyResponse", f"?x :responseType ?t . FILTER({_same_text('?t', response_type)})")


def insert_response(s: Session, response_type: str) -> int:
    number, subject = _new(s, "response", "EmergencyResponse")
    _insert(s, subject, "EmergencyResponse", [("responseType", _text(response_type))])
    s.created[("response", response_type.lower())] = number
    return number


def delete_response(s: Session, response_id: int) -> None:
    _delete_individual(s, iri("response", response_id))


def insert_responds_to(s: Session, response_id: int, event_id: int,
                       start_date: str | None, end_date: str | None) -> None:
    _insert(s, iri("response_activity", event_id, response_id), "ResponseActivity", [
        ("forEvent", iri("flood_event", event_id)), ("forResponse", iri("response", response_id)),
        ("startDate", _date(start_date) if start_date else None),
        ("endDate", _date(end_date) if end_date else None),
    ])


def is_response_of_event(s: Session, response_id: int, event_id: int) -> bool:
    return _exists(s, iri("response_activity", event_id, response_id), "ResponseActivity")


def delete_responds_to(s: Session, response_id: int, event_id: int) -> None:
    _delete_individual(s, iri("response_activity", event_id, response_id))


def list_response_ids_of_event(s: Session, event_id: int) -> list[int]:
    rows = s.select(f"""SELECT ?r WHERE {{ GRAPH {s.g} {{
        ?ra a :ResponseActivity ; :forEvent {iri('flood_event', event_id)} ; :forResponse ?r }} }}""")
    return sorted(_id(r["r"]) for r in rows)


def count_events_of_response(s: Session, response_id: int, excluding_event: int | None = None) -> int:
    pattern = f"?ra a :ResponseActivity ; :forResponse {iri('response', response_id)} ; :forEvent ?e ."
    if excluding_event is not None:
        pattern += f" FILTER(?e != {iri('flood_event', excluding_event)})"
    return _count(s, pattern)


def list_event_responses(s: Session, event_id: int) -> list[dict]:
    rows = s.select(f"""SELECT ?r ?type ?start ?end WHERE {{ GRAPH {s.g} {{
        ?ra a :ResponseActivity ; :forEvent {iri('flood_event', event_id)} ; :forResponse ?r . ?r :responseType ?type .
        OPTIONAL {{ ?ra :startDate ?start }} OPTIONAL {{ ?ra :endDate ?end }} }} }}""")
    providers: dict[int, list[str]] = {}
    for p in _order(s.select(f"""SELECT ?r ?name WHERE {{ GRAPH {s.g} {{
            ?pv a :Provision ; :forResponse ?r ; :byProvider ?p . ?p :name ?name }} }}"""), "name"):
        providers.setdefault(_id(p["r"]), []).append(p["name"])
    return _order([{
        "Id": _id(r["r"]), "ResponseType": r["type"], "StartDate": r.get("start"), "EndDate": r.get("end"),
        "Providers": ", ".join(providers.get(_id(r["r"]), [])) or None,
    } for r in rows], "ResponseType")


def list_providers(s: Session) -> list[AssistanceProvider]:
    rows = s.select(f"""SELECT ?p ?name ?type WHERE {{ GRAPH {s.g} {{
        ?p a :AssistanceProvider ; :name ?name . OPTIONAL {{ ?p :providerType ?type }} }} }}""")
    return [AssistanceProvider(id=_id(r["p"]), name=r["name"], provider_type=r.get("type"))
            for r in _order(rows, "name")]


def provider_exists(s: Session, provider_id: int) -> bool:
    return _exists(s, iri("provider", provider_id), "AssistanceProvider")


def find_provider_id(s: Session, name: str) -> int | None:
    key = ("provider", name.lower())
    if key in s.created:
        return s.created[key]
    return _find(s, "AssistanceProvider", f"?x :name ?n . FILTER({_same_text('?n', name)})")


def insert_provider(s: Session, name: str) -> int:
    number, subject = _new(s, "provider", "AssistanceProvider")
    _insert(s, subject, "AssistanceProvider", [("name", _text(name))])
    s.created[("provider", name.lower())] = number
    return number


def insert_provides_if_missing(s: Session, provider_id: int, response_id: int, role: str | None) -> None:
    """A provider already linked to this response keeps its existing role."""
    subject = iri("provision", response_id, provider_id)
    if _exists(s, subject, "Provision"):
        return
    _insert(s, subject, "Provision", [
        ("forResponse", iri("response", response_id)), ("byProvider", iri("provider", provider_id)),
        ("role", _text(role) if role else None),
    ])


def delete_provides_of_response(s: Session, response_id: int) -> None:
    _delete_where(s, f"?x a {_p('Provision')} ; {_p('forResponse')} {iri('response', response_id)} .")


def count_providers_of_response(s: Session, response_id: int) -> int:
    return _count(s, f"?pv a :Provision ; :forResponse {iri('response', response_id)} .")


# ---------------------------------------------------------------- Report


def list_impacts(s: Session) -> list[Impact]:
    rows = s.select(f"""SELECT ?i ?name ?description WHERE {{ GRAPH {s.g} {{
        ?i a :Impact ; :name ?name . OPTIONAL {{ ?i :description ?description }} }} }}""")
    return [Impact(id=_id(r["i"]), name=r["name"], description=r.get("description")) for r in _order(rows, "name")]


def impact_exists(s: Session, impact_id: int) -> bool:
    return _exists(s, iri("impact", impact_id), "Impact")


def list_sources(s: Session) -> list[Source]:
    rows = s.select(f"""SELECT ?src ?name ?type ?url WHERE {{ GRAPH {s.g} {{
        ?src a :Source ; :name ?name . OPTIONAL {{ ?src :sourceType ?type }} OPTIONAL {{ ?src :url ?url }} }} }}""")
    return [Source(id=_id(r["src"]), name=r["name"], source_type=r.get("type"), url=r.get("url"))
            for r in _order(rows, "name")]


def source_exists(s: Session, source_id: int) -> bool:
    return _exists(s, iri("source", source_id), "Source")


def insert_report(s: Session, report: Report) -> int:
    number, subject = _new(s, "report", "Report")
    _insert(s, subject, "Report", [
        ("forEvent", iri("flood_event", report.flood_event_id)), ("fromSource", iri("source", report.source_id)),
        ("usesTerm", iri("term", report.term_id)), ("aboutImpact", iri("impact", report.impact_id)),
        ("forArea", iri("area", report.affected_area_id)), ("reportDate", _date(report.report_date)),
        ("quantity", _decimal(report.quantity) if report.quantity is not None else None),
        ("unit", _text(report.unit) if report.unit else None),
        ("description", _text(report.description) if report.description else None),
    ])
    return number


def report_belongs_to_event(s: Session, event_id: int, report_id: int) -> bool:
    return _count(s, f"{iri('report', report_id)} a :Report ; :forEvent {iri('flood_event', event_id)} .") > 0


def delete_report(s: Session, report_id: int) -> None:
    _delete_individual(s, iri("report", report_id))


def count_identical_reports(s: Session, report: Report) -> int:
    """Reports with the same five references, date, quantity and unit. A missing value matches a missing value."""
    pattern = (f"?r a :Report ; :forEvent {iri('flood_event', report.flood_event_id)} ; "
               f":fromSource {iri('source', report.source_id)} ; :usesTerm {iri('term', report.term_id)} ; "
               f":aboutImpact {iri('impact', report.impact_id)} ; :forArea {iri('area', report.affected_area_id)} ; "
               f":reportDate ?d . FILTER(?d = {_date(report.report_date)}) ")
    if report.quantity is None:
        pattern += "FILTER NOT EXISTS { ?r :quantity ?anyQuantity } "
    else:
        pattern += f"?r :quantity ?q . FILTER(?q = {_decimal(report.quantity)}) "
    if report.unit is None:
        pattern += "FILTER NOT EXISTS { ?r :unit ?anyUnit } "
    else:
        pattern += f"?r :unit ?u . FILTER(STR(?u) = {_text(report.unit)}) "
    return _count(s, pattern)


def count_reports_of_event(s: Session, event_id: int) -> int:
    return _count(s, f"?r a :Report ; :forEvent {iri('flood_event', event_id)} .")


def count_reports_of_event_area(s: Session, event_id: int, area_id: int) -> int:
    return _count(s, f"?r a :Report ; :forEvent {iri('flood_event', event_id)} ; :forArea {iri('area', area_id)} .")


def count_reports_of_term(s: Session, term_id: int) -> int:
    return _count(s, f"?r a :Report ; :usesTerm {iri('term', term_id)} .")


def list_event_reports(s: Session, event_id: int) -> list[dict]:
    rows = s.select(f"""
        SELECT ?r ?date ?quantity ?unit ?description ?source ?term ?concept ?impact ?area WHERE {{ GRAPH {s.g} {{
            ?r a :Report ; :forEvent {iri('flood_event', event_id)} ; :reportDate ?date ;
               :fromSource ?src ; :usesTerm ?t ; :aboutImpact ?i ; :forArea ?a .
            ?src :name ?source . ?t :label ?term . ?i :name ?impact . ?a :name ?area .
            OPTIONAL {{ ?t :mapsTo ?c . ?c :label ?concept }}
            OPTIONAL {{ ?r :quantity ?quantity }} OPTIONAL {{ ?r :unit ?unit }}
            OPTIONAL {{ ?r :description ?description }} }} }}""")
    result = [{
        "Id": _id(r["r"]), "ReportDate": r["date"], "Quantity": r.get("quantity"), "Unit": r.get("unit"),
        "Description": r.get("description"), "SourceName": r["source"], "TermLabel": r["term"],
        "ConceptLabel": r.get("concept"), "ImpactName": r["impact"], "AreaName": r["area"],
    } for r in rows]
    return sorted(result, key=lambda r: (r["ReportDate"], r["Id"]))


# ---------------------------------------------------------------- Term and CommonConcept


def list_terms(s: Session) -> list[dict]:
    rows = s.select(f"""SELECT ?t ?label ?c ?concept WHERE {{ GRAPH {s.g} {{
        ?t a :Term ; :label ?label . OPTIONAL {{ ?t :mapsTo ?c . ?c :label ?concept }} }} }}""")
    uses = {_id(r["t"]): r["n"] for r in s.select(f"""SELECT ?t (COUNT(?r) AS ?n) WHERE {{ GRAPH {s.g} {{
        ?r a :Report ; :usesTerm ?t }} }} GROUP BY ?t""")}
    return _order([{
        "Id": _id(r["t"]), "Label": r["label"], "CommonConceptId": _id(r["c"]) if r.get("c") else None,
        "ConceptLabel": r.get("concept"), "ReportCount": uses.get(_id(r["t"]), 0),
    } for r in rows], "Label")


def get_term(s: Session, term_id: int) -> Term | None:
    t = iri("term", term_id)
    rows = s.select(f"""SELECT ?label ?c WHERE {{ GRAPH {s.g} {{
        {t} a :Term ; :label ?label . OPTIONAL {{ {t} :mapsTo ?c }} }} }}""")
    if not rows:
        return None
    return Term(id=term_id, label=rows[0]["label"], common_concept_id=_id(rows[0]["c"]) if rows[0].get("c") else None)


def find_term_id(s: Session, label: str) -> int | None:
    """Exact label: the relational schema's UNIQUE(Label) was case-sensitive."""
    return _find(s, "Term", f"?x :label ?l . FILTER(STR(?l) = {_text(label)})")


def insert_term(s: Session, label: str, concept_id: int | None) -> int:
    number, subject = _new(s, "term", "Term")
    _insert(s, subject, "Term", [
        ("label", _text(label)), ("mapsTo", iri("concept", concept_id) if concept_id else None),
    ])
    return number


def update_term_concept(s: Session, term_id: int, concept_id: int | None) -> None:
    subject = iri("term", term_id)
    _delete_values(s, subject, ["mapsTo"])
    _insert(s, subject, None, [("mapsTo", iri("concept", concept_id) if concept_id else None)])


def delete_term(s: Session, term_id: int) -> None:
    _delete_individual(s, iri("term", term_id))


def list_concepts(s: Session) -> list[CommonConcept]:
    rows = s.select(f"""SELECT ?c ?label ?description WHERE {{ GRAPH {s.g} {{
        ?c a :CommonConcept ; :label ?label . OPTIONAL {{ ?c :description ?description }} }} }}""")
    return [CommonConcept(id=_id(r["c"]), label=r["label"], description=r.get("description"))
            for r in _order(rows, "label")]


def concept_exists(s: Session, concept_id: int) -> bool:
    return _exists(s, iri("concept", concept_id), "CommonConcept")


def find_concept_id(s: Session, label: str) -> int | None:
    key = ("concept", label.lower())
    if key in s.created:
        return s.created[key]
    return _find(s, "CommonConcept", f"?x :label ?l . FILTER({_same_text('?l', label)})")


def insert_concept(s: Session, label: str) -> int:
    number, subject = _new(s, "concept", "CommonConcept")
    _insert(s, subject, "CommonConcept", [("label", _text(label))])
    s.created[("concept", label.lower())] = number
    return number


def delete_concept(s: Session, concept_id: int) -> None:
    _delete_individual(s, iri("concept", concept_id))


def count_terms_of_concept(s: Session, concept_id: int, excluding_term: int | None = None) -> int:
    pattern = f"?t a :Term ; :mapsTo {iri('concept', concept_id)} ."
    if excluding_term is not None:
        pattern += f" FILTER(?t != {iri('term', excluding_term)})"
    return _count(s, pattern)


# ---------------------------------------------------------------- Rule check

# Rules the triple store does not enforce. Under the Open World Assumption a missing link is "unknown",
# not an error, so OWL reasoning won't flag these; each query returns the individuals that break one.
_RULE_QUERIES = [
    ("Every flood event affects at least one area",
     "?x a :FloodEvent ; :name ?label . FILTER NOT EXISTS { ?af a :AreaFlooding ; :forEvent ?x }"),
    ("Every affected area is affected by at least one flood event",
     "?x a :AffectedArea ; :name ?label . FILTER NOT EXISTS { ?af a :AreaFlooding ; :forArea ?x }"),
    ("Every flood event has at least one cause",
     "?x a :FloodEvent ; :name ?label . FILTER NOT EXISTS { ?cc a :CauseContribution ; :forEvent ?x }"),
    ("Every emergency response responds to at least one flood event",
     "?x a :EmergencyResponse ; :responseType ?label . FILTER NOT EXISTS { ?ra a :ResponseActivity ; :forResponse ?x }"),
    ("Every emergency response has at least one assistance provider",
     "?x a :EmergencyResponse ; :responseType ?label . FILTER NOT EXISTS { ?pv a :Provision ; :forResponse ?x }"),
    ("Every common concept has at least one term",
     "?x a :CommonConcept ; :label ?label . FILTER NOT EXISTS { ?t a :Term ; :mapsTo ?x }"),
    ("Every report's area is an area affected by that report's flood event",
     "?x a :Report ; :forEvent ?e ; :forArea ?a . BIND(STR(?x) AS ?label) "
     "FILTER NOT EXISTS { ?af a :AreaFlooding ; :forEvent ?e ; :forArea ?a }"),
    ("End dates are not before start dates",
     "{ ?x a :FloodEvent ; :name ?label ; :startDate ?from ; :endDate ?until } UNION "
     "{ ?x a :ResponseActivity ; :startDate ?from ; :endDate ?until . BIND(STR(?x) AS ?label) } UNION "
     "{ ?x a :AreaFlooding ; :floodedFrom ?from ; :floodedUntil ?until . BIND(STR(?x) AS ?label) } "
     "FILTER(?until < ?from)"),
]


def _readable(label: str) -> str:
    """Individuals without a name are shown by their local name, e.g. report_12 -> Report 12."""
    if label.startswith(NS):
        kind, _, number = label[len(NS):].rpartition("_")
        return f"{kind.replace('_', ' ').capitalize()} {number}"
    return label


def check_rules(s: Session) -> list[dict]:
    return [
        {"rule": rule, "violations": sorted(_readable(r["label"]) for r in s.select(
            f"SELECT ?label WHERE {{ GRAPH {s.g} {{ {pattern} }} }}"))}
        for rule, pattern in _RULE_QUERIES
    ]
