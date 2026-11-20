# 四季画心

江南溪桥、山间古寺、湖畔小亭各有四张 768 × 768 的 WebP。每组先用 OpenAI ImageGen 制作夏景，再分别以这一张夏景为参考改绘春、秋、冬。画框、题签和落款由浏览器在导出时绘制。

| 场景 | 用来检查位置的景物 | 制作记录 |
| --- | --- | --- |
| 江南溪桥 | 桥拱、桥墩、民居与河岸 | [生成与配准](bridge/notes.md) |
| 山间古寺 | 前殿屋檐、石阶和山脊 | [生成与配准](temple/notes.md) |
| 湖畔小亭 | 亭檐、立柱、岸石和远山 | [生成与配准](pavilion/notes.md) |

替换一个场景时，提供同尺寸、同构图的正方形 `summer.webp`、`spring.webp`、`autumn.webp` 和 `winter.webp`。用半透明叠图检查刚性轮廓，避免画笔边界处出现双重屋檐或岸线。缩略图的取景位置和场景描述在 [scenes.json](../scenes.json) 中。

画作和示例中项目可授权的素材以「画中四时 / Painted Seasons」署名，采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。
