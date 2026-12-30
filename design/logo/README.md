# DeepDive 深潜

鲸尾向下弯入浪尖，两颗气泡向上浮起。彩色版沿用界面的暮光紫，菜单栏版加粗了尾柄和浪尖，并拉开了两颗气泡的间距。

![macOS 应用图标](DeepDive-macOS.png)

| 用途 | 文件 |
| --- | --- |
| 编辑彩色图标 | [DeepDive.svg](DeepDive.svg)，包含独立的底色、鲸尾、海浪和气泡图层 |
| 应用内图标与宣传素材 | [DeepDive.png](DeepDive.png)，1024 × 1024，圆角外透明 |
| macOS 应用包（满版方形，交给系统圆角/图标底板裁切，避免 macOS 26+ 出现灰色外框） | [DeepDive.icns](DeepDive.icns)，含 16、32、128、256、512 点的普通和 Retina 版本；源文件 [DeepDive-app-icon.svg](DeepDive-app-icon.svg) |
| macOS 图标预览 | [DeepDive-macOS.png](DeepDive-macOS.png)，512 × 512 |
| 单色标志 | [DeepDiveMark.svg](DeepDiveMark.svg)，可用 `currentColor` 着色 |
| 菜单栏 | [DeepDiveTemplate.svg](DeepDiveTemplate.svg) 和 [44 × 44 PNG](DeepDiveTemplate.png)，按 22 点显示并启用模板渲染 |

此目录存放设计源文件；应用运行时与构建脚本已通过 `deepdive/client/assets/` 接入这些资源（`DeepDive.png`、`DeepDiveTemplate.png`、`DeepDive.icns`）。

<details>
<summary>概念图提示词</summary>

概念草图使用内置 imagegen 生成。最终图标由 SVG 路径和渐变绘制。

```text
Use case: logo-brand. A single original macOS application icon concept for DeepDive, a Chinese voice and vision desktop copilot. Square canvas, centered, straight-on flawless rounded superellipse tile filling 88 percent of the frame, very soft shadow on ice-pale lavender studio background. A large elegant luminous white whale tail rising above the sea at the moment of a deep dive, seen from directly behind, iconic two flukes fanning out to the upper left and right, broad tactile curved fins carved with a soft V notch in the center. The base of the tail curves down and curls gracefully into a single sweeping crest of a wave below in one continuous shape. A pair of perfectly round floating pearl bubbles ascending diagonally above the notch. Bold custom vector silhouette with generous negative space, readable when tiny. The flukes are snow-white softly molded opaline glass with pale periwinkle reflected light under them. Gorgeous saturated twilight iris purple and electric violet glass tile, lavender glow at the upper left to deep indigo at bottom, one subtle clear glass rim, crisp edges, soft ambient occlusion. Tasteful restraint and premium detail. No text, no letters, no stars, no whole animal body or face, no scenery, no horizon, no multiple options or grid, no extra decoration, no UI.
```
</details>
