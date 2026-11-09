"""make_motifs.py - ten candidate leitmotifs for a SNES-era fantasy adventure album.

Each motif is a short melodic cell (a few notes you can hum), stated once and answered,
in a small 8-voice SNES-style orchestral arrangement (strings, brass, horns, choir, flute,
ocarina, oboe, harp, bells, timpani). All melodies and progressions are original.

Sound:  Sony SPC700 / S-DSP style. Every instrument is synthesized, then BRR-encoded
        (chip.brr: 4-bit ADPCM, as the SNES stored samples). Rendered at 32 kHz with cubic
        interpolation, with OpenMPT's DMO Echo standing in for the S-DSP echo buffer.
        Eight voices per song like the SNES (a ninth channel carries the odd cymbal crash).

Output (next to this script, or in $MPTSCRIPT_OUT):
  NN_slug.it / NN_slug.wav   one module and one render per motif
  all_motifs.wav             the ten renders back to back, with a short gap between them
  all_motifs.txt             track list with start times

Run:  python album/motifs/make_motifs.py          (from scripting/python)
"""

import math
import os
import re
import wave as wavefile
from fractions import Fraction as F
from itertools import product

import numpy as np

import mptscript as mpt
from mptscript import chip, notes, plugins
from mptscript.chip import Wave

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("MPTSCRIPT_OUT", HERE)
SR = 32000
TAU = 2 * math.pi
GAP_SECONDS = 2.0
TARGET_RMS_DB = -15.0  # every motif is matched to this loudness (peaks capped at -0.3 dBFS)

# =================================================================================================
# Instrument bank: synthesized, BRR-encoded, built once and shared by every song
# =================================================================================================


def _brr(x, f0, name, loop=None):
    x = np.asarray(x, dtype=float)
    x = x * (0.9 / max(1e-9, float(np.max(np.abs(x)))))
    w = Wave(x.tolist(), c5_speed=round(SR * chip.MIDDLE_C_HZ / f0), loop=loop, name=name, resampling="cubic")
    return chip.brr(w)


def sustained(name, amps, period, detune=(0,), cycles=128, attack=0, breath=0.0, seed=1):
    """Looped tone. Every voice completes a whole number of cycles in the loop, so detuned
    ensemble voices (chorus) loop seamlessly. period*cycles and attack are multiples of 16 so
    BRR blocks do not move the loop points."""
    n_loop = period * cycles
    n = attack + n_loop
    i = np.arange(n)
    rng = np.random.default_rng(seed)
    x = np.zeros(n)
    for d in detune:
        f = (cycles + d) / n_loop
        for h, a in enumerate(amps, 1):
            if a and h * f < 0.45:
                x += a * np.sin(TAU * h * f * i + rng.uniform(0, TAU))
    if attack and breath:
        k = np.arange(attack)
        noise = np.convolve(rng.uniform(-1, 1, attack), np.ones(5) / 5, mode="same")
        x[:attack] += breath * np.max(np.abs(x)) * noise * (1 - k / attack) ** 2
    return _brr(x, SR / period, name, loop=(attack, n))


def oneshot(name, fn, seconds, root="C-5"):
    f0 = notes.frequency(root)
    t = np.arange(int(SR * seconds)) / SR
    return _brr(fn(t, f0), f0, name)


def _harp(t, f):
    x = sum((1 / h ** 1.6) * np.exp(-t * (1.4 + 1.0 * h)) * np.sin(TAU * h * f * t) for h in range(1, 13))
    return x * np.minimum(1, t / 0.0015)


def _pizz(t, f):
    x = sum(np.sin(TAU * f * k * t) / k * np.exp(-t * (6 + 3 * k)) for k in range(1, 8))
    return x * np.minimum(1, t / 0.003)


def _bass(t, f):
    x = sum(np.sin(TAU * f * k * t) / k ** 1.3 * np.exp(-t * (2.5 + 2.0 * k)) for k in range(1, 8))
    return x * np.minimum(1, t / 0.002)


def _bells(t, f):
    parts = [(1, 1.0, 1.6), (2.76, 0.45, 3.5), (5.40, 0.25, 7), (8.93, 0.12, 12)]
    x = sum(a * np.exp(-t * d) * np.sin(TAU * r * f * t) for r, a, d in parts)
    return x * np.minimum(1, t / 0.001)


def _timpani(t, f, rng=np.random.default_rng(7)):
    glide = 1 + 0.03 * np.exp(-t * 20)
    parts = [(1, 1.0, 1.4), (1.5, 0.5, 2.2), (1.98, 0.3, 3.0), (2.44, 0.15, 4.5)]
    x = sum(a * np.exp(-t * d) * np.sin(TAU * r * f * t * glide) for r, a, d in parts)
    thump = np.convolve(rng.uniform(-1, 1, t.size), np.ones(8) / 8, mode="same") * np.exp(-t * 40)
    return (x + 0.6 * thump) * np.minimum(1, t / 0.002)


def _noise(n, seed, smooth=1):
    x = np.random.default_rng(seed).uniform(-1, 1, n)
    return np.convolve(x, np.ones(smooth) / smooth, mode="same") if smooth > 1 else x


