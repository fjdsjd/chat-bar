-- Only the transient activity text lives in UMG. The hand lives in the level.
-- This module only consumes public observations. It never examines a drink,
-- a card slot, or the assistant's pending actions.
return function(C,screen,fontSource,new,valid,japanese)
 local hud={}
 local panel,round,phase,count,decision,story,chat,recent,flash,discard
 local frame=0
 local brush='/Game/Bacchus/Art/UI/Daialogue/DialogueBox_Obi_White'
 local pink={R=.98,G=.0005,B=.12,A=1}
 local plum={R=.016,G=.006,B=.014,A=.97}
 local hand
 local labels={
  chat={'正在想怎么回答','返事を考え中'},
  waiting={'等着接话','会話の合間を待ち中'},
  story={'正在思考','考え中'},
  card={'正在考虑出牌','カードを考え中'},
  pick={'正在挑选酒杯','グラスを選択中'},
  discard={'正在考虑弃牌','捨てる札を考え中'},
  dropped={'弃牌完成','手札を整理した'},
  played={'使用了一张卡牌','カードを使った'},
 }
 local names={
  ['0003']={'冷静','クールダウン'},
  ['0004']={'恶魔的祝福','悪魔の祝福'},['0010']={'重置一饮','リセットショット'}
 }
 local function dispose()
  if panel and valid(panel.canvas) then panel.canvas:RemoveFromParent() end
  panel=nil
 end
 local function clear()
  round,phase,count,decision,flash,recent,discard=nil,nil,nil,nil,nil,nil,nil
 end
 function hud.stop()
  clear();chat,story=nil,nil;dispose()
  if hand then hand.clear() end
 end
 function hud.event(k,d)
  if k=='native_end' then hud.stop()
  elseif k=='options' then
   if not d then clear() end
  elseif k=='public' then
   if d.enabled==false or d.winner or d.phase=='over' then clear();return end
   if round~=d.round then clear() end
   round,phase=d.round,d.phase
   count=math.max(0,math.floor(tonumber(d.ai.hand_count or d.ai.count) or 0))
   if not d.refresh then
    decision=d.turn=='ai' and (phase=='pick' or phase=='card') and os.time()+16 or nil
   end
  elseif k=='native_discard' and round==d.round then
   discard=d.stage=='choosing' and 'discard' or 'dropped'
   flash=frame+(discard=='discard' and 76 or 14)
   recent=nil
   if d.hand_count then count=d.hand_count end
  elseif k=='native_card' and round==d.round then
   discard=nil
   count=math.max(0,math.floor(tonumber(d.hand_count) or count))
   recent=names[tostring(d.card):match('(%d%d%d%d)$')]
   -- Leave room to show the next action, even on a quick local decision.
   flash=frame+14
  elseif k=='native_action_end' then decision=nil
  elseif k=='thinking' then chat=d=='1' and os.time()+25 or nil
  elseif k=='story' then story={id=d.id,untilTime=os.time()+12}
  elseif (k=='story_cancel' or k=='story_play') and story and story.id==d.id then story=nil end
 end
 local function asset(root)
  local path=root..'.'..root:match('[^/]+$')
  local texture=StaticFindObject(path)
  if not valid(texture) then
   local ok,obj=pcall(LoadAsset,path)
   if ok and valid(obj) then texture=obj else texture=StaticFindObject(path) end
  end
  if valid(texture) then return texture end
 end
 hand=require('table_hand')(C,asset,valid)
 local function point(x,y)return {X=x,Y=y} end
 local function anchored(slot,px,py)
  slot:SetAnchors({Minimum=point(px,py),Maximum=point(px,py)})
  slot:SetAlignment(point(.5,.5))
 end
 local function attach(w,root)
  local canvas=new(w,'CanvasPanel')
  canvas:SetVisibility(3) -- HitTestInvisible for the entire subtree
  if root:IsA('/Script/UMG.CanvasPanel') then
   local slot=root:AddChildToCanvas(canvas)
   slot:SetAnchors({Minimum=point(0,0),Maximum=point(1,1)})
   slot:SetOffsets({Top=0,Left=0,Bottom=0,Right=0})
   slot:SetZOrder(70)
  else
   local slot=root:AddChildToOverlay(canvas)
   slot:SetHorizontalAlignment(0)
   slot:SetVerticalAlignment(0)
  end
  panel={w=w,canvas=canvas,layers={}}
 end
 local function put(widget,x,y,sx,sy,z)
  local slot=panel.canvas:AddChildToCanvas(widget)
  anchored(slot,.5,.5)
  slot:SetPosition(point(x,y));slot:SetSize(point(sx,sy));slot:SetZOrder(z)
  return slot
 end
 local function image(texture,color)
  local v=new(panel.w,'Image')
  if texture then v:SetBrushFromTexture(texture,false) end
  v:SetColorAndOpacity(color)
  return v
 end
 local function message(key)
  local lang=japanese() and 2 or 1
  local text=labels[key][lang]
  if key=='played' and recent then
   text=lang==1 and ('使用了「'..recent[1]..'」') or ('「'..recent[2]..'」を使用')
  end
  if not panel.label then
   local src=fontSource(panel.w)
   if not src then return end
   local band=asset(brush)
   local offset=image(band,pink)
   local bg=image(band,plum)
   local label=new(panel.w,'TextBlock')
   label:SetFont(src.Font);label:SetJustification(1)
   local x,y=-490,-235
   put(offset,x+7,y+7,354,63,500)
   put(bg,x,y,366,65,501)
   put(label,x,y+1,360,46,502)
   panel.label,panel.layers=label,{offset,bg,label}
  end
  if panel.key~=text then
   for _,v in ipairs(panel.layers) do v:SetVisibility(3) end
   panel.key=text
   if C.dev then C.emit('hud_status',{action=key,text=text}) end
  end
  if key~='played' and key~='dropped' then text=text..string.rep('·',1+math.floor(frame/4)%3) end
  if panel.text~=text then panel.label:SetText(FText(text));panel.text=text end
 end
 function hud.tick(hidden,waiting)
  frame=frame+1
  hand.update(count or 0)
  local now=os.time()
  if flash and frame>=flash then flash,recent,discard=nil,nil,nil end
  if decision and now>decision then decision=nil end
  if chat and now>chat then chat=nil end
  if story and now>story.untilTime then story=nil end
  local msg=flash and (discard or 'played') or decision and phase or chat and 'chat' or story and 'story' or waiting and 'waiting'
  if not msg then dispose();return end
  if panel and (not valid(panel.w) or not panel.w:IsInViewport() or not valid(panel.canvas)) then dispose() end
  if hidden then if panel then panel.canvas:SetVisibility(1) end;return end
  if not panel then
   local w,root=screen()
   if not w then return end
   attach(w,root)
  end
  panel.canvas:SetVisibility(3)
  message(msg)
 end
 if C.dev then hud.panel=function()return panel end end
 return hud
end
