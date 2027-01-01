// A stand-in After Effects for ProjectIQ_Export.jsx:  node ae_fake.js <script.jsx> <out.json>
const fs = require("fs"), vm = require("vm");
const [, , script, outFile] = process.argv;
class CompItem {} class FootageItem {} class SolidSource {} class TextLayer {} class ShapeLayer {} class CameraLayer {} class LightLayer {}
const PT = { PROPERTY: 1, GROUP: 2 }, VT = { NO_VALUE: 0, CUSTOM_VALUE: 9, OneD: 1, TEXT_DOCUMENT: 5, SHAPE: 6, COLOR: 4 };
let parentOf = (kids, g) => kids.forEach(k => { k.parentProperty = g; });
function prop(name, value, o) {
    return Object.assign({ name, matchName: "M " + name, propertyType: PT.PROPERTY, propertyValueType: VT.OneD, value, numKeys: 0,
        canSetExpression: true, expression: "", expressionEnabled: false, expressionError: "", isModified: false }, o || {});
}
function group(name, kids, o) {
    const g = Object.assign({ name, matchName: "M " + name, propertyType: PT.GROUP, numProperties: kids.length, enabled: true,
        property(i) { return typeof i === "number" ? kids[i - 1] : kids.find(k => k.matchName === i) || null; } }, o || {});
    parentOf(kids, g); return g;
}
function layer(Cls, o, kids) { const l = new Cls(); return Object.assign(l, group(o.name, kids), { enabled: true, stretch: 100, startTime: 0, inPoint: 0, outPoint: 4, hasAudio: false }, o); }
const blur = group("Gaussian Blur", [prop("Blurriness", 42.12345, { numKeys: 3 }), prop("Blur Dimensions", 1),
    prop("Compositing Options", null, { propertyValueType: VT.NO_VALUE })], { matchName: "ADBE Gaussian Blur 2" });
const glow = group("Glow", [prop("Glow Radius", 10, { expression: "wiggle(2, 5)\n", expressionError: "boom \"x\"" })], { matchName: "ADBE Glo2", enabled: false });
const fx = group("Effects", [blur, glow], { matchName: "ADBE Effect Parade" });
const tf = group("Transform", [prop("Position", [960, 540.55555], { isModified: true }), prop("Opacity", 100)]);
const comp = Object.assign(new CompItem(), { id: 1, name: "Main \u0001 é", width: 1920, height: 1080, frameRate: 25, duration: 4, numLayers: 2, motionBlur: true, renderer: "x" });
const text = layer(TextLayer, { name: "Title", index: 1, blendingMode: 77, trackMatteType: 31 }, [
    group("Text", [prop("Source Text", { text: "Hello", font: "Geist", fontSize: 40 }, { propertyValueType: VT.TEXT_DOCUMENT, isModified: true })]), tf]);
const clip = layer(FootageItem, { name: "A001.mov", index: 2, enabled: false, threeDLayer: true, parent: text }, [fx]);
text.trackMatteLayer = clip;
comp.layer = i => [text, clip][i - 1];
const files = {};
class File { constructor(p) { this.fsName = p; this.name = p.split("/").pop(); } open() { return true; } write(s) { fs.writeFileSync(this.fsName, s); } close() {}
    get exists() { return fs.existsSync(this.fsName); } remove() { fs.unlinkSync(this.fsName); }
    rename(n) { const to = this.fsName.replace(/[^/]*$/, n); fs.renameSync(this.fsName, to); return true; } copy(p) { fs.copyFileSync(this.fsName, p); } }
const ctx = { CompItem, FootageItem, SolidSource, TextLayer, ShapeLayer, CameraLayer, LightLayer, File, PropertyType: PT, PropertyValueType: VT,
    BlendingMode: { NORMAL: 1, MULTIPLY: 77 }, TrackMatteType: { ALPHA: 31, LUMA: 32 }, LayerQuality: { DRAFT: 5, WIREFRAME: 6 }, GetSettingsFormat: {},
    app: { version: "26.0", project: { file: new File("/p/My.aep"), bitsPerChannel: 16, numItems: 1, item: () => comp, renderQueue: { numItems: 0 } } },
    PIQ_OUT: outFile, PIQ_SILENT: true };
vm.createContext(ctx);
vm.runInContext("Array.prototype.__x = 0; delete Array.prototype.__x;", ctx);
ctx.__setup = null;
vm.runInContext(fs.readFileSync(script, "utf8"), ctx);
