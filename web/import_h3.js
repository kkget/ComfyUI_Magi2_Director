/*
 * SPDX-License-Identifier: Apache-2.0
 * Copyright 2026 ComfyUI-Bernini Contributors
 * Adapted from https://github.com/AIMixer/ComfyUI_MiniMaxH3_Director (6aad6da)
 * web/js/minimax_timeline.js, director/{gen_timeline,fl2v_timeline,plan}.py.
 * Modified for MAGI-2: read H3 timelines without loading H3, convert durations,
 * tasks, media slots and mentions, and report unsupported H3 features.
 */

const H3_NODES = new Set(["MiniMaxH3Director", "ComfyMiniMaxH3Director"]);
const isObject = value => !!value && typeof value === "object" && !Array.isArray(value);
const clean = value => typeof value === "string" ? value.trim() : "";
const taskKey = value => clean(value).toLowerCase().match(/^[a-z0-9]+/)?.[0];
const flag = value => [true, 1, "1", "true"].includes(value);

function readTimeline(value) {
    if (typeof value === "string" && value.trimStart().startsWith("{")) {
        try { value = JSON.parse(value); } catch { return null; }
    }
    return isObject(value) && (Array.isArray(value.segments) || Array.isArray(value.shots)) ? value : null;
}

function extract(data, warn) {
    if (!isObject(data)) throw new Error("请选择 H3 时间线、工作流或 API 格式的 JSON 文件。");
    if (readTimeline(data)) return data;
    const graph = data.workflow ?? data;
    const api = isObject(data.prompt) ? data.prompt : data;
    const nodes = Array.isArray(graph.nodes) ? graph.nodes : H3_NODES.has(api.class_type) ? [api] : Object.values(api);
    const matches = nodes.filter(n => H3_NODES.has(n?.type ?? n?.class_type));
    if (!matches.length) throw new Error("文件中未找到 MiniMax H3 导演台。");
    if (matches.length > 1) throw new Error("文件内有多个 H3 导演台，请单独导出要导入的时间线。");
    const node = matches[0];
    const inputs = node.inputs ?? {};
    const widgets = node.widgets_values ?? {};
    // The hidden widget's position varies with H3 and ComfyUI releases.
    const timeline = readTimeline(inputs.timeline_data ?? widgets.timeline_data) ||
        (Array.isArray(widgets) && widgets.map(readTimeline).find(Boolean));
    if (!timeline) throw new Error("未找到 H3 内嵌的 timeline_data，无法还原分镜。");
    const wired = name => Array.isArray(inputs)
        ? inputs.some(input => input.name === name && input.link != null)
        : inputs[name] != null;
    if (wired("i2v_groups") || wired("r2v_groups")) {
        warn("工作流连接了外部素材组。只导入时间线中保存的分镜，请核对素材及提示词。");
    }
    const global = { ...timeline.global };
    global.taskType ||= inputs.task_type || widgets.task_type || widgets[0];
    global.prompt ||= clean(inputs.global_prompt) || clean(widgets.global_prompt) || clean(widgets[1]);
    return { ...timeline, global };
}

// Only accept input-relative media paths. The server also resolves each path
// against the real ComfyUI input root before loading it.
function mediaPath(item, kind) {
    if (!item) return "";
    const name = typeof item === "string" ? item : item[kind + "File"] || item[kind + "_file"] || item.fileName;
    if (!clean(name)) {
        if (item.imageB64 || item.image_b64) throw new Error("无法导入内嵌图片，请先将图片保存至 ComfyUI 的 input 目录。");
        return "";
    }
    const file = clean(name).replaceAll("\\", "/");
    const folder = clean(item.subfolder).replaceAll("\\", "/").replace(/\/+$/, "");
    const path = folder && !file.startsWith(folder + "/") ? folder + "/" + file : file;
    if ((item.type && item.type !== "input") || file.startsWith("/") || /[:\0]/.test(path)
        || path.split("/").some(part => !part || part === ".." || part === ".")) {
        throw new Error("素材路径必须是 ComfyUI 的 input 目录内的相对路径。");
    }
    return path;
}

