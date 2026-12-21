import AppKit
let target = URL(fileURLWithPath: CommandLine.arguments[1])
let colors = [0xFF7CBA, 0x69B3FF, 0xFFC477, 0xB596FF, 0xB8C4D2, 0x80DDD4]
let titles = ["ФОКУС НА СЕГОДНЯ","В РАБОТЕ","ВЫЧИТКА","ОЧЕРЕДЬ","ПАУЗА","ВНЕ ГРУПП"]
precondition(colors.count == titles.count)
let em: CGFloat = 64
let height: CGFloat = 110
let ink = NSColor(srgbRed:0.065,green:0.075,blue:0.12,alpha:1)
for (i,hex) in colors.enumerated() {
    let tint = NSColor(srgbRed: CGFloat(hex >> 16)/255, green:CGFloat(hex >> 8 & 255)/255,
                       blue:CGFloat(hex & 255)/255, alpha:1)
    let baseFont = i == titles.count - 1 ? NSFont.systemFont(ofSize:11.0) : NSFont.boldSystemFont(ofSize:11.5)
    // Preserve the searchable text in iTerm and overlay its colored display form.
    let offset = Int(((" "+titles[i]) as NSString).size(withAttributes:[.font:baseFont]).width * em / baseFont.pointSize)
    let label = NSAttributedString(string:titles[i],attributes:[
        .font:NSFont.systemFont(ofSize:69,weight:.heavy), .kern:1.3, .foregroundColor:ink])
    let num = NSAttributedString(string:"0\(i+1)",attributes:[
        .font:NSFont.monospacedDigitSystemFont(ofSize:55,weight:.heavy),.foregroundColor:tint])
    for compact in [false,true] {
        let name = (compact ? "short" : "wide") + String(i)
        let w = compact ? (label.size().width + 244).rounded() : 1410.0
        let rep = NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:Int(w),pixelsHigh:Int(height),
              bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,
              colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep:rep)!
        tint.setFill()
        NSBezierPath(roundedRect:NSRect(x:0,y:0,width:w,height:height),xRadius:33,yRadius:33).fill()
        label.draw(at:NSPoint(x:51,y:(height-label.size().height)/2+1))
        let chip=NSRect(x:w-153,y:13,width:136,height:height-26)
        ink.setFill()
        NSBezierPath(roundedRect:chip,xRadius:23,yRadius:23).fill()
        num.draw(at:NSPoint(x:chip.midX-num.size().width/2,y:chip.midY-num.size().height/2))
        NSGraphicsContext.restoreGraphicsState()
        try! rep.representation(using:.png,properties:[:])!.write(to:target.appendingPathComponent(name+".png"))
        print(name, Int(w), offset)
    }
}
