package io.github.saharshbaiju.tandem

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The phone's side of the frame-rate agreement (linux/frame_rate.py). */
class FrameRatesTest {

    @Test fun multiplesOfTheStreamRate() {
        assertTrue(FrameRates.isMultiple(120f, 60))
        assertTrue(FrameRates.isMultiple(60f, 60))
        assertTrue(FrameRates.isMultiple(59.94f, 60))     // NTSC-style panel
        assertTrue(FrameRates.isMultiple(90f, 45))
        assertFalse(FrameRates.isMultiple(90f, 60))
        assertFalse(FrameRates.isMultiple(30f, 60))       // slower than the stream
        assertFalse(FrameRates.isMultiple(120f, 0))       // unknown rate
    }

    @Test fun theDisplayRunsAtTheHighestMultiple() {
        assertEquals(120f, FrameRates.bestRefresh(listOf(60f, 120f), 60))
        assertEquals(90f, FrameRates.bestRefresh(listOf(60f, 90f), 45))
        assertEquals(120f, FrameRates.bestRefresh(listOf(60f, 90f, 120f), 30))
    }

    @Test fun withoutAMultipleTheHighestRate() {
        assertEquals(90f, FrameRates.bestRefresh(listOf(60f, 90f), 50))
        assertEquals(144f, FrameRates.bestRefresh(listOf(60f, 144f), 0))
        assertNull(FrameRates.bestRefresh(emptyList(), 60))
    }

    @Test fun measuredRatesRoundDownToAStandardOne() {
        assertEquals(50, FrameRates.floorToStandard(52.5))
        assertEquals(60, FrameRates.floorToStandard(60.0))
        assertEquals(45, FrameRates.floorToStandard(47.0))
        assertEquals(15, FrameRates.floorToStandard(3.0))
    }

    /**
     * A performance point answering covers() the way Android's does: the
     * asked picture's macroblocks, frame rate and macroblock rate must all
     * be within the point's.
     */
    private fun point(width: Int, height: Int, fps: Int) = FrameRates.PerformancePointProbe { w, h, f ->
        val mbs = { pw: Int, ph: Int -> ((pw + 15) / 16).toLong() * ((ph + 15) / 16) }
        mbs(w, h) <= mbs(width, height) && f <= fps && mbs(w, h) * f <= mbs(width, height) * fps
    }

    @Test fun theFastestDecodableRateAtTheStreamSize() {
        assertEquals(120, FrameRates.maxDecodable(listOf(point(1920, 1080, 120)), 1920, 1080))
        assertEquals(60, FrameRates.maxDecodable(listOf(point(1920, 1080, 60)), 1920, 1080))
        // a smaller stream on the same decoder: the throughput goes further
        assertEquals(120, FrameRates.maxDecodable(listOf(point(1920, 1080, 60)), 1280, 720))
        // either way round
        assertEquals(60, FrameRates.maxDecodable(listOf(point(1920, 1080, 60)), 1080, 1920))
    }

    @Test fun aSlowLargePointIsJudgedByThroughputNotItsFrameRate() {
        // the common 1080p@60 + 4K@30 pair: a 2400x1080 stream only fits the
        // 4K point, whose 972,000 macroblocks a second carry it at 95 fps
        val points = listOf(point(1920, 1080, 60), point(3840, 2160, 30))
        assertEquals(90, FrameRates.maxDecodable(points, 2400, 1080))
        assertEquals(60, FrameRates.maxDecodable(points, 2772, 1280))
        // 1080p: the 4K point's throughput is the better claim (119 fps)
        assertEquals(90, FrameRates.maxDecodable(points, 1920, 1080))
    }

    @Test fun noClaimWithoutAPointThatFits() {
        assertNull(FrameRates.maxDecodable(listOf(point(1920, 1080, 60)), 2400, 1080))
        assertNull(FrameRates.maxDecodable(emptyList(), 1920, 1080))
        // a point too slow for even 30 fps at the size claims nothing
        assertNull(FrameRates.maxDecodable(listOf(point(3840, 2160, 10)), 3840, 2160))
    }

