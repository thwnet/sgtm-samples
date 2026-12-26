// Setzt in ein gehaltenes Sample ohne Schleife eine Schleife mit Überblendung.
//
//   autoloop <ein.wav> <aus.wav> [Überblendung in Sekunden, Standard 0.4]
//
// Liest WAV (PCM 16 oder 24 Bit, mono oder stereo), sucht den gleichmässig klingenden Teil
// (Hüllkurve nicht mehr als 3 dB unter dem Mittelteil), legt die Schleife möglichst lang darüber
// und rechnet vor dem Schleifenende eine Überblendung ins Audio: Kurz vor `ende` klingt das
// Sample schon wie kurz vor `start`, der Sprung ist darum nicht zu hören. Länge der Datei bleibt.
// Ausgabe auf stdout: `start ende korrelation` in Frames (Ende exklusiv), für loop_start und
// loop_end (= ende - 1) in der .sfz.
//
// Baut build.py mit `cc -O2 -o cache/autoloop tools/autoloop.c -lm`. Lizenz MIT wie die übrigen Werkzeuge.
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    int channels, rate, bits;
    long frames;
    float *data;  // verschränkt, −1…1
    unsigned char *head;  // alles vor den Audiodaten, unverändert zurückgeschrieben
    long headSize;
    unsigned char *tail;  // alles nach den Audiodaten
    long tailSize;
} Wav;

static uint32_t le32(const unsigned char *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }
static uint16_t le16(const unsigned char *p) { return p[0] | p[1] << 8; }

static int read_wav(const char *path, Wav *w) {
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    fseek(f, 0, SEEK_END);
    long size = ftell(f);
    fseek(f, 0, SEEK_SET);
    unsigned char *all = malloc(size);
    if (fread(all, 1, size, f) != (size_t)size) { fclose(f); return 0; }
    fclose(f);
    if (size < 12 || memcmp(all, "RIFF", 4) || memcmp(all + 8, "WAVE", 4)) return 0;
    long i = 12, dataAt = -1, dataSize = 0;
    w->channels = 0;
    while (i + 8 <= size) {
        uint32_t len = le32(all + i + 4);
        if (!memcmp(all + i, "fmt ", 4) && len >= 16) {
            uint16_t format = le16(all + i + 8);
            w->channels = le16(all + i + 10);
            w->rate = (int)le32(all + i + 12);
            w->bits = le16(all + i + 22);
            if (format == 0xFFFE && len >= 40) format = le16(all + i + 32);
            if (format != 1) return 0;
        } else if (!memcmp(all + i, "data", 4)) {
            dataAt = i + 8;
            dataSize = len;
            if (dataAt + dataSize > size) dataSize = size - dataAt;
            break;
        }
        i += 8 + len + (len & 1);
    }
    if (dataAt < 0 || w->channels < 1 || w->channels > 2 || (w->bits != 16 && w->bits != 24)) return 0;
    int bytes = w->bits / 8;
    w->frames = dataSize / (bytes * w->channels);
    long n = w->frames * w->channels;
    w->data = malloc(sizeof(float) * n);
    const unsigned char *p = all + dataAt;
    for (long k = 0; k < n; k++, p += bytes) {
        int32_t v = bytes == 2 ? (int16_t)le16(p) : ((int32_t)(p[0] << 8 | p[1] << 16 | (uint32_t)p[2] << 24) >> 8);
        w->data[k] = (float)v / (bytes == 2 ? 32768.0f : 8388608.0f);
    }
    w->headSize = dataAt;
    w->head = malloc(dataAt);
    memcpy(w->head, all, dataAt);
    long end = dataAt + n * bytes;
    w->tailSize = size - end;
    w->tail = malloc(w->tailSize > 0 ? w->tailSize : 1);
    if (w->tailSize > 0) memcpy(w->tail, all + end, w->tailSize);
    free(all);
    return 1;
}

