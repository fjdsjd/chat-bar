-- Pure string operations. Take only text from the companion process.
local M={}

function M.resolve(index,source,relative)
 local parts={}
 for part in relative:gmatch('[^.]+') do
  parts[#parts+1]=part
  local nested=index.routes[source..':'..table.concat(parts,'.')]
  if nested then source=nested;parts={} end
 end
 return index.commands[source..':'..table.concat(parts,'.')]
end

function M.wrap(raw)
 if type(raw)~='string' or #raw>512 then return end
 local text=raw:gsub('^%s+',''):gsub('%s+$',''):gsub('[\r\n]+',' ')
 if text=='' or text:find('[%z\1-\31]') or not utf8.len(text) then return end
 local glyphs={}
 for _,cp in utf8.codes(text) do
  -- Drop unsupported non-BMP glyphs from generated text only.
  if cp<=0xffff and cp~=0xfeff and cp~=0x200b then
   glyphs[#glyphs+1]=utf8.char(cp)
  end
 end
 local n=#glyphs
 if n==0 then return end
 local width=22
 if n>width*2 then
  n=width*2
  glyphs[n]='…'
 end
 if n<=width then return table.concat(glyphs,'',1,n) end
 local split=math.ceil(n/2)
 local low,high=math.max(n-width,split-4),math.min(width,split+4)
 local punctuation='。？！、，…～”」』）,.!?'
 for i=high,low,-1 do
  if punctuation:find(glyphs[i],1,true) then split=i;break end
 end
 while split<width and punctuation:find(glyphs[split+1],1,true) do split=split+1 end
 return table.concat(glyphs,'',1,split)..'\n'..table.concat(glyphs,'',split+1,n)
end

return M
