"""
blender_skp_worker.py - Script ejecutado dentro de Blender 5.2 (--background)
para importar .skp, aplicar limpieza técnica ortogonal estilo SketchUp,
exportar .skp reparado y generar .stl de preview + diagnóstico JSON.
"""

import json
import math
import os
import sys

import bmesh
import bpy
import mathutils

# Agregar rutas de Python y extensión openskp_import_export
_EXT_DIR = r"C:\Users\ovied\AppData\Roaming\Blender Foundation\Blender\5.2\extensions\blender_org\openskp_import_export"
_WHEELS_DIR = os.path.join(_EXT_DIR, "wheels")
_EXT_LIBS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_ext_libs")
if os.path.isdir(_WHEELS_DIR) and not os.path.isdir(os.path.join(_EXT_LIBS, "openskp")):
    import zipfile
    os.makedirs(_EXT_LIBS, exist_ok=True)
    for w in os.listdir(_WHEELS_DIR):
        if w.endswith("none-any.whl") or "cp313" in w:
            with zipfile.ZipFile(os.path.join(_WHEELS_DIR, w), "r") as zf:
                zf.extractall(_EXT_LIBS)
for p in (_EXT_LIBS, _EXT_DIR):
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)

import export_skp  # noqa: E402
import import_skp  # noqa: E402


def _collect_mesh_objects():
    return [o for o in bpy.data.objects if o.type == "MESH" and o.data and len(o.data.polygons) > 0]


def _flatten_instances_to_meshes():
    """Convierte instancias de colecciones (grupos/componentes de SketchUp) en mallas editables reales."""
    empties = [o for o in bpy.data.objects if o.type == "EMPTY" and o.instance_collection]
    created = []
    for emp in empties:
        mw = emp.matrix_world.copy()
        for src in emp.instance_collection.all_objects:
            if src.type == "MESH" and src.data and len(src.data.polygons) > 0:
                new_mesh = src.data.copy()
                new_obj = bpy.data.objects.new(f"{emp.name}_{src.name}", new_mesh)
                new_obj.matrix_world = mw @ src.matrix_world
                bpy.context.scene.collection.objects.link(new_obj)
                created.append(new_obj)
        bpy.data.objects.remove(emp, do_unlink=True)
    return created


def _join_all_meshes(objs):
    """Une todos los objetos mesh en un único objeto aplicando transformaciones."""
    if not objs:
        return None
    bm_all = bmesh.new()
    for obj in objs:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.transform(obj.matrix_world)
        tmp = bpy.data.meshes.new("_tmp_join")
        bm.to_mesh(tmp)
        bm.free()
        bm_all.from_mesh(tmp)
        bpy.data.meshes.remove(tmp)

    for obj in objs:
        bpy.data.objects.remove(obj, do_unlink=True)

    final_mesh = bpy.data.meshes.new("SketchUp_Repaired")
    bm_all.to_mesh(final_mesh)
    bm_all.free()
    final_obj = bpy.data.objects.new("SketchUp_Repaired", final_mesh)
    bpy.context.scene.collection.objects.link(final_obj)
    return final_obj


def _straighten_orthogonal_walls(bm, angle_deg=2.5, snap_tol=0.001):
    """
    Endereza paredes y planos que estén casi alineados a los ejes X, Y o Z
    sin deformar geometría diagonal intencional (> angle_deg).
    snap_tol está en unidades de Blender (metros).
    """
    bm.normal_update()
    cos_thresh = math.cos(math.radians(angle_deg))

    # Agrupar vértices por planos ortogonales casi alineados
    for axis_idx in range(3):
        axis_vec = mathutils.Vector((1.0 if i == axis_idx else 0.0 for i in range(3)))
        # Caras cuya normal apunta casi en +-axis_vec
        aligned_faces = [
            f for f in bm.faces
            if f.is_valid and abs(f.normal.dot(axis_vec)) >= cos_thresh
        ]
        if not aligned_faces:
            continue

        # Obtener coordenada promedio por cara y agrupar caras coplanares dentro de snap_tol
        face_coords = []
        for f in aligned_faces:
            avg_c = sum((v.co[axis_idx] for v in f.verts), 0.0) / len(f.verts)
            face_coords.append((avg_c, f))
        face_coords.sort(key=lambda x: x[0])

        clusters = []
        cur_cluster = [face_coords[0]]
        for item in face_coords[1:]:
            if abs(item[0] - cur_cluster[-1][0]) <= snap_tol:
                cur_cluster.append(item)
            else:
                clusters.append(cur_cluster)
                cur_cluster = [item]
        clusters.append(cur_cluster)

        for cl in clusters:
            target_val = sum(c for c, _ in cl) / len(cl)
            for _, f in cl:
                for v in f.verts:
                    if abs(v.co[axis_idx] - target_val) <= snap_tol * 1.5:
                        v.co[axis_idx] = target_val

    bm.normal_update()


