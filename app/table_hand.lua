-- The original card back on Paper2D, using the bartender's masked material.
-- All coordinates are centimetres relative to the fixed glass rack, build 27430232.
-- This display accepts a count only. No card data, interactions or camera tracking.
return function(C,asset,valid)
 local hand={}
 local owner,sprite,failed
 local cards={}
 local identity={Translation={X=0,Y=0,Z=0},Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}}
 local function makeSprite()
  local t=assert(asset('/Game/Bacchus/Art/Prop/Skill/Texture/Card/Skillcard_Cardback'),'Missing original card back')
  local mat=assert(asset('/Game/Bacchus/Art/Shared/BaseMaterial/MI_SpriteMaterialMask'),'Missing sprite mask')
  local s=StaticConstructObject(StaticFindObject('/Script/Paper2D.PaperSprite'),owner)
  s.BakedSourceTexture=t
  s.BakedSourceUV={X=0,Y=0}
  s.BakedSourceDimension={X=t:Blueprint_GetSizeX(),Y=t:Blueprint_GetSizeY()}
  s.DefaultMaterial=mat
  s.PixelsPerUnrealUnit=1
  local v={}
  for _,uv in ipairs({{1,0},{0,0},{0,1},{1,1},{1,0},{0,1}}) do
   v[#v+1]={X=(uv[1]-.5)*13.86,Y=(.5-uv[2])*18.26,Z=uv[1],W=uv[2]}
  end
  s.BakedRenderData=v
  return s
 end
 local function removeTo(n)
  for i=#cards,n+1,-1 do
   local c=cards[i]
   cards[i]=nil
   if valid(owner) and valid(c) then
    c:SetVisibility(false,false)
    c:K2_DestroyComponent(owner)
   end
  end
 end
 function hand.clear()
  removeTo(0)
  owner,sprite,failed=nil,nil,nil
 end
 local function place(n)
  if not valid(sprite) then sprite=makeSprite() end
  removeTo(n)
  for i=#cards+1,n do
   local c=StaticConstructObject(StaticFindObject('/Script/Paper2D.PaperSpriteComponent'),owner)
   cards[i]=c
   owner:FinishAddComponent(c,true,identity)
   c:SetMobility(2)
   c:SetCollisionEnabled(0)
   c:SetGenerateOverlapEvents(false)
   c:SetCastShadow(false)
   assert(c:K2_AttachToComponent(owner.RootComponent,FName('None'),0,0,0,false))
   -- Behind the counter's rear edge (Y -173.22). The bottom is occluded by the bar.
   -- Fixed slots in rows of four keep the left-hand scenery clear. Adding
   -- a row never moves, rescales or rotates any of the existing sprites.
   local row,col=math.floor((i-1)/4),(i-1)%4
   c:K2_SetRelativeLocation({X=-49-col*6.5-(row%2)*1.7,Y=-36+col*.12-row*.9,Z=-13.3+row*8.5},false,{},false)
   assert(c:SetSprite(sprite),'Cannot place card back')
  end
 end
 function hand.update(n)
  if n<=0 then
   if C.dev and #cards>0 then C.emit('world_hand',{count=0}) end
   if owner then hand.clear() end
   return
  end
  if owner and not valid(owner) then hand.clear() end
  if failed then return end
  for _,c in ipairs(cards) do
   if not valid(c) then hand.clear();break end
  end
  if n==#cards then return end
  if not owner then
   local m=FindFirstOf('BCS_MainGameSubsystem')
   if not valid(m) or not valid(m.GlassPlacementHandler) or not valid(m.GlassPlacementHandler.RootComponent) then return end
   owner=m.GlassPlacementHandler
  end
  local ok,err=pcall(place,n)
  if not ok then
   removeTo(0)
   failed=true
   C.emit('interface_error',{where='table_hand',detail=tostring(err):sub(1,150)})
  elseif C.dev then
   local p=cards[1]:K2_GetComponentLocation()
   C.emit('world_hand',{count=#cards,component=cards[1]:GetFName():ToString(),
    asset=sprite.BakedSourceTexture:GetFName():ToString(),x=p.X,y=p.Y,z=p.Z})
  end
 end
 return hand
end
