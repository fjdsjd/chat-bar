-- Ice pick penalties belong to the current run in this Lua VM. Keep only
-- identities and numbers, never a live UE object or a change to SaveData.
local function identity(o)
 if not o then return end
 if type(o)=='table' then
  if o.IsValid and not o:IsValid() then return end
  if not o.GetAddress then return o end
 elseif not o:IsValid() then return end
 local address=o:GetAddress()
 if address~=0 then return address end
end

local function positive(n)
 return type(n)=='number' and n>0 and n%1==0
end

local function reduce(s,target)
 if s.AlcoholMax<=target then return true end
 local result=s:SetAlcoholMax(target)
 return result~=false and s.AlcoholMax==target
end

return function()
 local run
 local function prepare(p,m,opening)
  local s=m.Bartender.DrinkerStatus
  local status=identity(s)
  if not status or not positive(s.AlcoholMax) then return end
  local save=identity(p.SaveData)
  -- Plain Lua fixtures can model a progress object without a SaveGame.
  -- In UE, a missing save cannot establish continuity between encounters.
  if not save and type(p)=='table' and p.SaveData==nil then save=identity(p) end
  local round=tonumber(p.CurrentRound)
  local fresh=p.bStartNewGame==true
  if not run or not save or run.save~=save or (round and run.round and round<run.round)
     or (fresh and not run.fresh) then
   run={save=save,penalty=0}
  end
  local director=identity(m.MainGameDirector) or identity(m)
  if run.status==status and run.director==director and run.round==round
     and (not opening or run.applied==s.AlcoholMax) then
   run.fresh=fresh
   return s
  end
  if run.penalty>0 then
   -- The native Start ability sets the new encounter's base. A higher
   -- difficulty may change it. Never restore a lower cap from another effect.
   local ok,base=pcall(function()return m:GetCurrentFamAlcoholMax()end)
   if not ok or not positive(base) then
    base=s.AlcoholMax
    if status==run.status and base==run.applied then base=base+run.penalty end
   end
   if not reduce(s,math.max(1,base-run.penalty)) then return end
  end
  run.status,run.director,run.round,run.fresh=status,director,round,fresh
  run.applied=s.AlcoholMax
  return s
 end
 local function use(p,m,cost)
  if not positive(cost) then return false end
  local s=prepare(p,m)
  if not s or s.AlcoholMax<=cost or not reduce(s,s.AlcoholMax-cost) then return false end
  run.penalty=run.penalty+cost
  run.applied=s.AlcoholMax
  return true
 end
 return {
  start=function(p,m)
   local ok,s=pcall(prepare,p,m,true)
   return ok and s~=nil
  end,
  cool=function(p,m,cost)
   local ok,applied=pcall(use,p,m,cost)
   return ok and applied==true
  end
 }
end
