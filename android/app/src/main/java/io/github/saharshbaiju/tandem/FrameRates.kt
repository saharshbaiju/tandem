package io.github.saharshbaiju.tandem

import kotlin.math.abs
import kotlin.math.round

/**
 * The phone's side of the frame-rate agreement (linux/frame_rate.py): what
 * the app tells the computer in its RATE frame, and which display mode it
 * picks for the stream. Plain logic, no Android types, so it is unit tested
 * on the JVM.
 *
 * The computer streams at most the FPS set in its Configure screen, and less
 * when a phone can't use that many: frames beyond the display's refresh rate
 * are never shown, and frames beyond what the decoder keeps up with queue
 * inside it, which is delay on the screen.
 */
object FrameRates {

    /** Rates a measured limit is rounded down to (common display and video rates). */
    private val STANDARD = intArrayOf(240, 165, 144, 120, 90, 75, 60, 50, 48, 45, 40, 30, 25, 24, 20, 15)

    /** The computer floors a measured rate here too; lower is never reported. */
    const val MIN_REPORTED_FPS = 15

    /** Rates the decoder's performance points are checked at, fastest first. */
    val DECODER_PROBE_RATES: List<Int> = STANDARD.filter { it >= 30 }

    private const val MAX_REFRESH_RATES = 16
    private const val MAX_DECODER_POINTS = 8

    /** True if a display refreshing at [rate] Hz shows a [fps] stream evenly. */
    fun isMultiple(rate: Float, fps: Int): Boolean {
        if (fps <= 0) return false
        val ratio = rate / fps
        return ratio >= 0.99f && abs(ratio - round(ratio)) < 0.02f
    }

    /**
     * The refresh rate to show a [fps] stream at: the highest whole multiple
     * of it (a 60 fps stream on a 60/120 Hz panel gets 120 Hz: less wait for
     * the next vsync, no judder), else the highest rate; null for no rates.
     */
    fun bestRefresh(rates: List<Float>, fps: Int): Float? =
        rates.filter { isMultiple(it, fps) }.maxOrNull() ?: rates.maxOrNull()

    /** [fps] rounded down to a standard rate, at least [MIN_REPORTED_FPS]. */
    fun floorToStandard(fps: Double): Int =
        STANDARD.firstOrNull { it <= fps + 0.01 } ?: MIN_REPORTED_FPS

    /**
     * One of a hardware decoder's performance points, asked through the only
     * query Android offers for them: PerformancePoint(width, height, fps)
     * .covers(...). Android has no getters for a point's size or rate.
     */
    fun interface PerformancePointProbe {
        fun covers(width: Int, height: Int, fps: Int): Boolean
    }

    /** Highest frame rate a point is searched for; above any panel's refresh. */
    private const val MAX_POINT_FPS = 960
    private const val MB = 16

    /**
     * The fastest of [DECODER_PROBE_RATES] that a decoder with [points] keeps
     * up with at [width]x[height], or null when no point fits that size.
     *
     * A decoder's speed is its macroblock throughput, so this judges points
     * by it. Asking `covers(width, height, fps)` directly would not: covers
     * also wants the point's own frame rate to be at least fps. Phones
     * commonly list 1920x1080@60 and 3840x2160@30; a 2400x1080 stream only
     * fits the 4K point, and covers would call the decoder a 30 fps one,
     * though 4K@30 is 972,000 macroblocks a second, enough for 2400x1080 at
     * 95. Here the 4K point's throughput is spread over the stream's
     * macroblocks instead: 90 fps.
     */
    fun maxDecodable(points: List<PerformancePointProbe>, width: Int, height: Int): Int? {
        if (width <= 0 || height <= 0) return null
        val columns = ceilDiv(width, MB)
        val streamMbs = columns.toLong() * ceilDiv(height, MB)
        return points.mapNotNull { point ->
            // covers compares macroblock counts, not shapes; ask both ways anyway.
            val fits = point.covers(width, height, 1) || point.covers(height, width, 1)
            if (!fits) return@mapNotNull null
            val pointFps = pointFrameRate(point)
            if (pointFps <= 0) return@mapNotNull null
            DECODER_PROBE_RATES.firstOrNull { fps -> hasThroughput(point, pointFps, columns, streamMbs * fps) }
        }.maxOrNull()
    }

    /**
     * The point's own frame rate: the fastest a single-macroblock picture is
     * covered at (any point has the throughput for that, so only its frame
     * rate can refuse it). Binary search, as covers only gets less likely
     * as the rate goes up.
     */
    private fun pointFrameRate(point: PerformancePointProbe): Int {
        var lo = 0
        var hi = MAX_POINT_FPS
        while (lo < hi) {
            val mid = (lo + hi + 1) / 2
            if (point.covers(MB, MB, mid)) lo = mid else hi = mid - 1
        }
        return lo
    }

    /**
     * True if the point decodes [mbsPerSecond] macroblocks a second. Asked at
     * the point's own frame rate (so its frame-rate check passes) with a
     * picture of mbsPerSecond / pointFps macroblocks: [columns] wide like the
     * stream, as many rows as that takes. At the point's own rate that is
     * exactly the stream, so a point listed at the stream's size and rate
     * isn't refused for rounding.
     */
    private fun hasThroughput(point: PerformancePointProbe, pointFps: Int, columns: Int, mbsPerSecond: Long): Boolean {
        val mbs = (mbsPerSecond + pointFps - 1) / pointFps
        val rows = (mbs + columns - 1) / columns
        if (rows * MB > Int.MAX_VALUE) return false
        return point.covers(columns * MB, (rows * MB).toInt(), pointFps)
    }

