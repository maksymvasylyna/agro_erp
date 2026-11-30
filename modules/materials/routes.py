"""Read-only picker API. No plan edits and no separate TMC admin directory."""
from flask import Blueprint, jsonify, make_response, render_template, request

from modules.materials.search import (
    material_facets, parse_search_params, search_materials,
)

materials_bp = Blueprint(
    "materials", __name__, url_prefix="/materials", template_folder="templates"
)


def _json(payload, status=200):
    result = make_response(jsonify(payload), status)
    result.headers["Cache-Control"] = "private, no-store"
    result.headers["X-Content-Type-Options"] = "nosniff"
    return result


@materials_bp.get("/api/search")
def search():
    try:
        params = parse_search_params(request.args)
    except ValueError as error:
        return _json({"error": str(error)}, 400)
    return _json(search_materials(params))


@materials_bp.get("/api/facets")
def facets():
    try:
        params = parse_search_params(request.args)
    except ValueError as error:
        return _json({"error": str(error)}, 400)
    return _json({"facets": material_facets(params)})


@materials_bp.get("/picker")
def picker_demo():
    """Read-only standalone acceptance page; actual plan binding is phase 4."""
    response = make_response(render_template("materials/picker_demo.html"))
    response.headers["Cache-Control"] = "private, no-store"
    return response
