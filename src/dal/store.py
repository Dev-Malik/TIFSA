"""Connection to the knowledge graph: the SPARQL "driver" of the data layer.

Two stores answer the same SPARQL:
- VirtuosoStore sends it over HTTP to a Virtuoso SPARQL endpoint (the real triple store);
- MemoryStore runs it in memory with rdflib (used by the tests, and when Virtuoso isn't available).

A Session groups the writes of one business operation. Reads run at once; writes are collected and sent
as a single SPARQL Update request on commit, after every check has passed. Triple stores have no
foreign keys, UNIQUE or CHECK constraints, so those checks live in the business layer (biz.services).
"""
import json
import os
import urllib.error
import warnings
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

NS = "https://gitlab.csc.uvic.ca/devmalik/tifsa/flood#"
XSD = "http://www.w3.org/2001/XMLSchema#"
DEFAULT_ENDPOINT = "http://localhost:8890/sparql"
DEFAULT_GRAPH = "https://gitlab.csc.uvic.ca/devmalik/tifsa/flood/"
SEMANTIC_DIR = Path(__file__).resolve().parent / "models" / "semantic"
ONTOLOGY_FILE = SEMANTIC_DIR / "flood.owl"
DATA_FILE = SEMANTIC_DIR / "flood.rdf"

PREFIXES = f"PREFIX : <{NS}>\nPREFIX xsd: <{XSD}>\n"

_INTEGER_TYPES = {XSD + t for t in ("integer", "int", "long", "short", "nonNegativeInteger", "positiveInteger")}
_NUMBER_TYPES = {XSD + t for t in ("decimal", "double", "float")}


class StoreError(Exception):
    """The triple store could not be reached or refused a request. The message is for the person using the app."""


def to_python(kind: str, value: str, datatype: str | None):
    """One SPARQL result value as a Python value: IRIs and text as str, numbers as int or float, dates as YYYY-MM-DD."""
    if kind == "uri" or datatype is None:
        return value
    if datatype in _INTEGER_TYPES:
        return int(value)
    if datatype in _NUMBER_TYPES:
        return float(value)
    if datatype == XSD + "date":
        return value[:10]  # some stores add a time zone, e.g. 2018-08-08Z
    return value


# ---------------------------------------------------------------- Stores


class VirtuosoStore:
    """A Virtuoso SPARQL endpoint. The endpoint's SPARQL account needs SPARQL_SELECT and SPARQL_UPDATE."""

    def __init__(self, endpoint: str = DEFAULT_ENDPOINT, timeout: float = 30):
        self.endpoint = endpoint
        self.timeout = timeout

    def _post(self, text: str, accept: str) -> bytes:
        # Virtuoso's /sparql endpoint takes both queries and updates in the "query" parameter.
        body = urllib.parse.urlencode({"query": text}).encode("utf-8")
        request = urllib.request.Request(self.endpoint, data=body, method="POST", headers={
            "Content-Type": "application/x-www-form-urlencoded", "Accept": accept})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace").strip().splitlines()
            text = " ".join(detail)
            # Virtuoso answers a missing permission with HTTP 500: SR186 (no SPARQL_UPDATE role) or
            # SR619 (no write permission on the graph).
            hint = (" The SPARQL account needs the SPARQL_UPDATE role and write permission on the graph "
                    "(see README, 'Set up Virtuoso')."
                    if exc.code in (401, 403) or "SR186" in text or "SR619" in text else "")
            raise StoreError(f"Virtuoso refused the request (HTTP {exc.code}).{hint} "
                             f"{' '.join(detail[:3])}".strip()) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise StoreError(f"Can't reach Virtuoso at {self.endpoint}. Is it running? ({exc})") from exc

    def select(self, query: str) -> list[dict]:
        data = json.loads(self._post(query, "application/sparql-results+json"))
        return [
            {name: to_python(cell["type"], cell["value"], cell.get("datatype")) for name, cell in row.items()}
            for row in data["results"]["bindings"]
        ]

    def update(self, request: str) -> None:
        self._post(request, "application/sparql-results+json, text/plain")

    def describe(self) -> str:
        return f"Virtuoso at {self.endpoint}"


