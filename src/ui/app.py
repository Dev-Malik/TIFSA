"""Web pages and form handling. All rules and data access go through biz.services."""
import secrets

from flask import Flask, flash, redirect, render_template, request, url_for

from biz.services import (
    CONTRIBUTION_CHOICES,
    DuplicateReportWarning,
    FloodService,
    NotFoundError,
    StoreError,
    ValidationError,
    parse_number,
)
from cmn.models import AreaEntry, FloodEvent, Report

AREA_FIELDS = ["area_name", "area_type", "location_name", "country", "latitude", "longitude",
               "flooded_from", "flooded_until", "severity"]


def _text(name: str) -> str | None:
    """A form field with surrounding spaces removed. Blank means no value."""
    return (request.form.get(name) or "").strip() or None


def _event_from_form(event_id: int | None = None) -> FloodEvent:
    return FloodEvent(id=event_id, name=_text("name"), start_date=_text("start_date"),
                      end_date=_text("end_date"), description=_text("description"))


def _area_rows_from_form() -> list[dict]:
    """The repeated area rows as entered, ignoring rows left completely blank."""
    columns = [request.form.getlist(field) for field in AREA_FIELDS]
    rows = [dict(zip(AREA_FIELDS, (v.strip() for v in values))) for values in zip(*columns)]
    return [row for row in rows if any(row.values())]


def _area_entry(row: dict) -> AreaEntry:
    return AreaEntry(
        name=row["area_name"], location_name=row["location_name"], country=row["country"],
        area_type=row["area_type"] or None,
        latitude=parse_number(row["latitude"], "Latitude"),
        longitude=parse_number(row["longitude"], "Longitude"),
        flooded_from=row["flooded_from"] or None, flooded_until=row["flooded_until"] or None,
        severity=row["severity"] or None,
    )


