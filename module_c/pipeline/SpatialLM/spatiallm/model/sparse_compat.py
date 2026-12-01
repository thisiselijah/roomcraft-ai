"""Pure-PyTorch stand-ins for the spconv / torch_scatter pieces Sonata uses.

Sonata (sonata_encoder.py) needs three things outside plain PyTorch:
  - spconv.SparseConvTensor: features + integer voxel indices,
  - spconv.SubMConv3d (3×3×3 submanifold convolution, the blocks' positional
    encoding): each active voxel sums W[offset] @ x[neighbor] over the 27
    neighbor offsets that are active,
  - torch_scatter.segment_csr (grid pooling).
Those are CUDA builds. Here the convolution is a precomputed neighbor table
(sorted voxel keys + searchsorted) followed by 27 gathers and matmuls, and the
pooling is Tensor.scatter_reduce, so the encoder runs on CPU or Apple MPS.
sonata_encoder.py falls back to this module when spconv / torch_scatter are
not installed; with them (CUDA) nothing changes.

Weights load unchanged: SubMConv3d.weight keeps spconv 2.x's layout,
(out_channels, k, k, k, in_channels), kernel index (a, b, c) meaning the
neighbor at voxel offset (a - 1, b - 1, c - 1) (cross-correlation, as spconv).
"""

from itertools import product
from types import SimpleNamespace

import torch
import torch.nn as nn


class SparseConvTensor:
    def __init__(self, features, indices, spatial_shape, batch_size):
        self.features = features
        self.indices = indices  # (N, 4) int: batch, x, y, z
        self.spatial_shape = spatial_shape
        self.batch_size = batch_size
        # Neighbor tables by indice_key, shared by the blocks of a stage.
        self.indice_dict = {}

    def replace_feature(self, features):
        out = SparseConvTensor(features, self.indices, self.spatial_shape, self.batch_size)
        out.indice_dict = self.indice_dict
        return out


@torch.no_grad()
def neighbor_table(indices: torch.Tensor, kernel_size: int) -> torch.Tensor:
    """(N, k³) row of each voxel's neighbor at every kernel offset, N if inactive."""
    n = indices.shape[0]
    batch = indices[:, 0].long()
    coord = indices[:, 1:].long()
    radius = kernel_size // 2
    # Unique int64 key per (batch, voxel), with room for the offsets on each side.
    span = coord.max(0).values + 2 * radius + 1

    def key(c):
        c = c + radius
        return ((batch * span[0] + c[:, 0]) * span[1] + c[:, 1]) * span[2] + c[:, 2]

    keys, order = torch.sort(key(coord))
    table = torch.empty(n, kernel_size**3, dtype=torch.long, device=indices.device)
    for k, offset in enumerate(product(range(-radius, radius + 1), repeat=3)):
        wanted = key(coord + torch.tensor(offset, device=indices.device))
        pos = torch.searchsorted(keys, wanted).clamp_(max=n - 1)
        table[:, k] = torch.where(keys[pos] == wanted, order[pos], n)
    return table


class SubMConv3d(nn.Module):
    def __init__(self, in_channels, out_channels, kernel_size=3, bias=True, indice_key=None):
        super().__init__()
        self.kernel_size = kernel_size
        self.indice_key = indice_key
        self.weight = nn.Parameter(
            torch.empty(out_channels, kernel_size, kernel_size, kernel_size, in_channels)
        )
        self.bias = nn.Parameter(torch.zeros(out_channels)) if bias else None
        nn.init.kaiming_uniform_(self.weight.view(out_channels, -1), a=5**0.5)

    def forward(self, x: SparseConvTensor) -> SparseConvTensor:
        table = x.indice_dict.get(self.indice_key) if self.indice_key else None
        if table is None:
            table = neighbor_table(x.indices, self.kernel_size)
            if self.indice_key:
                x.indice_dict[self.indice_key] = table
        feat = x.features
        # A zero row at index N stands for missing neighbors.
        padded = torch.cat([feat, feat.new_zeros(1, feat.shape[1])])
        weight = self.weight.reshape(self.weight.shape[0], -1, self.weight.shape[-1]).to(feat.dtype)
        out = feat.new_zeros(feat.shape[0], weight.shape[0])
        for k in range(weight.shape[1]):
            out += padded[table[:, k]] @ weight[:, k].T
        if self.bias is not None:
            out += self.bias.to(feat.dtype)
        return x.replace_feature(out)


def is_spconv_module(module) -> bool:
    return isinstance(module, SubMConv3d)


# spconv.pytorch exposes this as spconv.modules.is_spconv_module.
modules = SimpleNamespace(is_spconv_module=is_spconv_module)

_REDUCE = {"sum": "sum", "mean": "mean", "max": "amax", "min": "amin"}


def segment_csr(src: torch.Tensor, indptr: torch.Tensor, reduce: str = "sum") -> torch.Tensor:
    """torch_scatter.segment_csr: reduce rows [indptr[i], indptr[i+1]) of src."""
    counts = torch.diff(indptr)
    segment = torch.repeat_interleave(torch.arange(len(counts), device=src.device), counts)
    index = segment.view(-1, *([1] * (src.dim() - 1))).expand_as(src)
    out = src.new_zeros((len(counts),) + tuple(src.shape[1:]))
    return out.scatter_reduce(0, index, src, reduce=_REDUCE[reduce], include_self=False)
