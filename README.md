# MAGI-2 Director · ComfyUI 多段音视频导演台

在同一条时间轴编排文生视频、首帧图生和图像、视频、音频参考分镜。导演台复用 **MAGI-2-ComfyUI 的 W4A8 节点**，逐段编码、采样和解码，再将画面和 44.1 kHz 立体声按相同的帧边界拼接。

[PDF 使用手册](docs/MAGI-2导演台使用手册.pdf) · [Word 可编辑版](docs/MAGI-2导演台使用手册.docx) · [示例工作流](example_workflows/) · [下载插件 ZIP](https://github.com/kkget/ComfyUI_Magi2_Director/archive/refs/heads/main.zip)

![MAGI-2 导演台的两段分镜界面](docs/director.png)

## 安装

在 ComfyUI 的 `custom_nodes` 目录下打开终端，执行以下命令。

```shell
git clone https://github.com/kkget/ComfyUI_Magi2_Director.git
```

也可以下载上方 ZIP，解压后将 `ComfyUI_Magi2_Director-main` 改名为 `ComfyUI_Magi2_Director`，放进 `custom_nodes`。确认文件路径为 `ComfyUI/custom_nodes/ComfyUI_Magi2_Director/__init__.py`，避免多套一层目录。重启 ComfyUI，刷新浏览器。

只想试用**分镜预检**时，安装本插件即可。生成视频还需要单独安装 [MAGI-2-ComfyUI](https://github.com/alisson-anjos/MAGI-2-ComfyUI#readme)、[MAGI-2](https://github.com/SandAI-org/MAGI-2) 和模型权重，详见下方「运行依赖」。无需安装 H3 导演台。

## 开始使用

示例在插件的 `example_workflows/` 里。直接将 JSON 拖入 ComfyUI 画布即可。想从工作流侧栏打开时，可先把三个 JSON 复制到 `ComfyUI/user/default/workflows/MAGI2_Director/` 并刷新。

1. 拖入 [01_plan.json](example_workflows/01_plan.json)，或在节点库搜索 **MAGI-2 Director · 分镜预检**。点击运行，在「运行报告」看时长、帧数、种子、参考素材编号和默认模型目录检查。这个示例无需权重，两个 5 秒镜头在 12.5 fps 下共 125 帧。
2. 准备好下方的模型与依赖后，打开 [02_t2v.json](example_workflows/02_t2v.json) 生成文生视频。第二段默认勾选末帧续拍，因此也需要 Wan 首帧 VAE。关闭续拍可以只用文生链路。
3. [03_i2v_r2v.json](example_workflows/03_i2v_r2v.json) 演示混合分镜。先在左下角 Load Image 选择自己的首帧，替换占位文件名 `example.png`。示例将同一张图片用作第一段首帧和第二段的 `@Image1`。

示例 02 和 03 默认加载单文件模型。使用分片目录或自定义文件名时，请在 MAGI-2 W4A8 Load Model 节点重新选择。手册中的 `C:\Comfyui`、侧栏目录和已安装的 `transformers 4.57.6` 均为演示机环境，实际依赖版本请以「运行依赖」为准。

### 两种用法

- **直接生成**　添加 **MAGI-2 Director · 导演台**。连接 MAGI-2 W4A8 Load Model 的 `model`，将 `images`、`audio`、`fps` 分别接到 Create Video 对应端口，再接 Save Video。另有 `frame_count` 和 `report` 输出。内存预设和 LoRA 可在模型输入前使用原插件的节点。
- **先编排再生成**　将「分镜预检」的 `timeline` 接入「导演台」同名端口。预检节点负责时间线、尺寸、帧率、种子和外部素材，主节点负责模型与采样。此时首帧和参考接线都接在预检节点上。也可独立运行预检后导出 JSON，在主节点导入。

## 编排分镜

- 按「放大」进入大面板。点击分镜卡片切换镜头，拖动右缘调时长。可新增、复制、平分、移动和删除。卡片复选框决定是否生成和拼入成片，「仅本段」用来试一个镜头。
- 单段 1–15 秒，帧率 12.5 或 25。宽高均为 64–2048 内的 16 倍数。按累计时间取最近整帧，再裁去 MAGI-2 解码网格多出的尾帧，音频按同样的画面边界裁切。每次长片输出需要完整的 CPU 图像批次，底部可查看画面内存估算。
- 「公共提示词」会加到每个启用段之前。分镜单独指定动作、镜头和声音。支持自然语言和原插件可识别的 MAGI-2 增强 JSON。单段种子留空时使用起始种子加原始序号偏移，从 0 开始，跳过镜头不会挤占其他种子。
- **文生 T2V** 直接填写提示词。**首帧 I2V** 可在面板上传，或外接 `first_image`。本段上传优先，单张外接图可复用。多张批次按未上传首帧的 I2V 段依次取图，停用段保留其批次位置。
- **参考 R2V** 可上传公共和本段的图片、视频、音频，也可接原插件的 `MAGI2_REF_SPEC`。顺序为公共、本段、外部。点击素材标签插入提示词。示例为「让 @Image1 中的狐狸沿着 @Video1 的路径走，背景环境声参考 @Audio1」。`@ImageN`、`@VideoN`、`@AudioN` 分类型从 1 编号，`@RefN` 按全部素材顺序编号。视频的「含原声」作为配对音轨，不占独立音频编号。删除或增补公共素材后请核对引用。
- MAGI-2 支持每段最多 50 张图、10 个视频、10 条独立音频。视频和独立音频每条 2–30 秒，每种总计不超过 60 秒。预检检查文件路径与引用，生成前调用官方代码检查媒体时长。参考声音用于引导，成片音频由模型生成。
- **末帧续拍** 适用于紧邻前段已启用的 T2V 或 R2V。取前段实际输出的最后一帧做本段首帧，舍弃重复起始帧和相应的音频。这一方式不传递 H3 多帧运动或音频上下文。取消上段时，面板会关闭对应续拍。
- **分段缓存** 默认关闭。打开后，单段生成的音视频 latent 以 safetensors 保存到 `output/magi2_director_cache/`。重跑时复用匹配的采样结果并重新解码。缓存标识包含模型、LoRA、编码器、参考文件信息、首帧像素、提示词、种子和采样设置。外接 CLIP、SAMPLER 或 SIGMAS 时跳过分段缓存。该目录无自动清理，清理后下次会重新采样。MoE 缓存和 Euler 断点续采独立使用原采样器的实现。

## 时间线与 H3 迁移

- **导出 JSON** 保存分镜、公共设置、画幅、帧率、起始种子和文件相对路径。**打包素材** 额外保存已上传的媒体。外部连线、模型与采样设置请用 ComfyUI 工作流保存。
- 在面板内点「导入」选择 MAGI-2 JSON、ZIP、H3 时间线 JSON、含单个 H3 导演台的界面或 API 工作流、含 `timeline.json` 的 H3 导演包。导入 H3 工作流时不必安装 H3 插件。仅导入当前任务所包含的分镜，H3 外部接线需要重新连接。
- H3 的图片、视频和音频占位符会按实际素材映射为 MAGI-2 标签。H3 首尾帧任务仅迁移文字和可用首帧，尾帧约束会给出警告。H3 源视频编辑 V2V / RV2V、专用二采、语义桥和 H3 LoRA 无对应接口。视频可在 R2V 里作为参考使用。
- 普通 JSON 中的媒体须位于 ComfyUI 的 `input/` 下。ZIP 文件及解压总量各限 512 MiB，时间线 JSON 限 4 MiB，最多 1,024 个条目。导入包时先将媒体解压到 `input/magi2_director/pack_*/` 新目录，再确认替换时间线。此时取消替换仍会保留已导入的媒体。

## 运行依赖

验证接口时使用 ComfyUI 0.50.0、[MAGI-2-ComfyUI](https://github.com/alisson-anjos/MAGI-2-ComfyUI) 提交 `3fe7524` 和 [MAGI-2](https://github.com/SandAI-org/MAGI-2) 提交 `f8b9003`。使用 MAGI-2 原插件要求的 Python 环境。导演台不附带模型，也不会自动下载资源或更新共享环境。

| 文件或目录 | 推荐位置 |
| --- | --- |
| `magi2_w4a8_int.safetensors` 或 `w4a8_sharded/` | `models/diffusion_models/` 或原模型加载器的外部路径 |
| `audio_latent_stats.safetensors` | `models/diffusion_models/` |
| `qwen3.5_27b_w4a8_int.safetensors` | `models/text_encoders/` |
| `Qwen3.5-27B/` 配置和分词器 | `models/text_encoders/` |
| `turbo_vae/`、`ear_vae/` | `models/vae/` |
| `Wan2.2_VAE.pth` | `models/vae/`，图生、参考及续拍需要 |

原插件也支持 `models/magi2/`。将官方代码放在 `ComfyUI/MAGI-2`，或在原模型加载器设置 `magi2_code_dir`。主模型约 256 GiB，文本编码器约 17 GiB，请先核对磁盘空间。下载与依赖版本见 [原插件安装说明](https://github.com/alisson-anjos/MAGI-2-ComfyUI#readme)。

本次对接的内置编码器严格要求 `transformers==5.17.0`。共享环境版本不兼容时，建议使用专用环境。纯 T2V / I2V 还可以尝试连接原生 Load CLIP 的 Qwen3.5-27B，R2V 需要内置视觉编码器，必须断开 `clip`。不要使用 H3 的 CLIP、VAE 或其他尺寸的 Qwen 替代。

## 验证和来源

在插件目录用 ComfyUI 的 Python 执行 `python -B -m unittest discover -s tests -v`，前端测试使用 `node --test tests/*.test.mjs`。后端测试以小张量替代实际推理，检查原插件绑定、续拍、缓存与音画同步。示例预检可以独立执行，完整出片仍需实际权重及兼容环境。

改造自 [AIMixer/ComfyUI_MiniMaxH3_Director](https://github.com/AIMixer/ComfyUI_MiniMaxH3_Director) 提交 `6aad6da`。导演台沿用 Apache-2.0 许可，见 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。示例接线参考 [MAGI-2-ComfyUI 的工作流](https://github.com/alisson-anjos/MAGI-2-ComfyUI/tree/3fe7524e0d4a29a99232a97a81833d2c5dbac65c/examples)。

MAGI-2 代码、依赖插件和模型各自遵循原项目许可。所对接的 [MAGI-2-ComfyUI 版本](https://github.com/alisson-anjos/MAGI-2-ComfyUI/blob/3fe7524e0d4a29a99232a97a81833d2c5dbac65c/pyproject.toml) 标注为 MAGI Model Community License（非商业用途）。使用前请查阅相应许可条款。
