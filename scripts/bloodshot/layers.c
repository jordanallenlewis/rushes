// The two scenes Rushes ships for Bloodshot Scene3D. Link the reviewed tracer at release time.
// The command line carries numeric data only. Nothing in a project can supply a film or texture.
#include "aov.h"
#include <stdio.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

#ifdef __APPLE__
// Darwin has no pthread barriers. Only a plume would start the fluid solver in fire/clock.c.
#include "fire/domain.h"
const char *fire_advance(Fire *f, unsigned end) {
    return "This film cannot draw fire.";
}
#endif

#ifndef RUSHES_WGPU
// Only a separately reviewed device build links the extended WGSL path.
const char *pt_gpu(Scene *s, Exposure *e, bool *active) {
    *active = false;
    return NULL;
}
#endif

// Capture Bloodshot's linear plates before they are written to EXR. A missing pass is fatal.
const char *pt_aov_begin(PtAov *out, unsigned passes, uint32_t w, uint32_t h) {
    out->mask = PtAovMatte;
    return NULL;
}

const char *pt_aov_write(const PtAov *aov, unsigned subset, const Exposure *e, uint32_t tick) {
    if (!e->has_matte || !e->matte || !(subset & PtAovMatte)) return "missing matte";
    for (size_t i = 0; i < (size_t)e->width * e->height; ++i)
        e->output[i].w = e->matte[i].x;
    return NULL;
}

// Revolve a bevelled rim with a central opening and two fine concentric grooves.
static const float profile[][2] = {
    {.28, -.04}, {.29, -.055}, {.975, -.055}, {1, -.03}, {1, .03}, {.975, .055},
    {.91, .055}, {.9, .046}, {.89, .055}, {.36, .055}, {.35, .046}, {.34, .055}, {.29, .055}, {.28, .04},
};
enum { steps = 96, edges = sizeof(profile) / sizeof(*profile), faces = steps * edges };
static float vertices[faces * 2][8];
static uint32_t indices[faces][6];
static const uint32_t span[] = {0, faces * 2, 0, faces * 6};

static void model(void) {
    for (unsigned j = 0; j < edges; ++j) {
        const float *a = profile[j], *b = profile[(j + 1) % edges];
        V n = unit(v3(b[1] - a[1], a[0] - b[0], 0));
        for (unsigned i = 0; i < steps; ++i) {
            float cs = cosf(i * TAU / steps), sn = sinf(i * TAU / steps);
            unsigned face = steps * j + i, u = 2 * face, v = 2 * (steps * j + (i + 1) % steps);
            for (unsigned k = 0; k < 2; ++k) {
                const float *p = k ? b : a;
                float vertex[] = {cs * p[0], p[1], sn * p[0], cs * n.x, n.y, sn * n.x, 0, 0};
                memcpy(vertices[u + k], vertex, sizeof vertex);
            }
            uint32_t tris[] = {u, u + 1, v, v, u + 1, v + 1};
            memcpy(indices[face], tris, sizeof tris);
        }
    }
}

static Material layer(V colour, float height) {
    Material m = {
        .x = {1, 0, 0}, .y = {0, 1, 0}, .z = {0, 0, 1}, .origin = {0, height, 0, 1},
        .base = {colour.x, colour.y, colour.z, .32}, .pbr = {0, 1, 0, 1},
        .coat = {1, 1, 1, 1.5}, .film = {0, 1.5, 0, 1.4},
        .surface = {0, 0, 1, 0}, .spec_tint = {1, 1, 1, 1},
    };
    m.emit.xyz = colour * .33f;
    m.close_x = m.x;
    m.close_y = m.y;
    m.close_z = m.z;
    return m;
}

