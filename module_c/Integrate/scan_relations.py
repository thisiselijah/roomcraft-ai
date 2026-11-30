"""Scan-specific desk-clearance and mattress-contact measurements."""
import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation


def relation_metrics(category, placed, pose, original_points, observed, ref_measure):
    rotation = Rotation.from_euler('xyz',pose['rotation'],degrees=True)
    tilt = float(np.rad2deg(np.arccos(np.clip(rotation.as_matrix()[2,2],-1.,1.))))
    if category=='single_chair':
        local = rotation.inv().apply(placed-np.asarray(pose['center']))
        seat = (local[:,0] > -.115) & (local[:,2] >= -.015) & (local[:,2] <= .12)
        back = local[:,2]>.15
        rim=ref_measure['desk_front_x_m']
        apron=ref_measure['observed_desk_apron_lower_edge_z_m']
        under = seat & (placed[:,0]>=rim) & (placed[:,0]<.36) & (placed[:,1]>=1.80) & (placed[:,1]<=3.03)
        depth=float(placed[under,0].max()-rim) if under.any() else 0.
        upgap=float(apron-placed[under,2].max()) if under.any() else None
        backgap=float(rim-placed[back,0].max())
        front=rotation.apply([1.,0.,0.])
        facing=float(np.rad2deg(np.arccos(np.clip(front[0],-1.,1.))))
        obstacles=original_points[(original_points[:,2]>.075)&(original_points[:,2]<1.1)]
        min_gap=float(cKDTree(obstacles).query(placed)[0].min())
        passed=(depth>=.09 and backgap>=.025 and upgap is not None and upgap>=.035 and facing<=15 and tilt<=10 and min_gap>=.015)
        return {'kind':'seat_under_desk','pass':bool(passed),'insertion_depth_m':depth,'backrest_gap_m':backgap,
                'seat_vertical_gap_m':upgap,'nearest_room_obstacle_m':min_gap,'facing_error_deg':facing,'tilt_deg':tilt}
    xy=placed[:,:2]
    lo=np.asarray([-2.61,-.26])
    hi=np.asarray([-1.58,1.72])
    inside=((xy>=lo)&(xy<=hi)).all(1)
    mask=observed & ((original_points >= [-2.61,-.26,.48]) & (original_points <= [-1.58,1.72,.96])).all(1)
    surface=original_points[mask]
    dis, idx=cKDTree(surface[:,:2]).query(xy,k=3)
    known=(dis[:,2]<=.06)&inside
    gap=np.full(len(placed),np.nan)
    gap[known]=placed[known,2]-np.median(surface[idx[known],2],axis=1)
    low=placed[:,2]<=np.quantile(placed[:,2],.10)
    matching=float(((gap[low]>=-.015)&(gap[low]<=.05)).mean())
    deep=float(np.mean(gap<-.02))
    passed=inside.all() and tilt<=10 and matching>=.30 and deep==0 and float(known[low].mean())>=.93
    return {'kind':'on_mattress','pass':bool(passed),'footprint_sample_inside_ratio':float(inside.mean()),
            'contact_ratio':matching,'penetration_ratio':deep,'tilt_deg':tilt,
            'observed_mattress_coverage':float(known[low].mean())}
