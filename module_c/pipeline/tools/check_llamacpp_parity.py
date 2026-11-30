"""Replay recorded MiniCPM5 prompts through llama.cpp and compare with the BF16 run.

    .venv/bin/python pipeline/tools/check_llamacpp_parity.py [inferences.json ...]

Defaults to the recorded BF16 runs in tools/fixtures/. For each
model call it checks that llama-server renders the exact same prompt, then
reports whether the output (or the chosen option) matches the recording.
"""
import json
import sys
from pathlib import Path

PIPELINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPELINE))

from Integrate.llm_llamacpp import LlamaCppMiniCPM  # noqa: E402


def main(paths):
    llm = LlamaCppMiniCPM()
    print(f"llama-server {llm.url} model={llm.info['model_path']}\n")
    files = [Path(p) for p in paths] or sorted((PIPELINE / 'tools/fixtures').glob('*.json'))
    rows = []
    for path in files:
        for i, entry in enumerate(json.loads(path.read_text(encoding='utf-8'))):
            messages = entry.get('input_messages')
            if not messages:
                continue
            prompt = messages[-1]['content']
            choices = range(1, len(entry['candidates']) + 1) if entry.get('mode') == 'geometry_candidates' else None
            got = llm.generate(prompt, choices=choices)
            same_prompt = got['rendered_input'] == entry['rendered_input']
            if choices:
                expected, actual = entry.get('choice'), got['choice']
            else:
                expected, actual = entry['output_text'].strip(), got['output_text'].strip()
            rows.append((path.stem, i, entry.get('stage'), same_prompt, expected == actual,
                         expected, actual, got['inference_seconds']))
    for name, i, stage, same_prompt, same, expected, actual, secs in rows:
        mark = 'same' if same else 'DIFF'
        print(f"{name} #{i} {stage:<10} prompt={'ok' if same_prompt else 'DIFF'} output={mark} ({secs:.2f}s)")
        if not same:
            print(f"    recorded: {expected!r}\n    llama.cpp: {actual!r}")
    prompts = sum(r[3] for r in rows)
    outputs = sum(r[4] for r in rows)
    print(f"\nprompts identical: {prompts}/{len(rows)}, outputs identical: {outputs}/{len(rows)}")
    return 0 if prompts == len(rows) else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
