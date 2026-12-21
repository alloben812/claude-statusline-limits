import AppKit
let urls = ["Bands","Tree"].map { URL(fileURLWithPath:"assets/Statusline" + $0 + ".ttf") }
let added = urls.filter { CTFontManagerRegisterFontsForURL($0 as CFURL,.user,nil) }
defer { for url in added { CTFontManagerUnregisterFontsForURL(url as CFURL,.user,nil) } }
let table = ["ФОКУС НА СЕГОДНЯ","В РАБОТЕ","ОЧЕРЕДЬ","ПАУЗА","ВНЕ ГРУПП"]
func header(_ i:Int, _ compact:Bool=false) -> String {
 let base=0xF6C60+i*2
 return " "+table[i]+String(Unicode.Scalar(base+(compact ? 1 : 0))!)
}
let rows = [header(0)," 🛠️  Backend · \u{F6C40} работает","  ╰─ \u{F6C40} Проверить миграции",header(1,true)+" · \u{F6C41} работает",header(2)," 🎮  Дизайн","  ╰─ \u{F6C40} Компоненты интерфейса",header(3)," 🎬  Видео","  ╰─ \u{F6C41} Подготовить сценарий",header(4,true)+" · Терминал"]
let image = NSImage(size:NSSize(width:312,height:rows.count*26+8))
image.lockFocus()
NSColor(srgbRed:0.16,green:0.17,blue:0.18,alpha:1).setFill()
NSRect(origin:.zero,size:image.size).fill()
for (i,s) in rows.enumerated(){
 let isChat = s.hasPrefix("  ")
 let attr=NSAttributedString(string:s,attributes:[.font:isChat ? NSFont.systemFont(ofSize:11) : NSFont.systemFont(ofSize:11.5,weight:.bold),.foregroundColor:isChat ? NSColor.lightGray : NSColor(white:0.9,alpha:1)])
 let line = CTLineCreateWithAttributedString(attr)
 let fonts = (CTLineGetGlyphRuns(line) as! [CTRun]).map { ((CTRunGetAttributes($0) as NSDictionary)[NSAttributedString.Key.font] as! NSFont).fontName }
 precondition(!fonts.contains("LastResort"))
 let x:CGFloat = isChat ? 21 : 8
 attr.draw(at:NSPoint(x:x,y:image.size.height-CGFloat(17+i*26)-attr.size().height/2))
}
image.unlockFocus()
try NSBitmapImageRep(data:image.tiffRepresentation!)!.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:"preview.png"))