static int write_wav(const char *path, const Wav *w) {
    FILE *f = fopen(path, "wb");
    if (!f) return 0;
    fwrite(w->head, 1, w->headSize, f);
    int bytes = w->bits / 8;
    double scale = bytes == 2 ? 32767.0 : 8388607.0;
    long n = w->frames * w->channels;
    for (long k = 0; k < n; k++) {
        double x = w->data[k];
        if (x > 1) x = 1;
        if (x < -1) x = -1;
        int32_t v = (int32_t)lrint(x * scale);
        unsigned char b[3] = { v & 255, (v >> 8) & 255, (v >> 16) & 255 };
        fwrite(b, 1, bytes, f);
    }
    if (w->tailSize > 0) fwrite(w->tail, 1, w->tailSize, f);
    return fclose(f) == 0;
}

static int compare(const void *a, const void *b) {
    float x = *(const float *)a, y = *(const float *)b;
    return (x > y) - (x < y);
}

/// Normierte Korrelation von `len` Frames ab a und ab b, über alle Kanäle.
static double correlation(const Wav *w, long a, long b, long len, int step) {
    double ab = 0, aa = 0, bb = 0;
    int c = w->channels;
    for (long i = 0; i < len; i += step) {
        for (int k = 0; k < c; k++) {
            double x = w->data[(a + i) * c + k], y = w->data[(b + i) * c + k];
            ab += x * y;
            aa += x * x;
            bb += y * y;
        }
    }
    return aa > 0 && bb > 0 ? ab / sqrt(aa * bb) : 0;
}