function mediaSlots(block, kind) {
    if (kind === "image") return block.refs ?? [];
    if (kind === "audio") return block.refAudios ?? block.ref_audios ?? [];
    const videos = block.refVideos ?? block.ref_videos ?? [];
    const legacy = block.referenceVideo ?? block.reference_video;
    if (!Array.isArray(videos)) throw new Error("参考视频列表格式错误。");
    const hasFirst = videos.some((item, i) => Number(item?.index ?? item?.slot ?? i) === 0);
    return !hasFirst && legacy ? [legacy, ...videos] : videos;
}

function references(blocks, prompt, warn) {
    const refs = [];
    const tags = new Map();
    for (const [kind, label] of [["image", "Picture"], ["video", "Video"], ["audio", "Audio"]]) {
        const slots = new Map();
        for (const block of blocks) {
            const entries = mediaSlots(block, kind);
            if (!Array.isArray(entries)) throw new Error("参考素材列表格式错误。");
            entries.forEach((entry, i) => {
                const file = mediaPath(entry, kind);
                if (!file) return;
                if (kind === "video" && (entry.pairedAudioFile || entry.paired_audio_file || entry.includeAudio)) {
                    warn("H3 视频的配对音轨未绑定。请在视频素材上开启含原声，或单独添加音频。");
                }
                const index = Number(entry.index ?? entry.slot ?? i);
                if (!Number.isSafeInteger(index) || index < 0) throw new Error("参考素材编号无效。");
                slots.set(index, file); // A local reference replaces a shared slot with the same index.
            });
        }
        const prefix = kind === "image" ? "Image" : label;
        [...slots.keys()].sort((a, b) => a - b).forEach((index, i) => {
            tags.set(label.toLowerCase() + (index + 1), "@" + prefix + (i + 1));
            refs.push({ kind, file: slots.get(index), includeAudio: false });
        });
    }
    prompt = prompt.replace(/<\s*(Picture|Video|Audio)\s*(\d+)\s*>/gi, (token, label, n) => {
        const key = label.toLowerCase();
        const tag = tags.get(key + Number(n));
        if (tag) return tag;
        warn("提示词引用的素材缺失，请补充 " + token + " 并核对编号。");
        // Do not accidentally bind a missing tag to a different, re-numbered slot.
        if (refs.length) return token;
        const name = { picture: "Image", video: "Video", audio: "Audio" }[key];
        return "@" + name + n;
    });
    if (!refs.length) warn("参考生视频分镜缺少素材，请在运行前补充。");
    return { refs, prompt };
}

function seconds(row, timeline, warn) {
    const frames = row.frameCount ?? row.frame_count ?? row.length ?? timeline.gen?.defaultFrameCount;
    const raw = Number(row.durationSec ?? row.duration_sec ?? (frames == null ? 5 : frames / (timeline.frameRate ?? 24)));
    if (!Number.isFinite(raw) || raw <= 0) throw new Error("分镜时长无效。");
    const duration = Math.min(15, Math.max(1, raw));
    if (duration !== raw) warn("超出 MAGI-2 的时长范围，已将 " + raw + " 秒调整为 " + duration + " 秒。");
    return duration;
}

