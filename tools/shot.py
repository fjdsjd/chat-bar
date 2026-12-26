import ctypes,sys,win32gui,win32ui,win32process,psutil
from PIL import Image
def capture(w):
 x,y,r,b=win32gui.GetWindowRect(w)
 width,height=r-x,b-y
 h=win32gui.GetWindowDC(w)
 src=win32ui.CreateDCFromHandle(h)
 dc=src.CreateCompatibleDC()
 bm=win32ui.CreateBitmap();bm.CreateCompatibleBitmap(src,width,height)
 dc.SelectObject(bm)
 ctypes.windll.user32.PrintWindow(w,dc.GetSafeHdc(),2)
 result=Image.frombuffer("RGB",(width,height),bm.GetBitmapBits(True),"raw","BGRX",0,1)
 win32gui.DeleteObject(bm.GetHandle());dc.DeleteDC();src.DeleteDC();win32gui.ReleaseDC(w,h)
 return result
if __name__=='__main__':
 ctypes.windll.user32.SetProcessDPIAware()
 def find(h,wins):
  if win32gui.GetClassName(h)=='UnrealWindow' and win32gui.IsWindowVisible(h) and 'PUKEY' in psutil.Process(win32process.GetWindowThreadProcessId(h)[1]).name():
   wins.append(h)
 wins=[]
 win32gui.EnumWindows(find,wins)
 capture(wins[0]).save('proof/'+sys.argv[1]+'.png')