    private fun ceilDiv(a: Int, b: Int): Int = (a + b - 1) / b

    /**
     * The RATE frame's JSON body:
     *
     *     {"refresh":[60.0,120.0],"decoder":[[2772,1280,120]],"sustained_fps":45}
     *
     * [refresh] are the display's refresh rates at its resolution; [decoder]
     * entries are width, height and the fastest rate the hardware decoder
     * claims at that size; [sustained] is a measured limit (null: none).
     * Lists are capped to what the computer reads.
     */
    fun rateReportJson(refresh: List<Float>, decoder: List<IntArray>, sustained: Int?): String {
        val rates = refresh.filter { it > 0f }
            .map { round(it * 100f) / 100f }
            .distinct().sorted().take(MAX_REFRESH_RATES)
        val points = decoder.filter { it.size == 3 && it.all { v -> v > 0 } }.take(MAX_DECODER_POINTS)
        val sb = StringBuilder("{\"refresh\":[")
        rates.forEachIndexed { i, r -> if (i > 0) sb.append(','); sb.append(r.toString()) }
        sb.append("],\"decoder\":[")
        points.forEachIndexed { i, p ->
            if (i > 0) sb.append(',')
            sb.append('[').append(p[0]).append(',').append(p[1]).append(',').append(p[2]).append(']')
        }
        sb.append(']')
        if (sustained != null && sustained > 0) sb.append(",\"sustained_fps\":").append(sustained)
        return sb.append('}').toString()
    }
}

/**
 * Tells a decoder that can't keep up with the stream from a network hiccup.
 *
 * The decode thread waits in MediaCodec's input queue whenever the decoder
 * is full ([onBusy]); rendered frames come from the decoder's callback
 * ([onRendered]). At a catch-up (the queue in front of the decoder got too
 * old and was dropped), the decoder is to blame only if the decode thread
 * spent at least [BUSY_FRACTION] of the last [windowMs] waiting for it. Two
 * such catch-ups within [REPEAT_MS] mean the stream is simply too fast for
 * it: the rate it rendered at, rounded down to a standard rate, is the rate
 * to ask the computer for. A network burst alone never fills the decoder
 * for that long, and a rate at or above the stream's is never reported.
 *
 * A window with fewer rendered frames than [MIN_RENDERED_SHARE] of the
 * stream's rate is no measurement (the decoder stalled rather than ran at
 * full load) and is never reported. Reports only go down, one step per
 * report. Thread-safe: frames are counted
 * on the codec's callback thread, the rest happens on the decode thread.
 * Times are in milliseconds on any monotonic clock.
 */
class DecodeLoadMeter(private val windowMs: Long = 2000L) {

    private val rendered = ArrayDeque<Long>()
    private val busy = ArrayDeque<LongArray>()     // [start, end]
    private val decoderCatchUps = ArrayDeque<Long>()
    private var reported = 0

    @Synchronized
    fun onRendered(nowMs: Long) {
        rendered.addLast(nowMs)
        trim(nowMs)
    }

    @Synchronized
    fun onBusy(startMs: Long, endMs: Long) {
        if (endMs <= startMs) return
        busy.addLast(longArrayOf(startMs, endMs))
        trim(endMs)
    }

    /**
     * A catch-up happened at [nowMs] on a [streamFps] stream. Returns the
     * frame rate to report as sustained, or null.
     */
    @Synchronized
    fun onCatchUp(nowMs: Long, streamFps: Int): Int? {
        trim(nowMs)
        val from = nowMs - windowMs
        val busyMs = busy.sumOf { (minOf(it[1], nowMs) - maxOf(it[0], from)).coerceAtLeast(0) }
        if (busyMs < windowMs * BUSY_FRACTION) return null
        while (decoderCatchUps.isNotEmpty() && decoderCatchUps.first() < nowMs - REPEAT_MS) {
            decoderCatchUps.removeFirst()
        }
        decoderCatchUps.addLast(nowMs)
        if (decoderCatchUps.size < 2) return null
        val renderedFps = rendered.size * 1000.0 / windowMs
        // A decoder that was blocked yet put out next to nothing wasn't
        // measured at full load (a thermal stall, one huge keyframe, a vendor
        // decoder holding every input buffer): its few frames say nothing
        // about the rate it sustains, and reporting them would ask for 15.
        if (renderedFps < streamFps * MIN_RENDERED_SHARE) return null
        val fps = FrameRates.floorToStandard(renderedFps)
        if (fps >= streamFps || (reported != 0 && fps >= reported)) return null
        reported = fps
        decoderCatchUps.clear()
        return fps
    }

    private fun trim(nowMs: Long) {
        val from = nowMs - windowMs
        while (rendered.isNotEmpty() && rendered.first() < from) rendered.removeFirst()
        while (busy.isNotEmpty() && busy.first()[1] < from) busy.removeFirst()
    }

    companion object {
        /** Share of the window the decode thread waited on a full decoder. */
        const val BUSY_FRACTION = 0.5
        /** Two decoder-bound catch-ups this close together: report. */
        const val REPEAT_MS = 10_000L
        /**
         * Share of the stream's rate the decoder must have rendered in the
         * window for it to count as a measurement. A real overload still
         * renders most frames; one report thus never asks for less than about
         * a third of the stream's rate (lower takes several reports).
         */
        const val MIN_RENDERED_SHARE = 0.3
    }
}
