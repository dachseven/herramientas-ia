"""
repair_engine.py - Motor completo de diagnóstico y reparación de mallas 3D.

Combina Trimesh, PyMeshLab (MeshLab C++), Manifold3D y NumPy/SciPy.
Incluye algoritmos no destructivos (seguros para piezas técnicas de SketchUp)
y algoritmos de reconstrucción/optimización para escaneos y modelos de IA.
"""

from __future__ import annotations

import io
import os
import tempfile
from typing import Any

import manifold3d
import numpy as np
import pymeshlab
import trimesh


def load_mesh_from_bytes(data: bytes, filename: str) -> trimesh.Trimesh:
    """Carga un archivo 3D desde bytes y lo unifica en un Trimesh."""
    ext = os.path.splitext(filename)[1].lower().lstrip(".") or "stl"
    loaded = trimesh.load(io.BytesIO(data), file_type=ext, force="mesh")
    if isinstance(loaded, trimesh.Scene):
        meshes = [g for g in loaded.geometry.values() if isinstance(g, trimesh.Trimesh)]
        if not meshes:
            raise ValueError("El archivo no contiene geometría de malla válida.")
        loaded = trimesh.util.concatenate(meshes)
    if not isinstance(loaded, trimesh.Trimesh) or len(loaded.faces) == 0:
        raise ValueError("No se pudo cargar una malla válida con caras.")
    return loaded


def export_mesh_to_bytes(mesh: trimesh.Trimesh, file_format: str = "stl") -> bytes:
    """Exporta la malla a bytes en el formato solicitado (stl, obj, ply, glb, 3mf)."""
    fmt = file_format.lower().lstrip(".")
    buf = io.BytesIO()
    mesh.export(buf, file_type=fmt)
    return buf.getvalue()


def _to_pymeshlab(mesh: trimesh.Trimesh) -> pymeshlab.MeshSet:
    """Convierte un Trimesh a PyMeshLab MeshSet sin pasar por disco."""
    ms = pymeshlab.MeshSet()
    pm_mesh = pymeshlab.Mesh(
        vertex_matrix=np.asarray(mesh.vertices, dtype=np.float64),
        face_matrix=np.asarray(mesh.faces, dtype=np.int32),
    )
    ms.add_mesh(pm_mesh, "mesh")
    return ms


def _from_pymeshlab(ms: pymeshlab.MeshSet) -> trimesh.Trimesh:
    """Convierte el mesh actual de PyMeshLab a Trimesh."""
    pm = ms.current_mesh()
    verts = np.asarray(pm.vertex_matrix(), dtype=np.float64)
    faces = np.asarray(pm.face_matrix(), dtype=np.int64)
    if len(verts) == 0 or len(faces) == 0:
        raise ValueError("La operación dejó la malla vacía.")
    return trimesh.Trimesh(vertices=verts, faces=faces, process=False)


def _trimesh_to_manifold(mesh: trimesh.Trimesh) -> manifold3d.Manifold:
    """Convierte un Trimesh a manifold3d.Manifold validando topología y evitando bad_alloc."""
    if len(mesh.faces) < 4 or len(mesh.vertices) < 4:
        raise ValueError("Componente demasiado pequeño para ser sólido.")
    m = mesh.copy()
    m.update_faces(m.nondegenerate_faces())
    m.update_faces(m.unique_faces())
    m.remove_unreferenced_vertices()
    if len(m.faces) < 4 or not np.all(np.isfinite(m.vertices)):
        raise ValueError("Geometría inválida o no finita.")
    m.merge_vertices()
    trimesh.repair.fix_inversion(m)
    trimesh.repair.fix_winding(m)
    m.fix_normals()
    m_data = manifold3d.Mesh(
        vert_properties=np.asarray(m.vertices, dtype=np.float32),
        tri_verts=np.asarray(m.faces, dtype=np.uint32),
    )
    mf = manifold3d.Manifold(m_data)
    if mf.status() != manifold3d.Error.NoError or mf.is_empty():
        raise ValueError(f"Manifold inválido: {mf.status()}")
    return mf


