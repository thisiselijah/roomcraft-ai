// SpatialLM's language model on llama.cpp, fed the point encoder's embeddings.
//
//   spatiallm-llama MODEL.gguf INPUT.bin OUTPUT.bin [--verbose]
//
// The prompt is prefix tokens (through <|point_start|>), then one embedding per
// point patch (from the PyTorch encoder + projector), then suffix tokens (from
// <|point_end|>): exactly how SpatialLMQwenForCausalLM splices them in place of
// <|point_pad|>. Sampling mirrors transformers' order: temperature, top-k,
// top-p, then a seeded draw (greedy when temperature <= 0).
//
// A separate process on purpose: libllama/ggml and the PyTorch side (open3d,
// torch) each bring their own OpenMP runtime, which can't share one process.
//
// INPUT.bin (little-endian): int32 n_prefix, n_points, n_embd, n_suffix,
// max_new, top_k; uint32 seed; float32 temperature, top_p; int32 prefix[n_prefix];
// float32 embd[n_points * n_embd]; int32 suffix[n_suffix].
// OUTPUT.bin: int32 n, then int32 tokens[n] (EOS not included).
//
// Built by backend.py: cc -O2 spatiallm_llama.c -I<llama.cpp>/include
//   -I<ggml>/include -L<llama.cpp>/lib -lllama -Wl,-rpath,<llama.cpp>/lib -o spatiallm-llama

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "llama.h"

static void quiet(enum ggml_log_level level, const char * text, void * user) {
    (void) level; (void) text; (void) user;
}

// Decodes n tokens or n embeddings (one of them NULL) at positions pos..pos+n-1;
// logits only for the last one when `want_logits`.
static int decode(struct llama_context * ctx, int n_embd, const int32_t * tokens, const float * embd,
                  int n, int pos, int want_logits) {
    if (n <= 0) return 0;
    struct llama_batch batch = llama_batch_init(n, embd ? n_embd : 0, 1);
    for (int i = 0; i < n; i++) {
        if (embd) memcpy(batch.embd + (size_t) i * n_embd, embd + (size_t) i * n_embd, sizeof(float) * n_embd);
        else batch.token[i] = tokens[i];
        batch.pos[i] = pos + i;
        batch.n_seq_id[i] = 1;
        batch.seq_id[i][0] = 0;
        batch.logits[i] = want_logits && i == n - 1;
    }
    batch.n_tokens = n;
    int rc = llama_decode(ctx, batch);
    llama_batch_free(batch);
    return rc;
}

static int read_all(FILE * f, void * dst, size_t size, size_t count) {
    return count == 0 || fread(dst, size, count, f) == count;
}

int main(int argc, char ** argv) {
    if (argc < 4) {
        fprintf(stderr, "usage: %s MODEL.gguf INPUT.bin OUTPUT.bin [--verbose]\n", argv[0]);
        return 2;
    }
    if (!(argc > 4 && strcmp(argv[4], "--verbose") == 0)) llama_log_set(quiet, NULL);

    FILE * in = fopen(argv[2], "rb");
    if (!in) { perror(argv[2]); return 2; }
    int32_t head[6];
    uint32_t seed;
    float temperature, top_p;
    if (!read_all(in, head, sizeof(int32_t), 6) || !read_all(in, &seed, sizeof(seed), 1) ||
        !read_all(in, &temperature, sizeof(float), 1) || !read_all(in, &top_p, sizeof(float), 1)) {
        fprintf(stderr, "bad input header\n");
        return 2;
    }
    int n_prefix = head[0], n_points = head[1], n_embd = head[2], n_suffix = head[3], max_new = head[4], top_k = head[5];
    int32_t * prefix = malloc(sizeof(int32_t) * (n_prefix + 1));
    float * embd = malloc(sizeof(float) * ((size_t) n_points * n_embd + 1));
    int32_t * suffix = malloc(sizeof(int32_t) * (n_suffix + 1));
    if (!read_all(in, prefix, sizeof(int32_t), n_prefix) || !read_all(in, embd, sizeof(float), (size_t) n_points * n_embd) ||
        !read_all(in, suffix, sizeof(int32_t), n_suffix)) {
        fprintf(stderr, "truncated input\n");
        return 2;
    }
    fclose(in);

    llama_backend_init();
    struct llama_model_params mp = llama_model_default_params();
    mp.n_gpu_layers = 99;
    struct llama_model * model = llama_model_load_from_file(argv[1], mp);
    if (!model) { fprintf(stderr, "cannot load %s\n", argv[1]); return 1; }
    if (llama_model_n_embd(model) != n_embd) {
        fprintf(stderr, "embedding size %d, model expects %d\n", n_embd, llama_model_n_embd(model));
        return 1;
    }
    int n_ctx = n_prefix + n_points + n_suffix + max_new;
    struct llama_context_params cp = llama_context_default_params();
    cp.n_ctx = n_ctx;
    cp.n_batch = n_ctx;
    struct llama_context * ctx = llama_init_from_model(model, cp);
    if (!ctx) { fprintf(stderr, "cannot create a context of %d\n", n_ctx); return 1; }

    int pos = 0;
    if (decode(ctx, n_embd, prefix, NULL, n_prefix, pos, 0)) { fprintf(stderr, "decode prefix failed\n"); return 1; }
    pos += n_prefix;
    if (decode(ctx, n_embd, NULL, embd, n_points, pos, 0)) { fprintf(stderr, "decode points failed\n"); return 1; }
    pos += n_points;
    if (decode(ctx, n_embd, suffix, NULL, n_suffix, pos, 1)) { fprintf(stderr, "decode suffix failed\n"); return 1; }
    pos += n_suffix;

    struct llama_sampler * smpl = llama_sampler_chain_init(llama_sampler_chain_default_params());
    if (temperature <= 0) {
        llama_sampler_chain_add(smpl, llama_sampler_init_greedy());
    } else {
        llama_sampler_chain_add(smpl, llama_sampler_init_temp(temperature));
        if (top_k > 0) llama_sampler_chain_add(smpl, llama_sampler_init_top_k(top_k));
        if (top_p < 1) llama_sampler_chain_add(smpl, llama_sampler_init_top_p(top_p, 1));
        llama_sampler_chain_add(smpl, llama_sampler_init_dist(seed));
    }
    const struct llama_vocab * vocab = llama_model_get_vocab(model);
    int32_t * out = malloc(sizeof(int32_t) * (max_new + 1));
    int n = 0;
    while (n < max_new) {
        llama_token tok = llama_sampler_sample(smpl, ctx, -1);
        if (llama_vocab_is_eog(vocab, tok)) break;
        out[n++] = tok;
        if (decode(ctx, n_embd, &tok, NULL, 1, pos++, 1)) { fprintf(stderr, "decode failed\n"); return 1; }
    }

    FILE * f = fopen(argv[3], "wb");
    if (!f) { perror(argv[3]); return 2; }
    int32_t count = n;
    fwrite(&count, sizeof(count), 1, f);
    fwrite(out, sizeof(int32_t), n, f);
    fclose(f);

    llama_sampler_free(smpl);
    llama_free(ctx);
    llama_model_free(model);
    free(prefix); free(embd); free(suffix); free(out);
    return 0;
}
