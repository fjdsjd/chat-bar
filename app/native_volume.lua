-- Build 27430232. Each native mixer channel is clamp(value,0,100)*.01.
-- Read only the two channels which affect dialogue.
return function(C)
 local saved,lastMaster,lastVoice,lastMenu,lastGain
 local function valid(o)return o and o:IsValid() end
 local function percent(v)
  if type(v)=='number' and v%1==0 then return math.max(0,math.min(100,v)) end
 end
 local function send(master,voice)
  master,voice=percent(master),percent(voice)
  if not master or not voice then return end
  local gain=master*voice/10000
  if gain~=lastGain then
   C.emit('voice_volume',{gain=gain})
   lastGain=gain
  end
 end
 local function persisted()
  if not valid(saved) then saved=FindFirstOf('BCS_GameUserSettings') end
  if valid(saved) then return saved.SoundVolumeMaster,saved.SoundVolumeVoice end
 end
 local function sample()
  -- While editing, the ViewModel previews unsaved integer percentages.
  -- EBCS_SettingItem.VolumeMaster=5, VolumeVoice=8.
  for _,w in ipairs(FindAllOf('WB_Setting_C') or {}) do
   if valid(w) and w:IsInViewport() and valid(w.ViewModel) then
    return w.ViewModel:GetSelectedIndex(5),w.ViewModel:GetSelectedIndex(8),true
   end
  end
  return persisted()
 end
 local function poll()
  local ok,master,voice,menu=pcall(sample)
  if not ok or not percent(master) or not percent(voice) then return end
  if lastMaster~=master or lastVoice~=voice or lastMenu~=menu then
   send(master,voice)
   lastMaster,lastVoice,lastMenu=master,voice,menu
  end
 end
 -- Reflected calls also include temporary mixes outside the settings menu.
 -- Native C++ menu changes can bypass these hooks, so also sample on game ticks.
 local path='/Script/Bacchus.BCS_UserSettingsSubsystem:'
 pcall(RegisterHook,path..'ApplySoundVolumes',function(_,volumes)
  pcall(function()local v=volumes:get();send(v.Master,v.Voice)end)
 end)
 pcall(RegisterHook,path..'ApplySavedSoundVolumes',function()
  pcall(function()send(persisted())end)
 end)
 ExecuteInGameThread(poll)
 LoopInGameThreadWithDelay(100,poll)
end
