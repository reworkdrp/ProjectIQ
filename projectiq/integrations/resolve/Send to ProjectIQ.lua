-- ProjectIQ: send the project open in DaVinci Resolve to ProjectIQ for analysis.
-- Workspace > Scripts > Send to ProjectIQ. Works in DaVinci Resolve and Resolve Studio (no external scripting or
-- Python needed). Nothing in the project is changed: this only reads it and writes one JSON file for ProjectIQ.
local OUT = [[__PIQ_OUT__]]

local resolve = resolve or (Resolve and Resolve()) or bmd.scriptapp("Resolve")
local ARR = {}
local function arr() return setmetatable({}, ARR) end

local function esc(s)
  s = tostring(s)
  s = s:gsub("\\", "\\\\"):gsub('"', '\\"'):gsub("\n", "\\n"):gsub("\r", "\\r"):gsub("\t", "\\t")
  s = s:gsub("[%z\1-\31]", function(c) return string.format("\\u%04x", c:byte()) end)
  return '"' .. s .. '"'
end

local function enc(v)
  local t = type(v)
  if t == "nil" then return "null"
  elseif t == "boolean" then return tostring(v)
  elseif t == "number" then
    if v ~= v or v == math.huge or v == -math.huge then return "null" end
    if math.floor(v) == v and math.abs(v) < 1e15 then return string.format("%d", v) end
    return string.format("%.10g", v)
  elseif t == "string" then return esc(v)
  elseif t == "table" then
    local parts = {}
    if getmetatable(v) == ARR then
      for i = 1, #v do parts[#parts + 1] = enc(v[i]) end
      return "[" .. table.concat(parts, ",") .. "]"
    end
    for k, x in pairs(v) do parts[#parts + 1] = esc(k) .. ":" .. enc(x) end
    return "{" .. table.concat(parts, ",") .. "}"
  end
  return "null"
end

local function safe(f, ...)
  local ok, r = pcall(f, ...)
  if ok then return r end
  return nil
end

local function exists(path)
  local f = io.open(path, "rb")
  if f then f:close() return true end
  return false
end

local function list(t)
  local out = {}
  if type(t) ~= "table" then return out end
  for _, x in pairs(t) do out[#out + 1] = x end
  return out
end

local pm = resolve and resolve:GetProjectManager()
local proj = pm and pm:GetCurrentProject()
if not proj then
  print("ProjectIQ: no project is open in DaVinci Resolve.")
  return
end

local out = {source = "live", via = "script", file = proj:GetName(), timelines = proj:GetTimelineCount(),
             video_clips = 0, audio_clips = 0, video_tracks = 0, fusion_comps = 0, media_files = arr(),
             codecs = {}, resolutions = {}, missing_media = arr(), timeline_detail = arr(), clips = arr(),
             fusion = arr(), proxies_linked = 0, resolve_version = safe(function() return resolve:GetVersionString() end)}

-- every colour node, Fusion node, transition and cache setting (the same as nodes.py)
local CACHE = {[-1] = "Auto", [0] = "Off", [1] = "On"}
local deep = {trees = arr(), notes = arr()}
local started = os.time()
local skipped, fusion_short, n_trans, no_export = 0, false, 0, {}
local layers = tonumber(safe(function() return proj:GetSetting("nodeStackLayers") end) or 1) or 1
layers = math.max(1, math.min(8, layers))
out.color_nodes = 0

local function A(...)
  local t = arr()
  for _, x in ipairs({...}) do t[#t + 1] = x end
  return t
end
local function put(t, k, v) if v ~= nil and v ~= "" then t[#t + 1] = A(k, v) end end
local function tree(t) deep.trees[#deep.trees + 1] = t end

local function short(v)
  local t = type(v)
  if t == "string" then return #v > 300 and v:sub(1, 297) .. "..." or v end
  if t == "number" or t == "boolean" then return v end
  if t == "table" then
    local p = {}
    for i = 1, 4 do if type(v[i]) == "number" then p[#p + 1] = string.format("%.4g", v[i]) end end
    if #p > 0 then return table.concat(p, ", ") end
  end
  return nil
end

local function graph_of(item, layer)
  local g = safe(function() return item:GetNodeGraph(layer) end)
  if not g and layer == 1 then g = safe(function() return item:GetNodeGraph() end) end
  if not g and layer == 1 and safe(function() return item:GetNumNodes() end) then g = item end
  return g
end

local function colour_nodes(g)
  local nodes = arr()
  for i = 1, tonumber(safe(function() return g:GetNumNodes() end) or 0) or 0 do
    local label = safe(function() return g:GetNodeLabel(i) end)
    local props = arr()
    put(props, "LUT", safe(function() return g:GetLUT(i) end))
    local names = {}
    for _, x in ipairs(list(safe(function() return g:GetToolsInNode(i) end))) do names[#names + 1] = tostring(x) end
    if #names > 0 then put(props, "Tools", table.concat(names, ", ")) end
    put(props, "Node cache", CACHE[safe(function() return g:GetNodeCacheMode(i) end) or 99])
    nodes[#nodes + 1] = {name = (label and label ~= "") and (i .. ". " .. label) or ("Node " .. i),
                         type = "Colour node", props = props}
  end
  return nodes
end

local function fusion_nodes(comp)
  local nodes = arr()
  for _, tool in pairs(safe(function() return comp:GetToolList(false) end) or {}) do
    local a = safe(function() return tool:GetAttrs() end) or {}
    local d = {name = a.TOOLS_Name or a.TOOLS_RegID or "?", type = a.TOOLS_RegID or "Fusion node", props = arr(),
               links = arr()}
    if a.TOOLB_PassThrough then d.off = true end
    if os.time() - started < 240 then
      local n = 0
      for _, inp in pairs(safe(function() return tool:GetInputList() end) or {}) do
        n = n + 1
        if n > 160 then break end
        local ia = safe(function() return inp:GetAttrs() end) or {}
        local name = ia.INPS_Name or ia.INPS_ID
        if name and ia.INPB_Connected then
          local src = safe(function() return inp:GetConnectedOutput():GetTool():GetAttrs().TOOLS_Name end)
          d.links[#d.links + 1] = name .. " ← " .. (src or "animated or linked")
        elseif name and (ia.INPS_DataType == "Number" or ia.INPS_DataType == "Text" or ia.INPS_DataType == "Point"
                         or ia.INPS_DataType == "FuID") then
          put(d.props, name, short(safe(function() return tool:GetInput(ia.INPS_ID) end)))
        end
      end
    else
      fusion_short = true
    end
    nodes[#nodes + 1] = d
  end
  return nodes
end

local function clip_settings(item, mp)
  local props = arr()
  put(props, "Clip enabled", safe(function() return item:GetClipEnabled() end))
  for _, x in ipairs({{"Colour output cache", "GetIsColorOutputCacheEnabled"},
                      {"Fusion output cache", "GetIsFusionOutputCacheEnabled"}}) do
    local v = safe(function() return item[x[2]](item) end)
    if type(v) == "boolean" then v = v and "On" or "Off" elseif v ~= nil then v = CACHE[v] or v end
    put(props, x[1], v)
  end
  put(props, "Grade version", safe(function() return item:GetCurrentVersion().versionName end))
  put(props, "Colour group", safe(function() return item:GetColorGroup():GetName() end))
  for k, v in pairs(safe(function() return item:GetProperty() end) or {}) do put(props, tostring(k), short(v)) end
  for k, v in pairs(mp) do
    local l = tostring(k):lower()
    if l:find("proxy") or l:find("optimi") or l:find("cache") or k == "Video Codec" or k == "Resolution" or k == "FPS" then
      put(props, tostring(k), short(v))
    end
  end
  return props
end

local graded = false         -- the last clip: more than one node, or a node with a tool or LUT
local function read_clip(tlname, track, item, name, mp)
  if os.time() - started > 300 then
    skipped = skipped + 1
    local g = graph_of(item, 1)
    local c = g and tonumber(safe(function() return g:GetNumNodes() end) or 0) or 0
    graded = c > 1
    return c
  end
  local items, n = arr(), 0
  graded = false
  for layer = 1, layers do
    local g = graph_of(item, layer)
    local found = g and colour_nodes(g) or {}
    n = n + #found
    if #found > 1 then graded = true end
    for _, x in ipairs(found) do
      for _, pr in ipairs(x.props) do if pr[1] == "LUT" or pr[1] == "Tools" then graded = true end end
    end
    if layers > 1 and #found > 0 then
      items[#items + 1] = {name = "Node stack layer " .. layer, type = "Layer", items = found}
    else
      for _, x in ipairs(found) do items[#items + 1] = x end
    end
  end
  for k = 1, safe(function() return item:GetFusionCompCount() end) or 0 do
    local comp = safe(function() return item:GetFusionCompByIndex(k) end)
    if comp then
      items[#items + 1] = {name = "Fusion composition " .. k, type = "Fusion", items = fusion_nodes(comp)}
    end
  end
  tree({group = "Clips", name = name or "Clip", sub = tlname .. " · V" .. track, items = items,
        props = clip_settings(item, mp)})
  return n
end

local function unxml(s)
  return (s:gsub("&lt;", "<"):gsub("&gt;", ">"):gsub("&quot;", '"'):gsub("&apos;", "'"):gsub("&amp;", "&"))
end

-- Resolve's own timeline export lists the transitions (there is no call for them)
local function transitions(tl)
  local kind = safe(function() return resolve.EXPORT_FCP_7_XML end)
  if kind == nil then return nil end
  local path = OUT .. ".timeline.xml"
  os.remove(path)
  local none = safe(function() return resolve.EXPORT_NONE end)
  local ok = safe(function() if none ~= nil then return tl:Export(path, kind, none) end return tl:Export(path, kind) end)
  local f = ok and io.open(path, "rb")
  if not f then return nil end
  local xml = f:read("*a")
  f:close()
  os.remove(path)
  local found = arr()
  for block in xml:gmatch("<transitionitem.->(.-)</transitionitem>") do
    local eff = block:match("<effect>(.*)</effect>") or ""
    local st, en = tonumber(block:match("<start>(%-?%d+)</start>")), tonumber(block:match("<end>(%-?%d+)</end>"))
    local props = arr()
    put(props, "Starts at frame", st)
    if st and en then put(props, "Length in frames", en - st) end
    put(props, "Alignment", block:match("<alignment>(.-)</alignment>"))
    found[#found + 1] = {name = unxml(eff:match("<name>(.-)</name>") or "Transition"), type = "Transition", props = props}
  end
  return found
end

local function read_timeline(tl)
  local name = tl:GetName()
  local g = safe(function() return tl:GetNodeGraph() end)
  local nodes = g and colour_nodes(g) or {}
  if #nodes > 0 then tree({group = "Timeline grades", name = name, items = nodes}) end
  local tr = transitions(tl)
  if not tr then no_export[#no_export + 1] = name return nil end
  n_trans = n_trans + #tr
  if #tr > 0 then tree({group = "Transitions", name = name, items = tr}) end
  return #tr
end

local function finish_deep()
  for _, grp in ipairs(list(safe(function() return proj:GetColorGroupsList() end))) do
    local items = arr()
    for _, x in ipairs({{"Before the clip's nodes", "GetPreClipNodeGraph"}, {"After the clip's nodes", "GetPostClipNodeGraph"}}) do
      local g = safe(function() return grp[x[2]](grp) end)
      local found = g and colour_nodes(g) or {}
      if #found > 0 then items[#items + 1] = {name = x[1], type = "Group grade", items = found} end
    end
    tree({group = "Colour groups", name = safe(function() return grp:GetName() end) or "Group", items = items})
  end
  local perf, keys = arr(), {}
  local st = safe(function() return proj:GetSetting() end)
  if type(st) == "table" then
    for k in pairs(st) do
      local l = tostring(k):lower()
      if l:find("cache") or l:find("proxy") or l:find("optimi") or l:find("perf") then keys[#keys + 1] = tostring(k) end
    end
    table.sort(keys)
    for _, k in ipairs(keys) do put(perf, k, short(st[k])) end
  end
  if #perf > 0 then tree({group = "Proxies and cache", name = "Project settings", props = perf, items = arr()}) end
  local N = deep.notes
  if skipped > 0 then N[#N + 1] = "This project is very large: the nodes of the last " .. skipped .. " clips weren't read." end
  if fusion_short then N[#N + 1] = "Some Fusion nodes are listed by name only, because reading every setting took too long." end
  if #no_export > 0 then
    N[#N + 1] = "Resolve didn't export these timelines, so their transitions aren't listed: " .. table.concat(no_export, ", ") .. "."
  end
  if #no_export < out.timelines then out.transitions = n_trans end
  out.deep = deep
end

local seen = {}
local missing_seen = {}
local files_seen = {}
local nfiles = 0

for i = 1, proj:GetTimelineCount() do
  local tl = proj:GetTimelineByIndex(i)
  local vt = tl:GetTrackCount("video") or 0
  local at = tl:GetTrackCount("audio") or 0
  out.video_tracks = out.video_tracks + vt
  local w = safe(function() return tl:GetSetting("timelineResolutionWidth") end)
  local h = safe(function() return tl:GetSetting("timelineResolutionHeight") end)
  local td = {name = tl:GetName(), video_tracks = vt, audio_tracks = at, video_clips = 0, audio_clips = 0,
              fusion_comps = 0, graded_clips = 0, max_nodes = 0,
              fps = safe(function() return tl:GetSetting("timelineFrameRate") end),
              resolution = (w and h) and (tostring(w) .. "x" .. tostring(h)) or nil,
              duration_frames = safe(function() return tl:GetEndFrame() - tl:GetStartFrame() end)}
  for t = 1, vt do
    for _, item in ipairs(list(tl:GetItemListInTrack("video", t))) do
      out.video_clips = out.video_clips + 1
      td.video_clips = td.video_clips + 1
      local nf = safe(function() return item:GetFusionCompCount() end) or 0
      out.fusion_comps = out.fusion_comps + nf
      td.fusion_comps = td.fusion_comps + nf
      local mpi = safe(function() return item:GetMediaPoolItem() end)
      local props = mpi and safe(function() return mpi:GetClipProperty() end) or {}
      local nodes = read_clip(tl:GetName(), t, item, safe(function() return item:GetName() end), props)
      out.color_nodes = out.color_nodes + nodes
      if graded then td.graded_clips = td.graded_clips + 1 end
      if nodes > td.max_nodes then td.max_nodes = nodes end
      local clip = {timeline = tl:GetName(), track = t, name = safe(function() return item:GetName() end),
                    frames = safe(function() return item:GetDuration() end), nodes = nodes, fusion = nf}
      for k = 1, nf do
        local comp = safe(function() return item:GetFusionCompByIndex(k) end)
        local tools, count = {}, 0
        if comp then
          for _, tool in pairs(safe(function() return comp:GetToolList(false) end) or {}) do
            local id = (safe(function() return tool:GetAttrs().TOOLS_RegID end)) or "?"
            tools[id] = (tools[id] or 0) + 1
            count = count + 1
          end
        end
        local f = {timeline = tl:GetName(), clip = clip.name, index = k, tools = tools, tool_count = count}
        out.fusion[#out.fusion + 1] = f
      end
      if mpi then
        local codec = props["Video Codec"] or "?"
        local res = props["Resolution"] or "?"
        out.codecs[codec] = (out.codecs[codec] or 0) + 1
        out.resolutions[res] = (out.resolutions[res] or 0) + 1
        local fp = props["File Path"]
        clip.codec, clip.resolution, clip.fps, clip.path = props["Video Codec"], props["Resolution"], props["FPS"], fp
        clip.proxy, clip.proxy_path = props["Proxy"], props["Proxy Media Path"]
        if props["Proxy Media Path"] and props["Proxy Media Path"] ~= "" then
          out.proxies_linked = out.proxies_linked + 1
        end
        if fp and fp ~= "" then
          out.media_files[#out.media_files + 1] = fp
          if not files_seen[fp] then files_seen[fp] = true; nfiles = nfiles + 1 end
          if seen[fp] == nil then seen[fp] = exists(fp) end
          if not seen[fp] and not missing_seen[fp] then
            missing_seen[fp] = true
            out.missing_media[#out.missing_media + 1] = fp
          end
        end
      end
      if #out.clips < 3000 then out.clips[#out.clips + 1] = clip end
    end
  end
  for t = 1, at do
    local n = #list(tl:GetItemListInTrack("audio", t))
    out.audio_clips = out.audio_clips + n
    td.audio_clips = td.audio_clips + n
  end
  td.transitions = read_timeline(tl)
  out.timeline_detail[#out.timeline_detail + 1] = td
end
out.video_files = nfiles
finish_deep()

-- every file in the Media Pool (all bins) and the project itself as a .drp, so Pack & share can gather everything
out.pool_files = arr()
local pool_seen = {}
local function walk(folder, depth)
  if not folder or depth > 40 then return end
  for _, c in ipairs(list(safe(function() return folder:GetClipList() end))) do
    local fp = safe(function() return c:GetClipProperty("File Path") end)
    if type(fp) == "table" then fp = fp["File Path"] end
    if fp and fp ~= "" and not pool_seen[fp] then
      pool_seen[fp] = true
      out.pool_files[#out.pool_files + 1] = fp
    end
  end
  for _, s in ipairs(list(safe(function() return folder:GetSubFolderList() end))) do walk(s, depth + 1) end
end
walk(safe(function() return proj:GetMediaPool():GetRootFolder() end), 0)
local drp = OUT:gsub("%.json$", ".drp")
os.remove(drp)
safe(function() pm:SaveProject() end)
if safe(function() return pm:ExportProject(proj:GetName(), drp, true) end) and exists(drp) then out.drp = drp end
out.sent_at = os.time()

local tmp = OUT .. ".part"
local f = io.open(tmp, "wb")
if not f then
  print("ProjectIQ: couldn't write " .. OUT)
  return
end
f:write(enc(out))
f:close()
os.remove(OUT)
os.rename(tmp, OUT)
print("ProjectIQ: sent '" .. out.file .. "' — ProjectIQ is analysing it now.")
