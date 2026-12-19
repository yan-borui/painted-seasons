# 画中四时

一间用笔迹给山水换季的浏览器画室。打开「江南溪桥」，选「秋染」，沿桥边的树冠刷过，树叶会泛起朱红，桥洞下的水仍留着夏色。可以接着给远山添雪，最后题字、落款，导出自己的画笺。

<img src="examples/two-seasons.png" width="480" alt="画室实际导出的《溪山两时》，桥边是秋叶，远山落了薄雪，桥下仍是夏景">

## 在本地打开

电脑需要 Python 3.7 或更高版本。Windows 上把代码包**全部解压**，进入 `painted-seasons` 文件夹，双击 **打开画室.cmd**。浏览器会自动打开「江南溪桥」。作画时保留启动窗口，下载作品后即可关闭。macOS 和 Linux 可在同一文件夹运行 `python3 tools/open_studio.py`。

双击入口会选用一个空闲的本机端口。需要固定地址时，在仓库根目录运行以下命令。

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory web
```

此时在浏览器打开 [本地画室](http://127.0.0.1:8000/)。三个场景的四季画心都随仓库提供，画笔和 PNG 导出均在浏览器本地运行。

## 试着画一幅

1. 点圆形小景翻到下一幅，悬停看局部墨稿，用 `Tab` 聚焦看整幅小景的墨稿。点一只色碟蘸色，把笔尖停在树冠上试色，移开就会还原。触屏可开启「按住试色」，松手后继续画。窄屏上，小景在画布上方，色碟在下方。[桌面画室](examples/studio.png) · [窄屏画室](examples/studio-mobile.png)
2. 拖动三道墨痕上的笔尖，分别调笔径、浓度和边缘柔和度。慢慢运笔铺开笔腹，快划收窄笔锋，压感笔还会随轻重改变笔迹。「夏荫」和橡皮都能刷淡季色。夏荫保留这处的四联换季范围，橡皮会把范围一起擦淡。
3. 用「撤销」或 `Ctrl+Z` 退回上一笔，「清空」在确认后移除本景笔迹。按住空格看原画，松开回到画稿。用 `Tab` 聚焦按钮时，空格执行该按钮。点「多尺度融合」切换到「直接覆盖」，比较同一笔在树冠或屋檐上的边缘。
4. 点「赏画」或双击画心放大查看，停下操作后工具淡出。选「回放」看当前画稿一笔笔展开，拖动进度可定位，空格暂停或继续。速度可在原速、双速和半速之间切换。双击画心或按 `Esc` 返回。
5. 点击「导出作品」。「单幅画笺」保留画上的全部季色，按这一景留下的颜色拟题。你可以改题、留白，再写落款。「四季四联」在同一片涂画范围里分别展示春夏秋冬。上图的树冠和远山画过六笔，四联中只有这些位置随季节变化。未落笔或已全部擦净时，四联展示四幅完整季景。[查看同一画稿导出的《一溪四时》](examples/two-seasons-quad.png)
6. 选「竖排题款」写字，回车换列。选四种字体之一、字号和墨色，拖到画面留白处，点「题在此处」确认。实际字体取决于本机字库。四联里可点选任意一幅。选「亲手钤印」，写一至四字印文，选朱文或白文，轻点画笺盖印。也可以用方向键微调位置，回车确认，`Esc` 取消。盖好后可以重盖或撤印。
7. 点画笺上的细节，预览会按 PNG 原尺寸显示，可以滚动看笔缘和落款。点「看全幅」或按 `Esc` 回到题款，再点「下载 PNG」保存作品。[四联全幅](experiments/figures/verify_mobile_quad.png) · [点开冬幅看桥边的树](experiments/figures/verify_mobile_quad_detail.png)

题签与落款一行排不下时，落款另起一行。每幅画分别记住笔迹和两种版式的题签，落款在三景间共用。同一标签页刷新后可继续画、逐笔撤销。画心上的竖排题款与印章按场景、版式分别保留至刷新或关闭页面。成品请及时下载 PNG。

| [山间古寺 ·《山寺初雪》](examples/temple-snow.png) | [湖畔小亭 ·《亭畔春色》](examples/pavilion-spring.png) |
| --- | --- |
| <img src="examples/temple-snow.png" width="310" alt="两重屋檐和石阶上落了薄雪，古寺两旁仍是绿树"> | <img src="examples/pavilion-spring.png" width="310" alt="湖心小洲开了粉花，亭旁垂柳染上嫩绿，水中留着夏日的倒影"> |
| 用「冬雪」沿两重屋檐各走一笔，再沿左下石阶向山门画，把笔径逐渐调小。 | 用「春生」扫过左侧湖心小洲，在亭旁添几笔嫩柳与花枝，把两岸之间的水面留出来。 |

## 从哪里开始改

| 想改的地方 | 入口 |
| --- | --- |
| 换一套画风，制作或替换候选图 | [素材与制作记录](web/art/README.md)、[场景目录](web/scenes.json) |
| 调整墨痕滑杆、笔速、压感和融合 | [参数滑杆](web/ink-controls.js)、[逐点笔宽](web/nib.js)、[笔迹蒙版与金字塔](web/blend.js) |
| 改赏画与回放 | [回放进度与笔迹插值](web/gallery.js)、[赏画布局](web/gallery.css) |
| 调整拖笔时的局部重绘 | [原尺寸预览](web/preview.js) |
| 改蘸色、运笔和墨稿 | [动态笔锋](web/brush.js)、[墨稿](web/wash.js)、[画室用字和素材](web/art/README.md) |
| 改翻页、展卷和钤印 | [翻页与展卷](web/folio.js)、[印面与选位](web/seal.js)、[钤印样式](web/seal.css) |
| 改笔刷操作、画稿恢复和画室界面 | [交互](web/studio.js)、[画稿](web/drafts.js)、[季节](web/seasons.js)、[样式](web/studio.css) |
| 改自选图片四季合成（前端极速 / 本地 AI） | [前端传统算法 v2](web/synthesize.js)、[本地 AI 画室后端](tools/studio_ai_server.py) |
| 改画笺尺寸、题签、落款或四联排版 | [装裱与导出](web/sheet.js)、[竖排题款](web/inscription.js) |

## 上传任意图片换季

点击顶栏「上传图片」或将图片拖入画心，画室会从中央裁出方形画面。窄屏上用向上的箭头上传。点上传按钮旁的下拉箭头可选择合成方式。

- **前端极速**：浏览器本地传统算法（[web/synthesize.js](web/synthesize.js)），无需安装依赖，1 秒内出图。
- **AI 精细**：本地运行 `FLUX.2-klein-4B` + 刚性区流轨迹锚定（[tools/studio_ai_server.py](tools/studio_ai_server.py)），支持厚雪融化、黑白水墨上色等复杂场景，生成时画布会显示实时进度与等待提示，可随时切换回前端极速。

### 方案对比

| 方案 | 原理 | 耗时（768×768） | 桥拱 `2px F1`（春/秋/冬） | 适用范围 |
| --- | --- | --- | :---: | --- |
| **GPT ImageGen**（预制基线） | 云端生成 + 人工筛选配准 | 离线预制 | `0.83 / 0.89 / 0.77` | 画风与对齐标杆，仅限内置三景 |
| **传统语义+深度（v5）** | `SegFormer-B0` + `Depth-Anything-V2` 逐像素重着色 | ~1 s（4 季，MPS） | `0.94 / 0.97 / 0.88` | 零几何偏移、保树干与倒影，但不支持融雪与黑白画上色（[传统评测](experiments/traditional_synth/report.md)） |
| **FLUX.2-klein-4B + 轨迹锚定** | 4B 轻量流模型 + 零训练刚性/透明区潜空间锚定 | 22–31 s/张（16G Mac）；~1–2 s/张（4090） | `0.74 / 0.89 / 0.74` | 全场景通用，几何一致性达到画室可用水平（[生成评测](experiments/generative_synth/report.md)） |

### 启用本地 AI 后端（可选）

仅用内置三景或「前端极速」无需配置。启用「AI 精细」需 Python 3.10–3.12（建议 16 GB 统一内存 Mac 或 ≥12 GB 显存 GPU）：

```sh
python3 -m venv .venv && source .venv/bin/activate
pip install torch diffusers transformers accelerate pillow numpy scipy opencv-python-headless modelscope
```

需要下载的模型（不随仓库分发）：
- **`black-forest-labs/FLUX.2-klein-4B`**（图像生成模型，约 16 GB；国内可用 ModelScope 拉取）：
  ```sh
  .venv/bin/python -c "from modelscope import snapshot_download; snapshot_download('black-forest-labs/FLUX.2-klein-4B', ignore_patterns=['flux-2-klein-4b.safetensors'])"
  ```
- **`nvidia/segformer-b0-finetuned-ade-512-512`**（语义分割模型，约 15 MB，自动刚性掩码，首次运行自动下载）
- **`depth-anything/Depth-Anything-V2-Small-hf`**（深度预测模型，约 98 MB，仅复现传统 `v5` 实验需要）

启动本地 AI 画室（自动打开浏览器，右侧显示「本地 AI 就绪」即可使用）：

```sh
.venv/bin/python tools/studio_ai_server.py
```

### 一笔颜色怎样落到纸上

每笔保存轨迹、季节和笔刷参数。新毛笔笔迹逐点记录宽度，按运笔方向收锋，在笔腹外缘留出细微飞白。旧稿和橡皮沿用等宽笔形。同一笔内的重叠部分取最大覆盖度，抬笔重刷才会叠色。笔尖离开纸边时继续记录轨迹，只给扫过的纸面着色。[等宽笔迹的树冠往返实测](experiments/figures/canopy_drag.png)

回放根据轨迹长度安排节奏，使用画稿中保留的笔迹、笔宽和当前融合方式重新绘制。回放使用独立的画布和蒙版，关闭后可继续作画。

想在秋叶和薄雪相交处多留一些秋色，可以先淡刷冬雪，再横过枝头刷秋染。交换两笔先后，单幅的交叠颜色会变。四联按两笔合起来的涂画范围分别换季，这两种笔序得到同一张四联。[溪桥上两种笔序的实际画心](experiments/figures/brush_order.png)

画室自行实现五点低通滤波、两倍降采样、上采样和拉普拉斯残差重建。五个尺度分别按蒙版混合季景与夏景之差，再从粗到细重建。窄笔扫过树冠时，笔芯会留一些夏色，宽笔更接近整片秋叶。想沿细枝留一道浅秋，可以试试低浓度的「直接覆盖」。切换算法会重绘整幅画稿。拖动时，后台线程在 768 像素原画上只重算笔尖附近受影响的区域，远处桥石的墨纹保持清晰。导出时再加装裱和落款。[相近秋色下的树冠笔缘](experiments/figures/matched_core.png) · [细笔和宽笔的同位置对照](experiments/figures/blend_depth.png) · [笔缘实测数据](experiments/metrics_blend.json)

### 素材、模型与许可

首版用 OpenAI ImageGen 制作三幅淡设色夏景，再以各自夏景为参考逐季改绘。12 张画心统一为 768 × 768，并按建筑、山脊和岸线做过叠图配准。ChordEdit 离线脚本已在单张 RTX 4090 上生成 21 张对照候选。画室采用现有素材，以保留局部换季时的季色和轮廓衔接。[同一笔画出的春、秋、冬](experiments/figures/material_strokes.png) · [桥栏与屋檐的边缘测量](experiments/metrics_edges.json) · [离线生成说明](tools/README.md) · [素材制作记录](web/art/README.md)

项目代码采用 [MIT 许可](LICENSE)。画作和示例中的可授权素材采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)，署名「画中四时 / Painted Seasons」。