export function importH3(data) {
    const warnings = new Set();
    const warn = message => warnings.add(message);
    const source = extract(data, warn);
    const g = source.global ?? {};
    const task = taskKey(g.taskType || g.task_type || source.taskType) || (source.timelineMode === "fl2v" ? "fl2v" : "");
    if (source.timelineMode === "video" || ["v2v", "rv2v"].includes(task)) {
        throw new Error("MAGI-2 不支持 H3 的源视频编辑任务（V2V / RV2V）。");
    }
    if (!["mixed", "t2v", "i2v", "r2v", "fl2v"].includes(task)) throw new Error("无法识别 H3 时间线的任务类型。");
    const rows = task === "fl2v" && source.shots?.length ? source.shots : source.segments;
    if (!Array.isArray(rows) || !rows.length) throw new Error("H3 时间线中没有分镜。");
    const globalMode = source.editMode === "global" && !["prompt_batch", "image_batch"].includes(source.timelineMode);
    const common = flag(g.commonEnabled ?? g.common_enabled);
    const selected = source.runSelection ?? source.run_selection ?? [];
    if (!Array.isArray(selected)) throw new Error("选择运行列表格式错误。");
    const selection = flag(source.runSelectEnabled ?? source.run_select_enabled)
        ? new Set(selected.map(Number)) : null;
    const output = source.output ?? {};
    const link = flag(output.continuityEnabled ?? output.continuity_enabled);
    warn("仅导入当前任务的分镜。画幅、帧率、种子、采样和后处理使用 MAGI-2 节点设置。");
    if (selection) warn("已保留选择运行状态，未勾选的段不会从 H3 缓存补入成片。");
    if (link) warn("H3 的段间引导按上段末帧衔接，无法移植多帧运动及音频上下文。");
    if ((output.audioMode && output.audioMode !== "generate") || rows.some(row => row?.audioOverride)) {
        warn("原声、静音及分段音频覆盖设置未导入，将使用 MAGI-2 生成的音频。");
    }

    const segments = [];
    rows.forEach((row, i) => {
        if (!isObject(row)) throw new Error("分镜格式错误。");
        const note = message => warn("第 " + (i + 1) + " 段，" + message);
        const localTask = taskKey(row.taskType || row.task_type);
        let taskType = task === "mixed" ? localTask || "t2v" : localTask || task;
        const block = globalMode && task !== "mixed" && taskType !== "fl2v" ? g : row;
        const local = clean(row.prompt);
        const mixedCommon = task === "mixed" && taskType === "t2v" && (g.t2vCommon || g.t2v_common);
        const shared = mixedCommon ? flag(mixedCommon.enabled ?? mixedCommon.commonEnabled) : common;
        const prefix = clean(mixedCommon ? mixedCommon.prompt : g.prompt);
        let prompt = block === g ? prefix || local : shared && ["r2v", "t2v"].includes(taskType)
            ? [prefix, local].filter(Boolean).join("\n\n") : local;
        if (task !== "mixed" && (taskType === "i2v" || taskType === "fl2v")) prompt ||= prefix;
        let firstImage = "";
        let refs = [];
        if (taskType === "i2v" || taskType === "fl2v") {
            firstImage = mediaPath(block.startImage || block.start_image, "image") ||
                mediaPath(block.genImage, "image") || mediaPath(block.imageFile, "image");
            if (taskType === "fl2v") {
                const items = block.refs ?? [];
                if (!Array.isArray(items)) throw new Error("首尾帧素材列表格式错误。");
                const at = index => items.find((item, j) => Number(item?.index ?? item?.slot ?? j) === index);
                firstImage ||= mediaPath(at(0), "image");
                if (row.isStartFrame === false && row.isEndFrame) throw new Error("不支持旧版 H3 单独尾帧关键帧，请先转为分组时间线。");
                if (mediaPath(block.endImage || block.end_image, "image") || mediaPath(at(1), "image")) {
                    note("MAGI-2 不支持尾帧约束，已忽略尾帧。");
                }
                taskType = firstImage ? "i2v" : "t2v";
            }
            if (taskType === "i2v" && !firstImage) note("请在运行前补充首帧。");
        } else if (taskType === "r2v") {
            ({ prompt, refs } = references(block === row && common ? [g, row] : [block], prompt, note));
        } else if (taskType !== "t2v") {
            throw new Error("第 " + (i + 1) + " 段的任务不受支持，无法导入。");
        }
        if (row.negativePrompt || row.negative_prompt || row.loras?.length) warn("H3 分段负面提示词和 LoRA 设置未导入。");
        if (!prompt) note("提示词为空，请补充。");
        const enabled = !selection || selection.has(i);
        const chain = link && i > 0 && flag(row.continuityFromPrev ?? row.continuity_from_prev ?? true);
        const continuity = chain && enabled && segments[i - 1].enabled && taskType !== "i2v";
        if (chain && enabled && !continuity) note("有独立首帧或紧邻上段未选中，已关闭衔接。");
        segments.push({ taskType, durationSec: seconds(row, source, note), prompt, enabled, continuity, firstImage, refs, seed: null });
    });
    if (!segments.some(segment => segment.enabled)) warn("没有选中任何分镜，请至少启用一段。");
    const timeline = { version: 1, global: { prompt: "", refs: [] }, segments };
    return { timeline, warnings: [...warnings] };
}
