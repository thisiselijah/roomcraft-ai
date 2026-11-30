"""MiniCPM5 through llama.cpp's llama-server (GGUF), as a drop-in for run_placement.MiniCPM.

Runs anywhere llama.cpp does (Apple Silicon via Metal, CPU, CUDA), so `live`
no longer needs a BF16 CUDA GPU for the language model. Start the server with
`module_c/setup/start_llama_server.sh`, then run `pipeline/run.py live --llm llamacpp`.

Decoding matches the transformers backend: the same system message and chat
template (thinking disabled), greedy decoding, at most 110 new tokens, and for
`choices` a grammar that only admits one of the options.

Differences to expect: GGUF weights are quantized (Q8_0 by default), so
outputs can differ slightly from the BF16 run, and `option_choice_scores`
holds log-probabilities (`option_score_kind: "logprob"`) rather than raw
logits.
"""
import json
import os
import time
import urllib.error
import urllib.request

SYSTEM = 'You generate placements for a room geometry verifier. Follow the requested output format exactly.'
MAX_NEW_TOKENS = 110
DEFAULT_URL = 'http://127.0.0.1:8090'


class LlamaCppError(RuntimeError):
    pass


class LlamaCppMiniCPM:
    def __init__(self, url=None, timeout=300):
        self.url = (url or os.getenv('LLAMA_SERVER_URL') or DEFAULT_URL).rstrip('/')
        self.timeout = timeout
        start = time.perf_counter()
        health = self._request('GET', '/health')
        if health.get('status') != 'ok':
            raise LlamaCppError(f'llama-server at {self.url} is not ready: {health}')
        props = self._request('GET', '/props')
        settings = props.get('default_generation_settings', {})
        # The thinking switch lives in the chat template; check it renders the
        # empty think block the prompts were written for.
        probe = self._render([{'role': 'user', 'content': 'ping'}])
        if '<think>\n\n</think>' not in probe:
            raise LlamaCppError('The served chat template does not support enable_thinking=false; '
                                'start llama-server with --jinja and a MiniCPM5 GGUF.')
        self.info = {'checkpoint': 'openbmb/MiniCPM5-2B-GGUF', 'backend': 'llama.cpp',
                     'server': self.url, 'model_path': props.get('model_path'),
                     'build': props.get('build_info'), 'n_ctx': settings.get('n_ctx'),
                     'model_class': 'LlamaForCausalLM (GGUF)', 'quantized': True, 'thinking': False,
                     'connect_seconds': time.perf_counter() - start}

    def _request(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as res:
                return json.loads(res.read())
        except urllib.error.HTTPError as exc:
            raise LlamaCppError(f'llama-server {path} failed: {exc.code} {exc.read()[:500]!r}') from exc
        except urllib.error.URLError as exc:
            raise LlamaCppError(f'Cannot reach llama-server at {self.url} ({exc.reason}). '
                                'Start it with module_c/setup/start_llama_server.sh or set LLAMA_SERVER_URL.') from exc

    def _render(self, messages):
        out = self._request('POST', '/apply-template', {
            'messages': messages, 'add_generation_prompt': True,
            'chat_template_kwargs': {'enable_thinking': False}})
        return out['prompt']

    def generate(self, prompt, choices=None):
        messages = [{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': prompt}]
        rendered = self._render(messages)
        assert '<think>\n\n</think>' in rendered
        body = {'prompt': rendered, 'n_predict': MAX_NEW_TOKENS, 'temperature': 0, 'top_k': 1,
                'seed': 0, 'cache_prompt': True, 'return_tokens': True}
        options = None
        if choices:
            options = {str(c): c for c in choices}
            body.update(grammar='root ::= ' + ' | '.join(json.dumps(o) for o in options),
                        n_predict=max(len(o) for o in options) + 1, n_probs=len(options) + 5)
        start = time.perf_counter()
        out = self._request('POST', '/completion', body)
        text = out.get('content', '')
        scores = None
        if options:
            # Log-probabilities of the options at the first generated token.
            first = (out.get('completion_probabilities') or [{}])[0]
            top = first.get('top_logprobs') or first.get('probs') or []
            scores = {t.get('token', t.get('tok_str')).strip(): t.get('logprob', t.get('prob'))
                      for t in top if (t.get('token') or t.get('tok_str') or '').strip() in options} or None
        timings = out.get('timings', {})
        return {'input_messages': messages, 'rendered_input': rendered,
                'input_tokens': out.get('tokens_evaluated', timings.get('prompt_n')),
                'raw_output': text, 'output_text': text.strip() if options else text,
                'output_token_ids': out.get('tokens'), 'allowed_option_token_ids': None,
                'option_choice_scores': scores, 'option_score_kind': 'logprob' if options else None,
                'choice': options.get(text.strip()) if options else None,
                'max_new_tokens': body['n_predict'], 'do_sample': False, 'backend': 'llama.cpp',
                'stop_type': out.get('stop_type'), 'timings': timings,
                'inference_seconds': time.perf_counter() - start}