def _manifold_to_trimesh(mf: manifold3d.Manifold) -> trimesh.Trimesh:
    """Convierte un manifold3d.Manifold a Trimesh."""
    md = mf.to_mesh()
    return trimesh.Trimesh(
        vertices=np.asarray(md.vert_properties)[:, :3],
        faces=np.asarray(md.tri_verts),
        process=False,
    )


def diagnose_mesh(mesh: trimesh.Trimesh) -> dict[str, Any]:
    """Calcula diagnóstico completo y extrae aristas problemáticas para preview 3D."""
    verts = np.asarray(mesh.vertices)
    faces = np.asarray(mesh.faces)

    # Conteo de aristas: 1 = frontera/hueco, >2 = non-manifold
    edges_sorted = np.sort(
        np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1
    )
    unique_edges, counts = np.unique(edges_sorted, axis=0, return_counts=True)

    boundary_edges = unique_edges[counts == 1]
    non_manifold_edges = unique_edges[counts > 2]

    # Caras degeneradas (área casi cero)
    areas = mesh.area_faces
    degenerate_faces = int(np.sum(areas < 1e-10))

    # Caras duplicadas
    sorted_faces = np.sort(faces, axis=1)
    _, face_counts = np.unique(sorted_faces, axis=0, return_counts=True)
    duplicate_faces = int(np.sum(face_counts > 1))

    # Componentes conectados
    try:
        components = len(mesh.split(only_watertight=False))
    except Exception:
        components = 1

    bounds = mesh.bounds if len(verts) > 0 else np.zeros((2, 3))
    extents = bounds[1] - bounds[0]

    is_wt = bool(mesh.is_watertight)
    is_vol = bool(mesh.is_volume)

    try:
        volume = float(mesh.volume) if is_wt else None
    except Exception:
        volume = None

    # Limitar segmentos enviados al visor para no saturar el navegador en mallas enormes
    max_seg = 12000
    b_segs = verts[boundary_edges[:max_seg]].reshape(-1).tolist() if len(boundary_edges) else []
    nm_segs = (
        verts[non_manifold_edges[:max_seg]].reshape(-1).tolist()
        if len(non_manifold_edges)
        else []
    )

    return {
        "vertices": int(len(verts)),
        "faces": int(len(faces)),
        "watertight": is_wt,
        "is_volume": is_vol,
        "euler_number": int(mesh.euler_number),
        "boundary_edges": int(len(boundary_edges)),
        "non_manifold_edges": int(len(non_manifold_edges)),
        "degenerate_faces": degenerate_faces,
        "duplicate_faces": duplicate_faces,
        "components": int(components),
        "bounds_min": [round(float(x), 4) for x in bounds[0]],
        "bounds_max": [round(float(x), 4) for x in bounds[1]],
        "dimensions": [round(float(x), 4) for x in extents],
        "area": round(float(mesh.area), 4),
        "volume": round(volume, 4) if volume is not None else None,
        "overlays": {
            "boundary_segments": b_segs,
            "non_manifold_segments": nm_segs,
        },
    }


# ---------------------------------------------------------------------------
# Algoritmos de Reparación Técnica Segura (NO deforman paredes / SketchUp-safe)
# ---------------------------------------------------------------------------

def op_merge_vertices(mesh: trimesh.Trimesh, tolerance: float = 1e-5) -> tuple[trimesh.Trimesh, str]:
    """Suelda vértices duplicados dentro de una tolerancia sin mover caras válidas."""
    m = mesh.copy()
    before = len(m.vertices)
    if tolerance > 0:
        # Cuantización segura para agrupar vértices cercanos
        digits = max(0, int(round(-np.log10(tolerance))))
        m.merge_vertices(merge_tex=True, merge_norm=True, digits_vertex=digits)
    else:
        m.merge_vertices()
    after = len(m.vertices)
    return m, f"Vértices soldados: {before} -> {after} (-{before - after})."


def op_clean_degenerate_and_duplicates(mesh: trimesh.Trimesh) -> tuple[trimesh.Trimesh, str]:
    """Elimina caras de área cero, caras duplicadas y vértices sin usar."""
    m = mesh.copy()
    f_before = len(m.faces)
    m.update_faces(m.nondegenerate_faces())
    m.update_faces(m.unique_faces())
    m.remove_unreferenced_vertices()
    f_after = len(m.faces)
    return m, f"Caras limpiadas: {f_before} -> {f_after} (-{f_before - f_after})."


