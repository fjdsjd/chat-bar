-- Chat Bar dialogue adapter for the original UE 5.8 game.
-- Every engine operation runs on the game thread. No requests leave the Lua VM
-- except the small records sent to the launcher's per-session event stream.
local index=require('story_index')
local text=require('story_text')
local WIDGET='/Game/Bacchus/Art/UI/MainGame/WB_MainGame_DialogueText.WB_MainGame_DialogueText_C'
local NATIVE='/Script/Bacchus.BCS_DialogueTextWidget:'
local CHANGED='OnChangedCurrentDialogueText_Event'
local STANDBY='… … …'

local function valid(o)
 local ok,v=pcall(function()return o:IsValid()end)
 return ok and v
end
local function unbox(o)
 local ok,v=pcall(function()return o:get()end)
 if ok then return v end
 return o
end
local function stringOf(o)
 if type(o)=='string' then return o end
 local ok,v=pcall(function()return o:ToString()end)
 if ok then return v end
 return ''
end
local function path(o)
 return valid(o) and o:GetFullName():match('^[^ ]+ (.+)$') or ''
end
local function display(s)
 return FText((s:gsub('\r\n','\n'):gsub('\n','\r\n')))
end
local function enabled(dir)
 local f=io.open(dir..'/story.enabled','rb')
 if not f then return false end
 f:close()
 return true
end
local function exactKey(ftext)
 local tableId,key={},{}
 local lib=StaticFindObject('/Script/Engine.Default__KismetTextLibrary')
 if valid(lib) and lib:StringTableIdAndKeyFromText(ftext,tableId,key) then
  local k=stringOf(key.OutKey)
  if index.keys[k] and index.keys[k][1]==stringOf(tableId.OutTableId) then return k end
 end
