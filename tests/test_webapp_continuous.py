#!/usr/bin/env python3
"""Behavioural tests for continuous conversation's pure logic (webapp/components/continuous.js).

The loop itself runs in a thread element in the browser — microphone,
recorder, read-aloud — but what it decides is decided here, without a page:
when a take has ended (the voice-activity detector, fed one level per frame
with the time it was measured), which thread a wake opens, and the per-device
settings and per-thread flags it keeps. The test drives those under Node with
synthetic levels and a scripted localStorage, so the timings are exact.

Standalone like the rest of the suite. Needs `node` on PATH (GitHub's runners
have it); without it the test reports a skip and passes, so the Python-only
suite is never blocked by it.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CONTINUOUS_JS = os.path.join(HERE, "..", "webapp", "components", "continuous.js")
# continuous.js keeps its per-device timeouts through the device store.
DEVICE_STORE_JS = os.path.join(HERE, "..", "webapp", "components", "device-store.js")
COMPONENTS = os.path.join(HERE, "..", "webapp", "components")

HARNESS = r"""
import assert from 'node:assert/strict';
import {
  Vad, VAD_DEFAULTS, rms, pickWakeThread, WAKE_WINDOW_MS,
  modeEntries, isContinuous, setContinuous, touchContinuous, forgetContinuous, MODE_KEY,
  voiceTimeouts, setVoiceTimeouts, DEFAULT_SILENCE_MS, DEFAULT_NO_SPEECH_MS, DEFAULT_MAX_TAKE_MS,
  endedByAra, noteAraOff, ARA_OFF_SKEW_MS,
  takeCue, TAKE_CUES, TAKE_WARN_BEFORE_MS,
  keepThrough, TAIL_KEEP_MS, SLICE_LAG_FACTOR,
} from './continuous.mjs';

// ── A scripted localStorage ──────────────────────────────────────────────────
const store = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => { store.set(k, String(v)); },
  removeItem: (k) => { store.delete(k); },
};

let passed = 0;
function ok(name, fn) { fn(); passed++; console.log('  ok  ' + name); }

// Feed a level for a span of time at a frame rate; returns every event.
const FRAME = 50;
function run(vad, from, to, level) {
  const out = [];
  for (let t = from; t < to; t += FRAME) {
    const ev = vad.feed(typeof level === 'function' ? level(t) : level, t);
    if (ev) out.push({ t, ...ev });
  }
  return out;
}
const QUIET = 0.004;
const SPEECH = 0.15;

// ── The detector ─────────────────────────────────────────────────────────────
ok('a pause end carries the last voiced frame', () => {
  const vad = new Vad({ silenceMs: 2500, noSpeechMs: 8000 });
  run(vad, 0, 1000, QUIET);
  run(vad, 1000, 3000, SPEECH);
  const evs = run(vad, 3000, 7000, QUIET);
  assert.equal(evs.length, 1);
  assert.equal(evs[0].reason, 'silence');
  assert.equal(evs[0].lastVoiceAt, 2950);
});

ok('keepThrough drops the slices that hold only the closing pause', () => {
  // 250 ms slices from t=250; last voice at 2950, a 2.5 s pause after it.
  const stamps = [];
  for (let t = 250; t <= 5500; t += 250) stamps.push(t);
  const keep = keepThrough(stamps, 2950);
  // Every slice up to the first that arrived TAIL_KEEP_MS after the voice.
  assert.equal(stamps[keep - 1], 3750);
  assert.ok(stamps[keep - 1] >= 2950 + TAIL_KEEP_MS);
  assert.ok(stamps[keep - 2] < 2950 + TAIL_KEEP_MS);
  assert.ok(keep < stamps.length);
  // Unknown end (✓, ➤, the cap): everything stays.
  assert.equal(keepThrough(stamps, null), stamps.length);
  assert.equal(keepThrough(stamps, undefined), stamps.length);
  // No slice that late yet: everything stays.
  assert.equal(keepThrough([250, 500, 750], 600), 3);
  assert.equal(keepThrough([], 600), 0);
});

ok('keepThrough cuts nothing when slices came late or coalesced', () => {
  const opts = { sliceMs: 250, startedAt: 0 };
  // Regular delivery: cut as usual.
  const regular = [];
  for (let t = 250; t <= 5500; t += 250) regular.push(t);
  assert.equal(regular[keepThrough(regular, 2950, undefined, opts) - 1], 3750);
  // A busy page: one slice a second late before the cut — whole take.
  const late = regular.filter((t) => t !== 2500 && t !== 2750 && t !== 3000);
  assert.equal(keepThrough(late, 2950, undefined, opts), late.length);
  // A late first slice (the gap from the recorder's start counts too).
  const slow = regular.slice(3);
  assert.equal(keepThrough(slow, 2950, undefined, opts), slow.length);
  // A gap only after the cut does not matter: nothing past it is kept anyway.
  const after = regular.filter((t) => t !== 4500 && t !== 4750);
  assert.equal(after[keepThrough(after, 2950, undefined, opts) - 1], 3750);
  // Exactly SLICE_LAG_FACTOR timeslices apart still counts as regular.
  const edge = [250, 250 + 250 * SLICE_LAG_FACTOR, 1000, 1250, 1500];
  assert.equal(keepThrough(edge, 600, undefined, opts), 4);
});

