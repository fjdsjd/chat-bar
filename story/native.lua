-- Original BCS state machine, build 27430232. Unreal owns the cups, all
-- animations, player actions, scores and save data. Files are session-local.
local BAC='/Script/Bacchus.BCS_'
local BP='/Game/Bacchus/Gameplay/MainGame/State/'
local FINISH='OnFinish_7256BA67498F20B43B33E483222479BB'
local function valid(o)
 local ok,b=pcall(function() return o:IsValid() end)
 return ok and b
end
local function name(o)
 return valid(o) and o:GetFName():ToString() or ''
end
local function kind(o)
 return valid(o) and name(o:GetClass()) or ''
end
local function nextFirst(first,amount)
 local p,a=amount.player or 0,amount.ai or 0
 if p==a then return first=='ai' and 'player' or 'ai' end
 return p>a and 'player' or 'ai'
end
local function status(d,count)
 local s=d.DrinkerStatus
 return {drunk=s.AlcoholCurrent,limit=s.AlcoholMax,count=count,hand_count=count}
end
local function progress() return FindFirstOf('BCS_PlayerProgressSubsystem') end
local function current() return FindFirstOf('BCS_MainGameSubsystem') end
local function cardLevel(p,drunk,id)
 -- Corresponds to RankRequiredAlcohol in the DA_SkillItemV2 assets.
 local threshold=({[1]=1,[3]=2,[4]=10,[10]=2})[id]
 if not threshold or drunk<threshold then return 0 end
 return math.min(4,math.max(p:GetPlayerLevel(),1),1+math.floor((drunk-threshold)/12))
