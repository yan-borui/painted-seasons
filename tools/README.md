# 用 ChordEdit 重新生成候选图

这是可选的离线制作入口。随仓库发布的 12 张画作由 ImageGen 制作。此脚本已对照上游调用接口核对，尚待在 CUDA 显卡上实机验证。

1. 在一台有空闲 NVIDIA 显卡的机器上准备独立环境。上游采用 Python 3.12、PyTorch 2.5.0 和 CUDA 12.4 版依赖。按其项目说明配置，画室前端无需安装这些依赖。[ChordEdit 官方仓库](https://github.com/ChordEdit/ChordEdit)
2. 下载完整的 SD-Turbo 模型目录，其中应包含 `unet`、`scheduler`、`text_encoder`、`tokenizer`、`vae`。获取和使用权重时遵循模型提供方的许可。[SD-Turbo 模型卡](https://huggingface.co/stabilityai/sd-turbo)
3. 从画室仓库根目录运行以下命令。示例中的两个目录替换为实际位置。

```sh
git clone https://github.com/ChordEdit/ChordEdit.git /path/to/ChordEdit
git -C /path/to/ChordEdit checkout a33d8cc26108851c6545b998c0e939006f89c9bd
python tools/generate_seasons.py --upstream /path/to/ChordEdit --model-root /path/to/sd-turbo --scene bridge
```

省略 `--scene` 会制作三个场景。每次运行在 `generated/` 下新建目录，逐张从各自的夏景原图生成春、秋、冬。模型按 512 × 512、FP32、单步运行，结果缩放回底图尺寸。每组完成后写入 `generation.json`，记录参数、提示词、种子和上游版本。挑选结果时可依照[素材记录](../web/art/README.md)核对同一处建筑和岸线，再替换相应场景的 WebP 并更新其来源说明。
