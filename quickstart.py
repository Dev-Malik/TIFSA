"""Load the ontology and the sample data into the triple store, check them, and start the web app.

Usage:
    python quickstart.py               # Virtuoso: empty the named graph, load flood.owl + flood.rdf, run the app
    python quickstart.py --load-only   # load and check, then exit
    python quickstart.py --memory      # no Virtuoso: run on an in-memory store (changes are lost on exit)

Virtuoso is reached at FLOOD_SPARQL_ENDPOINT (default http://localhost:8890/sparql) and the data goes into
the named graph FLOOD_GRAPH (default https://gitlab.csc.uvic.ca/devmalik/tifsa/flood/). Loading erases
anything the app added to that graph, so results are reproducible.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from biz.services import FloodService  # noqa: E402
from dal.store import (  # noqa: E402
    DATA_FILE,
    ONTOLOGY_FILE,
    MemoryStore,
    StoreError,
    VirtuosoStore,
    count_triples,
    graph_from_environment,
    load_graph,
)

PORT = 5001  # macOS uses port 5000 for AirPlay


def main() -> int:
    import os

    graph = graph_from_environment()
    if "--memory" in sys.argv:
        store = MemoryStore()
    else:
        store = VirtuosoStore(os.environ.get("FLOOD_SPARQL_ENDPOINT", "http://localhost:8890/sparql"))
    print(f"Loading {ONTOLOGY_FILE.name} and {DATA_FILE.name} into the {store.describe()}, graph <{graph}> ...")
    try:
        inserted = load_graph(store, graph)
        stored = count_triples(store, graph)
        service = FloodService(store, graph)
        counts = service.counts()
        broken = service.rule_violations()
    except StoreError as error:
        print(f"\nCould not load the knowledge graph: {error}\n"
              "Start Virtuoso and enable its SPARQL account (see README, 'Set up Virtuoso'),\n"
              "or run without Virtuoso: python quickstart.py --memory", file=sys.stderr)
        return 1

    print(f"Loaded {inserted} triples ({stored} now in the graph).")
    print("Individuals: " + ", ".join(f"{table} {n}" for table, n in counts.items()))
    print("Rule check: " + ("all rules hold." if not broken else f"BROKEN: {broken}"))
    if "--load-only" in sys.argv:
        return 0 if not broken else 1

    from ui.app import create_app

    print(f"Open http://127.0.0.1:{PORT} in your browser (Ctrl+C to stop).")
    create_app(service).run(port=PORT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
