"""Run the SPARQL demonstration files and print every result as a table.

Usage:
    python run_sparql.py            # Virtuoso: reload the sample data, then run the four files
    python run_sparql.py --memory   # same on an in-memory store (no Virtuoso needed)

The files in src/dal/models/semantic/ run in this order: select.sparql (Q1-Q24), insert.sparql,
update.sparql, delete.sparql. Each block between "# ====" lines is one query or update. The graph is
reloaded first, so the output is the same every time; afterwards run quickstart.py to restore the data.
Save the output for the report with:  python run_sparql.py > doc/sparql_output.txt
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from dal.store import NS, SEMANTIC_DIR, MemoryStore, StoreError, VirtuosoStore, count_triples, load_graph  # noqa: E402

FILES = ("select.sparql", "insert.sparql", "update.sparql", "delete.sparql")
GRAPH = "https://gitlab.csc.uvic.ca/devmalik/tifsa/flood/"  # the graph named in the .sparql files


def blocks(path: Path):
    """(title, text) for each block of a file; the title is the block's first comment line."""
    for chunk in re.split(r"^# =+\s*$", path.read_text(encoding="utf-8"), flags=re.MULTILINE)[1:]:
        lines = chunk.strip().splitlines()
        comments = [line[1:].strip() for line in lines if line.startswith("#")]
        yield (comments[0] if comments else "(untitled)"), chunk.strip()


def is_update(text: str) -> bool:
    body = "\n".join(line for line in text.splitlines() if not line.startswith("#") and not line.startswith("PREFIX"))
    return re.match(r"\s*(INSERT|DELETE|WITH|CLEAR|LOAD)\b", body, flags=re.IGNORECASE) is not None


def show(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:g}"
    text = str(value)
    return text[len(NS):] if text.startswith(NS) else text


def table(rows: list) -> str:
    if not rows:
        return "(no rows)"
    columns = list(dict.fromkeys(name for row in rows for name in row))
    cells = [[show(row.get(c)) for c in columns] for row in rows]
    widths = [max(len(c), *(len(r[i]) for r in cells)) for i, c in enumerate(columns)]
    line = lambda values: "  ".join(v.ljust(w) for v, w in zip(values, widths)).rstrip()
    return "\n".join([line(columns), line(["-" * w for w in widths])] + [line(r) for r in cells])


def main() -> int:
    if "--memory" in sys.argv:
        store = MemoryStore()
    else:
        store = VirtuosoStore(os.environ.get("FLOOD_SPARQL_ENDPOINT", "http://localhost:8890/sparql"))
    try:
        loaded = load_graph(store, GRAPH)
        print(f"Loaded {loaded} triples into <{GRAPH}> on the {store.describe()}.")
        for name in FILES:
            print(f"\n{'=' * 100}\n{name}\n{'=' * 100}")
            for title, text in blocks(SEMANTIC_DIR / name):
                print(f"\n{title}")
                if is_update(text):
                    before = count_triples(store, GRAPH)
                    store.update(text)
                    after = count_triples(store, GRAPH)
                    print(f"Update done: {before} -> {after} triples ({after - before:+d}).")
                else:
                    print(table(store.select(text)))
    except StoreError as error:
        print(f"\n{error}\nStart Virtuoso (see README) or run: python run_sparql.py --memory", file=sys.stderr)
        return 1
    print("\nDone. The graph was changed by insert/update/delete; run quickstart.py to restore the sample data.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
