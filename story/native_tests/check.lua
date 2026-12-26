-- Lua-only integration checks, run without a game, server, or filesystem mailbox.
package.path='story/?.lua;'..package.path
local module=assert(loadfile('story/native.lua'))()
local hooks,queue,writes={},{},{}
local function obj(name,fields)
 local o=fields or {}
 function o:IsValid()return not self.dead end
 function o:GetAddress()return self end
 function o:GetFName()return {ToString=function()return name end} end
 function o:GetClass()return self end
 return o
end
local function seat(name)
 local s=obj('status',{AlcoholCurrent=1,AlcoholMax=70})
 local x=obj(name,{DrinkerStatus=s})
 function s:GetOuter()return x end
 function s:SetCurrentAlcohol(n)self.AlcoholCurrent=n end
 function s:SetAlcoholMax(n)self.AlcoholMax=n end
 return x
end
local function box(x)
 return {get=function()return x end,set=function(self,val)x=val end}
end
local function array(list)
 function list:ForEach(f)
  for i,v in ipairs(self)do f(i,box(v))end
 end
 return list
end
local function fire(key,obj,...)
 assert(hooks[key],key)(box(obj),...)
end
local b=obj('director')
local p=obj('progress',{CurrentSkillItems=array({1,1})})
function p:GetHandLimit()return 5 end
function p:GetPlayerLevel()return 6 end
local h=obj('board')
local m=obj('main',{Player=seat('player'),Bartender=seat('ai'),GlassPlacementHandler=h,MainGameDirector=b})
function h:GetDisplayIndex(g)return 2-g.i end
function h:IsSelectedByPlayerAndBartender()
 local ai,player=false,false
 for _,g in ipairs(self.GlassesOnBoard) do
  if g.SelectedBy==m.Player then player=true end
  if g.SelectedBy==m.Bartender then ai=true end
 end
 return ai and player
end
local rack=obj('rack')
function FindFirstOf(n)
 if n=='BCS_PlayerProgressSubsystem' then return p end
 if n=='BP_DrinkBoard_C' then return rack end
 return m
end
function StaticFindObject(n)return obj(n:match('%.([^%.]*)$'))end
function RegisterHook(path,f)
 local key=path:match(':([^:]+)$')
 hooks[key]=f