ok('speech then a pause of silenceMs ends the take', () => {
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000 });
  let evs = run(vad, 0, 1000, QUIET);
  assert.deepEqual(evs, []);
  evs = run(vad, 1000, 3000, SPEECH);
  assert.equal(evs.length, 1);
  assert.equal(evs[0].type, 'speech');
  // Confirmed after minSpeechMs of level, not on the first loud frame.
  assert.ok(evs[0].t >= 1000 + VAD_DEFAULTS.minSpeechMs, `speech at ${evs[0].t}`);
  assert.equal(vad.state, 'speaking');
  assert.ok(vad.heard);
  evs = run(vad, 3000, 6000, QUIET);
  assert.equal(evs.length, 1);
  assert.equal(evs[0].type, 'end');
  assert.equal(evs[0].reason, 'silence');
  // Counted from the last voiced frame (2950): ends 1500 ms after it.
  assert.equal(evs[0].t, 2950 + 1500);
  assert.equal(vad.state, 'done');
});

ok('pauses shorter than silenceMs keep the take open', () => {
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000 });
  run(vad, 0, 500, QUIET);
  // Speak 1 s, pause 1 s, speak 1 s, pause 1.2 s, speak — never 1.5 s quiet.
  const level = (t) => {
    if (t < 1500) return SPEECH;
    if (t < 2500) return QUIET;
    if (t < 3500) return SPEECH;
    if (t < 4700) return QUIET;
    if (t < 5500) return SPEECH;
    return QUIET;
  };
  const evs = run(vad, 500, 9000, level);
  assert.deepEqual(evs.map((e) => e.type), ['speech', 'end']);
  assert.equal(evs[1].t, 5450 + 1500);
});

ok('no speech closes the mic after noSpeechMs, not before', () => {
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000 });
  let evs = run(vad, 0, 7950, QUIET);
  assert.deepEqual(evs, []);
  evs = run(vad, 7950, 9000, QUIET);
  assert.equal(evs.length, 1);
  assert.equal(evs[0].type, 'timeout');
  assert.equal(evs[0].t, 8000);
  assert.equal(vad.heard, false);
  // Done is done: no further events.
  assert.deepEqual(run(vad, 9000, 12000, SPEECH), []);
});

ok('the timeout counts from the first frame, whenever that comes', () => {
  const vad = new Vad({ noSpeechMs: 3000 });
  const evs = run(vad, 100000, 104000, QUIET);
  assert.deepEqual(evs.map((e) => [e.type, e.t]), [['timeout', 103000]]);
});

ok('the warm-up (the chime) is not speech, and seeds the floor from its quietest frame', () => {
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 4000 });
  // A loud chime for 200 ms, then the quiet room.
  const evs = run(vad, 0, 5000, (t) => (t < 200 ? 0.5 : QUIET));
  assert.deepEqual(evs.map((e) => e.type), ['timeout']);
  assert.ok(vad.floor < 0.01, `floor ${vad.floor}`);
});

ok('a click shorter than minSpeechMs is not speech', () => {
  const vad = new Vad({ noSpeechMs: 3000 });
  const evs = run(vad, 0, 4000, (t) => (t >= 1000 && t < 1050 ? 0.6 : QUIET));
  assert.deepEqual(evs.map((e) => e.type), ['timeout']);
});

ok('a steady noisy room is learned, and speech above it is still heard', () => {
  const NOISE = 0.03; // well above minLevel: a fan, a car
  const vad = new Vad({ silenceMs: 1000, noSpeechMs: 6000 });
  let evs = run(vad, 0, 2000, NOISE);
  assert.deepEqual(evs, [], 'the noise itself is not speech');
  assert.ok(Math.abs(vad.floor - NOISE) < 0.005, `floor ${vad.floor}`);
  assert.ok(vad.threshold() > NOISE);
  evs = run(vad, 2000, 3000, 0.2);
  assert.deepEqual(evs.map((e) => e.type), ['speech']);
  // Back to the noise: that is silence here, and the take ends.
  evs = run(vad, 3000, 5000, NOISE);
  assert.deepEqual(evs.map((e) => [e.type, e.reason]), [['end', 'silence']]);
});

ok('the floor follows a room that grows quieter quickly, and a louder one slowly', () => {
  const vad = new Vad({ noSpeechMs: 60000 });
  run(vad, 0, 1000, 0.02);
  const before = vad.floor;
  run(vad, 1000, 1500, 0.003);
  assert.ok(vad.floor < 0.005, `down quickly: ${vad.floor}`);
  const low = vad.floor;
  // Slightly louder, below the threshold: crept towards, not jumped to.
  run(vad, 1500, 1600, 0.006);
  assert.ok(vad.floor > low && vad.floor < 0.006, `up slowly: ${vad.floor}`);
  assert.ok(before > 0.015);
});

ok('a take that never falls silent ends at the length cap', () => {
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000, maxMs: 10000 });
  run(vad, 0, 500, QUIET);
  // Speech has gaps between words: 250 ms of voice, 100 ms between.
  const evs = run(vad, 500, 20000, (t) => ((t % 350) < 250 ? SPEECH : QUIET));
  // (The default warning lead, 30 s, is not shorter than this cap: no
  // warning, which would sound at the very start.)
  assert.deepEqual(evs.map((e) => [e.type, e.reason || '']), [['speech', ''], ['end', 'max']]);
  assert.equal(evs[1].t, 10000);
});

ok('a cap no longer than the warning lead gives no warning at all', () => {
  for (const maxMs of [10000, 30000]) {
    const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000, maxMs });
    const evs = run(vad, 0, maxMs + 1000, (t) => (t >= 500 && (t % 350) < 250 ? SPEECH : QUIET));
    assert.deepEqual(evs.map((e) => [e.type, e.reason || '']), [['speech', ''], ['end', 'max']], `cap ${maxMs}`);
  }
});

