// The orbit film shares the Bloodshot tracer, solid material and matte pass with layers.c.
// Distances are relative to the largest porcelain ring. The four meshes are built once.
enum {
    lat = 48, lon = 96, divs = 256, sections = 14,
    maxv = (2 * sections + 16 + 8) * divs + (lat + 1) * lon,
    maxm = 1 + 3 * 7 + 3 * 8 + 1
};
static float points[maxv][8];
static unsigned tris[6 * maxv], ranges[4][4];
static unsigned vcount, icount;

static void vert(V q, V n) {
    float v[] = {q.x, q.y, q.z, n.x, n.y, n.z, 0, 0};
    memcpy(points[vcount++], v, sizeof v);
}

static void quad(unsigned a, unsigned b, unsigned c, unsigned d) {
    unsigned t[] = {a, b, c, c, b, d};
    memcpy(tris + icount, t, sizeof t);
    icount += 6;
}

static void mesh(unsigned k) {
    unsigned a = k ? ranges[k - 1][0] + ranges[k - 1][1] : 0;
    unsigned b = k ? ranges[k - 1][2] + ranges[k - 1][3] : 0;
    unsigned r[] = {a, vcount - a, b, icount - b};
    memcpy(ranges[k], r, sizeof r);
}

static void wire(unsigned sides, float radius) {
    for (unsigned j = 0; j < sides; ++j) {
        float a = j * TAU / sides;
        for (unsigned i = 0; i < divs; ++i) {
            float b = i * TAU / divs;
            V r = v3(cosf(b), 0, sinf(b)), n = cosf(a) * r + v3(0, sinf(a), 0);
            vert(r + radius * n, n);
            unsigned u = j * divs, v = ((j + 1) % sides) * divs, k = (i + 1) % divs;
            quad(u + i, v + i, u + k, v + k);
        }
    }
}

static void orbit_model(void) {
    const float contour[sections][2] = {
        {.925,-.029}, {.935,-.039}, {.977,-.039}, {.982,-.033}, {.987,-.039}, {.992,-.039}, {1,-.031},
        {1,.031}, {.992,.039}, {.987,.039}, {.982,.033}, {.977,.039}, {.935,.039}, {.925,.029}
    };
    for (unsigned j = 0; j < sections; ++j) {
        const float *a = contour[j], *b = contour[(j + 1) % sections];
        V n = unit(v3(b[1] - a[1], a[0] - b[0], 0));
        for (unsigned i = 0; i < divs; ++i) {
            V r = v3(cosf(i * TAU / divs), 0, sinf(i * TAU / divs)), up = v3(0, 1, 0);
            vert(a[0] * r + a[1] * up, n.x * r + n.y * up);
            vert(b[0] * r + b[1] * up, n.x * r + n.y * up);
            unsigned u = 2 * (j * divs + i), v = 2 * (j * divs + (i + 1) % divs);
            quad(u, u + 1, v, v + 1);
        }
    }
    mesh(0);
    wire(16, .007f);
    mesh(1);
    // The planet and every satellite share a unit sphere.
    for (unsigned j = 0; j <= lat; ++j) {
        float a = (j / (float)lat - .5f) * PI;
        for (unsigned i = 0; i < lon; ++i) {
            float b = i * TAU / lon;
            V n = v3(cosf(a) * cosf(b), sinf(a), cosf(a) * sinf(b));
            vert(n, n);
            if (j < lat) {
                unsigned u = j * lon, v = (j + 1) * lon, k = (i + 1) % lon;
                quad(u + i, v + i, u + k, v + k);
            }
        }
    }
    mesh(2);
    wire(8, .00082f);
    mesh(3);
}

static Axes plane(float pitch, float yaw) {
    V x = v3(cosf(yaw), sinf(yaw), 0), y = v3(-sinf(yaw), cosf(yaw), 0), z = v3(0, 0, 1);
    return (Axes){x, cosf(pitch) * y + sinf(pitch) * z, cosf(pitch) * z - sinf(pitch) * y};
}

