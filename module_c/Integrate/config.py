"""Numerical policy for conversion from world metres into GALA coordinates."""
from dataclasses import dataclass, field

from Integrate.portable import SPATIALLM


@dataclass(frozen=True)
class Thresholds:
    wall_snap: float = .08
    wall_level_tolerance: float = .10
    height_spread: float = .30
    max_coordinate: float = 200.
    max_room_height: float = 15.
    min_object_points: int = 30
    min_floor_points: int = 100
    crop_margin: float = .01
    floor_band: float = .06
    floor_normal_z: float = .85
    normal_radius: float = .10
    normal_neighbors: int = 30


@dataclass(frozen=True)
class Config:
    spatiallm_repo: str = str(SPATIALLM)
    scene_origin: str = 'gala_nonnegative_xy'
    thresholds: Thresholds = field(default_factory=Thresholds)
