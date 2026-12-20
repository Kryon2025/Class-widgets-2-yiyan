// 桌面一言窗口（由插件后端以独立 QQuickView 承载：无边框、透明、贴桌面层级）。
// 平时：内容区 == 窗口 == root，只负责展示一言；
// 编辑：窗口四边外扩，内容区固定在 (padSide, padTop)，顶部 64px 区域放 HUD，
//       四周外扩区放 8 个缩放手柄，可拖动移动 / 八向缩放 / 吸附屏幕边与中线。
// 几何一律用「屏幕逻辑坐标」：root 坐标 = 屏幕坐标 - (padSide, padTop)，
// 内容区屏幕坐标 = quoteBackend.deskWidgetX/Y。
import QtQuick
import QtQuick.Layouts
import "glass"

Item {
    id: root

    width: parent ? parent.width : 380
    height: parent ? parent.height : 160

    // ── 内容展示（沿用原有绑定，不要改数据来源与样式）────────────
    property var quotes: {
        try { return JSON.parse(quoteBackend.deskQuotesJson) } catch (e) { return [] }
    }
    property int fs: quoteBackend.deskFontSize
    // 字体：优先用桌面单独选择的字体；未单独设置则同步主程序「字体」设置项
    property string fam: quoteBackend.deskFontFamily !== ""
                         ? quoteBackend.deskFontFamily
                         : quoteBackend.mainFontFamily
    property color tcolor: quoteBackend.deskTextColor
    property bool bgOn: quoteBackend.deskBgEnabled
    property real bgOp: quoteBackend.deskBgOpacity
    property bool showAuthor: quoteBackend.deskShowAuthor

    // ── 编辑模式 / 窗口几何（全部来自后端，QML 只读）────────────
    property bool editing: quoteBackend.deskEdit
    readonly property int padTop: quoteBackend.deskEditPadTop
    readonly property int padSide: quoteBackend.deskEditPadSide
    // 内容区尺寸与屏幕坐标；后端没给（旧版后端）时退化成 root 自身尺寸
    readonly property int contentW: (quoteBackend.deskW !== undefined && quoteBackend.deskW > 0)
                                    ? quoteBackend.deskW : Math.max(1, root.width - 2 * root.padSide)
    readonly property int contentH: (quoteBackend.deskH !== undefined && quoteBackend.deskH > 0)
                                    ? quoteBackend.deskH : Math.max(1, root.height - root.padTop)
    readonly property int contentScreenX: quoteBackend.deskWidgetX !== undefined ? quoteBackend.deskWidgetX : 0
    readonly property int contentScreenY: quoteBackend.deskWidgetY !== undefined ? quoteBackend.deskWidgetY : 0
    // 内容区所在屏幕的可用区域 availableGeometry（屏幕逻辑坐标）
    readonly property int scrX: quoteBackend.deskScreenX !== undefined ? quoteBackend.deskScreenX : 0
    readonly property int scrY: quoteBackend.deskScreenY !== undefined ? quoteBackend.deskScreenY : 0
    readonly property int scrW: (quoteBackend.deskScreenW !== undefined && quoteBackend.deskScreenW > 0)
                                ? quoteBackend.deskScreenW : 1920
    readonly property int scrH: (quoteBackend.deskScreenH !== undefined && quoteBackend.deskScreenH > 0)
                                ? quoteBackend.deskScreenH : 1080
    // 主程序主题强调色（后端传入，这里不写死主题色）
    readonly property color accent: (quoteBackend.deskAccentColor !== undefined
                                     && quoteBackend.deskAccentColor !== "")
                                    ? quoteBackend.deskAccentColor : "#4099b2"
    readonly property bool glassOn: quoteBackend.deskGlassEnabled === true

    // ── 常量 ────────────────────────────────────────────────
    readonly property int snapDistance: 10    // 吸附阈值（px）
    readonly property int minContentW: 160
    readonly property int minContentH: 60
    readonly property bool compact: root.contentW < 300   // 内容区窄于 300 时 HUD 紧凑
    // 极窄时（最小 160 宽）徽章再带「已吸附」会把取消/保存挤出 HUD，只显示状态文字
    readonly property bool hudTight: root.compact && root.contentW < 210

    // ── 拖拽 / 缩放状态（全部用屏幕逻辑坐标，避免累计漂移）────────
    property string dragMode: ""        // "" | move | tl | t | tr | r | br | b | bl | l
    property bool snapped: false
    property int dragStartX: 0          // 按下时内容区屏幕坐标 / 尺寸
    property int dragStartY: 0
    property int dragStartW: 0
    property int dragStartH: 0
    property int dragStartPointerX: 0   // 按下时的指针屏幕坐标
    property int dragStartPointerY: 0

    // item 内坐标 -> 屏幕逻辑坐标。每次事件都现算，窗口跟着内容区移动/缩放，
    // 这个换算始终等于指针的真实屏幕位置，因此不会产生漂移。
    function pointerScreenX(item, mx) {
        return (root.contentScreenX - root.padSide) + item.mapToItem(root, mx, 0).x
    }
    function pointerScreenY(item, my) {
        return (root.contentScreenY - root.padTop) + item.mapToItem(root, 0, my).y
    }

    function beginDrag(mode, item, mx, my) {
        root.dragMode = mode
        root.dragStartX = root.contentScreenX
        root.dragStartY = root.contentScreenY
        root.dragStartW = root.contentW
        root.dragStartH = root.contentH
        root.dragStartPointerX = Math.round(root.pointerScreenX(item, mx))
        root.dragStartPointerY = Math.round(root.pointerScreenY(item, my))
        root.snapped = false
    }

    function updateDrag(item, mx, my) {
        if (root.dragMode === "")
            return
        var dx = root.pointerScreenX(item, mx) - root.dragStartPointerX
        var dy = root.pointerScreenY(item, my) - root.dragStartPointerY
        var r
        if (root.dragMode === "move") {
            r = root.moveRect(root.dragStartX + dx, root.dragStartY + dy,
                              root.dragStartW, root.dragStartH,
                              root.scrX, root.scrY, root.scrW, root.scrH, root.snapDistance)
        } else {
            r = root.resizeRect(root.dragStartX, root.dragStartY, root.dragStartW, root.dragStartH,
                                dx, dy, root.dragMode,
                                root.scrX, root.scrY, root.scrW, root.scrH, root.snapDistance)
        }
        root.snapped = r.snapped
        quoteBackend.previewDesktopRect(Math.round(r.x), Math.round(r.y),
                                        Math.round(r.w), Math.round(r.h))
    }

    function endDrag() {
        if (root.dragMode === "")
            return
        root.dragMode = ""
        root.snapped = false
        quoteBackend.commitDesktopRect()
    }

    // ── 几何辅助（纯函数，便于单元自测）────────────────────────
    // 单轴吸附：pos/size 为内容区在屏幕上的起点/长度，屏幕可用区 [lo, hi]。
    // 内容区的边或中线落在屏幕边/中线 ±t 内就吸附，返回要应用的偏移。
    function snapAxis(pos, size, lo, hi, t) {
        var targets = [lo, (lo + hi) / 2, hi]
        var candidates = [pos, pos + size / 2, pos + size]
        var bestDelta = 0
        var bestDist = t + 1
        for (var i = 0; i < candidates.length; i++) {
            for (var j = 0; j < targets.length; j++) {
                var d = Math.abs(candidates[i] - targets[j])
                if (d <= t && d < bestDist) {
                    bestDist = d
                    bestDelta = targets[j] - candidates[i]
                }
            }
        }
        return { delta: bestDist <= t ? bestDelta : 0, snapped: bestDist <= t }
    }

    function clampMoveRect(x, y, w, h, sx, sy, sw, sh) {
        var nx = w >= sw ? sx : Math.min(Math.max(x, sx), sx + sw - w)
        var ny = h >= sh ? sy : Math.min(Math.max(y, sy), sy + sh - h)
        return { x: nx, y: ny }
    }

    // 拖动移动：夹进屏幕 + 边/中线吸附
    function moveRect(x, y, w, h, sx, sy, sw, sh, t) {
        var c = root.clampMoveRect(x, y, w, h, sx, sy, sw, sh)
        var ax = root.snapAxis(c.x, w, sx, sx + sw, t)
        var ay = root.snapAxis(c.y, h, sy, sy + sh, t)
        var c2 = root.clampMoveRect(c.x + ax.delta, c.y + ay.delta, w, h, sx, sy, sw, sh)
        return {
            x: c2.x, y: c2.y, w: w, h: h,
            snappedX: ax.snapped, snappedY: ay.snapped,
            snapped: ax.snapped || ay.snapped
        }
    }

    // 单条被拖动边的吸附：屏幕边/中线 ±t 吸附；另外「内容区中线对齐屏幕中线」。
    // edge = 被拖动的边坐标，fixed = 对边坐标。
    function snapResizeEdge(edge, fixed, lo, hi, t) {
        var mid = (lo + hi) / 2
        var targets = [lo, mid, hi]
        var best = edge
        var bestDist = t + 1
        for (var i = 0; i < targets.length; i++) {
            var d = Math.abs(edge - targets[i])
            if (d <= t && d < bestDist) {
                bestDist = d
                best = targets[i]
            }
        }
        var dc = Math.abs((edge + fixed) / 2 - mid)
        if (dc * 2 <= t && dc < bestDist) {
            bestDist = dc
            best = 2 * mid - fixed
        }
        return { edge: best, snapped: bestDist <= t }
    }

    // 手柄缩放：左上/上/左同时移动原点，最小 160x60，最大不超过屏幕。
    function resizeRect(sx, sy, sw, sh, dx, dy, mode, scrX, scrY, scrW, scrH, t) {
        var minW = root.minContentW
        var minH = root.minContentH
        var left = sx
        var top = sy
        var right = sx + sw
        var bottom = sy + sh
        var snapped = false
        var e
        if (mode.indexOf("l") >= 0) {
            e = root.snapResizeEdge(left + dx, right, scrX, scrX + scrW, t)
            snapped = snapped || e.snapped
            left = Math.min(Math.max(e.edge, scrX), right - minW)
        } else if (mode.indexOf("r") >= 0) {
            e = root.snapResizeEdge(right + dx, left, scrX, scrX + scrW, t)
            snapped = snapped || e.snapped
            right = Math.max(Math.min(e.edge, scrX + scrW), left + minW)
        }
        if (mode.indexOf("t") >= 0) {
            e = root.snapResizeEdge(top + dy, bottom, scrY, scrY + scrH, t)
            snapped = snapped || e.snapped
            top = Math.min(Math.max(e.edge, scrY), bottom - minH)
        } else if (mode.indexOf("b") >= 0) {
            e = root.snapResizeEdge(bottom + dy, top, scrY, scrY + scrH, t)
            snapped = snapped || e.snapped
            bottom = Math.max(Math.min(e.edge, scrY + scrH), top + minH)
        }
        // 固定边万一被推出屏幕（内容区原本就贴边），最后整体夹回屏幕内
        if (left < scrX) { left = scrX; right = Math.max(right, left + minW) }
        if (top < scrY) { top = scrY; bottom = Math.max(bottom, top + minH) }
        if (right > scrX + scrW) { right = scrX + scrW; left = Math.min(left, right - minW) }
        if (bottom > scrY + scrH) { bottom = scrY + scrH; top = Math.min(top, bottom - minH) }
        return { x: left, y: top, w: right - left, h: bottom - top, snapped: snapped }
    }

    // ── 编辑描边外发光（画在内容区后面，不遮挡内容）────────────────
    Rectangle {
        id: glowOuter
        visible: root.editing
        x: frame.x - 7
        y: frame.y - 7
        width: frame.width + 14
        height: frame.height + 14
        radius: 16
        color: "transparent"
        border.width: 6
        border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.08)
    }
    Rectangle {
        id: glowInner
        visible: root.editing
        x: frame.x - 3
        y: frame.y - 3
        width: frame.width + 6
        height: frame.height + 6
        radius: 12
        color: "transparent"
        border.width: 3
        border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.18)
    }

    // ── 内容区（frame）：平时 == 整个窗口；编辑时固定在 (padSide, padTop) ──
    // frame 是「提前设置的最大区域」；背景（不透明/玻璃）与文字不铺满它，而是贴合
    // 实际文字内容：宽度 = 最长一行文字 + 内边距，高度 = 全部文字 + 内边距。
    // 内容超出设定区域时，卡片固定为设定区域大小，文字在区域内裁剪。
    // 卡片靠区域右上角对齐（默认桌面一言常驻右上角），短句时右侧/下方不留大片空白。
    Item {
        id: frame
        x: root.padSide
        y: root.padTop
        width: root.contentW
        height: root.contentH

        readonly property int cardPad: 12

        // 与 Text 完全相同的字体设置，用来量文字的自然宽度（单行不换行）
        FontMetrics {
            id: fmBody
            font.family: root.fam
            font.pixelSize: root.fs
            font.bold: true
        }
        FontMetrics {
            id: fmSmall
            font.family: root.fam
            font.pixelSize: Math.max(9, Math.round(root.fs * 0.72))
            font.bold: false
        }

        function lineWidth(fm, text) {
            var s = (text === undefined || text === null) ? "" : String(text)
            var parts = s.split("\n")
            var w = 0
            for (var i = 0; i < parts.length; i++)
                w = Math.max(w, fm.advanceWidth(parts[i]))
            return w
        }

        // 所有可见文字里最宽一行的自然宽度
        readonly property real naturalWidth: {
            // 显式读取字体相关属性：FontMetrics 的 advanceWidth() 是函数调用，
            // 不会自动建立绑定依赖；这里手动依赖，字号/字体变化时才会重算。
            var _fs = root.fs
            var _fam = root.fam
            var _author = root.showAuthor
            var m = 0
            var qs = root.quotes || []
            for (var i = 0; i < qs.length; i++) {
                var q = qs[i] || {}
                m = Math.max(m, frame.lineWidth(fmBody, q.content || ""))
                if (q.translation)
                    m = Math.max(m, frame.lineWidth(fmSmall, q.translation))
                if (root.showAuthor)
                    m = Math.max(m, frame.lineWidth(fmSmall, "—— " + (q.author || "")))
            }
            return m
        }

        readonly property bool hasCard: (root.quotes || []).length > 0
        // 卡片尺寸：贴合内容，但不超过设定区域（+2px 余量防止字体舍入造成意外换行）
        readonly property int cardW: hasCard
            ? Math.max(1, Math.min(frame.width, Math.ceil(frame.naturalWidth) + 2 + 2 * frame.cardPad))
            : 0
        readonly property int cardH: hasCard
            ? Math.max(1, Math.min(frame.height, Math.ceil(contentCol.implicitHeight) + 1 + 2 * frame.cardPad))
            : 0

        // 卡片：背景 / 玻璃，靠区域右上角对齐（宽度收缩时贴区域右边，高度收缩时贴区域顶边）
        Item {
            id: card
            visible: frame.hasCard
            x: frame.width - frame.cardW
            y: 0
            width: frame.cardW
            height: frame.cardH

            // 液态玻璃开启时用玻璃面板；卡片矩形（屏幕坐标）跟随实际卡片大小
            LiquidGlassPanel {
                id: glass
                anchors.fill: parent
                visible: root.glassOn
                active: root.glassOn
                textureUrl: (root.glassOn && quoteBackend.deskGlassReady)
                            ? ("image://dailyquote/backdrop?v=" + quoteBackend.deskGlassRevision) : ""
                textureReady: quoteBackend.deskGlassReady
                texX: quoteBackend.deskGlassTexX
                texY: quoteBackend.deskGlassTexY
                texW: quoteBackend.deskGlassTexW
                texH: quoteBackend.deskGlassTexH
                cardX: root.contentScreenX + Math.round(card.x)
                cardY: root.contentScreenY + Math.round(card.y)
                cardW: Math.round(card.width)
                cardH: Math.round(card.height)
                radius: 10
                depth: quoteBackend.deskGlassDepth
                frost: quoteBackend.deskGlassFrost
                tintAlpha: quoteBackend.deskGlassTint
                tintColor: quoteBackend.deskGlassTintColor
            }

            // 玻璃关闭时的原有不透明背景
            Rectangle {
                id: bgRect
                anchors.fill: parent
                visible: !root.glassOn
                radius: 10
                color: root.bgOn ? Qt.rgba(0, 0, 0, root.bgOp) : "transparent"
            }
        }

        // 文字裁剪区：卡片内部（内容超出设定区域时裁掉多出来的行）
        Item {
            id: textClip
            x: Math.round(card.x) + frame.cardPad
            y: frame.cardPad
            width: Math.max(0, Math.round(card.width) - 2 * frame.cardPad)
            height: Math.max(0, frame.height - frame.cardPad)
            clip: true

            // 一言内容（原有布局与绑定，保持不变）
            Column {
                id: contentCol
                width: parent.width
                spacing: 8

                Repeater {
                    model: root.quotes
                    delegate: Column {
                        width: parent.width
                        spacing: 2

                        Text {
                            width: parent.width
                            text: modelData.content
                            color: root.tcolor
                            font.family: root.fam
                            font.pixelSize: root.fs
                            font.bold: true
                            wrapMode: Text.Wrap
                            maximumLineCount: 4
                            elide: Text.ElideRight
                        }
                        Text {
                            width: parent.width
                            text: modelData.translation || ""
                            visible: text !== ""
                            color: root.tcolor
                            opacity: 0.85
                            font.family: root.fam
                            font.pixelSize: Math.max(9, Math.round(root.fs * 0.72))
                            wrapMode: Text.Wrap
                        }
                        Text {
                            width: parent.width
                            visible: root.showAuthor
                            text: "—— " + modelData.author
                            color: root.tcolor
                            opacity: 0.75
                            font.family: root.fam
                            font.pixelSize: Math.max(9, Math.round(root.fs * 0.72))
                            horizontalAlignment: Text.AlignRight
                        }
                    }
                }
            }
        }

        // 编辑描边（accent 1.5px），画在内容之上但只有 1.5px，不挡内容
        Rectangle {
            anchors.fill: parent
            visible: root.editing
            radius: 10
            color: "transparent"
            border.width: 1.5
            border.color: root.accent
        }

        // 拖动内容区移动（平时 disabled，禁止拖动/缩放）
        MouseArea {
            id: moveArea
            anchors.fill: parent
            enabled: root.editing
            acceptedButtons: Qt.LeftButton
            cursorShape: root.editing ? Qt.SizeAllCursor : Qt.ArrowCursor
            property bool dragging: false
            onPressed: (mouse) => {
                moveArea.dragging = true
                root.beginDrag("move", moveArea, mouse.x, mouse.y)
            }
            onPositionChanged: (mouse) => {
                if (moveArea.dragging)
                    root.updateDrag(moveArea, mouse.x, mouse.y)
            }
            onReleased: {
                moveArea.dragging = false
                root.endDrag()
            }
            onCanceled: {
                moveArea.dragging = false
                root.endDrag()
            }
        }
    }

    // ── 编辑 HUD：root 顶部 64px 区域，深色半透明圆角条 ─────────────
    Rectangle {
        id: hud
        visible: root.editing
        x: 6
        y: 4
        width: Math.max(0, root.width - 12)
        height: 56
        radius: 12
        color: Qt.rgba(0.05, 0.06, 0.08, 0.92)
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, 0.10)
        clip: true   // 极端宽度下的兜底：内容不溢出圆角条

        // 第一行：标题 + 尺寸徽章 + 按钮；第二行整条宽度放操作提示，
        // 这样默认 380 宽度下提示不会被徽章/按钮挤成省略号
        RowLayout {
            id: hudTopRow
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.leftMargin: root.compact ? 10 : 14
            anchors.rightMargin: root.compact ? 8 : 10
            anchors.topMargin: root.compact ? 14 : 6
            height: 28
            spacing: root.compact ? 6 : 10

            Text {
                id: hudTitle
                visible: !root.compact
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.alignment: Qt.AlignVCenter
                text: "编辑桌面一言"
                color: Qt.rgba(1, 1, 1, 0.94)
                font.pixelSize: 14
                font.bold: true
                elide: Text.ElideRight
            }

            // 紧凑模式下由它把徽章/按钮推到右边
            Item {
                visible: root.compact
                Layout.fillWidth: true
                Layout.preferredHeight: 1
            }

            // 尺寸徽章；吸附时显示「已吸附」
            Rectangle {
                id: sizeBadge
                Layout.alignment: Qt.AlignVCenter
                implicitWidth: badgeText.implicitWidth + 16
                implicitHeight: 24
                radius: 7
                color: root.snapped ? root.accent : Qt.rgba(1, 1, 1, 0.09)
                border.width: 1
                border.color: root.snapped ? "transparent" : Qt.rgba(1, 1, 1, 0.16)

                Text {
                    id: badgeText
                    anchors.centerIn: parent
                    text: {
                        var size = root.contentW + " × " + root.contentH
                        if (!root.snapped)
                            return size
                        // 吸附时显示「已吸附」；极窄时只留状态，避免挤掉按钮
                        return root.hudTight ? "已吸附" : (size + " · 已吸附")
                    }
                    color: root.snapped ? "#0b1220" : Qt.rgba(1, 1, 1, 0.82)
                    font.pixelSize: root.compact ? 10 : 11
                    font.bold: root.snapped
                }
            }

            RowLayout {
                id: hudButtons
                Layout.alignment: Qt.AlignVCenter
                spacing: root.compact ? 6 : 8

                HudBtn {
                    label: "重置"
                    compactMode: root.compact
                    accentColor: root.accent
                    visible: !root.compact
                    onClicked: quoteBackend.resetDesktopDefaults()
                }
                HudBtn {
                    label: "取消"
                    compactMode: root.compact
                    accentColor: root.accent
                    onClicked: quoteBackend.cancelDesktopEdit()
                }
                HudBtn {
                    label: "保存"
                    primary: true
                    compactMode: root.compact
                    accentColor: root.accent
                    onClicked: quoteBackend.confirmDesktopEdit()
                }
            }
        }

        Text {
            id: hudHint
            visible: !root.compact
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: hudTopRow.bottom
            anchors.leftMargin: 14
            anchors.rightMargin: 10
            anchors.topMargin: 3
            text: "拖动移动 · 拖角缩放 · Esc 取消 · Enter 保存"
            color: Qt.rgba(1, 1, 1, 0.52)
            font.pixelSize: 10
            elide: Text.ElideRight
        }
    }

    // ── 8 个缩放手柄（放在内容区外扩区，只有编辑时可见）────────────
    Item {
        id: handlesLayer
        visible: root.editing
        x: frame.x
        y: frame.y
        width: frame.width
        height: frame.height

        Repeater {
            model: [
                // 4 角 20x20 圆角方块 / 4 边 8x24、24x8 胶囊
                { mode: "tl", kind: "corner", cursor: Qt.SizeFDiagCursor },
                { mode: "t", kind: "h", cursor: Qt.SizeVerCursor },
                { mode: "tr", kind: "corner", cursor: Qt.SizeBDiagCursor },
                { mode: "r", kind: "v", cursor: Qt.SizeHorCursor },
                { mode: "br", kind: "corner", cursor: Qt.SizeFDiagCursor },
                { mode: "b", kind: "h", cursor: Qt.SizeVerCursor },
                { mode: "bl", kind: "corner", cursor: Qt.SizeBDiagCursor },
                { mode: "l", kind: "v", cursor: Qt.SizeHorCursor }
            ]
            delegate: Rectangle {
                id: handleBox
                readonly property var spec: modelData
                width: spec.kind === "corner" ? 20 : (spec.kind === "h" ? 24 : 8)
                height: spec.kind === "corner" ? 20 : (spec.kind === "h" ? 8 : 24)
                radius: spec.kind === "corner" ? 5 : 4
                x: (spec.mode.indexOf("l") >= 0) ? -width / 2
                   : (spec.mode.indexOf("r") >= 0) ? parent.width - width / 2
                   : parent.width / 2 - width / 2
                y: (spec.mode.indexOf("t") >= 0) ? -height / 2
                   : (spec.mode.indexOf("b") >= 0) ? parent.height - height / 2
                   : parent.height / 2 - height / 2
                color: root.accent
                border.width: 1
                border.color: Qt.rgba(1, 1, 1, 0.55)
                opacity: handleArea.dragging ? 1.0 : (handleArea.containsMouse ? 0.95 : 0.75)

                MouseArea {
                    id: handleArea
                    property bool dragging: false
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: handleBox.spec.cursor
                    onPressed: (mouse) => {
                        handleArea.dragging = true
                        root.beginDrag(handleBox.spec.mode, handleArea, mouse.x, mouse.y)
                    }
                    onPositionChanged: (mouse) => {
                        if (handleArea.dragging)
                            root.updateDrag(handleArea, mouse.x, mouse.y)
                    }
                    onReleased: {
                        handleArea.dragging = false
                        root.endDrag()
                    }
                    onCanceled: {
                        handleArea.dragging = false
                        root.endDrag()
                    }
                }
            }
        }
    }

    // ── 键盘：Esc 取消 / Enter 保存 / 方向键微调（Shift 10px）────────
    Shortcut {
        sequence: "Escape"
        enabled: root.editing
        onActivated: quoteBackend.cancelDesktopEdit()
    }
    Shortcut {
        sequence: "Return"
        enabled: root.editing
        onActivated: quoteBackend.confirmDesktopEdit()
    }
    Shortcut {
        sequence: "Enter"
        enabled: root.editing
        onActivated: quoteBackend.confirmDesktopEdit()
    }
    Shortcut {
        sequence: "Left"
        enabled: root.editing
        onActivated: quoteBackend.nudgeDesktop(-1, 0)
    }
    Shortcut {
        sequence: "Right"
        enabled: root.editing
        onActivated: quoteBackend.nudgeDesktop(1, 0)
    }
    Shortcut {
        sequence: "Up"
        enabled: root.editing
        onActivated: quoteBackend.nudgeDesktop(0, -1)
    }
    Shortcut {
        sequence: "Down"
        enabled: root.editing
        onActivated: quoteBackend.nudgeDesktop(0, 1)
    }
    Shortcut {
        sequence: "Shift+Left"
        enabled: root.editing
        onActivated: quoteBackend.nudgeDesktop(-10, 0)
    }
    Shortcut {
        sequence: "Shift+Right"
        enabled: root.editing
        onActivated: quoteBackend.nudgeDesktop(10, 0)
    }
    Shortcut {
        sequence: "Shift+Up"
        enabled: root.editing
        onActivated: quoteBackend.nudgeDesktop(0, -10)
    }
    Shortcut {
        sequence: "Shift+Down"
        enabled: root.editing
        onActivated: quoteBackend.nudgeDesktop(0, 10)
    }

    // ── HUD 按钮（自绘，定义在文件末尾的内联组件）────────────────
    component HudBtn: Rectangle {
        id: btn
        property string label: ""
        property bool primary: false
        property bool compactMode: false
        property color accentColor: "#4099b2"
        signal clicked()

        implicitWidth: btnLabel.implicitWidth + (btn.compactMode ? 18 : 24)
        implicitHeight: 28
        radius: 8
        color: btn.primary
               ? btn.accentColor
               : (btnMouse.containsMouse ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(1, 1, 1, 0.07))
        border.width: btn.primary ? 0 : 1
        border.color: Qt.rgba(1, 1, 1, 0.20)

        Text {
            id: btnLabel
            anchors.centerIn: parent
            text: btn.label
            color: btn.primary ? "#0b1220" : Qt.rgba(1, 1, 1, 0.9)
            font.pixelSize: btn.compactMode ? 11 : 12
            font.bold: btn.primary
        }
        MouseArea {
            id: btnMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: btn.clicked()
        }
    }
}