ok('a pause that completes exactly at the cap ends the take at the cap, not as a pause', () => {
  // Words until 8500 (last voiced frame 8450), then quiet: the pause of
  // 1500 ms completes at 9950 — the cap's own frame with maxMs 9950.
  const words = (t) => (t >= 500 && t < 8500 && (t % 350) < 250 ? SPEECH : QUIET);
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000, maxMs: 9950 });
  const evs = run(vad, 0, 12000, words);
  assert.deepEqual(evs.map((e) => [e.type, e.reason || '']), [['speech', ''], ['end', 'max']]);
  assert.equal(evs[1].t, 9950);
  // One frame's worth more cap, and the same take ends on its pause.
  const longer = new Vad({ silenceMs: 1500, noSpeechMs: 8000, maxMs: 10000 });
  const more = run(longer, 0, 12000, words);
  assert.deepEqual(more.map((e) => [e.type, e.reason || '', e.t]).slice(1), [['end', 'silence', 9950]]);
});

ok('a frame that comes late, far past the cap, ends the take there: no send, no warning', () => {
  // A throttled timer: speech, then nothing until well past the cap — and
  // that late frame is quiet, long after the last voice.
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000, maxMs: 240000 });
  const talk = (t) => (t >= 500 && (t % 350) < 250 ? SPEECH : QUIET);
  let evs = run(vad, 0, 2000, talk);
  assert.deepEqual(evs.map((e) => e.type), ['speech']);
  assert.deepEqual(vad.feed(QUIET, 400000), { type: 'end', reason: 'max' });
  assert.equal(vad.state, 'done');
  // The same late frame after the warning was given: the end, all the same.
  const w = new Vad({ silenceMs: 1500, noSpeechMs: 8000, maxMs: 240000 });
  run(w, 0, 2000, talk);
  evs = run(w, 2000, 215000, talk);
  assert.deepEqual(evs.map((e) => e.type), ['warn']);
  assert.deepEqual(w.feed(QUIET, 500000), { type: 'end', reason: 'max' });
});

ok('a frame past the cap before any speech closes the mic as the no-speech window does', () => {
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000, maxMs: 240000 });
  run(vad, 0, 400, QUIET);
  assert.deepEqual(vad.feed(QUIET, 300000), { type: 'timeout' });
});

ok('the warning tone comes once, half a minute before the cap', () => {
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000, maxMs: 240000 });
  run(vad, 0, 500, QUIET);
  const evs = run(vad, 500, 250000, (t) => ((t % 350) < 250 ? SPEECH : QUIET));
  assert.deepEqual(evs.map((e) => [e.type, e.reason || '']), [['speech', ''], ['warn', ''], ['end', 'max']]);
  assert.equal(evs[1].t, 210000);
  assert.equal(evs[2].t, 240000);
});

ok('a take that ends on a pause before the warning hears no warning', () => {
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000, maxMs: 240000 });
  run(vad, 0, 500, QUIET);
  const evs = run(vad, 500, 60000, (t) => (t < 20000 && (t % 350) < 250 ? SPEECH : QUIET));
  assert.deepEqual(evs.map((e) => e.type), ['speech', 'end']);
});

ok('the default length cap is four minutes, the warning at three and a half', () => {
  assert.equal(DEFAULT_MAX_TAKE_MS, 240000);
  assert.equal(DEFAULT_MAX_TAKE_MS - TAKE_WARN_BEFORE_MS, 210000);
  assert.equal(VAD_DEFAULTS.maxMs, DEFAULT_MAX_TAKE_MS);
});

ok('a room that gets louder for good is not speech, and no take ends in it', () => {
  // Quiet 2 s, then a fan: a constant level well above the old threshold.
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000 });
  const FAN = 0.05;
  const evs = run(vad, 0, 30000, (t) => (t < 2000 ? QUIET : FAN));
  // It looks like speech at first, is retracted once it has held flat with
  // no dip for stepMs, and the open mic closes when the no-speech window
  // does — ending 'unsure', for review: a guess is never sent.
  assert.deepEqual(evs.map((e) => [e.type, e.reason || '']), [['speech', ''], ['noise', ''], ['end', 'unsure']]);
  assert.equal(evs[1].t, 2000 + VAD_DEFAULTS.stepMs);
  assert.equal(evs[2].t, 8000);
  assert.equal(vad.heard, false);
  assert.ok(Math.abs(vad.floor - FAN) < 0.005, `floor ${vad.floor}`);
});

ok('a noise step after the no-speech window closes the mic at once', () => {
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 4000 });
  const evs = run(vad, 0, 30000, (t) => (t < 3000 ? QUIET : 0.05));
  assert.deepEqual(evs.map((e) => [e.type, e.reason || '', e.t]), [['speech', '', 3150], ['end', 'unsure', 6000]]);
});

ok('a steady fan hum (a little ripple, no dips) is retracted as the room', () => {
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 20000 });
  const fan = (t) => (t < 1000 ? QUIET : 0.05 + 0.01 * Math.sin(t / 37));
  const evs = run(vad, 0, 10000, fan);
  assert.deepEqual(evs.map((e) => e.type), ['speech', 'noise']);
  assert.equal(evs[1].t, 1000 + VAD_DEFAULTS.stepMs);
  assert.ok(vad.threshold() > 0.06, `threshold ${vad.threshold()}`);
});

ok('compressed speech with no dips but a voice-like swing is kept, and sent on silence', () => {
  // A gain control holding fluent speech at 0.03..0.15: never below the
  // threshold for 5 s, but never flat either.
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000 });
  const evs = run(vad, 0, 12000, (t) => (t >= 1000 && t < 6000 ? 0.03 + 0.12 * Math.abs(Math.sin(t / 130)) : QUIET));
  assert.deepEqual(evs.map((e) => [e.type, e.reason || '']), [['speech', ''], ['end', 'silence']]);
  assert.ok(evs[1].t >= 6000 + 1500 - FRAME && evs[1].t <= 6000 + 1500 + FRAME, `end at ${evs[1].t}`);
  assert.equal(vad.heard, true);
});

