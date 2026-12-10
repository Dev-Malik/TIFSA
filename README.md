# Flood Data: Semantic Web Model (CSC501 Milestone 5, Part II)

> **Requires Python 3.10 or newer.** Check with `python3 --version` (Windows: `python --version`). On Python 3.9 or older the app stops at startup with `TypeError: unsupported operand type(s) for |`.

## 1. Overview

A semantic-web implementation of our flood ER model. The ontology (RDFS + OWL) describes flood events, the areas and locations they affect, their causes, emergency responses and assistance providers, and reports from different sources, with source terminology mapped to common concepts. The knowledge graph is stored in the **Virtuoso** triple store and used through the same Python (Flask) web app as Milestone 4, which now speaks **SPARQL** instead of SQL.

Layers: `src/ui` (Flask pages) → `src/biz` (rules and validation) → `src/dal` (SPARQL queries and updates) → `src/dal/store.py` (SPARQL over HTTP) → Virtuoso, named graph `https://gitlab.csc.uvic.ca/devmalik/tifsa/flood/`.

![System architecture: Flask UI, business logic, SPARQL data access and driver on top of the Virtuoso triple store, which holds the ontology and data loaded from flood.owl and flood.rdf](doc/architecture.png)

The diagram's source is [`doc/architecture.svg`](doc/architecture.svg); [`doc/architecture.pdf`](doc/architecture.pdf) is the vector version for the report.

Each layer only calls the one below it, and only `src/dal` contains SPARQL (`tests/test_project.py` checks this). Every change made through the app is sent to Virtuoso as one SPARQL Update request, and only after all its checks have passed.

| File | What it is |
|---|---|
| [`src/dal/models/semantic/flood.owl`](src/dal/models/semantic/flood.owl) | The ontology (TBox), RDF/XML: 15 classes, 10 object properties, 23 datatype properties, cardinality restrictions and keys |
| [`src/dal/models/semantic/flood.rdf`](src/dal/models/semantic/flood.rdf) | The sample data (ABox), RDF/XML: 128 individuals converted from the Milestone 4 seed data |

## 2. Illustrative Sample

All data is illustrative sample data, not real records. The news sources (The Kathmandu Post, The Daily Star, The Hindu) are real outlets, but the reports and figures credited to them are invented: they did not publish them.

Individuals are named after their class and their Milestone 4 row id, so they can be traced back: `:flood_event_3` is the Kerala Floods, and `:area_flooding_3_10` records that flood event 3 affected area 10.

A report links five other individuals. In Milestone 4 it was a row of five foreign keys; here it is a node with five object properties (shown in Turtle, prefix `:` = `https://gitlab.csc.uvic.ca/devmalik/tifsa/flood#`):

```turtle
:report_2 a :Report ;
    :forEvent    :flood_event_1 ;   # Bhotekoshi River Flood
    :forArea     :area_1 ;          # Rasuwa
    :fromSource  :source_4 ;        # The Kathmandu Post
    :usesTerm    :term_3 ;          # "people killed", which :mapsTo the concept Fatality
    :aboutImpact :impact_1 ;        # Deaths
    :reportDate  "2026-07-09"^^xsd:date ;
    :quantity    7.0 ;
    :unit        "people" .
```

Because each source's own word is kept and mapped to a shared concept, one query finds every way the sources describe deaths (Q20 in [`select.sparql`](src/dal/models/semantic/select.sparql)):

```
term           reports
-------------  -------
deaths         3
people killed  3
fatalities     2
```

## 3. Prerequisites

- Python 3.10 or newer
- Virtuoso Open Source 7, a **recent 7.2 release**, through **one** of:
  - Docker (Docker Desktop or OrbStack), with the image `openlink/virtuoso-opensource-7:latest` (tested with 07.20.3243), or
  - the Virtuoso installer for your system: https://github.com/openlink/virtuoso-opensource/releases

  Older builds such as 7.2.5 (the one some Linux package managers install) refuse the ontology's blank nodes when it is loaded over SPARQL (error `SP031`). Use the Docker image or a current release.

To try the app without Virtuoso, `python quickstart.py --memory` runs the same SPARQL in memory (see Quickstart).

## 4. Installation

```bash
cd flood-knowledge-graph
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Set up Virtuoso

The app talks to Virtuoso's SPARQL endpoint, `http://localhost:8890/sparql`, as Virtuoso's `SPARQL` account. That account can't change data until it has the `SPARQL_UPDATE` role and write permission on our graph. Without them, loading fails with error `SR186` or `SR619`.

**Option A: Docker**

```bash
docker run -d --name flood-virtuoso -p 8890:8890 -p 1111:1111 -e DBA_PASSWORD=dba openlink/virtuoso-opensource-7:latest
```

On the very first start the container creates its database and can stop once afterwards. If `docker ps` doesn't list it, run `docker start flood-virtuoso`. Then give the `SPARQL` account its permissions:

