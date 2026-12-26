-- Run from the project root under Lua 5.3+. No live game, desktop or file IPC.
local now,delayed,loops,events,packets=0,{},{},{},{}
local focused,failTick
local function noop()end
local function widget(t)
 t=t or {}
 t.WidgetStyle={}
 function t:IsValid()return not self.destroyed end
 function t:IsVisible()return not self.hidden end
 function t:IsInViewport()return not self.removed end
 function t:IsA(name)return name=='/Script/UMG.CanvasPanel' end
 function t:GetFullName()return self.name end
 function t:AddChildToCanvas()return widget()end
 function t:SetFocus()focused=self end
 t.SetKeyboardFocus=t.SetFocus
 function t:HasKeyboardFocus()return focused==self end
 function t:SetText(value)self.value=value:ToString()end
 function t:GetText()return {ToString=function()return self.value end}end
 function t:RemoveFromParent()self.removed=true end
 for _,name in ipairs({'SetFont','SetHintText','SetJustification','SetIsPassword','SetNavigationRuleBase',
  'SetWidthOverride','SetHeightOverride','SetBrushColor','SetPadding','SetVerticalAlignment',
  'SetHorizontalAlignment','SetContent','SetAnchors','SetAlignment','SetSize','SetPosition','SetZOrder'})do
  t[name]=noop
 end
 return t
end
local pc=widget{name='Original player'}
local main=widget{WidgetTree={RootWidget=widget()}}
function main:GetOwningPlayer()return pc end
local button=widget{name='Button /Engine/Transient.Bottle'}
local function navigation(owner)
 local nav=widget{select=true,writes=0}
 function nav:GetOwner()return owner end
 function nav:AllowsSelectInput()assert(self:IsValid());return self.select end
 function nav:SetAllowSelectInput(value)
  assert(self:IsValid())
  self.select=value
  self.writes=self.writes+1
 end
 return nav
end
local nav,other=navigation(pc),navigation(widget{name='Another player'})
local channel=[[\\.\pipe\ChatBar-]]..string.rep('b',32)
local classes={WB_MainGame_C={main},UINavPCComponent={other,nav},UINavButtonBase={button},
 WB_SharedDialogue_C={widget{WB_MainGame_DialogueText=widget{TextBlock_1Line=widget()}}}}
local env=setmetatable({
 io={open=function(name,mode)
  if mode=='rb' then
   if name=='fake/incoming.pipe' then return {read=function()return channel end,close=noop}end
   return
  end
  assert(name==channel and mode=='wb')
  return {write=function(_,v)table.insert(packets,v);return true end,close=noop}
 end},
 require=function(name)
  if name=='hud' then return function()return {stop=noop,event=noop}end end
  assert(name=='story_text')
  return {}
 end,
 FText=function(v)return {ToString=function()return v end}end,
 StaticFindObject=function()return {SetFocusToGameViewport=noop}end,
 StaticConstructObject=widget,
 FindAllOf=function(name)
  if failTick and name=='WB_Setting_C' then error('mock tick failure')end
  return classes[name] or {}
 end,
 LoopInGameThreadWithDelay=function(ms,fn)loops[ms]=fn end,
 ExecuteInGameThreadWithDelay=function(ms,fn)table.insert(delayed,{time=now+ms,fn=fn})end,
},{__index=_G})
local function advance(ms)
 local endTime=now+ms
 while true do
  table.sort(delayed,function(a,b)return a.time<b.time end)
  if #delayed==0 or delayed[1].time>endTime then break end
  local timer=table.remove(delayed,1)
  now=timer.time
  timer.fn()
 end
 now=endTime
end
local ctx={dev=true,dir='fake',emit=function(k,v)
 if k=='interface_error' then assert(failTick and v.where=='tick') end
 events[k]=(events[k] or 0)+1
end}
local init=assert(loadfile('app/interface.lua','t',env))()
init(ctx)
local function open()
 focused=button
 ctx.ui.run('text','')
 advance(66)
 local chat=assert(ctx.ui.chat())
 assert(chat.e:HasKeyboardFocus() and chat.focused and not chat.e.SelectAllTextWhenFocused)
 assert(not nav.select and other.select and other.writes==0)
 return chat
end
local function tick()return loops[45]()end
local chat=open()
chat.e.value='继续吗？'
-- A hovered game action loses its keyboard target again after the IME grace period.
focused=button
tick()
advance(124)
tick()
assert(focused==button and not nav.select and #packets==0)
advance(2)
tick()
assert(chat.e:HasKeyboardFocus() and chat.e.value=='继续吗？')
-- Return consumed by the IME keeps the editor. A real commit closes exactly once.
ctx.ui.run('enter','')
tick()
advance(100)
assert(ctx.ui.chat()==chat and #packets==0)
focused=nil
tick()
ctx.ui.run('enter','')
ctx.ui.run('enter','')
assert(ctx.ui.chat()==nil and packets[1]=='chat\n继续吗？' and events.sent==1)
assert(not nav.select and focused~=button)
advance(150)
assert(nav.select and focused==button)
-- A physical Return can also arrive first. Rapid reopen owns the lock exclusively.
chat=open()
chat.e.value='第二条'
ctx.ui.run('enter','')
focused=nil
tick()
assert(packets[2]=='chat\n第二条' and events.sent==2)
chat=open()
advance(160)
assert(not nav.select and chat.e:HasKeyboardFocus())
ctx.ui.run('blur','')
focused=nil
tick()
assert(focused==nil)
advance(220)
tick()
assert(chat.e:HasKeyboardFocus())
ctx.ui.run('cancel','')
advance(150)
assert(nav.select and #packets==2)
-- Never unlock a game action that was disabled before text entry.
nav.select=false
local previous=nav.writes
open()
ctx.ui.run('cancel','')
advance(150)
assert(not nav.select and nav.writes==previous)
nav.select=true
open()
main.hidden=true
tick()
assert(nav.select and not ctx.ui.chat())
main.hidden=false
open()
nav.destroyed=true
tick()
assert(not ctx.ui.chat())
advance(150)
nav.destroyed=false
nav.select=true
open()
ctx.ui.stop()
assert(nav.select and not ctx.ui.chat())
init(ctx)
open()
failTick=true
assert(tick() and nav.select and not ctx.ui.chat())
assert(other.writes==0)
print('Chat keyboard focus and navigation cleanup passed.')