def op_fix_normals(mesh: trimesh.Trimesh) -> tuple[trimesh.Trimesh, str]:
    """Unifica la orientación de caras y apunta las normales hacia afuera."""
    m = mesh.copy()
    trimesh.repair.fix_inversion(m)
    trimesh.repair.fix_winding(m)
    m.fix_normals()
    return m, "Normales unificadas y orientadas hacia el exterior."


def op_repair_non_manifold(mesh: trimesh.Trimesh, method: str = "split") -> tuple[trimesh.Trimesh, str]:
    """Repara aristas y vértices non-manifold usando PyMeshLab."""
    ms = _to_pymeshlab(mesh)
    if method == "remove_faces":
        ms.meshing_repair_non_manifold_edges(method="Remove Faces")
    else:
        ms.meshing_repair_non_manifold_edges(method="Split Vertices")
    ms.meshing_repair_non_manifold_vertices(vertdispratio=0.0)
    out = _from_pymeshlab(ms)
    return out, f"Reparación non-manifold aplicada ({method})."


def op_fill_holes(mesh: trimesh.Trimesh, max_hole_size: int = 30) -> tuple[trimesh.Trimesh, str]:
    """Cierra huecos de frontera. max_hole_size controla cuántas aristas puede tener el hueco."""
    ms = _to_pymeshlab(mesh)
    try:
        ms.meshing_close_holes(maxholesize=int(max_hole_size), newfaceselected=False, selfintersection=True)
        out = _from_pymeshlab(ms)
        if len(out.faces) == len(mesh.faces):
            # Fallback con trimesh para triángulos faltantes simples
            m2 = mesh.copy()
            trimesh.repair.fill_holes(m2)
            return m2, f"Huecos cerrados (Trimesh fallback, caras: {len(mesh.faces)} -> {len(m2.faces)})."
        return out, f"Huecos cerrados (max aristas={max_hole_size}): caras {len(mesh.faces)} -> {len(out.faces)}."
    except Exception:
        m2 = mesh.copy()
        trimesh.repair.fill_holes(m2)
        return m2, f"Huecos cerrados (Trimesh): caras {len(mesh.faces)} -> {len(m2.faces)}."


def op_remove_small_components(mesh: trimesh.Trimesh, min_faces: int = 20, keep_largest_only: bool = False) -> tuple[trimesh.Trimesh, str]:
    """Elimina fragmentos flotantes sueltos o conserva solo el cuerpo principal."""
    parts = mesh.split(only_watertight=False)
    if len(parts) <= 1:
        return mesh.copy(), "La malla tiene 1 solo componente; no se eliminó nada."
    if keep_largest_only:
        largest = max(parts, key=lambda p: len(p.faces))
        return largest, f"Conservado solo el componente principal ({len(parts)} -> 1)."
    kept = [p for p in parts if len(p.faces) >= min_faces]
    if not kept:
        kept = [max(parts, key=lambda p: len(p.faces))]
    out = trimesh.util.concatenate(kept)
    return out, f"Componentes filtrados: {len(parts)} -> {len(kept)} (mínimo {min_faces} caras)."