def _drum(kind):
    sec = {"snare": 0.32, "tom": 0.4, "tamb": 0.22, "cymbal": 2.4, "bassdrum": 0.8}[kind]
    t = np.arange(int(SR * sec)) / SR
    if kind == "snare":
        x = 0.55 * np.sin(TAU * 190 * t) * np.exp(-t * 28) + _noise(t.size, 3, 2) * np.exp(-t * 15)
    elif kind == "tom":  # hand drum
        ph = np.cumsum(110 + 90 * np.exp(-t * 30)) / SR
        x = np.sin(TAU * ph) * np.exp(-t * 9) + 0.25 * _noise(t.size, 4, 3) * np.exp(-t * 60)
    elif kind == "tamb":
        nz = _noise(t.size, 5)
        hp = nz - np.convolve(nz, np.ones(3) / 3, mode="same")
        x = hp * (np.exp(-t * 28) + 0.4 * np.exp(-t * 60) * (np.sin(TAU * 31 * t) > 0))
    elif kind == "cymbal":
        nz = _noise(t.size, 6)
        hp = nz - np.convolve(nz, np.ones(4) / 4, mode="same")
        x = hp * np.exp(-t * 1.7) * np.minimum(1, t / 0.004)
    else:  # concert bass drum
        ph = np.cumsum(48 + 40 * np.exp(-t * 25)) / SR
        x = np.sin(TAU * ph) * np.exp(-t * 4.5) + 0.2 * _noise(t.size, 8, 6) * np.exp(-t * 30)
    return _brr(x, chip.MIDDLE_C_HZ, kind)  # plays at its recorded rate on C-5


def _choir_amps(f0):
    formants = [(700, 1.0, 170), (1150, 0.55, 200), (2550, 0.22, 320)]  # "aah"
    return [sum(g * math.exp(-((h * f0 - fc) / bw) ** 2) for fc, g, bw in formants) + 0.12 / h for h in range(1, 40)]


def build_bank():
    """name -> (wave, add_instrument options, echo send)."""
    adsr = chip.adsr
    strings_w = sustained("strings", [(1 / h) * math.exp(-h / 10) for h in range(1, 41)], 122, detune=(-1, 0, 1), seed=2)
    horn_w = sustained("horns", [h ** -1.0 * math.exp(-h / 4.5) for h in range(1, 25)], 122, detune=(-1, 1), seed=3)
    return {
        "strings": (strings_w, dict(volume=40, envelope=adsr(5, 4, 56, 14), vibrato=(12, 3, 80)), True),
        "lowstr": (strings_w, dict(volume=48, envelope=adsr(2, 4, 54, 10)), False),
        "trem": (strings_w, dict(volume=40, envelope=adsr(0, 3, 46, 3)), False),
        "brass": (sustained("brass", [h ** -0.6 * math.exp(-h / 8) for h in range(1, 31)], 122, detune=(0, 1), seed=4),
                  dict(volume=48, envelope=adsr(1, 5, 50, 8), vibrato=(12, 3, 100)), True),
        "horn": (horn_w, dict(volume=48, envelope=adsr(3, 4, 54, 10), vibrato=(10, 2, 90)), True),
        "tuba": (horn_w, dict(volume=56, envelope=adsr(1, 4, 48, 4)), False),
        "choir": (sustained("choir", _choir_amps(SR / 122), 122, detune=(-1, 0, 1), seed=5),
                  dict(volume=44, envelope=adsr(7, 4, 58, 16), vibrato=(10, 2, 80)), True),
        "flute": (sustained("flute", [1, 0.22, 0.07, 0.03], 61, attack=1024, breath=0.35, seed=6),
                  dict(volume=46, envelope=adsr(2, 6, 54, 8), vibrato=(14, 4, 60)), True),
        "ocarina": (sustained("ocarina", [1, 0.03, 0.1, 0.01, 0.02], 61, attack=768, breath=0.18, seed=7),
                    dict(volume=48, envelope=adsr(1, 6, 56, 8), vibrato=(13, 4, 70)), True),
        "oboe": (sustained("oboe", [0.5, 1, 0.95, 0.7, 0.55, 0.4, 0.3, 0.22, 0.15, 0.1, 0.08, 0.05], 122, seed=8),
                 dict(volume=46, envelope=adsr(2, 4, 56, 8), vibrato=(14, 4, 60)), True),
        "harp": (oneshot("harp", _harp, 2.4), dict(volume=40, nna="continue"), True),
        "pizz": (oneshot("pizzicato", _pizz, 0.5), dict(volume=36, nna="continue"), True),
        "bass": (oneshot("contrabass", _bass, 1.0, root="C-4"), dict(volume=56), False),
        "bells": (oneshot("bells", _bells, 2.2, root="C-6"), dict(volume=36, nna="continue"), True),
        "timpani": (oneshot("timpani", _timpani, 2.5, root="C-4"), dict(volume=56, nna="cut"), False),  # rolls must not pile up
        "snare": (_drum("snare"), dict(volume=40, nna="continue"), True),
        "tom": (_drum("tom"), dict(volume=44, nna="continue"), False),
        "tamb": (_drum("tamb"), dict(volume=24, nna="continue"), False),
        "cymbal": (_drum("cymbal"), dict(volume=30, nna="continue"), True),
        "bassdrum": (_drum("bassdrum"), dict(volume=56, nna="continue"), False),
    }


# =================================================================================================
# Arranging helpers: write music in beats, chords and degrees
# =================================================================================================

QUALITIES = {"": [0, 4, 7], "m": [0, 3, 7], "dim": [0, 3, 6], "aug": [0, 4, 8], "sus4": [0, 5, 7], "sus2": [0, 2, 7],
             "7": [0, 4, 7, 10], "maj7": [0, 4, 7, 11], "m7": [0, 3, 7, 10], "6": [0, 4, 7, 9], "m6": [0, 3, 7, 9],
             "m7b5": [0, 3, 6, 10], "dim7": [0, 3, 6, 9], "add9": [0, 4, 7, 14]}
PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
CHORD_RE = re.compile(r"^([A-G])([b#]?)([^/]*)(?:/([A-G])([b#]?))?$")


def pitch_class(letter, acc):
    return (PC[letter] + {"": 0, "b": -1, "#": 1}[acc]) % 12


