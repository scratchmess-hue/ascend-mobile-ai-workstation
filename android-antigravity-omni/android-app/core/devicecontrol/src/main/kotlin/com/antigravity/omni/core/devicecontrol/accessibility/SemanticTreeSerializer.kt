package com.antigravity.omni.core.devicecontrol.accessibility

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.view.accessibility.AccessibilityNodeInfo
import com.antigravity.omni.core.model.SemanticNode
import com.antigravity.omni.core.model.SemanticUiTree
import com.antigravity.omni.core.model.UiBounds
import com.antigravity.omni.core.security.PiiSecretRedactor

/**
 * Builds a compressed, token-efficient Semantic UI Tree ([1], [2], ...) from Android
 * AccessibilityNodeInfo hierarchies, masks passwords/PII automatically, and renders
 * optional Set-of-Mark (SoM) bounding-box overlays onto screenshots for Visual-Semantic Fusion.
 */
object SemanticTreeSerializer {

    fun extractFromRoot(
        root: AccessibilityNodeInfo?,
        displayId: Int,
        screenWidthPx: Int,
        screenHeightPx: Int,
        isSecureWindow: Boolean = false,
        windowTitle: String? = null,
        maxNodes: Int = 180
    ): SemanticUiTree {
        if (root == null) {
            return SemanticUiTree(
                displayId = displayId,
                packageName = "",
                windowTitle = windowTitle,
                isSecureWindow = isSecureWindow,
                screenWidthPx = screenWidthPx,
                screenHeightPx = screenHeightPx,
                capturedAtMs = System.currentTimeMillis(),
                nodes = emptyList()
            )
        }

        val collected = mutableListOf<SemanticNode>()
        var nextId = 1

        fun traverse(node: AccessibilityNodeInfo?, depth: Int) {
            if (node == null || collected.size >= maxNodes || depth > 32) return
            val rect = Rect()
            node.getBoundsInScreen(rect)
            val bounds = UiBounds(rect.left, rect.top, rect.right, rect.bottom)

            val rawText = node.text?.toString()?.trim()?.takeIf { it.isNotEmpty() }
            val contentDesc = node.contentDescription?.toString()?.trim()?.takeIf { it.isNotEmpty() }
            val isInteractive = node.isClickable || node.isLongClickable || node.isScrollable ||
                node.isEditable || node.isCheckable || node.isFocusable

            val visible = node.isVisibleToUser && bounds.width > 0 && bounds.height > 0
            if (visible && (isInteractive || rawText != null || contentDesc != null)) {
                val safeText = if (node.isPassword) "[PASSWORD_MASKED]" else rawText
                collected += SemanticNode(
                    elementId = nextId++,
                    className = shortenClassName(node.className?.toString().orEmpty()),
                    packageName = node.packageName?.toString().orEmpty(),
                    resourceId = shortenResourceId(node.viewIdResourceName),
                    text = safeText,
                    contentDescription = if (node.isPassword) "[PASSWORD_MASKED]" else contentDesc,
                    bounds = bounds,
                    clickable = node.isClickable,
                    longClickable = node.isLongClickable,
                    scrollable = node.isScrollable,
                    editable = node.isEditable,
                    checkable = node.isCheckable,
                    checked = node.isChecked,
                    focused = node.isFocused,
                    enabled = node.isEnabled,
                    passwordField = node.isPassword
                )
            }

            val childCount = node.childCount
            for (i in 0 until childCount) {
                if (collected.size >= maxNodes) break
                val child = node.getChild(i)
                traverse(child, depth + 1)
            }
        }

        traverse(root, 0)

        return SemanticUiTree(
            displayId = displayId,
            packageName = root.packageName?.toString().orEmpty(),
            windowTitle = windowTitle,
            isSecureWindow = isSecureWindow,
            screenWidthPx = screenWidthPx,
            screenHeightPx = screenHeightPx,
            capturedAtMs = System.currentTimeMillis(),
            nodes = collected
        )
    }

