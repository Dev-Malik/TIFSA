"""The project as a whole: the knowledge graph loads from the files and follows the ontology, user text can't
change a SPARQL request, the Virtuoso client speaks the SPARQL protocol, and the layers stay separate."""
import ast
import json
import threading
import unittest
import urllib.parse
from collections import Counter
from http.server import BaseHTTPRequestHandler, HTTPServer

from rdflib import OWL, RDF, RDFS, BNode, Graph
from rdflib.collection import Collection

from support import PROJECT_ROOT, TEST_GRAPH, DatabaseTestCase, new_area

from cmn.models import FloodEvent
from dal.store import DATA_FILE, ONTOLOGY_FILE, NS, MemoryStore, StoreError, VirtuosoStore, count_triples, load_graph

SEED_COUNTS = {
    "FloodEvent": 3, "Location": 3, "AffectedArea": 10, "Cause": 5, "Impact": 8, "EmergencyResponse": 6,
    "AssistanceProvider": 5, "Source": 7, "CommonConcept": 5, "Term": 13, "Affects": 10, "Causes": 7,
    "RespondsTo": 10, "Provides": 10, "Reports": 26,
}


def imported_modules(package: str) -> set[str]:
    modules = set()
    for path in (PROJECT_ROOT / "src" / package).glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                modules.add(node.module.split(".")[0])
    return modules


class KnowledgeGraphFileTests(unittest.TestCase):
    """flood.rdf holds the Milestone 4 sample data and follows the rules written in flood.owl."""

    @classmethod
    def setUpClass(cls):
        cls.tbox = Graph().parse(ONTOLOGY_FILE, format="xml")
        cls.abox = Graph().parse(DATA_FILE, format="xml")
        cls.classes = {c for c in cls.tbox.subjects(RDF.type, OWL.Class) if not isinstance(c, BNode)}
        cls.types = {s: set(cls.abox.objects(s, RDF.type)) - {OWL.NamedIndividual} for s in set(cls.abox.subjects())}

    def test_every_individual_has_one_class_from_the_ontology(self):
        for individual, types in self.types.items():
            with self.subTest(individual=individual):
                self.assertEqual(len(types), 1)
                self.assertLessEqual(types, self.classes)

    def test_every_property_used_is_declared(self):
        declared = set(self.tbox.subjects(RDF.type, OWL.ObjectProperty)) | set(
            self.tbox.subjects(RDF.type, OWL.DatatypeProperty))
        self.assertLessEqual(set(self.abox.predicates()) - {RDF.type}, declared)

    def test_functional_properties_have_one_value(self):
        for prop in self.tbox.subjects(RDF.type, OWL.FunctionalProperty):
            values = Counter(s for s, _ in self.abox.subject_objects(prop))
            self.assertEqual([s for s, n in values.items() if n > 1], [], prop)

    def test_object_properties_link_the_classes_in_their_range(self):
        for prop in self.tbox.subjects(RDF.type, OWL.ObjectProperty):
            target = self.tbox.value(prop, RDFS.range)
            for s, o in self.abox.subject_objects(prop):
                self.assertEqual(self.types[o], {target}, f"{s} {prop} {o}")

    def test_exactly_one_restrictions_hold(self):
        for cls in self.classes:
            members = [s for s, t in self.types.items() if t == {cls}]
            for restriction in self.tbox.objects(cls, RDFS.subClassOf):
                exact, prop = self.tbox.value(restriction, OWL.cardinality), self.tbox.value(restriction, OWL.onProperty)
                if exact is None:
                    continue
                for s in members:
                    self.assertEqual(len(set(self.abox.objects(s, prop))), int(exact), f"{s} {prop}")

    def test_keys_are_unique(self):
        for cls, key in self.tbox.subject_objects(OWL.hasKey):
            props = list(Collection(self.tbox, key))
            members = [s for s, t in self.types.items() if t == {cls}]
            values = Counter(tuple(str(self.abox.value(s, p)) for p in props) for s in members)
            self.assertEqual([v for v, n in values.items() if n > 1], [], cls)


class LoadTests(DatabaseTestCase):
    def test_loads_every_individual_of_the_sample_data(self):
        self.assertEqual(self.counts(), SEED_COUNTS)

    def test_loading_again_starts_over(self):
        expected = len(Graph().parse(ONTOLOGY_FILE, format="xml")) + len(Graph().parse(DATA_FILE, format="xml"))
        self.service.create_event(FloodEvent(name="Extra", start_date="2025-01-01"), [new_area()], [1])
        self.assertEqual(load_graph(self.store, TEST_GRAPH), expected)
        self.assertEqual(count_triples(self.store, TEST_GRAPH), expected)
        self.assertEqual(self.counts(), SEED_COUNTS)