class Chord:
    def __init__(self, sym):
        m = CHORD_RE.match(sym)
        if not m or m.group(3) not in QUALITIES:
            raise ValueError(f"bad chord {sym!r}")
        self.sym = sym
        self.root = pitch_class(m.group(1), m.group(2))
        self.ivals = QUALITIES[m.group(3)]
        self.bass = pitch_class(m.group(4), m.group(5)) if m.group(4) else self.root
        self.pcs = [(self.root + i) % 12 for i in self.ivals]

    def degree(self, d):
        """Semitones above the root for a degree name: R 3 5 7 8 9 10 12 15, -5 (fifth below)."""
        third, fifth = self.ivals[1], self.ivals[2]
        seventh = self.ivals[3] % 12 if len(self.ivals) > 3 and self.ivals[3] < 12 else 12
        return {"R": 0, "3": third, "5": fifth, "7": seventh, "8": 12, "9": 14, "10": third + 12,
                "12": fifth + 12, "15": 24, "-5": fifth - 12, "-3": third - 12}[d]


def place(pc, lo):
    """Lowest OpenMPT note >= lo with pitch class pc (C-5 = 61, so pc = (note - 1) % 12)."""
    n = lo
    while (n - 1) % 12 != pc:
        n += 1
    return n


def parse_line(text):
    """'Bb5:1.5 F6:.5 G6 | r:1' -> [(note, beats)]. A token without :beats reuses the last length."""
    items, dur = [], F(1)
    for tok in text.replace("|", " ").split():
        name, _, d = tok.partition(":")
        if d:
            dur = F(d)
        items.append((name, dur))
    return items