def op_thicken_shells(mesh: trimesh.Trimesh, thickness: float = 0.5, direction: str = "inward") -> tuple[trimesh.Trimesh, str]:
    """
    Da espesor sólido a superficies/paredes de espesor cero (ideal para planos de SketchUp).
    direction: 'inward' (hacia atrás de la normal), 'outward', o 'both'.
    """
    m = mesh.copy()
    m.fix_normals()
    v = np.asarray(m.vertices, dtype=np.float64)
    vn = np.asarray(m.vertex_normals, dtype=np.float64)
    f = np.asarray(m.faces, dtype=np.int64)

    if direction == "inward":
        v_front = v
        v_back = v - vn * thickness
    elif direction == "outward":
        v_front = v + vn * thickness
        v_back = v
    else:  # both
        v_front = v + vn * (thickness * 0.5)
        v_back = v - vn * (thickness * 0.5)

    n_v = len(v)
    all_verts = np.vstack([v_front, v_back])
    f_front = f
    f_back = f[:, ::-1] + n_v

    # Cerrar bordes abiertos conectando v_front y v_back en las aristas frontera
    edges = np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    edges_sorted = np.sort(edges, axis=1)
    _, idx, counts = np.unique(edges_sorted, axis=0, return_index=True, return_counts=True)
    boundary_directed = edges[idx[counts == 1]]

    side_faces = []
    for a, b in boundary_directed:
        side_faces.append([b, a, a + n_v])
        side_faces.append([b, a + n_v, b + n_v])

    if side_faces:
        all_faces = np.vstack([f_front, f_back, np.asarray(side_faces, dtype=np.int64)])
    else:
        all_faces = np.vstack([f_front, f_back])

    out = trimesh.Trimesh(vertices=all_verts, faces=all_faces, process=True)
    out.fix_normals()
    return out, f"Superficie engrosada ({thickness} u, dirección={direction})."


def op_manifold_boolean_union(mesh: trimesh.Trimesh) -> tuple[trimesh.Trimesh, str]:
    """
    Separa sub-sólidos superpuestos (típico de SketchUp) y los une con unión booleana exacta
    de Manifold3D sin deformar paredes ni cambiar medidas.
    """
    m_base = mesh.copy()
    m_base.update_faces(m_base.nondegenerate_faces())
    m_base.update_faces(m_base.unique_faces())
    m_base.remove_unreferenced_vertices()

    # Centrar temporalmente para evitar pérdida de precisión float32 y bad_alloc en coordenadas lejanas
    offset = np.asarray(m_base.centroid, dtype=np.float64)
    m_base.apply_translation(-offset)

    parts = m_base.split(only_watertight=False)
    manifolds: list[manifold3d.Manifold] = []
    skipped = 0

    for p in parts:
        if len(p.faces) < 4:
            skipped += 1
            continue
        p_clean = p.copy()
        p_clean.merge_vertices()
        p_clean.fix_normals()
        if not p_clean.is_watertight:
            try:
                p_clean, _ = op_repair_non_manifold(p_clean, "split")
                p_clean, _ = op_fill_holes(p_clean, 80)
            except Exception:
                trimesh.repair.fill_holes(p_clean)
        try:
            mf = _trimesh_to_manifold(p_clean)
            if mf.num_tri() > 0:
                manifolds.append(mf)
            else:
                skipped += 1
        except Exception:
            skipped += 1

    if not manifolds:
        raise ValueError(
            "Ningún componente pudo convertirse a sólido manifold válido. "
            "Si el modelo tiene planos abiertos (espesor cero), usá primero 'Engrosar' o 'Pieza Técnica SketchUp'."
        )

    # Reducción por lotes pequeños para evitar picos de memoria (std::bad_alloc)
    try:
        current_list = manifolds
        while len(current_list) > 1:
            next_list: list[manifold3d.Manifold] = []
            for i in range(0, len(current_list), 8):
                chunk = current_list[i : i + 8]
                if len(chunk) == 1:
                    next_list.append(chunk[0])
                else:
                    try:
                        res = manifold3d.Manifold.batch_boolean(chunk, manifold3d.OpType.Add)
                        if res.status() == manifold3d.Error.NoError and not res.is_empty():
                            next_list.append(res)
                        else:
                            raise RuntimeError("Batch inválido")
                    except Exception:
                        # Fallback secuencial uno por uno si el lote falla
                        acc = chunk[0]
                        for item in chunk[1:]:
                            try:
                                cand = acc + item
                                if cand.status() == manifold3d.Error.NoError and not cand.is_empty():
                                    acc = cand
                                else:
                                    skipped += 1
                            except Exception:
                                skipped += 1
                        next_list.append(acc)
            current_list = next_list
        combined = current_list[0]
    except (MemoryError, RuntimeError) as exc:
        raise ValueError(
            f"Manifold3D se quedó sin memoria (bad allocation) por la complejidad/auto-intersecciones del modelo ({exc}). "
            "Probá primero: 'Quitar Sueltas', 'Simplificar (Decimar)' o 'Voxel Remesh'."
        )

    out = _manifold_to_trimesh(combined)
    out.apply_translation(offset)
    return out, f"Unión booleana Manifold3D completada ({len(manifolds)} sólidos unidos, {skipped} omitidos)."


