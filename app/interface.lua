-- All interactive elements live in Unreal. Reuse Bacchus widgets and their styles.
return function(C)
 local active=true
 local function valid(o) return o and o:IsValid() end
 local function find(class)
  for _,w in ipairs(FindAllOf(class) or {}) do
   if valid(w) and w:IsInViewport() then return w end
  end
 end
 local function read(name)
  local f=io.open(C.dir..'/'..name,'rb')
  if not f then return end
  local s=f:read('*a')
  f:close()
  return (s:gsub('\r\n','\n'))
 end
 local function lib() return StaticFindObject('/Script/UMG.Default__WidgetBlueprintLibrary') end
 local function new(owner,name)
  return StaticConstructObject(StaticFindObject('/Script/UMG.'..name),owner.WidgetTree)
 end
 local function create(owner,cl)
  return lib():Create(owner,cl,owner:GetOwningPlayer())
 end
 local function ft(text) return FText(tostring(text)) end
 local function clean(s) return tostring(s):gsub('[%c]',' ') end
 local function send(raw)
  local name=read('incoming.pipe')
  if not name or #raw>16000 then return false end
  if not name:match('^\\\\%.\\pipe\\ChatBar%-%x+$') then return false end
  local p=io.open(name,'wb')
  if not p then return false end
  local ok=p:write(raw)
  p:close()
  return ok~=nil
 end
 local panel,edit,chat
 local function safe(k,fn,...)
  local private=(edit and edit.k=='key') or (panel and panel.v.key and panel.v.key~='')
  local ok,msg=pcall(fn,...)
  if not ok then
   -- A reflected widget error can include arguments. Never log a key draft.
   local detail=private and 'private settings editor' or tostring(msg):sub(1,260)
   C.emit('interface_error',{where=k,detail=detail})
  end
  return ok
 end
 local function editor(owner,src,password,hint)
  local e=new(owner,'EditableText')
  e:SetFont(src.Font)
  e:SetIsPassword(password or false)
  e:SetHintText(ft(hint or ''))
  e:SetJustification(1)
  e.SelectAllTextWhenFocused=true
  e.ClearKeyboardFocusOnCommit=true
  return e
 end
 local options={}
 local function loadOptions()
  local values=read('options.txt') or ''
  options={}
  for pair in values:gmatch('[^\r\n]+') do
   local key,v=pair:match('^([%w_]+)=(.*)$')
   if key then options[key]=v end
  end
 end
 loadOptions()
 local function status(s)
  if panel and valid(panel.w) and valid(panel.w.DescriptionText) then panel.w.DescriptionText:SetText(ft(s)) end
 end
 local function field(obj,name)
  local path=obj:GetFullName():match(' (.+)$')
  for _,v in ipairs(FindAllOf(name[1]) or {}) do
   if v:GetFullName():find(path..'.WidgetTree_',1,true) and v:GetFName():ToString()==name[2] then return v end
  end
 end
 local labels={
  {'battle','AI 对战',{'开启','关闭'},'关闭后由原版逻辑出牌和选酒，保留语音和文字。'},
  {'story','日常对白',{'AI 生成','原版'},'保留开场与关键剧情。'},
  {'language','文本语言',{'简体中文','日本語'},'设置生成台词的显示语言。'},
  {'speech','语音语言',{'跟随文本','简体中文','日本語'},'配音和字幕语言不同时，AI 同时生成中日台词。'},
  {'size','语音模型',{'V2 Pro','V5 Turbo','关闭'},'两款语音模型都支持流式播放。选定模型后点确定，等待载入。'},
  {'volume','语音音量',nil,'请在游戏的声音设置中调整语音音量。',readonly='跟随原版'},
  {'preset','模型服务',{'本机','DeepSeek','通义千问','Ollama','自定义'},'使用远程模型时，文本和局面将发送至所选服务，可能计费。'},
  {'url','服务地址',nil,'按回车确认编辑。远程服务使用 HTTPS。'},
  {'model','模型名称',nil,'输入服务端支持的模型名，建议使用支持工具调用的模型。'},
  {'key','API Key',nil,'密钥由本机 Windows 账户加密。输入单个减号可清除。'},
  {'check','测试连接',nil,'测试当前配置能否调用出牌工具。'},
  {'preview','试听语音',nil,'播放已保存的语音模型。'},
  {'mic_mode','语音输入',{'按住模式','切换模式'},'按住 V 松开发送，或按 V 开始、再按 V 发送。'}
 }
 local function option(name)
  local value=options[name]
  if value and value~='' then return value end
 end
 local function short(s,n)
  if (utf8.len(s) or 0)<=n then return s end
  return s:sub(1,utf8.offset(s,n)-1)..'…'
 end
 local function hardware()
  local s=option('hardware')
  if not s then return '' end
  s=s:gsub('NVIDIA GeForce ',''):gsub(' Laptop GPU',''):gsub(' · ','·')
  return short(s,15)..'　'
 end
 local function reasonText(s)
  -- The detected value comes first, while the minimum is usually at the end.
  s=s:gsub(' GB','GB'):gsub('NVIDIA 驱动 ','驱动 '):gsub('Windows 10 或 11 的 x64 系统','64 位 Windows 10/11')
  if (utf8.len(s) or 0)<=24 then return s end
  return s:sub(1,utf8.offset(s,11)-1)..'…'..s:sub(utf8.offset(s,-13))
 end
 local function unavailable(i)
  if i==4 or i==5 or i==12 then return option('voice_block') end
  if i==13 then return option('asr_block') end
 end
 local function welcome()
  if options.disabled=='1' and option('pause_reason') then
   return 'AI 未启用。'..reasonText(options.pause_reason)
  end
  if options.disabled=='1' then return hardware()..'AI 未启用，请配置服务并保存。' end
  if option('voice_block') and option('asr_block') then return hardware()..'仅支持文字对话，按 C 输入。' end
  if option('voice_block') then return hardware()..'配音不可用，可用文字对话。' end
  if option('asr_block') then return hardware()..'语音输入不可用，按 C 打字。' end
  if option('local_block') then return hardware()..'本机模型不可用，可用远程服务。' end
  if option('hardware') then return hardware()..'C 打字，V 说话，确定保存。' end
  return '确定保存。C 打字，V 说话，Enter 发送，Esc 关闭。'
 end
 local function hint(p,i)
  local reason=unavailable(i)
  if reason then
   return (i==13 and '语音输入不可用。' or '配音不可用。')..reasonText(reason)
  end
  if i==7 then
   if option('local_block') then
    if p.v.preset=='4' then return 'Ollama 请填写其他电脑的服务地址。' end
    return '本机不可用。'..reasonText(options.local_block)
   end
   if p.v.preset=='1' and option('hardware') then return hardware()..'可用本机模型。' end
  elseif i==8 and p.v.preset=='4' and option('local_block') then
   return '请填写其他电脑上的 Ollama 地址，按回车确认。'
  elseif (i==1 or i==2) and options.disabled=='1' then
   return 'AI 未启用。请配置模型服务并点确定，当前沿用原版。'
  end
  return labels[i][4]
 end
 local stages={
  start={'启动语音服务','音声サービスを起動中'},runtime={'加载运行环境','実行環境を読込中'},
  engine={'启动语音引擎','音声エンジンを起動中'},assets={'校验配音素材','音声素材を確認中'},
  frontend={'加载发音词典','発音辞書を読込中'},semantic={'加载语义模型','意味モデルを読込中'},
  graph={'准备推理加速','推論の高速化を準備中'},decoder={'初始化解码器','デコーダーを初期化中'},
  acoustic={'加载声学模型','音響モデルを読込中'},speaker={'加载音色特征','声質を読込中'},
  vocoder={'加载声码器','ボコーダーを読込中'},languages={'预热语言模型','言語モデルを準備中'},
  warmup={'预热语音合成','音声合成を準備中'},ready={'语音已就绪','音声の準備完了'},
  failed={'语音加载失败','音声の読込に失敗'}
 }
 local loading,mini
 local function drawLoad(view)
  if not view or not valid(view.box) then return end
  if not loading then view.box:SetVisibility(1);return end
  local lang=options.language=='2' and 2 or 1
  local message=loading.model..'   '..stages[loading.stage][lang]
  if loading.stage~='failed' then message=message..'   '..loading.percent..'%' end
  view.label:SetText(ft(message))
  view.bar:SetPercent(loading.percent/100)
  view.box:SetVisibility(3) -- never take keyboard or pointer focus
 end
 local function loadBar(w,source)
  local box=new(w,'SizeBox')
  box:SetHeightOverride(52)
  local stack=new(w,'VerticalBox')
  box:SetContent(stack)
  local label=new(w,'TextBlock')
  label:SetFont(source.Font)
  label:SetJustification(1)
  local textSlot=stack:AddChildToVerticalBox(label)
  textSlot:SetSize({SizeRule=1,Value=1})
  textSlot:SetVerticalAlignment(2)
  local track=new(w,'SizeBox')
  track:SetHeightOverride(8)
  local bar=new(w,'ProgressBar')
  bar:SetFillColorAndOpacity({R=.98,G=.0005,B=.12,A=1})
  track:SetContent(bar)
  stack:AddChildToVerticalBox(track)
  local view={box=box,label=label,bar=bar}
  drawLoad(view)
  return view
 end
 local function snapshot(p)
  if option('local_block') and p.v.preset=='1' then p.v.preset='2' end
  if option('voice_block') then p.v.size='3' end
  local n=tonumber(p.v.preset) or 1
  p.v.url=options['url'..n] or ''
  p.v.model=options['model'..n] or ''
  p.v.key=''
  p.v.stored=options['key'..n] or '0'
 end
 local function refresh(p)
  local builtin=p.v.preset=='1'
  for i,row in ipairs(p.rows) do
   local spec=labels[i]
   local k=spec[1]
   local blocked=unavailable(i)
   local t=spec.readonly or spec[3] and spec[3][tonumber(p.v[k]) or 1] or ''
   if blocked then t='不可用'
   elseif options.disabled=='1' and (i==1 or i==2) and p.v[k]=='1' then t='待启用'
   elseif i==8 or i==9 then
    t=builtin and (i==8 and '自动启动' or 'Qwen3 4B') or p.v[k]
    t=t:gsub('^https?://','')
    if (utf8.len(t) or 0)>16 then t=t:sub(1,utf8.offset(t,16)-1)..'…' end
    if t=='' then t='点击输入' end
   elseif k=='key' then
    t=builtin and '无需密钥' or (p.v.key=='-' and '清除' or ((p.v.key~='' or p.v.stored=='1') and '••••••' or '点击输入'))
   elseif k=='check' then t='测试'
   elseif k=='preview' then t='播放' end
   row:SetText(ft(i==7 and options.disabled=='1' and '模型服务（未启用）' or spec[2]))
   row.ValueText:SetText(ft(t))
   if spec.readonly then row:SetIsEnabled(false)
   elseif i==4 or i==5 or i==12 or i==13 then row:SetIsEnabled(not blocked)
   elseif i>=8 and i<=10 then row:SetIsEnabled(not builtin) end
  end
 end
 local function changed(p)
  -- An acknowledgement for an earlier save must not replace newer edits.
  p.dirty=true
  p.saving=nil
 end
 local function commit(cancel,restore)
  local a=edit
  if not a then return end
  edit=nil
  if not valid(a.e) or not valid(a.row) then return end
  local s=not cancel and clean(a.e:GetText():ToString()):match('^%s*(.-)%s*$') or ''
  a.e:SetText(ft(''))
  a.e:SetVisibility(1)
  a.row:SetVisibility(a.visibility)
  a.row.ValueText:SetVisibility(4)
  if not cancel and s~=a.before then
   if a.k=='url' then a.p.v.key='';a.p.v.stored='0';a.p.v.clear='1' end
   a.p.v[a.k]=s
   changed(a.p)
  end
  if valid(a.p.w) then
   refresh(a.p)
   -- A mouse click already gave focus to the next row or the Save button.
   if restore and a.p.w:IsInViewport() then a.row:SetFocus() end
  end
 end
 local function submit(p,op)
  commit(false)
  if p.v.preset=='1' and option('local_block') then status(hint(p,7));return end
  if option('voice_block') then p.v.size='3' end
  local a={op}
  for _,k in ipairs({'battle','story','language','speech','size','preset','url','model','key','clear','mic_mode'}) do
   a[#a+1]=k..'='..clean(p.v[k] or '')
  end
  if not send(table.concat(a,'\n')) then status('本机服务尚未就绪。');return end
  if op=='save' then
   -- The controller may reject a malformed endpoint. Keep this draft in
   -- memory until we receive 'saved', change service or leave the page.
   p.saving=true
   status('正在保存…')
  else status('正在测试…') end
 end
 local function change(p,i)
  if unavailable(i) then status(hint(p,i));return end
  if edit and edit.row==p.rows[i] then return end
  commit(false)
  local spec=labels[i]
  local k=spec[1]
  local row=p.rows[i]
  if spec[3] then
   p.v[k]=tostring((tonumber(p.v[k]) or 1)%#spec[3]+1)
   if k=='preset' then
    snapshot(p);p.v.clear=''
    status(p.v.preset~='1' and p.v.preset~='4' and labels[i][4] or hint(p,i))
   end
   changed(p)
   refresh(p)
  elseif k=='preview' then C.emit('preview')
  elseif k=='check' then submit(p,'check')
  elseif p.v.preset~='1' then
   local e=p.inputs[i]
   local s=p.v[k] or ''
   e:SetText(ft(s))
   row.ValueText:SetVisibility(2)
   e:SetVisibility(0)
   edit={p=p,row=row,e=e,before=s,k=k,waiting=true,visibility=row:GetVisibility()}
  end
 end
 local function inputLayer(w,p,row,i)
  -- Keep the editor outside the focusable navigation button. Otherwise
  -- navigation can take back focus while Slate handles a caret move or paste.
  local layer=new(w,'Overlay')
  local base=layer:AddChildToOverlay(row)
  base:SetHorizontalAlignment(0)
  base:SetVerticalAlignment(0)
  local e=editor(w,row.ValueText,i==10,'输入后按回车')
  e.SelectAllTextWhenFocused=false
  e.RevertTextOnEscape=true
  e:SetIsReadOnly(false)
  e:SetJustification(0)
  e.WidgetStyle.ColorAndOpacity={SpecifiedColor={R=1,G=1,B=1,A=1},ColorUseRule=0}
  e:SetVisibility(1)
  -- The original row sizes the column. Let Slate scroll long edits inside
  -- the allotted value area instead of measuring the whole key as row width.
  local viewport=new(w,'SizeBox')
  viewport:SetWidthOverride(0)
  viewport:SetVisibility(4) -- only the editable child may intercept clicks
  viewport:SetContent(e)
  local slot=layer:AddChildToOverlay(viewport)
  slot:SetHorizontalAlignment(0)
  slot:SetVerticalAlignment(2)
  slot:SetPadding({Left=302,Right=65,Top=0,Bottom=0})
  p.inputs[i]=e
  return layer
 end
 local function acquire(a)
  if not active or edit~=a or a.paused or a.waiting or a.lost or a.enter then return end
  if panel~=a.p or not panel.current or panel.backPressed or not valid(a.e) then return end
  if not valid(panel.w) or not panel.w:IsInViewport() or not panel.w:GetIsEnabled() then return end
  -- Do not hide a real focus-loss edge before observeEditor can see Enter.
  if a.focused or a.e:HasKeyboardFocus() then return end
  a.e:SetFocus()
  a.focused=a.e:HasKeyboardFocus()
 end
 local function build(w)
  local tabs=w.UINavSectionsPanel
  local pages=w.UINavSwitcher
  if not valid(tabs) then tabs=field(w,{'HorizontalBox','UINavSectionsPanel'}) end
  if not valid(pages) then pages=field(w,{'WidgetSwitcher','UINavSwitcher'}) end
  if not valid(tabs) or not valid(pages) or tabs:GetChildrenCount()~=3 then return end
  local p={w=w,tabs=tabs,pages=pages,v={},rows={},inputs={},held={}}
  local tab=create(w,tabs:GetChildAt(2):GetClass())
  local page=new(w,'HorizontalBox')
  local sample=pages:GetWidgetAtIndex(0):GetChildAt(0):GetChildAt(0)
  for _,indices in ipairs({{1,2,3,4,5,6,13},{7,8,9,10,11,12}}) do
   local col=new(w,'VerticalBox')
   local cs=page:AddChildToHorizontalBox(col)
   cs:SetSize({SizeRule=1,Value=1})
   cs:SetPadding({Top=0,Bottom=0,Left=20,Right=20})
   cs:SetVerticalAlignment(0)
   for _,i in ipairs(indices) do
    local row=create(w,sample:GetClass())
    row.ComponentText=ft(labels[i][2])
    local control=i>=8 and i<=10 and inputLayer(w,p,row,i) or row
    local slot=col:AddChildToVerticalBox(control)
    slot:SetPadding({Top=3,Bottom=3,Left=0,Right=0})
    p.rows[i]=row
   end
   if indices[1]==7 then
    p.loading=loadBar(w,w.DescriptionText)
    local slot=col:AddChildToVerticalBox(p.loading.box)
    slot:SetPadding({Top=3,Bottom=3,Left=18,Right=18})
   end
  end
  pages:AddChild(page)
  -- Seven 58-unit slots fit the original six 68-unit slots above the footer.
  for _,row in ipairs(p.rows) do row.WidgetTree.RootWidget:SetHeightOverride(52) end
  tab.LabelText=ft('AI 配置')
  local ts=tabs:AddChildToHorizontalBox(tab)
  ts:SetSize({SizeRule=1,Value=1})
  ts:SetPadding({Top=0,Bottom=0,Left=10,Right=10})
  tab.Label:SetText(ft('AI 配置'))
  for i=0,3 do tabs:GetChildAt(i).WidgetTree.RootWidget:SetWidthOverride(345) end
  p.tab=tab
  panel=p
  for _,e in pairs(p.inputs) do
   for direction=0,5 do e:SetNavigationRuleBase(direction,3) end
  end
  C.emit('menu',{action='config',count=tabs:GetChildrenCount()})
 end
 local function select(p)
  if p.current then return end
  if not p.dirty then
   loadOptions()
   for i=1,7 do
    local spec=labels[i]
    if not spec.readonly then p.v[spec[1]]=options[spec[1]] or '1' end
   end
   p.v.mic_mode=options.mic_mode=='2' and '2' or '1'
   p.v.clear=''
   snapshot(p)
  end
  p.current=true
  p.pages:SetActiveWidgetIndex(3)
  for i=0,3 do p.tabs:GetChildAt(i):SetTabSelected(i==3) end
  refresh(p)
  p.oldDesc=p.w.DescriptionText:GetText():ToString()
  status(welcome())
  p.rows[1]:SetFocus()
  C.emit('open',{action='config'})
 end
 local function leave(p)
  commit(true)
  p.v.key=''
  p.current=false
  p.tab:SetTabSelected(false)
  local n=p.pages:GetActiveWidgetIndex()
  if n<=2 and n>=0 then p.tabs:GetChildAt(n):SetTabSelected(true) end
  status(p.oldDesc or '')
  p.w:HandlePendingChanged()
 end
 local function pressed(p,key,b)
  local was=p.held[key]
  local now=b:IsPressed()
  p.held[key]=now
  return now and not was
 end
 local function poll(p)
  if pressed(p,'tab',p.tab.SectionButton) then select(p) end
  if not p.current then return end
  for t=0,2 do
   if p.tabs:GetChildAt(t).SectionButton:IsPressed() then
    p.pages:SetActiveWidgetIndex(t)
    leave(p)
    return
   end
  end
  if p.pages:GetActiveWidgetIndex()~=3 then leave(p);return end
  local w=p.w
  -- Keep the native release/click handling. Some navigation states only
  -- transfer focus on the first click in a dynamically added section.
  local back=w.BackButton
  if valid(back) and valid(back.NavButton) then
   local down=back.NavButton:IsPressed()
   if down then p.backPressed=true
   elseif p.backPressed then
    p.backPressed=false
    ExecuteInGameThreadWithDelay(180,function()
     if active and panel==p and p.current and valid(w) and w:IsInViewport() and w:GetIsEnabled() then
      safe('back',function()
       commit(true)
       w:RequestClose()
      end)
     end
    end)
   end
  end
  if edit and edit.waiting and not edit.paused and not edit.row.NavButton:IsPressed() then
   edit.waiting=false
   -- Keep the original artwork but let the sibling editor handle input.
   -- Never flush held modifiers, in particular Ctrl during a native paste.
   edit.row:SetVisibility(3)
   lib():SetInputMode_UIOnlyEx(w:GetOwningPlayer(),edit.e,0,false)
   local a=edit
   acquire(a)
   ExecuteInGameThreadWithDelay(55,function()acquire(a)end)
  end
  if not w.DecideButton:GetIsEnabled() then w.DecideButton:SetIsEnabled(true) end
  if pressed(p,'save',w.DecideButton.NavButton) then submit(p,'save') end
  if pressed(p,'defaults',w.DefaultButton.NavButton) then
   commit(true)
   p.v={battle='1',story='1',language='1',speech='3',size='1',preset='1',mic_mode='1'}
   snapshot(p);refresh(p);changed(p)
  end
  for i,row in ipairs(p.rows) do
   if not labels[i].readonly and pressed(p,i,row.NavButton) then change(p,i) end
   if not edit and row.NavButton:IsHovered() and p.hover~=i then
    p.hover=i
    status(hint(p,i))
   end
  end
 end
 local function dialogue()
  local shared=find('WB_SharedDialogue_C')
  if valid(shared) and valid(shared.WB_MainGame_DialogueText) then return shared.WB_MainGame_DialogueText end
  for _,v in ipairs(FindAllOf('WB_MainGame_DialogueText_C') or {}) do
   if v:GetFullName():find('/Engine/Transient') and v:GetVisibility()~=1 and v:GetVisibility()~=2 then
    for _,cls in ipairs({'WB_Title_C','WB_SearchMode_C','WB_MainGame_C','WB_MainGame_BeforeStart_V2_C','WB_Setting_C'}) do
     local host=find(cls)
     if host and v:GetFullName():find(host:GetFName():ToString(),1,true) then return v end
    end
   end
  end
 end
 local text=require('story_text')
 local function say(s)
  local w=dialogue()
  local line=text.wrap(s)
  if not valid(w) or not line then return false end
  w:HandleDialogueVisibleChanged(true,0)
  w:OnChangedCurrentDialogueText_Event(ft((line:gsub('\n','\r\n'))))
  return true
 end
 -- Mount transient controls on the screen's own root. The subtitle widget
 -- supplies a font only. Never change its text, switcher or visibility.
 local notice,settingsVisible
 local function mount(root,box,offset,width,height)
  if root:IsA('/Script/UMG.CanvasPanel') then
   local slot=root:AddChildToCanvas(box)
   slot:SetAnchors({Minimum={X=.5,Y=1},Maximum={X=.5,Y=1}})
   slot:SetAlignment({X=.5,Y=1})
   slot:SetSize({X=width,Y=height})
   slot:SetPosition({X=0,Y=-offset})
   slot:SetZOrder(1000)
  else
   local slot=root:AddChildToOverlay(box)
   slot:SetHorizontalAlignment(2)
   slot:SetVerticalAlignment(3)
   slot:SetPadding({Left=0,Right=0,Top=0,Bottom=offset})
  end
 end
 local function screen()
  for _,cls in ipairs({'WB_Title_C','WB_MainGame_C','WB_SearchMode_C','WB_MainGame_BeforeStart_V2_C','WB_SharedDialogue_C'}) do
   local w=find(cls)
   if valid(w) and w:IsVisible() then
    local root=w.WidgetTree.RootWidget
    for depth=1,5 do
     if not valid(root) then break end
     if root:IsA('/Script/UMG.CanvasPanel') or root:IsA('/Script/UMG.Overlay') then return w,root end
     if not root:IsA('/Script/UMG.PanelWidget') or root:GetChildrenCount()==0 then break end
     root=root:GetChildAt(0)
    end
   end
  end
 end
 local function fontSource(w)
  local speech=dialogue()
  if valid(speech) and valid(speech.TextBlock_1Line) then return speech.TextBlock_1Line end
  for _,v in ipairs(FindAllOf('TextBlock') or {}) do
   if v:GetFullName():find(w:GetFName():ToString(),1,true) then return v end
  end
 end
 local hud=require('hud')(C,screen,fontSource,new,valid,function()return options.language=='2' end)
 C.hud=hud
 local function surface(w,root,control,offset,width,height)
  local box=new(w,'SizeBox')
  local bg=new(w,'Border')
  box:SetWidthOverride(width)
  box:SetHeightOverride(height)
  bg:SetBrushColor({R=.009,G=.005,B=.011,A=.93})
  bg:SetPadding({Left=22,Right=22,Top=2,Bottom=2})
  bg:SetVerticalAlignment(2)
  bg:SetHorizontalAlignment(0)
  bg:SetContent(control)
  box:SetContent(bg)
  mount(root,box,offset,width,height)
  return box
 end
 local function hideMini()
  if mini and valid(mini.outer) then mini.outer:RemoveFromParent() end
  mini=nil
 end
 local function showLoad()
  if not loading or panel or chat or notice then
   if mini then hideMini() end
   return
  end
  if mini and (not valid(mini.w) or not mini.w:IsInViewport() or not mini.w:IsVisible()) then hideMini() end
  if mini then return end
  local w,root=screen()
  if not w then return end
  local source=fontSource(w)
  if not source then return end
  mini=loadBar(w,source)
  mini.w=w
  mini.outer=surface(w,root,mini.box,16,630,66)
  mini.outer:SetVisibility(3)
 end
 local function setLoad(value)
  local index,percent,stage=value:match('^(%d+) (%d+) (%a+)$')
  local models=labels[5][3]
  local model=index and tonumber(index)<#models and models[tonumber(index)]
  if stage=='off' then loading=nil
  elseif model and stages[stage] and tonumber(percent)<=100 then
   loading={model=model,percent=tonumber(percent),stage=stage}
  else return end
  drawLoad(panel and panel.loading)
  drawLoad(mini)
  if stage=='ready' or stage=='failed' then
   local shown=loading
   ExecuteInGameThreadWithDelay(stage=='ready' and 1500 or 6000,function()
    if active and shown==loading then setLoad('0 0 off') end
   end)
  end
  if not loading then hideMini() end
 end
 local function hideNotice()
  if notice and valid(notice.box) then notice.box:RemoveFromParent() end
  notice=nil
 end
 local function showNotice(message,live)
  hideNotice()
  if message=='' or panel or chat then return end
  local w,root=screen()
  if not w then return end
  local label=new(w,'TextBlock')
  local source=fontSource(w)
  if source then label:SetFont(source.Font) end
  label:SetJustification(1)
  label:SetText(ft(message))
  local box=surface(w,root,label,14,770,62)
  box:SetVisibility(3)
  notice={box=box,label=label,w=w}
  if not live then
   local held=notice
   ExecuteInGameThreadWithDelay(2800,function()
    if active and notice==held then hideNotice() end
   end)
  end
 end
 -- UINav also maps Enter to Accept. A bottle-selection button can acquire
 -- focus on hover or on a turn change, even while our editor is visible.
 -- Only suspend Accept on this screen's controller. Leave the game's
 -- input mode, navigation directions and any pre-existing locks alone.
 local closingChat
 local function guardChat(a)
  local pc=a.w:GetOwningPlayer()
  if not valid(pc) then return end
  local owner=pc:GetFullName()
  for _,nav in ipairs(FindAllOf('UINavPCComponent') or {}) do
   if valid(nav) then
    local controller=nav:GetOwner()
    if valid(controller) and controller:GetFullName()==owner then
     if nav:AllowsSelectInput() then
      a.navigation=nav
      nav:SetAllowSelectInput(false)
     end
     return
    end
   end
  end
 end
 local function releaseChat(a)
  if a and a.navigation then
   local nav=a.navigation
   a.navigation=nil
   safe('chat_unlock',function()
    if valid(nav) and not nav:AllowsSelectInput() then nav:SetAllowSelectInput(true) end
   end)
  end
 end
 local function resetChat()
  local a=chat
  chat=nil
  releaseChat(a)
  releaseChat(closingChat)
  closingChat=nil
  if a then
   C.emit('typing',{active=false})
   if valid(a.box) then a.box:RemoveFromParent() end
  end
 end
 local function finish(cancel)
  local a=chat
  chat=nil
  if not a then return end
  -- Avoid letting the release of the very same Enter activate the old
  -- button. A new editor or a scene teardown can supersede this callback.
  closingChat=a
  ExecuteInGameThreadWithDelay(140,function()
   if closingChat~=a then return end
   closingChat=nil
   releaseChat(a)
   if not active or chat or panel or not valid(a.w) or not a.w:IsInViewport() or not a.w:IsVisible() then return end
   if valid(a.focus) and a.focus:IsVisible() then a.focus:SetKeyboardFocus()
   else lib():SetFocusToGameViewport() end
  end)
  C.emit('typing',{active=false})
  local line=not cancel and valid(a.e) and clean(a.e:GetText():ToString()) or ''
  if valid(a.e) then a.e:SetText(ft('')) end
  if valid(a.box) then a.box:RemoveFromParent() end
  if not cancel and line:find('%S') then
   if send('chat\n'..line) then C.emit('sent') else C.emit('interface_error',{where='chat_ipc'}) end
  end
 end
 -- Slate clears the editor's focus on a native Enter commit. An IME
 -- can consume the same physical key to choose a candidate and keep focus.
 -- The controller and Slate run independently, so either signal can arrive
 -- first. Never submit solely because the user clicked elsewhere.
 local function transient(a,name,ms)
  local token={}
  a[name]=token
  ExecuteInGameThreadWithDelay(ms,function()
   if a[name]==token then a[name]=nil end
  end)
 end
 local function observeEditor(a,enter)
  if not a or a.waiting or not valid(a.e) then return end
  local focused=a.e:HasKeyboardFocus()
  if focused then
   a.lost=nil
   if enter then transient(a,'enter',80) end
  elseif a.focused then
   transient(a,'lost',125)
  end
  a.focused=focused
  if a.lost and (a.enter or enter) then
   a.enter,a.lost=nil,nil
   if a==chat then finish(false) elseif a==edit then commit(false,true) end
  end
 end
 local function start()
  if chat then return end
  resetChat()
  hideNotice()
  local w,root=screen()
  if panel or edit or not w then C.emit('typing',{active=false});return end
  local b=fontSource(w)
  if not b then C.emit('typing',{active=false});return end
  local e=editor(w,b,false,'')
  e.SelectAllTextWhenFocused=false
  e.WidgetStyle.ColorAndOpacity={SpecifiedColor={R=1,G=1,B=1,A=1},ColorUseRule=0}
  e:SetJustification(0)
  e:SetText(ft(''))
  local a={w=w,e=e,box=surface(w,root,e,14,1020,64)}
  chat=a
  for direction=0,5 do e:SetNavigationRuleBase(direction,3) end
  for _,widget in ipairs(FindAllOf('UINavButtonBase')or{}) do
   if widget:GetFullName():find('/Engine/Transient') and widget:HasKeyboardFocus() then a.focus=widget;break end
  end
  safe('chat_lock',guardChat,a)
  C.emit('typing',{active=true})
  -- The navigation layer can own focus for several frames after a turn
  -- transition. Stop trying once the user can type or closes the editor.
  local function focus(left)
   if not active or chat~=a or not valid(e) then return end
   if not e:HasKeyboardFocus() then e:SetFocus() end
   a.focused=e:HasKeyboardFocus()
   if not e:HasKeyboardFocus() and left>0 then
    ExecuteInGameThreadWithDelay(90,function()focus(left-1)end)
   else
    a.ready=true
    C.emit('input',{focus=a.focused})
   end
  end
  ExecuteInGameThreadWithDelay(65,function()focus(9)end)
 end
 local function maintainChatFocus(a)
  if not a.ready or a.focused or a.lost or a.enter or a.blurred then return end
  -- Wait out the Enter/Slate grace period before retrying. SetFocus never
  -- rewrites the draft, and returning to the box must not select all text.
  a.e:SetFocus()
  a.focused=a.e:HasKeyboardFocus()
 end
 local count,auto,queued=0,false,nil
 local function op(k,v)
  if k=='text' then start()
  elseif k=='voice_load' then setLoad(v)
  elseif k=='thinking' then hud.event('thinking',v)
  elseif k=='enter' then observeEditor(chat or edit,true)
  elseif k=='blur' then
   local a=chat or edit
   if a then a.enter,a.lost,a.focused=nil,nil,false end
   if chat then transient(chat,'blurred',180) end
   if edit then edit.paused=true end
  elseif k=='resume' then
   if edit then edit.paused=false;acquire(edit) end
  elseif k=='cancel' then commit(true,true);finish(true)
  elseif k=='settings' then
   if panel then select(panel);return end
   local title=find('WB_Title_C')
   if title then
    auto=true
    title:BndEvt__WB_Title_Button_Setting_K2Node_ComponentBoundEvent_7_OnPressedEvent__DelegateSignature()
   end
  elseif k=='status' then if panel and panel.current then status(v) end
  elseif k=='saved' then
   loadOptions()
   hud.event('options',options.battle=='1' and options.disabled~='1')
   if panel and panel.current and panel.saving then
    panel.saving=nil;panel.dirty=false
    snapshot(panel);panel.v.clear='';refresh(panel);status(options.disabled=='1' and welcome() or v)
   end
  elseif k=='line' or k=='taunt' then
   local id,s=v:match('^(%d+)\n(.+)$')
   if id and (not queued or queued.taunt or k=='line') then
    queued={id=tonumber(id),line=s,taunt=k=='taunt',deadline=os.time()+(k=='line' and 14 or 12)}
   end
  elseif k=='clear_taunt' then
   if queued and queued.taunt then queued=nil end
  elseif k=='mic' or k=='mic_live' then
   showNotice(v,k=='mic_live')
  elseif k=='clear' then queued=nil;hud.event('thinking','0') end
 end
 local function inScript()
  local sub=FindFirstOf('CBS_ScriptSubsystem')
  if not valid(sub) or not sub:IsAnyScriptRunning() then return false end
  -- WaitSelectGlass remains active for the entire player choice. Leave the
  -- script untouched. Only use the bubble if no other command is running.
  local picking=false
  for _,script in ipairs(FindAllOf('CBS_ScriptInstance') or {}) do
   if valid(script) then
    local cmd=script:GetCurrentCommand()
    if valid(cmd) then
     if not cmd:GetFullName():match('^BCS_ChobiCommand_WaitSelectGlass ') then return true end
     picking=true
    end
   end
  end
  return not picking
 end
 local function tick()
  if panel and (not valid(panel.w) or not panel.w:IsInViewport()) then panel=nil;edit=nil end
  if chat and (not valid(chat.w) or not chat.w:IsInViewport() or not chat.w:IsVisible() or
     not valid(chat.e) or (chat.navigation and not valid(chat.navigation))) then
   resetChat()
  end
  if notice and (not valid(notice.w) or not notice.w:IsInViewport()) then hideNotice() end
  if not panel then
   local w=find('WB_Setting_C')
   if w then
    build(w)
    if panel and auto then auto=false;select(panel) end
   end
  end
  if settingsVisible~=(panel~=nil) then
   settingsVisible=panel~=nil
   if panel then finish(true);hideNotice() end
   C.emit('settings_state',{active=settingsVisible})
  end
  for i=1,6 do
   local s=read('cmd-'..count..'.txt')
   if not s then break end
   count=count+1
   local k,v=s:match('^([^\n]+)\n?(.*)$')
   if not safe(k or 'cmd',op,k,v) and k=='text' then
    if chat then resetChat() else C.emit('typing',{active=false}) end
   end
  end
  observeEditor(chat or edit,false)
  if loading or mini then safe('voice_load',showLoad) end
  if chat then maintainChatFocus(chat) end
  if edit then acquire(edit) end
  if queued then
   if os.time()>queued.deadline then queued=nil
   elseif not panel and not inScript() and say(queued.line) then
    C.emit('chat_play',{id=queued.id})
    queued=nil
   end
  end
 end
 local function stop()active=false;hideMini();resetChat();hud.stop() end
 LoopInGameThreadWithDelay(90,function()
  if not active then return true end
  if not safe('hud',hud.tick,panel~=nil,queued and not queued.taunt) then hud.stop();return true end
 end)
 LoopInGameThreadWithDelay(45,function()
  if not active then return true end
  if not safe('tick',tick) then stop();return true end
 end)
 LoopInGameThreadWithDelay(5,function()
  if not active then return true end
  if panel and valid(panel.w) and panel.w:IsInViewport() then
   if not safe('settings',poll,panel) then panel=nil end
  end
 end)
 if C.dev then C.ui={stop=stop,run=op,say=say,panel=function()return panel end,chat=function()return chat end,notice=function()return notice end,build=build} end
end
