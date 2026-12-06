"""
frame_rate.py - the phone and the computer agree on the stream's frame rate.

The frame rate set in Configure (tandemd --fps) is a ceiling. Each phone
tells the daemon what it can actually use, and the stream runs at the
highest rate every connected phone can take, never above the ceiling:

    phone -> PC   RATE   JSON {"refresh": [60.0, 120.0],
                               "decoder": [[2772, 1280, 120], ...],
                               "sustained_fps": 45}

  refresh        the refresh rates (Hz) the phone's display offers at its
                 current resolution. Frames beyond the fastest one are never
                 shown: they only cost bandwidth, decoding and bits per
                 shown frame (a blurrier picture).
  decoder        [width, height, fps] triples: the highest rate the phone's
                 hardware H.264 decoder claims (Android's performance
                 points) at that picture size. Optional.
  sustained_fps  sent only after the app measured its decoder falling
                 behind the stream (the decode thread kept waiting for the
                 decoder and the picture had to skip ahead twice): the rate
                 it actually kept up with. Optional.

Why it matters: a stream faster than the phone can decode queues frames
inside the phone's decoder, and every queued frame is delay on the screen.
A stream faster than the display can show is wasted work. Both looked like
"Tandem lags" with a too-high FPS setting.

Rules (phone_limit, effective_fps):
  * Never above the configured rate; phones only ever lower it.
  * The display: at most its fastest refresh rate (rounded, so a 59.94 Hz
    panel still takes 60), never below MEASURED_FLOOR fps.
  * The decoder's claim: the highest rate among the triples whose picture
    is at least as big as the stream's (in 16x16 macroblocks, either way
    round, the way Android's PerformancePoint.covers compares them). Claims
    are conservative, so one is never applied below STATIC_FLOOR fps; the
    measured rate below backs it up.
  * The measured sustained rate, floored at MEASURED_FLOOR fps.
  * With several phones, the slowest one decides; phones that send no RATE
    (older apps) don't limit anything.

The rate is deliberately not lowered further for even pacing (60 fps on a
90 Hz-only panel is shown 1-2-1-2 vsyncs, but 45 fps would add 5.5 ms to
every frame); the app picks a display mode that is a multiple of the rate
where it has one.

A changed rate restarts the encoder through the same settle-and-restart path
as fitting the monitor to the phone (device_fit.DeviceFit), so a SIZE and a
RATE sent together after pairing cost one restart. Older daemons ignore the
frame (unknown frame types are skipped), and the banner's existing "fps"
field carries the rate in use, so older apps follow it too.
"""

import json
from collections import namedtuple

FRAME_RATE = b"RATE"

MAX_REFRESH_RATES = 16
MAX_DECODER_POINTS = 32
MAX_HZ = 1000                   # anything faster in a RATE frame is garbage
MAX_SIDE = 16384
STATIC_FLOOR = 30               # a decoder's claim never lowers below this
MEASURED_FLOOR = 15             # nor does a measured rate below this
# Nothing a phone reports lowers the stream below MEASURED_FLOOR: no panel
# used as a monitor refreshes slower, so a lower refresh rate is a broken (or
# hostile) report, and one phone must not take every viewer down to 1 fps.

PhoneRates = namedtuple("PhoneRates", "refresh decoder sustained")


def _number(value, low, high):
    """True for an int or float (not a bool) in [low, high]."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and low <= value <= high)


def parse_rates(body):
    """PhoneRates from a RATE frame body, or None if it isn't one.

    Entries that don't make sense are skipped rather than failing the whole
    frame, so one odd display mode can't hide the others. Lists are cut to
    MAX_REFRESH_RATES / MAX_DECODER_POINTS entries.
    """
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    refresh = data.get("refresh", [])
    decoder = data.get("decoder", [])
    sustained = data.get("sustained_fps")
    if not isinstance(refresh, list) or not isinstance(decoder, list):
        return None
    rates = tuple(float(r) for r in refresh[:MAX_REFRESH_RATES]
                  if _number(r, 1, MAX_HZ))
    points = tuple(
        (int(p[0]), int(p[1]), int(p[2]))
        for p in decoder[:MAX_DECODER_POINTS]
        if isinstance(p, list) and len(p) == 3
        and all(isinstance(v, int) for v in p)
        and _number(p[0], 1, MAX_SIDE) and _number(p[1], 1, MAX_SIDE)
        and _number(p[2], 1, MAX_HZ))
    if not (isinstance(sustained, int) and _number(sustained, 1, MAX_HZ)):
        sustained = None
    return PhoneRates(rates, points, sustained)


def macroblocks(width, height):
    """16x16 macroblocks in a width x height picture."""
    return -(-width // 16) * -(-height // 16)


def decoder_max_fps(points, width, height):
    """The highest rate among `points` ([w, h, fps]) that are at least as big
    as a width x height picture, or None when none is."""
    need = macroblocks(width, height)
    rates = [fps for w, h, fps in points if macroblocks(w, h) >= need]
    return max(rates) if rates else None


def phone_limit(rates, cap, width, height):
    """(fps, why) for one phone streaming at width x height: the highest rate
    it can use, at most `cap`. `why` is "" (not limited), "display",
    "decoder" or "decoder lag"."""
    fps, why = cap, ""
    if rates.refresh:
        display = max(MEASURED_FLOOR, round(max(rates.refresh)))
        if display < fps:
            fps, why = display, "display"
    claimed = decoder_max_fps(rates.decoder, width, height)
    if claimed is not None:
        claimed = max(claimed, STATIC_FLOOR)
        if claimed < fps:
            fps, why = claimed, "decoder"
    if rates.sustained is not None:
        measured = max(rates.sustained, MEASURED_FLOOR)
        if measured < fps:
            fps, why = measured, "decoder lag"
    return fps, why


def describe(who, why, fps, width, height):
    """The reason in words, for the log line the TUI shows."""
    if why == "display":
        return f"{who}'s display shows at most {fps} Hz"
    if why == "decoder":
        return f"{who}'s decoder handles {fps} fps at {width}x{height}"
    if why == "decoder lag":
        return f"{who}'s decoder kept up with {fps} fps"
    return ""


def effective_fps(cap, phones, width, height):
    """(fps, why, reason) for the stream: the slowest phone's limit, at most
    `cap`.

    `phones` is (who, PhoneRates or None) for every connected phone; None
    (an app that sent no RATE) limits nothing. `why` is phone_limit's code
    ("" when nothing limits the rate), `reason` the same as a sentence for
    the log.
    """
    fps, why, reason = cap, "", ""
    for who, rates in phones:
        if rates is None:
            continue
        limit, limit_why = phone_limit(rates, cap, width, height)
        if limit < fps:
            fps, why = limit, limit_why
            reason = describe(who, why, limit, width, height)
    return fps, why, reason
