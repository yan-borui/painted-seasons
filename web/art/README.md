# 四季画心

江南溪桥、山间古寺、湖畔小亭各有四张 768 × 768 的 WebP。每组先用 OpenAI ImageGen 制作夏景，再分别以这一张夏景为参考改绘春、秋、冬。画框、题签和落款由浏览器在导出时绘制。

| 场景 | 用来检查位置的景物 | 制作记录 |
| --- | --- | --- |
| 江南溪桥 | 桥拱、桥墩、民居与河岸 | [生成与配准](bridge/notes.md) |
| 山间古寺 | 前殿屋檐、石阶和山脊 | [生成与配准](temple/notes.md) |
| 湖畔小亭 | 亭檐、立柱、岸石和远山 | [生成与配准](pavilion/notes.md) |

替换一个场景时，提供同尺寸、同构图的正方形 `summer.webp`、`spring.webp`、`autumn.webp` 和 `winter.webp`。用半透明叠图检查刚性轮廓，避免画笔边界处出现双重屋檐或岸线。缩略图的取景位置和场景描述在 [scenes.json](../scenes.json) 中。

画作和示例中项目可授权的素材以「画中四时 / Painted Seasons」署名，采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。

## 画室界面

页角的远山取自「山间古寺」和「江南溪桥」的夏景。四只色碟悬停时显示同一位置的季景。开场墨稿和圆形小景里的墨迹由[画室](../wash.js)从当前画作提取，只在界面显示。

工具栏与画布指针共用[毛笔](ink-brush.svg)和[橡皮](eraser.svg)。[笔锋](../brush.js)沿用毛笔的竹管，按季色、笔径、浓度和行笔方向重绘笔毫。橡皮的落点由[画室样式](../studio.css)中的 `--tip-x` 和 `--tip-y` 定位。四段短弧随笔径和画布尺寸变化。

[印石](seal-stone.svg)用来指示钤印位置。[印面](../seal.js)按用户输入排字，朱文留红字，白文留出纸底。只有印面随画笺导出。

题字使用 [Ma Shan Zheng](https://fonts.google.com/specimen/Ma+Shan+Zheng) 的[本地字形子集](ma-shan-zheng.woff2)，由 Google Fonts 按界面用字提供。Copyright 2018 The Ma Shan Zheng Project Authors，采用 [SIL Open Font License 1.1](OFL.txt)。