static Material part(unsigned id, V c, V p, float r, Axes a, float glow) {
    Material m = layer(c, 0);
    m.emit.xyz = glow * c;
    m.base.w = .38;
    m.finish.z = id;
    m.origin.xyz = p;
    m.x.xyz = r * a.x;
    m.y.xyz = r * a.y;
    m.z.xyz = r * a.z;
    m.close_x = m.x;
    m.close_y = m.y;
    m.close_z = m.z;
    return m;
}

static const char *draw_orbit(Scene *world, unsigned w, unsigned h, float *out, V hue[3], float t) {
    struct { BsCamera camera; Material objects[maxm]; } shot = {
        .camera = {
            .eye = {0, 0, 6, .199f * hi(1, (float)h / w)},
            .target.w = 6, .quality = {10, 1, 0, 1}, .limits.w = 1, .tuning = {1, 1},
            .dome.w = 1, .air.w = 10, .dust = {1, 0, 1}, .env.w = .5, .closeTarget.w = 6,
        },
    };
    V blue = hue[0], white = hue[2], o = rgb(0);
    unsigned n = 0;
    Material *draw = shot.objects;
    draw[n++] = part(2, blue, o, .205f, plane(0, 0), .035f);
    for (unsigned j = 0; j < 3; ++j) {
        float r = 1.f - .244f * j;
        float lift = .49f + .67f * sinf(t + 1.63f * j);
        float yaw = .37f - .47f * j + .42f * cosf(t - 1.8f * j);
        Axes a = plane(lift, yaw);
        draw[n++] = part(0, hue[j], o, r, a, .035f);
        draw[n++] = part(1, white, o, r * 1.024f, a, .7f);
        draw[n++] = part(1, blue, o, r * .898f, a, .15f);
        float path = r - .143;
        draw[n++] = part(1, hue[j], o, path, a, .19f);
        float theta = (j == 1 ? -t : t) + 2.2f * j + .25f;
        for (unsigned k = 0; k < 3; ++k) {
            float angle = theta - k * PI * 2 / 3;
            V pos = path * (cosf(angle) * a.x + sinf(angle) * a.z);
            draw[n++] = part(2, hue[j], pos, k == 0 ? .051f : .017f, a, k == 0 ? .43f : .04f);
        }
    }
    for (unsigned j = 0; j < 3; ++j) {
        float path = 1.53f + .33f * j;
        Axes a = plane(.19f + .07f * sinf(t + .71f * j), .29f - .18f * j + .15f * sin(t + j));
        draw[n++] = part(3, blue * .092f, o, path, a, .12f);
        for (unsigned k = 0; k < 7; ++k) {
            float angle = (t + j * .92f + k * TAU) / 7;
            V pos = path * (cosf(angle) * a.x + sinf(angle) * a.z);
            draw[n++] = part(2, hue[j], pos, j == 0 ? .022f : .011f, a, .23f);
        }
    }
    Material *key = draw + n++;
    *key = layer(rgb(0), 0);
    key->finish.w = BS_DRAW_DIRECTIONAL;
    key->cone.x = 1;
    key->emit.xyz = rgb(3.9f);
    key->z.xyz = key->close_z.xyz = unit(v3(.64f, -1.f, -.41f));
    const uint32_t flat[] = {1, 1, 0xffffffff};
    Input in = {
        .maps = flat, .nm = 3, .v = points[0], .nv = vcount * 8, .i = tris, .ni = icount,
        .s = ranges[0], .ns = 16, .p = (float *)&shot, .np = BS_CAM_WORDS + n * BS_DRAW_WORDS,
    };
    const BsMatExt mask = {.matte_group = 1};
    uint32_t ids[maxm] = {};
    for (unsigned j = 0; j < n - 1; ++j) ids[j] = 1;
    const char *err = pt_mat_ext_pending((const uint32_t *)&mask, BS_MAT_EXT_WORDS, ids, n);
    if (!err) err = pt_prepare(world, in, NULL, 0);
    if (!err) err = pt_render(world, w, h, NULL, out);
    return err;
}
