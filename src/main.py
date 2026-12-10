"""Run the web app against the triple store as it is, keeping what was added through the app.

Loads the ontology and sample data first only if the named graph is empty. To start over from the files,
run quickstart.py instead.
"""
from biz.services import FloodService
from dal.store import count_triples, load_graph
from ui.app import create_app

PORT = 5001  # macOS uses port 5000 for AirPlay


def main() -> None:
    service = FloodService()
    if count_triples(service.store, service.graph) == 0:
        load_graph(service.store, service.graph)
    print(f"Using the {service.store_description()}. Open http://127.0.0.1:{PORT}")
    create_app(service).run(port=PORT)


if __name__ == "__main__":
    main()
