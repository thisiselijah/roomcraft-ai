"""Plot the RGB side projection of the seat and the scanned opening, using the saved result."""
import argparse
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import open3d as o3d


def main(output):
    from Integrate.portable import CASE, read
    from plyfile import PlyData
    report = read(output / '06_final/summary.json')
    result = next(item for item in report['objects'] if item['object']['category'] == 'single_chair')
    center = result['pose_world']['center']
    room = o3d.io.read_point_cloud(str(output / '01_spatiallm/room_original.ply'))
    chair = o3d.io.read_point_cloud(str(output / '06_final/single_chair_world.ply'))
    xyz = np.asarray(room.points)
    colors = np.asarray(room.colors)
    rim = read(CASE / 'geometry.json')['desk_measurements']['desk_front_x_m']
    room_vertices = PlyData.read(output / '01_spatiallm/room_original.ply')['vertex'].data
    room_mask = (room_vertices['inferred'] == 0) & (np.abs(xyz[:, 1]-center[1]) < .255) & (xyz[:, 0] >= rim-.025) & (xyz[:, 0] < .39) & (xyz[:, 2] < 1.23)
    selected = xyz[room_mask]
    chair_xyz = np.asarray(chair.points)
    chair_colors = np.asarray(chair.colors)
    fig, ax = plt.subplots(figsize=(10, 8.4), layout='constrained')
    fig.patch.set_facecolor('#f6f6f5')
    ax.set_facecolor('#f6f6f5')
    ax.scatter(selected[:, 0], selected[:, 2], c=colors[room_mask], s=13, marker='s', alpha=.52, linewidths=0, rasterized=True)
    ax.axvline(rim, color='#7a428f', linestyle='--', linewidth=1, alpha=.85)
    shaded_chair = chair_colors * .96 - .055
    order = np.argsort(chair_xyz[:,1])[::-1]
    ax.scatter(chair_xyz[order,0], chair_xyz[order,2], c=np.clip(shaded_chair[order],0,1),
               s=5, linewidths=0, rasterized=True, zorder=3)
    depth = result['assessment']['insertion_depth_m']
    tail, head = rim, rim+depth
    ax.annotate('', xy=(head,.535), xytext=(tail,.535),
                arrowprops={'arrowstyle':'<->','color':'#006a92','lw':2,'shrinkA':0,'shrinkB':0})
    ax.plot([head,head],[.49,.535],linestyle=':',color='#006a92',linewidth=1.1)
    ax.text((tail+head)/2,.553,f'{depth*100:.1f} cm seat inset',ha='center',va='bottom',
            fontsize=13,color='#006081',backgroundcolor='#f6f6f5')
    ax.text(rim+.018,1.19,'Desk front',color='#633676',fontsize=12,va='top')
    ax.axhline(0,color='#777777',linewidth=.7)
    ax.set(xlim=(min(chair_xyz[:,0].min()-.085,-.69),.4),ylim=(-.055,1.23),xlabel='Room X (m)',ylabel='Height (m)')
    ax.set_title('Chair tucked into the desk opening',loc='left',fontsize=19,pad=17)
    ax.set_aspect('equal')
    ax.grid(alpha=.15)
    fig.savefig(output / '06_final' / 'desk_side_section.png',dpi=175)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    main(parser.parse_args().output)