end
local function draw(b,id)
 b.hand[#b.hand+1]=id
end
-- The original water asset opts out of per-glass modifiers. Opt in only
-- this specific cup, never mutate the shared asset or apply a factor twice.
local function enableWater(m,g)
 if not valid(g) then return false end
 local d=g.DrinkData
 if not valid(d) then return false end
 if not d.bIgnorePerGlassAlcoholEffects then return true end
 if d.DrinkID~=30 then return false end
 local copy=m:MakeDuplicatedDrinkDataAsset(d)
 if not valid(copy) or copy:GetAddress()==d:GetAddress() then return false end
 copy.bIgnorePerGlassAlcoholEffects=false
 g.DrinkData=copy
 return true
end
local function effective(g)
 local d=g.DrinkData
 local factor=g.EffectToDrink and g.EffectToDrink.Multiplier or 1
 if d.bIgnorePerGlassAlcoholEffects then factor=1 end
 local n=math.modf(d.Alcohol*factor)
 return math.max(-99,math.min(99,n))
end
local function cups(m)
 local h=m.GlassPlacementHandler
 local board={}
 h.GlassesOnBoard:ForEach(function(_,v)
  local g=v:get()
  if valid(g) then
   -- The coordinate axis runs right to left. The physical array is shuffled.
   local i=2-h:GetDisplayIndex(g)
   if i>=1 and i<=3 and not board[i] then board[i]=g end
  end
 end)
 return board
end
-- BP_DrinkBoard.Show calls GetSortedDrinks on the three public options.
-- Canonicalize a copy; never sort or modify the game's own arrays.
local function trio(list)
 if #list~=3 then return end
 for _,x in ipairs(list) do if type(x.strength)~='number' then return end end
 table.sort(list,function(x,y)return x.strength<y.strength end)
 return list
end
local function publicDrinks(items)
 if not items or #items~=3 then return end
 local list={}
 items:ForEach(function(_,v)
  local d=v:get()
  if valid(d) then list[#list+1]={strength=d.Alcohol} end
 end)
 return trio(list)
end
local function displayed(r,visible)
 if not valid(r.board) then r.board=FindFirstOf('BP_DrinkBoard_C') end
 local board=r.board
 if not valid(board) then return end
 if visible then
  -- Show spawns three BP_Drink actors from Drink Options. Hide sets
  -- bHidden on the actors, but leaves the previous options in the rack.
  local spawned=board['Spawned Drinks']
  if not spawned or #spawned~=3 then return end
  local list={}
  spawned:ForEach(function(_,v)
   local item=v:get()
   if valid(item) and not item.bHidden and valid(item.DrinkData) then
    list[#list+1]={strength=item.DrinkData.Alcohol}
   end
  end)
  return trio(list)
 end
 return publicDrinks(board['Drink Options'])
end
local function offer(b,m,late)
 local r=b.round
 if r.frozen then return true end
 local list={}
 -- Read the whole table only BEFORE skills can change a hidden glass.
 -- The frozen offer must never be reconstructed from post-skill values.
 if not late and valid(m.GlassPlacementHandler) then
  m.GlassPlacementHandler.GlassesOnBoard:ForEach(function(_,v)
   local g=v:get()
   if not valid(g) then return end
   local d=g.DrinkData
   if valid(d) then list[#list+1]={strength=d.Alcohol} end
  end)
 end
 local accepted=trio(list) or r.preview or trio(r.added) or (r.showing and displayed(r))
 if not accepted then return false end
 r.bottles=accepted
 r.frozen=true
 return true
end
local function open(g) return valid(g) and not valid(g.SelectedBy) end
local function reveal(r,g) r.seen[name(g)]=true end
local function snapshot(b,slots)
 local result={}
 for i=1,3 do
  local g=slots[i]
  local c={id=i,taken=not open(g)}
  -- bIsKnownToBartender and bIsKnownToPlayer are both true on freshly
  -- shuffled, face-down BP_Glass objects. Neither is an information grant.
  if not c.taken and b.round.seen[name(g)] then
   local d=g.DrinkData
   if valid(d) then c.known=true;c.drink_id=d.DrinkID;c.strength=effective(g) end
  end
  result[i]=c
 end
 return result
end
local function actions(b,m,slots,phase)
 local options={}
 local function add(a) options[#options+1]=a end
 if phase=='pick' then
  for i=1,3 do
   if open(slots[i]) then add({id='cup'..i,kind='drink',cup=i}) end
  end
 else
  local s=m.Bartender.DrinkerStatus
  local p=progress()
  for slot,id in ipairs(b.hand) do
   local level=cardLevel(p,s.AlcoholCurrent,id)
   local function card(i)
    local code='card'..slot..(i and ':'..i or '')
    add({id=code,kind='card',card=string.format('DA_SkillItemV2_%04d',id),level=level,cup=i})
   end
   if level>0 then
    if id==1 or id==4 then
     for i=1,3 do
      local g=slots[i]
      if open(g) and (id==4 or not b.round.seen[name(g)]) then card(i) end
     end
    elseif id==3 and s.AlcoholMax>({3,2,1,1})[level] or id==10 and #b.hand>1 then card() end
   end
  end
  if #options>0 then add({id='pass',kind='pass'}) end
 end
 return options
end
local function playCard(b,m,slots,a,carry)
 local slot=tonumber(a.id:match('^card(%d+)'))
 local id=b.hand[slot]
 local s=m.Bartender.DrinkerStatus
 local level=a.level
 if id==1 then
  reveal(b.round,slots[a.cup])
  if math.random(100)<=({0,30,60,90})[level] then
   local others={}
   for i=1,3 do
    local g=slots[i]
    if open(g) and not b.round.seen[name(g)] then others[#others+1]=g end
   end
   if #others>0 then reveal(b.round,others[math.random(#others)]) end
  end
 elseif id==3 then
  if not carry.cool(progress(),m,({3,2,1,1})[level]) then return false end
  s:SetCurrentAlcohol(math.max(0,s.AlcoholCurrent-(level==4 and 10 or 8)),true)
 elseif id==4 then
  local g=slots[a.cup]
  if not enableWater(m,g) then return false end
  -- Same multiplier consumed by BP_Glass.Update Text and the drinking phase.
  g.EffectToDrink.Multiplier=g.EffectToDrink.Multiplier*(level+1)
  if g.bIsOpenedToPlayer then g['Update Text'](g) end
 elseif id==10 then
  for i in ipairs(b.hand) do b.hand[i]=({1,3,4,10})[math.random(4)] end
 else return false end
 table.remove(b.hand,slot)
 if id==10 and math.random(100)<=({0,25,50,100})[level] then draw(b,1) end
 return true
end

return function(C)
 local battle,pending,serial,revision=nil,nil,0,0
 local carry=require('native_limit')()
 local function on()
  local f=io.open(C.dir..'/battle.enabled','rb')
  if not f then return false end
  f:close()
  return true
 end
 local function trace(event,fields)
  if C.dev then
   local t=fields or {}
   t.event=event
   C.emit('native_trace',t)
  end
 end
 local function report(site,err) C.emit('native_error',{site=site,error=tostring(err)}) end
 local function hook(path,f)
  RegisterHook(path,function(ctx,...)
   local ok,err=pcall(f,ctx:get(),...)
   if not ok then report(path,err) end
  end)
 end
 local function same(b,m)
  return b and b==battle and valid(m) and not m.bIsEventScene and valid(m.MainGameDirector)
    and b.director==m.MainGameDirector:GetAddress()
 end
 -- Player blessing sets its multiplier during the original cutscene.
 -- Prepare the individual water instance before the native calculation.
 hook('/Script/GameplayAbilities.GameplayAbility:GetAbilityLevel',function(a)
  if not battle or kind(a)~='GA_SkillEffect_SelectGlass_MultiplyAlcohol_C' then return end
  local m=current()
  if same(battle,m) and on() then enableWater(m,a['As BP Glass']) end
 end)
 -- A selection is the last safe opportunity if a different animation was used.
 hook(BAC..'Glass:Select',function(g)
  if not battle or not valid(g) or not g.EffectToDrink or g.EffectToDrink.Multiplier<=1 then return end
  local m=current()
  if same(battle,m) and on() then enableWater(m,g) end
 end)
 -- The game's rank dictionary uses 0..3. Scope the level bonus to synchronous
 -- hand rendering and effect resolution, including nested calls. The original
 -- unlock table is restored before the native call returns to gameplay.
 local depth,shadow=0,nil
 local function enter()
  depth=depth+1
  if depth>1 or not battle or not on() then return end
  local p=progress()
  if not valid(p) then return end
  local rank=math.min(3,math.max(0,p:GetPlayerLevel()-1))
  local map=p.SkillItemRanks
  local old,seen={},{}
  shadow={p=p,old=old,extra={}}
  map:ForEach(function(k,v)
   local id=k:get()
   if id>=1 and id<=10 then
    seen[id]=true
    if v:get()<rank then old[id]=v:get();v:set(rank) end
   end
  end)
  if rank>0 then
   for id=1,10 do
    if not seen[id] then
     shadow.extra[#shadow.extra+1]=id
     map:Add(id,rank)
    end
   end
  end
 end
 local function leave()
  depth=math.max(0,depth-1)
  if depth~=0 or not shadow then return end
  local restore=shadow
  shadow=nil
  local map=restore.p.SkillItemRanks
  map:ForEach(function(k,v)
   local value=restore.old[k:get()]
   if value~=nil then v:set(value) end
  end)
  for _,id in ipairs(restore.extra) do map:Remove(id) end
 end
 for _,key in ipairs({'MainGameStateAbility:ShowHandCards','SkillItemDataAsset:ActiveSkills',
                       'SkillDataFunctionLibrary:GetEffectiveTrickRank'}) do
  RegisterHook(BAC..key,function()
   local ok,err=pcall(enter)
   if not ok then report('rank.before',err) end
  end,function()
   local ok,err=pcall(leave)
   if not ok then report('rank.after',err) end
  end)
 end
 local function actionEnd(q,reason)
  if pending~=q then return end
  pending=nil
  if q.id then C.emit('native_action_end',{round=q.b.no,id=q.id,reason=reason}) end
 end
 local function finish()
  if not battle then return end
  if pending then actionEnd(pending,'end') end
  battle=nil
  C.emit('native_end',{})
 end
 local function project(b,m,p,who,phase,winner)
  local enabled=on()
  local remaining=#p.CurrentSkillItems
  local ai=enabled and #b.hand or nil
  revision=revision+1
  local r=b.round
  r.view={who=who,phase=phase,count=remaining,ai=ai,enabled=enabled}
  return {round=b.no,revision=revision,turn=who,phase=phase,first=b.first,winner=winner,enabled=enabled,
          player=status(m.Player,remaining),ai=status(m.Bartender,ai),
          bottles=C.array(#b.round.bottles==3 and b.round.bottles or {})}
 end
 -- Discarding is independent of the player's turn. A reroll may update the
 -- public rack while the AI considers its hand. Neither can change its slots.
 local function beginDiscard(b,view)
  if b.discard or not view.enabled or view.winner or #b.hand<=b.limit then return end
  serial=serial+1
  local q={id=serial,deadline=os.time()+6,domain={},file=C.dir..'/decision-'..serial..'.txt'}
  local opts={}
  for i,id in ipairs(b.hand) do
   local code='discard'..i
   q.domain[code]={index=i,id=id}
   opts[i]={id=code,kind='discard',card=string.format('DA_SkillItemV2_%04d',id)}
  end
  b.discard=q
  local event={id=q.id,task='discard',capacity=b.limit,actions=C.array(opts)}
  for k,v in pairs(view) do event[k]=v end
  C.emit('native_discard',{round=b.no,stage='choosing',excess=#b.hand-b.limit})
  C.emit('decision',event)
 end
 local function publish(b,m,who,phase,winner,refresh)
  local p=progress()
  local view=project(b,m,p,who,phase,winner)
  view.refresh=refresh
  if view.enabled and not winner and phase~='over' then
   -- Preserve each slot, including duplicates and cards below their threshold.
   -- Never attach this snapshot to a public table, even temporarily.
   local cards={}
   for slot,id in ipairs(b.hand) do
    cards[slot]={id=id,level=cardLevel(p,view.ai.drunk,id)}
   end
   C.emit('ai_hand',{revision=view.revision,round=b.no,cards=C.array(cards)})
  end
  C.emit('public',view)
  beginDiscard(b,view)
  return view
 end
 local function pollDiscard(b,m)
  local q=b.discard
  if not q then return end
  if not on() then b.discard=nil;return end
  local f=io.open(q.file,'rb')
  if not f and os.time()<q.deadline then return end
  local code=f and (f:read('*l') or ''):match('^(discard%d+)%s*$')
  if f then f:close() end
  local choice=q.domain[code]
  local slot=choice and choice.id==b.hand[choice.index] and choice.index
  local ai=slot~=nil
  if not slot then
   -- Local timeout policy. Prefer losing duplicates or an unusable card.
   local score,seen=nil,{}
   for _,id in ipairs(b.hand) do seen[id]=(seen[id] or 0)+1 end
   for i,id in ipairs(b.hand) do
    local value=({[1]=5,[3]=3,[4]=4,[10]=2})[id] or 0
    if seen[id]>1 then value=value-6 end
    if cardLevel(progress(),m.Bartender.DrinkerStatus.AlcoholCurrent,id)==0 then value=value-2 end
    if score==nil or value<score then slot,score=i,value end
   end
  end
  b.discard=nil
  if slot and #b.hand>b.limit then table.remove(b.hand,slot) end
  C.emit('native_discard',{round=b.no,stage='done',hand_count=#b.hand})
  trace('discard',{round=b.no,remaining=#b.hand,model=ai})
  local v=b.round.view
  publish(b,m,v.who,v.phase,nil,true)
 end
 local function newRound(m)
  if not valid(m) or not valid(m.MainGameDirector) or m.bIsEventScene then return end
  local p=progress()
  if not valid(p) or not valid(m.Player) or not valid(m.Bartender) then return end
  if pending then actionEnd(pending,'round') end
  if not same(battle,m) then
   finish()
   battle={director=m.MainGameDirector:GetAddress(),no=0,first='player',limit=math.max(2,p:GetHandLimit()),hand={}}
   if on() then carry.start(p,m) end
   draw(battle,1)
   draw(battle,3)
  else
   battle.first=on() and nextFirst(battle.first,battle.round.amount) or 'player'
   if on() then draw(battle,({1,3,4,10})[math.random(4)]) end
  end
  local b=battle
  b.limit=math.max(1,p:GetHandLimit())
  b.no=b.no+1
  b.round={amount={},seen={},bottles={},added={},previewTicket=0}
  trace('round',{number=b.no,first=b.first,level=p:GetPlayerLevel(),capacity=b.limit})
 end
 local function ensure(m)
  if not same(battle,m) then newRound(m) end
  if same(battle,m) then return battle end
 end
 local function preview(b,m,list)
  local r=b.round
  if not list or r.frozen then return end
  local sig=table.concat({list[1].strength,list[2].strength,list[3].strength},'/')
  r.showing=true
  r.preview,r.bottles=list,list
  if r.signature==sig and r.shownTicket==r.previewTicket then return end
  r.shownTicket=r.previewTicket
  r.signature=sig
  publish(b,m,'player','bottle')
 end
 hook(BAC..'MainGameSubsystem:GetSortedDrinks',function(m,drinks)
  local b=ensure(m)
  if not b or b.round.frozen then return end
  preview(b,m,publicDrinks(drinks:get()))
 end)
 hook(BAC..'MainGameSubsystem:SetupDrinkDeck',function(m)
  -- CustomDeck also calls this before the first offer. Its unrevealed
  -- deck must not create a round or be exported as the public preview.
  local b=battle
  if not same(b,m) or b.round.frozen then return end
  local r=b.round
  r.showing=true
  r.added,r.preview,r.bottles={},nil,{}
  r.previewTicket=r.previewTicket+1
  local ticket=r.previewTicket
  -- The BP has assigned Drink Options by the next frame, both at first
  -- presentation and on a reroll. Ignore callbacks from previous offers.
  ExecuteInGameThreadWithDelay(60,function()
   if not same(b,m) or b.round~=r or ticket~=r.previewTicket or r.frozen or r.shownTicket==ticket then return end
   local ok,err=pcall(function() preview(b,m,displayed(r)) end)
   if not ok then report('preview',err) end
  end)
 end)
 local function active(q,m)
  return same(q.b,m) and q.round==q.b.round and valid(q.ability)
 end
 local function release(q,m,why)
  actionEnd(q,why)
  if not active(q,m) then return end
  trace('resume',{reason=why,id=q.id})
  if m.GlassPlacementHandler:IsSelectedByPlayerAndBartender() then
   q.ability:K2_EndAbility()
  else
   -- Replay the blueprint's own delayed branch. K2_EndAbility cancels
   -- the original latent task, including when nothing could be selected.
   q.ability[FINISH](q.ability)
  end
 end
 local function request(q,m,phase)
  local slots=cups(m)
  local opts=actions(q.b,m,slots,phase)
  if #opts==0 then
   if phase=='card' then return request(q,m,'pick') end
   return release(q,m,'no actions')
  end
  local b=q.b
  offer(b,m,true)
  local view=publish(b,m,'ai',phase)
  if not view.enabled then return release(q,m,'disabled') end
  -- A native HUD can keep a reference to view. Never append a private
  -- decision payload to a table already given to a public receiver.
  local event={}
  for k,v in pairs(view) do event[k]=v end
  serial=serial+1
  q.id,q.phase,q.untilTime=serial,phase,os.time()+14
  q.file=C.dir..'/decision-'..serial..'.txt'
  q.domain={}
  for _,a in ipairs(opts) do q.domain[a.id]=true end
  event.id=serial
  event.actions=C.array(opts)
  event.cups=C.array(snapshot(b,slots))
  C.emit('decision',event)
 end
 local function consume(q,m,choice)
  if not q.domain[choice] then return release(q,m,'invalid response') end
  local slots=cups(m)
  local action
  for _,a in ipairs(actions(q.b,m,slots,q.phase)) do
   if a.id==choice then action=a;break end
  end
  if not action then return release(q,m,'stale action') end
  if q.phase=='card' then
   if action.kind=='card' and playCard(q.b,m,slots,action,carry) then
    C.emit('native_card',{round=q.b.no,card=action.card,level=action.level,hand_count=#q.b.hand})
    trace('card',{card=action.card,level=action.level,round=q.b.no})
   end
   return request(q,m,'pick')
  end
  local g=slots[action.cup]
  q.ability:Select(g)
  actionEnd(q,'selected')
  q.ability:K2_EndAbility()
  trace('selected',{round=q.b.no,id=q.id,cup=action.cup,confirmed=name(g.SelectedBy)==name(m.Bartender)})
 end
 local function poll(q)
  if pending~=q then return end
  local m=current()
  if not active(q,m) then
   actionEnd(q,'stale')
   if battle==q.b and not same(q.b,m) then finish() end
   return
  end
  if not on() then return release(q,m,'disabled') end
  if q.b.discard then return end
  if not q.id then request(q,m,'card')
  else
   local file=io.open(q.file,'rb')
   if file then
    local choice=file:read('*l') or ''
    file:close()
    consume(q,m,choice:match('^([%w:_%-]+)%s*$') or '')
   elseif os.time()>=q.untilTime then return release(q,m,'timeout') end
  end
 end
 local function schedule(q)
  ExecuteInGameThreadWithDelay(50,function()
   local ok,err=pcall(poll,q)
   if not ok then
    report('decision',err)
    if pending==q then pcall(release,q,current(),'error') end
   end
   if pending==q then schedule(q) end
  end)
 end
 hook(BAC..'MainGameStateAbility:TransitionToNextState',function(a)
  local nextClass=name(a.NextStateAbilityClass)
  local m=current()
  if nextClass=='GA_MainGameState_PlayDrinkToBoard_C' then return newRound(m) end
  if nextClass=='GA_MainGameState_ShuffleDrinksOnBoard_C' and same(battle,m) then
   if offer(battle,m) then publish(battle,m,'player','card') end
   return
  end
  if nextClass~='GA_MainGameState_SelectGlassPlayer_C' then return end
  local b=ensure(m)
  if not b then return end
  if not on() then b.first='player';return end
  if b.first=='ai' then
   local target=StaticFindObject(BP..'GA_MainGameState_SelectGlassBartender.GA_MainGameState_SelectGlassBartender_C')
   if valid(target) then
    a.NextStateAbilityClass=target
    b.round.redirected=true
   else b.first='player' end
  end
  -- Seat-specific activation callbacks publish the actual turn.
 end)
 hook(BAC..'MainGameSubsystem:AddGlassToBoard',function(m,drink)
  local b=battle
  if not same(b,m) or b.round.frozen then return end
  local d=drink:get()
  local list=b.round.added
  -- A fourth glass invalidates this fallback. Never silently take a
  -- positional prefix of a larger set.
  if valid(d) and #list<=3 then
   list[#list+1]={strength=d.Alcohol}
  end
 end)
 hook(BAC..'AbilitySystemFunctionLibrary:GiveAbilityAndActivateOnceOnDirector',function(_,_,cls)
  local state=name(cls:get())
  if state=='GA_MainGameState_PlayDrinkToBoard_C' then
   local m=current()
   if not same(battle,m) or battle.round.frozen then newRound(m) end
   return
  end
  if state~='GA_MainGameState_SelectTrickCard_C' then return end
  local m=current()
  local b=ensure(m)
  if b and not b.round.frozen and offer(b,m) then publish(b,m,'player','card') end
 end)
 hook('/Script/GameplayAbilities.AbilityTask_WaitDelay:WaitDelay',function(_,owner,delay)
  local a=owner:get()
  local k=kind(a)
  if k=='GA_MainGameState_SelectGlassPlayer_C' and delay:get()==0 and battle then
   local m=current()
   if same(battle,m) then
    offer(battle,m,true)
    publish(battle,m,'player','pick')
   end
  end
  if k~='GA_Fam_SelectGlass_C' then return end
  local m=current()
  -- SelectGlassPlayer always chains to SelectGlassBartender, even if
  -- the latter picked first. Finish this redundant ability without a drink.
  if same(battle,m) and battle.round.redirected and m.GlassPlacementHandler:IsSelectedByPlayerAndBartender() then
   delay:set(3)
   local b,r=battle,battle.round
   ExecuteInGameThreadWithDelay(20,function()
    if valid(a) and same(b,m) and b.round==r then a:K2_EndAbility() end
   end)
   return
  end
  if pending then return end
  local b=ensure(m)
  if not b then return end
  if not on() then
   offer(b,m,true)
   publish(b,m,'ai','pick')
   return
  end
  local q={ability=a,b=b,round=b.round}
  -- Two asynchronous decisions, each bounded to 14 seconds. If the bridge
  -- stops scheduling, the original native WaitDelay still owns the fallback.
  delay:set(33+7*math.max(0,#b.hand-b.limit))
  pending=q
  schedule(q)
 end)
 hook(BAC..'DrinkerStatusComponent:Drink',function(s,drinks)
  if not battle then return end
  local m=current()
  if not same(battle,m) then return end
  local who=name(s:GetOuter())==name(m.Player) and 'player' or name(s:GetOuter())==name(m.Bartender) and 'ai'
  if not who then return end
  local total=0
  drinks:get():ForEach(function(_,v)
   local d=v:get()
   if valid(d) then total=total+d.Alcohol end
  end)
  battle.round.amount[who]=(battle.round.amount[who] or 0)+total
  trace('drank',{who=who,strength=total})
 end)
 hook(BAC..'AbilitySystemFunctionLibrary:GiveAbilityAndActivateOnceWithEventData',function(_,_,cls)
  local winner=({GA_MainGameState_BustBartender_C='player',GA_MainGameState_BustPlayer_C='ai',GA_MainGameState_BustBoth_C='draw'})[name(cls:get())]
  if not winner or not battle then return end
  local m=current()
  if same(battle,m) then publish(battle,m,'over','over',winner) end
  finish()
 end)
 local function observe()
  if not battle then return end
  local m=current()
  if not same(battle,m) or not valid(m.Player) or not valid(m.Bartender) then return finish() end
  local r=battle.round
  if battle.discard then pollDiscard(battle,m) end
  if not r.frozen and not pending and (not r.view or r.view.phase=='bottle') then
   preview(battle,m,displayed(r,true))
  end
  local v=r.view
  if not v or pending then return end
  local p=progress()
  if valid(p) and (v.count~=#p.CurrentSkillItems or v.enabled~=on()) then
   publish(battle,m,v.who,v.phase,nil,true)
  end
 end
 LoopInGameThreadWithDelay(160,function()
  local ok,err=pcall(observe)
  if not ok then report('observer',err);finish() end
 end)
 trace('ready')
end
