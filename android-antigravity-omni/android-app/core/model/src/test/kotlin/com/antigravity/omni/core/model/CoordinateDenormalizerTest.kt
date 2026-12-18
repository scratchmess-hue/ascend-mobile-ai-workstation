package com.antigravity.omni.core.model

import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

class CoordinateDenormalizerTest {

    @Test
    fun `denormalize maps 0 to 1000 grid to exact physical and virtual pixels`() {
        val center = CoordinateDenormalizer.denormalize(500, 500, 1080, 2400)
        assertEquals(540, center.x)
        assertEquals(1200, center.y)

        val origin = CoordinateDenormalizer.denormalize(0, 0, 1080, 2400)
        assertEquals(0, origin.x)
        assertEquals(0, origin.y)

        val bottomRight = CoordinateDenormalizer.denormalize(1000, 1000, 1080, 2400)
        assertEquals(1079, bottomRight.x)
        assertEquals(2399, bottomRight.y)
    }

    @Test
    fun `denormalize clamps out of bounds normalized coordinates safely`() {
        val negative = CoordinateDenormalizer.denormalize(-50, -20, 1080, 2400)
        assertEquals(0, negative.x)
        assertEquals(0, negative.y)

        val overflow = CoordinateDenormalizer.denormalize(1450, 9999, 1080, 2400)
        assertEquals(1079, overflow.x)
        assertEquals(2399, overflow.y)
    }

    @Test
    fun `computer use tool config serializes mobile environment and prompt injection flag`() {
        val json = Json { encodeDefaults = true }
        val encoded = json.encodeToString(ComputerUseToolConfig())
        assertTrue(encoded.contains("\"environment\":\"mobile\""))
        assertTrue(encoded.contains("\"enable_prompt_injection_detection\":true"))
    }
}
