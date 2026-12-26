-- Development-only validation entry. Run from an idle exploration scene.
-- Uses a genuine, non-progress dialogue script. No injected response, API key,
-- synthetic click, mutation of the game save, or direct sound playback.
local emit=...
local pc=FindFirstOf('BP_PlayerController_MainGame_C')
local sub=FindFirstOf('CBS_ScriptSubsystem')
assert(pc:IsValid() and sub:IsValid(),'Enter a gameplay scene first')
assert(not sub:IsAnyScriptRunning(),'Wait until the current script ends')
local asset=LoadAsset('/Game/Bacchus/EventScript/Battle/CS_Battle_Bottle_Cancel.CS_Battle_Bottle_Cancel')
assert(asset:IsValid(),'Script asset unavailable')
local instance=sub:RunScript(pc,asset,pc,StaticFindObject('/Script/Bacchus.BCS_ChobiContext'),{})
assert(instance:IsValid(),'Could not start the original script')
emit('story_fixture',{name=instance:GetFullName()})
for _,ms in ipairs({200,1500,3000,6000,10000,15000,22000}) do
 ExecuteInGameThreadWithDelay(ms,function()
  local ds=FindFirstOf('BCS_DialogueSubsystem')
  if not ds:IsValid() then return end
  local a=ds.CurrentDialogueVoice
  local fields={ms=ms,active=sub:IsAnyScriptRunning(),request=ds.DialogueRequestId,
                text=ds.CurrentDialogueText:ToString(),show=ds.bDialogueVisible}
  if a:IsValid() then fields.audio=a:GetPlayState() end
  for _,w in ipairs(FindAllOf('WB_MainGame_DialogueText_C') or {}) do
   if w:GetFullName():find('/Engine/Transient') and w.IsShow then
    fields[w:GetFullName()]=w['Goal String']:ToString()..' / '..tostring(w['Current String Count'])
   end
  end
  emit('story_fixture_check',fields)
 end)
end