    @Test fun rateReportShape() {
        assertEquals(
            """{"refresh":[60.0,120.0],"decoder":[[2772,1280,120]],"sustained_fps":45}""",
            FrameRates.rateReportJson(listOf(120f, 60f, 60.001f), listOf(intArrayOf(2772, 1280, 120)), 45))
        assertEquals("""{"refresh":[59.94],"decoder":[]}""",
            FrameRates.rateReportJson(listOf(59.94f), emptyList(), null))
    }

    @Test fun rateReportDropsNonsenseAndCapsLists() {
        val many = (1..40).map { it.toFloat() }
        val json = FrameRates.rateReportJson(many + listOf(0f, -60f),
            listOf(intArrayOf(0, 1080, 60), intArrayOf(1920, 1080)), 0)
        assertEquals(16, json.substringAfter("[").substringBefore("]").split(',').size)
        assertTrue(json.endsWith("\"decoder\":[]}"))
    }
}

/** DecodeLoadMeter: a decoder too slow for the stream, told from a network hiccup. */
class DecodeLoadMeterTest {

    /** [seconds] of a decoder rendering [fps] frames a second, the decode thread waiting [busyShare] of the time. */
    private fun DecodeLoadMeter.run(fromMs: Long, seconds: Int, fps: Int, busyShare: Double): Long {
        val interval = 1000L / fps
        var t = fromMs
        while (t < fromMs + seconds * 1000L) {
            onBusy(t, t + (interval * busyShare).toLong())
            onRendered(t + interval - 1)
            t += interval
        }
        return t
    }

    @Test fun oneCatchUpIsNotEnough() {
        val meter = DecodeLoadMeter()
        val t = meter.run(0, 3, 40, 0.9)
        assertNull(meter.onCatchUp(t, 60))
    }

    @Test fun twoCatchUpsWithABusyDecoderReportWhatItRendered() {
        val meter = DecodeLoadMeter()
        var t = meter.run(0, 3, 40, 0.9)
        assertNull(meter.onCatchUp(t, 60))
        t = meter.run(t, 3, 40, 0.9)
        assertEquals(40, meter.onCatchUp(t, 60))
    }

    @Test fun anIdleDecoderIsNotToBlame() {
        val meter = DecodeLoadMeter()
        var t = meter.run(0, 3, 40, 0.1)    // network trouble: the decoder waits for data
        assertNull(meter.onCatchUp(t, 60))
        t = meter.run(t, 3, 40, 0.1)
        assertNull(meter.onCatchUp(t, 60))
    }

    @Test fun aDecoderKeepingUpIsNeverReported() {
        val meter = DecodeLoadMeter()
        var t = meter.run(0, 3, 60, 0.8)
        meter.onCatchUp(t, 60)
        t = meter.run(t, 3, 60, 0.8)
        assertNull(meter.onCatchUp(t, 60))
    }

    @Test fun reportsOnlyGoDown() {
        val meter = DecodeLoadMeter()
        var t = meter.run(0, 3, 40, 0.9)
        meter.onCatchUp(t, 60)
        t = meter.run(t, 3, 40, 0.9)
        assertEquals(40, meter.onCatchUp(t, 60))
        // the same rate again: nothing new to say
        t = meter.run(t, 3, 40, 0.9)
        meter.onCatchUp(t, 60)
        t = meter.run(t, 3, 40, 0.9)
        assertNull(meter.onCatchUp(t, 60))
        // slower still: one step down (at once: it keeps falling behind)
        t = meter.run(t, 3, 30, 0.9)
        assertEquals(30, meter.onCatchUp(t, 40))
        t = meter.run(t, 3, 30, 0.9)
        assertNull(meter.onCatchUp(t, 40))
    }

    @Test fun aStalledDecoderIsNoMeasurement() {
        // blocked most of the time yet rendering 5 fps of a 60 fps stream:
        // a stall (heat, one huge keyframe), not the rate it sustains
        val meter = DecodeLoadMeter()
        var t = meter.run(0, 3, 5, 0.9)
        assertNull(meter.onCatchUp(t, 60))
        t = meter.run(t, 3, 5, 0.9)
        assertNull(meter.onCatchUp(t, 60))
    }

    @Test fun catchUpsFarApartDontAddUp() {
        val meter = DecodeLoadMeter()
        var t = meter.run(0, 3, 40, 0.9)
        meter.onCatchUp(t, 60)
        t = meter.run(t, 12, 40, 0.9)
        assertNull(meter.onCatchUp(t, 60))
    }
}
