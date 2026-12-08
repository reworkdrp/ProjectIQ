// ProjectIQ_Export.jsx — run in After Effects via File > Scripts > Run Script File.
// Reads the open project (read-only) and writes <project>.projectiq.json next to it.
(function () {
    if (!app.project || !app.project.file) { alert("Save the project first, then run ProjectIQ Export."); return; }
    var out = { project: app.project.file.fsName, bitsPerChannel: app.project.bitsPerChannel,
                compositions: [], effects: {}, footage: [], expressions: 0, layers: 0,
                motionBlurComps: 0, precomps: 0 };
    function walkProps(group) {
        for (var i = 1; i <= group.numProperties; i++) {
            var p = group.property(i);
            if (p.propertyType === PropertyType.PROPERTY) {
                try { if (p.canSetExpression && p.expressionEnabled && p.expression !== "") out.expressions++; } catch (e) {}
            } else { walkProps(p); }
        }
    }
    for (var i = 1; i <= app.project.numItems; i++) {
        var it = app.project.item(i);
        if (it instanceof CompItem) {
            out.compositions.push({ name: it.name, width: it.width, height: it.height, fps: it.frameRate,
                                    duration: it.duration, layers: it.numLayers, motionBlur: it.motionBlur });
            if (it.motionBlur) out.motionBlurComps++;
            for (var l = 1; l <= it.numLayers; l++) {
                var layer = it.layer(l); out.layers++;
                if (layer.source instanceof CompItem) out.precomps++;
                var fx = layer.property("ADBE Effect Parade");
                if (fx) for (var f = 1; f <= fx.numProperties; f++) {
                    var mn = fx.property(f).matchName; out.effects[mn] = (out.effects[mn] || 0) + 1;
                }
                walkProps(layer);
            }
        } else if (it instanceof FootageItem && it.file) {
            out.footage.push(it.file.fsName);
        }
    }
    function ser(v) {  // minimal JSON writer (ExtendScript has no built-in JSON)
        if (v === null || v === undefined) return "null";
        if (typeof v === "number" || typeof v === "boolean") return String(v);
        if (typeof v === "string") return '"' + v.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n").replace(/\r/g, "") + '"';
        if (v instanceof Array) { var a = []; for (var i = 0; i < v.length; i++) a.push(ser(v[i])); return "[" + a.join(",") + "]"; }
        var parts = []; for (var k in v) if (v.hasOwnProperty(k)) parts.push(ser(k) + ":" + ser(v[k]));
        return "{" + parts.join(",") + "}";
    }
    var f = new File(app.project.file.fsName.replace(/\.aepx?$/i, "") + ".projectiq.json");
    f.encoding = "UTF-8"; f.open("w"); f.write(ser(out)); f.close();
    alert("ProjectIQ export written:\n" + f.fsName);
})();
