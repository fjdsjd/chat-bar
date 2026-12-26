-- In-memory tests for the native settings bridge. No game, audio or save files.
local install=assert(loadfile('app/native_volume.lua'))()
local hooks,events,rows={}, {},{}
local saved,initial,tick
local function object(t)
 function t:IsValid()return not self.dead end
 return t
end
function FindFirstOf(name)
 assert(name=='BCS_GameUserSettings')
 return saved
end
function FindAllOf(name)
 assert(name=='WB_Setting_C')
 return rows
end
function RegisterHook(name,fn)
 hooks[name]=fn
end
function ExecuteInGameThread(fn)initial=fn end
function LoopInGameThreadWithDelay(ms,fn)assert(ms>0 and ms<=100);tick=fn end
local C={}
function C.emit(kind,data)
 assert(kind=='voice_volume' and type(data.gain)=='number')
 for key in pairs(data)do assert(key=='gain')end
 assert(data.gain>=0 and data.gain<=1)
 events[#events+1]=data.gain
end
local function check(n,expected)
 assert(#events==n,'expected '..n..' volume events, received '..#events)
 if expected~=nil then assert(math.abs(events[n]-expected)<1e-7,'unexpected gain') end
end

install(C)
initial();tick()
check(0)
saved=object({SoundVolumeMaster=70,SoundVolumeBGM=100,SoundVolumeSE=0})
tick();check(0)
saved.SoundVolumeVoice=80
tick();tick();check(1,.56)
saved.SoundVolumeSE=88
saved.SoundVolumeBGM=0
tick();check(1,.56)
saved.SoundVolumeMaster=0
tick();check(2,0)
saved.SoundVolumeMaster=80
saved.SoundVolumeVoice=0
tick();check(2,0)
saved.SoundVolumeVoice=50
tick();check(3,.4)

local vm=object({[5]=80,[8]=50})
function vm:GetSelectedIndex(item)
 assert(item==5 or item==8)
 return self[item]
end
local w=object({ViewModel=vm})
function w:IsInViewport()return not self.closed end
rows={object({dead=true}),w}
tick();check(3)
vm[8]=37
tick();check(4,.296)
vm[5]=60
tick();check(5,.222)
vm[8]=nil
tick();check(5)
vm[8]=0/0
tick();check(5)
vm[8]=37
w.closed=true
tick();check(6,.4) -- cancelled preview
w.closed=false
tick();check(7,.222)
saved.SoundVolumeMaster,saved.SoundVolumeVoice=60,37
w.closed=true
tick();check(7,.222) -- committed preview
rows={}

local path='/Script/Bacchus.BCS_UserSettingsSubsystem:'
local function mix(master,voice)
 hooks[path..'ApplySoundVolumes'](nil,{get=function()return {Master=master,Voice=voice} end})
end
mix(20,50)
tick();check(8,.1) -- an unchanged save must not overwrite a temporary mix
mix(nil,100);mix(50,'unknown');mix(50,0/0);mix(50,2.5)
hooks[path..'ApplySoundVolumes'](nil,nil)
tick();check(8,.1)
hooks[path..'ApplySavedSoundVolumes']()
tick();check(9,.222)
saved.dead=true
saved=nil
tick();check(9)
saved=object({SoundVolumeMaster=110,SoundVolumeVoice=113})
tick();check(10,1)
saved.SoundVolumeVoice=-4
tick();check(11,0)
-- C++ settings changes can bypass all reflected callbacks.
RegisterHook=function()error('hook unavailable')end
saved=object({SoundVolumeMaster=25,SoundVolumeVoice=20})
install(C)
initial();tick();check(12,.05)
saved.SoundVolumeVoice=60
tick();check(13,.15)
print('native volume ok: startup, gain, preview, cancel, commit, mute, missing values, reflected calls, polling fallback')
