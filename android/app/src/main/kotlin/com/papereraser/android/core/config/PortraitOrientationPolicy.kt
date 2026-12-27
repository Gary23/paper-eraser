package com.papereraser.android.core.config

/**
 * Fixed-portrait orientation policy for the Android client.
 *
 * Mirrors `android:screenOrientation="portrait"` in `AndroidManifest.xml` and
 * formalizes the architectural distinction between:
 *  - UI chrome orientation (strictly locked to portrait for single-hand ergonomics), vs.
 *  - Captured paper pixel orientation (still requires client EXIF normalization +
 *    backend Stage 1 auto-orientation & perspective dewarping).
 */
enum class ScreenOrientationLock {
    PORTRAIT,
}

data class SafeAreaInsetsDp(
    val topDp: Float = 0f,
    val bottomDp: Float = 0f,
    val startDp: Float = 0f,
    val endDp: Float = 0f,
)

data class PortraitOrientationPolicy(
    val uiOrientationLock: ScreenOrientationLock = ScreenOrientationLock.PORTRAIT,
    val allowMultiWindowResize: Boolean = false,
    val keepScreenOnDuringCaptureAndEdit: Boolean = true,
    /**
     * Even under fixed portrait UI, camera sensors and landscape exam sheets
     * still require EXIF orientation normalization before upload.
     */
    val enforceExifOrientationBeforeUpload: Boolean = true,
)