    /**
     * Produces a compact, token-efficient textual representation suitable for Gemini prompt fusion:
     * Example line: `[4] Button id=send_btn text="Send" click @(920,2180,1040,2300)`
     */
    fun serialize(
        tree: SemanticUiTree,
        redactor: PiiSecretRedactor = PiiSecretRedactor(),
        missionId: String? = null
    ): String {
        val sb = StringBuilder()
        sb.append("DISPLAY=").append(tree.displayId)
            .append(" PKG=").append(tree.packageName.ifBlank { "unknown" })
            .append(" SIZE=").append(tree.screenWidthPx).append('x').append(tree.screenHeightPx)
        val title = tree.windowTitle
        if (!title.isNullOrBlank()) {
            sb.append(" TITLE=\"").append(redactor.redact(title, missionId).redactedText).append('"')
        }
        if (tree.isSecureWindow) {
            sb.append(" [FLAG_SECURE]")
        }
        sb.append('\n')

        for (node in tree.nodes) {
            sb.append('[').append(node.elementId).append("] ")
                .append(node.className.ifBlank { "View" })

            if (!node.resourceId.isNullOrBlank()) {
                sb.append(" id=").append(node.resourceId)
            }

            val displayText = if (node.passwordField) {
                "[PASSWORD_MASKED]"
            } else {
                node.text?.let { redactor.redact(it, missionId).redactedText }
            }
            if (!displayText.isNullOrBlank()) {
                sb.append(" text=\"").append(displayText.replace("\n", " ").take(96)).append('"')
            }

            val displayDesc = if (node.passwordField) {
                null
            } else {
                node.contentDescription?.let { redactor.redact(it, missionId).redactedText }
            }
            if (!displayDesc.isNullOrBlank() && displayDesc != displayText) {
                sb.append(" desc=\"").append(displayDesc.replace("\n", " ").take(72)).append('"')
            }

            val flags = buildList {
                if (node.clickable) add("click")
                if (node.longClickable) add("long")
                if (node.scrollable) add("scroll")
                if (node.editable) add("edit")
                if (node.checkable) add(if (node.checked) "checked" else "unchecked")
                if (node.focused) add("focused")
                if (!node.enabled) add("disabled")
            }
            if (flags.isNotEmpty()) {
                sb.append(' ').append(flags.joinToString(","))
            }

            sb.append(" @(")
                .append(node.bounds.left).append(',')
                .append(node.bounds.top).append(',')
                .append(node.bounds.right).append(',')
                .append(node.bounds.bottom).append(")\n")
        }
        return sb.toString().trimEnd()
    }

    /**
     * Draws Set-of-Mark (SoM) numeric badges onto a copy of the screenshot for interactive nodes.
     */
    fun renderSetOfMarkOverlay(source: Bitmap, tree: SemanticUiTree): Bitmap {
        val annotated = source.copy(Bitmap.Config.ARGB_8888, true)
        val canvas = Canvas(annotated)
        val boxPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(210, 0, 229, 255)
            style = Paint.Style.STROKE
            strokeWidth = 3f
        }
        val badgeBgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(235, 11, 13, 18)
            style = Paint.Style.FILL
        }
        val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(0, 229, 255)
            textSize = 26f
            isFakeBoldText = true
        }

        for (node in tree.nodes) {
            if (!(node.clickable || node.editable || node.scrollable || node.checkable)) continue
            val rect = RectF(
                node.bounds.left.toFloat(),
                node.bounds.top.toFloat(),
                node.bounds.right.toFloat(),
                node.bounds.bottom.toFloat()
            )
            canvas.drawRoundRect(rect, 8f, 8f, boxPaint)
            val tag = "[${node.elementId}]"
            val tagW = textPaint.measureText(tag) + 12f
            val badgeRect = RectF(rect.left, (rect.top - 30f).coerceAtLeast(0f), rect.left + tagW, (rect.top + 2f).coerceAtLeast(32f))
            canvas.drawRoundRect(badgeRect, 6f, 6f, badgeBgPaint)
            canvas.drawText(tag, badgeRect.left + 6f, badgeRect.bottom - 7f, textPaint)
        }
        return annotated
    }

    fun findNodeById(tree: SemanticUiTree, elementId: Int): SemanticNode? =
        tree.nodes.firstOrNull { it.elementId == elementId }

    fun findNodeMatchingQuery(tree: SemanticUiTree, query: String): SemanticNode? {
        val q = query.trim().lowercase()
        if (q.isEmpty()) return null
        return tree.nodes.firstOrNull { node ->
            node.text?.lowercase()?.contains(q) == true ||
                node.contentDescription?.lowercase()?.contains(q) == true ||
                node.resourceId?.lowercase()?.contains(q) == true
        }
    }

    fun shortenClassName(fullName: String): String =
        fullName.substringAfterLast('.').ifBlank { "View" }

    fun shortenResourceId(resourceId: String?): String? =
        resourceId?.substringAfter(":id/", missingDelimiterValue = resourceId)?.takeIf { it.isNotBlank() }
}