```bash
docker exec flood-virtuoso isql 1111 dba dba exec="GRANT SPARQL_UPDATE TO \"SPARQL\";"
docker exec flood-virtuoso isql 1111 dba dba exec="DB.DBA.RDF_GRAPH_USER_PERMS_SET ('https://gitlab.csc.uvic.ca/devmalik/tifsa/flood/', 'SPARQL', 3); DB.DBA.RDF_GRAPH_USER_PERMS_SET ('https://gitlab.csc.uvic.ca/devmalik/tifsa/flood/test/', 'SPARQL', 3);"
```

**Option B: Virtuoso installed on your computer**

1. Start the server. On macOS: VOS Monitor in the menu bar → **Start VOS Database**.
2. Open Conductor at http://localhost:8890/conductor and log in as `dba` / `dba`.
3. **System Admin → User Accounts → Users**: edit the `SPARQL` account, tick **User Enabled**, give it the roles `SPARQL_SELECT` and `SPARQL_UPDATE`, and save.
4. **Interactive SQL (ISQL)** (left menu): run the line below to give that account write permission on our graph (3 = read and write). The second statement is only needed to run the tests against Virtuoso.

```sql
DB.DBA.RDF_GRAPH_USER_PERMS_SET ('https://gitlab.csc.uvic.ca/devmalik/tifsa/flood/', 'SPARQL', 3);
DB.DBA.RDF_GRAPH_USER_PERMS_SET ('https://gitlab.csc.uvic.ca/devmalik/tifsa/flood/test/', 'SPARQL', 3);
```

Check that Virtuoso is up: http://localhost:8890/sparql should show the SPARQL query page.

**If loading fails with `COL13: Insert stopped because out of seg data`**, Virtuoso's own database files are damaged (we saw this once, in a container whose first start had been interrupted). Restarting doesn't help. With Docker, remove the container and create it again with the commands above, then run the quickstart. Nothing is lost, because the quickstart reloads everything from `flood.owl` and `flood.rdf`:

```bash
docker rm -f flood-virtuoso
```

## 5. Quickstart

```bash
python quickstart.py               # empty the graph, load flood.owl + flood.rdf into Virtuoso, start the app
python quickstart.py --load-only   # load and check only
python quickstart.py --memory      # no Virtuoso: in-memory store, changes are lost when it stops
```

Open http://127.0.0.1:5001. A successful load prints:

```
Loaded 1383 triples (1383 now in the graph).
Individuals: FloodEvent 3, Location 3, AffectedArea 10, Cause 5, Impact 8, EmergencyResponse 6, AssistanceProvider 5, Source 7, CommonConcept 5, Term 13, Affects 10, Causes 7, RespondsTo 10, Provides 10, Reports 26
Rule check: all rules hold.
```

The graph is emptied and reloaded on every quickstart run, so results are reproducible. This also discards anything added through the app. To keep your changes between runs, use `python src/main.py`, which only loads the files if the graph is empty.

**Loading by hand instead (Conductor).** Linked Data → Quad Store Upload: upload `flood.owl`, then `flood.rdf`, each with the Named Graph IRI `https://gitlab.csc.uvic.ca/devmalik/tifsa/flood/`. Linked Data → Graphs then lists that graph. Run Linked Data → SPARQL with `SELECT (COUNT(*) AS ?n) WHERE { GRAPH <https://gitlab.csc.uvic.ca/devmalik/tifsa/flood/> { ?s ?p ?o } }` to check it holds 1383 triples.

**Settings** (environment variables, all optional):

| Variable | Default | Meaning |
|---|---|---|
| `FLOOD_SPARQL_ENDPOINT` | `http://localhost:8890/sparql` | Virtuoso's SPARQL endpoint |
| `FLOOD_GRAPH` | `https://gitlab.csc.uvic.ca/devmalik/tifsa/flood/` | Named graph the app reads and writes |
| `FLOOD_STORE` | (Virtuoso) | `memory` runs `src/main.py` on the in-memory store |

**Pages slow on Windows?** Windows tries `localhost` over IPv6 first and waits a second or two before falling back to IPv4, on every request to Virtuoso. Point the app at `127.0.0.1` instead (PowerShell, lasts for that terminal window):

```powershell
$env:FLOOD_SPARQL_ENDPOINT="http://127.0.0.1:8890/sparql"
python src/main.py
```

## Run the SPARQL Demo

The SPARQL statements behind the report are in four files in [`src/dal/models/semantic/`](src/dal/models/semantic/):

| File | What it shows |
|---|---|
| [`select.sparql`](src/dal/models/semantic/select.sparql) | Milestone 4's questions Q1-Q24 as SPARQL `SELECT` queries, with the same answers as the SQL versions |
| [`insert.sparql`](src/dal/models/semantic/insert.sparql) | `INSERT DATA`: a new flood event (Assam Floods 2022) with its area, location, cause and a report |
| [`update.sparql`](src/dal/models/semantic/update.sparql) | `DELETE` + `INSERT` in one statement (SPARQL has no `UPDATE` keyword) |
| [`delete.sparql`](src/dal/models/semantic/delete.sparql) | Deleting a report, then deleting a flood event, which the triple store allows and leaves dangling links (no foreign keys) |