end
function ExecuteInGameThreadWithDelay(ms,f)queue[#queue+1]=f end
function LoopInGameThreadWithDelay(ms,f) _G.finish=f end
local enabled=true
local function tick() table.remove(queue,1)() end
local last,scene,hand,unpaired
local previews,cardEvents,ends,actionEnds=0,{},0,{}
local public={}
io.open=function(path)
 if path=='here/battle.enabled' then
  if not enabled then return nil end
 elseif not writes[path] then return nil end
 return {read=function()return writes[path]end,close=function()end}
end
local function emit(kind,data)
 if unpaired then assert(kind=='public','a hand must immediately precede its public revision') end
 if kind=='ai_hand' then
  assert(enabled and data.revision and data.round)
  for k in pairs(data)do assert(k=='revision' or k=='round' or k=='cards') end
  for _,card in ipairs(data.cards)do
   assert(math.type(card.id)=='integer' and card.id>=1 and card.id<=10)
   assert(math.type(card.level)=='integer' and card.level>=0 and card.level<=4)
   for k in pairs(card)do assert(k=='id' or k=='level') end
  end
  unpaired=data
 end
 if kind=='decision' then
  last=data
  assert(scene and scene~=last and (scene.turn=='ai' or data.task=='discard') and scene.revision==last.revision)
  assert(last.enabled and last.ai.hand_count==last.ai.count)
 end
 if kind=='native_card' then
  assert(not data.cup and not data.strength and not data.drink_id and not data.target)
  cardEvents[#cardEvents+1]=data
 end
 if kind=='native_end' then ends=ends+1 end
 if kind=='native_action_end' then actionEnds[#actionEnds+1]=data end
 if kind=='public' then
  if data.enabled and not data.winner and data.phase~='over' then
   assert(unpaired and data.revision==unpaired.revision and data.round==unpaired.round)
   assert(#unpaired.cards==data.ai.hand_count)
  else
   assert(not unpaired,'private hand during observer mode or after a win')
  end
  hand,unpaired=unpaired,nil
  scene=data
  public[#public+1]=data
  assert(not data.cups and not data.actions and (#data.bottles==0 or #data.bottles==3))
  assert(data.player.hand_count==#p.CurrentSkillItems and not data.player.cards)
  assert(data.enabled==enabled and data.ai.hand_count==data.ai.count)
  assert(enabled or data.ai.hand_count==nil)
  for _,d in ipairs(data.bottles)do
   assert(d.strength and not d.drink_id and not d.id and not d.cup and not d.display_index)
  end
  if data.phase=='bottle' then
   previews=previews+1
  end
 end
 if kind=='native_error' then error(data.error) end
end
module({array=function(x)return x end,dir='here',dev=true,emit=emit})
local function answer(s)
 writes['here/decision-'..last.id..'.txt']=s
 tick()
end
local function new()
 local outer=obj('state',{NextStateAbilityClass=obj('GA_MainGameState_PlayDrinkToBoard_C')})
 fire('TransitionToNextState',outer)
 h.GlassesOnBoard=array({})
 local old=previews
 local function rackOf(a,b,c)
  rack['Drink Options']=array({obj('a',{Alcohol=a}),obj('b',{Alcohol=b}),obj('c',{Alcohol=c})})
  return box(rack['Drink Options'])
 end
 -- Show initial rack, then a different one on reroll while an old delayed
 -- callback is still queued. The second update uses only the BP fallback.
 fire('SetupDrinkDeck',m)
 fire('GetSortedDrinks',m,rackOf(5,1,5))
 assert(previews==old+1 and scene.bottles[1].strength==1 and scene.bottles[2].strength==5)
 fire('SetupDrinkDeck',m)
 rackOf(5,1,1)
 tick()
 assert(previews==old+1)
 tick()
 assert(previews==old+2 and scene.bottles[2].strength==1 and scene.bottles[3].strength==5)
 fire('GetSortedDrinks',m,rackOf(1,1,5))
 assert(previews==old+2)
 for i,x in ipairs({1,5,1})do
  local d=obj('d'..i,{DrinkID=x*10,Alcohol=x})
  local g=obj('g'..i,{i=i,DrinkData=d,bIsKnownToBartender=true,bIsKnownToPlayer=true,bIsOpenedToPlayer=true})
  h.GlassesOnBoard[i]=g
  if i==1 then fire('AddGlassToBoard',m,box(d)) end
 end
 outer.NextStateAbilityClass=obj('GA_MainGameState_ShuffleDrinksOnBoard_C')
 fire('TransitionToNextState',outer)
 assert(scene.phase=='card' and not scene.bottles[1].drink_id and scene.bottles[2].strength==1)
 fire('GetSortedDrinks',m,rackOf(5,5,5))
 assert(scene.phase=='card' and previews==old+2)
 outer.NextStateAbilityClass=obj('GA_MainGameState_SelectGlassPlayer_C')
 fire('TransitionToNextState',outer)
 return outer.NextStateAbilityClass:GetFName():ToString()
end
local function begin()
 local a=obj('GA_Fam_SelectGlass_C')
 function a:Select(g)self.picked=g;g.SelectedBy=m.Bartender end
 function a:K2_EndAbility()self.done=true end
 function a:OnFinish_7256BA67498F20B43B33E483222479BB()self.resumed=true end
 local delay=box(.5)
 fire('WaitDelay',nil,box(a),delay)
 if delay:get()~=.5 then tick() end
 return a,delay:get()
end
local function drink(player,ai)
 for _,pair in ipairs({{m.Player,player},{m.Bartender,ai}}) do
  local s=pair[1].DrinkerStatus
  local v=pair[2]
  s.AlcoholCurrent=s.AlcoholCurrent+v
  fire('Drink',s,box(array({obj('consumed',{Alcohol=v})})))
 end
end
assert(new()=='GA_MainGameState_SelectGlassPlayer_C')
assert(scene.ai.hand_count==2 and scene.player.hand_count==2)
local initial=hand
assert(initial.cards[1].id==1 and initial.cards[1].level==1)
assert(initial.cards[2].id==3 and initial.cards[2].level==0)
p.CurrentSkillItems=array({99})
finish()
assert(scene.refresh and scene.player.hand_count==1)
assert(hand~=initial and initial.revision<hand.revision)
local pubCount=#public
finish()
assert(#public==pubCount)
p.CurrentSkillItems=array({})
finish()
assert(scene.player.hand_count==0)
h.GlassesOnBoard[2].SelectedBy=m.Player
local a=begin()
assert(last.phase=='card' and last.first=='player')
assert(#last.bottles==3 and last.bottles[1].strength==1 and last.bottles[2].strength==1 and last.bottles[3].strength==5)
for _,c in ipairs(last.cups)do assert(not c.known and not c.strength and not c.drink_id)end
assert(last.actions[1].id=='card1:1' and last.actions[2].id=='card1:3' and last.actions[3].id=='pass')
answer('card1:1')
assert(#cardEvents==1 and cardEvents[1].card=='DA_SkillItemV2_0001' and cardEvents[1].hand_count==1)
assert(#hand.cards==1 and hand.cards[1].id==3 and hand.cards[1].level==0)
assert(#initial.cards==2 and initial.cards[1].id==1)
assert(scene.ai.hand_count==1 and last.ai.hand_count==1 and last.player.hand_count==0)
assert(last.phase=='pick' and last.cups[1].known and last.cups[1].strength==1 and not last.cups[3].strength)
answer('cup1')
assert(a.done and a.picked.i==1)
assert(actionEnds[1].reason=='selected')
drink(5,5)
assert(new()=='GA_MainGameState_SelectGlassBartender_C')
a=begin()
assert(last.first=='ai' and last.round==2 and not last.cups[1].known)
assert(hand.cards[1].id==3 and hand.cards[1].level==1)
answer('card1')
assert(#cardEvents==2 and cardEvents[2].card=='DA_SkillItemV2_0003' and cardEvents[2].hand_count==1)
assert(m.Bartender.DrinkerStatus.AlcoholMax==67)
assert(#hand.cards==1 and hand.cards[1].level==0)
answer('cup3')
assert(a.done and a.picked.i==3)
h.GlassesOnBoard[1].SelectedBy=m.Player
a=begin()
assert(a.done and not a.picked)
drink(1,5)
assert(new()=='GA_MainGameState_SelectGlassBartender_C')
a=begin()
answer('unauthorized_action')
assert(a.resumed and not a.done)
assert(#cardEvents==2 and actionEnds[#actionEnds].reason=='invalid response')
drink(5,1)
assert(new()=='GA_MainGameState_SelectGlassPlayer_C')
a=begin()
enabled=false
tick()
assert(a.resumed and not a.picked)
assert(actionEnds[#actionEnds].reason=='disabled')
local d=select(2,begin())
assert(d==.5 and not scene.enabled and scene.ai.hand_count==nil)
assert(not hand)
finish()
-- The native game remains in charge in observer mode, including first turn.
local oldDecision=last
assert(new()=='GA_MainGameState_SelectGlassPlayer_C')
assert(scene.enabled==false and scene.ai.hand_count==nil and scene.player.hand_count==0)
d=select(2,begin())
assert(d==.5 and last==oldDecision and scene.turn=='ai' and #cardEvents==2)
-- The next world can reuse the very same Unreal object name.
m.MainGameDirector=obj('director')
finish()
assert(ends==1)
fire('SetupDrinkDeck',m)
assert(#queue==0) -- CustomDeck is preparatory only.
-- Alternate difficulty / challenge-style fixtures. No hard-coded map from
-- IDs to degrees; preserve an extreme runtime value, negatives and duplicates.
local function showRack(a,b,c)
 rack['Spawned Drinks']=array({})
 for i,v in ipairs({a,b,c})do
  rack['Spawned Drinks'][i]=obj('bottle'..i,{DrinkData=obj('data',{Alcohol=v,DrinkID=10})})
 end
end
local play=obj('GA_MainGameState_PlayDrinkToBoard_C')
fire('GiveAbilityAndActivateOnceOnDirector',nil,nil,box(play))
showRack(99,-3,9)
finish()
assert(scene.phase=='bottle' and scene.bottles[1].strength==-3 and scene.bottles[3].strength==99)
showRack(9,9,5)
finish()
assert(scene.bottles[1].strength==5 and scene.bottles[2].strength==9 and scene.bottles[3].strength==9)
local previous=scene
showRack(1,1,1)
rack['Spawned Drinks'][1].bHidden=true
finish()
assert(scene==previous)
local outer=obj('state',{NextStateAbilityClass=obj('GA_MainGameState_ShuffleDrinksOnBoard_C')})
for i,x in ipairs({9,9,5})do h.GlassesOnBoard[i].DrinkData.Alcohol=x;h.GlassesOnBoard[i].SelectedBy=nil end
fire('TransitionToNextState',outer)
assert(scene.phase=='card' and scene.bottles[1].strength==5)
-- A player-side modifier after confirmation must not change the public trio.
h.GlassesOnBoard[2].DrinkData.Alcohol=45
enabled=true
finish()
assert(scene.enabled and scene.refresh and scene.bottles[3].strength==9)
a=begin()
assert(last.bottles[3].strength==9 and last.phase=='card')
answer('pass')
assert(#cardEvents==2 and last.phase=='pick')
for _,c in ipairs(last.cups)do assert(not c.known and not c.strength and not c.drink_id)end
-- An interrupted selection must never survive a scene transition.
m.bIsEventScene=true
tick()
assert(ends==2 and actionEnds[#actionEnds].reason=='stale' and not a.picked)
m.bIsEventScene=false
assert(new()=='GA_MainGameState_SelectGlassPlayer_C')
fire('GiveAbilityAndActivateOnceWithEventData',nil,nil,box(obj('GA_MainGameState_BustPlayer_C')))
assert(ends==3 and scene.winner=='ai')
assert(not hand)
finish()
assert(ends==3)
-- A full hand must keep the incoming card as a candidate, not lose it on draw.
function p:GetHandLimit()return 2 end
function m:MakeDuplicatedDrinkDataAsset(d)
 return obj(d:GetFName():ToString(),{DrinkID=d.DrinkID,Alcohol=d.Alcohol,bIgnorePerGlassAlcoholEffects=d.bIgnorePerGlassAlcoholEffects})
end
new()
local savedRandom=math.random
math.random=function()return 3 end -- the next card is a blessing
new()
math.random=savedRandom
assert(scene.ai.hand_count==3 and last.task=='discard' and #last.actions==3 and last.capacity==2)
local excess=hand
assert(#excess.cards==3 and excess.cards[1].id==1 and excess.cards[2].id==3 and excess.cards[3].id==4)
assert(not last.cups and last.actions[3].card=='DA_SkillItemV2_0004')
assert(last.actions[2].card=='DA_SkillItemV2_0003')
writes['here/decision-'..last.id..'.txt']='discard2'
finish()
assert(scene.ai.hand_count==2 and scene.refresh and not scene.actions and not scene.task)
assert(#hand.cards==2 and hand.cards[1].id==1 and hand.cards[2].id==4)
assert(excess.revision<hand.revision and excess.cards[2].id==3)
local water=obj('water',{DrinkID=30,Alcohol=-3,bIgnorePerGlassAlcoholEffects=true})
local g=h.GlassesOnBoard[1]
g.DrinkData=water;g.EffectToDrink={Multiplier=1}
function g:UpdateText()self.updated=true end
g['Update Text']=g.UpdateText
m.Bartender.DrinkerStatus.AlcoholCurrent=10
a=begin()
assert(last.phase=='card')
assert(hand.cards[2].id==4 and hand.cards[2].level==1)
answer('card2:1')
assert(#hand.cards==1 and hand.cards[1].id==1)
assert(last.phase=='pick' and g.DrinkData~=water and g.DrinkData.Alcohol==-3)
assert(not g.DrinkData.bIgnorePerGlassAlcoholEffects and water.bIgnorePerGlassAlcoholEffects)
assert(g.DrinkData.Alcohol*g.EffectToDrink.Multiplier==-6)
assert(scene.bottles[1].strength==1 and not last.cups[1].known and scene.ai.hand_count==1)
answer('cup1')
assert(a.done)
local other=h.GlassesOnBoard[2]
other.DrinkData=water;other.EffectToDrink={Multiplier=1}
fire('GetAbilityLevel',obj('GA_SkillEffect_SelectGlass_MultiplyAlcohol_C',{['As BP Glass']=other}))
assert(other.DrinkData~=water and not other.DrinkData.bIgnorePerGlassAlcoholEffects and water.bIgnorePerGlassAlcoholEffects)
assert(other.EffectToDrink.Multiplier==1)
local original=other.DrinkData
other.EffectToDrink.Multiplier=3
fire('Select',other)
assert(other.DrinkData==original and other.EffectToDrink.Multiplier==3)
-- Duplicates are separate private slots, with ranks based on current alcohol.
m.Bartender.DrinkerStatus.AlcoholCurrent=40
math.random=function()return 1 end
new()
math.random=savedRandom
assert(#hand.cards==2 and hand.cards[1].id==1 and hand.cards[2].id==1)
assert(hand.cards[1].level==4 and hand.cards[2].level==4 and hand.cards[1]~=hand.cards[2])
-- A retained HUD reference cannot acquire private decision fields later.
assert(not unpaired)
for _,view in ipairs(public)do
 assert(not view.cups and not view.actions and not view.id and not view.cards and not view.ai_hand)
 for _,seat in ipairs({view.player,view.ai})do
  for k in pairs(seat)do assert(k=='hand_count' or k=='count' or k=='drunk' or k=='limit') end
 end
end

-- Exercise the real private packet router in a sandbox with only in-memory
-- sinks. Neither a successful nor a failed write may expose the hand.
local function routerTest(dev)
 local channel=[[\\.\pipe\ChatBar-]]..string.rep('a',32)
 local journal,packets,hud={},{},{}
 local function noop()return true end
 local cfg={dir='here',dev=dev,hud={event=function(k)hud[#hud+1]=k end}}
 local stage,unexpected
 local function open(path,mode)
  if path=='here/events.jsonl' then
   return {write=function(_,s)journal[#journal+1]=s end,flush=noop}
  elseif path=='here/incoming.pipe' then
   if stage=='missing' then return nil end
   return {read=function()return stage=='redirect' and 'here/events.jsonl' or channel end,close=noop}
  elseif path==channel and mode=='wb' then
   if stage=='unavailable' then return nil end
   return {write=function(_,s)
    if stage=='write' then error('private failure '..s) end
    packets[#packets+1]=s
    return true
   end,close=function()return stage~='close' end}
  end
  unexpected=path
 end
 local env=setmetatable({io={open=open},require=function(name)
  if name=='config' then return cfg end
  assert(dev and name=='probe')
  return noop
 end},{__index=_G})
 assert(loadfile('app/main.lua','t',env))()
 assert(#journal==1 and journal[1]:find('ready',1,true))
 local private={revision=99103,round=1,cards=cfg.array({{id=10,level=0},{id=10,level=4}})}
 cfg.emit('ai_hand',private)
 cfg.emit('decision',{id=99103,actions=cfg.array({{id='discard2'}})})
 assert(#packets==2 and packets[1]:match('^ai_hand\n{') and packets[2]:match('^decision\n{'))
 assert(packets[1]:find('"cards":[{',1,true) and packets[1]:find('"level":0',1,true))
 assert(packets[1]:find('"level":4',1,true) and select(2,packets[1]:gsub('"id":10',''))==2)
 cfg.emit('ai_hand',{revision=99104,round=1,cards=cfg.array({})})
 assert(packets[3]:find('"cards":[]',1,true))
 assert(#journal==1 and #hud==0)
 for _,failure in ipairs({'missing','unavailable','redirect','write','close'})do
  stage=failure
  for _,kind in ipairs({'ai_hand','decision'})do
   local n=#journal
   cfg.emit(kind,private)
   assert(#journal==n+1 and journal[n+1]:find('native_error',1,true))
   assert(journal[n+1]:find(kind..'_pipe',1,true))
  end
 end
 assert(not unexpected and #hud==0)
 local log=table.concat(journal)
 for _,secret in ipairs({'99103','99104','"cards"','"level"','discard2','private failure'})do
  assert(not log:find(secret,1,true))
 end
 cfg.emit('public',{round=2})
 assert(#hud==1 and hud[1]=='public' and journal[#journal]:find('public',1,true))
end
routerTest(false)
routerTest(true)
print('native ok: private hand order, duplicates, levels, discard, pipe isolation, public/observer, reroll, card events, first turn, fallback, teardown')