class Track:
    def __init__(self, num, slug, title, blurb, *, tempo, meter=4, rpb=4, bars=8, intro=1,
                 echo=(0.25, 0.4, 210), channels=()):
        self.num, self.slug, self.title, self.blurb = num, slug, title, blurb
        self.meter, self.rpb, self.bars, self.intro = meter, rpb, bars, intro
        self.song = s = mpt.Song.new("it", channels=max(8, len(channels)), title=title, artist="mptscript motifs",
                                     tempo=tempo, speed=24 // rpb)  # speed 24/rpb makes tempo = BPM
        s.rows_per_beat, s.rows_per_measure = rpb, rpb * meter
        s.sample_preamp = 32
        tail_beats = math.ceil(2.2 * tempo / 60)
        self.end_beat = bars * meter
        self.p = s.patterns[0]
        self.p.rows = (intro + bars) * meter * rpb + tail_beats * rpb
        self.p.name = "motif"
        s.order = [0]
        wet, fb, ms = echo
        self.echo = s.add_plugin("echo", wet_dry=wet, feedback=fb, left_delay=plugins.ms(ms), right_delay=plugins.ms(ms))
        self._ins = {}
        self.used = set()
        for ch, (name, pan) in enumerate(channels):
            s.channels[ch].update(name=name, pan=pan)

    # --- basics ---------------------------------------------------------------------------------
    def ins(self, key):
        if key not in self._ins:
            w, opts, wet = BANK[key]
            self._ins[key] = self.song.add_instrument(key.capitalize(), w, plugin=self.echo if wet else None, **opts)
        return self._ins[key]

    def row(self, beat):
        r = (self.intro * self.meter + F(beat)) * self.rpb
        if r.denominator != 1:
            raise ValueError(f"beat {beat} is off the row grid")
        return int(r)

    def put(self, beat, ch, note, key=None, vol=None, effect=None):
        r = self.row(beat)
        if 0 <= r < self.p.rows:
            if isinstance(note, str) and note in ("===", "^^^"):
                self.p.set(r, ch, note)
            else:
                self.p.set(r, ch, note, self.ins(key), None if vol is None else int(vol), effect=effect)
            self.used.add((r, ch))

    def off(self, beat, ch):
        """Note-off unless something already starts there."""
        if (self.row(beat), ch) not in self.used:
            self.put(beat, ch, "===")

    def chords(self, text, bar=0):
        """'Bb | F | Eb:2 Cm:2' -> [(start_beat, beats, Chord)]. Unlabelled chords share the bar."""
        spans, beat = [], F(bar * self.meter)
        for bar_text in text.split("|"):
            toks = bar_text.split()
            given = sum(F(t.partition(":")[2]) for t in toks if ":" in t)
            free = [t for t in toks if ":" not in t]
            share = F(self.meter - given) / len(free) if free else F(0)
            for t in toks:
                sym, _, d = t.partition(":")
                d = F(d) if d else share
                spans.append((beat, d, Chord(sym)))
                beat += d
        return spans

    @staticmethod
    def chord_at(spans, beat):
        for start, d, c in spans:
            if start <= beat < start + d:
                return c
        return spans[-1][2]

    # --- parts ----------------------------------------------------------------------------------
    def melody(self, ch, text, key, bar=0, beat=0, vol=None, transpose=0, release=True):
        """Write a (note, beats) line; returns [(beat, note, beats)] events ('r' = rest)."""
        t, events = F(bar * self.meter + F(beat)), []
        ringing = BANK[key][1].get("nna") == "continue"  # one-shots ring out; no note-offs
        for name, d in parse_line(text):
            if name == "r":
                if not ringing:
                    self.put(t, ch, "===")
                events.append((t, None, d))
            else:
                n = notes.transpose(name, transpose)
                self.put(t, ch, n, key, vol)
                events.append((t, n, d))
            t += d
        if release and not ringing:
            self.off(t, ch)
        return events

    def harmony(self, ch, events, spans, key, vol=None, min_below=3, transpose=0):
        """Second voice: for each melody note, the highest chord tone at least `min_below` semitones under it."""
        last_end = None
        for t, n, d in events:
            if n is None:
                self.put(t, ch, "===")
                continue
            c = self.chord_at(spans, t)
            cands = [m for m in range(n - 12, n - min_below + 1) if (m - 1) % 12 in c.pcs]
            h = max(cands) if cands else n - 12
            self.put(t, ch, h + transpose, key, vol)
            last_end = t + d
        if last_end is not None:
            self.off(last_end, ch)

    def pad(self, chs, spans, key, vol=None, lo="G-4", hi="G-5", style="hold"):
        """Voice-led chord pad, one channel per voice. style 'hold' re-strikes only moving voices;
        'trem' re-strikes every row (string tremolo, louder on beats)."""
        lo, hi = notes.parse(lo), notes.parse(hi)
        prev, nv = None, len(chs)
        for start, d, c in spans:
            order = [c.pcs[1]] + c.pcs[3:] + [c.pcs[0], c.pcs[2]]  # 3rd, 7th/ext, root, 5th
            pcs = list(dict.fromkeys(order))[:nv]
            pcs += [c.pcs[0]] * (nv - len(pcs))
            options = [[m for m in range(lo, hi + 1) if (m - 1) % 12 == pc] for pc in pcs]
            best = None
            for combo in product(*options):
                v = sorted(combo)
                if len(set(v)) < nv or v[-1] - v[0] > 14:
                    continue
                cost = sum(abs(a - b) for a, b in zip(v, prev)) if prev else abs(sum(v) / nv - (lo + hi) / 2)
                if best is None or cost < best[0]:
                    best = (cost, v)
            voicing = best[1]
            for i, ch in enumerate(chs):
                if style == "trem":
                    for k in range(int(d * self.rpb)):
                        accent = (k % self.rpb) == 0
                        self.put(start + F(k, self.rpb), ch, voicing[i], key, (vol or 30) + (6 if accent else 0))
                elif prev is None or prev[i] != voicing[i]:
                    self.put(start, ch, voicing[i], key, vol)
            prev = voicing
        end = spans[-1][0] + spans[-1][1]
        for ch in chs:
            self.off(end, ch)

    def bass(self, ch, spans, key, template, vol=None, lo="E-3", release=True):
        """template: [(beat_in_bar, degree, beats)] repeated each bar; degree 'r' = rest.
        A chord change between template events re-strikes the root."""
        lo = notes.parse(lo)
        start, end = spans[0][0], spans[-1][0] + spans[-1][1]
        events = {}
        bar0 = start - start % self.meter
        b = bar0
        while b < end:
            for off, deg, d in template:
                if start <= b + F(off) < end:
                    events[b + F(off)] = (deg, F(d))
            b += self.meter
        for s, _, _ in spans:
            events.setdefault(s, ("R", None))
        times = sorted(events)
        for i, t in enumerate(times):
            deg, d = events[t]
            nxt = times[i + 1] if i + 1 < len(times) else end
            if d is None:
                d = nxt - t
            if deg == "r":
                self.off(t, ch)
                continue
            c = self.chord_at(spans, t)
            root = place(c.bass if deg == "R" else c.root, lo)
            self.put(t, ch, root + (0 if deg == "R" else c.degree(deg)), key, vol)
            if t + d < nxt:
                self.off(t + d, ch)
        if release:
            self.off(end, ch)

    def arp(self, ch, spans, key, shape, step, vol=None, lo="C-4"):
        """Broken chords: shape is a list of degrees cycled every `step` beats, restarting on each chord."""
        lo = notes.parse(lo)
        step = F(step)
        for start, d, c in spans:
            root = place(c.root, lo)
            k = 0
            while k * step < d:
                accent = 4 if k == 0 else 0
                self.put(start + k * step, ch, root + c.degree(shape[k % len(shape)]), key, (vol or 30) + accent)
                k += 1

    def drums(self, ch, key, bars, pattern, note="C-5", vol=40):
        """pattern: one char per row for a bar. X accent, x normal, o ghost, r roll (crescendo), . rest."""
        for bar in bars:
            for i, c in enumerate(pattern):
                if c == ".":
                    continue
                v = {"X": vol + 10, "x": vol, "o": vol * 0.5}.get(c, vol * (0.35 + 0.75 * i / len(pattern)))
                self.put(F(bar * self.meter) + F(i, self.rpb), ch, note, key, min(64, v))

    def roll(self, ch, key, note, beat, beats, v0, v1, every=1):
        n = int(F(beats) * self.rpb / every)
        for k in range(n):
            self.put(F(beat) + F(k * every, self.rpb), ch, note, key, round(v0 + (v1 - v0) * k / max(1, n - 1)))

    def hit(self, ch, key, note, beat, vol=None):
        self.put(beat, ch, note, key, vol)

    # --- output ---------------------------------------------------------------------------------
    def finish(self, motif_text):
        self.song.message = f"{self.title}\n\n{self.blurb}\n\nMotif: {motif_text}"
        base = os.path.join(OUT, f"{self.num:02d}_{self.slug}")
        self.song.save(base + ".it")
        report = self.song.render(base + ".wav", samplerate=SR, interpolation="cubic")
        return base + ".wav", report


# =================================================================================================
# The ten motifs (OpenMPT note names: C-5 is middle C)
# =================================================================================================

TRACKS = []


def track(fn):
    TRACKS.append(fn)
    return fn


@track
def heros_oath():
    t = Track(1, "heros_oath", "Hero's Oath",
              "Bb major, 4/4, 96 BPM. Heroic fanfare: a rising fifth in a dotted rhythm, then a turn down the "
              "scale. The answer phrase closes with a bVI-bVII-I (Gb-Ab-Bb) cadence.",
              tempo=96, echo=(0.22, 0.38, 210),
              channels=[("Trumpet", 128), ("Horns", 96), ("Strings 1", 72), ("Strings 2", 128), ("Strings 3", 184),
                        ("Low strings", 128), ("Snare", 160), ("Timpani", 104), ("Cymbal", 150)])
    spans = t.chords("Bb | F | Eb | F | Eb Cm | Gb | Ab | Bb")
    motif = "Bb5:1.5 F6:.5 G6:.5 F6 Eb6 D6"
    mel = (f"{motif} | C6:3 F5:1 | Bb5:1.5 F6:.5 G6:.5 F6 Ab6 G6 | F6:3 r:1 | "
           "Eb6:1.5 D6:.5 C6:1 Bb5:1 | Db6:1.5 Bb5:.5 Gb5:2 | Eb6:1.5 C6:.5 Ab5:1 C6:1 | Bb5:4")
    ev = t.melody(0, mel, "brass", vol=54)
    t.harmony(1, ev, spans, "horn", vol=38)
    t.pad([2, 3, 4], t.chords("Bb", bar=-1) + spans, "strings", vol=28, lo="F-4", hi="F-5")
    t.bass(5, spans, "lowstr", [(0, "R", 1.5), (1.5, "R", .5), (2, "5", 2)], vol=44, lo="F-3")
    t.drums(6, "snare", [4, 5], "x..xx.x.x..xx.x.", vol=26)
    t.drums(6, "snare", [6], "x..xx.x.rrrrrrrr", vol=34)
    t.roll(7, "timpani", "F-4", -4, 4, 10, 50)
    for bar, n in [(0, "A#3"), (1, "F-4"), (2, "A#3"), (3, "F-4"), (4, "A#3")]:
        t.hit(7, "timpani", n, bar * 4, 54)
    t.hit(7, "timpani", "F-4", 3 * 4 + 3.5, 36)
    t.roll(7, "timpani", "F-4", 6 * 4 + 2, 2, 20, 52)
    t.hit(7, "timpani", "A#3", 7 * 4, 60)
    t.hit(8, "cymbal", "C-5", 0, 40)
    t.hit(8, "cymbal", "C-5", 7 * 4, 48)
    return t, motif


@track
def moonlit_lullaby():
    t = Track(2, "moonlit_lullaby", "Moonlit Lullaby",
              "Eb major, 3/4, 80 BPM. Gentle and tender: falling third, then a climb up to the octave that "
              "settles on the leading tone. Ocarina over harp arpeggios; bells answer in the second half.",
              tempo=80, meter=3, intro=2, echo=(0.3, 0.45, 240),
              channels=[("Ocarina", 128), ("Bells", 176), ("Strings 1", 80), ("Strings 2", 128), ("Strings 3", 176),
                        ("Cello", 128), ("Harp", 96), ("-", 128)])
    intro = t.chords("Eb | Bb7", bar=-2)
    spans = t.chords("Eb | Ab | Bb | Fm7 | Eb | Cm7 | Bb7 | Eb")
    motif = "Bb5:2 G5:1 | Ab5:1 Bb5:1 Eb6:1 | D6:3"
    mel = f"{motif} | C6:1 Bb5:1 Ab5:1 | Bb5:2 G5:1 | F5:1 G5:1 Bb5:1 | Ab5:1.5 G5:.5 F5:1 | Eb5:3"
    t.melody(0, mel, "ocarina", vol=50)
    t.melody(1, "r:2 G6:1 | r:2 Bb6:1 | r:2 D7:1 | r:1 Bb6:1 G6:1", "bells", bar=4, vol=30, release=False)
    t.hit(1, "bells", "D#6", -6, 26)
    t.arp(6, intro + spans, "harp", ["R", "5", "8", "10", "8", "5"], F(1, 2), vol=30, lo="D#4")
    t.pad([2, 3, 4], spans, "strings", vol=18, lo="G-4", hi="G-5")
    t.bass(5, intro + spans, "lowstr", [(0, "R", 3)], vol=30, lo="D-3")
    t.hit(6, "harp", "D#6", 8 * 3 - 0, 34)
    return t, motif


@track
def whispering_woods():
    t = Track(3, "whispering_woods", "Whispering Woods",
              "F Lydian, 4/4, 108 BPM. Curious and sparkling: the raised fourth (B natural) is the hook, "
              "harmonised with the Lydian G/F colour chord. Flute with glockenspiel, pizzicato and harp.",
              tempo=108, echo=(0.26, 0.4, 180),
              channels=[("Flute", 128), ("Bells", 168), ("Strings 1", 80), ("Strings 2", 128), ("Strings 3", 176),
                        ("Pizz bass", 128), ("Harp", 92), ("Shaker", 160)])
    intro = t.chords("F", bar=-1)
    spans = t.chords("F | G/F | Em7 | Am7 | F | G/F | Dm7:2 G:2 | Fmaj7")
    motif = "F5:.5 A5:.5 B5:1 C6:.5 B5:.5 G5:1"
    mel = (f"{motif} | A5:3 r:1 | E5:.5 G5:.5 A5:1 B5:.5 A5:.5 D5:1 | E5:3 r:1 | "
           "F6:.5 A6:.5 B6:1 C7:.5 B6:.5 G6:1 | A6:1 G6:1 E6:1 D6:1 | C6:1.5 B5:.5 A5:1 G5:1 | F5:4")
    t.melody(0, mel, "flute", vol=46)
    t.melody(1, f"{motif} | A5:3", "bells", bar=0, transpose=12, vol=24, release=False)
    t.melody(1, "F6:.5 A6:.5 B6:1 C7:.5 B6:.5 G6:1 | A6:3", "bells", bar=4, vol=26, release=False)
    t.hit(1, "bells", "F-6", 7 * 4, 30)
    t.hit(1, "bells", "B-6", 7 * 4 + 1.5, 20)
    t.pad([2, 3, 4], spans, "strings", vol=18, lo="A-4", hi="A-5")
    t.bass(5, intro + spans, "bass", [(0, "R", 1), (1, "5", 1), (2, "R", 1), (3, "5", 1)], vol=44, lo="E-3")
    t.arp(6, intro + spans, "harp", ["R", "5", "9", "10", "12", "10", "9", "5"], F(1, 2), vol=24, lo="E-4")
    t.drums(7, "tamb", range(-1, 8), "..x...x...x...xo", vol=22)
    return t, motif


@track
def kingdom_hymn():
    t = Track(4, "kingdom_hymn", "Kingdom Hymn",
              "D major, 4/4, 66 BPM. Noble and solemn: a stepwise rise 1-2-3 then a gentle fall, like a "
              "royal anthem. Horn first, then choir with horns beneath, high strings above.",
              tempo=66, echo=(0.28, 0.42, 230),
              channels=[("Horn / Choir", 128), ("Horns", 100), ("Strings 1", 72), ("Strings 2", 128),
                        ("Strings 3", 184), ("Low strings", 128), ("Harp", 160), ("Timpani", 104), ("Cymbal", 150)])
    intro = t.chords("D", bar=-1)
    spans = t.chords("D | D/F#:3 A:1 | Bm:2 G:2 | Asus4:2 A:2 | Bm | G | D/A:2 A7:2 | D")
    motif = "D5:1 E5:1 F#5:2 | A5:1.5 G5:.5 F#5:1 E5:1"
    t.melody(0, f"{motif} | F#5:1 B5:1 A5:1 G5:1 | E5:4", "horn", vol=52, release=False)
    ev = t.melody(0, "D5:1 E5:1 F#5:2 | B5:1.5 A5:.5 G5:1 B5:1 | A5:2 G5:1 E5:1 | D5:4", "choir", bar=4, vol=56)
    t.harmony(1, ev, spans, "horn", vol=36)
    t.pad([2, 3, 4], intro + spans[:6], "strings", vol=20, lo="A-5", hi="A-6")
    t.pad([2, 3, 4], spans[6:], "strings", vol=28, lo="A-5", hi="A-6")
    t.bass(5, intro + spans, "lowstr", [(0, "R", 2), (2, "R", 2)], vol=40, lo="D-3")
    t.arp(6, spans, "harp", ["R", "5", "8", "10", "12", "10", "8", "5"], F(1, 2), vol=22, lo="D-4")
    t.roll(7, "timpani", "D-4", -4, 4, 8, 34, every=1)
    t.hit(7, "timpani", "D-4", 0, 44)
    t.hit(7, "timpani", "A-3", 4 * 4, 44)
    t.roll(7, "timpani", "A-3", 6 * 4 + 2, 2, 18, 44)
    t.hit(7, "timpani", "D-4", 7 * 4, 54)
    t.hit(8, "cymbal", "C-5", 7 * 4, 30)
    return t, motif


@track
def wanderers_road():
    t = Track(5, "wanderers_road", "Wanderer's Road",
              "G Mixolydian, 6/8, 100 BPM (dotted quarter). Open-road travelling tune: a skipping rise to the "
              "fifth, and the flattened seventh (F natural) gives it a folk lilt. Played twice, second time "
              "with oboe harmony.",
              tempo=100, meter=2, rpb=6, bars=16, echo=(0.22, 0.35, 170),
              channels=[("Flute", 128), ("Oboe", 168), ("Strings 1", 80), ("Strings 2", 128), ("Strings 3", 176),
                        ("Bass", 128), ("Harp", 92), ("Hand drum", 150)])
    prog = "G | C D | G C | F Dm | C G/B | Am D7 | Em F | G"
    intro = t.chords("G", bar=-1)
    spans = t.chords(f"{prog} | {prog}")
    motif = "G5:1/3 A5 B5 D6:2/3 B5:1/3"
    mel = (f"{motif} | C6:2/3 B5:1/3 A5:1 | G5:1/3 A5 B5 D6:2/3 E6:1/3 | F6:1 D6:1 | "
           "E6:2/3 D6:1/3 C6:2/3 B5:1/3 | A5:2/3 B5:1/3 C6:2/3 A5:1/3 | B5:2/3 G5:1/3 F5:2/3 D5:1/3 | G5:2")
    t.melody(0, mel, "flute", vol=46, release=False)
    ev = t.melody(0, mel, "flute", bar=8, vol=48)
    t.harmony(1, ev, spans, "oboe", vol=34)
    t.pad([2, 3, 4], spans, "strings", vol=16, lo="E-4", hi="E-5")
    t.bass(5, intro + spans, "bass", [(0, "R", F(2, 3)), (F(2, 3), "R", F(1, 3)), (1, "5", F(2, 3)), (F(5, 3), "5", F(1, 3))],
           vol=46, lo="E-3")
    t.arp(6, intro + spans, "harp", ["R", "5", "8", "10", "8", "5"], F(1, 3), vol=24, lo="D-4")
    t.drums(7, "tom", range(-1, 16), "X...o.x...o.", vol=36)
    t.drums(7, "tamb", range(-1, 8), "....x.....x.", vol=20)
    t.drums(7, "tamb", range(8, 16), "..x.x...x.x.", vol=22)
    return t, motif


@track
def shadow_omen():
    t = Track(6, "shadow_omen", "Shadow Omen",
              "D minor, 4/4, 72 BPM. The villain's shadow: tonic, a semitone below and back, then a tritone "
              "leap (D to Ab). Low horns over string tremolo and a timpani heartbeat; choir and high strings "
              "answer with a Neapolitan (Eb) turn.",
              tempo=72, echo=(0.24, 0.45, 260),
              channels=[("Horn / Choir", 128), ("Brass / Strings", 150), ("Tremolo 1", 72), ("Tremolo 2", 128),
                        ("Tremolo 3", 184), ("Basses", 128), ("Bell", 100), ("Timpani", 128)])
    intro = t.chords("Dm", bar=-1)
    spans = t.chords("Dm | Ddim | Gm7:2 A7:2 | Dm | Dm | Eb:3 A7:1 | A:2 A7:2 | Dm")
    motif = "D5:2 C#5:1 D5:1 | G#5:3 G5:1"
    first = f"{motif} | F5:1 E5:1 D5:1 C#5:1 | D5:4"
    second = "D6:2 C#6:1 D6:1 | A#6:3 A6:1 | G#6:1 A6:1 F6:1 E6:1 | D6:4"
    t.melody(0, first, "horn", transpose=-12, vol=56, release=False)
    t.melody(1, first, "brass", vol=26)
    t.melody(0, second, "choir", bar=4, transpose=-12, vol=54)
    t.melody(1, second, "strings", bar=4, vol=34)
    t.pad([2, 3, 4], intro + spans, "trem", vol=18, lo="A-3", hi="A-4", style="trem")
    t.bass(5, intro + spans, "lowstr", [(k / 2, "R", F(1, 4)) for k in range(8)], vol=40, lo="D-3")
    for bar in (0, 4, 7):
        t.hit(6, "bells", "D-5", bar * 4, 34)
    t.hit(6, "bells", "G#4", 1 * 4, 26)
    t.drums(7, "timpani", range(-1, 7), "X.x.............", note="D-4", vol=40)
    t.roll(7, "timpani", "A-3", 6 * 4 + 2, 2, 18, 50)
    t.hit(7, "timpani", "D-4", 7 * 4, 60)
    return t, motif


@track
def temple_of_echoes():
    t = Track(7, "temple_of_echoes", "Temple of Echoes",
              "E Dorian, 4/4, 76 BPM. Ancient and mysterious: up a fifth, step down, then the bright Dorian "
              "sixth (C#) before settling. Bells and flute over choir, a low E drone and a long echo.",
              tempo=76, echo=(0.36, 0.52, 280),
              channels=[("Flute", 110), ("Bells", 160), ("Choir 1", 72), ("Choir 2", 128), ("Choir 3", 184),
                        ("Drone", 128), ("Harp", 96), ("Timpani", 128)])
    intro = t.chords("Em", bar=-1)
    spans = t.chords("Em:2 A:2 | Em | D:2 F#m:2 | G:2 Bm:2 | Em:2 A:2 | A:3 D:1 | A:2 Bm:2 | Em6")
    motif = "E5:1 B5:1 A5:1.5 C#6:.5 | B5:4"
    mel = (f"{motif} | D6:1 C#6:1 A5:1.5 F#5:.5 | G5:2 F#5:2 | E5:1 B5:1 A5:1.5 C#6:.5 | E6:3 D6:1 | "
           "C#6:1 B5:1 A5:1 F#5:1 | E5:4")
    t.melody(0, mel, "flute", vol=34)
    t.melody(1, mel, "bells", transpose=12, vol=34, release=False)
    t.pad([2, 3, 4], spans, "choir", vol=24, lo="G-4", hi="G-5")
    t.put(-4, 5, "E-3", "lowstr", 34)
    t.off(t.end_beat, 5)
    t.arp(6, intro + spans, "harp", ["R", "5", "9", "10", "12", "10", "9", "5"], F(1, 2), vol=22, lo="E-4")
    for b, v in [(0, 34), (16, 34)]:
        t.hit(7, "timpani", "E-4", b, v)
    t.roll(7, "timpani", "B-3", 6 * 4 + 2, 2, 12, 34)
    t.hit(7, "timpani", "E-4", 7 * 4, 42)
    return t, motif


@track
def dawnbreak_march():
    t = Track(8, "dawnbreak_march", "Dawnbreak March",
              "C major, 4/4, 112 BPM. Triumphant march: dotted step up then a leap to the fifth, sequenced "
              "higher; plain diatonic V-I cadences for a parade-ground feel. Trumpet and horns, snare, bass drum.",
              tempo=112, echo=(0.18, 0.3, 160),
              channels=[("Trumpet", 128), ("Horns", 96), ("Strings 1", 72), ("Strings 2", 128), ("Strings 3", 184),
                        ("Tuba", 128), ("Snare", 160), ("Bass drum", 100), ("Cymbal", 150)])
    spans = t.chords("C | F:2 G:2 | C:2 Am:2 | Dm:2 G:2 | F | C:2 Am:2 | Dm:2 G7:2 | C")
    motif = "C6:1.5 D6:.5 E6:1 G6:1"
    mel = (f"{motif} | F6:.5 E6 D6 C6 D6:2 | E6:1.5 F6:.5 G6:1 C7:1 | B6:.5 A6 G6 F6 G6:2 | "
           "A6:1.5 G6:.5 F6:1 A6:1 | G6:1.5 F6:.5 E6:1 C6:1 | F6:1.5 E6:.5 D6:1 B5:1 | C6:4")
    ev = t.melody(0, mel, "brass", vol=54)
    t.harmony(1, ev, spans, "horn", vol=38)
    t.pad([2, 3, 4], spans, "strings", vol=24, lo="G-4", hi="G-5")
    t.bass(5, spans, "tuba", [(0, "R", .75), (1, "r", 1), (2, "-5", .75), (3, "r", 1)], vol=50, lo="C-4")
    t.drums(6, "snare", [-1], "x.x.x.x.rrrrrrrr", vol=34)
    t.drums(6, "snare", range(0, 7), "X..xx.x.X..xx.x.", vol=30)
    t.drums(6, "snare", [7], "X...............", vol=34)
    t.drums(7, "bassdrum", range(-1, 7), "X.......X.......", vol=44)
    t.hit(7, "bassdrum", "C-5", 7 * 4, 56)
    for bar in (0, 4, 7):
        t.hit(8, "cymbal", "C-5", bar * 4, 40)
    return t, motif


@track
def lament_of_the_fallen():
    t = Track(9, "lament_of_the_fallen", "Lament of the Fallen",
              "A minor, 4/4, 58 BPM. Grief and memory: a slow falling line with a sighing appoggiatura (C to B "
              "over E), then a yearning rising sixth. Oboe first, strings take over with the oboe beneath.",
              tempo=58, echo=(0.3, 0.45, 250),
              channels=[("Oboe / Strings", 128), ("Oboe", 168), ("Strings 1", 72), ("Strings 2", 128),
                        ("Strings 3", 184), ("Cello", 128), ("Harp", 96), ("Timpani", 128)])
    intro = t.chords("Am", bar=-1)
    spans = t.chords("Am:2 Dm7:2 | E | F | C:2 E7:2 | Am:2 Dm7:2 | G | Dm:2 E:2 | Am")
    motif = "E6:2 D6:1.5 C6:.5 | C6:1 B5:3"
    t.melody(0, f"{motif} | A5:1 C6:1 F6:2 | E6:4", "oboe", vol=48, release=False)
    ev = t.melody(0, "E6:2 D6:1.5 C6:.5 | B5:1 C6:1 D6:1 G6:1 | F6:2 E6:1.5 G#5:.5 | A5:4", "strings", bar=4, vol=46)
    t.harmony(1, ev, spans, "oboe", vol=32)
    t.pad([2, 3, 4], spans, "strings", vol=18, lo="E-4", hi="E-5")
    t.bass(5, intro + spans, "lowstr", [(0, "R", 2), (2, "R", 2)], vol=36, lo="E-3")
    t.arp(6, intro + spans, "harp", ["R", "5", "10", "5"], F(1, 2), vol=22, lo="A-3")
    t.roll(7, "timpani", "E-4", 6 * 4 + 2, 2, 8, 26)
    t.hit(7, "timpani", "A-3", 7 * 4, 34)
    return t, motif


@track
def skyward_sail():
    t = Track(10, "skyward_sail", "Skyward Sail",
              "A major, 3/4, 138 BPM. Soaring flight: wide leaps (up a fourth, then a fifth) over a waltz pulse. "
              "Flute first; strings take the second pass with flute an octave above and a higher climax.",
              tempo=138, meter=3, bars=16, intro=2, echo=(0.24, 0.38, 200),
              channels=[("Flute / Strings", 128), ("Flute 8va", 168), ("Strings 1", 72), ("Strings 2", 128),
                        ("Strings 3", 184), ("Pizz bass", 128), ("Harp", 96), ("Timpani", 128), ("Cymbal", 150)])
    intro = t.chords("A | E7", bar=-2)
    a = t.chords("A | D | Bm:2 E:1 | A | F#m:2 D:1 | A/C#:2 Bm:1 | A/E:1 E7:2 | A")
    b = t.chords("A | D | Bm:2 E:1 | A | F#m:2 D:1 | E:2 F#m:1 | E7 | A", bar=8)
    motif = "E5:1 A5:1 E6:1 | D6:2 C#6:1"
    head = f"{motif} | B5:1 F#6:1 E6:1 | C#6:3"
    t.melody(0, f"{head} | E5:1 A5:1 F#6:1 | E6:2 D6:1 | C#6:1 B5:1 G#5:1 | A5:3", "flute", vol=46, release=False)
    second = f"{head} | E5:1 A5:1 A6:1 | G#6:2 F#6:1 | E6:1 D6:1 B5:1 | A5:3"
    t.melody(0, second, "strings", bar=8, vol=46)
    t.melody(1, second, "flute", bar=8, transpose=12, vol=28)
    t.pad([2, 3, 4], a, "strings", vol=16, lo="A-4", hi="A-5")
    t.pad([2, 3, 4], b, "strings", vol=22, lo="C#5", hi="C#6")
    t.bass(5, intro + a + b, "bass", [(0, "R", 1)], vol=46, lo="E-3")
    t.arp(6, intro + a + b, "harp", ["R", "5", "8", "10", "12", "10"], F(1, 2), vol=24, lo="E-4")
    t.hit(8, "cymbal", "C-5", 8 * 3, 30)
    t.roll(7, "timpani", "E-4", 14 * 3, 3, 14, 44)
    t.hit(7, "timpani", "A-3", 15 * 3, 54)
    t.hit(8, "cymbal", "C-5", 15 * 3, 36)
    return t, motif


# =================================================================================================


def read_wav(path):
    with wavefile.open(path, "rb") as w:
        assert w.getframerate() == SR and w.getnchannels() == 2 and w.getsampwidth() == 2
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, 2)