class MemoryStore:
    """The same SPARQL, run in memory by rdflib. Data is lost when the process stops."""

    def __init__(self):
        from rdflib import Dataset  # only this store needs rdflib
        self.dataset = Dataset()

    def select(self, query: str) -> list[dict]:
        from rdflib import BNode, Literal
        rows = []
        with warnings.catch_warnings():  # rdflib warns about its own internal API use
            warnings.simplefilter("ignore", DeprecationWarning)
            result = list(self.dataset.query(query))
        for row in result:
            values = {}
            for name, term in row.asdict().items():
                if isinstance(term, Literal):
                    datatype = str(term.datatype) if term.datatype else None
                    values[name] = to_python("literal", str(term), datatype)
                else:
                    values[name] = to_python("bnode" if isinstance(term, BNode) else "uri", str(term), None)
            rows.append(values)
        return rows

    def update(self, request: str) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            self.dataset.update(request)

    def describe(self) -> str:
        return "in-memory store (changes are lost when the app stops)"

    def copy(self) -> "MemoryStore":
        twin = MemoryStore()
        for quad in self.dataset.quads((None, None, None, None)):
            twin.dataset.add(quad)
        return twin


def store_from_environment():
    """FLOOD_STORE=memory uses the in-memory store; otherwise Virtuoso at FLOOD_SPARQL_ENDPOINT."""
    if os.environ.get("FLOOD_STORE", "").lower() == "memory":
        store = MemoryStore()
        load_graph(store, graph_from_environment())
        return store
    return VirtuosoStore(os.environ.get("FLOOD_SPARQL_ENDPOINT", DEFAULT_ENDPOINT))


def graph_from_environment() -> str:
    return os.environ.get("FLOOD_GRAPH", DEFAULT_GRAPH)


# ---------------------------------------------------------------- Loading the graph


def load_graph(store, graph: str, files: tuple[Path, ...] = (ONTOLOGY_FILE, DATA_FILE),
               batch: int = 400) -> int:
    """Empty the named graph, then insert the ontology (TBox) and the data (ABox) from the RDF/XML files.

    Uses SPARQL Update only, so it works with the SPARQL account and needs no administrator login.
    Returns the number of triples inserted.
    """
    from rdflib import BNode, Graph  # reading RDF/XML needs rdflib

    store.update(f"CLEAR SILENT GRAPH <{graph}>")
    total = 0
    for path in files:
        parsed = Graph().parse(path, format="xml")
        triples = [f"{s.n3()} {p.n3()} {o.n3()} ." for s, p, o in parsed]
        has_blank_nodes = any(isinstance(t, BNode) for triple in parsed for t in triple)
        # A blank node label only means the same node within one request, so the ontology (whose
        # restrictions and lists use blank nodes) goes in one request; plain data goes in batches.
        size = len(triples) if has_blank_nodes else batch
        for start in range(0, len(triples), size or 1):
            chunk = "\n".join(triples[start:start + size])
            store.update(f"INSERT DATA {{ GRAPH <{graph}> {{\n{chunk}\n}} }}")
        total += len(triples)
    return total


def count_triples(store, graph: str) -> int:
    rows = store.select(f"SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH <{graph}> {{ ?s ?p ?o }} }}")
    return rows[0]["n"] if rows else 0


# ---------------------------------------------------------------- Session


class Session:
    """The reads and pending writes of one business operation against one named graph."""

    def __init__(self, store, graph: str):
        self.store = store
        self.graph = graph
        self.g = f"<{graph}>"  # the named graph, ready to put in a query
        self.updates: list[str] = []
        self.created: dict[tuple, int] = {}  # natural key -> id of an individual created in this session
        self._next_ids: dict[str, int] = {}

    def select(self, body: str) -> list[dict]:
        return self.store.select(PREFIXES + body)

    def write(self, operation: str) -> None:
        """Queue one SPARQL Update operation (full IRIs only: updates are sent without PREFIX lines)."""
        self.updates.append(operation)

    def new_id(self, kind: str, class_name: str) -> int:
        """The next unused number for individuals named <kind>_<number>."""
        if kind not in self._next_ids:
            rows = self.select(f"SELECT ?s WHERE {{ GRAPH {self.g} {{ ?s a :{class_name} }} }}")
            ids = [int(r["s"].rsplit("_", 1)[1]) for r in rows if r["s"].startswith(f"{NS}{kind}_")]
            self._next_ids[kind] = max(ids, default=0) + 1
        number = self._next_ids[kind]
        self._next_ids[kind] += 1
        return number

    def commit(self) -> None:
        if self.updates:
            self.store.update(" ;\n".join(self.updates))
            self.updates.clear()


@contextmanager
def session(store, graph: str) -> Iterator[Session]:
    """Send the queued writes only if the block finishes without an error; otherwise send nothing."""
    current = Session(store, graph)
    yield current
    current.commit()
