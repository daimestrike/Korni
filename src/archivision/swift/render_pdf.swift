import Foundation
import PDFKit
import CoreGraphics
import AppKit

// Usage:
//   render_pdf info <pdf_path>
//   render_pdf render <pdf_path> <out_dir> <mode: full|zags> <cols> <rows> [start_page] [end_page]

let args = CommandLine.arguments
guard args.count >= 3 else {
    fputs("Usage: render_pdf <info|render> <pdf_path> [out_dir] [mode] [cols] [rows] [start] [end]\n", stderr)
    exit(1)
}

let action = args[1]
let pdfPath = args[2]

guard let doc = PDFDocument(url: URL(fileURLWithPath: pdfPath)) else {
    fputs("Failed to open PDF: \(pdfPath)\n", stderr)
    exit(1)
}

let pageCount = doc.pageCount
let firstBox = doc.page(at: 0)?.bounds(for: .mediaBox) ?? CGRect(x: 0, y: 0, width: 600, height: 800)

if action == "info" {
    print("{\"page_count\": \(pageCount), \"width\": \(Int(firstBox.width)), \"height\": \(Int(firstBox.height))}")
    exit(0)
}

guard args.count >= 7 else {
    fputs("Usage: render_pdf render <pdf_path> <out_dir> <full|zags> <cols> <rows> [start_page] [end_page]\n", stderr)
    exit(1)
}

let outDir = args[3]
let mode = args[4]
let cols = max(1, Int(args[5]) ?? 2)
let rows = max(1, Int(args[6]) ?? 2)
let startReq = args.count > 7 ? max(1, Int(args[7]) ?? 1) : 1
let endReq = args.count > 8 ? min(pageCount, Int(args[8]) ?? pageCount) : pageCount

try? FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)

let isLandscape = firstBox.width > firstBox.height
let cellW: Int
let cellH: Int
if mode == "zags" && isLandscape {
    cellW = 640
    cellH = 260
} else if cols == 1 && rows == 1 {
    cellW = isLandscape ? 1600 : 1200
    cellH = isLandscape ? 1100 : 1650
} else {
    cellW = isLandscape ? 1050 : 850
    cellH = isLandscape ? 780 : 1150
}

let sheetW = cols * cellW
let sheetH = rows * cellH
let perSheet = cols * rows
let colorSpace = CGColorSpaceCreateDeviceRGB()

let fontSize: CGFloat = (mode == "zags") ? 22.0 : 28.0
let attrs: [NSAttributedString.Key: Any] = [
    .font: NSFont.boldSystemFont(ofSize: fontSize),
    .foregroundColor: NSColor.yellow,
    .backgroundColor: NSColor.black
]

var manifest: [[String: Any]] = []
var sheetIdx = 0
var p = startReq

while p <= endReq {
    sheetIdx += 1
    let batchStart = p
    let batchEnd = min(p + perSheet - 1, endReq)
    let countInBatch = batchEnd - batchStart + 1

    guard let ctx = CGContext(
        data: nil,
        width: sheetW,
        height: sheetH,
        bitsPerComponent: 8,
        bytesPerRow: 0,
        space: colorSpace,
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
    ) else {
        fputs("Failed to create CGContext\n", stderr)
        exit(1)
    }

    ctx.setFillColor(CGColor(red: 0.14, green: 0.14, blue: 0.14, alpha: 1.0))
    ctx.fill(CGRect(x: 0, y: 0, width: sheetW, height: sheetH))

    var pageNums: [Int] = []
    for i in 0..<countInBatch {
        let pageNum = batchStart + i
        pageNums.append(pageNum)
        guard let page = doc.page(at: pageNum - 1) else { continue }
        let mediaBox = page.bounds(for: .mediaBox)

        let col = i % cols
        let row = i / cols
        let destX = CGFloat(col * cellW)
        let destY = CGFloat(sheetH - (row + 1) * cellH)
        let destRect = CGRect(x: destX, y: destY, width: CGFloat(cellW), height: CGFloat(cellH))

        ctx.saveGState()
        ctx.clip(to: destRect)
        ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
        ctx.fill(destRect)

        if mode == "zags" && mediaBox.width > mediaBox.height {
            let cropRect = CGRect(
                x: mediaBox.origin.x + mediaBox.width * 0.50,
                y: mediaBox.origin.y + mediaBox.height * 0.34,
                width: mediaBox.width * 0.49,
                height: mediaBox.height * 0.44
            )
            let scale = min(destRect.width / cropRect.width, destRect.height / cropRect.height)
            ctx.translateBy(x: destRect.origin.x, y: destRect.origin.y)
            ctx.scaleBy(x: scale, y: scale)
            ctx.translateBy(x: -cropRect.origin.x, y: -cropRect.origin.y)
        } else {
            let scale = min(destRect.width / mediaBox.width, destRect.height / mediaBox.height)
            let drawW = mediaBox.width * scale
            let drawH = mediaBox.height * scale
            let offX = destRect.origin.x + (destRect.width - drawW) / 2.0
            let offY = destRect.origin.y + (destRect.height - drawH) / 2.0
            ctx.translateBy(x: offX, y: offY)
            ctx.scaleBy(x: scale, y: scale)
            ctx.translateBy(x: -mediaBox.origin.x, y: -mediaBox.origin.y)
        }

        page.draw(with: .mediaBox, to: ctx)
        ctx.restoreGState()

        ctx.setStrokeColor(CGColor(red: 0.85, green: 0.2, blue: 0.2, alpha: 1.0))
        ctx.setLineWidth(2.5)
        ctx.stroke(destRect)

        let nsCtx = NSGraphicsContext(cgContext: ctx, flipped: false)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = nsCtx
        let label = NSAttributedString(string: " p.\(pageNum) ", attributes: attrs)
        label.draw(at: NSPoint(x: destX + 6, y: destY + CGFloat(cellH) - (fontSize + 10)))
        NSGraphicsContext.restoreGraphicsState()
    }

    let outFile = String(format: "%@/sheet_%04d_p%04d-%04d.jpg", outDir, sheetIdx, batchStart, batchEnd)
    if let cgImg = ctx.makeImage() {
        let rep = NSBitmapImageRep(cgImage: cgImg)
        if let jpg = rep.representation(using: .jpeg, properties: [.compressionFactor: 0.80]) {
            try? jpg.write(to: URL(fileURLWithPath: outFile))
        }
    }

    manifest.append([
        "path": outFile,
        "pages": pageNums,
    ])
    p += perSheet
}

if let jsonData = try? JSONSerialization.data(withJSONObject: manifest, options: []),
   let jsonStr = String(data: jsonData, encoding: .utf8) {
    print(jsonStr)
}