ok('late, flat-ish speech taken back as the room still ends for review, not as a timeout', () => {
  // Starts at 6 s, squeezed to 0.05..0.08 (steady enough to pass for a fan),
  // then silence: when the no-speech window closes, the take is reviewed.
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000 });
  const evs = run(vad, 0, 14000, (t) => (t >= 6000 && t < 10000 ? 0.05 + 0.03 * Math.abs(Math.sin(t / 130)) : QUIET));
  const types = evs.map((e) => [e.type, e.reason || '']);
  assert.deepEqual(types, [['speech', ''], ['end', 'unsure']]);
  assert.equal(evs[1].t, 6000 + VAD_DEFAULTS.stepMs);
});

ok('a room that gets louder mid-sentence: the floor follows, the take still ends on silence', () => {
  const vad = new Vad({ silenceMs: 1500, noSpeechMs: 8000 });
  run(vad, 0, 500, QUIET);
  // Speech with gaps for 2 s, then a fan starts under it and stays.
  const FAN = 0.05;
  const level = (t) => {
    if (t < 2500) return (t % 350) < 250 ? SPEECH : QUIET;
    return FAN;
  };
  const evs = run(vad, 500, 20000, level);
  const types = evs.map((e) => [e.type, e.reason || '']);
  assert.deepEqual(types, [['speech', ''], ['end', 'silence']]);
  // Not at the cap: once the fan is the floor, the speaker is silent. The
  // run that began on the last word swings (speech, then the fan), so it
  // is not taken for the room; the next stepMs, all fan, is.
  assert.ok(evs[1].t <= 2500 + 2 * VAD_DEFAULTS.stepMs + 1500 + FRAME, `end at ${evs[1].t}`);
});

ok('reset() starts a fresh take', () => {
  const vad = new Vad({ noSpeechMs: 1000 });
  run(vad, 0, 2000, QUIET);
  assert.equal(vad.state, 'done');
  vad.reset();
  assert.equal(vad.state, 'waiting');
  assert.equal(vad.floor, null);
  const evs = run(vad, 5000, 7000, QUIET);
  assert.deepEqual(evs.map((e) => [e.type, e.t]), [['timeout', 6000]]);
});

ok('garbage levels count as silence', () => {
  const vad = new Vad({ noSpeechMs: 1000 });
  const evs = run(vad, 0, 2000, (t) => [NaN, undefined, -1, 'x'][(t / FRAME) % 4]);
  assert.deepEqual(evs.map((e) => e.type), ['timeout']);
});

ok('rms of a block', () => {
  assert.equal(rms([]), 0);
  assert.equal(rms(null), 0);
  assert.equal(rms(new Float32Array([0.5, -0.5, 0.5, -0.5])), 0.5);
  assert.ok(Math.abs(rms([1, 0, 0, 0]) - 0.5) < 1e-9);
});

// ── Which thread a wake opens ────────────────────────────────────────────────
const NOW = 1_800_000_000_000;
const MIN = 60 * 1000;

ok('a wake opens the thread used in the mode most recently within 15 minutes', () => {
  assert.equal(WAKE_WINDOW_MS, 15 * MIN);
  const entries = {
    a: { on: true, at: NOW - 10 * MIN },
    b: { on: true, at: NOW - 2 * MIN },
    c: { on: true, at: NOW - 40 * MIN },
  };
  assert.equal(pickWakeThread(entries, NOW), 'b');
});

ok('nothing within the window: a new thread (null)', () => {
  assert.equal(pickWakeThread({ a: { on: true, at: NOW - 16 * MIN } }, NOW), null);
  assert.equal(pickWakeThread({}, NOW), null);
  assert.equal(pickWakeThread(null, NOW), null);
});

ok('the window is inclusive at fifteen minutes', () => {
  assert.equal(pickWakeThread({ a: { on: true, at: NOW - 15 * MIN } }, NOW), 'a');
  assert.equal(pickWakeThread({ a: { on: true, at: NOW - 15 * MIN - 1 } }, NOW), null);
});

ok('a thread switched off right after use is still the one the user was talking to', () => {
  const entries = { a: { on: false, at: NOW - MIN }, b: { on: true, at: NOW - 5 * MIN } };
  assert.equal(pickWakeThread(entries, NOW), 'a');
});

ok('unusable entries are skipped; a future stamp counts as now', () => {
  const entries = {
    bad1: { on: true, at: 'x' },
    bad2: { on: true },
    bad3: null,
    future: { on: true, at: NOW + 5 * MIN },
    a: { on: true, at: NOW - MIN },
  };
  assert.equal(pickWakeThread(entries, NOW), 'future');
  assert.equal(pickWakeThread({ bad1: entries.bad1, bad3: null }, NOW), null);
});

ok('a custom window', () => {
  assert.equal(pickWakeThread({ a: { on: true, at: NOW - 2 * MIN } }, NOW, MIN), null);
});

