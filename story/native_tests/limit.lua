-- Run from the project root with Lua 5.4. No UE or session files required.
local factory=assert(loadfile('story/native_limit.lua'))()
local function ref(address)
 return {GetAddress=function()return address end,IsValid=function()return true end}
end
local function locked(values)
 return setmetatable({},{__index=values,__newindex=function()error('write to protected game state')end})
end
local function game(base,actor,live)
 local status=ref(actor+1000)
 status.AlcoholMax=live or base
 status.writes=0
 function status:SetAlcoholMax(value)
  assert(value>=1)
  self.AlcoholMax=value
  self.writes=self.writes+1
 end
 local player=locked({AlcoholMax=72,SetAlcoholMax=function()error('player mutated')end})
 local m={MainGameDirector=ref(actor),Player={DrinkerStatus=player},Bartender={DrinkerStatus=status}}
 function m:GetCurrentFamAlcoholMax()return base end
 return m,status
end
local limits=factory()
local data={SaveData=locked(ref(31)),CurrentRound=1}
local p=locked(data)
local m,s=game(117,1)
assert(limits.start(p,m) and s.writes==0)
assert(limits.cool(p,m,3) and s.AlcoholMax==114)
assert(limits.start(p,m) and s.writes==1)
assert(limits.cool(p,m,1) and s.AlcoholMax==113)
assert(not limits.cool(p,m,0) and not limits.cool(p,m,-1))
assert(not limits.cool(p,m,1.5) and not limits.cool(p,m,113))
assert(s.writes==2)
-- Different Lua wrappers can represent the same native object.
data.SaveData=locked(ref(31))
data.CurrentRound=2
m,s=game(117,2)
assert(limits.start(p,m) and s.AlcoholMax==113 and s.writes==1)
assert(limits.start(p,m) and s.writes==1)
-- A retry can reset the native cap while reusing the same actor objects.
s.AlcoholMax=117
assert(limits.start(p,m) and s.AlcoholMax==113 and s.writes==2)
assert(limits.start(p,m) and s.writes==2)
-- A second encounter on the same round and a different native base.
m,s=game(131,3)
assert(limits.start(p,m) and s.AlcoholMax==127)
assert(limits.cool(p,m,2) and s.AlcoholMax==125)
m,s=game(3,4)
assert(limits.start(p,m) and s.AlcoholMax==1 and not limits.cool(p,m,1))
m,s=game(117,5,102)
assert(limits.start(p,m) and s.AlcoholMax==102 and s.writes==0)
m,s=game(117,6)
assert(limits.start(p,m) and s.AlcoholMax==111)
-- A rollback, a fresh run or a different save must not inherit any debt.
data.CurrentRound=1
m,s=game(117,7)
assert(limits.start(p,m) and s.AlcoholMax==117)
assert(limits.cool(p,m,2))
data.bStartNewGame=true
m,s=game(117,8)
assert(limits.start(p,m) and s.AlcoholMax==117)
assert(limits.cool(p,m,1) and limits.start(p,m) and s.AlcoholMax==116)
data.bStartNewGame=false
data.SaveData=locked(ref(32))
m,s=game(117,9)
assert(limits.start(p,m) and s.AlcoholMax==117)
data.SaveData=locked(ref(31))
m,s=game(117,10)
assert(limits.start(p,m) and s.AlcoholMax==117)
-- A rejected write never charges for a card. A failed start can be retried.
local setter=s.SetAlcoholMax
s.SetAlcoholMax=function()return false end
assert(not limits.cool(p,m,2))
s.SetAlcoholMax=function()error('expired component')end
assert(not limits.cool(p,m,3))
m,s=game(117,11)
assert(limits.start(p,m) and s.writes==0)
assert(limits.cool(p,m,1))
m,s=game(117,12)
s.SetAlcoholMax=function()end
assert(not limits.start(p,m))
s.SetAlcoholMax=setter
assert(limits.start(p,m) and s.AlcoholMax==116)
-- An invalid native save cannot carry a previous run across encounters.
data.SaveData={IsValid=function()return false end}
m,s=game(117,13)
assert(limits.start(p,m) and s.writes==0)
assert(limits.cool(p,m,3) and s.AlcoholMax==114)
data.SaveData=locked(ref(31))
m,s=game(117,14)
assert(limits.start(p,m) and s.writes==0)
-- Minimal Lua-only fixture used by the native bridge tests.
local bare={}
local function minimal(value)
 local status={AlcoholMax=value}
 function status:SetAlcoholMax(n)self.AlcoholMax=n end
 return {Bartender={DrinkerStatus=status}},status
end
m,s=minimal(70)
assert(limits.cool(bare,m,3) and s.AlcoholMax==67)
assert(limits.start(bare,m) and s.AlcoholMax==67)
bare.CurrentRound=2
assert(limits.start(bare,m) and s.AlcoholMax==67)
m,s=minimal(70)
assert(limits.start(bare,m) and s.AlcoholMax==67)
m,s=minimal(70)
assert(factory().start(bare,m) and s.AlcoholMax==70)
assert(not limits.start(bare,{}) and not limits.cool(bare,{},1))
print('native limit ok: cumulative, idempotent, native base, clamp, save isolation, write failure, minimal fixtures')
