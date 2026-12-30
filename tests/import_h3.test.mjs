// SPDX-License-Identifier: Apache-2.0
// H3 v4/v5 examples adapted from AIMixer/ComfyUI_MiniMaxH3_Director.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

// ComfyUI serves browser ESM as .js without a package.json. Read that same
// module as ESM on older Node versions regardless of the nearest package type.
const src = await readFile(new URL("../web/import_h3.js", import.meta.url));
const { importH3 } = await import("data:text/javascript;base64," + src.toString("base64"));

test("H3 v4 workflow retrieves hidden widget, duration in seconds and global prompt", () => {
    const v4 = {
        version: 4, editMode: "global", timelineMode: "gen_blank", frameRate: 24,
        global: { taskType: "t2v — 文生视频(Text to Video)", prompt: "晨雾" },
        segments: [{ start: 0, length: 124, frameCount: 124, durationSec: 5, prompt: "" }],
    };
    const node = { type: "ComfyMiniMaxH3Director", widgets_values: ["t2v", "", "{}", 42, JSON.stringify(v4)] };
    const { timeline } = importH3({ nodes: [{ type: "SaveVideo" }, node] });
    assert.deepEqual(timeline, {
        version: 1, global: { prompt: "", refs: [] },
        segments: [{ taskType: "t2v", durationSec: 5, prompt: "晨雾", enabled: true, continuity: false,
            firstImage: "", refs: [], seed: null }],
    });
});

test("direct and wrapped API prompts support task/prompt fallbacks and relative first images", () => {
    const timeline = { editMode: "global", global: { genImage: { imageFile: "a.png", subfolder: "分镜" } },
        frameRate: 24, segments: [{ frameCount: 72 }] };
    const node = { class_type: "MiniMaxH3Director", inputs: {
        timeline_data: JSON.stringify(timeline), task_type: "i2v", global_prompt: "海浪", i2v_groups: ["8", 0],
    }};
    for (const data of [node, { "2": node }, { prompt: { "2": node } }]) {
        const { timeline: { segments: [s] }, warnings } = importH3(data);
        assert.equal(s.firstImage, "分镜/a.png");
        assert.equal(s.prompt, "海浪");
        assert.equal(s.durationSec, 3);
        assert.match(warnings.join(""), /外部素材组/);
    }
});

test("v5 mixed segments merge shared slots, remap sparse references by modality and preserve selection", () => {
    const source = {
        version: 5, editMode: "segment", timelineMode: "prompt_batch",
        global: {
            taskType: "mixed", commonEnabled: true, prompt: "主角 <Picture 1>",
            t2vCommon: { enabled: true, prompt: "雾天" },
            refs: [{ index: 0, imageFile: "old.png" }, { index: 3, imageFile: "set\\b.jpg", subfolder: "set" }],
            refAudios: [{ index: 2, audioFile: "d.flac" }],
        },
        output: { continuityEnabled: true, audioMode: "source" },
        runSelectEnabled: true, runSelection: [0, 1, 3, 4],
        shots: [{ prompt: "不使用旧的首尾帧草稿" }],
        segments: [
            { prompt: "山上", durationSec: 4 },
            { taskType: "r2v", prompt: "与<Picture 4>，<Video 1> 和 <Audio 3>",
                refs: [{ index: 0, imageFile: "a.jpg" }], referenceVideo: { videoFile: "c.mp4" } },
            { taskType: "t2v", prompt: "小雨" },
            { taskType: "t2v", prompt: "走近" },
            { taskType: "i2v", prompt: "日落", genImage: { imageFile: "s.jpg" } },
        ],
    };
    const before = JSON.stringify(source);
    const { timeline: { segments }, warnings } = importH3(source);
    assert.equal(JSON.stringify(source), before);
    assert.equal(segments[0].prompt, "雾天\n\n山上");
    assert.equal(segments[1].prompt, "主角 @Image1\n\n与@Image2，@Video1 和 @Audio1");
    assert.deepEqual(segments[1].refs, [
        { kind: "image", file: "a.jpg", includeAudio: false },
        { kind: "image", file: "set/b.jpg", includeAudio: false },
        { kind: "video", file: "c.mp4", includeAudio: false },
        { kind: "audio", file: "d.flac", includeAudio: false },
    ]);
    assert.deepEqual(segments.map(s => s.continuity), [false, true, false, false, false]);
    assert.equal(segments[2].enabled, false);
    assert.equal(segments[4].prompt, "日落");
    assert.match(warnings.join(""), /音频覆盖/);
});

test("FL2V imports explicit shots only and flags unsupported constraints and durations", () => {
    const { timeline: { segments }, warnings } = importH3({
        timelineMode: "fl2v", segments: [{ prompt: "旧片段" }],
        shots: [
            { prompt: "推近", startImage: { imageFile: "open.png" }, endImage: "end.png", durationSec: 19 },
            { prompt: "拉远", negativePrompt: "bad video", durationSec: 0.5 },
        ],
    });
    assert.deepEqual(segments.map(s => [s.taskType, s.firstImage, s.durationSec]), [
        ["i2v", "open.png", 15], ["t2v", "", 1],
    ]);
    for (const term of ["忽略尾帧", "调整为 15 秒", "调整为 1 秒", "负面提示词"]) {
        assert.ok(warnings.some(w => w.includes(term)));
    }
});

test("missing media and no selected shots are visible in warnings", () => {
    const { timeline, warnings } = importH3({ global: { taskType: "r2v" }, runSelectEnabled: true, runSelection: [],
        segments: [{ prompt: "<Picture 1> 穿过画面" }] });
    assert.equal(timeline.segments[0].prompt, "@Image1 穿过画面");
    assert.equal(timeline.segments[0].enabled, false);
    assert.match(warnings.join(""), /缺少素材/);
    assert.match(warnings.join(""), /没有选中/);
});

test("legacy video slot is merged and I2V never inherits a mixed R2V prompt", () => {
    const { timeline, warnings } = importH3({
        global: { taskType: "mixed", commonEnabled: true, prompt: "<Video 1>" },
        segments: [
            { taskType: "r2v", prompt: "<Video 3>", referenceVideo: { videoFile: "clipA.mp4" },
                refVideos: [{ slot: 2, videoFile: "clipB.mp4" }] },
            { taskType: "i2v", genImage: { imageFile: "" }, imageFile: "first.png" },
        ],
    });
    const [ref, first] = timeline.segments;
    assert.equal(ref.prompt, "@Video1\n\n@Video2");
    assert.deepEqual(ref.refs.map(r => r.file), ["clipA.mp4", "clipB.mp4"]);
    assert.equal(first.prompt, "");
    assert.equal(first.firstImage, "first.png");
    assert.match(warnings.join(""), /提示词为空/);
});

test("reject unsupported tasks, bad JSON payloads, ambiguous nodes and non-input paths", () => {
    for (const taskType of ["v2v", "rv2v"]) {
        assert.throws(() => importH3({ global: { taskType }, segments: [{}] }), /源视频编辑/);
    }
    const node = { type: "MiniMaxH3Director", widgets_values: ["{"] };
    assert.throws(() => importH3({ nodes: [node] }), /timeline_data/);
    assert.throws(() => importH3({ nodes: [node, node] }), /多个/);
    assert.throws(() => importH3({ global: { taskType: "t2v" }, segments: [{ durationSec: "oops" }] }), /时长/);
    for (const genImage of ["../x.png", "c:\\x.png", "/root/x.png", { type: "output", imageFile: "x.png" }]) {
        assert.throws(() => importH3({ global: { taskType: "i2v" }, segments: [{ genImage }] }), /相对路径/);
    }
});
