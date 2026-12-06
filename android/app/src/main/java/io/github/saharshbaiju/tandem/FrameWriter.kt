package io.github.saharshbaiju.tandem

import java.io.OutputStream

/**
 * Writes frames to the computer in the daemon's wire format (the same one
 * [FrameReader] reads):
 *
 *     4-byte type + 4-byte big-endian length + body
 *
 * Phone -> computer types:
 *   "HELO" / "AUTH"  the pairing handshake, see [SecureChannel]
 *   "TUCH"  one touch event, see [StreamSession.sendTouches] (linux/phone_input.py)
 *   "KEYS"  one key down or up: keysym u32 + pressed u8, see [Keysyms]. Only
 *           sent when the computer's INPT said "keys": true.
 *   "PNTR"  pointer mode (the phone as a mouse), see [PointerEvent]. Only
 *           sent when the computer's INPT said "pointer": true.
 *   "KEYQ"  empty: the decoder needs a keyframe now (it dropped data, recovered
 *           from an error or skipped a backlog). The daemon replays its cached
 *           keyframe or asks the encoder for one; older daemons ignore it.
 *   "PING"  empty: sent after 1 s without anything else, so the computer can
 *           tell a live phone from a vanished one. Older daemons ignore it.
 *   "SIZE"  JSON {"width":W,"height":H}: this screen in pixels, as held, so the
 *           computer can size its monitor to it (linux/device_fit.py). Sent
 *           after pairing and when it changes; "now": true when the user
 *           turned the monitor (apply it at once). Older daemons ignore it.
 *   "RATE"  JSON {"refresh":[Hz...],"decoder":[[W,H,fps]...],"sustained_fps":N}:
 *           what this phone can show and decode, so the computer never streams
 *           faster than that (linux/frame_rate.py). "decoder" and
 *           "sustained_fps" are optional. Sent once the computer's settings
 *           arrive and when any of it changes, see [FrameRates]. Older
 *           daemons ignore it.
 *
 * Each call goes out in a single write so the bytes of two frames can never
 * interleave; [send] / [sendAll] are synchronized for the same reason.
 */
class FrameWriter(private val out: OutputStream) {

    @Synchronized
    fun send(type: String, body: ByteArray = ByteArray(0)) = sendAll(listOf(type to body))

    /** Several frames in one write (one TLS record where they fit), then flush. */
    @Synchronized
    fun sendAll(frames: List<Pair<String, ByteArray>>) {
        if (frames.isEmpty()) return
        val buf = ByteArray(frames.sumOf { 8 + it.second.size })
        var off = 0
        for ((type, body) in frames) {
            require(type.length == 4) { "frame type must be 4 characters" }
            type.toByteArray(Charsets.US_ASCII).copyInto(buf, off)
            buf[off + 4] = (body.size ushr 24).toByte()
            buf[off + 5] = (body.size ushr 16).toByte()
            buf[off + 6] = (body.size ushr 8).toByte()
            buf[off + 7] = body.size.toByte()
            body.copyInto(buf, off + 8)
            off += 8 + body.size
        }
        out.write(buf)
        out.flush()
    }

    companion object {
        const val TYPE_TOUCH = "TUCH"
        const val TYPE_KEY = "KEYS"
        const val TYPE_POINTER = "PNTR"
        const val TYPE_KEYFRAME_REQUEST = "KEYQ"
        const val TYPE_PING = "PING"
        const val TYPE_SCREEN_SIZE = "SIZE"
        const val TYPE_RATE = "RATE"
    }
}
