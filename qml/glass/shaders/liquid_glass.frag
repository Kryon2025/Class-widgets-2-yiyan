#version 440

// 液态玻璃（Liquid Glass）片段着色器 —— com.daily.quote 桌面一言。
//
// 采样对象是后端抓屏得到的「桌面纹理」（image://dailyquote/backdrop），
// 纹理 = 内容区 + GLASS_PAD 外扩，因此卡片边缘可以采到卡片之外的内容。
// 效果：圆角透镜折射（边缘最强、中心为 0）+ 边缘轻微色散 + 左上镜面高光
//      + 顶部柔光 + 极轻磨砂与白雾 + tint 保证白字可读。
//
// 坐标约定（SPEC 第 2 节，勿改）：
//   res        = texSize * dpr                      纹理设备像素
//   p          = uv * res                            当前设备像素坐标
//   center     = cardOrigin * dpr + cardSize * dpr/2 卡片中心的设备像素坐标
//   cardOrigin = (cardX - texX, cardY - texY)（逻辑像素）
//   圆角 SDF 相对卡片中心；所有位移以设备像素计算后除以 res 归一到 uv。
//
// uniform 顺序必须与 QML 里 ShaderEffect 的属性声明顺序完全一致（std140）：
//   texSize, dpr, cardOrigin, cardSize, radius, depth, frost, aberration,
//   highlight, whiten, tintAlpha, sheen, tintColor

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 texSize;
    float dpr;
    vec2 cardOrigin;
    vec2 cardSize;
    float radius;
    float depth;
    float frost;
    float aberration;
    float highlight;
    float whiten;
    float tintAlpha;
    float sheen;
    vec4 tintColor;
};
layout(binding = 1) uniform sampler2D source;

float roundedBoxSdf(vec2 p, vec2 halfSize, float r) {
    vec2 q = abs(p) - halfSize + vec2(r);
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}

vec3 backdrop(vec2 uv, vec2 texel) {
    return texture(source, clamp(uv, texel, vec2(1.0) - texel)).rgb;
}

void main() {
    vec2 res = max(texSize * dpr, vec2(2.0));
    vec2 uv = clamp(qt_TexCoord0, vec2(0.0), vec2(1.0));
    vec2 p = uv * res;

    vec2 cardPx = max(cardSize * dpr, vec2(2.0));
    vec2 center = cardOrigin * dpr + cardPx * 0.5;
    vec2 halfCard = cardPx * 0.5;
    float rad = clamp(radius * dpr, 0.0, min(halfCard.x, halfCard.y));
    float sdf = roundedBoxSdf(p - center, halfCard, rad);

    // 卡片外：完全透明（桌面/下层内容原样透出）
    float aa = 1.0;
    float inside = smoothstep(aa, -aa, sdf);
    if (inside <= 0.002) {
        fragColor = vec4(0.0);
        return;
    }

    float edgeD = max(-sdf, 0.0);
    float depthK = clamp(depth, 0.0, 2.0);
    float minSide = min(halfCard.x, halfCard.y);

    // 边缘折射带：越靠近卡片边界弯折越强，中心保持完全清晰
    float band = min(max(9.0 * dpr, (10.0 + 14.0 * depthK) * dpr), minSide * 0.32);
    float t = clamp(edgeD / max(band, 1e-3), 0.0, 1.0);
    float lens = pow(1.0 - t, 2.0);   // 1 = 边界，0 = 带内侧
    float rim = pow(1.0 - t, 4.0);    // 更窄的边缘亮带

    vec2 dir = (p - center) / max(halfCard, vec2(1.0));
    vec2 n = dir / max(length(dir), 1e-4);

    vec2 texel = 1.0 / res;

    // 透镜位移：玻璃边缘把背后内容「折」进来（像素单位，除以 res 归一）
    float shift = min(lens * (6.0 + 9.0 * depthK) * dpr, minSide * 0.10);
    vec2 sampleUv = clamp(uv - n * (shift / res), texel, vec2(1.0) - texel);

    // 边缘色散：R / B 相对 G 反向偏移，只在边缘明显
    float ca = clamp(aberration, 0.0, 2.0) * (0.45 + 1.8 * lens) * dpr;
    vec2 caUv = n * (ca / res);

    vec3 col;
    col.r = backdrop(sampleUv + caUv, texel).r;
    col.g = backdrop(sampleUv, texel).g;
    col.b = backdrop(sampleUv - caUv, texel).b;

    // 极轻磨砂：默认几乎不模糊（清澈玻璃优先），frost 调大才明显
    float fr = clamp(frost, 0.0, 1.0);
    if (fr > 0.002) {
        float rr = fr * (2.0 + 7.0 * lens) * dpr;
        vec2 o = vec2(rr) / res;
        vec3 acc = col;
        acc += backdrop(sampleUv + vec2(o.x, 0.0), texel);
        acc += backdrop(sampleUv - vec2(o.x, 0.0), texel);
        acc += backdrop(sampleUv + vec2(0.0, o.y), texel);
        acc += backdrop(sampleUv - vec2(0.0, o.y), texel);
        col = acc * 0.2;
    }

    // 轻微去饱和 + 提一点对比：玻璃后面的色块不要糊成一片
    float lum = dot(col, vec3(0.2126, 0.7152, 0.0722));
    col = mix(vec3(lum), col, 0.95);
    col = clamp((col - 0.5) * 1.05 + 0.5, 0.0, 1.0);

    // 白雾（极轻）+ 玻璃 tint：保证白字在任何桌面上都可读
    col = mix(col, vec3(1.0), clamp(whiten, 0.0, 0.4));
    col = mix(col, tintColor.rgb, clamp(tintAlpha, 0.0, 0.6));

    // 顶部柔光（相对卡片上缘，不是整张纹理）
    float cy = clamp((p.y - center.y) / max(halfCard.y, 1.0) * 0.5 + 0.5, 0.0, 1.0);
    float topSheen = pow(1.0 - cy, 2.0);
    col += vec3(clamp(sheen, 0.0, 2.0) * 0.08 * topSheen);

    // 镜面高光：左上来光，边缘最强
    vec2 lightDir = normalize(vec2(-0.55, -0.85));
    float ndl = clamp(dot(n, lightDir), 0.0, 1.0);
    col += vec3(rim * (0.20 + 0.80 * ndl) * clamp(highlight, 0.0, 2.0) * 0.30);

    // 右下边缘轻微压暗：玻璃厚度感
    col *= 1.0 - 0.14 * rim * (1.0 - ndl);

    // 边缘 1px 壳高光
    float line = smoothstep(1.6 * dpr, 0.0, edgeD);
    col = mix(col, vec3(1.0), line * (0.10 + 0.26 * ndl));

    // 预乘 alpha 输出
    fragColor = vec4(col, 1.0) * inside * qt_Opacity;
}
