"""Run the official XPBD solver on five locally reconstructed collision assets."""
import argparse
from hashlib import sha256
import shutil
import os
from pathlib import Path
import sys

import numpy as np
import open3d as o3d

from Integrate.portable import GALA, dump, read


def mesh_hashes(catalog):
    return {path.relative_to(catalog): sha256(path.read_bytes()).hexdigest()
            for path in catalog.rglob('raw_model.obj')}


def localize(mesh):
    bounds = mesh.get_axis_aligned_bounding_box()
    center = bounds.get_center()
    size = bounds.get_extent()
    return mesh.translate(-center), center.tolist(), size.tolist()


def export_asset(root, name, mesh, faces):
    mesh = mesh.simplify_quadric_decimation(faces)
    mesh.remove_unreferenced_vertices()
    source_root=root/'3D-FRONT/3D-FUTURE-model'/name
    source_root.mkdir(parents=True)
    # GALA's asset loader converts catalog Y-up meshes to room Z-up.
    matrix=np.array([[1.,0.,0.],[0.,0.,1.],[0.,-1.,0.]])
    mesh.rotate(matrix,center=(0,0,0))
    if not o3d.io.write_triangle_mesh(str(source_root/'raw_model.obj'),mesh,write_vertex_normals=False):
        raise RuntimeError(f'OBJ export failed for {name}')


def run(output, reuse=None):
    stage=output/'05_xpbd'
    stage.mkdir()
    assets=stage/'catalog'
    os.environ['DATASETS_ROOT']=str(assets)
    sys.path[:0]=[str(GALA/'scripts/physics_repair'),str(GALA/'scripts'),str(GALA)]
    from utils import convex_decomposition
    convex_decomposition.CACHE_DIR = stage/'vhacd_cache'
    from solve_layout import solve_layout

    mdl=read(output/'03_gala/summary.json')
    baked=read(output/'04_blender/baked_world_poses.json')
    src=output/'04_blender/meshes'
    room=o3d.io.read_triangle_mesh(str(src/'room.ply'))
    fixtures=[]
    # The two fixtures are the measured desk and bed regions, including their bases.
    # IDs are those supplied to GALA during this scan-specific run.
    converted = read(output/'02_converted/scene_with_manual_desk.json')
    desk_id = next(o['id'] for o in converted['existing_objects']
                   if o['short_desc'] == mdl['desk_world']['short_desc'])
    bed_id = mdl['bed_id']
    for name,oid,lo,hi in (
        ('desk',desk_id,[-.32,1.76,.003],[.375,3.06,1.22]),
        ('bed',bed_id,[-2.65,-.39,.003],[-1.50,1.79,.99]),
    ):
        region=o3d.geometry.AxisAlignedBoundingBox(min_bound=np.array(lo),max_bound=np.array(hi))
        mesh,center,size=localize(room.crop(region))
        export_asset(assets,name,mesh,7500)
        fixtures.append({'id':oid,'jid':name,'category':name,'short_desc':name,
                         'center':center,'size':size,'rotation':[0.,0.,0.]})

    dynamic=[]
    for item in mdl['objects']:
        obj=item['object']
        name=obj['category']
        m,_,_=localize(o3d.io.read_triangle_mesh(str(src/f'{name}.ply')))
        export_asset(assets,name,m,4500)
        relation={'type':'under','target_id':desk_id} if name=='single_chair' else {'type':'on','target_id':bed_id}
        dynamic.append({**obj,**baked[str(obj['id'])],'jid':name,'expected_relations':{'relative_relations':[relation]}})
    if reuse:
        previous = reuse/'05_xpbd'
        hashes = mesh_hashes(assets)
        if len(hashes) == 5 and hashes == mesh_hashes(previous/'catalog'):
            shutil.copytree(previous/'vhacd_cache', stage/'vhacd_cache')
            print('Reusing five VHACD hulls after SHA-256 verification', flush=True)
        else:
            print('Collision meshes changed, recomputing VHACD', flush=True)
    path=stage/'layout_baked.json'
    dump(path,{'scene_id':'real_room_scan_xpbd','boundary':mdl['boundary_world'],'objects':fixtures+dynamic})
    solved=stage/'layout_xpbd.json'
    solve_layout(str(path),str(solved),max_xy_displacement=.18,max_z_adjustment=.50,iters=40)
    out=read(solved)['objects']
    after={o['id']:o for o in out}
    delta={o['category']:(np.array(after[o['id']]['center'])-o['center']).tolist() for o in fixtures+dynamic}
    dump(stage/'summary.json',{'mode':'official XPBD solver with local scanned asset proxies for the desk and bed',
                                'center_delta_m':delta,
                                'objects':[{**item,'pose_world':{k:after[item['object']['id']][k] for k in ('center','rotation')}}
                                           for item in mdl['objects']]})
    print(delta,flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('output',type=Path)
    p.add_argument('--reuse-from', type=Path)
    args = p.parse_args()
    run(args.output.resolve(), args.reuse_from.resolve() if args.reuse_from else None)
