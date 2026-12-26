-- Run from the project root with Lua 5.3+. No game, keyboard, clipboard or files for drafts.
local callbacks, delayed, emitted, packets = {}, {}, {}, {}
local focused, attempts, refuse = nil, 0, false
local function widget(t)
 t=t or {}
 t.WidgetStyle={}
 t.visibility=0
 t.enabled=true
 function t:IsValid() return true end
 function t:IsInViewport() return true end
 function t:GetOwningPlayer() return 1 end
 function t:GetClass() return self.class end
 function t:GetChildAt(i) return self[i+1] end
 function t:GetChildrenCount() return #self end
 function t:GetWidgetAtIndex(i) return self[i+1] end
 function t:SetActiveWidgetIndex(i) self.index=i end
 function t:GetActiveWidgetIndex() return self.index end
 function t:AddChild(w)
  table.insert(self,w)
  w.parent=self
  w.slot=widget()
  return w.slot
 end
 t.AddChildToHorizontalBox=t.AddChild
 t.AddChildToVerticalBox=t.AddChild
 t.AddChildToOverlay=t.AddChild
 function t:SetContent(w)
  assert(#self==0,'expected an empty content slot')
  return self:AddChild(w)
 end
 function t:SetPercent(v)
  assert(type(v)=='number' and v>=0 and v<=1,'progress must be normalized')
  self.percent=v
 end
 function t:SetFillColorAndOpacity(v) self.fill=v end
 function t:SetHeightOverride(v) self.height=v end
 function t:SetWidthOverride(v) self.width=v end
 function t:SetHorizontalAlignment(v) self.horizontal=v end
 function t:SetVerticalAlignment(v) self.vertical=v end
 function t:SetPadding(v) self.padding=v end
 function t:SetText(v) self.value=v:ToString() end
 function t:GetText() return {ToString=function()return self.value or '' end} end
 function t:IsPressed() return self.down end
 function t:IsHovered() return self.hovered or false end
 function t:SetIsPassword(v) self.password=v end
 function t:SetIsReadOnly(v) self.readonly=v end
 function t:SetNavigationRuleBase(direction,rule) assert(rule==3) end
 function t:SetVisibility(v) self.visibility=v end
 function t:GetVisibility() return self.visibility end
 function t:SetIsEnabled(v) self.enabled=v end
 function t:GetIsEnabled() return self.enabled end
 function t:SetFocus()
  if self.readonly==nil then focused=self;return end
  attempts=attempts+1
  if not refuse then focused=self end
 end
 function t:HasKeyboardFocus() return focused==self end
 for _,name in ipairs({'SetFont','SetHintText','SetSize','SetJustification','SetTabSelected'}) do
  t[name]=function()end
 end
 return t
end
local function tab()
 return widget{class='tab',SectionButton=widget(),Label=widget(),WidgetTree={RootWidget=widget()}}
end
local function row()
 return widget{class='row',NavButton=widget(),ValueText=widget(),WidgetTree={RootWidget=widget()}}
end
local function window()
 return widget{UINavSectionsPanel=widget{tab(),tab(),tab()},
  UINavSwitcher=widget{widget{widget{row()}},widget(),widget()},
  DescriptionText=widget(),DecideButton=row(),DefaultButton=row(),BackButton=row()}
end
local w=window()
local library={}
function library:Create(owner,class) return class=='tab' and tab() or row() end
function library:SetInputMode_UIOnlyEx(player,e,lock,flush) assert(not flush) end
local dir='fake'
local channel=[[\\.\pipe\ChatBar-]]..string.rep('a',32)
-- A stale AI volume setting from a previous version must have no effect.
local settings='preset=2\nurl2=https://test.invalid/v1\nmodel2=test\nkey2=0\nvolume=11\n'
local function open(path,mode)
 if mode=='rb' then
  local v=path==dir..'/options.txt' and settings or path==dir..'/incoming.pipe' and channel
  if v then return {read=function()return v end,close=function()end} end
  return
 end
 assert(path==channel and mode=='wb','settings may only be sent to the named pipe')
 return {write=function(_,v)table.insert(packets,v);return true end,close=function()end}
end
local ctx={dev=true,dir=dir,emit=function(k,data)
 assert(k~='interface_error' or data.detail=='private settings editor','unexpected interface error')
 table.insert(emitted,{kind=k,data=data})
end}
local env=setmetatable({
 io={open=open},
 require=function(mod)
  if mod=='hud' then return function()return {event=function()end}end end
  assert(mod=='story_text');return {}
 end,
 FText=function(v)return {ToString=function()return v end}end,
 StaticFindObject=function(path)
  if path=='/Script/UMG.Default__WidgetBlueprintLibrary' then return library end
  return path:match('^/Script/UMG%.(%w+)$')
 end,
 StaticConstructObject=function(class)return widget{class=class}end,
 LoopInGameThreadWithDelay=function(ms,fn)callbacks[ms]=fn end,
 ExecuteInGameThreadWithDelay=function(ms,fn)table.insert(delayed,{ms=ms,fn=fn})end
},{__index=_G})
assert(loadfile('app/interface.lua','t',env))()(ctx)
ctx.ui.build(w)
ctx.ui.run('settings','')
local p=ctx.ui.panel()
local function poll() callbacks[5]() end
local function advance(ms)
 local q=delayed
 delayed={}
 for _,job in ipairs(q) do
  if not ms or job.ms<=ms then job.fn()
  else job.ms=job.ms-ms;table.insert(delayed,job) end
 end
end
local function click(row)
 row.NavButton.down=true
 focused=row
 poll()
 row.NavButton.down=false
 poll()
end
local function checkVolume()
 local row=p.rows[6]
 assert(row.value=='语音音量' and row.ValueText.value=='跟随原版')
 assert(not row:GetIsEnabled() and not p.inputs[6] and p.v.volume==nil)
end
local loading=assert(p.loading,'voice progress controls missing')
local right=p.pages:GetWidgetAtIndex(3):GetChildAt(1)
assert(right:GetChildrenCount()==7 and right:GetChildAt(6)==loading.box)
assert(loading.box.class=='SizeBox' and loading.box:GetVisibility()==1)
assert(loading.label.class=='TextBlock' and loading.bar.class=='ProgressBar')
local stack=loading.box:GetChildAt(0)
assert(stack.class=='VerticalBox' and loading.label.parent==stack)
assert(loading.bar.parent.class=='SizeBox' and loading.bar.parent.parent==stack)
assert(loading.box.height==p.rows[13].WidgetTree.RootWidget.height)
assert(loading.bar.parent.height>0 and loading.bar.parent.height<loading.box.height)
checkVolume()
click(p.rows[6]) -- Even an injected navigation press must not edit the row.
assert(not p.dirty and #packets==0)
checkVolume()
click(w.DefaultButton)
checkVolume()
assert(p.v.size=='1' and p.rows[5].ValueText.value=='V2 Pro')
click(p.rows[5])
assert(p.v.size=='2' and p.rows[5].ValueText.value=='V5 Turbo')
click(p.rows[5])
assert(p.v.size=='3' and p.rows[5].ValueText.value=='关闭')
click(p.rows[5])
assert(p.v.size=='1' and p.rows[5].ValueText.value=='V2 Pro')
assert(p.v.preset=='1' and p.v.mic_mode=='1' and not p.rows[10]:GetIsEnabled())
click(p.rows[7])
click(p.rows[13])
assert(p.v.preset=='2' and p.v.mic_mode=='2' and p.rows[10]:GetIsEnabled())
assert(p.rows[13].ValueText.value=='切换模式')
local e=p.inputs[10]
assert(e.password and not e.readonly and not e.SelectAllTextWhenFocused)
local function checkBounds()
 for i=8,10 do
  local frame=p.inputs[i].parent
  assert(frame.class=='SizeBox' and frame.width==0 and frame.height==nil)
  assert(frame:GetVisibility()==4 and frame.parent==p.rows[i].parent)
  assert(frame.slot.horizontal==0 and frame.slot.vertical==2)
  assert(frame.slot.padding.Left==302 and frame.slot.padding.Right==65)
 end
end
checkBounds()
click(p.rows[10])
assert(e:HasKeyboardFocus() and e.visibility==0 and p.rows[10].visibility==3)
-- Stand in for native edits. Polling must not replace any part of the draft.
local draft=string.rep('x',512)..'=Q'
e.value=draft
poll()
checkBounds()
e.value=e.value..'42'
poll()
e.value=e.value:sub(1,-3)
poll()
assert(e.value==draft and attempts==1)
-- Voice loading is asynchronous. It must not commit or refocus a private edit.
local function checkDraft()
 assert(e:HasKeyboardFocus() and e.visibility==0 and attempts==1)
 assert(e.value==draft and p.v.key=='' and #packets==0)
 assert(not loading.label:GetText():ToString():find(draft,1,true))
end
local function progress(model,stage,percent)
 local label=loading.label:GetText():ToString()
 assert(loading.box:GetVisibility()==3)
 assert(label:find(model,1,true) and label:find(stage,1,true))
 if percent then
  assert(label:find(percent..'%',1,true))
  assert(math.abs(loading.bar.percent-percent/100)<1e-6)
 else
  assert(not label:find('%',1,true) and loading.bar.percent==0)
 end
 checkDraft()
end
ctx.ui.run('voice_load','2 58 graph')
progress('V5 Turbo','准备推理加速',58)
for _,bad in ipairs({'','99 33 graph','2 101 graph','2 30 unknown','3 100 ready','4 58 graph'}) do
 ctx.ui.run('voice_load',bad)
 progress('V5 Turbo','准备推理加速',58)
end
ctx.ui.run('voice_load','2 100 ready')
progress('V5 Turbo','语音已就绪',100)
advance(1499)
progress('V5 Turbo','语音已就绪',100)
advance(1)
assert(loading.box:GetVisibility()==1)
checkDraft()
-- A stale ready timer cannot hide the next engine's progress.
ctx.ui.run('voice_load','2 58 graph')
ctx.ui.run('voice_load','2 100 ready')
advance(600)
progress('V5 Turbo','语音已就绪',100)
ctx.ui.run('voice_load','1 12 engine')
progress('V2 Pro','启动语音引擎',12)
advance(900)
progress('V2 Pro','启动语音引擎',12)
ctx.ui.run('voice_load','1 0 failed')
progress('V2 Pro','失败')
ctx.ui.run('voice_load','0 0 off')
assert(loading.box:GetVisibility()==1)
checkDraft()
-- A navigation button takes focus after the click. Wait out the Enter grace
-- period and recover without selecting or deleting the draft.
focused=p.rows[4]
callbacks[45]()
assert(focused==p.rows[4])
advance()
callbacks[45]()
assert(e:HasKeyboardFocus() and e.value==draft and attempts==2)
-- A physical Enter consumed by an IME does not commit. A Slate commit does.
ctx.ui.run('enter','')
advance()
assert(e.visibility==0 and p.v.key=='')
focused=nil
ctx.ui.run('enter','')
assert(e.visibility==1 and e.value=='' and p.v.key==draft)
assert(not p.rows[10].ValueText.value:find(draft,1,true))
click(p.rows[10])
e.value='discard this'
ctx.ui.run('cancel','')
assert(p.v.key==draft and e.value=='')
click(p.rows[10])
e.value=draft..'Z'
click(p.rows[9])
assert(p.v.key==draft..'Z' and e.value=='' and focused==p.inputs[9])
p.inputs[9].value='example-model'
click(w.DecideButton)
assert(#packets==1 and packets[1]:find('key='..draft..'Z\n',1,true))
assert(packets[1]:find('model=example-model\n',1,true))
assert(packets[1]:find('preset=2\n',1,true) and packets[1]:find('mic_mode=2',1,true))
assert(not packets[1]:find('volume=',1,true))
settings=settings:gsub('key2=0','key2=1'):gsub('volume=11','mic_mode=2')
ctx.ui.run('saved','OK')
assert(p.v.key=='' and p.v.stored=='1' and not p.dirty)
checkVolume()
-- The draft is not retained by a hidden widget after a direct Save click.
click(p.rows[10])
e.value=draft
click(w.DecideButton)
assert(#packets==2 and packets[2]:find('key='..draft..'\n',1,true))
assert(e.value=='')
-- Switching endpoint invalidates both the stored credential and any draft.
click(p.rows[8])
p.inputs[8].value='https://another.invalid/v1'
click(p.rows[9])
assert(p.v.key=='' and p.v.clear=='1' and p.v.stored=='0')
ctx.ui.run('saved','OK')
assert(p.v.url=='https://another.invalid/v1' and p.dirty)
ctx.ui.run('cancel','')
-- No queued focus acquisition may interrupt another window or a new edit.
refuse=true
click(p.rows[8])
local n=attempts
ctx.ui.run('blur','')
refuse=false
advance()
callbacks[45]()
assert(attempts==n)
ctx.ui.run('resume','')
assert(attempts==n+1 and p.inputs[8]:HasKeyboardFocus())
ctx.ui.run('cancel','')
click(p.rows[11])
assert(#packets==3 and packets[3]:match('^check\n'))
for _,packet in ipairs(packets) do assert(not packet:find('volume=',1,true)) end
-- A bogus incoming.pipe must never redirect settings into a regular file.
local pipe=channel
channel='not-a-pipe'
click(w.DecideButton)
assert(#packets==3)
-- Simulate a reflected exception containing the draft. No event may echo it.
click(p.rows[10])
e.GetText=function()error(draft)end
click(w.DecideButton)
assert(emitted[#emitted].kind=='interface_error')
for _,event in ipairs(emitted) do
 for _,value in pairs(event.data or {}) do assert(not tostring(value):find(draft,1,true)) end
end

-- Reopen with controller-provided hardware policies. Only an explicit test or
-- save may issue a request, and the UI never submits diagnostic strings.
local function reopen(values)
 channel,settings=pipe,values
 callbacks,delayed,emitted,packets={},{},{},{}
 w=window()
 assert(loadfile('app/interface.lua','t',env))()(ctx)
 ctx.ui.build(w)
 ctx.ui.run('settings','')
 p=ctx.ui.panel()
 assert(not p.dirty and not p.saving and #packets==0)
end
local function description(expected)
 local text=w.DescriptionText.value
 assert(text:find(expected,1,true))
 assert(utf8.len(text) and utf8.len(text)<=33)
end
local function hover(i,expected)
 local b=p.rows[i].NavButton
 b.hovered=true
 poll()
 b.hovered=false
 description(expected)
end
local provider='url2=https://test.invalid/v1\nmodel2=test\nkey2=0\n'
local low='preset=2\ndisabled=1\nsize=1\nmic_mode=2\nhardware=集成显卡 '..string.rep('设备型号',40)..
 '\nlocal_block=本机内存不足\nvoice_block=显存不足\nasr_block=缺少音频组件\n'..provider
reopen(low)
description('集成显卡')
description('AI 未启用')
assert(p.rows[7].value:find('未启用',1,true) and p.rows[7].ValueText.value=='DeepSeek')
assert(p.rows[1].ValueText.value=='待启用' and p.rows[2].ValueText.value=='待启用')
for _,i in ipairs({4,5,12,13})do
 assert(not p.rows[i]:GetIsEnabled() and p.rows[i].ValueText.value=='不可用')
 click(p.rows[i])
 hover(i,i==13 and '缺少音频组件' or '显存不足')
end
assert(p.v.size=='3' and p.v.mic_mode=='2' and not p.dirty)
for _,event in ipairs(emitted)do assert(event.kind~='preview')end
hover(7,'本机内存不足')
for _,expected in ipairs({'3','4','5','2'}) do
 click(p.rows[7])
 assert(p.v.preset==expected)
 for i=8,11 do assert(p.rows[i]:GetIsEnabled()) end
 if expected=='4' then hover(8,'其他电脑') end
end
click(w.DefaultButton)
assert(p.v.preset=='2' and p.v.size=='3' and #packets==0)
click(p.rows[10])
local secret=p.inputs[10]
secret.value='lab-draft'
poll()
assert(secret:HasKeyboardFocus() and #packets==0)
click(w.DecideButton)
assert(#packets==1 and packets[1]:match('^save\n'))
assert(packets[1]:find('preset=2\n') and packets[1]:find('size=3\n') and packets[1]:find('key=lab%-draft\n'))
assert(not packets[1]:find('hardware=') and not packets[1]:find('_block=') and not packets[1]:find('disabled='))
assert(p.rows[7].value:find('未启用',1,true))
settings=low:gsub('disabled=1','disabled=0'):gsub('key2=0','key2=1')
ctx.ui.run('saved','已保存')
assert(p.rows[7].value=='模型服务' and p.rows[1].ValueText.value=='开启')
assert(p.v.key=='' and p.v.stored=='1' and not p.rows[5]:GetIsEnabled())

-- A stale local preference must not defeat local blocking. Voice and microphone
-- have independent gates and remain available on capable devices.
reopen('preset=1\nlocal_block=需要更多内存\nvoice_block=\nasr_block=\n'..provider)
assert(p.v.preset=='2' and p.rows[10]:GetIsEnabled())
for _,i in ipairs({4,5,12,13}) do assert(p.rows[i]:GetIsEnabled()) end
click(p.rows[5])
assert(p.v.size=='2' and #packets==0)
reopen('preset=1\nhardware=NVIDIA GeForce RTX 4060 Laptop GPU\nlocal_block=\nvoice_block=\nasr_block=\ndisabled=0\n')
description('RTX 4060')
hover(7,'可用本机模型')
assert(p.v.preset=='1' and not p.rows[10]:GetIsEnabled())
for _,expected in ipairs({'2','3','4','5','1'}) do
 click(p.rows[7])
 assert(p.v.preset==expected)
end
reopen('preset=1\nasr_block=内存不足\n')
assert(not p.rows[13]:GetIsEnabled() and p.rows[5]:GetIsEnabled() and p.v.preset=='1')
reopen('preset=1\nvoice_block=不支持的显卡\n')
assert(p.rows[13]:GetIsEnabled() and not p.rows[5]:GetIsEnabled() and p.v.size=='3')
reopen('preset=2\nhardware=RTX 4060 · 32GB内存\nlocal_block=物理内存仅 7.8 GB，至少需要 16 GB\n'..
 'voice_block=独显仅有 4 GB 显存，需 6 GB\nasr_block='..string.rep('检测',40)..'，至少需要 8 GB\n')
description('32GB内存')
hover(7,'16GB')
hover(5,'6GB')
hover(13,'8GB')
reopen('preset=2\nlocal_block=NVIDIA 驱动 576.80 过低，需 580 或以上\n')
hover(7,'580 或以上')
print('Settings editor, hardware limits and voice loading state transitions passed.')
