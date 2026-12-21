// Default glyphs require no third-party app resources.
import AppKit
let dest = URL(fileURLWithPath: CommandLine.arguments[1])
for (name,text,rgb) in [("codex","C",0x34E781), ("claude","✳",0xFF9367), ("shell",">_",0xC5DB00)] {
    let img = NSImage(size:NSSize(width:36,height:36))
    img.lockFocus()
    let tint = NSColor(srgbRed:CGFloat(rgb >> 16)/255,green:CGFloat(rgb >> 8 & 255)/255,
                       blue:CGFloat(rgb & 255)/255,alpha:1)
    let font = NSFont.systemFont(ofSize:name=="shell" ? 21 : 31,weight:.black)
    let title=NSAttributedString(string:text,attributes:[.font:font,.foregroundColor:tint])
    title.draw(at:NSPoint(x:(36-title.size().width)/2,y:(36-title.size().height)/2))
    img.unlockFocus()
    let rep=NSBitmapImageRep(data:img.tiffRepresentation!)!
    try rep.representation(using:.png,properties:[:])!.write(to:dest.appendingPathComponent(name+".png"))
}
