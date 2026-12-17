"""Export the aligned room (z up) as a .glb (y up, as glTF requires) for viewing or hand-off."""
import numpy as np
import trimesh

from room_recon.geometry import camera_centers

# Our frame: z up, right-handed. glTF: y up, right-handed. (x, y, z) -> (x, z, -y); det = +1.
ZUP_TO_YUP = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])


def camera_frustums(extrinsic, intrinsic, image_hw, size):
    """One small pyramid mesh per camera; the first camera is green, the rest red."""
    h, w = image_hw
    centers = camera_centers(extrinsic)
    meshes = []
    for i, (E, K) in enumerate(zip(extrinsic, intrinsic)):
        corners_px = np.array([[0, 0], [w, 0], [w, h], [0, h]], float)
        cam = np.column_stack([(corners_px[:, 0] - K[0, 2]) / K[0, 0], (corners_px[:, 1] - K[1, 2]) / K[1, 1], np.ones(4)]) * size
        world = cam @ E[:, :3] + centers[i]  # R^T x + c, written row-wise
        vertices = np.vstack([centers[i], world])
        faces = [[0, 1, 2], [0, 2, 3], [0, 3, 4], [0, 4, 1]]
        faces += [f[::-1] for f in faces]  # visible from both sides
        colour = [40, 200, 60, 255] if i == 0 else [230, 40, 40, 255]
        meshes.append(trimesh.Trimesh(vertices, faces, face_colors=np.tile(colour, (len(faces), 1)), process=False))
    return meshes


def guide_cameras(extrinsic, intrinsic, image_hw, size):
    """Purple frustums at the suggested reshoot spots (reshoot.json), one mesh."""
    meshes = camera_frustums(extrinsic, intrinsic, image_hw, size)
    for m in meshes:
        m.visual.face_colors = [123, 44, 191, 255]
    return trimesh.util.concatenate(meshes) if meshes else None


def hole_cubes(centres, fillable, size):
    """One small cube per hole voxel: orange if the video can fill it, red if it must be filmed again."""
    if not len(centres):
        return None
    box = trimesh.creation.box(extents=[size] * 3)
    n_v, n_f = len(box.vertices), len(box.faces)
    verts = (box.vertices[None] + centres[:, None, :]).reshape(-1, 3)
    faces = (box.faces[None] + n_v * np.arange(len(centres))[:, None, None]).reshape(-1, 3)
    colour = np.where(fillable[:, None], [[255, 150, 0, 255]], [[225, 0, 0, 255]]).astype(np.uint8)
    return trimesh.Trimesh(verts, faces, face_colors=np.repeat(colour, n_f, axis=0), process=False)


def export_surface_glb(path, mesh, extrinsic=None, intrinsic=None, image_hw=None, extra=None):
    """Write a z-up surface mesh (plus optional camera frustums and extra meshes) to a y-up .glb."""
    scene = trimesh.Scene()
    mesh = mesh.copy()
    mesh.vertices = mesh.vertices @ ZUP_TO_YUP.T
    scene.add_geometry(mesh)
    for m in extra or []:
        m = m.copy()
        m.vertices = m.vertices @ ZUP_TO_YUP.T
        scene.add_geometry(m)
    if extrinsic is not None:
        extent = np.percentile(mesh.vertices, 95, axis=0) - np.percentile(mesh.vertices, 5, axis=0)
        for cam in camera_frustums(extrinsic, intrinsic, image_hw, size=0.03 * float(np.linalg.norm(extent))):
            cam.vertices = cam.vertices @ ZUP_TO_YUP.T
            scene.add_geometry(cam)
    scene.export(path)
    return path


def export_glb(path, points, colors, extrinsic=None, intrinsic=None, image_hw=None, extra=None):
    """Write points (plus optional camera frustums and extra meshes) in our z-up frame to a y-up .glb."""
    scene = trimesh.Scene()
    scene.add_geometry(trimesh.PointCloud(points @ ZUP_TO_YUP.T, colors=colors))
    for m in extra or []:
        m = m.copy()
        m.vertices = m.vertices @ ZUP_TO_YUP.T
        scene.add_geometry(m)
    if extrinsic is not None:
        extent = np.percentile(points, 95, axis=0) - np.percentile(points, 5, axis=0)
        for mesh in camera_frustums(extrinsic, intrinsic, image_hw, size=0.03 * float(np.linalg.norm(extent))):
            mesh.vertices = mesh.vertices @ ZUP_TO_YUP.T
            scene.add_geometry(mesh)
    scene.export(path)
    return path
