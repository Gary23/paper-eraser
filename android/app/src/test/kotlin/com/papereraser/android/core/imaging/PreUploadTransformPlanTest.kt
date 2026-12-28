package com.papereraser.android.core.imaging

import com.papereraser.android.core.model.ClientUploadConstraintsDto
import com.papereraser.android.core.model.NormalizedCropRectDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class PreUploadTransformPlanTest {
    @Test
    fun exifRotationSwapsDimensionsAndPreservesAutomaticBackendOptions() {
        val plan = plan(exif = 90)
        assertEquals(3000, plan.orientedWidth)
        assertEquals(4000, plan.orientedHeight)
        assertEquals(PreUploadPixelCrop(0, 0, 3000, 4000), plan.crop)
        assertEquals(0.6, plan.scaleFactor, 1e-9)
        assertEquals(1800, plan.outputWidth)
        assertEquals(2400, plan.outputHeight)
        assertTrue(plan.recommendedPreprocessOptions.autoOrient)
        assertTrue(plan.recommendedPreprocessOptions.autoCropDewarp)
    }

    @Test
    fun cropUsesDimensionsAfterExifAndManualRotation() {
        val rect = NormalizedCropRectDto(0.125f, 0.25f, 0.875f, 0.75f)
        for (rotation in listOf(90, 270)) {
            val plan = plan(exif = 90, adjustment = PreUploadEditAdjustment(rotation, rect))
            assertEquals(4000, plan.rotatedWidth)
            assertEquals(3000, plan.rotatedHeight)
            assertEquals(PreUploadPixelCrop(500, 750, 3500, 2250), plan.crop)
            assertEquals(0.8, plan.scaleFactor, 1e-9)
            assertEquals(2400, plan.outputWidth)
            assertEquals(1200, plan.outputHeight)
            assertFalse(plan.recommendedPreprocessOptions.autoOrient)
            assertFalse(plan.recommendedPreprocessOptions.autoCropDewarp)
            assertNull(plan.recommendedPreprocessOptions.manualCropRect)
            assertNull(plan.recommendedPreprocessOptions.manualRotationDegrees)
        }
    }

    @Test
    fun rotationOnlyAndCropOnlyBothDisableBackendAutoTransforms() {
        val rotationOnly = plan(adjustment = PreUploadEditAdjustment(manualRotationDegrees = 90))
        assertEquals(3000, rotationOnly.rotatedWidth)
        assertEquals(4000, rotationOnly.rotatedHeight)
        assertFalse(rotationOnly.recommendedPreprocessOptions.autoOrient)
        assertFalse(rotationOnly.recommendedPreprocessOptions.autoCropDewarp)

        val cropOnly = plan(adjustment = PreUploadEditAdjustment(cropRect = NormalizedCropRectDto(right = 0.5f, bottom = 0.5f)))
        assertEquals(1.0, cropOnly.scaleFactor, 1e-9)
        assertEquals(2000, cropOnly.outputWidth)
        assertEquals(1500, cropOnly.outputHeight)
        assertFalse(cropOnly.recommendedPreprocessOptions.autoOrient)
        assertFalse(cropOnly.recommendedPreprocessOptions.autoCropDewarp)
    }

    @Test
    fun clampsOutOfRangeBoundsAndRejectsDegenerateCrops() {
        val rect = NormalizedCropRectDto(-0.2f, 0.25f, 1.2f, 0.75f)
        assertEquals(NormalizedCropRectDto(0f, 0.25f, 1f, 0.75f), clampNormalizedCropRect(rect))
        assertThrows(IllegalArgumentException::class.java) {
            clampNormalizedCropRect(NormalizedCropRectDto(left = 0.5f, right = 0.5f))
        }
    }

    private fun plan(exif: Int = 0, adjustment: PreUploadEditAdjustment = PreUploadEditAdjustment()) =
        computePreUploadTransformPlan(4000, 3000, exif, adjustment, ClientUploadConstraintsDto())
}
