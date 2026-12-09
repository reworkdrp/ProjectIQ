// ProjectIQ: writes graded copies of an After Effects project, one per look. Run by ProjectIQ with
// PIQ_SRC (project), PIQ_OUT (result JSON), PIQ_COMP (comp name or null) and PIQ_LOOKS defined above this line.
// The original project file is never saved; the project that was open before is reopened at the end.
(function () {
    var result = {saved: [], errors: []};

    function esc(s) {
        s = String(s);
        var out = "";
        for (var i = 0; i < s.length; i++) {
            var c = s.charAt(i), code = s.charCodeAt(i);
            if (c === "\\" || c === '"') { out += "\\" + c; } else if (code < 32) { out += " "; } else { out += c; }
        }
        return '"' + out + '"';
    }

    function write() {
        var parts = [];
        for (var i = 0; i < result.saved.length; i++) {
            var s = result.saved[i];
            parts.push('{"look":' + esc(s.look) + ',"output":' + esc(s.output) + ',"comps":' + s.comps +
                       ',"set":' + s.set + '}');
        }
        var errs = [];
        for (var j = 0; j < result.errors.length; j++) { errs.push(esc(result.errors[j])); }
        var json = '{"saved":[' + parts.join(",") + '],"errors":[' + errs.join(",") + ']' +
            (result.error ? ',"error":' + esc(result.error) : '') + '}';
        var f = new File(PIQ_OUT);
        f.encoding = "UTF-8";
        if (f.open("w")) { f.write(json); f.close(); }
    }

    function targetComps() {
        var comps = [], used = {};
        for (var i = 1; i <= app.project.numItems; i++) {
            var it = app.project.item(i);
            if (!(it instanceof CompItem)) { continue; }
            if (PIQ_COMP && it.name === PIQ_COMP) { return [it]; }
            comps.push(it);
            for (var l = 1; l <= it.numLayers; l++) {
                var src = it.layer(l).source;
                if (src && src instanceof CompItem) { used[src.id] = true; }
            }
        }
        var top = [];
        for (var c = 0; c < comps.length; c++) { if (!used[comps[c].id]) { top.push(comps[c]); } }
        return top.length ? top : comps;          // the comps nothing else uses = the final comps
    }

    function grade(comp, look) {
        var layer = comp.layers.addSolid([1, 1, 1], "ProjectIQ look: " + look.name, comp.width, comp.height,
                                         comp.pixelAspect, comp.duration);
        layer.adjustmentLayer = true;
        layer.moveToBeginning();
        layer.label = 9;
        var fx = layer.property("ADBE Effect Parade").addProperty("ADBE Lumetri");
        var set = 0;
        for (var k in look.params) {
            if (!look.params.hasOwnProperty(k)) { continue; }
            try { fx.property(k).setValue(look.params[k]); set++; } catch (e) {}
        }
        return set;
    }

    try {
        var before = app.project.file;
        if (app.project.dirty && before) {
            result.error = "Save the project in After Effects first (File › Save), then try again.";
            write();
            return;
        }
        app.beginSuppressDialogs();
        for (var i = 0; i < PIQ_LOOKS.length; i++) {
            var look = PIQ_LOOKS[i];
            try {
                app.open(new File(PIQ_SRC));
                var comps = targetComps(), set = 0;
                for (var c = 0; c < comps.length; c++) { set = Math.max(set, grade(comps[c], look)); }
                app.project.save(new File(look.output));
                result.saved.push({look: look.name, output: look.output, comps: comps.length, set: set});
            } catch (e) {
                result.errors.push(look.name + ": " + e.toString());
            }
        }
        if (before) { app.open(before); } else { app.newProject(); }
        app.endSuppressDialogs(false);
    } catch (e) {
        result.error = e.toString();
    }
    write();
})();