end
local function identify(ftext)
 local key=exactKey(ftext)
 local selected
 for _,script in ipairs(FindAllOf('CBS_ScriptInstance') or {}) do
  local cmd=script:GetCurrentCommand()
  if valid(cmd) then
   local ip,cp=path(script),path(cmd)
   if cp:sub(1,#ip+1)==ip..'.' then
    local binding=text.resolve(index,path(script:GetSourceAsset()),cp:sub(#ip+2))
    local k=binding and binding[1]
    if k and (not key or key==k) then
     if selected then return key,nil,nil end
     selected={key=k,script=script,cmd=cmd,allow=binding[2]}
    end
   end
  end
 end
 if selected then return selected.key,selected.script,selected.cmd,selected.allow end
 return key,nil,nil
end
local function subsystem(id)
 for _,ds in ipairs(FindAllOf('BCS_DialogueSubsystem') or {}) do
  if ds.DialogueRequestId==id then return ds end
 end
end
local function current(p)
 if not valid(p.ds) or p.ds.DialogueRequestId~=p.request then return false end
 for _,w in pairs(p.widgets) do if valid(w) then return true end end
 return false
end

return function(C)
 local active,last,serial,ready=nil,nil,0,false
 local function report(site,e)
  C.emit('story_error',{site=site,error=tostring(e)})
 end
 local function guard(site,f,...)
  local ok,v=pcall(f,...)
  if not ok then report(site,v) end
  return ok
 end
 local function trace(tag,p)
  if C.dev then C.emit('story_trace',{tag=tag,id=p and p.id,key=p and p.key}) end
 end
 local function adjust(p,seconds)
  local cmd=p.cmd
  if not valid(cmd) then return end
  if seconds then
   cmd.WaitTimeAfterFinishTextAnimation=math.max(p.wait,seconds)
   if p.maximum>0 then cmd.MaxWaitSeconds=math.max(p.maximum,seconds+20) end
  else
   cmd.WaitTimeAfterFinishTextAnimation=p.wait
   cmd.MaxWaitSeconds=p.maximum
  end
 end
 local function holdVoice(p)
  if p.audio or not p.waiting or not current(p) then return end
  local function pause(component)
   if not valid(component) or not component:IsA('/Script/Engine.AudioComponent') then return false end
   local sound=path(component.Sound)
   if sound~='/Game/Bacchus/Audio/Voice/'..p.key..'.'..p.key then return false end
   component:SetPaused(true)
   p.audio=component
   trace('voice_paused',p)
   return true
  end
  if valid(p.cmd) and pause(p.cmd.VoiceComponent) then return end
  pause(p.ds.CurrentDialogueVoice)
 end
 local function release(p,original)
  if valid(p.audio) then
   if original then p.audio:SetPaused(false) else p.audio:Stop() end
  end
 end
 local function resumeTimers(p)
  local k=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
  for _,w in pairs(p.widgets) do
   if valid(w) then k:K2_UnPauseTimerHandle(w,w['Update Text Timer']) end
  end
 end
 local function retire(reason)
  local p=active
  if not p then return end
  active=nil
  if p.waiting and current(p) and (reason=='hidden' or reason=='skip') then
   -- No delayed speech should start on a hidden widget. Let the native
   -- animation finish so a subsequent scene has no stranded wait timer.
   guard('release_timer',resumeTimers,p)
  end
  p.waiting=false
  guard('retire_voice',release,p,false)
  guard('retire_timing',adjust,p)
  C.emit('story_cancel',{id=p.id,reason=reason})
 end
 local function setBuffer(p,value)
  p.ds.CurrentDialogueText=display(value)
  p.ds.CurrentDialogueRequest.Text=display(value)
 end
 local function reveal(p,value)
  setBuffer(p,value)
  -- This Blueprint event clears its own timers, splits CRLF, resets its text
  -- buffers, and restarts the native typewriter with the game's speed setting.
  for _,w in pairs(p.widgets) do
   if valid(w) then w:OnChangedCurrentDialogueText_Event(display(value)) end
  end
 end
 local function rollback(p,reason)
  if p~=active then return end
  active=nil
  p.waiting=false
  guard('restore_timing',adjust,p)
  if current(p) then
   if not guard('restore_text',reveal,p,p.original) then
    guard('resume_timer',resumeTimers,p)
   end
   guard('restore_voice',release,p,true)
  else
   guard('abandon_voice',release,p,false)
  end
  C.emit('story_cancel',{id=p.id,reason=reason})
  C.emit('context',{key=p.key,original=index.keys[p.key][2]})
 end
 local function resolve(p,value,seconds)
  if not current(p) then retire('stale');return end
  p.waiting=false
  local duration=seconds or (utf8.len(value) or 0)*0.19
  adjust(p,math.min(10,math.max(1.25,duration)))
  reveal(p,value)
  if p~=active then return end
  release(p,false)
  p.audio=nil
  C.emit('story_play',{id=p.id,key=p.key})
  trace('applied',p)
 end
 local function poll(p)
  if not current(p) then retire('stale');return end
  if not enabled(C.dir) then rollback(p,'disabled');return end
  local f=io.open(p.file,'rb')
  if f then
   local raw=f:read(560) or ''
   f:close()
   local first,seconds=raw:match('^([^\r\n]*)[\r\n]*([.%d]*)')
   local line=text.wrap(first)
   if not line then rollback(p,'empty');return end
   resolve(p,line,tonumber(seconds))
  elseif os.time()>=p.deadline then
   rollback(p,'timeout')
  end
 end
 local function request(ctx,param)
  local widget,req=ctx:get(),unbox(param)
  local ds=subsystem(req.RequestID)
  local token=path(ds)..'|'..tostring(req.RequestID)
  -- Multiple dialogue widgets subscribe to one request in the search scene.
  if last==token then
   if active and widget:IsA(WIDGET) then active.widgets[path(widget)]=widget end
   return
  end
  last=token
  retire('new_request')
  local original=stringOf(req.Text)
  if original=='' then return end
  local key,script,cmd,allow=identify(req.Text)
  local row=key and index.keys[key]
  if not row then trace('unmatched');return end
  if not ready or not allow or not enabled(C.dir) or not valid(ds)
    or not valid(script) or script:IsFastForward() or not valid(cmd)
    or not cmd:IsA('/Script/Bacchus.BCS_ChobiCommand_Dialogue')
    or not widget:IsA(WIDGET) then
   C.emit('context',{key=key,original=row[2]})
   return
  end
  local id=serial+1
  local p={id=id,key=key,widgets={[path(widget)]=widget},ds=ds,cmd=cmd,request=req.RequestID,
           original=original,wait=cmd.WaitTimeAfterFinishTextAnimation,
           maximum=cmd.MaxWaitSeconds,file=C.dir..'/story-'..id..'.txt',
           deadline=os.time()+14,waiting=true}
  active=p
  holdVoice(p)
  if not p.audio then
   active=nil
   trace('native_audio_unresolved',p)
   C.emit('context',{key=key,original=row[2]})
   return
  end
  serial=id
  adjust(p,14)
  req.Text=display(STANDBY)
  param:set({Text=display(STANDBY),RequestID=req.RequestID,Speaker=req.Speaker,
    Style=req.Style,TextSpeed=req.TextSpeed,bIgnoreUserTextSpeed=req.bIgnoreUserTextSpeed})
  setBuffer(p,STANDBY)
  C.emit('story',{key=key,original=row[2],id=p.id,table_id=row[1]})
 end

 RegisterHook(NATIVE..'HandleDialogueRequest',function(ctx,param)
  if not guard('request',request,ctx,param) and active then rollback(active,'request_error') end
 end)
 RegisterHook(NATIVE..'HandleDialogueVisibleChanged',function(ctx,b)
  if active and unbox(b)==false and active.widgets[path(ctx:get())] then retire('hidden') end
 end)
 RegisterHook('/Script/ChobiScript.CBS_ScriptInstance:SetFastForward',function(_,b)
  if unbox(b) then retire('skip') end
 end)
 LoopInGameThreadWithDelay(40,function()
  local p=active
  if not p then return end
  if not current(p) then retire('stale');return end
  if p.ds.bDialogueVisible==false then retire('hidden');return end
  if p.waiting and not guard('poll',poll,p) then rollback(p,'poll_error') end
 end)
 ExecuteInGameThread(function()
  guard('setup',function()
   if not valid(StaticFindObject(WIDGET)) then LoadAsset(WIDGET) end
   RegisterHook(WIDGET..':'..CHANGED,function(ctx)
    local p=active
    if not p or not p.waiting then return end
    local w=ctx:get()
    if not p.widgets[path(w)] then return end
    guard('pause_reveal',function()
     local k=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
     k:K2_PauseTimerHandle(w,w['Update Text Timer'])
     w['Goal String']=STANDBY
     w['Goal Text']=display(STANDBY)
     w['Goal String Line0']=STANDBY
     w['Goal String Line1']=''
     w['Current String Count']=0
     w.Use2Line=false
     w.WidgetSwitcher_0:SetActiveWidgetIndex(0)
     w.TextBlock_1Line:SetText(display(STANDBY))
     trace('reveal_paused',p)
    end)
   end)
   ready=true
   trace('ready')
  end)
 end)
end
