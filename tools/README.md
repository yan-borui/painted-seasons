# 用 ChordEdit 重新生成候选图

这是可选的离线制作入口。随画室发布的 12 张画作由 ImageGen 制作。此脚本已在单张 RTX 4090 上完成三景基线和溪桥参数扫描。[逐张生成耗时与显存](../experiments/metrics_chordedit.json) · [边缘配准数据](../experiments/metrics_edges.json)

1. 在有 NVIDIA 显卡的机器上准备独立环境。上游采用 Python 3.12、PyTorch 2.5.0 和 CUDA 12.4 版依赖。按其项目说明配置，画室前端无需安装这些依赖。[ChordEdit 官方仓库](https://github.com/ChordEdit/ChordEdit)
2. 下载完整的 SD-Turbo 模型目录，其中应包含 `unet`、`scheduler`、`text_encoder`、`tokenizer`、`vae`。获取和使用权重时遵循模型提供方的许可。[SD-Turbo 模型卡](https://huggingface.co/stabilityai/sd-turbo)
3. 在共享 4090 上，通过同一账户的 `~/.local/bin/with-gpu` 启动前台推理进程。入口会等待在先的课程作业和已在运行的 CUDA 进程结束。若原启动器内部已申请同一把锁，应让外层入口调用它持锁后执行的实际命令，避免重复申请。以下示例从画室仓库根目录运行，两个目录替换为实际位置。

```sh
git clone https://github.com/ChordEdit/ChordEdit.git /path/to/ChordEdit
git -C /path/to/ChordEdit checkout a33d8cc26108851c6545b998c0e939006f89c9bd
~/.local/bin/with-gpu python tools/generate_seasons.py --upstream /path/to/ChordEdit --model-root /path/to/sd-turbo --scene bridge
```

省略 `--scene` 会制作三个场景。每次运行在 `generated/` 下新建目录，逐张从各自的夏景原图生成春、秋、冬。模型按 512 × 512、FP32、单步运行，结果缩放回底图尺寸。每组完成后写入 `generation.json`，记录参数、提示词、种子和上游版本。挑选结果时可依照[素材记录](../web/art/README.md)核对同一处建筑和岸线，再替换相应场景的 WebP 并更新其来源说明。

三景共 21 张候选可直接在本机查看。要重新运行整批基线和溪桥参数扫描，请在独立的实验目录中准备 `.venv`、`ChordEdit/` 和 `sd-turbo/`，保留 `web/`、`tools/`、`experiments/` 的相对位置。在该目录运行 `~/.local/bin/with-gpu bash experiments/run_model.sh`。[候选图与批次参数](../experiments/chordedit_runs/) · [批量生成脚本](../experiments/run_model.sh)
