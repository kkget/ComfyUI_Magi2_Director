/* MAGI-2 adaptation of the H3 Director storyboard and asset-group editor.
 * Apache-2.0. No H3 runtime, global keyboard shortcuts or external services. */
import { api } from "../../scripts/api.js";
import { importH3 } from "./import_h3.js";
import { fileForComfyUpload } from "./upload.js";
import { modes, newShot, readTimeline, layout, canContinue, slotTags } from "./timeline.js";

const esc = v => String(v ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;").replaceAll('"', "&quot;");
const num = i => String(i + 1).padStart(2, "0");
const btn = (action, label, cls = "", title = "", disabled = false) =>
    `<button type="button" data-do="${action}" class="${cls}" title="${esc(title)}" ${disabled ? "disabled" : ""}>${label}</button>`;
const options = (values, active) => values.map(x =>
    `<option value="${esc(x)}" ${String(x) === String(active) ? "selected" : ""}>${esc(x)}</option>`).join("");
const outputSizes = ["640×352", "896×512", "1280×720", "352×640", "512×896", "720×1280", "512×512"];
const extensions = {image: "png|jpg|jpeg|gif|webp|bmp|tif|tiff", video: "mp4|mov|avi|webm|mkv|m4v", audio: "wav|mp3|ogg|flac|aac|m4a|opus"};
const suffixes = Object.fromEntries(Object.entries(extensions).flatMap(([kind, list]) => list.split("|").map(ext => [ext, kind])));
const view = path => {
    const names = path.replaceAll("\\", "/").split("/");
    return esc(api.apiURL("/view?" + new URLSearchParams({filename: names.pop(), subfolder: names.join("/"), type: "input"})));
};
const labels = {
    steps: "采样步数", top_k: "Top K", cache_mode: "MoE 缓存", sampler_name: "采样器",
    scheduler: "调度器", video_shift: "视频偏移", audio_shift: "音频偏移", attention_backend: "注意力后端",
    preview_step: "起始预览步 · 0 关闭", tile_size: "解码瓦片 · -1 自动", segment_cache: "复用分段采样缓存",
    save_resume_checkpoint: "断点续采 · Euler", text_encoder: "文本编码器", video_decoder: "视频解码器",
    audio_decoder: "音频解码器", vae: "首帧 / 参考 VAE", tokenizer_dir: "分词器目录 · 自动",
    audio_stats_override: "音频统计文件 · 自动",
};

export class Editor {
    constructor(node, host, schema) {
        this.node = node;
        this.host = host;
        this.schema = schema;
        this.root = document.createElement("div");
        this.root.className = "m2d";
        host.append(this.root);
        this.planOnly = !schema.steps;
        this.index = 0;
        this.tab = "shots";
        this.shared = false;
        this.report = "";
        this.root.addEventListener("click", e => {
            if (e.target.closest("input,textarea,select,label")) return;
            const action = e.target.closest("[data-do]")?.dataset.do;
            if (action) this.act(action);
        });
        this.root.addEventListener("input", e => this.typing(e.target));
        this.root.addEventListener("change", e => this.changed(e.target));
        this.root.addEventListener("pointerdown", e => this.drag(e));
        for (const ev of ["pointerdown", "mousedown", "dblclick", "keydown", "keyup", "wheel", "paste", "contextmenu"]) {
            this.root.addEventListener(ev, e => e.stopPropagation());
        }
        for (const ev of ["dragover", "drop"]) this.root.addEventListener(ev, e => {
            e.preventDefault();
            e.stopPropagation();
            if (ev === "drop" && e.target.closest(".media")) this.upload([...e.dataTransfer.files]);
        });
        this.restore();
    }

    widget(name) { return this.node.widgets.find(w => w.name === name); }
    value(name) { return this.widget(name)?.value; }
    set(name, value) {
        const w = this.widget(name);
        if (w && w.value !== value) {
            w.value = value;
            this.node.graph?.change?.();
            this.node.setDirtyCanvas?.(true, true);
        }
    }
    get shots() { return this.data.segments; }
    get current() { return this.shots[this.index]; }
    get fps() { return Number(this.value("fps")); }
    wired(name) { return this.node.inputs?.some(i => i.name === name && i.link != null); }

    restore() {
        try {
            this.data = readTimeline(JSON.parse(this.value("timeline_data")));
            this.index = Math.min(this.index, this.shots.length - 1);
            this.render();
        } catch (err) {
            this.root.innerHTML = `<div class="notice">时间线读取失败，${esc(err.message)} ${btn("import","导入时间线")}</div>`;
        }
    }
    commit() {
        this.set("timeline_data", JSON.stringify(this.data));
    }
    project() {
        const {data} = this;
        const canvas = Object.fromEntries(["width","height","fps","base_seed"].map(k=>[k,this.value(k)]));
        return {...data, canvas};
    }
    edit() {
        this.shots.forEach((s, i) => { if (!canContinue(this.shots, i)) s.continuity = false; });
        this.commit();
        this.render();
    }
    go(i) {
        this.index = i;
        this.shared = false;
        this.render();
    }

    render() {
        if (!this.data) return;
        const linked = this.wired("timeline");
        if (linked && this.tab === "shots") this.tab = "settings";
        const tabs = [["shots","分镜"], ...this.planOnly ? [] : [["settings","采样与模型"]], ["report","运行报告"]];
        const scroll = this.root.querySelector(".strip")?.scrollLeft || 0;
        this.root.innerHTML = `
            <header>
                <b class="brand"><i></i> MAGI<span>2</span></b>
                <nav>${tabs.map(([k,t]) => btn("tab:"+k,t, this.tab === k ? "on" : "", "", k==="shots" && linked)).join("")}</nav>
                <span class="grow"></span>
                ${linked ? '<small>分镜由外部 timeline 提供</small>' : btn("import","导入","ghost","支持 MAGI-2 / H3 时间线 JSON、H3 工作流及带时间线的 ZIP") + btn("export","导出 JSON","ghost","仅分镜及素材路径") + btn("pack","打包素材","ghost","时间线及上传素材 ZIP，不包含外部接线")}
                ${btn("expand",this.dialog ? "收起" : "放大","ghost")}
            </header>
            ${this.tab === "shots" ? this.storyboard() : this.tab === "settings" ? this.settings() :
               `<pre>${esc(this.report || (this.planOnly ? "点击 ComfyUI 的运行按钮，检查素材和分镜计划。无需加载模型。" : "完成生成后，这里会显示每段的帧数、提示词、种子和缓存情况。"))}</pre>`}
            <footer></footer>`;
        const strip = this.root.querySelector(".strip");
        if (strip) {
            strip.scrollLeft = scroll;
            const card = strip.querySelector(".active");
            if (card.offsetLeft < strip.scrollLeft || card.offsetLeft + card.offsetWidth > strip.scrollLeft + strip.clientWidth)
                strip.scrollLeft = card.offsetLeft - 12;
        }
        this.status();
    }
    status(message) {
        const footer = this.root.querySelector("footer");
        if (!footer) return;
        const frames = layout(this.shots, this.fps).at(-1).end;
        const mb = +this.value("width") * +this.value("height") * frames * 12 / 1048576;
        const note = this.planOnly ? "检查分镜、素材路径与默认模型目录，不加载权重" :
            this.wired("timeline") ? "已连接外部时间线，尺寸、种子与素材使用分镜预检的设置" :
            `画面输出约 ${mb >= 1024 ? (mb / 1024).toFixed(1)+" GiB" : Math.ceil(mb)+" MiB"} 内存`;
        footer.textContent = message || (this.busy ? "素材上传中…" : note);
        footer.classList.toggle("attention", !!message);
    }

    field(name, label = labels[name]) {
        const [type, spec = {}] = this.schema[name];
        const v = this.value(name);
        const attrs = `data-setting="${name}" aria-label="${label}"`;
        let input;
        const list = Array.isArray(type) ? type : spec.options ?? this.widget(name)?.options?.values;
        if (Array.isArray(list)) input = `<select ${attrs}>${options(list,v)}</select>`;
        else if (type === "BOOLEAN") input = `<input type="checkbox" ${attrs} ${v ? "checked" : ""}>`;
        else if (type === "STRING") input = `<input type="text" ${attrs} value="${esc(v)}" placeholder="留空自动查找">`;
        else input = `<input type="number" ${attrs} min="${spec.min}" max="${spec.max}" step="${spec.step || 1}" value="${esc(v)}">`;
        return `<label title="${esc(spec.tooltip || name)}" class="${type === "BOOLEAN" ? "boolean" : ""}">${label}${input}</label>`;
    }
    settings() {
        const keys = Object.keys(labels);
        return `<section class="settings">
            <h3>采样参数</h3><div class="grid">${keys.slice(0,12).map(k=>this.field(k)).join("")}</div>
            <h3>编码与解码</h3><div class="grid two">${keys.slice(12).map(k=>this.field(k)).join("")}</div>
            <p>R2V 使用内置 Qwen3.5-27B 编码器。接入外部 CLIP、SAMPLER 或 SIGMAS 时跳过分段缓存。</p>
        </section>`;
    }
    storyboard() {
        const w = this.value("width"), h = this.value("height");
        const s = this.current, i = this.index;
        const grid = layout(this.shots, this.fps), total = grid.at(-1).end;
        const count = this.shots.filter(x => x.enabled).length;
        const preset = w+"×"+h;
        return `<div class="project">
            <select data-key="preset" aria-label="分辨率预设">${options([...outputSizes,"自定义"],outputSizes.includes(preset)?preset:"自定义")}</select>
            ${this.field("width","宽")} ${btn("swap","⇄","icon","交换宽高")} ${this.field("height","高")}
            ${this.field("fps","FPS")} ${this.field("base_seed","起始种子")}
            <span class="grow"></span><strong>${(total / this.fps).toFixed(2)} s</strong><small>${total} 帧</small>
        </div>
        <div class="transport">
            <b>分镜时间线</b><small>${count} / ${this.shots.length} 段启用</small>
            ${btn("all","全选","link")} ${btn("solo","仅本段","link","只保留当前段运行，关闭依赖上段的续拍")}
            <span class="grow"></span>
            ${btn("left","←","icon","前移",!i)} ${btn("right","→","icon","后移",i===this.shots.length-1)}
            ${btn("copy","复制")} ${btn("split","平分","","均分为两个独立分镜",s.durationSec<2)}
            ${btn("delete","删除","danger","删除当前段",this.shots.length<2)} ${btn("add","＋ 添加分镜","primary")}
        </div>
        <div class="strip">${this.shots.map((shot, j) => {
            const thumb = shot.taskType==="i2v" ? shot.firstImage : shot.taskType==="r2v" ?
                [...this.data.global.refs, ...shot.refs].find(r=>r.kind==="image")?.file : "";
            return `<article class="${shot.taskType} ${j===i ? "active" : ""} ${!shot.enabled ? "muted" : ""}"
                style="flex-basis:${Math.max(140,shot.durationSec*46)}px;flex-grow:${shot.durationSec}" data-do="go:${j}">
                <div class="ticks">${(grid[j].start / this.fps).toFixed(2)}</div>
                <div class="clip">
                    ${thumb ? `<img src="${view(thumb)}" alt="">` : ""}
                    <div><b>${num(j)} · ${shot.taskType.toUpperCase()} · ${+shot.durationSec.toFixed(2)}s ${shot.continuity ? "↳" : ""}</b>
                    <input type="checkbox" aria-label="启用第 ${j+1} 段" data-enable="${j}" ${shot.enabled?"checked":""}>
                    <div class="excerpt">${esc(shot.prompt || this.data.global.prompt || "填写提示词")}</div></div>
                    <span data-resize="${j}" title="拖动调整时长"></span>
                </div>
            </article>`;
        }).join("")}</div>
        <div class="inspector">
            <b>#${num(i)}</b>
            <nav>${Object.entries(modes).map(([k,t])=>btn("mode:"+k,t,k===s.taskType?"on":"")).join("")}</nav>
            <label>秒数 <input data-key="durationSec" type="number" min="1" max="15" step="0.1" value="${+s.durationSec.toFixed(4)}"></label>
            <small>${grid[i].frames} 帧</small>
            <label>种子 <input data-key="seed" type="number" min="0" max="4294967295" value="${s.seed??""}" placeholder="${(Number(this.value("base_seed")) + i) >>> 0}"></label>
            <label title="用紧邻上段的末帧作为首帧，去除重复画面和对应音频">
                <input data-key="continuity" type="checkbox" ${s.continuity ? "checked":""} ${canContinue(this.shots,i) ? "":"disabled"}>末帧续拍
            </label>
        </div>
        <div class="body">
            <div class="scripts">
                <label>公共提示词 <small>所有启用段共享</small>
                    <textarea data-text="common" placeholder="人物、风格、环境与声音…">${esc(this.data.global.prompt)}</textarea></label>
                <label>分镜提示词 <small>${s.enabled ? "第 " + num(i) + " 段" : "本段未启用"}</small>
                    <textarea data-text="prompt" placeholder="描述动作、运镜、声音与台词…">${esc(s.prompt)}</textarea></label>
            </div>
            ${this.mediaPanel()}
        </div>`;
    }
    mediaPanel() {
        const s = this.current;
        if (s.taskType === "t2v") {
            return `<aside class="summary"><h3>成片顺序</h3>
                <div>${layout(this.shots,this.fps).map((p,j)=> p.frames ?
                    `<button data-do="go:${j}" class="${j===this.index?"focus":""}">
                    <span>${num(j)}</span><b>${modes[this.shots[j].taskType]}</b><small>${(p.start/this.fps).toFixed(2)} – ${(p.end/this.fps).toFixed(2)} s</small></button>` : "").join("") || "请启用分镜"}</div>
                <p>拖动分镜右边缘调整时长。勾选末帧续拍可衔接上一段的画面。</p></aside>`;
        }
        if (s.taskType === "i2v") {
            return `<aside class="media"><div class="row"><b>本段首帧</b><span class="grow"></span>
                ${s.firstImage ? btn("removeFirst","移除","danger") : ""} ${btn("upload","选择图片")}</div>
                ${s.firstImage ? `<img class="first" src="${view(s.firstImage)}" alt="首帧读取失败"><small>${esc(s.firstImage)}</small>` :
                btn("upload",this.wired("first_image")?"将使用外接 first_image<br>拖入图片可单独覆盖":"拖入图片或点击上传<br>也可连接 first_image","drop")}
                </aside>`;
        }
        const g = this.data.global.refs, refs = this.shared ? g : s.refs;
        const tags = slotTags([...g,...s.refs]);
        return `<aside class="media"><div class="row">
            ${btn("local","本段 "+s.refs.length,this.shared?"":"on")} ${btn("shared","公共 "+g.length,this.shared?"on":"")}
            <span class="grow"></span>${btn("upload","＋ 素材","primary","添加图片、视频或独立音频")}</div>
            <div class="assets">${refs.length ? refs.map((r,k) => {
                const tag = tags[(this.shared ? 0 : g.length)+k];
                const src = view(r.file);
                const preview = r.kind==="image" ? `<img src="${src}" alt="">` :
                    `<${r.kind} controls preload="metadata" src="${src}"></${r.kind}>`;
                return `<div class="asset" title="${esc(r.file)}">${preview}<div>
                    ${btn("mention:"+tag,tag,"link","插入到本段提示词")}
                    ${r.kind==="video"?`<label><input type="checkbox" data-audio="${k}" ${r.includeAudio?"checked":""}>含原声</label>`:""}
                    <small>${esc(r.file.split("/").at(-1))}</small></div>${btn("remove:"+k,"×","danger","移除素材")}</div>`;
            }).join("") : btn("upload","拖放图片、视频或音频<br>点击上传，可多选","drop")}</div>
            <p>编号按公共、本段、外接顺序。点击标签插入提示词。视频与音频各 2–30 秒。</p></aside>`;
    }

    act(action) {
        const [op, arg] = action.split(":");
        const i = this.index, j = Number(arg);
        const s = this.data && this.current;
        switch (op) {
            case "import": return this.pick(".json,.zip", false, files => this.importFile(files[0]));
            case "pack": return this.exportPack();
            case "export": {
                const blob = new Blob([JSON.stringify(this.project(), null, 2)], {type:"application/json"});
                return this.download(blob,"json");
            }
            case "expand": return this.expand();
            case "tab": this.tab = arg; return this.render();
            case "go": return this.go(j);
            case "add":
                this.shots.splice(i+1,0,newShot({taskType:s.taskType,durationSec:s.durationSec}));
                this.index++; this.shared = false; break;
            case "copy":
                this.shots.splice(i+1,0,structuredClone(s));
                this.index++; break;
            case "split": {
                const a = Math.floor(s.durationSec*5)/10;
                this.shots.splice(i+1,0,{...structuredClone(s),durationSec:+(s.durationSec-a).toFixed(5)});
                s.durationSec = a;
                this.index++; break;
            }
            case "left":
            case "right":
                this.index += op === "left" ? -1 : 1;
                this.shots.splice(i,1);
                this.shots.splice(this.index,0,s); break;
            case "delete":
                if (!window.confirm(`删除第 ${num(i)} 段分镜？`)) return;
                this.shots.splice(i,1);
                this.index = Math.min(i, this.shots.length-1); break;
            case "swap": {
                const w = this.value("width");
                this.set("width",this.value("height"));
                this.set("height",w); break;
            }
            case "mode": s.taskType = arg; this.shared = false; break;
            case "solo":
            case "all": this.shots.forEach((x,k)=>x.enabled = op==="all" || i===k); break;
            case "local":
            case "shared": this.shared = op === "shared"; return this.render();
            case "removeFirst": s.firstImage = ""; break;
            case "remove":
                if (!window.confirm("移除这项素材后，后续素材会重新编号。请核对提示词中的引用。")) return;
                (this.shared ? this.data.global : s).refs.splice(j,1); break;
            case "upload":
                return this.pick(s.taskType==="i2v"?"image/*":"image/*,audio/*,video/*", s.taskType==="r2v",
                                 files=>this.upload(files));
            case "mention": {
                const el = this.root.querySelector('[data-text="prompt"]');
                el.focus();
                el.setRangeText(" "+arg+" ",el.selectionStart,el.selectionEnd,"end");
                return this.typing(el);
            }
            default: return;
        }
        this.edit();
    }
    typing(el) {
        if (!el.dataset.text) return;
        if (el.dataset.text === "common") this.data.global.prompt = el.value;
        else this.current.prompt = el.value;
        this.commit();
        this.root.querySelectorAll(".excerpt").forEach((x,i) => {
            x.textContent = this.shots[i].prompt || this.data.global.prompt || "填写提示词";
        });
    }
    changed(el) {
        const { setting, key, enable, audio } = el.dataset;
        if (setting) {
            const [type, spec] = this.schema[setting];
            let v = el.type==="checkbox" ? el.checked : el.value;
            if (type==="INT" || type==="FLOAT") {
                if (!v.trim() || !Number.isFinite(+v)) return this.render();
                const step = spec.step || 1;
                v = Math.min(spec.max, Math.max(spec.min, Math.round(+v/step)*step));
            }
            this.set(setting,v);
            if (this.tab === "settings") {
                if (el.type === "number") el.value = v;
                return;
            }
            return this.render();
        }
        if (key==="preset") {
            if (el.value==="自定义") return;
            const [w,h] = el.value.split("×").map(Number);
            this.set("width",w); this.set("height",h);
        } else if (key==="durationSec") {
            this.current.durationSec = Math.max(1,Math.min(15,Number(el.value)||1));
        } else if (key==="seed") {
            this.current.seed = el.value==="" ? null : Math.min(4294967295,Math.max(0,Math.round(+el.value)));
        } else if (key==="continuity") this.current.continuity = el.checked;
        else if (enable != null) this.shots[Number(enable)].enabled = el.checked;
        else if (audio != null) (this.shared ? this.data.global : this.current).refs[Number(audio)].includeAudio = el.checked;
        else return;
        this.edit();
    }
    drag(event) {
        const handle = event.target.closest("[data-resize]");
        if (!handle) return;
        event.preventDefault();
        const s = this.shots[+handle.dataset.resize], card = handle.closest("article");
        const start = event.clientX, time = s.durationSec, scale = card.getBoundingClientRect().width / card.offsetWidth;
        handle.setPointerCapture(event.pointerId);
        handle.onpointermove = e => {
            s.durationSec = Math.max(1,Math.min(15,Math.round((time+(e.clientX-start)/scale/46)*10)/10));
            card.style.flexBasis = Math.max(140,s.durationSec*46)+"px";
            this.status(`第 ${num(+handle.dataset.resize)} 段 · ${s.durationSec.toFixed(1)} 秒`);
        };
        handle.onlostpointercapture = () => this.edit();
    }
    pick(accept,multiple,callback) {
        const input = document.createElement("input");
        input.type = "file";
        input.accept = accept;
        input.multiple = multiple;
        input.onchange = () => { if (input.files.length) callback([...input.files]); };
        input.click();
    }
    async upload(files) {
        if (this.busy || !files.length) return;
        this.busy = true;
        this.status();
        const s = this.current, first = s.taskType === "i2v";
        const block = this.shared ? this.data.global : s;
        let problem;
        try {
            if (first && files.length !== 1) throw Error("只可上传一张首帧。");
            for (const file of files) {
                const kind = suffixes[file.name.split(".").at(-1).toLowerCase()];
                if (!kind || (first && kind!=="image")) throw Error("不支持此格式，请选择有效的素材文件。");
                const body = new FormData();
                body.append("image",fileForComfyUpload(file));
                body.append("type","input");
                body.append("subfolder","magi2_director");
                const r = await api.fetchApi("/upload/image",{method:"POST",body});
                if (!r.ok) throw Error("上传失败，HTTP "+r.status);
                const item = await r.json();
                const path = [item.subfolder,item.name].filter(Boolean).join("/");
                if (first) s.firstImage = path;
                else block.refs.push({kind,file:path,includeAudio:false});
            }
        } catch (err) { problem = err.message; }
        this.busy = false;
        this.edit();
        if (problem) this.status(problem);
    }
    download(blob,ext) {
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "MAGI-2.timeline." + ext;
        a.click();
        setTimeout(()=>URL.revokeObjectURL(a.href), 30000);
    }
    async packRequest(op, body) {
        const type = op === "export" ? "application/json" : "application/zip";
        const response = await api.fetchApi("/magi2_director/"+op, {
            method:"POST", headers:{"Content-Type":type}, body,
        });
        if (!response.ok) {
            const error = await response.json().catch(()=>({}));
            throw Error(error.error || "HTTP "+response.status);
        }
        return response;
    }
    async exportPack() {
        this.status("正在打包时间线和上传素材…");
        try {
            const res = await this.packRequest("export",JSON.stringify(this.project()));
            this.download(await res.blob(),"zip");
            this.status("已打包分镜和上传素材，外接素材需单独保存。");
        } catch (err) { window.alert("打包失败，"+err.message); this.status(); }
    }
    async importFile(file) {
        try {
            let raw, files;
            if (file.name.toLowerCase().endsWith(".zip")) {
                if (!window.confirm("将包内媒体解压到 input/magi2_director 的新子目录，继续？")) return;
                this.status("正在读取导演包…");
                const pack = await (await this.packRequest("import",file)).json();
                raw = pack.timeline;
                files = pack.files;
            } else {
                raw = JSON.parse((await file.text()).replace(/^\uFEFF/,""));
            }
            const {timeline,warnings} = raw.version === 1 && raw.segments ?
                {timeline:raw,warnings:[]} : importH3(raw);
            const data = readTimeline(timeline);
            if (files) {
                const lookup = path => {
                    const name = path.replaceAll("\\","/");
                    if (!Object.hasOwn(files,name)) throw Error("包内缺少引用文件 "+name);
                    return files[name];
                };
                for (const block of [data.global,...data.segments]) {
                    if (block.firstImage) block.firstImage = lookup(block.firstImage);
                    for (const ref of block.refs) ref.file = lookup(ref.file);
                }
            }
            const canvas = timeline.canvas;
            const info = [`导入 ${data.segments.length} 段，替换当前分镜？`,...warnings];
            if (canvas) {
                if (![canvas.width,canvas.height].every(n=>Number.isInteger(n) && n>=64 && n<=2048 && !(n%16))
                    || !["12.5","25"].includes(String(canvas.fps)) || !Number.isInteger(canvas.base_seed)
                    || canvas.base_seed<0 || canvas.base_seed>4294967295) throw Error("画幅、帧率或种子无效。");
                info.push(`同步画幅 ${canvas.width} × ${canvas.height}、帧率 ${canvas.fps} 和起始种子 ${canvas.base_seed}。`);
            }
            if (!window.confirm(info.join("\n\n"))) return;
            if (canvas) {
                for (const key of ["width","height","base_seed"]) this.set(key,canvas[key]);
                this.set("fps",String(canvas.fps));
            }
            this.data = data;
            this.index = 0; this.shared = false; this.tab = "shots";
            this.commit(); this.render();
        } catch (err) { window.alert("导入失败，"+err.message); }
        finally { this.status(); }
    }
    expand() {
        if (this.dialog) { this.dialog.close(); return; }
        const d = this.dialog = document.createElement("dialog");
        d.className = "m2d-dialog";
        d.onclose = () => {
            this.host.append(this.root);
            this.dialog = null;
            d.remove();
            this.render();
        };
        document.body.append(d);
        d.append(this.root);
        d.showModal();
        this.render();
    }
    destroy() {
        if (this.dialog) {
            this.dialog.onclose = null;
            this.dialog.close();
            this.dialog.remove();
        }
        this.root.remove();
    }
}
