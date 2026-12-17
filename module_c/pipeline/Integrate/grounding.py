"""Parse a placement command and resolve its reference against a saved SpatialLM layout."""
from ast import Call, Constant, literal_eval, parse as parse_python, walk
from hashlib import file_digest
import json
from pathlib import Path
import re

import numpy as np

from Integrate.portable import SPATIALLM, read

RELATIONS = {'next_to', 'on', 'under', 'within'}
SELECTORS = {'near_window', 'near_door'}
FIELDS = {'asset', 'reference', 'relation', 'selector'}


def save(p, obj):
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def detector_categories():
    tree = parse_python((SPATIALLM / 'inference.py').read_text(encoding='utf-8'))
    for node in walk(tree):
        if isinstance(node, Call) and any(isinstance(arg, Constant) and arg.value == '--category' for arg in node.args):
            return set(literal_eval(next(item.value for item in node.keywords if item.arg == 'choices')))
    raise RuntimeError('SpatialLM category vocabulary not found')


def parse_json(text):
    text = text.strip()
    if text.startswith('```'):
        text = re.sub(r'^\x60\x60\x60(?:json)?\s*', '', text, flags=re.I)
        text = re.sub(r'\s*\x60\x60\x60$', '', text)
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError('Expected one JSON object or array') from e


def validate_parse(text, assets, categories):
    obj = parse_json(text)
    actions = obj if isinstance(obj, list) else [obj]
    if not 1 <= len(actions) <= 4:
        raise ValueError('Expected between one and four placements')
    result = []
    for action in actions:
        if not isinstance(action, dict) or set(action) != FIELDS:
            raise ValueError('Required keys: asset, reference, relation, selector')
        a, ref, rel, sel = (action[k] for k in ('asset', 'reference', 'relation', 'selector'))
        if not isinstance(a, str) or a.removesuffix('.ply') not in assets:
            raise ValueError('Named asset is unavailable')
        if not isinstance(ref, str) or ref not in categories:
            raise ValueError('Reference class is outside the supported vocabulary')
        if not isinstance(rel, str) or rel not in RELATIONS:
            raise ValueError('Unknown relation')
        if not (sel is None or type(sel) is int or isinstance(sel, str) and sel in SELECTORS):
            raise ValueError('Unsupported reference selector')
        result.append(dict(asset=a.removesuffix('.ply'), reference=ref, relation=rel, selector=sel))
    return result


# What follows a reference, not the asset to place: 椅子旁邊, 白色床上, 書桌的底下.
LOCATIVE = re.compile(r'\s*的?\s*(?:旁|上|下|底|裡|裏|里|附近|邊)')


def mentions(instruction, aliases):
    """{asset: (start, end)} of the assets an instruction asks to place. The longest label wins
    where several overlap: 辦公椅 is the office chair, not also the single chair (椅)."""
    spans = []
    for key, labels in aliases.items():
        for label in labels:
            pattern = re.escape(label)
            if label.isascii():
                pattern = r'(?<![\w.-])' + pattern + r'(?![\w.-])'
            spans += [(m.start(), m.end(), key) for m in re.finditer(pattern, instruction, flags=re.I | re.ASCII)]
    found = {}
    for a, b, key in sorted(spans):
        inside_longer = any(c <= a and b <= d and d - c > b - a for c, d, _ in spans)
        if not inside_longer and not LOCATIVE.match(instruction, b):
            found.setdefault(key, (a, b))
    return found


