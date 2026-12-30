/* Apache-2.0. Shot model adapted from AIMixer/ComfyUI_MiniMaxH3_Director
 * web/js/minimax_gen_timeline.js. MAGI-2 uses time in seconds and cumulative cuts. */
export const modes = { t2v: "文生视频", i2v: "首帧图生", r2v: "参考生视频" };
export const kinds = { image: "Image", video: "Video", audio: "Audio" };

export function newShot(overrides = {}) {
    return { taskType: "t2v", durationSec: 5, enabled: true, continuity: false,
        firstImage: "", prompt: "", refs: [], seed: null, ...overrides };
}

const validSeed = n => Number.isInteger(n) && n >= 0 && n <= 4294967295;

export function readTimeline(data) {
    if (data?.version !== 1 || !Array.isArray(data.segments) || !data.segments.length)
        throw Error("时间线版本错误或没有分镜。");
    function media(block) {
        if (!block || typeof block !== "object" || Array.isArray(block)) throw Error("无效的分镜内容。");
        const { prompt = "", refs = [] } = block;
        if (typeof prompt !== "string" || !Array.isArray(refs)) throw Error("提示词或素材列表格式错误。");
        return { prompt, refs: refs.map(r => {
            if (!r || !Object.hasOwn(kinds, r.kind) || !r.file || typeof r.file !== "string"
                || (r.includeAudio != null && typeof r.includeAudio !== "boolean")) throw Error("参考素材格式错误。");
            return { kind: r.kind, file: r.file, includeAudio: r.includeAudio ?? false };
        }) };
    }
    return {version: 1, global: media(data.global ?? {}), segments: data.segments.map((row, i) => {
        const s = newShot({ ...row, ...media(row) });
        if (!Object.hasOwn(modes, s.taskType) || typeof s.durationSec !== "number" ||
            !(s.durationSec >= 1 && s.durationSec <= 15) || typeof s.firstImage !== "string" ||
            typeof s.enabled !== "boolean" || typeof s.continuity !== "boolean" ||
            (s.seed !== null && !validSeed(s.seed))) throw Error(`第 ${i+1} 段格式或参数有误。`);
        return s;
    })};
}

export function layout(shots, fps) {
    let elapsed = 0, end = 0;
    return shots.map(s => {
        const start = end;
        if (s.enabled) elapsed += s.durationSec;
        end = Math.floor(elapsed * fps + 0.5 + 1e-8);
        return { start, end, frames: end - start };
    });
}

export function canContinue(shots, index) {
    return index > 0 && shots[index - 1].enabled && shots[index].taskType !== "i2v";
}

export function slotTags(refs) {
    const counts = {image: 0, audio: 0, video: 0};
    return refs.map(r => "@" + kinds[r.kind] + (++counts[r.kind]));
}