# ---------------------------------------------------------------------------
# Reconstrucción / Remallado (Para modelos muy rotos, escaneos o IA)
# ---------------------------------------------------------------------------

def op_voxel_remesh(mesh: trimesh.Trimesh, resolution: int = 128) -> tuple[trimesh.Trimesh, str]:
    """Reconstruye la malla como sólido watertight mediante voxelización."""
    max_dim = float(np.max(mesh.extents))
    if max_dim <= 0:
        raise ValueError("La malla tiene dimensiones nulas.")
    pitch = max_dim / max(16, min(384, int(resolution)))
    vox = mesh.voxelized(pitch=pitch).fill()
    out = vox.marching_cubes
    # Reescalar y reposicionar al bounding box real de la voxelización
    out.apply_scale(pitch)
    out.apply_translation(vox.origin)
    out.fix_normals()
    return out, f"Voxel Remesh aplicado (resolución={resolution}, pitch={pitch:.4f})."


def op_screened_poisson(mesh: trimesh.Trimesh, depth: int = 8) -> tuple[trimesh.Trimesh, str]:
    """Reconstrucción de superficie Screened Poisson (ideal para escaneos abiertos)."""
    ms = _to_pymeshlab(mesh)
    ms.compute_normal_for_point_clouds(k=10, smoothiter=2)
    ms.generate_surface_reconstruction_screened_poisson(depth=int(max(4, min(11, depth))))
    out = _from_pymeshlab(ms)
    return out, f"Screened Poisson completado (depth={depth})."


def op_convex_hull(mesh: trimesh.Trimesh) -> tuple[trimesh.Trimesh, str]:
    """Genera la envolvente convexa cerrada de la malla."""
    out = mesh.convex_hull
    return out, "Envolvente convexa generada."


# ---------------------------------------------------------------------------
# Optimización y Retopología
# ---------------------------------------------------------------------------

def op_decimate(mesh: trimesh.Trimesh, target_ratio: float = 0.5, preserve_boundary: bool = True) -> tuple[trimesh.Trimesh, str]:
    """Simplifica triángulos con Quadric Edge Collapse preservando bordes técnicos."""
    target_faces = max(4, int(len(mesh.faces) * max(0.05, min(0.99, target_ratio))))
    ms = _to_pymeshlab(mesh)
    ms.meshing_decimation_quadric_edge_collapse(
        targetfacenum=target_faces,
        preserveboundary=bool(preserve_boundary),
        preservenormal=True,
        preservetopology=True,
        qualitythr=0.5,
    )
    out = _from_pymeshlab(ms)
    return out, f"Malla simplificada: {len(mesh.faces)} -> {len(out.faces)} caras."


def op_smooth(mesh: trimesh.Trimesh, method: str = "taubin", iterations: int = 5) -> tuple[trimesh.Trimesh, str]:
    """Suaviza la malla. Taubin evita el encogimiento típico del Laplaciano."""
    ms = _to_pymeshlab(mesh)
    iters = max(1, min(50, int(iterations)))
    if method == "laplacian":
        ms.apply_coord_laplacian_smoothing(stepsmoothnum=iters, boundary=False)
    else:
        ms.apply_coord_taubin_smoothing(stepsmoothnum=iters)
    out = _from_pymeshlab(ms)
    return out, f"Suavizado {method} ({iters} iteraciones) aplicado."


def op_subdivide(mesh: trimesh.Trimesh, method: str = "midpoint") -> tuple[trimesh.Trimesh, str]:
    """Subdivide la malla (Midpoint conserva ángulos rectos; Loop suaviza)."""
    ms = _to_pymeshlab(mesh)
    if method == "loop":
        ms.meshing_surface_subdivision_loop(iterations=1)
    else:
        ms.meshing_surface_subdivision_midpoint(iterations=1)
    out = _from_pymeshlab(ms)
    return out, f"Subdivisión {method}: {len(mesh.faces)} -> {len(out.faces)} caras."