static const char *draw_frame(Scene *scene, unsigned w, unsigned h, float *out, V colours[3], float gap, float t) {
    float spread = smooth(.03f, .54f, t) * (1 - smooth(.75f, .99f, t));
    float rise = .127f + gap * spread;
    float angle = .43f - .15f * spread;
    struct {
        BsCamera camera;
        Material parts[4];
    } shot = {
        .camera = {
            .eye = {0, 6 * sinf(angle), 6 * cosf(angle), .222f * hi(1, (float)h / w)},
            .target.w = 6, .quality = {8, 1, 0, 1}, .limits.w = 1, .tuning = {1, 1},
            .dome.w = 1, .air.w = 10, .dust = {1, 0, 1}, .env.w = .5,
            .closeTarget.w = 6, .bank.x = 20 + 9 * spread,
        },
        .parts = {layer(colours[0], rise), layer(colours[1], 0), layer(colours[2], -rise), layer(rgb(0), 0)},
    };
    Material *key = &shot.parts[3];
    key->finish.w = BS_DRAW_DIRECTIONAL;
    key->cone.x = 1;
    key->emit.xyz = rgb(2.95f);
    key->z.xyz = key->close_z.xyz = unit(v3(.6f, -1, -.45f));
    const uint32_t white[] = {1, 1, 0xffffffff};
    Input in = {
        .maps = white, .nm = 3,
        .v = vertices[0], .nv = sizeof vertices / sizeof(float),
        .i = indices[0], .ni = sizeof indices / sizeof(uint32_t), .s = span, .ns = 4,
        .p = (float *)&shot, .np = sizeof shot / sizeof(float),
    };
    const BsMatExt matte = {.matte_group = 1};
    const uint32_t ids[] = {1, 1, 1, 0};
    const char *err = pt_mat_ext_pending((const uint32_t *)&matte, BS_MAT_EXT_WORDS, ids, 4);
    if (!err) err = pt_prepare(scene, in, NULL, 0);
    if (!err) err = pt_render(scene, w, h, NULL, out);
    return err;
}

#include "orbit.h"

int main(int argc, char **argv) {
#ifdef _WIN32
    if (_setmode(_fileno(stdout), _O_BINARY) == -1) return 1;
#endif
    unsigned w, h, frames, rgb24[3];
    float gap = 0;
#ifdef RUSHES_WGPU
    bool gpu = argc == 5 && !strcmp(argv[2], "gpu");
    if (setenv("BLOODSHOT_TRACE", gpu ? "wgpu" : "cpu", 1)) return 2;
#else
    const bool gpu = false;
#endif
    if (argc != 5 || strcmp(argv[1], "--backend") || (!gpu && strcmp(argv[2], "cpu")) ||
        strcmp(argv[3], "--params-json")) return 2;
    // A six-number orbit request omits layer spacing. Old films reject it.
    int end = 0;
    sscanf(argv[4], "[%u,%u,%u,%u,%u,%u]%n", &w, &h, &frames, rgb24, rgb24 + 1, rgb24 + 2, &end);
    bool orbit = end != 0;
    if (orbit) {
        if (gpu) return 2; // The candidate shader supports only three solid objects.
    } else {
        sscanf(argv[4], "[%u,%u,%u,%f,%u,%u,%u]%n", &w, &h, &frames, &gap, rgb24, rgb24 + 1, rgb24 + 2, &end);
        if (!end || !(gap >= .1f && gap <= .6f)) return 2;
    }
    if (argv[4][end] || !frames || frames > 960 || w < 16 || w > 4096 || h < 16 || h > 4096) return 2;
    V colours[3];
    for (unsigned i = 0; i < 3; ++i) {
        if (rgb24[i] > 0xffffff) return 2;
        for (unsigned k = 0; k < 3; ++k)
            colours[i][k] = srgb_decode(((rgb24[i] >> (16 - k * 8)) & 255) / 255.f);
    }
#ifndef RUSHES_WGPU
    if (fputs("cpu\n", stdout) < 0) return 1;
#endif
    if (orbit) orbit_model();
    else model();
    Scene scene = {0};
    size_t pixels = (size_t)w * h;
    float *out = malloc(4 * pixels * sizeof(float));
    if (!out) return 1;
    for (unsigned j = 0; j < frames; ++j) {
        float t = frames == 1 ? .6f : (float)j / (frames - 1);
        const char *error = orbit ? draw_orbit(&scene, w, h, out, colours, TAU * j / frames)
                                  : draw_frame(&scene, w, h, out, colours, gap, t);
        if (error) { fprintf(stderr, "%s\n", error); return 1; }
#ifdef RUSHES_WGPU
        // Forced device dispatch rejects software adapters and never falls back silently.
        if (!j && fputs(gpu ? "gpu\n" : "cpu\n", stdout) < 0) return 1;
#endif
        if (fwrite(out, 4 * sizeof(float), pixels, stdout) != pixels) return 1;
    }
    return fflush(stdout) ? 1 : 0;
}
