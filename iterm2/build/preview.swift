import AppKit
// Use the packaged fonts without installing them or picking up personal agent icons.
func packagedFont(_ name: String) -> CGFont {
 let url = URL(fileURLWithPath:"assets/Statusline" + name + ".ttf")
 return CGFont(CGDataProvider(url: url as CFURL)!)!
}
let bands = packagedFont("Bands"), tree = packagedFont("Tree")
let table = ["ФОКУС НА СЕГОДНЯ","В РАБОТЕ","ВЫЧИТКА","ОЧЕРЕДЬ","ПАУЗА","ВНЕ ГРУПП"]
func header(_ i:Int, _ compact:Bool=false) -> String {
 let base=0xF6C70+i*2
 return " "+table[i]+String(Unicode.Scalar(base+(compact ? 1 : 0))!)
}
let rows = [
 header(0)," 🛠️  Backend · \u{F6C40} работает","  ╰─ \u{F6C40} Проверить миграции",
 header(1,true)+" · \u{F6C41} работает",
 header(2)," 📝  Документация","  ╰─ \u{F6C41} Инструкция по установке",
 header(3)," 🎮  Дизайн","  ╰─ \u{F6C40} Компоненты интерфейса",
 header(4)," 🎬  Видео","  ╰─ \u{F6C41} Подготовить сценарий",
 header(5,true)+" · Терминал"
]
let image = NSImage(size:NSSize(width:312,height:rows.count*26+8))
image.lockFocus()
NSColor(srgbRed:0.16,green:0.17,blue:0.18,alpha:1).setFill()
NSRect(origin:.zero,size:image.size).fill()
for (i,s) in rows.enumerated(){
 let isChat = s.hasPrefix("  ")
 let base = isChat || s.hasPrefix(" ВНЕ ГРУПП") ? NSFont.systemFont(ofSize:11) : NSFont.systemFont(ofSize:11.5,weight:.bold)
 let attr=NSMutableAttributedString(string:s,attributes:[.font:base,.foregroundColor:isChat ? NSColor.lightGray : NSColor(white:0.9,alpha:1)])
 for scalar in s.unicodeScalars where (0xF6C40...0xF6C7B).contains(scalar.value) {
  let face = scalar.value >= 0xF6C70 ? bands : tree
  let font = CTFontCreateWithGraphicsFont(face,base.pointSize,nil,nil)
  attr.addAttribute(.font,value:font,range:(s as NSString).range(of:String(scalar)))
 }
 let line = CTLineCreateWithAttributedString(attr)
 let fonts = (CTLineGetGlyphRuns(line) as! [CTRun]).map { ((CTRunGetAttributes($0) as NSDictionary)[NSAttributedString.Key.font] as! NSFont).fontName }
 precondition(!fonts.contains("LastResort"))
 let x:CGFloat = isChat ? 21 : 8
 attr.draw(at:NSPoint(x:x,y:image.size.height-CGFloat(17+i*26)-attr.size().height/2))
}
image.unlockFocus()
try NSBitmapImageRep(data:image.tiffRepresentation!)!.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:"preview.png"))
