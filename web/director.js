/* Apache-2.0 • Adapted from AIMixer H3 Director web/js/minimax_timeline.js.
 * MAGI-2 uses a single, non-serializing DOM editor over the original node widgets. */
import { app } from "../../scripts/app.js";
import { Editor } from "./editor.js";

const css = document.createElement("link");
css.rel = "stylesheet";
css.href = new URL("./director.css", import.meta.url).href;
document.head.append(css);

function hide(w) {
    w.hidden = true;
    w.options ||= {};
    w.options.hidden = true;
    w.computeSize = () => [0, -4];
    if (w.element) w.element.style.display = "none";
}

app.registerExtension({
    name: "MAGI2.Director.Timeline",
    beforeRegisterNodeDef(type, data) {
        if (!["MAGI2Director", "MAGI2DirectorPlan"].includes(data.name)) return;
        const p = type.prototype;
        const { onNodeCreated, onConfigure, onExecuted, onRemoved, onConnectionsChange } = p;
        p.onNodeCreated = function (...args) {
            const out = onNodeCreated?.apply(this, args);
            if (this.magi2Editor) return out;
            const host = document.createElement("div");
            host.className = "m2d-host";
            const schema = data.input.required;
            const editor = new Editor(this, host, schema);
            this.magi2Editor = editor;
            for (const w of this.widgets || []) if (Object.hasOwn(schema,w.name)) hide(w);
            this.addDOMWidget("magi2_ui", "magi2_editor", host, {
                serialize: false, hideOnZoom: false, getMinHeight: () => 550,
                getValue: () => "", setValue: () => {},
            });
            this.size = [940,740];
            return out;
        };
        p.onConfigure = function (...args) {
            const out = onConfigure?.apply(this, args);
            queueMicrotask(() => this.magi2Editor?.restore());
            return out;
        };
        p.onExecuted = function (message) {
            onExecuted?.apply(this, arguments);
            if (!message?.magi2_report || !this.magi2Editor) return;
            const editor = this.magi2Editor;
            editor.report = message.magi2_report.join("\n");
            if (editor.planOnly) editor.tab = "report";
            editor.render();
        };
        p.onConnectionsChange = function (...args) {
            const out = onConnectionsChange?.apply(this, args);
            if (this.magi2Editor) queueMicrotask(() => this.magi2Editor?.render());
            return out;
        };
        p.onRemoved = function (...args) {
            this.magi2Editor?.destroy();
            delete this.magi2Editor;
            return onRemoved?.apply(this, args);
        };
    },
});