Run them all, in that order, and print each result as a table:

```bash
python run_sparql.py              # against Virtuoso (it reloads the sample data first)
python run_sparql.py --memory     # without Virtuoso
python run_sparql.py > doc/sparql_output.txt    # save the output
```

The saved output is in [`doc/sparql_output.txt`](doc/sparql_output.txt). Each block in a file (between `# ====` lines) is one complete statement, so you can also paste it into Conductor: **Linked Data → SPARQL**. The insert, update and delete files change the graph, and `delete.sparql` leaves it broken on purpose, so run `python quickstart.py` afterwards to restore the sample data.

Screenshots of the same graph in Virtuoso Conductor are in [`doc/screenshots/`](doc/screenshots/): the graph and its permissions for the `SPARQL` user (`00`, `01`), the triple count, 1383 (`02`), and Q20 and Q22 run in **Linked Data → SPARQL** (`03`, `04`).

The order of the items inside a joined list (`GROUP_CONCAT`, e.g. the sources in Q12) is not defined by SPARQL, so it can differ between runs and between stores. The rows and counts are always the same.

## Using the App

| Page | What you can do |
|---|---|
| Flood events | Search by location, country or area, by impact and by source |
| Add flood event | Save an event with its areas, causes and each cause's contribution in one step |
| A flood event's page | Edit or delete the event; add or remove areas, causes and responses; change a cause's contribution; add or delete reports |
| Terms | Add, map and delete terms, so different sources' wording maps to one concept |
| Home | Individuals per ontology class, the number of triples, and a check of the rules the triple store doesn't enforce |

Labelled screenshots of each page (numbers on the picture match the notes under it):

| | |
|---|---|
| [![Home page](doc/screenshots/05_app_home.png)](doc/screenshots/05_app_home.png) | [![A flood event's page](doc/screenshots/06_app_event_detail.png)](doc/screenshots/06_app_event_detail.png) |
| Home | A flood event's page |
| [![Add a report](doc/screenshots/07_app_add_report.png)](doc/screenshots/07_app_add_report.png) | [![Terms](doc/screenshots/08_app_terms.png)](doc/screenshots/08_app_terms.png) |
| Add a report | Terms |

A triple store has no foreign keys, unique keys or check constraints, and OWL's Open World Assumption treats a missing link as "not known yet" rather than an error. So the app checks every rule itself before writing, and explains why it refuses a change. For example, a flood event must have at least one area and one cause, no two events may share a name and start date, a report must use an existing source, and a term that reports use can't be deleted.

## Tests

```bash
python -m unittest discover -s tests                               # in-memory store, no Virtuoso needed
FLOOD_TEST_STORE=virtuoso python -m unittest discover -s tests     # the same tests against Virtuoso
```

On Windows PowerShell, set the variable first: `$env:FLOOD_TEST_STORE="virtuoso"; python -m unittest discover -s tests`.

Every test starts from a fresh copy of the ontology and sample data, in a separate test graph (`.../flood/test/`), so the app's graph is not touched. The tests cover the business rules, every page and form, that `flood.rdf` follows the rules in `flood.owl`, that user text can't change a SPARQL request, the HTTP client for Virtuoso, and the separation of the layers.

## Project Structure

```
quickstart.py                       load the knowledge graph into Virtuoso and start the app
run_sparql.py                       run the four .sparql demo files and print the results
requirements.txt
doc/                                architecture diagram, saved SPARQL output, screenshots (Conductor and app)
src/main.py                         run the app against the graph as it is
tests/                              automated tests
src/cmn/models.py                   dataclasses shared by all layers
src/ui/                             Flask app and templates
src/biz/services.py                 business rules (keys, references, total participation, validation)
src/dal/store.py                    SPARQL driver: Virtuoso over HTTP, or in memory; loading the graph
src/dal/repositories.py             SPARQL SELECT / INSERT DATA / DELETE operations
src/dal/models/semantic/            ontology (flood.owl), knowledge graph data (flood.rdf), Protégé screenshots,
                                    SPARQL demo: select / insert / update / delete .sparql
```

The ontology was mapped from an earlier relational (SQLite) version of this project.

## 6. Citation

If you use this work, please cite:

```bibtex
@misc{tifsa2026,
  author       = {Sanoubar, Ata and Muktadi, Hanif and Malik, Dev},
  title        = {{TIFSA}: Towards Interoperable Flood Information Across South Asia},
  year         = {2026},
  howpublished = {CSC501 course project, University of Victoria},
  url          = {https://gitlab.csc.uvic.ca/devmalik/tifsa}
}
```

## 7. License

The code is released under the [MIT License](LICENSE). All data is illustrative sample data, not real records; see [Illustrative Sample](#2-illustrative-sample).
