"""Create render meshes for the user's RGB scans; all placement geometry stays in PLY."""
import argparse
import json
from pathlib import Path

import numpy as np
import open3d as o3d
from scipy.spatial import cKDTree

def source_mesh(path, canonical, cutaway_z=1.455):
    cloud = o3d.io.read_point_cloud(str(path))
    count = len(cloud.points)
    if canonical:
        cloud = cloud.voxel_down_sample(.003)
        if not cloud.has_normals():
            cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=.019, max_nn=40))
            cloud.orient_normals_consistent_tangent_plane(18)
        else:
            cloud.normalize_normals()
        mesh, density = o3d.geometry.TriangleMesh.create_from_point_cloud_poisson(cloud,depth=8,n_threads=4)
        near, _ = cKDTree(np.asarray(cloud.points)).query(np.asarray(mesh.vertices))
        mesh.remove_vertices_by_mask((near>.014)|(np.asarray(density)<np.quantile(density,.015)))
    else:
        # Keep the same cutaway height as the previous point-cloud exports.
        cloud = cloud.select_by_index(np.flatnonzero(np.asarray(cloud.points)[:,2] < cutaway_z).tolist())
        cloud = cloud.voxel_down_sample(.013)
        cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=.067,max_nn=48))
        cloud.orient_normals_consistent_tangent_plane(20)
        mesh = o3d.geometry.TriangleMesh.create_from_point_cloud_ball_pivoting(
            cloud,o3d.utility.DoubleVector([.024,.036,.046,.062]))
    mesh.remove_duplicated_triangles()
    mesh.remove_degenerate_triangles()
    mesh.remove_unreferenced_vertices()
    vertices = np.asarray(mesh.vertices)
    d, ind = cKDTree(np.asarray(cloud.points)).query(vertices,k=3)
    weights = 1 / (d + .003)**2
    colors = (np.asarray(cloud.colors)[ind]*weights[:,:,None]).sum(1)/weights.sum(1)[:,None]
    mesh.vertex_colors = o3d.utility.Vector3dVector(colors)
    mesh.compute_vertex_normals()
    return mesh, {'input_points':count, 'sampled_points':len(cloud.points),
                  'vertices':len(mesh.vertices),'triangles':len(mesh.triangles),
                  'method':'screened_poisson_rgb' if canonical else 'ball_pivot_rgb_1.455m_cutaway'}


def main(output):
    dest=output/'04_blender/meshes'
    dest.mkdir(parents=True)
    paths={'room':output/'01_spatiallm/room_original.ply'}
    paths.update({name:output/'03_gala/canonical'/f'{name}.ply' for name in ('single_chair','shark','dog')})
    report={}
    for name, path in paths.items():
        mesh, meta=source_mesh(path, name!='room')
        if not len(mesh.triangles) or not o3d.io.write_triangle_mesh(str(dest/f'{name}.ply'),mesh):
            raise RuntimeError('Failed to export mesh: '+name)
        report[name]={'source':str(path),**meta}
        print(name,meta,flush=True)
    (dest/'mesh_summary.json').write_text(json.dumps(report,indent=2)+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    main(parser.parse_args().output.resolve())
