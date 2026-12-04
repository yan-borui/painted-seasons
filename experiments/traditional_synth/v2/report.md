# v2 单独评测记录（纯传统零模型代表版）

- **方法**：零模型纯前端规则。用 `Lab` 绿色轴（`a < 0`）联合 `HSV` 色相提取植被掩码、单独识别蓝天/亮纸区，经导向滤波（Guided Filter）贴边；春季温和转嫩绿并按伪景深叠薄雾，秋季在植被区内用低频平滑噪声做枫红/暖橙/金黄多色相分裂，冬季用双尺度 Sobel 朝上梯度结合雪面平滑与暗部墨枝对比。
- **原始数据**：[metrics.json](metrics.json) ｜ **返回阶段汇总**：[../report.md](../report.md)
- **图列顺序**：从左到右均为 **春 / 夏（原图）/ 秋 / 冬**。

## 中间掩码可视化（原图 / 植被 / 天空亮纸 / 伪景深 / 冬雪）

![江南溪桥 v2 中间图](intermediates/bridge.png)
![山间古寺 v2 中间图](intermediates/temple.png)
![02 实景山谷 v2 中间图](intermediates/02_real_valley.png)
![04 奶蛙 v2 中间图](intermediates/04_naiwa.png)

## 内置三景（上排 AI Baseline / 下排 v2）

| 场景 | 耗时 (ms) | 春 ΔE (vs Base) | 秋 ΔE (vs Base) | 冬 ΔE (vs Base) |
| --- | ---: | ---: | ---: | ---: |
| 江南溪桥 (`bridge`) | 607 | 9.52 | 9.02 | 9.45 |
| 山间古寺 (`temple`) | 535 | 12.37 | 14.11 | 10.41 |
| 湖畔小亭 (`pavilion`) | 500 | 9.05 | 8.18 | 10.97 |

![江南溪桥 v2](figures/baseline_bridge.png)
![山间古寺 v2](figures/baseline_temple.png)
![湖畔小亭 v2](figures/baseline_pavilion.png)

## 自定义五图

![01 青绿山水 v2](figures/custom_01_ink_mountain.png)
![02 实景山谷 v2](figures/custom_02_real_valley.png)
![03 园林古建 v2](figures/custom_03_courtyard.png)
![04 奶蛙 v2](figures/custom_04_naiwa.png)
![05 纯黑白水墨 v2](figures/custom_05_mono_ink.png)

## 直观评价

- **优点**：彻底消除天空/宣纸泛粉（实景蓝天秋季漂移降至 0.41–0.70）；秋景红橙金黄层次自然，且**园林古建池水里的绿叶倒影也会顺带同步变秋色**；零模型纯浏览器即可实时运行（~550 ms）。
- **局限**：无语义区分，会把 `04_奶蛙` 绿眼眶误染成橙黄，也分不清树林和草地；暗灰树冠（如 `temple`）抓取不全；2D Sobel 积雪体量感偏薄。