def interpret(llm, instruction, assets, categories, logs, out):
    names = read(Path(__file__).with_name('asset_names.json'))
    builtin = set(names)
    # Custom asset folders may carry their own asset_names.json (Chinese aliases).
    for folder in {Path(path).parent for path in assets.values()} if isinstance(assets, dict) else ():
        if (folder / 'asset_names.json').is_file():
            names.update(read(folder / 'asset_names.json'))
    aliases = {a: names.get(a, [a, a + '.ply']) for a in assets}
    mentioned = mentions(instruction, aliases)
    if not mentioned:
        return None
    # Users name their own furniture freely and the model translates names it doesn't know
    # (紅色沙發 -> red_sofa), so it reads a code in their place.
    text, codes = instruction, {}
    for i, (key, (start, end)) in enumerate(sorted(mentioned.items(), key=lambda m: m[1], reverse=True), 1):
        own = key not in builtin
        codes[f'item_{i}' if own else key] = key
        if own:
            text = f'{text[:start]} item_{i} {text[end:]}'
    labels = {code: [code] if code != key else aliases[key] for code, key in codes.items()}
    prompt = (
        'Convert the request into structured JSON. Return only JSON, with one object per asset. '
        'For multiple assets use an array. Use null for selector unless there is a window, door or explicit reference ID. '
        'Being on the floor is a support condition, not a selector. Example:\n'
        'Input: 把單椅放到沙發旁邊的地上\n'
        'Output: {"asset":"single_chair","reference":"sofa","relation":"next_to","selector":null}\n'
        'Input: 把狗放到靠窗的餐桌上\n'
        'Output: {"asset":"dog","reference":"dining_table","relation":"on","selector":"near_window"}\n'
        'Input: 把鯊魚放在書桌底下\n'
        'Output: {"asset":"shark","reference":"desk","relation":"under","selector":null}\n'
        'Reference codes: 床 bed, 地毯 carpet, 桌子 desk, 書桌 desk, 餐桌 dining_table, 沙發 sofa, '
        '椅子 chair, 書櫃 bookcase, 衣櫃 wardrobe, 床頭櫃 nightstand. '
        'Relations: 旁邊 next_to, 上面 on, 底下 under, 裡面 within. '
        'Selectors: 靠窗 near_window, 靠門 near_door, numeric reference ID or null.\n'
        + 'Asset aliases: ' + json.dumps(labels, ensure_ascii=False)
        + '\nInput: ' + text.strip()
    )
    error = ''
    for attempt in (1, 2):
        retry = f'\nCorrect the previous format error: {error}.' if error else ''
        generated = llm.generate(prompt + retry + '\nOutput:')
        entry = {'stage': 'semantics', 'attempt': attempt, **generated}
        try:
            if parse_json(generated['output_text']) == {'unsupported': True}:
                entry['error'] = 'Model marked asset or instruction as unsupported'
                raise ValueError('The named asset may be listed under a Chinese alias')
            actions = validate_parse(generated['output_text'], codes, categories)
            actions = [{**action, 'asset': codes[action['asset']]} for action in actions]
        except ValueError as exc:
            error = str(exc)
            entry['error'] = error
        else:
            entry['actions'] = actions
        logs.append(entry)
        save(out / 'inferences.json', logs)
        if 'actions' in entry:
            return actions
    return None


def inventory(cache):
    converted = cache / '02_converted'
    world = read(converted / 'scene_world.json')
    info = read(converted / 'spatiallm_metadata.json')
    by_id = {item['id']: dict(item, provenance='spatiallm') for item in world['existing_objects']}
    supplement = converted / 'scene_with_manual_desk.json'
    if supplement.is_file():
        offset = np.asarray(info['world_to_scene_translation'])
        for obj in read(supplement)['existing_objects']:
            if obj['id'] not in by_id:
                by_id[obj['id']] = dict(obj, center=(np.asarray(obj['center']) - offset).tolist(),
                                        provenance='manual_annotation_from_cached_scene')
    return world, info, by_id


def resolve(action, by_id, meta):
    candidates = [obj for obj in by_id.values() if obj['category'] == action['reference']]
    selector = action['selector']
    if type(selector) is int:
        match = [obj for obj in candidates if obj['id'] == selector]
        return ('resolved', match[0], candidates) if len(match) == 1 else ('reference_id_not_found', None, candidates)
    if not candidates:
        return 'reference_not_found', None, []
    if selector in SELECTORS:
        marks = meta['windows' if selector == 'near_window' else 'doors']
        if not marks:
            return 'selector_landmark_not_found', None, candidates
        def dist(obj):
            xy = np.asarray(obj['center'][:2])
            return min(float(np.linalg.norm(xy - [mark['position_x'], mark['position_y']])) for mark in marks)
        ordered = sorted((dist(obj), obj['id'], obj) for obj in candidates)
        if len(ordered) > 1 and ordered[1][0] - ordered[0][0] < .15:
            return 'ambiguous_reference', None, candidates
        return 'resolved', ordered[0][2], candidates
    if len(candidates) != 1:
        return 'ambiguous_reference', None, candidates
    return 'resolved', candidates[0], candidates


def file_hash(path):
    with Path(path).open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()
