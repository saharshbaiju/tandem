package io.github.saharshbaiju.tandem

import android.content.Context
import android.graphics.Canvas
import android.graphics.Matrix
import android.util.AttributeSet
import android.view.MotionEvent
import android.widget.FrameLayout

/**
 * A full-screen frame whose children stand upright for a phone turned [turn]
 * degrees from the way the screen is drawn: the "turn the monitor?" prompt,
 * shown while the screen is locked to the other orientation.
 *
 * The frame itself always keeps the screen's own bounds. Its children are
 * measured and laid out with the width and height swapped (when turned
 * sideways), and turned only while drawing and when touches come in. An
 * earlier version laid out a frame bigger than the screen (2772 px wide on a
 * 1280 px wide portrait screen) and turned it with View.rotation; drawing
 * then depended on how the ROM clips a turned view that sticks out of its
 * parent, and on some phones the prompt came out cut off, mostly when going
 * from portrait back to landscape. Here nothing is ever outside the window.
 *
 * Touches outside the children fall through to the views underneath, as
 * with a plain FrameLayout.
 */
class TurnedFrameLayout @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
) : FrameLayout(context, attrs) {

    /** Degrees clockwise the phone is turned from the screen: 0, 90, 180 or 270. */
    var turn = 0
        set(value) {
            val next = Math.floorMod(value, 360) / 90 * 90
            if (field == next) return
            field = next
            requestLayout()
            invalidate()
        }

    private val sideways get() = turn == 90 || turn == 270

    /** Children's coordinates -> this view's coordinates. */
    private val toScreen = Matrix()
    private val fromScreen = Matrix()

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        if (!sideways) return super.onMeasure(widthMeasureSpec, heightMeasureSpec)
        super.onMeasure(heightMeasureSpec, widthMeasureSpec)
        setMeasuredDimension(measuredHeight, measuredWidth)
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        val w = right - left
        val h = bottom - top
        // The children's space: the screen as the user holds it.
        val innerW = if (sideways) h else w
        val innerH = if (sideways) w else h
        super.onLayout(changed, 0, 0, innerW, innerH)
        toScreen.reset()
        toScreen.postTranslate(-innerW / 2f, -innerH / 2f)
        toScreen.postRotate(-turn.toFloat())
        toScreen.postTranslate(w / 2f, h / 2f)
        toScreen.invert(fromScreen)
    }

    override fun dispatchDraw(canvas: Canvas) {
        val saved = canvas.save()
        canvas.concat(toScreen)
        super.dispatchDraw(canvas)
        canvas.restoreToCount(saved)
    }

    override fun dispatchTouchEvent(event: MotionEvent): Boolean {
        if (turn == 0) return super.dispatchTouchEvent(event)
        val turned = MotionEvent.obtain(event)
        turned.transform(fromScreen)
        return try { super.dispatchTouchEvent(turned) } finally { turned.recycle() }
    }
}
