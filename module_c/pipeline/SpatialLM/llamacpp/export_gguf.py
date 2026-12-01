"""Export SpatialLM's language model (Qwen2.5-0.5B) to GGUF for llama.cpp.

SpatialLM = Sonata point encoder + projector + a plain Qwen2 causal LM; its
<|point_start|>/<|point_pad|>/<|point_end|> tokens are Qwen's vision tokens,
renamed. Only the LM goes to llama.cpp: its tensors are written as a Qwen2
checkpoint, then converted by llama.cpp's convert_hf_to_gguf.py. The encoder
and projector stay in PyTorch (see backend.py).

    .venv-spatiallm/bin/python pipeline/SpatialLM/llamacpp/export_gguf.py \\
        --llama-cpp runtime/llama.cpp-src            # Q8_0 (default; backend.py uses it)

Needs a llama.cpp source tree (convert_hf_to_gguf.py and gguf-py), ideally the
same release as the libllama used for inference.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # module_c/
TOKENIZER_FILES = ["tokenizer.json", "tokenizer_config.json", "vocab.json", "merges.txt",
                   "added_tokens.json", "special_tokens_map.json", "generation_config.json"]


def export_qwen2(model_dir: Path, target: Path) -> None:
    from safetensors import safe_open
    from safetensors.torch import save_file

    config = json.loads((model_dir / "config.json").read_text())
    for key in ("point_backbone", "point_config", "projector", "point_start_token_id",
                "point_end_token_id", "point_token_id"):
        config.pop(key, None)
    config.update(architectures=["Qwen2ForCausalLM"], model_type="qwen2")
    target.mkdir(parents=True, exist_ok=True)
    (target / "config.json").write_text(json.dumps(config, indent=2))
    with safe_open(str(model_dir / "model.safetensors"), "pt") as f:
        tensors = {k: f.get_tensor(k) for k in f.keys() if k.startswith(("model.", "lm_head."))}
    save_file(tensors, str(target / "model.safetensors"), metadata={"format": "pt"})
    for name in TOKENIZER_FILES:
        if (model_dir / name).is_file():
            shutil.copy2(model_dir / name, target / name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", type=Path, default=ROOT / "models/spatiallm")
    parser.add_argument("--llama-cpp", type=Path, default=ROOT / "runtime/llama.cpp-src")
    parser.add_argument("--outtype", default="q8_0", choices=["f32", "f16", "bf16", "q8_0"],
                        help="q8_0 (default): ~1.7x faster generation than f16 on Apple GPUs, near lossless")
    parser.add_argument("--output", type=Path, help="GGUF path (default: models/spatiallm-gguf/...)")
    args = parser.parse_args()

    convert = args.llama_cpp / "convert_hf_to_gguf.py"
    if not convert.is_file():
        sys.exit(f"{convert} not found: unpack a llama.cpp source release there")
    output = args.output or ROOT / f"models/spatiallm-gguf/SpatialLM1.1-Qwen-0.5B-{args.outtype.upper()}.gguf"
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="spatiallm_qwen2_") as tmp:
        export_qwen2(args.model, Path(tmp))
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [
            str(args.llama_cpp / "gguf-py"), os.environ.get("PYTHONPATH")])))
        subprocess.run([sys.executable, str(convert), tmp, "--outtype", args.outtype, "--outfile", str(output)],
                       check=True, env=env)
    print(f"wrote {output}")


if __name__ == "__main__":
    main()
