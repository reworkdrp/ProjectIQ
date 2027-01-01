// ProjectIQ_Export.jsx — reads the open After Effects project (read-only) and writes a JSON file ProjectIQ uses for
// its Composition Inspector, Expression Debugger, Memory check, Precomp map and Render Queue check.
// Run it yourself via File > Scripts > Run Script File (writes <project>.projectiq.json next to the project), or
// let ProjectIQ run it (it sets PIQ_OUT / PIQ_SILENT first).
(function () {
    var silent = (typeof PIQ_SILENT !== "undefined") && PIQ_SILENT;
    var outPath = (typeof PIQ_OUT !== "undefined") ? PIQ_OUT : null;
    if (!app.project) { if (!silent) alert("Open a project first."); return; }
    if (!outPath && !app.project.file) { alert("Save the project first, then run ProjectIQ Export."); return; }
    if (outPath) { var mark = new File(outPath + ".started"); mark.open("w"); mark.write("1"); mark.close(); }
    var MAX_EXPR = 400, MAX_CODE = 1500;
    var out = { version: 2, project: app.project.file ? app.project.file.fsName : null,
                bitsPerChannel: app.project.bitsPerChannel, aeVersion: app.version,
                compositions: [], effects: {}, footage: [], expressions: 0, layers: 0, motionBlurComps: 0,
                precomps: 0, expression_list: [], edges: [], render_queue: [], footage_detail: [] };

    // ---- every layer and effect with its settings
    var deep = { trees: [], notes: [] }, t0 = new Date().getTime(), BUDGET = 240000, namesOnly = 0;
    function late() { return new Date().getTime() - t0 > BUDGET; }
    var BLEND = ["NORMAL", "DISSOLVE", "DANCING_DISSOLVE", "DARKEN", "MULTIPLY", "COLOR_BURN", "CLASSIC_COLOR_BURN", "LINEAR_BURN",
        "DARKER_COLOR", "LIGHTEN", "SCREEN", "ADD", "COLOR_DODGE", "CLASSIC_COLOR_DODGE", "LINEAR_DODGE", "LIGHTER_COLOR", "OVERLAY",
        "SOFT_LIGHT", "HARD_LIGHT", "LINEAR_LIGHT", "VIVID_LIGHT", "PIN_LIGHT", "HARD_MIX", "DIFFERENCE", "CLASSIC_DIFFERENCE",
        "EXCLUSION", "SUBTRACT", "DIVIDE", "HUE", "SATURATION", "COLOR", "LUMINOSITY", "STENCIL_ALPHA", "STENCIL_LUMA",
        "SILHOUETTE_ALPHA", "SILHOUETTE_LUMA", "ALPHA_ADD", "LUMINESCENT_PREMUL"];
    var MATTE = ["ALPHA", "ALPHA_INVERTED", "LUMA", "LUMA_INVERTED"];
    function pretty(s) { s = s.replace(/_/g, " ").toLowerCase(); return s.charAt(0).toUpperCase() + s.substr(1); }
    function enumName(en, names, v) {
        if (v === undefined || v === null) return null;
        for (var i = 0; i < names.length; i++) { try { if (en[names[i]] === v) return pretty(names[i]); } catch (e) {} }
        return null;
    }
    function round(n) { return Math.round(n * 1000) / 1000; }
    function showValue(p) {
        var t = p.propertyValueType;
        if (t === PropertyValueType.NO_VALUE || t === PropertyValueType.CUSTOM_VALUE) return null;
        var v = p.value;
        if (v === null || v === undefined) return null;
        if (typeof v === "number") return round(v);
        if (typeof v === "boolean" || typeof v === "string") return v;
        if (typeof v.length === "number") { var a = []; for (var i = 0; i < v.length; i++) a.push(typeof v[i] === "number" ? round(v[i]) : String(v[i])); return a.join(", "); }
        if (t === PropertyValueType.TEXT_DOCUMENT) {
            var s = String(v.text).substr(0, 200);
            try { s += "  (" + v.font + ", " + round(v.fontSize) + " px)"; } catch (e) {}
            return s;
        }
        if (t === PropertyValueType.SHAPE) return v.vertices.length + " points" + (v.closed ? ", closed" : ", open");
        return null;
    }
    function readProp(p, name, item) {
        var bits = [], v = null;
        try { v = showValue(p); } catch (e) {}
        try { if (p.numKeys > 0) bits.push(p.numKeys + (p.numKeys === 1 ? " keyframe" : " keyframes")); } catch (e1) {}
        try {
            if (p.canSetExpression && p.expression !== "") {
                bits.push("expression" + (p.expressionEnabled ? "" : " off") + ": " + String(p.expression).substr(0, 300));
                if (p.expressionError) { if (!item.flags) item.flags = []; item.flags.push("expression error"); bits.push("error: " + String(p.expressionError).substr(0, 200)); }
            }
        } catch (e2) {}
        if (v === null && !bits.length) return;
        if (v !== null && v !== "") bits.unshift(v);
        item.props.push([name, bits.length === 1 ? bits[0] : bits.join("  \u00b7  ")]);
    }
    function readGroup(g, prefix, item, all, max) {      // all: every setting (effects); otherwise only what was changed
        for (var i = 1; i <= g.numProperties; i++) {
            if (item.props.length >= max) return;
            var p = null; try { p = g.property(i); } catch (e) {}
            if (!p || p.matchName === "ADBE Effect Parade" || p.matchName === "ADBE Mask Parade") continue;
            var name = prefix ? prefix + " > " + p.name : p.name;
            if (p.propertyType === PropertyType.PROPERTY) {
                var keep = all;
                if (!keep) { try { keep = p.isModified || p.numKeys > 0 || (p.canSetExpression && p.expression !== ""); } catch (e1) {} }
                if (keep) readProp(p, name, item);
            } else { try { readGroup(p, name, item, all, max); } catch (e2) {} }
        }
    }
    function readLayer(layer, info) {
        var d = { name: layer.index + ". " + layer.name, type: pretty(info.type) + (info.type === "layer" ? "" : " layer"), kind: "layer", props: [], items: [] };
        function put(k, f) { try { var v = f(); if (v !== null && v !== undefined && v !== "" && v !== false) d.props.push([k, v]); } catch (e) {} }
        if (!layer.enabled) d.off = true;
        put("Source", function () { return info.source; });
        put("In", function () { return round(layer.inPoint) + " s"; });
        put("Out", function () { return round(layer.outPoint) + " s"; });
        put("Start", function () { return layer.startTime === 0 ? null : round(layer.startTime) + " s"; });
        put("Stretch", function () { return layer.stretch === 100 ? null : round(layer.stretch) + " %"; });
        put("Parent", function () { return layer.parent ? layer.parent.index + ". " + layer.parent.name : null; });
        put("Blend mode", function () { return enumName(BlendingMode, BLEND, layer.blendingMode); });
        put("Track matte", function () {
            var m = enumName(TrackMatteType, MATTE, layer.trackMatteType); if (!m) return null;
            var by = null; try { by = layer.trackMatteLayer; } catch (e) {}
            return m + (by ? " from " + by.index + ". " + by.name : "");
        });
        put("Used as a matte", function () { return layer.isTrackMatte; });
        put("3D layer", function () { return layer.threeDLayer; });
        put("Adjustment layer", function () { return layer.adjustmentLayer; });
        put("Null object", function () { return layer.nullLayer; });
        put("Motion blur", function () { return layer.motionBlur; });
        put("Frame blending", function () { return layer.frameBlending; });
        put("Collapse transformations", function () { return layer.collapseTransformation; });
        put("Guide layer", function () { return layer.guideLayer; });
        put("Solo", function () { return layer.solo; });
        put("Shy", function () { return layer.shy; });
        put("Locked", function () { return layer.locked; });
        put("Time remapping", function () { return layer.timeRemapEnabled; });
        put("Audio off", function () { return layer.hasAudio && !layer.audioEnabled; });
        put("Quality", function () { return layer.quality === LayerQuality.DRAFT ? "Draft" : layer.quality === LayerQuality.WIREFRAME ? "Wireframe" : null; });
        put("Comment", function () { return layer.comment; });
        var full = !late(); if (!full) namesOnly++;
        if (full) { try { readGroup(layer, "", d, false, 240); } catch (e) {} }
        var fx = null; try { fx = layer.property("ADBE Effect Parade"); } catch (e1) {}
        if (fx) for (var f = 1; f <= fx.numProperties; f++) {
            var e = fx.property(f);
            var it = { name: e.name, type: e.matchName, kind: "effect", props: [] };
            if (!e.enabled) it.off = true;
            if (full) { try { readGroup(e, "", it, true, 400); } catch (e2) {} }
            d.items.push(it);
        }
        var mk = null; try { mk = layer.property("ADBE Mask Parade"); } catch (e3) {}
        if (mk) for (var m = 1; m <= mk.numProperties; m++) {
            var mp = mk.property(m), mi = { name: mp.name, type: "Mask", kind: "mask", props: [] };
            if (full) { try { readGroup(mp, "", mi, true, 20); } catch (e4) {} }
            d.items.push(mi);
        }
        return d;
    }
    function propPath(p) {
        var names = []; var q = p;
        while (q && q.parentProperty) { names.unshift(q.name); q = q.parentProperty; }
        return names.join(" > ");
    }
    function walkProps(group, comp, layer, info) {
        for (var i = 1; i <= group.numProperties; i++) {
            var p = group.property(i);
            if (!p) continue;
            if (p.propertyType === PropertyType.PROPERTY) {
                try {
                    if (p.canSetExpression && p.expression !== "") {
                        out.expressions++; info.expressions++;
                        if (out.expression_list.length < MAX_EXPR) {
                            var err = ""; try { err = p.expressionError || ""; } catch (e1) {}
                            out.expression_list.push({ comp: comp.name, layer: layer.name, layer_index: layer.index,
                                property: propPath(p), enabled: p.expressionEnabled,
                                code: String(p.expression).substr(0, MAX_CODE), error: err });
                        }
                    }
                } catch (e) {}
            } else { walkProps(p, comp, layer, info); }
        }
    }
    for (var i = 1; i <= app.project.numItems; i++) {
        var it = app.project.item(i);
        if (it instanceof CompItem) {
            var c = { id: it.id, name: it.name, width: it.width, height: it.height, fps: it.frameRate,
                      duration: it.duration, layers: it.numLayers, motionBlur: it.motionBlur,
                      renderer: it.renderer, layer_detail: [], effects: 0, expressions: 0,
                      three_d: 0, adjustment: 0, precomps: 0, collapsed: 0, hidden: 0, frame_blending: it.frameBlending };
            if (it.motionBlur) out.motionBlurComps++;
            var tree = { group: "Compositions", name: it.name, sub: it.width + "\u00d7" + it.height + ", " + round(it.frameRate) + " fps, " + round(it.duration) + " s", items: [] };
            for (var l = 1; l <= it.numLayers; l++) {
                var layer = it.layer(l); out.layers++;
                var info = { name: layer.name, index: l, type: "layer", effects: [], expressions: 0,
                             three_d: false, enabled: layer.enabled, source: null, w: 0, h: 0 };
                try { info.three_d = layer.threeDLayer === true; if (info.three_d) c.three_d++; } catch (e2) {}
                try { if (layer.adjustmentLayer) { c.adjustment++; info.type = "adjustment"; } } catch (e3) {}
                try { if (layer.collapseTransformation) c.collapsed++; } catch (e4) {}
                if (!layer.enabled) c.hidden++;
                if (layer.source) {
                    info.w = layer.source.width || 0; info.h = layer.source.height || 0;
                    if (layer.source instanceof CompItem) {
                        out.precomps++; c.precomps++; info.type = "precomp"; info.source = layer.source.name;
                        out.edges.push({ from: it.id, to: layer.source.id, from_name: it.name, to_name: layer.source.name });
                    } else if (layer.source instanceof FootageItem) {
                        info.type = layer.source.mainSource instanceof SolidSource ? "solid" : "footage";
                        info.source = layer.source.name;
                    }
                } else if (layer instanceof TextLayer) { info.type = "text"; }
                else if (layer instanceof ShapeLayer) { info.type = "shape"; }
                else if (layer instanceof CameraLayer) { info.type = "camera"; }
                else if (layer instanceof LightLayer) { info.type = "light"; }
                var fx = layer.property("ADBE Effect Parade");
                if (fx) for (var f = 1; f <= fx.numProperties; f++) {
                    var e = fx.property(f);
                    out.effects[e.matchName] = (out.effects[e.matchName] || 0) + 1;
                    info.effects.push(e.name + " (" + e.matchName + ")" + (e.enabled ? "" : " [off]"));
                    c.effects++;
                }
                walkProps(layer, it, layer, info);
                try { tree.items.push(readLayer(layer, info)); } catch (e8) { tree.items.push({ name: l + ". " + layer.name, type: "Layer", kind: "layer", flags: ["settings couldn't be read"] }); }
                c.expressions += info.expressions;
                if (c.layer_detail.length < 300) c.layer_detail.push(info);
            }
            out.compositions.push(c);
            deep.trees.push(tree);
        } else if (it instanceof FootageItem && it.file) {
            out.footage.push(it.file.fsName);
            var fd = { name: it.name, path: it.file.fsName, w: it.width, h: it.height, fps: it.frameRate,
                       duration: it.duration, missing: it.footageMissing, proxy: it.useProxy, used: it.usedIn.length };
            out.footage_detail.push(fd);
        }
    }
    try {
        var rq = app.project.renderQueue;
        for (var r = 1; r <= rq.numItems; r++) {
            var ri = rq.item(r);
            var item = { comp: ri.comp ? ri.comp.name : "", status: String(ri.status), render: ri.render,
                         start: ri.timeSpanStart, duration: ri.timeSpanDuration, settings: {}, outputs: [] };
            try { item.settings = ri.getSettings(GetSettingsFormat.STRING); } catch (e5) {}
            for (var o = 1; o <= ri.numOutputModules; o++) {
                var om = ri.outputModule(o); var os = {};
                try { os = om.getSettings(GetSettingsFormat.STRING); } catch (e6) {}
                item.outputs.push({ file: om.file ? om.file.fsName : "", settings: os });
            }
            out.render_queue.push(item);
        }
    } catch (e7) {}

    if (namesOnly) deep.notes.push("This project is very large: the last " + namesOnly + " layers are listed without all their settings.");
    out.deep = deep;

    function ser(v) {  // minimal JSON writer (ExtendScript has no built-in JSON)
        if (v === null || v === undefined) return "null";
        if (typeof v === "number") return isFinite(v) ? String(v) : "null";
        if (typeof v === "boolean") return String(v);
        if (typeof v === "string") return '"' + v.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n").replace(/\r/g, "").replace(/\t/g, "\\t").replace(/[\x00-\x1f\u2028\u2029]/g, " ") + '"';
        if (v instanceof Array) { var a = []; for (var i = 0; i < v.length; i++) a.push(ser(v[i])); return "[" + a.join(",") + "]"; }
        var parts = []; for (var k in v) if (v.hasOwnProperty(k)) parts.push(ser(String(k)) + ":" + ser(v[k]));
        return "{" + parts.join(",") + "}";
    }
    var path = outPath || (app.project.file.fsName.replace(/\.aepx?$/i, "") + ".projectiq.json");
    var part = new File(path + ".part"), f = new File(path);    // renamed when complete, so a half-written file is never read
    part.encoding = "UTF-8"; part.open("w"); part.write(ser(out)); part.close();
    if (f.exists) f.remove();
    if (!part.rename(f.name)) { part.copy(path); part.remove(); }
    if (!silent) alert("ProjectIQ export written:\n" + f.fsName);
})();