def write_wav(path, data):
    with wavefile.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(np.ascontiguousarray(data, dtype=np.int16).tobytes())


def match_loudness(audio):
    """Scale to TARGET_RMS_DB so the motifs sit at the same level back to back; never past -0.3 dBFS peak."""
    a = audio.astype(np.float64) / 32768
    rms, peak = math.sqrt(float((a ** 2).mean())), float(np.abs(a).max())
    gain = min(10 ** (TARGET_RMS_DB / 20) / rms, 10 ** (-0.3 / 20) / peak)
    loud = np.nonzero(np.abs(a).max(axis=1) * gain > 10 ** (-66 / 20))[0]
    end = min(len(a), (loud[-1] if loud.size else 0) + SR // 4)  # drop the silent tail
    return np.round(a[:end] * gain * 32767).astype(np.int16), 20 * math.log10(gain)


def main():
    global BANK
    os.makedirs(OUT, exist_ok=True)
    print("building instrument bank (BRR encoding)...")
    BANK = build_bank()
    parts, listing, t0 = [], [], 0.0
    gap = np.zeros((int(SR * GAP_SECONDS), 2), dtype=np.int16)
    for fn in TRACKS:
        tr, motif = fn()
        path, report = tr.finish(motif)
        print(f"\n{tr.num:02d} {tr.title}\n{report}")
        audio, gain_db = match_loudness(read_wav(path))
        write_wav(path, audio)
        print(f"  loudness matched: {gain_db:+.1f} dB")
        listing.append(f"{int(t0 // 60)}:{t0 % 60:05.2f}  {tr.num:02d} {tr.title}\n           {tr.blurb}\n"
                       f"           motif: {motif}")
        parts += [audio, gap]
        t0 += len(audio) / SR + GAP_SECONDS
    allpath = os.path.join(OUT, "all_motifs.wav")
    data = np.concatenate(parts[:-1])
    write_wav(allpath, data)
    with open(os.path.join(OUT, "all_motifs.txt"), "w", encoding="utf-8") as f:
        f.write("Ten candidate album motifs (all_motifs.wav), start times:\n\n" + "\n\n".join(listing) + "\n")
    print(f"\nall_motifs.wav: {len(data) / SR:.1f} s")


if __name__ == "__main__":
    main()