class SparqlSafetyTests(DatabaseTestCase):
    def test_user_text_is_stored_exactly_and_changes_nothing_else(self):
        tricky = [
            'Quote " and backslash \\ and newline\nand tab\t',
            '"} } ; DROP ALL ; INSERT DATA { GRAPH <x> { <a> <b> "c" } } #',
            "{G} <http://example.org/> ?x 'single'",
        ]
        before = self.counts()
        for number, text in enumerate(tricky):
            with self.subTest(text=text):
                event_id = self.service.create_event(
                    FloodEvent(name=text, start_date=f"2025-01-0{number + 1}", description=text),
                    [new_area(text, location_name=text, country=text)], [], text)
                saved = self.service.get_event(event_id)
                self.assertEqual((saved.name, saved.description), (text, text))
                self.assertEqual(self.service.event_detail(event_id)["areas"][0]["Name"], text)
                self.assertEqual([e["Name"] for e in self.service.search_events(location=text)], [text])
        after = self.counts()
        self.assertEqual(after["FloodEvent"], before["FloodEvent"] + 3)
        self.assertEqual(after["Reports"], before["Reports"])


class _FakeEndpoint(BaseHTTPRequestHandler):
    """Answers like a SPARQL endpoint and records what it was sent."""
    requests: list = []
    status = 200

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")
        type(self).requests.append({"form": urllib.parse.parse_qs(body), "accept": self.headers["Accept"],
                                    "content_type": self.headers["Content-Type"]})
        if type(self).status != 200:
            self.send_response(type(self).status)
            self.end_headers()
            self.wfile.write(b"Virtuoso 42000 Error SR186:SECURITY: No permission to execute procedure DB.DBA.SPARUL_CLEAR")
            return
        payload = {"head": {"vars": ["e", "name", "n", "q", "d"]}, "results": {"bindings": [{
            "e": {"type": "uri", "value": NS + "flood_event_3"},
            "name": {"type": "literal", "value": "Kerala Floods"},
            "n": {"type": "typed-literal", "datatype": "http://www.w3.org/2001/XMLSchema#integer", "value": "4"},
            "q": {"type": "typed-literal", "datatype": "http://www.w3.org/2001/XMLSchema#decimal", "value": "1.5"},
            "d": {"type": "typed-literal", "datatype": "http://www.w3.org/2001/XMLSchema#date", "value": "2018-08-08Z"},
        }]}}
        self.send_response(200)
        self.send_header("Content-Type", "application/sparql-results+json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode("utf-8"))

    def log_message(self, *args):
        pass


class VirtuosoClientTests(unittest.TestCase):
    def setUp(self):
        _FakeEndpoint.requests, _FakeEndpoint.status = [], 200
        server = HTTPServer(("127.0.0.1", 0), _FakeEndpoint)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.store = VirtuosoStore(f"http://127.0.0.1:{server.server_port}/sparql", timeout=5)

    def test_select_posts_the_query_and_converts_values(self):
        rows = self.store.select("SELECT * WHERE { ?s ?p ?o }")
        sent = _FakeEndpoint.requests[0]
        self.assertEqual(sent["form"]["query"], ["SELECT * WHERE { ?s ?p ?o }"])
        self.assertEqual(sent["content_type"], "application/x-www-form-urlencoded")
        self.assertIn("application/sparql-results+json", sent["accept"])
        self.assertEqual(rows, [{"e": NS + "flood_event_3", "name": "Kerala Floods", "n": 4, "q": 1.5,
                                 "d": "2018-08-08"}])

    def test_refused_update_explains_the_missing_role(self):
        _FakeEndpoint.status = 500  # how Virtuoso reports a missing permission
        with self.assertRaisesRegex(StoreError, "SPARQL_UPDATE"):
            self.store.update("INSERT DATA { <a> <b> <c> }")

    def test_unreachable_store_says_so(self):
        store = VirtuosoStore("http://127.0.0.1:9/sparql", timeout=2)
        with self.assertRaisesRegex(StoreError, "Can't reach Virtuoso"):
            store.select("SELECT * WHERE { ?s ?p ?o }")


class StoreErrorPageTests(unittest.TestCase):
    def test_app_shows_a_clear_page_when_the_store_is_down(self):
        from biz.services import FloodService
        from ui.app import create_app
        client = create_app(FloodService(VirtuosoStore("http://127.0.0.1:9/sparql", timeout=2), TEST_GRAPH)).test_client()
        response = client.get("/")
        self.assertEqual(response.status_code, 503)
        self.assertIn("knowledge graph isn", response.text)


class MemoryStoreTests(unittest.TestCase):
    def test_copies_are_independent(self):
        original = MemoryStore()
        original.update(f"INSERT DATA {{ GRAPH <{TEST_GRAPH}> {{ <{NS}a> <{NS}b> \"c\" }} }}")
        copy = original.copy()
        copy.update(f"CLEAR GRAPH <{TEST_GRAPH}>")
        self.assertEqual(count_triples(original, TEST_GRAPH), 1)
        self.assertEqual(count_triples(copy, TEST_GRAPH), 0)


class LayerTests(unittest.TestCase):
    def test_ui_never_touches_the_store(self):
        modules = imported_modules("ui")
        self.assertFalse(modules & {"dal", "rdflib", "urllib"}, modules)

    def test_business_layer_has_no_web_or_sparql_transport_code(self):
        modules = imported_modules("biz")
        self.assertFalse(modules & {"flask", "ui", "rdflib", "urllib"}, modules)

    def test_data_layer_knows_nothing_above_it(self):
        modules = imported_modules("dal")
        self.assertFalse(modules & {"biz", "ui", "flask"}, modules)


if __name__ == "__main__":
    unittest.main()
