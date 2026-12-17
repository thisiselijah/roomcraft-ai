"""Conversation through llama.cpp's llama-server, with any chat model: answers fit a JSON schema."""
import json
import urllib.request


def chat_json(url, messages, schema, timeout=30):
    # `model` is the preset's name in scripts/dev.sh; a server with one model ignores it.
    body = {'model': 'chat', 'messages': messages, 'temperature': .4, 'max_tokens': 260, 'cache_prompt': True,
            'chat_template_kwargs': {'enable_thinking': False},
            'response_format': {'type': 'json_schema', 'json_schema': {'name': 'reading', 'schema': schema}}}
    request = urllib.request.Request(f'{url}/v1/chat/completions', json.dumps(body).encode(),
                                     {'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())['choices'][0]['message']['content']
