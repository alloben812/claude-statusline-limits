// Cache the macOS template view for iTerm's custom icon slot, which accepts a file URL.
import AppKit
let args = CommandLine.arguments
guard args.count == 4, var template = NSImage(contentsOfFile: args[1]),
      let rgb = UInt32(args[2].dropFirst(), radix: 16) else { exit(1) }
let _ = NSApplication.shared
// Tray templates carry wide margins. Crop to the ink so all badges get the same optical size.
if let data = template.tiffRepresentation, let bits = NSBitmapImageRep(data: data), let cg = bits.cgImage {
    var box = NSRect.null
    for x in 0..<bits.pixelsWide {
        for y in 0..<bits.pixelsHigh where (bits.colorAt(x: x, y: y)?.alphaComponent ?? 0) > 0.05 {
            box = box.union(NSRect(x: x, y: y, width: 1, height: 1))
        }
    }
    if !box.isNull, let part = cg.cropping(to: box) {
        template = NSImage(cgImage: part, size: box.size)
    }
}
template.isTemplate = true
let badge = NSImageView(frame: NSRect(x: 0, y: 0, width: 36, height: 36))
badge.imageScaling = .scaleProportionallyUpOrDown
badge.image = template
badge.contentTintColor = NSColor(srgbRed: CGFloat(rgb >> 16) / 255,
                                 green: CGFloat(rgb >> 8 & 255) / 255,
                                 blue: CGFloat(rgb & 255) / 255, alpha: 1)
guard let rep = badge.bitmapImageRepForCachingDisplay(in: badge.bounds) else { exit(2) }
badge.cacheDisplay(in: badge.bounds, to: rep)
var ink = 0, clear = 0
for x in 0..<rep.pixelsWide {
    for y in 0..<rep.pixelsHigh {
        let pixel = rep.colorAt(x: x, y: y)!.usingColorSpace(.sRGB)!
        if pixel.alphaComponent == 0 { clear += 1 }
        if pixel.alphaComponent > 0.8 && pixel.redComponent + pixel.greenComponent > 0.7 { ink += 1 }
    }
}
guard ink > 50, clear > 100 else { print("Invalid template: \(ink), \(clear)"); exit(3) }
try rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: args[3]), options: .atomic)
print("AppKit template \(rep.pixelsWide)×\(rep.pixelsHigh), ink \(ink), transparent \(clear)")
