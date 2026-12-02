"""
app.py - Servidor local Flask para 3D Mesh Repair Studio.
"""

from __future__ import annotations

import os
import traceback
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

import repair_engine as eng

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 250 * 1024 * 1024  # 250 MB max

STATE: dict[str, Any] = {
    "filename": None,
    "original": None,
    "history": [],
    "index": -1,
}


def _current_mesh():
    if STATE["index"] < 0 or STATE["index"] >= len(STATE["history"]):
        return None
    return STATE["history"][STATE["index"]]


def _push_mesh(mesh):
    # Truncar rama redo si se aplica una nueva operación tras undo
    STATE["history"] = STATE["history"][: STATE["index"] + 1]
    # Limitar historial a 15 estados para no consumir RAM innecesaria
    if len(STATE["history"]) >= 15:
        STATE["history"].pop(0)
        STATE["index"] -= 1
    STATE["history"].append(mesh)
    STATE["index"] = len(STATE["history"]) - 1


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/upload", methods=["POST"])
def upload_mesh():
    if "file" not in request.files:
        return jsonify({"error": "No se envió ningún archivo."}), 400
    f = request.files["file"]
    if not f.filename:
        return jsonify({"error": "Nombre de archivo vacío."}), 400

    try:
        raw = f.read()
        mesh = eng.load_mesh_from_bytes(raw, f.filename)
        STATE["filename"] = f.filename
        STATE["original"] = mesh.copy()
        STATE["history"] = [mesh]
        STATE["index"] = 0
        diag = eng.diagnose_mesh(mesh)
        return jsonify({
            "ok": True,
            "filename": f.filename,
            "diagnostics": diag,
            "can_undo": False,
            "can_redo": False,
            "logs": [f"Archivo cargado: {f.filename}"],
        })
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/mesh/<which>.stl")
def get_mesh_stl(which: str):
    if which == "original":
        mesh = STATE["original"]
    else:
        mesh = _current_mesh()
    if mesh is None:
        return Response(b"", status=404)
    data = eng.export_mesh_to_bytes(mesh, "stl")
    return Response(data, mimetype="application/octet-stream")


@app.route("/api/diagnose")
def diagnose():
    which = request.args.get("which", "current")
    mesh = STATE["original"] if which == "original" else _current_mesh()
    if mesh is None:
        return jsonify({"error": "No hay malla cargada."}), 404
    return jsonify({"diagnostics": eng.diagnose_mesh(mesh)})


