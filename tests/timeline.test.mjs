import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {readTimeline, newShot, canContinue, slotTags, layout} from "../web/timeline.js";

test("cumulative cuts, selection and continuation", () => {
    const shots = [newShot(), newShot(), newShot({taskType:"r2v"})];
    assert.deepEqual(layout(shots,12.5).map(s=>s.frames), [63,62,63]);
    assert.equal(canContinue(shots,2), true);
    shots[1].enabled = false;
    assert.equal(canContinue(shots,2), false);
    assert.deepEqual(layout(shots,12.5).map(s=>s.frames), [63,0,62]);
    shots[1].taskType = "i2v";
    assert.equal(canContinue(shots,1), false);
    assert.deepEqual(slotTags([{kind:"image"},{kind:"video"},{kind:"audio"},{kind:"image"}]),
        ["@Image1","@Video1","@Audio1","@Image2"]);
});

test("reject invalid timeline widgets and malformed reference labels", () => {
    for (const shot of [{taskType:"v2v"},{seed:-1},{seed:1.5},{durationSec:16},{refs:[{kind:"constructor",file:"bad"}]}]) {
        assert.throws(()=>readTimeline({version:1,segments:[shot]}));
    }
});

test("all included workflows have intact wires and two five-second shots", () => {
    for (const name of ["01_plan", "02_t2v", "03_i2v_r2v"]) {
        const graph = JSON.parse(readFileSync(new URL("../example_workflows/"+name+".json", import.meta.url),"utf8"));
        const node = id=>graph.nodes.find(n=>n.id===id);
        for (const [id,from,out,to,input,type] of graph.links) {
            assert.ok(node(from).outputs[out].links.includes(id));
            assert.equal(node(from).outputs[out].type,type);
            assert.equal(node(to).inputs[input].link,id);
            assert.equal(node(to).inputs[input].type,type);
        }
        const director = graph.nodes.find(n=>n.type.startsWith("MAGI2Director"));
        const timeline = readTimeline(JSON.parse(director.widgets_values[0]));
        assert.deepEqual(layout(timeline.segments,+director.widgets_values[3]).map(s=>s.frames), [63,62]);
    }
});
