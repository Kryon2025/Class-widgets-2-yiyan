#version 440

// 液态玻璃：顶点着色器（Qt ShaderEffect 标准直通）。
// 与 liquid_glass.frag 保持完全一致的 uniform block（SPEC 第 2 节，std140 顺序不可改）。

layout(location = 0) in vec4 qt_Vertex;
layout(location = 1) in vec2 qt_MultiTexCoord0;

layout(location = 0) out vec2 qt_TexCoord0;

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

void main() {
    qt_TexCoord0 = qt_MultiTexCoord0;
    gl_Position = qt_Matrix * qt_Vertex;
}
