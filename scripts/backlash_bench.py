#!/usr/bin/env python3
# YUMI: standalone correctness bench for the bowden backlash take-up state
# machine (ExtruderStepper.note_extrude_dir, klippy/kinematics/extruder.py).
# Pure Python logic: the C side is replaced by a spy that records every
# milestone the firmware would post, so the targets are read exactly as
# kin_extruder.c would receive them. The REAL methods are bound onto a
# minimal fake object, never reimplemented -- a transcription bug here
# cannot hide a real one. Exit 0 = all assertions held.
import math, os, sys, types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'klippy'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__),
                                '..', 'klippy', 'kinematics'))
import extruder  # noqa: E402

FAILS = []
TOTAL = [0]
FLIPS = []


def check(label, cond, detail=''):
    TOTAL[0] += 1
    if not cond:
        FAILS.append('%s%s' % (label, ' -- ' + detail if detail else ''))
    print('%s %s%s' % ('OK  ' if cond else 'FAIL', label,
                       ' (%s)' % detail if detail and not cond else ''))


class SpyLib:
    # Stands in for kin_extruder.c: records (print_time, target, ramp).
    def extruder_backlash_flip(self, sk, print_time, target, ramp):
        FLIPS.append((print_time, target, ramp))


extruder.chelper = types.SimpleNamespace(get_ffi=lambda: (None, SpyLib()))


def make(deduct=0., restart=0., bleed=20., turns=1.):
    es = types.SimpleNamespace()
    es.bowden_length, es.bowden_id, es.filament_d = 900., 1.9, 1.75
    es.bowden_turns, es.backlash_coef = turns, 1.
    es.backlash_deduct, es.backlash_restart = deduct, restart
    es.backlash_bleed = bleed
    es.backlash_speed, es.backlash_accel = 120., 2000.
    es._backlash_target, es._restart_base, es._bleed_left = 0., 0., 0.
    es._backlash_flips, es._last_extrude_time, es._last_ramp = 0, 0., 0.
    es.sk_extruder = None
    for name in ('note_extrude_dir', '_backlash_play', '_backlash_ramp'):
        setattr(es, name, types.MethodType(
            getattr(extruder.ExtruderStepper, name), es))
    return es


def cycles(es, n, extrude_dist=100.):
    # One cycle = a pull (retract direction) then a push (real extrusion).
    FLIPS.clear()
    t = 0.
    pushes = []
    for _ in range(n):
        t += 1.
        es.note_extrude_dir(t, -1., 1.)
        t += 1.
        es.note_extrude_dir(t, +1., extrude_dist)
        pushes.append(FLIPS[-1][1] if FLIPS else None)
    return pushes


# --- Geometry: the play is deduced, never typed -----------------------------
es = make()
play = es._backlash_play()
check('play from geometry: clearance x turned angle',
      abs(play - 0.15 * 2. * math.pi) < 1e-9, 'play=%.6f' % play)
check('ramp honours both declared limits',
      0. < es._backlash_ramp() < 0.2, 'ramp=%.6f s' % es._backlash_ramp())

# --- Baseline: no deduct, no restart -> plain alternation -------------------
es = make()
pushes = cycles(es, 4)
check('baseline: every push returns the offset to zero',
      all(abs(p) < 1e-12 for p in pushes), 'pushes=%s' % (pushes,))
check('baseline: every pull claims the whole play',
      all(abs(f[1] + play) < 1e-9 for f in FLIPS[0::2]),
      'pulls=%s' % ([f[1] for f in FLIPS[0::2]],))

# --- DEDUCT must hold on EVERY cycle, not just the first --------------------
# Its whole purpose (see its comment in extruder.py): "le decalage se repose
# a -deduct pendant l'impression au lieu de revenir a zero". A mechanism that
# reverts to plain behaviour after one reversal cannot be felt on a print --
# which is exactly what was reported from the bench (Nicolas, 2026-11-07:
# settings were applied, no improvement was ever felt).
es = make(deduct=0.2)
pushes = cycles(es, 5)
check('DEDUCT: the offset rests at -deduct on every cycle, not only the first',
      all(abs(p - (-0.2)) < 1e-9 for p in pushes), 'pushes=%s' % (pushes,))

# --- RESTART must be added on every restart ---------------------------------
es = make(deduct=0.2, restart=0.3)
pushes = cycles(es, 5)
expected = [round(0.3 * (i + 1) - 0.2, 6) for i in range(5)]
check('RESTART: the extra length is added on every restart',
      all(abs(p - e) < 1e-9 for p, e in zip(pushes, expected)),
      'pushes=%s expected=%s' % ([round(p, 6) for p in pushes], expected))
check('RESTART: the deposited total grows by restart per cycle',
      abs(es._restart_base - 1.5) < 1e-9,
      '_restart_base=%.6f expected=1.500000' % es._restart_base)

# --- Known limitation, asserted so it stays VISIBLE -------------------------
# RESTART currently lives inside the branch gated by DEDUCT > 0, so it does
# nothing on its own. Whether that gating is intended is an open question for
# the owner -- it is asserted here rather than left silent, so that changing
# it has to change this bench too.
es = make(deduct=0., restart=0.3)
cycles(es, 3)
check('known limitation: RESTART alone (DEDUCT=0) is inert -- open question',
      es._restart_base == 0., '_restart_base=%.6f' % es._restart_base)

# --- Feature off: the stock path is untouched ------------------------------
es = make()
es.bowden_length = 0.
check('feature off: no play, no milestone target beyond zero',
      es._backlash_play() == 0.)

print()
if FAILS:
    print('FAILED (%d/%d):' % (len(FAILS), TOTAL[0]))
    for f in FAILS:
        print('  - %s' % f)
    sys.exit(1)
print('ALL OK (%d checks)' % TOTAL[0])
sys.exit(0)