int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr, "autoloop ein.wav aus.wav [überblendung_s]\n");
        return 2;
    }
    Wav w;
    if (!read_wav(argv[1], &w)) {
        fprintf(stderr, "%s: kein lesbares PCM-WAV (16/24 Bit, mono/stereo)\n", argv[1]);
        return 1;
    }
    double fadeSeconds = argc > 3 ? atof(argv[3]) : 0.4;
    int c = w.channels;

    // Hüllkurve in Blöcken zu 20 ms.
    long block = w.rate / 50;
    long blocks = w.frames / block;
    if (blocks < 20) {
        fprintf(stderr, "%s: zu kurz\n", argv[1]);
        return 1;
    }
    float *env = malloc(sizeof(float) * blocks);
    for (long b = 0; b < blocks; b++) {
        double sum = 0;
        for (long i = b * block * c; i < (b + 1) * block * c; i++) sum += (double)w.data[i] * w.data[i];
        env[b] = (float)sqrt(sum / (block * c));
    }
    // Bezug: Median des Mittelteils (30–70 %), gleichmässig heisst höchstens 3 dB darunter.
    long from = blocks * 3 / 10, to = blocks * 7 / 10;
    float *mid = malloc(sizeof(float) * (to - from));
    memcpy(mid, env + from, sizeof(float) * (to - from));
    qsort(mid, to - from, sizeof(float), compare);
    float ref = mid[(to - from) / 2], floor = ref * 0.708f;
    long first = 0, last = blocks - 1;
    while (first < blocks && env[first] < floor) first++;
    while (last > first && env[last] < floor) last--;

    long fade = (long)(fadeSeconds * w.rate);
    long margin = w.rate / 10;
    long usableStart = (first + 5) * block + margin;  // nach dem Einschwingen noch 100 ms Ruhe
    long usableEnd = (last + 1) * block - margin;
    long span = usableEnd - usableStart;
    if (span < 2 * fade + w.rate / 4) {
        // Zu wenig gleichmässiger Teil: Überblendung kürzen, sonst aufgeben.
        fade = span / 3;
        if (fade < w.rate / 50) {
            fprintf(stderr, "%s: kein gleichmässiger Teil gefunden\n", argv[1]);
            return 1;
        }
    }
    // Viele Flächen schwellen langsam an und ab (LFO, Schwebung, bei Soft Strings etwa 9 dB alle 0,9 s).
    // Springt die Schleife mitten in dieses Muster, klingt es wie neu angespielt (Meldung Thomas, 26.12.2026).
    // Darum zuerst Start und Ende so wählen, dass die Hüllkurve davor gleich verläuft (in dB, Blöcke zu 20 ms),
    // dann den Start auf die Probe genau an die Wellenform anpassen.
    long fadeBlocks = (fade + block - 1) / block;
    long pattern = w.rate * 12 / 10 / block;  // 1,2 s Muster
    if (pattern < 2 * fadeBlocks) pattern = 2 * fadeBlocks;
    long ub0 = (usableStart + block - 1) / block, ub1 = usableEnd / block;
    if (pattern > (ub1 - ub0) / 3) pattern = (ub1 - ub0) / 3;
    if (pattern < fadeBlocks) pattern = fadeBlocks;
    float *level = malloc(sizeof(float) * blocks);
    for (long b = 0; b < blocks; b++) level[b] = 20 * log10f(env[b] + 1e-6f);
    long reach = w.rate * 2 / block;  // Start und Ende je bis 2 s verschieben
    long minLoop = w.rate * 3 / 2 / block;  // Schleife mindestens 1,5 s, wenn möglich
    if (minLoop > (ub1 - ub0) / 2) minLoop = (ub1 - ub0) / 2;
    double bestScore = 1e9;
    long bestSB = ub0 + pattern, bestEB = ub1;
    for (long eb = ub1; eb >= ub1 - reach && eb > ub0 + pattern; eb--) {
        for (long sb = ub0 + pattern; sb <= ub0 + pattern + reach && sb + minLoop <= eb; sb++) {
            double diff = 0;
            for (long i = 1; i <= pattern; i++) diff += fabs(level[sb - i] - level[eb - i]);
            // Mittlere Abweichung in dB; längere Schleifen leicht bevorzugt.
            double score = diff / pattern + 0.2 * (double)(ub1 - eb + sb - ub0 - pattern) / reach;
            if (score < bestScore) { bestScore = score; bestSB = sb; bestEB = eb; }
        }
    }
    long e = bestEB * block;
    if (e > usableEnd) e = usableEnd;
    long s0 = bestSB * block;
    // Fein: Start ±1 Block um die beste Stelle, zuerst jede 2. Probe, dann ±2 Proben genau.
    double best = -2;
    long bestS = s0;
    for (long s = s0 - block; s <= s0 + block; s += 2) {
        if (s - fade < 0 || s >= e) continue;
        double r = correlation(&w, s - fade, e - fade, fade, 2);
        if (r > best) { best = r; bestS = s; }
    }
    long coarseS = bestS;
    best = -2;
    for (long s = coarseS - 2; s <= coarseS + 2; s++) {
        if (s - fade < 0 || s >= e) continue;
        double r = correlation(&w, s - fade, e - fade, fade, 1);
        if (r > best) { best = r; bestS = s; }
    }
    fprintf(stderr, "Hüllkurve: %.2f dB Abweichung über %.1f s\n", bestScore, pattern * (double)block / w.rate);
    // Überblendung: gut korrelierte Teile linear, sonst mit gleicher Leistung.
    long s = bestS;
    for (long i = 0; i < fade; i++) {
        double t = (double)i / fade, out, in;
        if (best > 0.7) { out = 1 - t; in = t; }
        else { out = cos(t * M_PI / 2); in = sin(t * M_PI / 2); }
        for (int k = 0; k < c; k++) {
            float *dst = &w.data[(e - fade + i) * c + k];
            *dst = (float)(*dst * out + w.data[(s - fade + i) * c + k] * in);
        }
    }
    if (!write_wav(argv[2], &w)) {
        fprintf(stderr, "%s: Schreiben fehlgeschlagen\n", argv[2]);
        return 1;
    }
    printf("%ld %ld %.3f\n", s, e, best);
    return 0;
}
