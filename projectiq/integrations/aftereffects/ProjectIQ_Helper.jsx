// ProjectIQ helper for After Effects — installed into After Effects' Scripts/Startup folder, so it runs with
// every After Effects session. Every few seconds it writes a tiny status file for ProjectIQ (which project is open
// and what you're doing: compositing, animating, expressions, text, rendering…) to
//   %LOCALAPPDATA%/ProjectIQ/live/aftereffects-any.json
// It never changes your project. Needs Preferences › Scripting & Expressions › "Allow Scripts to Write Files
// and Access Network" (ProjectIQ turns it on for you when After Effects is closed).
(function () {
    if ($.global.PIQ_HELPER_RUNNING) { return; }
    $.global.PIQ_HELPER_RUNNING = true;

    function liveFolder() {
        var base = $.getenv("LOCALAPPDATA");
        if (!base) { base = Folder.userData.fsName; }
        var f = new Folder(base + "/ProjectIQ/live");
        if (!f.exists) { f.create(); }
        return f;
    }

    function esc(s) {
        if (s === null || s === undefined) { return "null"; }
        s = String(s);
        var out = "";
        for (var i = 0; i < s.length; i++) {
            var c = s.charAt(i), code = s.charCodeAt(i);
            if (c === "\\" || c === '"') { out += "\\" + c; }
            else if (code < 32) { out += " "; }
            else { out += c; }
        }
        return '"' + out + '"';
    }

    function hasEffectParent(p) {
        try {
            var q = p;
            for (var i = 0; i < 6 && q; i++) {
                if (q.matchName === "ADBE Effect Parade") { return true; }
                q = q.parentProperty;
            }
        } catch (e) {}
        return false;
    }

    function task() {
        var proj = app.project;
        try { if (proj.renderQueue.rendering) { return ["Rendering", null]; } } catch (e) {}
        var item = null;
        try { item = proj.activeItem; } catch (e) {}
        if (!item || !(item instanceof CompItem)) { return ["Compositing", item ? item.name : null]; }
        var props = [], layers = [];
        try { props = item.selectedProperties; layers = item.selectedLayers; } catch (e) {}
        var keys = false, fx = false;
        for (var i = 0; i < props.length; i++) {
            var p = props[i];
            try {
                if (p.canSetExpression && p.expressionEnabled && p.expression) { return ["Expressions", item.name]; }
                if (p.numKeys > 0) { keys = true; }
                if (hasEffectParent(p)) { fx = true; }
            } catch (e) {}
        }
        if (keys) { return ["Animation", item.name]; }
        if (fx) { return ["Effects", item.name]; }
        for (var j = 0; j < layers.length; j++) {
            var l = layers[j];
            try {
                if (l instanceof TextLayer) { return ["Text", item.name]; }
                if (l instanceof ShapeLayer) { return ["Shapes", item.name]; }
                if (l instanceof CameraLayer || l instanceof LightLayer || l.threeDLayer) { return ["3D & cameras", item.name]; }
            } catch (e) {}
        }
        return ["Compositing", item.name];
    }

    $.global.PIQ_beat = function () {
        try {
            var t = task();
            var file = null, dirty = null;
            try { if (app.project.file) { file = app.project.file.fsName; } } catch (e) {}
            try { dirty = app.project.dirty ? "true" : "false"; } catch (e) { dirty = "null"; }
            var json = '{"app":"aftereffects","pid":0,"file":' + esc(file) + ',"dirty":' + dirty +
                ',"task":' + esc(t[0]) + ',"detail":' + esc(t[1]) + ',"version":' + esc(app.version) +
                ',"helper":2,"t":' + (new Date().getTime() / 1000) + '}';
            var f = new File(liveFolder().fsName + "/aftereffects-any.json");
            f.encoding = "UTF-8";
            if (f.open("w")) { f.write(json); f.close(); }
        } catch (e) {}
    };
    try { app.scheduleTask("PIQ_beat()", 3000, true); } catch (e) {}
})();
