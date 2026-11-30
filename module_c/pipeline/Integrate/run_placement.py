"""Load the local MiniCPM checkpoint for text commands and pose proposals."""
import json
import os
from pathlib import Path
import re
import time

import numpy as np

from Integrate.portable import MINICPM_ID, MINICPM_REVISION, ROOT


class MiniCPM:
    def __init__(self):
        from importlib.metadata import version
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        self.torch = torch
        if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
            raise RuntimeError('CUDA BF16 is required for this run')
        torch.cuda.reset_peak_memory_stats()
        start = time.perf_counter()
        model_path = Path(os.getenv('MINICPM_MODEL_DIR', ROOT / 'models/minicpm5')).expanduser()
        if not (model_path / 'config.json').is_file():
            raise FileNotFoundError(f'MiniCPM5 missing at {model_path}. Run setup/setup_linux.sh --live or set MINICPM_MODEL_DIR.')
        self.tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
        self.model = AutoModelForCausalLM.from_pretrained(
            model_path, local_files_only=True, dtype=torch.bfloat16, device_map={'': 0})
        torch.cuda.synchronize()
        self.info = {'checkpoint': MINICPM_ID, 'snapshot': str(model_path),
                     'model_class': type(self.model).__name__, 'dtype': str(next(self.model.parameters()).dtype),
                     'quantized': bool(getattr(self.model, 'is_quantized', False)),
                     'load_seconds': time.perf_counter() - start, 'thinking': False,
                     'gpu': torch.cuda.get_device_name(0), 'cuda': torch.version.cuda,
                     'load_peak_allocated_mib': torch.cuda.max_memory_allocated() / 2**20,
                     'dependencies': {n: version(n) for n in ('torch','transformers','accelerate','numpy','scipy','open3d','shapely','plyfile')}}
        marker = model_path / '.cache/huggingface/download/config.json.metadata'
        self.info['revision'] = marker.read_text().splitlines()[0] if marker.is_file() else (
            MINICPM_REVISION if model_path.resolve() == (ROOT / 'models/minicpm5').resolve() else None)

    def generate(self, prompt, choices=None):
        t = self.torch
        messages = [{'role': 'system', 'content': 'You generate placements for a room geometry verifier. Follow the requested output format exactly.'},
                    {'role': 'user', 'content': prompt}]
        kw = dict(add_generation_prompt=True, enable_thinking=False)
        rendered = self.tokenizer.apply_chat_template(messages, tokenize=False, **kw)
        batch = self.tokenizer.apply_chat_template(
            messages, tokenize=True, return_dict=True, return_tensors='pt', return_token_type_ids=False, **kw).to(self.model.device)
        batch.pop('token_type_ids', None)
        assert '<think>\n\n</think>' in rendered
        conf = {'max_new_tokens': 110, 'do_sample': False, 'top_p': None}
        permitted = {}
        if choices:
            for choice in choices:
                token_ids = self.tokenizer.encode(str(choice), add_special_tokens=False)
                if len(token_ids) != 1:
                    raise ValueError(f'Invalid one-token option {choice}: {token_ids}')
                permitted[token_ids[0]] = choice
            conf.update(max_new_tokens=1, prefix_allowed_tokens_fn=lambda _batch, _tokens: list(permitted))
        t.cuda.reset_peak_memory_stats()
        t.cuda.synchronize()
        start = time.perf_counter()
        with t.inference_mode():
            result = self.model.generate(**batch, **conf, return_dict_in_generate=True, output_scores=bool(choices))
        t.cuda.synchronize()
        sequence = result.sequences[0, batch['input_ids'].shape[1]:].tolist()
        scores = ({str(option): float(result.scores[0][0, token].float())
                   for token, option in permitted.items()} if choices else None)
        return {'input_messages': messages, 'rendered_input': rendered, 'input_tokens': int(batch['input_ids'].shape[1]),
                'raw_output': self.tokenizer.decode(sequence, skip_special_tokens=False),
                'output_text': self.tokenizer.decode(sequence, skip_special_tokens=True),
                'output_token_ids': sequence, 'allowed_option_token_ids': permitted or None,
                'option_choice_scores': scores, 'choice': permitted.get(sequence[0]) if sequence else None,
                'max_new_tokens': conf['max_new_tokens'], 'do_sample': False,
                'inference_seconds': time.perf_counter() - start,
                'gpu_peak_allocated_mib': t.cuda.max_memory_allocated() / 2**20,
                'gpu_peak_reserved_mib': t.cuda.max_memory_reserved() / 2**20}


def load_llm(backend='transformers', server=None):
    """The placement language model: local transformers (CUDA BF16) or llama.cpp."""
    if backend == 'llamacpp':
        from Integrate.llm_llamacpp import LlamaCppMiniCPM
        return LlamaCppMiniCPM(server)
    if backend != 'transformers':
        raise ValueError(f'Unknown LLM backend: {backend}')
    return MiniCPM()


def parse(text):
    for match in re.finditer(r'\[[^\[\]]+\]', text):
        try:
            a = json.loads(match.group())
        except json.JSONDecodeError:
            continue
        if len(a) == 6 and all(type(v) in (int, float) and np.isfinite(v) for v in a):
            if max(map(abs, a[:3])) <= 10 and max(map(abs, a[3:])) <= 360:
                return {'center': list(map(float, a[:3])), 'rotation': list(map(float, a[3:]))}
    return None