# ---------------------------------------------------------------------------
# Transformaciones y Preparación Impresión 3D
# ---------------------------------------------------------------------------

def op_drop_to_bed(mesh: trimesh.Trimesh, center_xy: bool = True) -> tuple[trimesh.Trimesh, str]:
    """Apoya la base del modelo en Z=0 y opcionalmente centra X/Y en el origen."""
    m = mesh.copy()
    bmin, bmax = m.bounds
    dx = -0.5 * (bmin[0] + bmax[0]) if center_xy else 0.0
    dy = -0.5 * (bmin[1] + bmax[1]) if center_xy else 0.0
    dz = -bmin[2]
    m.apply_translation([dx, dy, dz])
    return m, "Modelo apoyado en Z=0" + (" y centrado en XY." if center_xy else ".")


def op_scale(mesh: trimesh.Trimesh, factor: float = 1.0) -> tuple[trimesh.Trimesh, str]:
    """Escala el modelo uniformemente (ej: 1000 para m->mm, 25.4 para in->mm)."""
    if factor <= 0:
        raise ValueError("El factor de escala debe ser mayor a 0.")
    m = mesh.copy()
    m.apply_scale(float(factor))
    return m, f"Modelo escalado por x{factor}."


def op_rotate(mesh: trimesh.Trimesh, axis: str = "x", degrees: float = 90.0) -> tuple[trimesh.Trimesh, str]:
    """Rota el modelo alrededor de X, Y o Z respecto a su centroide."""
    m = mesh.copy()
    vec = {"x": [1, 0, 0], "y": [0, 1, 0], "z": [0, 0, 1]}.get(axis.lower(), [1, 0, 0])
    mat = trimesh.transformations.rotation_matrix(np.radians(degrees), vec, m.centroid)
    m.apply_transform(mat)
    return m, f"Rotado {degrees}° en eje {axis.upper()}."


def op_mirror(mesh: trimesh.Trimesh, axis: str = "x") -> tuple[trimesh.Trimesh, str]:
    """Espeja el modelo en el eje elegido y corrige las normales invertidas."""
    m = mesh.copy()
    idx = {"x": 0, "y": 1, "z": 2}.get(axis.lower(), 0)
    scale = [1.0, 1.0, 1.0]
    scale[idx] = -1.0
    m.apply_scale(scale)
    m.invert()
    m.fix_normals()
    return m, f"Espejado en eje {axis.upper()} (normales corregidas)."


# ---------------------------------------------------------------------------
# Presets Combinados
# ---------------------------------------------------------------------------

def run_preset(mesh: trimesh.Trimesh, preset_name: str) -> tuple[trimesh.Trimesh, list[str]]:
    """Ejecuta una cadena de reparación predefinida."""
    logs = []
    m = mesh.copy()

    if preset_name == "sketchup_safe":
        for fn in [
            lambda x: op_merge_vertices(x, 1e-5),
            op_clean_degenerate_and_duplicates,
            lambda x: op_repair_non_manifold(x, "split"),
            op_fix_normals,
            lambda x: op_fill_holes(x, 30),
        ]:
            m, msg = fn(m)
            logs.append(msg)

    elif preset_name == "sketchup_boolean":
        m, msg = op_merge_vertices(m, 1e-5)
        logs.append(msg)
        m, msg = op_clean_degenerate_and_duplicates(m)
        logs.append(msg)
        m, msg = op_manifold_boolean_union(m)
        logs.append(msg)
        m, msg = op_drop_to_bed(m, center_xy=True)
        logs.append(msg)

    elif preset_name == "ai_cleanup":
        for fn in [
            lambda x: op_merge_vertices(x, 1e-5),
            op_clean_degenerate_and_duplicates,
            lambda x: op_remove_small_components(x, min_faces=30, keep_largest_only=False),
            lambda x: op_repair_non_manifold(x, "split"),
            op_fix_normals,
            lambda x: op_fill_holes(x, 80),
            lambda x: op_smooth(x, "taubin", 3),
        ]:
            m, msg = fn(m)
            logs.append(msg)
    else:
        raise ValueError(f"Preset desconocido: {preset_name}")

    return m, logs
