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
      local nodes = safe(function() return item:GetNumNodes() end) or 0
      if nodes > 1 then td.graded_clips = td.graded_clips + 1 end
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
      local mpi = safe(function() return item:GetMediaPoolItem() end)
      if mpi then
        local props = safe(function() return mpi:GetClipProperty() end) or {}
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
  out.timeline_detail[#out.timeline_detail + 1] = td
end
out.video_files = nfiles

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
