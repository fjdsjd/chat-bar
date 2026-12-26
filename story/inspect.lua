-- Development only, loaded via the private session's probe runner.
-- Captures identifiers and timing, never dialogue or credentials.
local emit=...
local function valid(o) local ok,v=pcall(function() return o:IsValid() end);return ok and v end
local function describe(o)
 if not valid(o) then return 'none' end
 local result=o:GetFullName()
 if o:IsA('/Script/Engine.AudioComponent') then
  result=result..' playing='..tostring(o:IsPlaying())..' wave='..describe(o.Sound)
 end
 return result
end
local function snapshot(tag,widget,id)
 local info={tag=tag,id=id,widget=describe(widget)}
 for _,ds in ipairs(FindAllOf('BCS_DialogueSubsystem') or {}) do
  if ds.DialogueRequestId==id then info.ds=describe(ds.CurrentDialogueVoice) end
 end
 for _,i in ipairs(FindAllOf('CBS_ScriptInstance') or {})do
  local cmd=i:GetCurrentCommand()
  if valid(cmd) and cmd:IsA('/Script/Bacchus.BCS_ChobiCommand_Dialogue') then
   info.cmd=describe(cmd)
   info.src=describe(i:GetSourceAsset())
   info.voice=describe(cmd.VoiceComponent)
   info.auto=cmd.Auto
   info.max=cmd.MaxWaitSeconds
   info.wait=cmd.WaitTimeAfterFinishTextAnimation
  end
 end
 if valid(widget) then
  local v=widget['Goal String']
  info.goal=type(v)=='string' and #v or v:ToString():len()
  info.visible=widget.IsShow
 end
 emit('inspect',info)
end
local function checked(...)
 local ok,err=pcall(snapshot,...)
 if not ok then emit('inspect_error',{error=tostring(err)}) end
end
RegisterHook('/Script/Bacchus.BCS_DialogueTextWidget:HandleDialogueRequest',function(ctx,p)
 local w=ctx:get()
 local id=p:get().RequestID
 checked('before',w,id)
 for _,ms in ipairs({1,30,550}) do
  ExecuteInGameThreadWithDelay(ms,function() checked('after'..ms,w,id) end)
 end
end)