// ── The stored per-thread mode ───────────────────────────────────────────────
ok('mode flags round-trip through storage and feed the wake choice', () => {
  store.clear();
  assert.deepEqual(modeEntries(), {});
  assert.equal(isContinuous('t1'), false);
  setContinuous('t1', true, NOW - 20 * MIN);
  setContinuous('t2', true, NOW - 3 * MIN);
  assert.equal(isContinuous('t1'), true);
  assert.equal(pickWakeThread(modeEntries(), NOW), 't2');
  touchContinuous('t1', NOW - MIN);
  assert.equal(pickWakeThread(modeEntries(), NOW), 't1');
  setContinuous('t1', false, NOW);
  assert.equal(isContinuous('t1'), false);
  assert.equal(modeEntries().t1.at, NOW - MIN, 'switching off keeps the last use');
  // A thread not in the mode is not stamped by a touch.
  touchContinuous('t1', NOW);
  assert.equal(modeEntries().t1.at, NOW - MIN);
  touchContinuous('nope', NOW);
  assert.equal(modeEntries().nope, undefined);
  setContinuous('', true);
  assert.equal(Object.keys(modeEntries()).length, 2);
});

ok('a thread found gone is forgotten, and no wake goes back to it', () => {
  store.clear();
  setContinuous('gone', true, NOW - MIN);
  setContinuous('older', true, NOW - 5 * MIN);
  assert.equal(pickWakeThread(modeEntries(), NOW), 'gone');
  forgetContinuous('gone');
  assert.equal(modeEntries().gone, undefined);
  assert.equal(pickWakeThread(modeEntries(), NOW), 'older');
  forgetContinuous('never-there');
  forgetContinuous('');
  assert.deepEqual(Object.keys(modeEntries()), ['older']);
});

ok('the stored map keeps the 50 most recently used threads', () => {
  store.clear();
  for (let i = 0; i < 60; i++) setContinuous(`t${i}`, true, NOW - (60 - i) * 1000);
  const ids = Object.keys(modeEntries());
  assert.equal(ids.length, 50);
  assert.ok(!ids.includes('t0') && ids.includes('t59'));
});

ok('a corrupt stored map reads as empty', () => {
  store.set(MODE_KEY, '{nope');
  assert.deepEqual(modeEntries(), {});
  store.set(MODE_KEY, '[1,2]');
  assert.deepEqual(modeEntries(), {});
});

// ── Voice settings ───────────────────────────────────────────────────────────
ok('voice timeouts default, store, and clamp', () => {
  store.clear();
  assert.deepEqual(voiceTimeouts(), { silenceMs: DEFAULT_SILENCE_MS, noSpeechMs: DEFAULT_NO_SPEECH_MS, maxMs: DEFAULT_MAX_TAKE_MS });
  assert.equal(DEFAULT_SILENCE_MS, 1500);
  assert.equal(DEFAULT_NO_SPEECH_MS, 8000);
  const M = DEFAULT_MAX_TAKE_MS;
  assert.deepEqual(setVoiceTimeouts({ silenceMs: 2000 }), { silenceMs: 2000, noSpeechMs: 8000, maxMs: M });
  assert.deepEqual(setVoiceTimeouts({ noSpeechMs: 12000 }), { silenceMs: 2000, noSpeechMs: 12000, maxMs: M });
  assert.deepEqual(setVoiceTimeouts({ silenceMs: 10, noSpeechMs: 999999 }), { silenceMs: 500, noSpeechMs: 30000, maxMs: M });
  // The length cap: minutes, from one to thirty.
  assert.equal(setVoiceTimeouts({ maxMs: 300000 }).maxMs, 300000);
  assert.equal(setVoiceTimeouts({ maxMs: 5000 }).maxMs, 60000);
  assert.equal(setVoiceTimeouts({ maxMs: 99 * 60000 }).maxMs, 30 * 60000);
  assert.equal(setVoiceTimeouts({ maxMs: NaN }).maxMs, M);
  // Nonsense falls back to the defaults rather than to zero.
  assert.deepEqual(setVoiceTimeouts({ silenceMs: NaN, noSpeechMs: -3 }),
    { silenceMs: DEFAULT_SILENCE_MS, noSpeechMs: DEFAULT_NO_SPEECH_MS, maxMs: DEFAULT_MAX_TAKE_MS });
  store.set('retinue-voice-silence-ms', 'abc');
  assert.equal(voiceTimeouts().silenceMs, DEFAULT_SILENCE_MS);
});

ok('a blocked storage gives the defaults and never throws', () => {
  const saved = globalThis.localStorage;
  globalThis.localStorage = {
    getItem() { throw new Error('blocked'); },
    setItem() { throw new Error('blocked'); },
  };
  try {
    assert.deepEqual(voiceTimeouts(), { silenceMs: DEFAULT_SILENCE_MS, noSpeechMs: DEFAULT_NO_SPEECH_MS, maxMs: DEFAULT_MAX_TAKE_MS });
    assert.deepEqual(modeEntries(), {});
    setContinuous('x', true);
    assert.equal(isContinuous('x'), false);
    setVoiceTimeouts({ silenceMs: 2000 });
  } finally {
    globalThis.localStorage = saved;
  }
});

