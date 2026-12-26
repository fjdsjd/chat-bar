-- Standalone Lua 5.4+ regression suite. No process or save access.
-- Simulate UE callbacks and the launcher's atomic files entirely in memory.
local I=require('story_index')
local T=require('story_text')
local key,protected='BAR_F_NEXTBATTLE_PHASE000_000','EVE_000_030'
local function find(k,allow)
 for path,binding in pairs(I.commands) do
  if binding[1]==k and binding[2]==allow then return path end
 end
 error('Missing case '..k)
end
local all,eligible=0,0
for path,binding in pairs(I.commands) do
 local src,nested=path:match('^([^:]+):(.+)$')
 assert(binding==T.resolve(I,src,nested))
 assert(I.keys[binding[1]][2]~='')
 if path:find('/EventScript/Event/',1,true) then assert(not binding[2]) end
 if binding[2] then eligible=eligible+1 end
 all=all+1
end
assert(all==909 and eligible==656)
local nested=0
for path,subAsset in pairs(I.routes) do
 local source,relative=path:match('^([^:]+):(.+)$')
 for candidate,binding in pairs(I.commands) do
  local target,child=candidate:match('^([^:]+):(.+)$')
  if subAsset==target then
   assert(T.resolve(I,source,relative..'.'..child)==binding)
   nested=nested+1
  end
 end
end
assert(nested>0)
for n=1,128 do
 local input=string.rep('酒',n)
 local s=T.wrap(input)
 assert(s)
 for part in s:gmatch('[^\n]+') do assert(utf8.len(part)<=22) end
 if n<=44 then assert(s:gsub('\n','')==input) end
end
assert(not T.wrap('') and not T.wrap('\x80') and not T.wrap('\0') and not T.wrap('🙂'))
assert(T.wrap('よし。')=='よし。')

local hooks,events,files,now,serial,poll={},{},{['/session/story.enabled']=''},1,0,nil
local function object(name)
 return {
  IsValid=function()return true end,
  GetFullName=function()return 'Object '..name end,
  IsA=function()return true end,
 }
end
local function box(o)
 return {get=function()return o end,set=function(_,v)o=v end}
end
local function last(kind)
 for i=#events,1,-1 do if events[i].kind==kind then return events[i].data end end
end
local script,ds=object('/script'),object('/dialogue')
function script:GetCurrentCommand()return self.command end
function script:GetSourceAsset()return self.source end
function script:IsFastForward()return self.fast end
function FindAllOf(n)
 if n=='CBS_ScriptInstance' then return {script} end
 if n=='BCS_DialogueSubsystem' then return {ds} end
 error(n)
end
function RegisterHook(name,callback)hooks[name:match(':([^:]+)$')]=callback end
function ExecuteInGameThread(f)f()end
function LoopInGameThreadWithDelay(_,f)poll=f end
function StaticFindObject()
 local lib=object('lib')
 function lib:StringTableIdAndKeyFromText()return false end
 function lib:K2_PauseTimerHandle(w)w.paused=true end
 function lib:K2_UnPauseTimerHandle(w)w.paused=false end
 return lib
end
function FText(s)return s end
local function widget(name)
 local w=object(name)
 w.WidgetSwitcher_0={SetActiveWidgetIndex=function()end}
 w.TextBlock_1Line={SetText=function(_,value)w.render=value end}
 function w:OnChangedCurrentDialogueText_Event(value)
  self.render=value
  self.paused=false
  hooks.OnChangedCurrentDialogueText_Event(box(self))
 end
 return w
end
local widgets={widget('/one'),widget('/two')}
local oldOpen,oldTime=io.open,os.time
io.open=function(name)
 if files[name] then return {close=function()end,read=function()return files[name]end} end
end
os.time=function()return now end
local C={dir='/session',emit=function(k,d)
 assert(k~='story_error',d.error)
 events[#events+1]={kind=k,data=d}
end}
require('story')(C)
local function request(k,allow,wrong)
 serial=serial+1
 local path=find(k,allow)
 local src,relative=path:match('^([^:]+):(.+)$')
 script.source=object(src)
 local cmd=object('/script.'..relative)
 cmd.WaitTimeAfterFinishTextAnimation=0
 cmd.MaxWaitSeconds=30
 local sound=object('audio')
 function sound:SetPaused(v)self.paused=v end
 function sound:Stop()self.stopped=true end
 sound.Sound=object(wrong and '/other.sound' or '/Game/Bacchus/Audio/Voice/'..k..'.'..k)
 script.command=cmd
 cmd.VoiceComponent=sound
 ds.CurrentDialogueVoice=sound
 ds.DialogueRequestId=serial
 ds.CurrentDialogueRequest={Text='本机显示'}
 ds.CurrentDialogueText='本机显示'
 for _,w in ipairs(widgets) do
  hooks.HandleDialogueRequest(box(w),box({RequestID=serial,Text='本机显示'}))
 end
 for _,w in ipairs(widgets) do w:OnChangedCurrentDialogueText_Event(ds.CurrentDialogueText) end
 return sound
end
local function send(id,value)
 files['/session/story-'..id..'.txt']=value
 poll()
end
local audio=request(protected,false)
assert(not audio.paused and not last('story'))
assert(last('context').original==I.keys[protected][2])
audio=request(key,false)
assert(not audio.paused and not last('story'))
audio=request(key,true,true)
assert(not audio.paused and not last('story'))
audio=request(key,true)
assert(audio.paused and last('story').id==1 and last('story').key==key)
for _,w in ipairs(widgets) do assert(w.paused and w.render=='… … …') end
send(1,'新台词。\n3')
assert(last('story_play').id==1 and ds.CurrentDialogueText=='新台词。' and audio.stopped)
for _,w in ipairs(widgets) do assert(not w.paused and w.render=='新台词。') end
audio=request(key,true)
send(2,'')
assert(last('story_cancel').reason=='empty' and not audio.paused and not audio.stopped)
assert(ds.CurrentDialogueText=='本机显示')
audio=request(key,true)
now=now+16
poll()
assert(last('story_cancel').reason=='timeout' and not audio.paused and ds.CurrentDialogueText=='本机显示')
audio=request(key,true)
ds.DialogueRequestId=999
ds.CurrentDialogueText='另外一句'
send(4,'迟到回复')
assert(last('story_cancel').reason=='stale' and audio.stopped and ds.CurrentDialogueText=='另外一句')
audio=request(key,true)
hooks.SetFastForward({},box(true))
assert(last('story_cancel').reason=='skip' and audio.stopped)
audio=request(key,true)
files['/session/story.enabled']=nil
poll()
assert(last('story_cancel').reason=='disabled' and not audio.paused)
audio=request(key,true)
assert(not audio.paused and last('story').id==6)
files['/session/story.enabled']=''
audio=request(key,true)
hooks.HandleDialogueVisibleChanged(box(widgets[1]),box(false))
send(7,'迟到的语音。')
assert(last('story_cancel').reason=='hidden' and audio.stopped and last('story_play').id==1)
for _,w in ipairs(widgets) do assert(not w.paused) end
audio=request(key,true)
send(8,'こんにちは。')
assert(last('story_play').id==8)
ds.bDialogueVisible=false
poll()
assert(last('story_cancel').id==8 and last('story_cancel').reason=='hidden')
io.open,os.time=oldOpen,oldTime
print(('OK. %d bound commands, %d eligible, %d direct subscript references, callback/rollback cases passed.'):format(all,eligible,nested))
