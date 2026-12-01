"""SpatialLM with its language model on llama.cpp.

The point encoder (Sonata) and projector run in PyTorch (CUDA, MPS or CPU, see
spatiallm/model/sparse_compat.py); their embeddings are spliced into the prompt
in place of <|point_pad|>, as SpatialLMQwenForCausalLM does, and llama.cpp
(the GGUF from export_gguf.py, on Metal / CUDA) generates the layout.

Generation runs in a separate process, the small program spatiallm_llama.c:
libllama/ggml and the PyTorch side (torch, open3d) each bring an OpenMP
runtime, and they can't share one process. It is compiled on first use against
the libllama found via LLAMA_CPP_PREFIX (default: Homebrew's llama.cpp) and the
ggml headers via GGML_INCLUDE (default: Homebrew's ggml, else <prefix>/include),
into module_c/runtime/.

PointEncoder builds just the encoder and projector from the SpatialLM
checkpoint (the LM's weights are never loaded in PyTorch).
"""

from __future__ import annotations

import json
import os
import shutil
from types import SimpleNamespace
import struct
import subprocess
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]  # module_c/
# Q8_0: about 1.7× F16's generation speed on Apple GPUs, practically lossless.
DEFAULT_GGUF = ROOT / "models/spatiallm-gguf/SpatialLM1.1-Qwen-0.5B-Q8_0.gguf"
PROGRAM = ROOT / "runtime/spatiallm-llama"


def _brew_prefix(formula: str) -> Path | None:
    brew = shutil.which("brew")
    if not brew:
        return None
    run = subprocess.run([brew, "--prefix", formula], capture_output=True, text=True)
    path = Path(run.stdout.strip())
    return path if run.returncode == 0 and path.is_dir() else None


def build_program(force: bool = False) -> Path:
    source = HERE / "spatiallm_llama.c"
    if PROGRAM.is_file() and not force and PROGRAM.stat().st_mtime >= source.stat().st_mtime:
        return PROGRAM
    prefix = Path(os.environ["LLAMA_CPP_PREFIX"]) if "LLAMA_CPP_PREFIX" in os.environ else _brew_prefix("llama.cpp")
    if prefix is None or not (prefix / "include/llama.h").is_file():
        raise RuntimeError("llama.cpp not found: brew install llama.cpp, or set LLAMA_CPP_PREFIX "
                           "(a prefix with include/llama.h and lib/libllama)")
    ggml = Path(os.environ["GGML_INCLUDE"]) if "GGML_INCLUDE" in os.environ else (
        (_brew_prefix("ggml") or prefix) / "include")
    PROGRAM.parent.mkdir(parents=True, exist_ok=True)
    compiler = os.environ.get("CC") or shutil.which("cc") or "cc"
    subprocess.run([compiler, "-O2", str(source), f"-I{prefix / 'include'}", f"-I{ggml}",
                    f"-L{prefix / 'lib'}", "-lllama", f"-Wl,-rpath,{prefix / 'lib'}", "-o", str(PROGRAM)],
                   check=True)
    return PROGRAM


class LlamaCppLM:
    """SpatialLM's Qwen2 LM in llama.cpp: generate from prefix ids + point embeddings + suffix ids."""

    def __init__(self, gguf: Path = DEFAULT_GGUF, verbose: bool = False):
        self.gguf = Path(gguf)
        if not self.gguf.is_file():
            raise FileNotFoundError(f"{gguf} missing: run pipeline/SpatialLM/llamacpp/export_gguf.py")
        self.program = build_program()
        self.verbose = verbose

    def generate(self, prefix: list[int], embeddings: np.ndarray, suffix: list[int], max_new_tokens: int,
                 temperature: float, top_k: int, top_p: float, seed: int) -> list[int]:
        embeddings = np.ascontiguousarray(embeddings, dtype="<f4")
        if embeddings.ndim != 2:
            raise ValueError(f"point embeddings must be (n, n_embd), got {embeddings.shape}")
        seed = seed & 0xFFFFFFFF if seed >= 0 else int.from_bytes(os.urandom(4), "little")
        with tempfile.TemporaryDirectory(prefix="spatiallm_llama_") as tmp:
            source, target = Path(tmp) / "input.bin", Path(tmp) / "output.bin"
            with source.open("wb") as f:
                f.write(struct.pack("<6iIff", len(prefix), len(embeddings), embeddings.shape[1], len(suffix),
                                    max_new_tokens, int(top_k), seed, float(temperature), float(top_p)))
                f.write(np.asarray(prefix, dtype="<i4").tobytes())
                f.write(embeddings.tobytes())
                f.write(np.asarray(suffix, dtype="<i4").tobytes())
            command = [str(self.program), str(self.gguf), str(source), str(target)]
            run = subprocess.run(command + (["--verbose"] if self.verbose else []), capture_output=True, text=True)
            if run.returncode != 0 or not target.is_file():
                raise RuntimeError(f"llama.cpp generation failed: {run.stderr.strip()[-800:]}")
            data = np.frombuffer(target.read_bytes(), dtype="<i4")
        return data[1 : 1 + data[0]].tolist()