def _repair_bmesh_technical(bm, params):
    """Aplica la secuencia de reparación técnica estilo SketchUp perfecto."""
    weld_dist = float(params.get("weld_mm", 0.5)) / 1000.0  # mm -> metros (Blender/SKP)
    straighten = bool(params.get("straighten", True))
    angle_deg = float(params.get("angle_deg", 2.5))
    snap_tol = float(params.get("snap_mm", 1.0)) / 1000.0
    dissolve_coplanar = bool(params.get("dissolve_coplanar", True))
    dissolve_deg = float(params.get("dissolve_deg", 0.5))
    fix_normals = bool(params.get("fix_normals", True))
    fill_holes = bool(params.get("fill_holes", True))
    hole_sides = int(params.get("hole_sides", 32))
    delete_loose = bool(params.get("delete_loose", True))

    # 1. Soldar vértices duplicados / paredes casi unidas
    if weld_dist > 0:
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=weld_dist)

    # 2. Enderezar paredes casi ortogonales (antes de disolver coplanares)
    if straighten:
        _straighten_orthogonal_walls(bm, angle_deg=angle_deg, snap_tol=snap_tol)
        if weld_dist > 0:
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=weld_dist)

    # 3. Eliminar caras degeneradas (área ~ 0)
    degen_faces = [f for f in bm.faces if f.calc_area() < 1e-10]
    if degen_faces:
        bmesh.ops.delete(bm, geom=degen_faces, context="FACES")

    # 4. Eliminar vértices y aristas sueltas (líneas guía/basura)
    if delete_loose:
        loose_verts = [v for v in bm.verts if not v.link_faces]
        if loose_verts:
            bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
        loose_edges = [e for e in bm.edges if not e.link_faces]
        if loose_edges:
            bmesh.ops.delete(bm, geom=loose_edges, context="EDGES")

    # 5. Cerrar huecos pequeños
    if fill_holes:
        open_edges = [e for e in bm.edges if e.is_boundary]
        if open_edges:
            bmesh.ops.holes_fill(bm, edges=open_edges, sides=hole_sides)

    # 6. Unificar normales hacia afuera (sin caras azules invertidas)
    if fix_normals and len(bm.faces) > 0:
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    # 7. Unir caras coplanares (práctica limpia SketchUp sin triangulación sucia)
    if dissolve_coplanar and len(bm.edges) > 0:
        bmesh.ops.dissolve_limit(
            bm,
            angle_limit=math.radians(dissolve_deg),
            use_dissolve_boundaries=False,
            verts=bm.verts,
            edges=bm.edges,
            delimit={"NORMAL"},
        )

    bm.normal_update()


def _compute_stats(objs):
    verts = 0
    faces = 0
    boundary = 0
    non_manifold = 0
    for obj in objs:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        verts += len(bm.verts)
        faces += len(bm.faces)
        boundary += sum(1 for e in bm.edges if e.is_boundary)
        non_manifold += sum(1 for e in bm.edges if not e.is_manifold and not e.is_boundary)
        bm.free()
    return {
        "objects": len(objs),
        "vertices": verts,
        "faces": faces,
        "boundary_edges": boundary,
        "non_manifold_edges": non_manifold,
        "is_solid": (boundary == 0 and non_manifold == 0 and faces > 0),
    }


def main():
    argv = sys.argv
    idx = argv.index("--")
    mode = argv[idx + 1]  # "inspect" o "repair"
    in_skp = argv[idx + 2]
    out_stl = argv[idx + 3]
    out_json = argv[idx + 4]

    bpy.ops.wm.read_factory_settings(use_empty=True)
    import_skp.import_skp(in_skp, bpy.context)

    if mode == "repair":
        out_skp = argv[idx + 5]
        params = json.loads(argv[idx + 6])

        _flatten_instances_to_meshes()
        objs = _collect_mesh_objects()

        if params.get("merge_all_objects", False) and len(objs) > 1:
            joined = _join_all_meshes(objs)
            objs = [joined] if joined else []

        for obj in objs:
            bm = bmesh.new()
            bm.from_mesh(obj.data)
            _repair_bmesh_technical(bm, params)
            bm.to_mesh(obj.data)
            bm.free()
            obj.data.update()

        stats = _compute_stats(objs)
        export_skp.export_skp(out_skp, bpy.context)
    else:
        _flatten_instances_to_meshes()
        objs = _collect_mesh_objects()
        stats = _compute_stats(objs)

    # Exportar STL combinado para vista previa 3D en el navegador
    bpy.ops.object.select_all(action="DESELECT")
    for obj in _collect_mesh_objects():
        obj.select_set(True)
    bpy.ops.wm.stl_export(filepath=out_stl, export_selected_objects=True)

    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(stats, f)


if __name__ == "__main__":
    main()
