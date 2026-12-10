"""Shared test setup: every test gets its own copy of the knowledge graph, loaded from flood.owl and flood.rdf.

By default the tests use the in-memory store. To run the same tests against a running Virtuoso:
    FLOOD_TEST_STORE=virtuoso python -m unittest discover -s tests
They then use a separate test graph (FLOOD_TEST_GRAPH), never the app's graph, and empty it before each test.
"""
import os
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from biz.services import FloodService  # noqa: E402
from cmn.models import AreaEntry  # noqa: E402
from dal.store import DEFAULT_ENDPOINT, MemoryStore, VirtuosoStore, load_graph  # noqa: E402

TEST_GRAPH = os.environ.get("FLOOD_TEST_GRAPH", "https://gitlab.csc.uvic.ca/devmalik/tifsa/flood/test/")
USE_VIRTUOSO = os.environ.get("FLOOD_TEST_STORE", "").lower() == "virtuoso"

_loaded: MemoryStore | None = None


def fresh_store():
    """A store holding exactly the ontology and the sample data, in TEST_GRAPH."""
    global _loaded
    if USE_VIRTUOSO:
        store = VirtuosoStore(os.environ.get("FLOOD_SPARQL_ENDPOINT", DEFAULT_ENDPOINT))
        load_graph(store, TEST_GRAPH)
        return store
    if _loaded is None:  # parse the files once, then give each test a copy
        _loaded = MemoryStore()
        load_graph(_loaded, TEST_GRAPH)
    return _loaded.copy()


class DatabaseTestCase(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.service = FloodService(self.store, TEST_GRAPH)

    def tearDown(self):
        # Whatever a test did, the rules the triple store doesn't enforce must still hold.
        self.assertEqual(self.service.rule_violations(), [])

    def count(self, table: str) -> int:
        """Individuals of the class that replaced this Milestone 4 table, e.g. Affects -> AreaFlooding."""
        return self.service.counts()[table]

    def counts(self) -> dict[str, int]:
        return self.service.counts()


def new_area(name: str = "Testville", **fields) -> AreaEntry:
    return AreaEntry(name=name, location_name=fields.pop("location_name", "Test Province"),
                     country=fields.pop("country", "Testland"), **fields)