// ── Ara ends the mode (conversation-push.py --end-continuous) ───────────────
ok('Ara ending the mode switches off a thread turned on before her stamp', () => {
  store.clear();
  const on = Date.parse('2026-11-12T10:00:00Z');
  setContinuous('t9', true, on);
  const stamp = '2026-11-12T10:05:00+00:00';
  assert.equal(endedByAra(modeEntries().t9, stamp), true);
});
ok('a device clock a little ahead of the server still ends it', () => {
  store.clear();
  const stamp = '2026-11-12T10:05:00+00:00';
  setContinuous('t9', true, Date.parse(stamp) + ARA_OFF_SKEW_MS - 1000);
  assert.equal(endedByAra(modeEntries().t9, stamp), true);
});
ok('each stamp acts once: switched on again afterwards, the mode stays on', () => {
  store.clear();
  const stamp = '2026-11-12T10:05:00+00:00';
  setContinuous('t9', true, Date.parse('2026-11-12T10:00:00Z'));
  assert.equal(endedByAra(modeEntries().t9, stamp), true);
  setContinuous('t9', false);
  noteAraOff('t9', stamp);
  // The user taps the loop button again, seconds later (within the skew).
  setContinuous('t9', true, Date.parse(stamp) + 5000);
  assert.equal(modeEntries().t9.offSeen, stamp, 'toggling keeps what was seen');
  assert.equal(endedByAra(modeEntries().t9, stamp), false);
  // A later request from Ara is a new stamp, and acts again.
  assert.equal(endedByAra(modeEntries().t9, '2026-11-12T10:30:00+00:00'), true);
});
ok('no stamp, a bad stamp, or a thread not in the mode: nothing to end', () => {
  store.clear();
  setContinuous('t9', true, 1000);
  assert.equal(endedByAra(modeEntries().t9, ''), false);
  assert.equal(endedByAra(modeEntries().t9, 'not a date'), false);
  setContinuous('t9', false);
  assert.equal(endedByAra(modeEntries().t9, '2026-11-12T10:05:00+00:00'), false);
  assert.equal(endedByAra(undefined, '2026-11-12T10:05:00+00:00'), false);
});

// ── Take cues: heard, not seen ───────────────────────────────────────────────
ok('a take whose send went through to Ara gets the gong', () => {
  assert.equal(takeCue({ sent: true, kept: true }), 'sent');
  assert.equal(takeCue({ sent: true, kept: false }), 'sent');
});

ok('a take kept for review without a tap (length cap, unsure, page hidden) gets the whistle', () => {
  assert.equal(takeCue({ sent: false, kept: true }), 'kept');
});

ok('a take meant to go whose send turned back, its transcript in the box, gets the whistle', () => {
  assert.equal(takeCue({ sent: false, kept: true }), 'kept');
  // …and one whose transcription failed, with nothing in the box, none.
  assert.equal(takeCue({ sent: false, kept: false }), null);
});

ok('a take dropped (nobody spoke, ✕) or ended by ✓ gets no cue', () => {
  assert.equal(takeCue({ sent: false, kept: false }), null);
  assert.equal(takeCue({ sent: false, kept: true, byTouch: true }), null);
  assert.equal(takeCue(), null);
});

ok('the two cues differ in pitch, so they are told apart by ear', () => {
  assert.ok(TAKE_CUES.sent[0].freq < 500 && TAKE_CUES.kept[0].freq > 1000);
  assert.ok(TAKE_CUES.kept.every((n) => n.to > n.freq), 'the whistle rises');
});

console.log(`${passed} checks passed`);
process.exit(0);
"""


# A second harness drives the thread element itself (conversation.js), with a
# scripted DOM and a Web Audio that notes which cue played: the gong comes
# only once a take's send went through, never while it is on the wire, and a
# take whose send turned back gets the whistle with its transcript kept.
THREAD_HARNESS = r"""
import assert from 'node:assert/strict';