@app.route("/api/apply", methods=["POST"])
def apply_operation():
    mesh = _current_mesh()
    if mesh is None:
        return jsonify({"error": "Primero cargá un modelo 3D."}), 400

    payload = request.get_json(silent=True) or {}
    op = payload.get("op")
    params = payload.get("params") or {}

    try:
        logs: list[str] = []
        if op == "preset":
            new_mesh, logs = eng.run_preset(mesh, str(params.get("name", "")))
        elif op == "merge_vertices":
            new_mesh, msg = eng.op_merge_vertices(mesh, float(params.get("tolerance", 1e-5)))
            logs.append(msg)
        elif op == "clean_degenerate":
            new_mesh, msg = eng.op_clean_degenerate_and_duplicates(mesh)
            logs.append(msg)
        elif op == "fix_normals":
            new_mesh, msg = eng.op_fix_normals(mesh)
            logs.append(msg)
        elif op == "repair_non_manifold":
            new_mesh, msg = eng.op_repair_non_manifold(mesh, str(params.get("method", "split")))
            logs.append(msg)
        elif op == "fill_holes":
            new_mesh, msg = eng.op_fill_holes(mesh, int(params.get("max_hole_size", 30)))
            logs.append(msg)
        elif op == "remove_small":
            new_mesh, msg = eng.op_remove_small_components(
                mesh,
                min_faces=int(params.get("min_faces", 20)),
                keep_largest_only=bool(params.get("keep_largest_only", False)),
            )
            logs.append(msg)
        elif op == "thicken":
            new_mesh, msg = eng.op_thicken_shells(
                mesh,
                thickness=float(params.get("thickness", 0.5)),
                direction=str(params.get("direction", "inward")),
            )
            logs.append(msg)
        elif op == "manifold_union":
            new_mesh, msg = eng.op_manifold_boolean_union(mesh)
            logs.append(msg)
        elif op == "voxel_remesh":
            new_mesh, msg = eng.op_voxel_remesh(mesh, int(params.get("resolution", 128)))
            logs.append(msg)
        elif op == "poisson":
            new_mesh, msg = eng.op_screened_poisson(mesh, int(params.get("depth", 8)))
            logs.append(msg)
        elif op == "convex_hull":
            new_mesh, msg = eng.op_convex_hull(mesh)
            logs.append(msg)
        elif op == "decimate":
            new_mesh, msg = eng.op_decimate(
                mesh,
                target_ratio=float(params.get("target_ratio", 0.5)),
                preserve_boundary=bool(params.get("preserve_boundary", True)),
            )
            logs.append(msg)
        elif op == "smooth":
            new_mesh, msg = eng.op_smooth(
                mesh,
                method=str(params.get("method", "taubin")),
                iterations=int(params.get("iterations", 5)),
            )
            logs.append(msg)
        elif op == "subdivide":
            new_mesh, msg = eng.op_subdivide(mesh, str(params.get("method", "midpoint")))
            logs.append(msg)
        elif op == "drop_to_bed":
            new_mesh, msg = eng.op_drop_to_bed(mesh, bool(params.get("center_xy", True)))
            logs.append(msg)
        elif op == "scale":
            new_mesh, msg = eng.op_scale(mesh, float(params.get("factor", 1.0)))
            logs.append(msg)
        elif op == "rotate":
            new_mesh, msg = eng.op_rotate(
                mesh, str(params.get("axis", "x")), float(params.get("degrees", 90.0))
            )
            logs.append(msg)
        elif op == "mirror":
            new_mesh, msg = eng.op_mirror(mesh, str(params.get("axis", "x")))
            logs.append(msg)
        else:
            return jsonify({"error": f"Operación desconocida: {op}"}), 400

        _push_mesh(new_mesh)
        diag = eng.diagnose_mesh(new_mesh)
        return jsonify({
            "ok": True,
            "diagnostics": diag,
            "logs": logs,
            "can_undo": STATE["index"] > 0,
            "can_redo": STATE["index"] < len(STATE["history"]) - 1,
        })
    except Exception as exc:
        traceback.print_exc()
        return jsonify({"error": str(exc)}), 400


@app.route("/api/undo", methods=["POST"])
def undo():
    if STATE["index"] <= 0:
        return jsonify({"error": "No hay más pasos para deshacer."}), 400
    STATE["index"] -= 1
    mesh = _current_mesh()
    return jsonify({
        "ok": True,
        "diagnostics": eng.diagnose_mesh(mesh),
        "can_undo": STATE["index"] > 0,
        "can_redo": STATE["index"] < len(STATE["history"]) - 1,
        "logs": ["Deshacer aplicado."],
    })


@app.route("/api/redo", methods=["POST"])
def redo():
    if STATE["index"] >= len(STATE["history"]) - 1:
        return jsonify({"error": "No hay pasos para rehacer."}), 400
    STATE["index"] += 1
    mesh = _current_mesh()
    return jsonify({
        "ok": True,
        "diagnostics": eng.diagnose_mesh(mesh),
        "can_undo": STATE["index"] > 0,
        "can_redo": STATE["index"] < len(STATE["history"]) - 1,
        "logs": ["Rehacer aplicado."],
    })


@app.route("/api/reset", methods=["POST"])
def reset_mesh():
    if STATE["original"] is None:
        return jsonify({"error": "No hay malla cargada."}), 400
    mesh = STATE["original"].copy()
    _push_mesh(mesh)
    return jsonify({
        "ok": True,
        "diagnostics": eng.diagnose_mesh(mesh),
        "can_undo": STATE["index"] > 0,
        "can_redo": False,
        "logs": ["Modelo restaurado al estado original."],
    })


@app.route("/api/export")
def export_mesh():
    mesh = _current_mesh()
    if mesh is None:
        return jsonify({"error": "No hay malla cargada."}), 404
    fmt = request.args.get("format", "stl").lower()
    base = os.path.splitext(STATE["filename"] or "modelo")[0]
    try:
        data = eng.export_mesh_to_bytes(mesh, fmt)
        return Response(
            data,
            mimetype="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{base}_reparado.{fmt}"'},
        )
    except Exception as exc:
        return jsonify({"error": f"Error exportando a .{fmt}: {exc}"}), 400


if __name__ == "__main__":
    print("==================================================")
    print("  3D Mesh Repair Studio iniciado")
    print("  Abri en tu navegador: http://127.0.0.1:5050")
    print("==================================================")
    app.run(host="127.0.0.1", port=5050, debug=False)
