// ProjectIQ_Export.jsx — reads the open After Effects project (read-only) and writes a JSON file ProjectIQ uses for
// its Composition Inspector, Expression Debugger, Memory check, Precomp map and Render Queue check.
// Run it yourself via File > Scripts > Run Script File (writes <project>.projectiq.json next to the project), or
// let ProjectIQ run it (it sets PIQ_OUT / PIQ_SILENT first).
(function () {
    var silent = (typeof PIQ_SILENT !== "undefined") && PIQ_SILENT;
    var outPath = (typeof PIQ_OUT !== "undefined") ? PIQ_OUT : null;
    if (!app.project) { if (!silent) alert("Open a project first."); return; }
    if (!outPath && !app.project.file) { alert("Save the project first, then run ProjectIQ Export."); return; }
    var MAX_EXPR = 400, MAX_CODE = 1500;
    var out = { version: 2, project: app.project.file ? app.project.file.fsName : null,
                bitsPerChannel: app.project.bitsPerChannel, aeVersion: app.version,
                compositions: [], effects: {}, footage: [], expressions: 0, layers: 0, motionBlurComps: 0,
                precomps: 0, expression_list: [], edges: [], render_queue: [], footage_detail: [] };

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
                c.expressions += info.expressions;
                if (c.layer_detail.length < 300) c.layer_detail.push(info);
            }
            out.compositions.push(c);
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

    function ser(v) {  // minimal JSON writer (ExtendScript has no built-in JSON)
        if (v === null || v === undefined) return "null";
        if (typeof v === "number") return isFinite(v) ? String(v) : "null";
        if (typeof v === "boolean") return String(v);
        if (typeof v === "string") return '"' + v.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n").replace(/\r/g, "").replace(/\t/g, "\\t") + '"';
        if (v instanceof Array) { var a = []; for (var i = 0; i < v.length; i++) a.push(ser(v[i])); return "[" + a.join(",") + "]"; }
        var parts = []; for (var k in v) if (v.hasOwnProperty(k)) parts.push(ser(String(k)) + ":" + ser(v[k]));
        return "{" + parts.join(",") + "}";
    }
    var path = outPath || (app.project.file.fsName.replace(/\.aepx?$/i, "") + ".projectiq.json");
    var f = new File(path);
    f.encoding = "UTF-8"; f.open("w"); f.write(ser(out)); f.close();
    if (!silent) alert("ProjectIQ export written:\n" + f.fsName);
})();