// ── A scripted DOM (as in test_webapp_send_deadline.py) ──────────────────────
const registry = new Map();
class FakeShadow {
  constructor() { this.innerHTML = ''; this.activeElement = null; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
class FakeElement {
  constructor() { this._attrs = new Map(); this._l = new Map(); this.shadowRoot = null; this.isConnected = true; this.style = {}; }
  attachShadow() { this.shadowRoot = new FakeShadow(); return this.shadowRoot; }
  addEventListener(t, f) { if (!this._l.has(t)) this._l.set(t, []); this._l.get(t).push(f); }
  removeEventListener(t, f) { this._l.set(t, (this._l.get(t) || []).filter((g) => g !== f)); }
  dispatchEvent(ev) { for (const f of this._l.get(ev.type) || []) f(ev); return true; }
  getAttribute(n) { return this._attrs.has(n) ? this._attrs.get(n) : null; }
  setAttribute(n, v) {
    const before = this.getAttribute(n);
    this._attrs.set(n, String(v));
    if (this.attributeChangedCallback) this.attributeChangedCallback(n, before, String(v));
  }
  hasAttribute(n) { return this._attrs.has(n); }
  removeAttribute(n) { this._attrs.delete(n); }
  toggleAttribute(n, on) {
    const want = on === undefined ? !this.hasAttribute(n) : !!on;
    if (want) this._attrs.set(n, ''); else this._attrs.delete(n);
    return want;
  }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
globalThis.HTMLElement = FakeElement;
globalThis.customElements = { define: (n, c) => registry.set(n, c), get: (n) => registry.get(n) };
globalThis.document = {
  addEventListener() {}, removeEventListener() {}, createElement: () => new FakeElement(),
  querySelector() { return null; }, getElementById() { return null; },
  hidden: false, visibilityState: 'visible', body: { appendChild() {} },
  documentElement: { dataset: {} },
};
globalThis.window = globalThis;
globalThis.innerHeight = 800;
globalThis.location = { hash: '', pathname: '/', search: '', href: 'http://dash/' };
globalThis.addEventListener = () => {};
globalThis.removeEventListener = () => {};
globalThis.history = { length: 1, pushState() {}, replaceState() {}, back() {} };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
globalThis.localStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
globalThis.sessionStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node', mediaDevices: null }, configurable: true });
globalThis.CustomEvent = class { constructor(t, i = {}) { this.type = t; this.detail = i.detail; } };

// ── Web Audio that notes which cue played, by its first note's pitch ────────
const cues = [];
const PITCH = { 392: 'sent', 1100: 'kept', 660: 'warn' };
class FakeAudioContext {
  constructor() { this.state = 'running'; this.currentTime = 0; this.destination = {}; }
  resume() { return Promise.resolve(); }
  createOscillator() {
    return {
      type: '',
      frequency: {
        // Each note's start: a cue's first note is at offset 0 (t0 = 0.02).
        setValueAtTime(f, at) { if (Math.abs(at - 0.02) < 1e-9 && PITCH[f]) cues.push(PITCH[f]); },
        exponentialRampToValueAtTime() {},
      },
      connect: (g) => g, start() {}, stop() {},
    };
  }
  createGain() {
    return { gain: { setValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect: (d) => d };
  }
}
globalThis.AudioContext = FakeAudioContext;

const tick = () => new Promise((r) => setTimeout(r, 0));
async function until(cond, what) {
  for (let i = 0; i < 200 && !cond(); i++) await tick();
  assert.ok(cond(), what);
}

// ── The gateway: a thread, transcription, and a reply POST held by the test ─
const A = 'a'.repeat(32);
const thread = { id: A, title: 'Loop', pending: false, model: '', messages: [
  { role: 'user', text: 'Earlier', ts: '2026-11-20T10:00:00Z' },
  { role: 'assistant', text: 'Answer', ts: '2026-11-20T10:00:05Z' },
] };
let transcript = 'Wie wird das Wetter morgen?';
let transcribeFails = false;
let uploaded = null; // the last audio sent to be transcribed
let postAnswer = null;   // settles the held POST: (ok: boolean) => void
let posts = 0;
const answer = (body) => Promise.resolve({ ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)) });
globalThis.fetch = (url, opts = {}) => {
  const method = opts.method || 'GET';
  if (url === `/conversations/${A}` && method === 'GET') return answer(thread);
  if (url === `/conversations/${A}/messages` && method === 'POST') {
    posts++;
    const body = JSON.parse(opts.body);
    return new Promise((resolve) => {
      postAnswer = (good) => {
        postAnswer = null;
        if (!good) return resolve({ ok: false, status: 502, json: async () => ({}) });
        thread.messages.push({ role: 'user', text: body.message.trim(), ts: new Date().toISOString() });
        resolve({ ok: true, status: 200, json: async () => JSON.parse(JSON.stringify({ ...thread, pending: true })) });
      };
    });
  }
  if (url === '/conversation-models') return answer({ models: [] });
  if (url.startsWith('/conversations/transcribe') && method === 'POST') {
    uploaded = opts && opts.body;
    if (transcribeFails) return Promise.resolve({ ok: false, status: 500, json: async () => ({}) });
    return answer({ text: transcript });
  }
  return answer({});
};

await import('./conversation.js');
const Conv = registry.get('retinue-conversation');
const el = new Conv();
el._attrs.set('conversation-id', A);
el._attrs.set('no-autofocus', '');
el.connectedCallback();
await until(() => el.thread, 'the thread is read');
const draftText = () => { el.render(); const m = el.shadowRoot.innerHTML.match(/<textarea[^>]*>([\s\S]*?)<\/textarea>/); return m ? m[1] : ''; };

// One take of the loop ends with `intent` ('send': a pause; 'review': the cap).
const take = (intent) => {
  cues.length = 0;
  el._contRec = true;
  el._recChunks = [new Blob(['audio'], { type: 'audio/webm' })];
  el._recIntent = intent;
  return el._onRecordingStopped(A, null, '', null);
};

let passed = 0;
async function ok(name, fn) { await fn(); passed++; console.log('  ok  ' + name); }

await ok('the gong sounds once the send went through, not while it is on the wire', async () => {
  const job = take('send');
  await until(() => postAnswer, 'the take went on the wire');
  assert.deepEqual(cues, [], 'no cue while transcribed but not yet sent');
  postAnswer(true);
  await job;
  assert.deepEqual(cues, ['sent']);
  assert.ok(!draftText().includes('Wetter'), 'nothing left in the box');
});

await ok('a send that turns back gets the whistle, its transcript kept in the box', async () => {
  transcript = 'Und übermorgen?';
  const job = take('send');
  await until(() => postAnswer, 'the take went on the wire');
  postAnswer(false);
  await job;
  assert.deepEqual(cues, ['kept'], 'never the gong for a take that did not go');
  assert.ok(draftText().includes('Und übermorgen?'), 'the transcript waits in the box');
  el.fill('');
});

await ok('a transcription that fails leaves nothing in the box, and no cue', async () => {
  transcribeFails = true;
  const n = posts;
  await take('send');
  transcribeFails = false;
  assert.equal(posts, n, 'nothing was sent');
  assert.deepEqual(cues, []);
});

await ok('a take kept for review (the length cap) gets the whistle at once', async () => {
  transcript = 'Ein langer Monolog';
  const n = posts;
  const job = take('review');
  assert.deepEqual(cues, ['kept'], 'played as the recording stops');
  await job;
  assert.equal(posts, n, 'never sent');
  assert.deepEqual(cues, ['kept'], 'and only once');
});

await ok('a take ended on a pause uploads no audio from the closing pause', async () => {
  transcript = 'Eins, zwei, drei';
  el._contRec = true;
  // 250 ms slices; the last voice at 2950, the pause ran on to 5500.
  const slices = [], stamps = [];
  for (let t = 250; t <= 5500; t += 250) { slices.push(new Blob(['s' + t], { type: 'audio/webm' })); stamps.push(t); }
  el._recChunks = slices;
  el._recStamps = stamps;
  el._recLastVoiceAt = 2950;
  el._recIntent = 'send';
  const job = el._onRecordingStopped(A, null, '', null);
  await until(() => postAnswer, 'the take went on the wire');
  postAnswer(true);
  await job;
  const text = await uploaded.text();
  assert.ok(text.endsWith('s3750'), `cut just after the margin: ${text.slice(-12)}`);
  assert.ok(!text.includes('s4000'), 'nothing of the pause beyond it');
  assert.equal(el._recLastVoiceAt, null, 'reset for the next take');
});

// ── Through the real recorder path: getUserMedia → MediaRecorder slices →
// the detector's end → the upload ────────────────────────────────────────────
class FakeRecorder {
  constructor(stream) { this.stream = stream; this.state = 'inactive'; this.mimeType = 'audio/webm'; this._l = {}; }
  addEventListener(t, fn) { (this._l[t] = this._l[t] || []).push(fn); }
  emit(t, e = {}) { (this._l[t] || []).forEach((fn) => fn(e)); }
  start() { this.state = 'recording'; FakeRecorder.last = this; }
  stop() { this.state = 'inactive'; setTimeout(() => this.emit('stop'), 0); }
  slice(body) { this.emit('dataavailable', { data: new Blob([body], { type: 'audio/webm' }) }); }
}
const fakeStream = { getTracks: () => [{ stop() {} }] };

// Opens a take the way the mic button does, outside the loop's own meter:
// the test feeds the detector's events in itself, at times it controls.
async function openTake() {
  globalThis.MediaRecorder = FakeRecorder;
  navigator.mediaDevices = { getUserMedia: async () => fakeStream };
  el._contOn = () => false;
  // The live waveform draws on animation frames, which Node has not.
  el._wave.start = () => {};
  el._wave.stop = () => {};
  await el._startRecording();
  assert.equal(el._recState, 'recording', el._attachError);
  return FakeRecorder.last;
}
// Each slice arrives at the clock time given.
const realNow = Date.now;
function sliceAt(mr, t, body) { Date.now = () => t; try { mr.slice(body); } finally { Date.now = realNow; } }

await ok('recorder slices and the detector\'s pause end cut the upload after the voice', async () => {
  transcript = 'Eins, zwei, drei';
  const mr = await openTake();
  el._contRec = true;
  for (let t = 250; t <= 5500; t += 250) sliceAt(mr, t, 's' + t);
  el._onVad({ type: 'end', reason: 'silence', lastVoiceAt: 2950 }, mr);
  await until(() => postAnswer, 'the take went on the wire');
  postAnswer(true);
  await until(() => el._recState === 'idle' && !postAnswer, 'the take is done');
  await new Promise((r) => setTimeout(r, 20));
  const text = await uploaded.text();
  assert.ok(text.endsWith('s3750'), `cut after the margin: ${text.slice(-12)}`);
  assert.ok(!text.includes('s4000'));
});

await ok('a pause end queued behind a tap on ➤ does not cut the take', async () => {
  transcript = 'Von Hand gesendet';
  const mr = await openTake();
  el._contRec = true;
  for (let t = 250; t <= 2000; t += 250) sliceAt(mr, t, 's' + t);
  el._finishRecording('send');
  // The detector's tick that was already on its way.
  el._onVad({ type: 'end', reason: 'silence', lastVoiceAt: 300 }, mr);
  await until(() => postAnswer, 'the take went on the wire');
  postAnswer(true);
  await until(() => el._recState === 'idle' && !postAnswer, 'the take is done');
  await new Promise((r) => setTimeout(r, 20));
  const text = await uploaded.text();
  assert.ok(text.endsWith('s2000'), `uploaded whole: ${text}`);
  delete el._contOn;
});

await ok('a take not ended by the detector (the cap, ✓, ➤) uploads all of it', async () => {
  transcript = 'Ein langer Monolog';
  el._contRec = true;
  el._recChunks = [new Blob(['a'], { type: 'audio/webm' }), new Blob(['b'], { type: 'audio/webm' })];
  el._recStamps = [250, 500];
  el._recLastVoiceAt = null;
  el._recIntent = 'review';
  await el._onRecordingStopped(A, null, '', null);
  assert.equal(await uploaded.text(), 'ab');
});

console.log(`${passed} checks passed`);
process.exit(0);
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the continuous.js behaviour test needs it")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        # Node treats a bare .js as CommonJS; the module is ESM, so import a copy
        # (and the directory says so for the device store it imports).
        shutil.copy(CONTINUOUS_JS, os.path.join(tmp, "continuous.mjs"))
        shutil.copy(DEVICE_STORE_JS, os.path.join(tmp, "device-store.js"))
        with open(os.path.join(tmp, "package.json"), "w", encoding="utf-8") as fh:
            fh.write('{"type":"module"}')
        with open(os.path.join(tmp, "harness.mjs"), "w", encoding="utf-8") as fh:
            fh.write(HARNESS)
        proc = subprocess.run([node, "harness.mjs"], cwd=tmp, capture_output=True, text=True)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: continuous.js behaviour test")
            return 1
    with tempfile.TemporaryDirectory() as tmp:
        # The thread and every component it imports, by relative path.
        for name in os.listdir(COMPONENTS):
            if name.endswith(".js"):
                shutil.copy(os.path.join(COMPONENTS, name), os.path.join(tmp, name))
        with open(os.path.join(tmp, "package.json"), "w", encoding="utf-8") as fh:
            fh.write('{"type":"module"}')
        with open(os.path.join(tmp, "harness.mjs"), "w", encoding="utf-8") as fh:
            fh.write(THREAD_HARNESS)
        proc = subprocess.run([node, "harness.mjs"], cwd=tmp, capture_output=True, text=True)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: continuous take cues in the thread")
            return 1
    print("PASS: continuous.js behaviour test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