class PointEncoder:
    """SpatialLM 1.1's Sonata encoder and projector alone, loaded from its checkpoint;
    forward_point_cloud matches SpatialLMQwenForCausalLM's (Sonata branch)."""

    def __init__(self, model_path: Path, device):
        import torch
        from safetensors import safe_open

        from spatiallm.model.sonata_encoder import Sonata

        raw = json.loads((Path(model_path) / "config.json").read_text())
        if raw.get("point_backbone") != "sonata":
            raise ValueError("the llama.cpp backend supports SpatialLM 1.1 (Sonata) checkpoints")
        self.config = SimpleNamespace(**raw)
        pc = raw["point_config"]
        self.point_backbone = Sonata(
            in_channels=pc["in_channels"], order=pc["order"], stride=pc["stride"],
            enc_depths=pc["enc_depths"], enc_channels=pc["enc_channels"], enc_num_head=pc["enc_num_head"],
            enc_patch_size=pc["enc_patch_size"], mlp_ratio=pc["mlp_ratio"], mask_token=pc["mask_token"],
            enc_mode=pc["enc_mode"], enable_fourier_encode=True, num_bins=pc["num_bins"],
        )
        channels = pc["enc_channels"][-1]
        if raw.get("projector", "linear") == "mlp":
            self.point_proj = torch.nn.Sequential(torch.nn.Linear(channels, channels), torch.nn.GELU(),
                                                  torch.nn.Linear(channels, raw["hidden_size"]))
        else:
            self.point_proj = torch.nn.Linear(channels, raw["hidden_size"])
        with safe_open(str(Path(model_path) / "model.safetensors"), "pt") as f:
            for name, module in (("point_backbone.", self.point_backbone), ("point_proj.", self.point_proj)):
                state = {k[len(name):]: f.get_tensor(k).float() for k in f.keys() if k.startswith(name)}
                module.load_state_dict(state)
        self.point_backbone.to(device).eval()
        self.point_proj.to(device).eval()

    def forward_point_cloud(self, point_cloud, device, dtype):
        import torch

        point_cloud = point_cloud[~torch.isnan(point_cloud).any(dim=1)]
        coords = point_cloud[:, :3].int()
        feats = point_cloud[:, 3:].float()
        encoded = self.point_backbone({
            "coord": feats[:, :3].to(device),
            "grid_coord": coords.to(device),
            "feat": feats.to(device),
            "batch": torch.zeros(coords.shape[0], dtype=torch.long).to(device),
        })
        return self.point_proj(encoded.unsqueeze(0).to(dtype))


def generate_layout(lm: LlamaCppLM, model, point_cloud, tokenizer, prompt_ids: list[int], device,
                    top_k=10, top_p=0.95, temperature=0.6, seed=-1, max_new_tokens=4096) -> str:
    """The layout text for one point cloud: encoder in PyTorch, generation in llama.cpp."""
    import torch

    config = model.config
    start = prompt_ids.index(config.point_start_token_id)
    end = prompt_ids.index(config.point_end_token_id)
    with torch.no_grad():
        features = model.forward_point_cloud(point_cloud[0], device, torch.float32)
    features = features.reshape(-1, features.shape[-1]).float().cpu().numpy()
    tokens = lm.generate(prompt_ids[: start + 1], features, prompt_ids[end:], max_new_tokens,
                         temperature, top_k, top_p, seed)
    return tokenizer.decode(tokens, skip_special_tokens=True)
