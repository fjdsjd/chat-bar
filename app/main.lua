local C=require('config')
local out=assert(io.open(C.dir..'/events.jsonl','a'))
local ARRAY={}
function C.array(items) return setmetatable(items or {}, ARRAY) end
local function json(x)
 if type(x)=='table' then 
  local a={}
  if getmetatable(x)==ARRAY then for _,v in ipairs(x) do a[#a+1]=json(v) end return '['..table.concat(a,',')..']' end
  for k,v in pairs(x) do a[#a+1]=json(tostring(k))..':'..json(v) end
  return '{'..table.concat(a,',')..'}'
 end
 if type(x)=='number' or type(x)=='boolean' then return tostring(x) end
 return '"'..tostring(x):gsub('[%z\1-\31\\"]',function(c) return string.format('\\u%04x',c:byte()) end)..'"'
end
local function privatePacket(kind,data)
 local f=io.open(C.dir..'/incoming.pipe','rb')
 if not f then return false end
 local name=f:read('*a')
 f:close()
 local prefix=[[\\.\pipe\ChatBar-]]
 if not name or name:sub(1,#prefix)~=prefix or #name~=#prefix+32 or
    not name:sub(#prefix+1):match('^%x+$') then return false end
 local packet=kind..'\n'..json(data)
 if #packet>16384 then return false end
 local p=io.open(name,'wb')
 if not p then return false end
 local ok,written=pcall(p.write,p,packet)
 local closed=p:close()
 return ok and written and closed
end
function C.emit(kind,data)
 -- Private packets have no file or HUD fallback, even in a developer session.
 if kind=='ai_hand' or kind=='decision' then
  local ok,sent=pcall(privatePacket,kind,data)
  if not ok or not sent then
   out:write(json({kind='native_error',data={site=kind..'_pipe'}})..'\n')
   out:flush()
  end
  return
 end
 if C.hud and (kind=='public' or kind=='native_end' or kind=='native_card' or kind=='native_action_end' or kind=='native_discard'
    or kind=='story' or kind=='story_play' or kind=='story_cancel') then
  -- A decision also carries private cup data. Only forward public events.
  local ok,err=pcall(C.hud.event,kind,data)
  if not ok then C.emit('interface_error',{where='hud_event',detail=tostring(err):sub(1,140)}) end
 end
 out:write(json({kind=kind,data=data or {}})..'\n');out:flush()
end
local function init(name)
 local ok,err=pcall(function()require(name)(C)end)
 if not ok then C.emit('error',{where=name,reason=tostring(err)}) end
 return ok
end
if C.dev then init('probe') end
if C.interface then init('native_volume') end
if C.story then C.story=init('story') end
if C.interface then init('interface') end
if C.native then init('native') end
C.emit('ready',{story=C.story})