def create_app(service: FloodService | None = None) -> Flask:
    """service: the business layer to use; by default it connects to the store set in the environment."""
    app = Flask(__name__)
    # Only signs the one-time messages shown after a form is submitted.
    app.secret_key = secrets.token_hex(16)
    service = service or FloodService()

    @app.context_processor
    def form_choices():
        return {"contribution_choices": CONTRIBUTION_CHOICES}

    @app.errorhandler(NotFoundError)
    def not_found(error):
        return render_template("not_found.html", message=str(error)), 404

    @app.errorhandler(StoreError)
    def store_unavailable(error):
        return render_template("store_error.html", message=str(error)), 503

    def run_action(action, success: str | None = None) -> None:
        """Run a change from a form and show the outcome as a message at the top of the next page."""
        try:
            action()
        except ValidationError as error:
            flash(str(error), "error")
        else:
            if success:
                flash(success, "success")

    # ------------------------------------------------------------ Home

    @app.route("/")
    def index():
        return render_template("index.html", **service.overview())

    # ------------------------------------------------------------ Flood events

    @app.route("/events")
    def events():
        location = request.args.get("location", "")
        impact = request.args.get("impact", "")
        source = request.args.get("source", "")
        return render_template("events.html", location=location, impact=impact, source=source,
                               events=service.search_events(location, impact, source),
                               searching=bool(location.strip() or impact.strip() or source.strip()))

    @app.route("/events/new", methods=["GET", "POST"])
    def new_event():
        if request.method == "GET":
            return render_template("event_form.html", is_new=True, values={}, area_rows=[{}],
                                   selected_causes=[], **service.new_event_options())
        rows = _area_rows_from_form()
        cause_ids = request.form.getlist("cause_id", type=int)
        try:
            contributions = {cause_id: _text(f"contribution_{cause_id}") for cause_id in cause_ids}
            event_id = service.create_event(_event_from_form(), [_area_entry(r) for r in rows],
                                            cause_ids, _text("new_cause_type"), contributions,
                                            _text("new_cause_contribution"))
        except ValidationError as error:
            flash(str(error), "error")
            return render_template("event_form.html", is_new=True, values=request.form, area_rows=rows or [{}],
                                   selected_causes=cause_ids, **service.new_event_options()), 400
        flash("Flood event added with its areas and causes.", "success")
        return redirect(url_for("event_detail", event_id=event_id))

    @app.route("/events/<int:event_id>")
    def event_detail(event_id):
        return render_template("event_detail.html", **service.event_detail(event_id))

    @app.route("/events/<int:event_id>/edit", methods=["GET", "POST"])
    def edit_event(event_id):
        event = service.get_event(event_id)
        if request.method == "GET":
            values = {"name": event.name, "start_date": event.start_date, "end_date": event.end_date,
                      "description": event.description}
            return render_template("event_form.html", is_new=False, event=event, values=values)
        try:
            service.update_event(_event_from_form(event_id))
        except ValidationError as error:
            flash(str(error), "error")
            return render_template("event_form.html", is_new=False, event=event, values=request.form), 400
        flash("Flood event updated.", "success")
        return redirect(url_for("event_detail", event_id=event_id))

    @app.post("/events/<int:event_id>/delete")
    def delete_event(event_id):
        try:
            service.delete_event(event_id)
        except ValidationError as error:
            flash(str(error), "error")
            return redirect(url_for("event_detail", event_id=event_id))
        flash("Flood event deleted.", "success")
        return redirect(url_for("events"))

    # ------------------------------------------------------------ Parts of an event

    @app.post("/events/<int:event_id>/areas")
    def add_area(event_id):
        rows = _area_rows_from_form()
        run_action(lambda: service.add_area(event_id, _area_entry(rows[0] if rows else dict.fromkeys(AREA_FIELDS, ""))),
                   "Area added.")
        return redirect(url_for("event_detail", event_id=event_id))

    @app.post("/events/<int:event_id>/areas/<int:area_id>/remove")
    def remove_area(event_id, area_id):
        run_action(lambda: service.remove_area(event_id, area_id), "Area removed from this flood event.")
        return redirect(url_for("event_detail", event_id=event_id))

    @app.post("/events/<int:event_id>/causes")
    def add_cause(event_id):
        run_action(lambda: service.add_cause(event_id, request.form.get("cause_id", type=int),
                                             _text("new_cause_type"), _text("contribution")), "Cause added.")
        return redirect(url_for("event_detail", event_id=event_id))

    @app.post("/events/<int:event_id>/causes/<int:cause_id>/contribution")
    def update_cause_contribution(event_id, cause_id):
        run_action(lambda: service.update_cause_contribution(event_id, cause_id, _text("contribution")),
                   "Contribution updated.")
        return redirect(url_for("event_detail", event_id=event_id))

    @app.post("/events/<int:event_id>/causes/<int:cause_id>/remove")
    def remove_cause(event_id, cause_id):
        run_action(lambda: service.remove_cause(event_id, cause_id), "Cause removed from this flood event.")
        return redirect(url_for("event_detail", event_id=event_id))

    @app.post("/events/<int:event_id>/responses")
    def add_response(event_id):
        run_action(lambda: service.add_response(
            event_id, request.form.get("response_id", type=int), _text("new_response_type"),
            request.form.get("provider_id", type=int), _text("new_provider_name"), _text("role"),
            _text("start_date"), _text("end_date")), "Response added.")
        return redirect(url_for("event_detail", event_id=event_id))

    @app.post("/events/<int:event_id>/responses/<int:response_id>/remove")
    def remove_response(event_id, response_id):
        run_action(lambda: service.remove_response(event_id, response_id), "Response removed from this flood event.")
        return redirect(url_for("event_detail", event_id=event_id))

    # ------------------------------------------------------------ Reports

    @app.route("/events/<int:event_id>/reports/new", methods=["GET", "POST"])
    def new_report(event_id):
        if request.method == "GET":
            return render_template("report_form.html", values={}, duplicate=False, **service.report_options(event_id))
        try:
            report = Report(
                flood_event_id=event_id,
                source_id=request.form.get("source_id", type=int),
                term_id=request.form.get("term_id", type=int),
                impact_id=request.form.get("impact_id", type=int),
                affected_area_id=request.form.get("affected_area_id", type=int),
                report_date=_text("report_date"),
                quantity=parse_number(request.form.get("quantity"), "Quantity"),
                unit=_text("unit"),
                description=_text("description"),
            )
            service.add_report(report, confirm_duplicate=request.form.get("confirm_duplicate") == "1")
        except ValidationError as error:
            flash(str(error), "error")
            return render_template("report_form.html", values=request.form,
                                   duplicate=isinstance(error, DuplicateReportWarning),
                                   **service.report_options(event_id)), 400
        flash("Report added.", "success")
        return redirect(url_for("event_detail", event_id=event_id))

    @app.post("/events/<int:event_id>/reports/<int:report_id>/delete")
    def delete_report(event_id, report_id):
        run_action(lambda: service.delete_report(event_id, report_id), "Report deleted.")
        return redirect(url_for("event_detail", event_id=event_id))

    # ------------------------------------------------------------ Terms

    @app.route("/terms")
    def terms():
        return render_template("terms.html", **service.term_overview())

    @app.post("/terms")
    def add_term():
        run_action(lambda: service.add_term(_text("label"), request.form.get("concept_id", type=int),
                                            _text("new_concept_label")), "Term added.")
        return redirect(url_for("terms"))

    @app.post("/terms/<int:term_id>/map")
    def map_term(term_id):
        run_action(lambda: service.map_term(term_id, request.form.get("concept_id", type=int),
                                            _text("new_concept_label")), "Term mapping updated.")
        return redirect(url_for("terms"))

    @app.post("/terms/<int:term_id>/delete")
    def delete_term(term_id):
        run_action(lambda: service.delete_term(term_id), "Term deleted.")
        return redirect(url_for("terms"))

    return app
