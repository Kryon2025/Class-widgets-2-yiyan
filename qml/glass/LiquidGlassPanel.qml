import QtQuick
import QtQuick.Window

// 液态玻璃面板（实验性）。
//
// 由插件自建的 QQuickView（独立引擎）加载，因此只能 import QtQuick 系模块。
// 采样后端抓屏得到的桌面纹理 image://dailyquote/backdrop（纹理 = 内容区 + GLASS_PAD 外扩），
// 用 ShaderEffect 做圆角透镜折射 + 边缘色散 + 镜面高光 + 顶部柔光 + 极轻磨砂/tint。
//
// 坐标约定见 _dq_work/SPEC.md 第 2 节：
//   Image 放在 (texX-cardX, texY-cardY)，尺寸 texW x texH；
//   ShaderEffect 几何 = 同一纹理矩形，uv 0..1 对应整张纹理；
//   着色器里 res = texSize*dpr、cardOrigin = (cardX-texX, cardY-texY)*dpr、cardSize = (cardW,cardH)*dpr。
//
// active=false / textureReady=false / 软件渲染 / 几何缺失时只显示圆角半透明 fallback。
Item {
    id: root

    // ── 公开属性（桌面 QML 依赖，勿改名）────────────────────────────
    property bool active: false
    property string textureUrl: ""
    property bool textureReady: false
    property int texX: 0
    property int texY: 0
    property int texW: 0
    property int texH: 0
    property int cardX: 0
    property int cardY: 0
    property int cardW: 0
    property int cardH: 0
    property real radius: 10
    property real depth: 0.9
    property real frost: 0.12
    property real tintAlpha: 0.14
    property color tintColor: "#0B1220"
    property real whiten: 0.04
    property real aberration: 0.35
    property real highlight: 1.05
    property real sheen: 0.7

    // ── 内部状态 ───────────────────────────────────────────────────
    // tintColor 亮度决定 fallback 走深色还是浅色玻璃
    readonly property bool dark: (0.2126 * tintColor.r + 0.7152 * tintColor.g + 0.0722 * tintColor.b) < 0.5
    readonly property real dpr: (typeof Screen !== "undefined" && Screen.devicePixelRatio > 0)
                                 ? Screen.devicePixelRatio : 1.0
    // 软件光栅化跑不动 ShaderEffect，只走 fallback
    readonly property bool software: GraphicsInfo.api === GraphicsInfo.Software
    readonly property bool geometryOk: texW > 0 && texH > 0 && cardW > 0 && cardH > 0
    // 纹理至少成功加载过一次才允许上玻璃；URL 每帧变化时状态会短暂回到 Loading，
    // 这里只锁存 Ready / 只在 Error 时撤下，避免 fallback 与玻璃之间闪烁。
    property bool textureLoaded: false
    readonly property bool shaderActive: active && textureReady && textureLoaded && geometryOk
                                         && textureUrl !== "" && !software

    onActiveChanged: if (!active) textureLoaded = false

    function requestTextureUpdate() {
        if (shaderActive)
            backdropSource.scheduleUpdate()
    }

    onShaderActiveChanged: requestTextureUpdate()
    onTextureUrlChanged: Qt.callLater(requestTextureUpdate)
    onTexWChanged: requestTextureUpdate()
    onTexHChanged: requestTextureUpdate()
    onCardXChanged: requestTextureUpdate()
    onCardYChanged: requestTextureUpdate()
    onCardWChanged: requestTextureUpdate()
    onCardHChanged: requestTextureUpdate()
    onWidthChanged: requestTextureUpdate()
    onHeightChanged: requestTextureUpdate()
    onVisibleChanged: if (visible) requestTextureUpdate()

    // ── fallback：圆角半透明（深/浅按 tintColor 亮度）──────────────
    Rectangle {
        anchors.fill: parent
        visible: !root.shaderActive
        radius: root.radius
        color: root.dark ? Qt.rgba(0.055, 0.063, 0.082, 0.46)
                         : Qt.rgba(1.0, 1.0, 1.0, 0.46)
        border.width: 1
        border.color: root.dark ? Qt.rgba(1.0, 1.0, 1.0, 0.16)
                                : Qt.rgba(1.0, 1.0, 1.0, 0.72)
    }

    // ── 抓屏纹理：只作为 ShaderEffectSource 的采样源，不画进场景 ──
    Image {
        id: backdropImage
        x: root.texX - root.cardX
        y: root.texY - root.cardY
        width: Math.max(1, root.texW)
        height: Math.max(1, root.texH)
        source: (root.active && root.textureUrl !== "") ? root.textureUrl : ""
        fillMode: Image.Stretch
        cache: false
        asynchronous: false
        smooth: true
        // hideSource 会把它从场景里隐藏；这里显式 true 是为了让 Image 正常完成加载/更新
        visible: true
    }

    Connections {
        target: backdropImage
        function onStatusChanged() {
            if (backdropImage.status === Image.Ready) {
                root.textureLoaded = true
                backdropSource.scheduleUpdate()
            } else if (backdropImage.status === Image.Error) {
                root.textureLoaded = false
            }
        }
    }

    ShaderEffectSource {
        id: backdropSource
        // 只作为纹理提供者，绝不画进场景（否则会把抓屏矩形直接盖在卡片上）
        visible: false
        sourceItem: backdropImage
        sourceRect: Qt.rect(0, 0, backdropImage.width, backdropImage.height)
        textureSize: Qt.size(Math.max(1, Math.round(backdropImage.width * root.dpr)),
                             Math.max(1, Math.round(backdropImage.height * root.dpr)))
        hideSource: true
        live: false
        recursive: false
        smooth: true
    }

    // ── 玻璃着色器 ────────────────────────────────────────────────
    // 几何 = 纹理矩形；uv 0..1 对应整张纹理。属性声明顺序必须与 shader 的
    // uniform buf 完全一致（std140）：texSize, dpr, cardOrigin, cardSize,
    // radius, depth, frost, aberration, highlight, whiten, tintAlpha, sheen, tintColor
    ShaderEffect {
        id: glassEffect
        x: root.texX - root.cardX
        y: root.texY - root.cardY
        width: Math.max(1, root.texW)
        height: Math.max(1, root.texH)
        visible: root.shaderActive

        property var source: backdropSource
        property vector2d texSize: Qt.vector2d(Math.max(1, root.texW), Math.max(1, root.texH))
        property real dpr: root.dpr
        property vector2d cardOrigin: Qt.vector2d(root.cardX - root.texX, root.cardY - root.texY)
        property vector2d cardSize: Qt.vector2d(Math.max(1, root.cardW), Math.max(1, root.cardH))
        property real radius: root.radius
        property real depth: root.depth
        property real frost: root.frost
        property real aberration: root.aberration
        property real highlight: root.highlight
        property real whiten: root.whiten
        property real tintAlpha: root.tintAlpha
        property real sheen: root.sheen
        property color tintColor: root.tintColor

        vertexShader: "shaders/liquid_glass.vert.qsb"
        fragmentShader: "shaders/liquid_glass.frag.qsb"
        supportsAtlasTextures: false
    }
}
