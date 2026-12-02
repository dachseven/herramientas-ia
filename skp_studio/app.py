"""
skp_studio/app.py - Servidor local Flask para SKP Technical Repair Studio.
Trabaja directamente sobre archivos .skp usando Blender 5.2 + openskp_import_export.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from typing import Any

import numpy as np
import trimesh
from flask import Flask, Response, jsonify, render_template, request, send_file

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024  # 300 MB

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKER_PATH = os.path.join(BASE_DIR, "blender_skp_worker.py")
WORK_DIR = os.path.join(BASE_DIR, "_workspace")
os.makedirs(WORK_DIR, exist_ok=True)

BLENDER_CANDIDATES = [
    r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 4.2\blender.exe",
]


def _find_blender() -> str:
    for p in BLENDER_CANDIDATES:
        if os.path.isfile(p):
            return p
    return "blender"


STATE: dict[str, Any] = {
    "filename": None,
    "original_skp": None,
    "original_stl": None,
    "original_diag": None,
    "history": [],  # list of {"skp": path, "stl": path, "diag": dict}
    "index": -1,
}


def _extract_preview_diag(stl_path: str, blender_stats: dict) -> dict[str, Any]:
    """Combina estadísticas de Blender (n-gons/objetos) con overlays de aristas para Three.js."""
    mesh = trimesh.load(stl_path, force="mesh")
    if isinstance(mesh, trimesh.Scene):
        mesh = mesh.dump(concatenate=True)

    verts = np.asarray(mesh.vertices)
    faces = np.asarray(mesh.faces)
    if len(faces) > 0:
        edges_sorted = np.sort(
            np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1
        )
        unique_edges, counts = np.unique(edges_sorted, axis=0, return_counts=True)
        b_edges = unique_edges[counts == 1]
        nm_edges = unique_edges[counts > 2]
        max_seg = 12000
        b_segs = verts[b_edges[:max_seg]].reshape(-1).tolist() if len(b_edges) else []
        nm_segs = verts[nm_edges[:max_seg]].reshape(-1).tolist() if len(nm_edges) else []
    else:
        b_segs, nm_segs = [], []

    extents = mesh.extents if len(verts) > 0 else np.zeros(3)
    return {
        "objects": blender_stats.get("objects", 0),
        "vertices": blender_stats.get("vertices", len(verts)),
        "faces": blender_stats.get("faces", len(faces)),
        "boundary_edges": blender_stats.get("boundary_edges", 0),
        "non_manifold_edges": blender_stats.get("non_manifold_edges", 0),
        "is_solid": blender_stats.get("is_solid", False),
        "dimensions_m": [round(float(x), 4) for x in extents],
        "overlays": {
            "boundary_segments": b_segs,
            "non_manifold_segments": nm_segs,
        },
    }


def _run_blender(args: list[str]):
    blender = _find_blender()
    cmd = [blender, "--background", "--python", WORKER_PATH, "--"] + args
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"Error en Blender:\n{proc.stderr[-800:] or proc.stdout[-800:]}")


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/upload", methods=["POST"])
def upload_skp():
    if "file" not in request.files:
        return jsonify({"error": "No se envió ningún archivo .skp"}), 400
    f = request.files["file"]
    if not f.filename or not f.filename.lower().endswith(".skp"):
        return jsonify({"error": "Por favor cargá un archivo con extensión .skp"}), 400

    # Limpiar workspace anterior
    for name in os.listdir(WORK_DIR):
        p = os.path.join(WORK_DIR, name)
        if os.path.isfile(p):
            os.remove(p)

    orig_skp = os.path.join(WORK_DIR, "original.skp")
    orig_stl = os.path.join(WORK_DIR, "original.stl")
    orig_json = os.path.join(WORK_DIR, "original.json")
    f.save(orig_skp)

    try:
        _run_blender(["inspect", orig_skp, orig_stl, orig_json])
        with open(orig_json, "r", encoding="utf-8") as jf:
            bstats = json.load(jf)
        diag = _extract_preview_diag(orig_stl, bstats)

        STATE["filename"] = f.filename
        STATE["original_skp"] = orig_skp
        STATE["original_stl"] = orig_stl
        STATE["original_diag"] = diag
        STATE["history"] = [{"skp": orig_skp, "stl": orig_stl, "diag": diag}]
        STATE["index"] = 0

        return jsonify({
            "ok": True,
            "filename": f.filename,
            "diagnostics": diag,
            "can_undo": False,
            "can_redo": False,
            "logs": [f"SKP cargado: {f.filename}"],
        })
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/mesh/<which>.stl")
def get_preview_stl(which: str):
    if which == "original":
        stl_path = STATE["original_stl"]
    elif 0 <= STATE["index"] < len(STATE["history"]):
        stl_path = STATE["history"][STATE["index"]]["stl"]
    else:
        stl_path = None

    if not stl_path or not os.path.isfile(stl_path):
        return Response(b"", status=404)
    return send_file(stl_path, mimetype="application/octet-stream")


@app.route("/api/diagnose")
def get_diag():
    which = request.args.get("which", "current")
    if which == "original":
        diag = STATE["original_diag"]
    elif 0 <= STATE["index"] < len(STATE["history"]):
        diag = STATE["history"][STATE["index"]]["diag"]
    else:
        diag = None
    if not diag:
        return jsonify({"error": "No hay SKP cargado."}), 404
    return jsonify({"diagnostics": diag})


@app.route("/api/repair", methods=["POST"])
def repair_skp():
    if STATE["index"] < 0:
        return jsonify({"error": "Primero cargá un archivo .skp."}), 400

    params = request.get_json(silent=True) or {}
    cur_skp = STATE["history"][STATE["index"]]["skp"]

    step_id = len(STATE["history"])
    out_skp = os.path.join(WORK_DIR, f"step_{step_id}.skp")
    out_stl = os.path.join(WORK_DIR, f"step_{step_id}.stl")
    out_json = os.path.join(WORK_DIR, f"step_{step_id}.json")

    try:
        _run_blender(["repair", cur_skp, out_stl, out_json, out_skp, json.dumps(params)])
        with open(out_json, "r", encoding="utf-8") as jf:
            bstats = json.load(jf)
        diag = _extract_preview_diag(out_stl, bstats)

        STATE["history"] = STATE["history"][: STATE["index"] + 1]
        STATE["history"].append({"skp": out_skp, "stl": out_stl, "diag": diag})
        STATE["index"] = len(STATE["history"]) - 1

        return jsonify({
            "ok": True,
            "diagnostics": diag,
            "can_undo": STATE["index"] > 0,
            "can_redo": False,
            "logs": [
                f"SKP reparado (objetos={diag['objects']}, caras={diag['faces']}, "
                f"huecos={diag['boundary_edges']}, non-manifold={diag['non_manifold_edges']})"
            ],
        })
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/undo", methods=["POST"])
def undo():
    if STATE["index"] <= 0:
        return jsonify({"error": "No hay pasos para deshacer."}), 400
    STATE["index"] -= 1
    return jsonify({
        "ok": True,
        "diagnostics": STATE["history"][STATE["index"]]["diag"],
        "can_undo": STATE["index"] > 0,
        "can_redo": STATE["index"] < len(STATE["history"]) - 1,
        "logs": ["Deshacer aplicado."],
    })


@app.route("/api/redo", methods=["POST"])
def redo():
    if STATE["index"] >= len(STATE["history"]) - 1:
        return jsonify({"error": "No hay pasos para rehacer."}), 400
    STATE["index"] += 1
    return jsonify({
        "ok": True,
        "diagnostics": STATE["history"][STATE["index"]]["diag"],
        "can_undo": STATE["index"] > 0,
        "can_redo": STATE["index"] < len(STATE["history"]) - 1,
        "logs": ["Rehacer aplicado."],
    })


@app.route("/api/export")
def export_skp():
    if STATE["index"] < 0:
        return jsonify({"error": "No hay SKP cargado."}), 404
    fmt = request.args.get("format", "skp").lower()
    entry = STATE["history"][STATE["index"]]
    base = os.path.splitext(STATE["filename"] or "modelo")[0]
    if fmt == "stl":
        return send_file(entry["stl"], as_attachment=True, download_name=f"{base}_reparado.stl")
    return send_file(entry["skp"], as_attachment=True, download_name=f"{base}_reparado.skp")


if __name__ == "__main__":
    print("==================================================")
    print("  SKP Technical Repair Studio iniciado")
    print("  Abri en tu navegador: http://127.0.0.1:5051")
    print("==================================================")
    app.run(host="127.0.0.1", port=5051, debug=False)
