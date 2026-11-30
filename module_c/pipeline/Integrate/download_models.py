"""Install pinned official checkpoints in this delivery folder."""
import argparse

from huggingface_hub import snapshot_download
from Integrate.portable import MINICPM_ID, MINICPM_REVISION, ROOT, SPATIALLM_ID, SPATIALLM_REVISION

MODELS = {'minicpm5': (MINICPM_ID, MINICPM_REVISION), 'spatiallm': (SPATIALLM_ID, SPATIALLM_REVISION)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', choices=MODELS)
    target = parser.parse_args().model
    repo, revision = MODELS[target]
    path = snapshot_download(repo, revision=revision, local_dir=ROOT / 'models' / target, max_workers=2,
                             allow_patterns=['*.json', '*.safetensors', '*.jinja', 'merges.txt', 'LICENSE*'])
    print(f'{repo}@{revision} ready at {path}')


if __name__ == '__main__':
    main()
