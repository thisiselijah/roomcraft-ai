"""Shared geometry helpers. Extrinsics are VGGT/OpenCV world-to-camera (N, 3, 4) matrices."""
import numpy as np


def camera_centers(extrinsic: np.ndarray) -> np.ndarray:
    """Camera positions in world coordinates, c = -R^T t."""
    R, t = extrinsic[:, :, :3], extrinsic[:, :, 3]
    return -np.einsum("nji,nj->ni", R, t)


def camera_up_vectors(extrinsic: np.ndarray) -> np.ndarray:
    """World direction each camera sees as "up" (OpenCV camera +y points down the image)."""
    return -extrinsic[:, 1, :3]


def camera_forward_vectors(extrinsic: np.ndarray) -> np.ndarray:
    """World direction each camera looks along (OpenCV camera +z)."""
    return extrinsic[:, 2, :3]


def apply_similarity(points, extrinsic, s: float, R: np.ndarray, t: np.ndarray):
    """Change world coordinates by p' = s * R @ p + t.

    Returns transformed points (or None) and new world-to-camera extrinsics chosen so every
    point still projects to the same pixel. Camera-space coordinates and depths are scaled by s;
    intrinsics do not change.
    """
    new_points = None if points is None else s * points @ R.T + t
    Rc, tc = extrinsic[:, :, :3], extrinsic[:, :, 3]
    Rc_new = Rc @ R.T
    tc_new = s * tc - np.einsum("nij,j->ni", Rc_new, t)
    return new_points, np.concatenate([Rc_new, tc_new[..., None]], axis=-1)


def similarity_matrix(s: float, R: np.ndarray, t: np.ndarray) -> np.ndarray:
    """4x4 homogeneous matrix of p' = s * R @ p + t."""
    M = np.eye(4)
    M[:3, :3] = s * R
    M[:3, 3] = t
    return M


def rotation_between(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Smallest proper rotation (det = +1) that maps unit vector a onto unit vector b."""
    a = a / np.linalg.norm(a)
    b = b / np.linalg.norm(b)
    v, c = np.cross(a, b), float(a @ b)
    if np.linalg.norm(v) < 1e-12:
        if c > 0:
            return np.eye(3)
        # 180 degrees: rotate about any axis perpendicular to a.
        axis = np.cross(a, [1.0, 0.0, 0.0])
        if np.linalg.norm(axis) < 1e-6:
            axis = np.cross(a, [0.0, 1.0, 0.0])
        axis /= np.linalg.norm(axis)
        return 2.0 * np.outer(axis, axis) - np.eye(3)
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx / (1.0 + c)


def rotation_z(theta: float) -> np.ndarray:
    c, s = np.cos(theta), np.sin(theta)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def fit_plane(points: np.ndarray):
    """Least-squares plane n . p + d = 0 with unit normal n."""
    centroid = points.mean(axis=0)
    _, _, vt = np.linalg.svd(points - centroid, full_matrices=False)
    n = vt[-1]
    return n, -float(n @ centroid)


def project(points: np.ndarray, extrinsic: np.ndarray, intrinsic: np.ndarray) -> np.ndarray:
    """Pixel coordinates of world points in one camera (extrinsic (3, 4), intrinsic (3, 3))."""
    cam = points @ extrinsic[:, :3].T + extrinsic[:, 3]
    uv = cam @ intrinsic.T
    return uv[:, :2] / uv[:, 2:3]


def unproject(depth, extrinsic, intrinsic):
    """(N, H, W) depth -> (N, H, W, 3) world points for OpenCV world-to-camera cameras."""
    n, h, w = depth.shape
    v, u = np.mgrid[0:h, 0:w].astype(np.float64)
    out = np.empty((n, h, w, 3), np.float32)
    for f in range(n):
        K, E = intrinsic[f].astype(np.float64), extrinsic[f].astype(np.float64)
        d = depth[f].astype(np.float64)
        cam = np.stack([(u - K[0, 2]) / K[0, 0] * d, (v - K[1, 2]) / K[1, 1] * d, d], axis=-1)
        out[f] = (cam - E[:, 3]) @ E[:, :3]  # R^T (x - t), written row-wise
    return out
